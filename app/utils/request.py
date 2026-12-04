import json
from functools import wraps

from django.http import HttpRequest, JsonResponse


def get_client_ip(request: HttpRequest) -> str | None:
    # O nginx preenche o X-Real-IP com o IP de quem realmente pediu; o
    # REMOTE_ADDR sozinho seria sempre o do próprio nginx.
    real_ip = request.META.get('HTTP_X_REAL_IP')

    if real_ip:
        return real_ip.strip()

    return request.META.get('REMOTE_ADDR')


def json_login_required(view):
    # Equivalente ao login_required, mas respondendo JSON para as chamadas da API
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'detail': 'Sessão expirada, faça login novamente.'}, status=401)
        return view(request, *args, **kwargs)
    return wrapper


def json_permission_required(perm):
    # Equivalente ao permission_required, mas respondendo JSON para as chamadas da API
    def decorator(view):
        @wraps(view)
        @json_login_required
        def wrapper(request, *args, **kwargs):
            if not request.user.has_perm(perm):
                return JsonResponse({'detail': 'Você não tem permissão para esta ação.'}, status=403)
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def parse_json_body(request):
    try:
        payload = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def form_errors_response(form):
    errors = {field: [str(error) for error in field_errors] for field, field_errors in form.errors.items()}
    first_error = next(iter(errors.values()))[0]
    return JsonResponse({'detail': first_error, 'errors': errors}, status=400)
