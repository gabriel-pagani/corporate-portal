from app.models import HomeLayout, ServiceAccess
from app.utils.home import quick_access_cards
from app.utils.services import (
    CARD_DEFAULT_HEIGHT, CARD_MAX_HEIGHT, CARD_MIN_HEIGHT, SYSTEM_SERVICES, TICKETS_URL, ranked_services, save_layout, track_access,
)
from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from app.utils.request import json_login_required, parse_json_body


@login_required
def home_view(request):
    cards = quick_access_cards(request.user)
    contacts = next(
        (card['preview']['contacts'] for card in cards if card['service'].key == ServiceAccess.CONTACTS), [],
    )
    return render(request, 'app/home.html', {
        'has_dashboards': any(card['service'].key == ServiceAccess.DASHBOARDS for card in cards),
        'has_systems': any(card['service'].key in SYSTEM_SERVICES for card in cards),
        'cards': cards,
        'visible_cards': [card for card in cards if not card['hidden']],
        'card_default_height': CARD_DEFAULT_HEIGHT,
        'card_min_height': CARD_MIN_HEIGHT,
        'card_max_height': CARD_MAX_HEIGHT,
        'contacts': contacts,
        # A ordem pelos acessos, que o "Restaurar padrão" mostra sem ir ao
        # servidor: só o Concluir grava, para o Esc poder desfazer tudo
        'default_order': [service.key for service in ranked_services(request.user)],
    })


# A central de chamados é um sistema de fora: o link passa por aqui só para o
# acesso contar na ordem dos cards da home
@login_required
@require_http_methods(['GET'])
@track_access(ServiceAccess.TICKETS)
def tickets_view(request):
    return redirect(TICKETS_URL)


@require_http_methods(['POST', 'DELETE'])
@json_login_required
def home_layout_api(request):
    # Apagar o layout devolve a home à ordem dos acessos, com todos os cards
    if request.method == 'DELETE':
        HomeLayout.objects.filter(user=request.user).delete()
        return JsonResponse({'order': [service.key for service in ranked_services(request.user)]})

    payload = parse_json_body(request)
    if payload is None:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)
    try:
        save_layout(request.user, payload.get('order'), payload.get('hidden', []), payload.get('sizes', {}))
    except ValueError as error:
        return JsonResponse({'detail': str(error)}, status=400)
    return JsonResponse({'status': 'success'})
