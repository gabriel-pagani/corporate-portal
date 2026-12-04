import json
import os
from datetime import timedelta
import reversion
from app.forms.customers_vendors import CustomerVendorForm, CustomerVendorLinkForm
from app.models import (
    ServiceAccess, CustomerVendorLink, CustomerVendorRegistration, CustomerVendorDocument,
)
from app.utils.services import track_access
from app.utils.customer_vendor.auth import api_token_required
from app.utils.customer_vendor.qive import form_fields
from app.utils.customer_vendor.questions import FILE_KEYS
from app.utils.customer_vendor.registration import MAX_ENTRIES, register_customers_vendors, sanitize_entry
from app.utils.customer_vendor.validator import is_valid_cnpj
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.shortcuts import get_object_or_404, render
from django.http import FileResponse, Http404, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.decorators import login_required, permission_required
from django.views.decorators.csp import csp_override
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST, require_http_methods

PERMISSION = 'app.register_customers_suppliers'

# Consultas à Qive por hora, por link (ou por usuário, na edição interna), para não gastar a cota
MAX_QIVE_LOOKUPS = 10

# O formulário completa o endereço pelo CEP direto no ViaCEP, sem passar pelo
# portal. Só as páginas dele podem chamar o ViaCEP; o resto do portal não.
FORM_CSP = {**settings.SECURE_CSP, 'connect-src': [*settings.SECURE_CSP['connect-src'], 'https://viacep.com.br']}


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


# Formulário de cadastro pelo link: o próprio CNPJ preenche, sem login

def current_data(document):
    """
    O cadastro, as respostas e os anexos atuais do documento, para o formulário vir preenchido.

    Por enquanto só o que está no portal. Mais tarde, cada campo que existe no
    RM passa a vir de lá, e o resto continua vindo do portal.
    """
    registration = CustomerVendorRegistration.objects.filter(document=document).first()
    if registration is None:
        return None, {'document': document}, {}
    return registration, {**registration.answers, 'document': document}, registration.current_documents()


def _message(request, title, text, status=200):
    return render(request, 'app/customers_vendors_message.html', {'title': title, 'text': text}, status=status)


def _invalid_link(request):
    return _message(request, 'Link indisponível', 'Este link venceu ou já foi usado. Peça um novo a quem o enviou.', 410)


def _valid_link(token, kind, document=None):
    link = CustomerVendorLink.objects.filter(token=token, kind=kind).first()
    if link is None or (document is not None and link.document != document):
        raise Http404('Link não encontrado.')
    return link if link.is_valid() else None


class LinkAlreadyUsed(Exception):
    pass


def _save(form, registration, document, link=None, user=None):
    """Grava as respostas e os anexos novos; com link, gasta o link na mesma transação."""
    with transaction.atomic(), reversion.create_revision():
        if link is not None:
            # Dois envios ao mesmo tempo: só o primeiro gasta o link
            spent = CustomerVendorLink.objects.filter(
                pk=link.pk, used_at=None, expires_at__gt=timezone.now(),
            ).update(used_at=timezone.now())
            if not spent:
                raise LinkAlreadyUsed
        registration = registration or CustomerVendorRegistration(document=document)
        registration.name = form.cleaned_data['name']
        registration.answers = form.answers()
        registration.updated_by = user
        registration.save()
        for key in FILE_KEYS:
            file = form.cleaned_data.get(key)
            if file:
                CustomerVendorDocument.objects.create(
                    registration=registration, kind=key, file=file, file_name=os.path.basename(file.name)[:255],
                )
        reversion.set_comment('Pelo portal' if user else 'Pelo link')
        if user:
            reversion.set_user(user)
    return registration


def _form_page(request, form, **context):
    return render(request, 'app/customers_vendors_form.html', {'form': form, **context})


@require_http_methods(['GET', 'POST'])
@csp_override(FORM_CSP)
def customer_vendor_add_view(request, token):
    link = _valid_link(token, CustomerVendorLink.ADD)
    if link is None:
        return _invalid_link(request)
    form = CustomerVendorForm(request.POST or None, request.FILES or None, public=True)
    if request.method == 'POST' and form.is_valid():
        try:
            _save(form, None, form.cleaned_data['document'], link=link)
        except LinkAlreadyUsed:
            return _invalid_link(request)
        return _message(request, 'Cadastro enviado', 'Recebemos as informações. Obrigado!')
    return _form_page(request, form, title='Cadastro', qive_url=reverse('app:customer-vendor-add-qive', args=[token]))


@require_http_methods(['GET', 'POST'])
@csp_override(FORM_CSP)
def customer_vendor_change_view(request, document, token):
    link = _valid_link(token, CustomerVendorLink.CHANGE, document)
    if link is None:
        return _invalid_link(request)
    registration, initial, documents = current_data(document)
    form = CustomerVendorForm(
        request.POST or None, request.FILES or None, initial=initial,
        public=True, document=document, current_documents=documents,
    )
    if request.method == 'POST' and form.is_valid():
        try:
            _save(form, registration, document, link=link)
        except LinkAlreadyUsed:
            return _invalid_link(request)
        return _message(request, 'Cadastro atualizado', 'Recebemos as informações. Obrigado!')
    return _form_page(
        request, form, title='Atualização de cadastro',
        qive_url=reverse('app:customer-vendor-change-qive', args=[document, token]) if len(document) == 14 else None,
    )


def _qive(cnpj):
    if not is_valid_cnpj(cnpj):
        return JsonResponse({'detail': 'CNPJ inválido.'}, status=400)
    try:
        return JsonResponse(form_fields(cnpj))
    except Exception:
        return JsonResponse({'detail': 'Não foi possível consultar o CNPJ agora.'}, status=502)


def _limited_qive(key, cnpj):
    # Janela de uma hora a partir da primeira consulta
    cache.add(key, 0, timeout=60 * 60)
    if cache.incr(key) > MAX_QIVE_LOOKUPS:
        return JsonResponse({'detail': 'Limite de consultas do CNPJ atingido. Tente de novo em uma hora.'}, status=429)
    return _qive(cnpj)


def _qive_with_link(link, cnpj):
    if link is None:
        return JsonResponse({'detail': 'Este link venceu ou já foi usado.'}, status=410)
    return _limited_qive(f'customer-vendor-qive:link:{link.pk}', cnpj)


@require_GET
def customer_vendor_add_qive_view(request, token):
    link = _valid_link(token, CustomerVendorLink.ADD)
    return _qive_with_link(link, ''.join(filter(str.isdigit, request.GET.get('cnpj', ''))))


@require_GET
def customer_vendor_change_qive_view(request, document, token):
    return _qive_with_link(_valid_link(token, CustomerVendorLink.CHANGE, document), document)


# Telas internas: gerar os links e editar pelo portal

@login_required
@permission_required(PERMISSION, raise_exception=True)
@require_http_methods(['GET', 'POST'])
def customer_vendor_forms_view(request):
    form = CustomerVendorLinkForm(request.POST or None)
    link_url = None
    if request.method == 'POST' and form.is_valid():
        link = CustomerVendorLink.objects.create(
            kind=form.cleaned_data['kind'],
            document=form.cleaned_data['document'],
            expires_at=timezone.now() + timedelta(days=form.cleaned_data['days']),
            created_by=request.user,
        )
        if link.kind == CustomerVendorLink.ADD:
            path = reverse('app:customer-vendor-add', args=[link.token])
        else:
            path = reverse('app:customer-vendor-change', args=[link.document, link.token])
        link_url = request.build_absolute_uri(path)
        form = CustomerVendorLinkForm()
    return render(request, 'app/customers_vendors_forms.html', {
        'form': form,
        'link_url': link_url,
        'registrations': CustomerVendorRegistration.objects.order_by('-updated_at'),
    })


@login_required
@permission_required(PERMISSION, raise_exception=True)
@require_http_methods(['GET', 'POST'])
@csp_override(FORM_CSP)
def customer_vendor_edit_view(request, document):
    registration, initial, documents = current_data(document)
    form = CustomerVendorForm(
        request.POST or None, request.FILES or None, initial=initial,
        public=False, document=document, current_documents=documents,
    )
    if request.method == 'POST' and form.is_valid():
        _save(form, registration, document, user=request.user)
        return _message(request, 'Cadastro salvo', 'As alterações foram gravadas.')
    return _form_page(
        request, form, title='Editar cadastro', internal=True,
        qive_url=reverse('app:customer-vendor-edit-qive', args=[document]) if len(document) == 14 else None,
    )


@login_required
@permission_required(PERMISSION, raise_exception=True)
@require_GET
def customer_vendor_edit_qive_view(request, document):
    return _limited_qive(f'customer-vendor-qive:user:{request.user.pk}', document)


@login_required
@permission_required(PERMISSION, raise_exception=True)
@require_GET
def customer_vendor_document_view(request, document_id):
    document = get_object_or_404(CustomerVendorDocument, id=document_id)
    try:
        file = document.file.open('rb')
    except FileNotFoundError:
        raise Http404('Arquivo não encontrado.')
    return FileResponse(file, as_attachment=True, filename=document.file_name)
