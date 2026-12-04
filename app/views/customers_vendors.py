import json
from app.models import ServiceAccess
from app.utils.services import track_access
from app.utils.customer_vendor.auth import api_token_required
from app.utils.customer_vendor.registration import MAX_ENTRIES, register_customers_vendors, sanitize_entry
from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required, permission_required
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_http_methods


@csrf_exempt
@require_POST
@api_token_required
def customers_vendors_api(request):
    try:
        payload = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)

    entries = payload.get('customers_vendors') if isinstance(payload, dict) else payload

    if not isinstance(entries, list):
        return JsonResponse(
            {'detail': 'Body vazio.'},
            status=400,
        )

    if not entries:
        return JsonResponse({'detail': 'Body vazio.'}, status=400)

    if len(entries) > MAX_ENTRIES:
        return JsonResponse({'detail': f'Envie no máximo {MAX_ENTRIES} CNPJs por requisição.'}, status=400)

    data = register_customers_vendors(entries)

    status = 207 if data['summary']['errors'] and data['summary']['errors'] < data['summary']['total'] else (
        400 if data['summary']['errors'] == data['summary']['total'] else 200
    )

    return JsonResponse(data, status=status)


@login_required
@permission_required('app.register_customers_suppliers', raise_exception=True)
@require_http_methods(['GET', 'POST'])
@track_access(ServiceAccess.CUSTOMERS_VENDORS)
def customers_vendors_view(request):
    entry = {'cnpj': '', 'type': 'c'}
    data = None
    pending = []
    batch_error = None
    if request.method == 'POST':
        if 'customers_vendors' in request.POST:
            try:
                entries = json.loads(request.POST['customers_vendors'])
            except (ValueError, TypeError):
                entries = None
            if not isinstance(entries, list) or not entries:
                batch_error = 'Adicione pelo menos um CNPJ à lista de cadastros.'
            elif len(entries) > MAX_ENTRIES:
                batch_error = f'Cadastre no máximo {MAX_ENTRIES} CNPJs por vez.'
                pending = [item for item in entries if isinstance(item, dict)]
            else:
                seen = set()
                for index, item in enumerate(entries, start=1):
                    try:
                        if not isinstance(item, dict):
                            raise ValueError('Cada cadastro deve informar CNPJ e tipo.')
                        normalized = sanitize_entry(item)
                        if normalized['cnpj'] in seen:
                            raise ValueError('Esse CNPJ está duplicado na lista!')
                        seen.add(normalized['cnpj'])
                    except ValueError as error:
                        batch_error = f'Cadastro {index}: {error}'
                        pending = [item for item in entries if isinstance(item, dict)]
                        break
        else:
            entry = {field: request.POST.get(field, '') for field in entry}
            entries = [entry]
        if batch_error is None:
            data = register_customers_vendors(entries)
            pending = [item for item, result in zip(entries, data['results'])
                       if result['status'] == 'error' and isinstance(item, dict)]
    return render(request, 'app/customers_vendors.html', {
        'entry': entry,
        'registration': data,
        'pending': pending,
        'batch_error': batch_error,
        'max_entries': MAX_ENTRIES,
    })
