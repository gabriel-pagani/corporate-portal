from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from app.forms.customers_vendors import MAX_FILE_SIZE
from app.models import CustomerVendorDocument, CustomerVendorLink, CustomerVendorRegistration, User
from app.utils.customer_vendor.questions import QUESTIONS
from app.utils.customer_vendor.validator import is_valid_cpf

CNPJ = '11222333000181'
CPF = '52998224725'

PJ_FILES = (
    'im_file', 'ie_file', 'cnpj_card_file', 'qsa_file', 'social_contract_file', 'address_proof_file',
    'federal_clearance_file', 'state_clearance_file', 'municipal_clearance_file', 'fgts_clearance_file',
    'labor_clearance_file', 'mei_proof_file', 'mei_ccmei_file',
)


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


def pdf(name='doc.pdf', content=b'%PDF-1.4 teste'):
    return SimpleUploadedFile(name, content, content_type='application/pdf')


def payload(files=PJ_FILES, **overrides):
    """Um envio completo de PJ, MEI, que vende produtos."""
    data = {
        'classification': 'vendor', 'activity': 'products', 'category': 'others',
        'person_type': 'pj', 'document': '11.222.333/0001-81', 'name': 'Empresa Ltda', 'zip_code': '01310-100',
        'street': 'Avenida Paulista', 'number': '1000', 'district': 'Bela Vista', 'city': 'São Paulo',
        'state': 'SP', 'email': 'contato@empresa.com.br', 'phone': '(11) 3333-4444', 'whatsapp': '11 99999-8888',
        'bank': 'Banco do Brasil', 'bank_branch': '1234', 'bank_account': '12345-6', 'pix': CNPJ,
        'tax_regime': 'mei', 'mei_optant': 'yes', 'mei_invoice': 'yes', 'mei_sells': 'products', 'mei_employees': 'no',
        'products_has_ie': 'yes', 'products_icms': 'yes', 'products_ipi': 'no', 'products_icms_st': 'no',
        'products_benefit': 'no', 'products_benefit_formal': 'no', 'products_restriction': 'no',
        'products_benefit_entry': 'no',
        **{key: 'no' for key in QUESTIONS if key.startswith(('reform_', 'credits_'))},
        'confirmed': 'on', 'responsible_name': 'Ana', 'responsible_role': 'Financeiro',
        'responsible_email': 'ana@empresa.com.br',
    }
    data.update({key: pdf(f'{key}.pdf') for key in files})
    data.update(overrides)
    return {key: value for key, value in data.items() if value is not None}


def make_link(kind=CustomerVendorLink.ADD, document='', days=7, **fields):
    return CustomerVendorLink.objects.create(
        kind=kind, document=document, expires_at=timezone.now() + timedelta(days=days), **fields,
    )


def add_url(link):
    return reverse('app:customer-vendor-add', args=[link.token])


def change_url(link):
    return reverse('app:customer-vendor-change', args=[link.document, link.token])


@pytest.fixture
def operator(db, client):
    user = User.objects.create_user(username='cadastro', password='senha')
    user.user_permissions.add(Permission.objects.get(
        content_type__app_label='app', codename='register_customers_suppliers',
    ))
    client.force_login(user)
    return user


# Link

@pytest.mark.django_db
def test_valid_link_opens_the_form_without_login(client):
    response = client.get(add_url(make_link()))
    assert response.status_code == 200
    assert b'name="document"' in response.content


@pytest.mark.django_db
@pytest.mark.parametrize('fields', [{'days': -1}, {'used_at': timezone.now()}])
def test_expired_or_used_link_is_gone(client, fields):
    link = make_link(**fields)
    assert client.get(add_url(link)).status_code == 410
    assert client.post(add_url(link), payload()).status_code == 410
    assert not CustomerVendorRegistration.objects.exists()


@pytest.mark.django_db
def test_unknown_token_or_wrong_kind_is_not_found(client):
    assert client.get(reverse('app:customer-vendor-add', args=['nao-existe'])).status_code == 404
    change = make_link(CustomerVendorLink.CHANGE, CNPJ)
    assert client.get(reverse('app:customer-vendor-add', args=[change.token])).status_code == 404


@pytest.mark.django_db
def test_change_link_only_opens_with_its_own_document(client):
    link = make_link(CustomerVendorLink.CHANGE, CNPJ)
    other = reverse('app:customer-vendor-change', args=['11444777000161', link.token])
    assert client.get(other).status_code == 404
    assert client.get(change_url(link)).status_code == 200


@pytest.mark.django_db
def test_only_the_form_pages_may_call_viacep(client, operator):
    CustomerVendorRegistration.objects.create(document=CNPJ, name='Empresa')
    for url in (
        add_url(make_link()), change_url(make_link(CustomerVendorLink.CHANGE, CNPJ)),
        reverse('app:customer-vendor-edit', args=[CNPJ]),
    ):
        csp = client.get(url)['Content-Security-Policy']
        assert "connect-src 'self' https://viacep.com.br" in csp
        # O resto da política continua o do portal
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert 'viacep' not in client.get(reverse('app:customer-vendor-forms'))['Content-Security-Policy']


# Envio

@pytest.mark.django_db
def test_add_saves_answers_and_documents_and_spends_the_link(client):
    link = make_link()
    response = client.post(add_url(link), payload())
    assert response.status_code == 200, response.context['form'].errors
    registration = CustomerVendorRegistration.objects.get()
    assert (registration.document, registration.name, registration.updated_by) == (CNPJ, 'Empresa Ltda', None)
    # Os números chegam limpos
    assert registration.answers['zip_code'] == '01310100'
    assert registration.answers['phone'] == '1133334444'
    assert registration.answers['tax_regime'] == 'mei'
    assert set(registration.current_documents()) == set(PJ_FILES)
    link.refresh_from_db()
    assert link.used_at is not None
    # O link não serve uma segunda vez
    assert client.post(add_url(link), payload()).status_code == 410
    assert CustomerVendorRegistration.objects.count() == 1


@pytest.mark.django_db
def test_link_spent_while_the_form_was_open_does_not_save(client):
    link = make_link()
    with patch('app.views.customers_vendors._valid_link', return_value=link):
        CustomerVendorLink.objects.filter(pk=link.pk).update(used_at=timezone.now())
        assert client.post(add_url(link), payload()).status_code == 410
    assert not CustomerVendorRegistration.objects.exists()


@pytest.mark.django_db
def test_add_refuses_a_document_that_already_has_a_registration(client):
    CustomerVendorRegistration.objects.create(document=CNPJ, name='Antiga')
    link = make_link()
    response = client.post(add_url(link), payload())
    assert 'Peça o link de atualização' in str(response.context['form'].errors['document'])
    link.refresh_from_db()
    assert link.used_at is None


@pytest.mark.django_db
def test_required_fields_of_visible_sections(client):
    response = client.post(add_url(make_link()), payload(files=(), mei_optant=None, confirmed=None, category=None))
    errors = response.context['form'].errors
    assert {'category', 'im_file', 'qsa_file', 'mei_ccmei_file', 'mei_optant', 'confirmed'} <= set(errors)
    # As seções que não valem para MEI e produtos não pedem nada
    assert not {'real_optant', 'service_code', 'id_file', 'se_services'} & set(errors)


@pytest.mark.django_db
def test_hidden_sections_answers_are_dropped(client):
    data = payload(real_optant='yes', service_code='123', products_restriction_details='Frágil')
    assert client.post(add_url(make_link()), data).status_code == 200
    answers = CustomerVendorRegistration.objects.get().answers
    assert not {'real_optant', 'service_code', 'products_restriction_details'} & set(answers)


@pytest.mark.django_db
def test_conditional_question_inside_a_section(client):
    response = client.post(add_url(make_link()), payload(products_restriction='yes'))
    assert 'products_restriction_details' in response.context['form'].errors
    assert client.post(add_url(make_link()), payload(
        products_restriction='yes', products_restriction_details='Frágil',
    )).status_code == 200
    assert CustomerVendorRegistration.objects.get().answers['products_restriction_details'] == 'Frágil'


@pytest.mark.django_db
def test_person_type_decides_the_documents_and_the_validation(client):
    files = [key for key in PJ_FILES if key not in ('cnpj_card_file', 'qsa_file', 'social_contract_file')]
    response = client.post(add_url(make_link()), payload(files=files, person_type='pf', document=CPF))
    errors = response.context['form'].errors
    assert 'id_file' in errors and 'qsa_file' not in errors and 'document' not in errors
    response = client.post(add_url(make_link()), payload(files=files + ['id_file'], person_type='pf', document=CNPJ))
    assert response.context['form'].errors['document'] == ['CPF inválido.']


@pytest.mark.django_db
def test_document_waits_for_the_person_type(client):
    response = client.post(add_url(make_link()), payload(person_type=None, document=CPF))
    errors = response.context['form'].errors
    # Sem o tipo, o CPF não é julgado como CNPJ: só o tipo é cobrado
    assert 'person_type' in errors and 'document' not in errors
    assert b'"document": {"person_type": ["pj", "pf"]}' in response.content
    assert b'"name": {"person_type": ["pj", "pf"]}' in response.content


@pytest.mark.django_db
def test_document_and_name_labels_follow_the_person_type(client):
    link = make_link()
    assert b'<span data-label>CNPJ / CPF</span>' in client.get(add_url(link)).content
    content = client.post(add_url(link), payload(person_type='pf', document='123')).content
    assert b'<span data-label>CPF</span>' in content and b'<span data-label>Nome completo</span>' in content
    content = client.post(add_url(link), payload(document='123')).content
    assert b'<span data-label>CNPJ</span>' in content and b'<span data-label>Raz\xc3\xa3o social</span>' in content
    # O navegador recebe a mesma regra, para trocar o rótulo enquanto a pessoa escolhe
    assert b'"document": ["person_type", {"pj": "CNPJ", "pf": "CPF"}, "CNPJ / CPF"]' in content


@pytest.mark.django_db
def test_trade_name_is_only_for_companies(client):
    files = [key for key in PJ_FILES if key not in ('cnpj_card_file', 'qsa_file', 'social_contract_file')] + ['id_file']
    client.post(add_url(make_link()), payload(files=files, person_type='pf', document=CPF, trade_name='Fantasia'))
    assert 'trade_name' not in CustomerVendorRegistration.objects.get().answers
    assert b'"trade_name": {"person_type": "pj"}' in client.get(add_url(make_link())).content


@pytest.mark.django_db
def test_invalid_cnpj_is_refused(client):
    response = client.post(add_url(make_link()), payload(document='11.222.333/0001-82'))
    assert response.context['form'].errors['document'] == ['CNPJ inválido.']


@pytest.mark.django_db
@pytest.mark.parametrize('upload, message', [
    (pdf('foto.jpg'), 'Envie o arquivo em PDF.'),
    (pdf('falso.pdf', b'nao e pdf'), 'Envie o arquivo em PDF.'),
    (pdf('grande.pdf', b'%PDF-' + b'0' * MAX_FILE_SIZE), 'O arquivo passa de 10 MB.'),
])
def test_only_pdf_up_to_10_mb(client, upload, message):
    response = client.post(add_url(make_link()), payload(im_file=upload))
    assert response.context['form'].errors['im_file'] == [message]


@pytest.mark.django_db
def test_public_form_enforces_csrf():
    link = make_link()
    assert Client(enforce_csrf_checks=True).post(add_url(link), payload()).status_code == 403
    assert not CustomerVendorRegistration.objects.exists()


# Atualização

def _registered(client):
    client.post(add_url(make_link()), payload())
    return CustomerVendorRegistration.objects.get()


@pytest.mark.django_db
def test_change_comes_filled_and_keeps_the_documents_not_sent_again(client):
    registration = _registered(client)
    old_im = registration.current_documents()['im_file']
    link = make_link(CustomerVendorLink.CHANGE, CNPJ)
    response = client.get(change_url(link))
    assert response.context['form'].initial['name'] == 'Empresa Ltda'
    assert b'Enviado: im_file.pdf' in response.content

    data = payload(files=(), name='Empresa Nova Ltda', document=None, ie_file=pdf('nova-ie.pdf'))
    assert client.post(change_url(link), data).status_code == 200
    registration.refresh_from_db()
    assert registration.name == 'Empresa Nova Ltda'
    current = registration.current_documents()
    assert current['im_file'] == old_im
    assert current['ie_file'].file_name == 'nova-ie.pdf'
    # O anexo antigo continua guardado
    assert CustomerVendorDocument.objects.filter(kind='ie_file').count() == 2


@pytest.mark.django_db
def test_change_ignores_a_different_document_in_the_post(client):
    _registered(client)
    link = make_link(CustomerVendorLink.CHANGE, CNPJ)
    client.post(change_url(link), payload(files=(), document='11444777000161'))
    assert list(CustomerVendorRegistration.objects.values_list('document', flat=True)) == [CNPJ]


@pytest.mark.django_db
def test_change_link_for_a_document_without_registration_creates_it(client):
    link = make_link(CustomerVendorLink.CHANGE, CNPJ)
    assert client.post(change_url(link), payload(document=None)).status_code == 200
    assert CustomerVendorRegistration.objects.get().document == CNPJ


# Telas internas

@pytest.mark.django_db
def test_internal_pages_require_login_and_permission(client):
    CustomerVendorRegistration.objects.create(document=CNPJ, name='Empresa')
    urls = [reverse('app:customer-vendor-forms'), reverse('app:customer-vendor-edit', args=[CNPJ])]
    for url in urls:
        assert client.get(url).status_code == 302
    client.force_login(User.objects.create_user(username='sem-permissao'))
    for url in urls:
        assert client.get(url).status_code == 403


@pytest.mark.django_db
def test_generate_link_with_the_chosen_deadline(client, operator):
    response = client.post(reverse('app:customer-vendor-forms'), {'kind': 'change', 'document': '11.222.333/0001-81', 'days': 3})
    link = CustomerVendorLink.objects.get()
    assert (link.kind, link.document, link.created_by) == ('change', CNPJ, operator)
    assert timedelta(days=2, hours=23) < link.expires_at - timezone.now() <= timedelta(days=3)
    assert change_url(link).encode() in response.content


@pytest.mark.django_db
def test_generate_change_link_needs_a_valid_document(client, operator):
    response = client.post(reverse('app:customer-vendor-forms'), {'kind': 'change', 'document': '123', 'days': 7})
    assert 'document' in response.context['form'].errors
    client.post(reverse('app:customer-vendor-forms'), {'kind': 'add', 'document': '123', 'days': 7})
    assert CustomerVendorLink.objects.get().document == ''


@pytest.mark.django_db
def test_internal_edit_records_the_user_without_the_confirmation(client, operator):
    CustomerVendorRegistration.objects.create(document=CNPJ, name='Antiga')
    data = payload(document=None, confirmed=None, responsible_name=None, responsible_role=None, responsible_email=None)
    response = client.post(reverse('app:customer-vendor-edit', args=[CNPJ]), data)
    assert response.status_code == 200, response.context['form'].errors
    registration = CustomerVendorRegistration.objects.get()
    assert (registration.name, registration.updated_by) == ('Empresa Ltda', operator)
    assert 'confirmed' not in registration.answers


@pytest.mark.django_db
def test_document_download_requires_permission(client, operator):
    client.post(add_url(make_link()), payload())
    document = CustomerVendorDocument.objects.get(kind='im_file')
    url = reverse('app:customer-vendor-document', args=[document.pk])
    response = client.get(url)
    assert response.status_code == 200 and b''.join(response.streaming_content) == b'%PDF-1.4 teste'
    client.logout()
    assert client.get(url).status_code == 302


# Qive

QIVE = {
    'nome': 'EMPRESA TESTE LTDA', 'fantasia': 'TESTE', 'cep': '01.310-100', 'logradouro': 'AVENIDA PAULISTA',
    'numero': '1000', 'bairro': 'BELA VISTA', 'municipio': 'SAO PAULO', 'uf': 'sp',
    'email': 'CONTATO@TESTE.COM.BR', 'telefone': '(11) 3333-4444 / (11) 5555-6666',
}


@pytest.fixture
def qive(settings):
    settings.QIVE_API_ID, settings.QIVE_API_KEY = 'id', 'key'
    response = Mock(status_code=200)
    response.json.return_value = {'data': QIVE}
    with patch('app.utils.customer_vendor.qive.requests.get', return_value=response) as get:
        yield get


@pytest.mark.django_db
def test_qive_fills_the_form_fields(client, qive):
    link = make_link()
    response = client.get(reverse('app:customer-vendor-add-qive', args=[link.token]), {'cnpj': '11.222.333/0001-81'})
    assert response.json() == {
        'name': 'EMPRESA TESTE LTDA', 'trade_name': 'TESTE', 'zip_code': '01310100', 'street': 'Avenida Paulista',
        'number': '1000', 'district': 'Bela Vista', 'city': 'Sao Paulo', 'state': 'SP',
        'email': 'contato@teste.com.br', 'phone': '1133334444',
    }
    assert qive.call_args.args[0].endswith(f'/v1/cnpj/{CNPJ}')


@pytest.mark.django_db
def test_qive_stops_after_ten_lookups_per_hour_per_link(client, qive):
    from django.core.cache import cache
    link = make_link()
    url = reverse('app:customer-vendor-add-qive', args=[link.token])
    statuses = [client.get(url, {'cnpj': CNPJ}).status_code for _ in range(11)]
    assert statuses == [200] * 10 + [429]
    # Outro link tem a própria cota
    assert client.get(reverse('app:customer-vendor-add-qive', args=[make_link().token]), {'cnpj': CNPJ}).status_code == 200
    # A janela é de uma hora: passada, volta a consultar
    with patch('app.views.customers_vendors.cache.add') as add:
        client.get(url, {'cnpj': CNPJ})
    assert add.call_args.kwargs['timeout'] == 3600
    cache.delete(f'customer-vendor-qive:link:{link.pk}')
    assert client.get(url, {'cnpj': CNPJ}).status_code == 200


@pytest.mark.django_db
def test_internal_qive_is_limited_per_user(client, operator, qive):
    url = reverse('app:customer-vendor-edit-qive', args=[CNPJ])
    statuses = [client.get(url).status_code for _ in range(11)]
    assert statuses == [200] * 10 + [429]


@pytest.mark.django_db
def test_qive_on_change_uses_the_link_document_and_refuses_spent_links(client, qive):
    link = make_link(CustomerVendorLink.CHANGE, CNPJ)
    url = reverse('app:customer-vendor-change-qive', args=[CNPJ, link.token])
    assert client.get(url, {'cnpj': '11444777000161'}).status_code == 200
    assert qive.call_args.args[0].endswith(f'/v1/cnpj/{CNPJ}')
    CustomerVendorLink.objects.filter(pk=link.pk).update(used_at=timezone.now())
    assert client.get(url).status_code == 410


@pytest.mark.django_db
def test_qive_failure_is_a_message_not_a_crash(client, settings):
    settings.QIVE_API_ID, settings.QIVE_API_KEY = 'id', 'key'
    with patch('app.utils.customer_vendor.qive.requests.get', side_effect=ConnectionError):
        response = client.get(reverse('app:customer-vendor-add-qive', args=[make_link().token]), {'cnpj': CNPJ})
    assert response.status_code == 502


@pytest.mark.django_db
def test_internal_qive_requires_permission(client, qive):
    url = reverse('app:customer-vendor-edit-qive', args=[CNPJ])
    assert client.get(url).status_code == 302


def test_cpf_validation():
    assert is_valid_cpf(CPF)
    assert not is_valid_cpf('52998224726')
    assert not is_valid_cpf('11111111111')
    assert not is_valid_cpf('5299822472')


def test_loose_documents_are_all_in_the_documents_section():
    from app.utils.customer_vendor.questions import SECTIONS
    for section in SECTIONS:
        if section['key'] == 'documents':
            continue
        keys = {question['key'] for question in section['questions']}
        for question in section['questions']:
            # Fora de Documentos, só o anexo que responde a uma pergunta da própria seção
            if question['type'] == 'file':
                assert set(question['when']) & keys, question['key']
