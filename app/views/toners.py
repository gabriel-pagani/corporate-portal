import requests
from app.models import ServiceAccess, Toner, TonerLocation, TonerMovement
from app.forms.toners import TonerForm, TonerUpdateForm, TonerMovementForm
from app.utils.services import track_access
from app.utils.toners.stock import (
    serialize_toner, serialize_movement, serialize_request_item, register_movement, request_toners,
    toners_queryset, has_movements,
)
from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.http import require_POST, require_http_methods
from app.utils.request import json_permission_required, parse_json_body, form_errors_response


@login_required
@permission_required('app.view_toner', raise_exception=True)
@track_access(ServiceAccess.TONERS)
def toners_view(request):
    user = request.user
    toners = [serialize_toner(toner) for toner in toners_queryset()]

    return render(request, 'app/toners.html', {
        'toners': toners,
        'locations': list(TonerLocation.objects.values('id', 'name')),
        'permissions': {
            'add': user.has_perm('app.add_toner'),
            'change': user.has_perm('app.change_toner'),
            'delete': user.has_perm('app.delete_toner'),
            'move': user.has_perm('app.add_tonermovement'),
            'request': user.has_perm('app.request_toner'),
        },
    })


@require_http_methods(['GET', 'POST'])
def toners_api(request):
    if request.method == 'GET':
        return toners_list(request)
    return toner_create(request)


@json_permission_required('app.view_toner')
def toners_list(request):
    return JsonResponse({'toners': [serialize_toner(toner) for toner in toners_queryset()]})


@json_permission_required('app.add_toner')
def toner_create(request):
    payload = parse_json_body(request)
    if payload is None:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)

    form = TonerForm(payload)
    if not form.is_valid():
        return form_errors_response(form)

    try:
        initial_quantity = int(payload.get('quantity') or 0)
    except (TypeError, ValueError):
        initial_quantity = -1
    if initial_quantity < 0:
        return JsonResponse({'detail': 'Informe uma quantidade válida.'}, status=400)

    with transaction.atomic():
        toner = form.save(commit=False)
        toner.quantity = initial_quantity
        toner.save()
        # O estoque inicial entra como movimentação para o histórico ficar consistente
        if initial_quantity:
            TonerMovement.objects.create(
                toner=toner,
                type=TonerMovement.ENTRY,
                quantity=initial_quantity,
                reason='Estoque inicial',
                user=request.user,
            )

    return JsonResponse({'toner': serialize_toner(toner)}, status=201)


@require_http_methods(['POST', 'DELETE'])
def toner_api(request, toner_id):
    if request.method == 'DELETE':
        return toner_delete(request, toner_id)
    return toner_update(request, toner_id)


@json_permission_required('app.change_toner')
def toner_update(request, toner_id):
    toner = get_object_or_404(toners_queryset(), id=toner_id)
    payload = parse_json_body(request)
    if payload is None:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)

    # O nome identifica o toner no histórico, então só muda enquanto não houver movimentação
    form_class = TonerUpdateForm if has_movements(toner) else TonerForm
    form = form_class(payload, instance=toner)
    if not form.is_valid():
        return form_errors_response(form)

    toner = form.save()
    return JsonResponse({'toner': serialize_toner(toner)})


@json_permission_required('app.delete_toner')
def toner_delete(request, toner_id):
    toner = get_object_or_404(Toner, id=toner_id)
    toner.delete()
    return JsonResponse({'status': 'success'})


@require_http_methods(['GET', 'POST'])
def toner_movements_api(request, toner_id):
    if request.method == 'GET':
        return toner_movements_list(request, toner_id)
    return toner_movement_create(request, toner_id)


@json_permission_required('app.view_toner')
def toner_movements_list(request, toner_id):
    toner = get_object_or_404(Toner, id=toner_id)
    movements = toner.movements.select_related('user')
    request_items = toner.request_items.select_related('request__user')
    return JsonResponse({
        'movements': [serialize_movement(movement) for movement in movements],
        'requests': [serialize_request_item(item) for item in request_items],
    })


@json_permission_required('app.add_tonermovement')
def toner_movement_create(request, toner_id):
    get_object_or_404(Toner, id=toner_id)
    payload = parse_json_body(request)
    if payload is None:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)

    form = TonerMovementForm(payload)
    if not form.is_valid():
        return form_errors_response(form)

    try:
        toner, movement = register_movement(
            toner_id,
            form.cleaned_data['type'],
            form.cleaned_data['quantity'],
            form.cleaned_data['reason'],
            request.user,
        )
    except ValidationError as error:
        return JsonResponse({'detail': error.messages[0]}, status=400)

    return JsonResponse({'toner': serialize_toner(toner), 'movement': serialize_movement(movement)}, status=201)


@require_POST
@json_permission_required('app.request_toner')
def toner_requests_api(request):
    payload = parse_json_body(request)
    if payload is None:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)

    try:
        toners = request_toners(payload.get('items'), request.user)
    except ValidationError as error:
        return JsonResponse({'detail': error.messages[0]}, status=400)
    # As falhas da integração saem como 503, não 502: a Cloudflare troca qualquer
    # 502 da origem pela página de erro dela, e a mensagem daqui se perderia
    except RuntimeError as error:
        return JsonResponse({'detail': str(error)}, status=503)
    except requests.RequestException:
        return JsonResponse({'detail': 'Não foi possível enviar a solicitação. Tente novamente mais tarde.'}, status=503)

    return JsonResponse({'toners': [serialize_toner(toner) for toner in toners]}, status=201)
