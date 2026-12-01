from unittest.mock import Mock, patch
import json

import pytest
import requests
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from app.models import ContributorCnae, User


@pytest.fixture
def operator(db, client):
    user = User.objects.create_user(username='cadastro', password='senha')
    user.user_permissions.add(Permission.objects.get(
        content_type__app_label='app', codename='register_customers_suppliers',
    ))
    client.force_login(user)
    return user


@pytest.mark.django_db
def test_registration_requires_login_and_permission(client):
    url = reverse('app:customers-vendors')
    assert client.get(url).status_code == 302
    client.force_login(User.objects.create_user(username='sem-permissao'))
    with patch('app.views.register_customers_vendors') as register:
        assert client.get(url).status_code == 403
        assert client.post(url, {'cnpj': '123'}).status_code == 403
        register.assert_not_called()
    assert url.encode() not in client.get(reverse('app:home')).content


@pytest.mark.django_db
@pytest.mark.parametrize('status', ['created', 'skipped', 'error'])
def test_registration_shows_service_message(client, operator, status):
    entry = {'cnpj': '11.222.333/0001-81', 'type': 'a'}
    data = {
        'summary': {'total': 1, 'created': 0, 'skipped': 0, 'errors': 0},
        'results': [{'cnpj': entry['cnpj'], 'status': status, 'message': 'Mensagem do cadastro <teste>'}],
    }
    with patch('app.views.register_customers_vendors', return_value=data) as register:
        response = client.post(reverse('app:customers-vendors'), entry)
    register.assert_called_once_with([entry])
    assert response.status_code == 200
    assert b'Mensagem do cadastro &lt;teste&gt;' in response.content
    assert f'result-{status}'.encode() in response.content
    assert reverse('app:customers-vendors').encode() in client.get(reverse('app:home')).content


@pytest.mark.django_db
def test_registration_enforces_csrf(operator):
    client = Client(enforce_csrf_checks=True)
    client.force_login(operator)
    with patch('app.views.register_customers_vendors') as register:
        assert client.post(reverse('app:customers-vendors'), {'cnpj': '123'}).status_code == 403
        register.assert_not_called()


@pytest.mark.django_db
def test_invalid_cnpj_uses_existing_validation(client, operator):
    with patch('app.utils.customer_vendor.registration.execute_query') as query:
        response = client.post(reverse('app:customers-vendors'), {
            'cnpj': '123', 'type': 'c',
        })
        query.assert_not_called()
    assert 'Cnpj inválido!'.encode() in response.content


@pytest.mark.django_db
def test_batch_registration_preserves_failed_entries(client, operator):
    entries = [
        {'cnpj': '11.222.333/0001-81', 'type': 'c'},
        {'cnpj': '04.252.011/0001-10', 'type': 'f'},
    ]
    data = {
        'summary': {'total': 2, 'created': 1, 'skipped': 0, 'errors': 1},
        'results': [
            {'status': 'created', 'message': 'Primeiro cadastrado'},
            {'status': 'error', 'message': 'Segundo com erro'},
        ],
    }
    with patch('app.views.register_customers_vendors', return_value=data) as register:
        response = client.post(reverse('app:customers-vendors'), {
            'customers_vendors': json.dumps(entries),
        })
    register.assert_called_once_with(entries)
    assert response.context['pending'] == [entries[1]]
    assert b'Primeiro cadastrado' in response.content
    assert b'Segundo com erro' in response.content


@pytest.mark.django_db
@pytest.mark.parametrize('payload', ['[]', '{}', 'invalid'])
def test_invalid_batch_does_not_register(client, operator, payload):
    with patch('app.views.register_customers_vendors') as register:
        response = client.post(reverse('app:customers-vendors'), {'customers_vendors': payload})
    register.assert_not_called()
    assert response.context['batch_error']


@pytest.mark.django_db
@pytest.mark.parametrize('invalid', [
    {'cnpj': '11.222.333/0001-80', 'type': 'c'},
    {'cnpj': '11.222.333/0001-81', 'type': 'x'},
    {'cnpj': '04.252.011/0001-10', 'type': 'c'},
])
def test_batch_validates_all_entries_before_registration(client, operator, invalid):
    entries = [{'cnpj': '04.252.011/0001-10', 'type': 'f'}, invalid]
    with patch('app.views.register_customers_vendors') as register:
        response = client.post(reverse('app:customers-vendors'), {'customers_vendors': json.dumps(entries)})
    register.assert_not_called()
    assert response.context['batch_error'].startswith('Cadastro 2:')
    assert response.context['pending'] == entries



def test_sanitize_entry_ignores_state_registration_sent_by_old_callers():
    from app.utils.customer_vendor.registration import sanitize_entry
    assert sanitize_entry({'cnpj': '11.222.333/0001-81', 'ie': 'isento', 'type': 'c'}) == {
        'cnpj': '11222333000181', 'type': 'c',
    }


def _response(status_code=200, payload=None):
    response = Mock(status_code=status_code)
    response.json.return_value = payload or {}
    response.raise_for_status.side_effect = (
        requests.HTTPError(f'{status_code} Error') if status_code >= 400 else None
    )
    return response


def test_ccc_lookup_sends_bearer_token_and_max_days(settings):
    from app.utils.customer_vendor.receitaws import ccc_lookup
    settings.RECEITAWS_TOKEN = 'token'
    registros = [{'uf': 'SP', 'ie': '123', 'situacao_ie': 'Habilitado'}]
    with patch('app.utils.customer_vendor.receitaws.requests.get',
               return_value=_response(payload={'status': 'OK', 'registros': registros})) as get:
        assert ccc_lookup('11222333000181') == registros
    assert get.call_args.args[0] == 'https://receitaws.com.br/v1/ccc/11222333000181/days/30'
    assert get.call_args.kwargs['headers'] == {'Authorization': 'Bearer token'}


@pytest.mark.parametrize('token, response', [
    ('', _response()),
    ('token', _response(payload={'status': 'ERROR', 'message': 'CNPJ inválido'})),
    ('token', _response(504)),
    ('token', _response(402)),
])
def test_ccc_lookup_fails_loudly(settings, token, response):
    from app.utils.customer_vendor.receitaws import ccc_lookup
    settings.RECEITAWS_TOKEN = token
    with patch('app.utils.customer_vendor.receitaws.requests.get', return_value=response):
        with pytest.raises((RuntimeError, requests.HTTPError)):
            ccc_lookup('11222333000181')


def test_state_registration_only_uses_the_company_state():
    from app.utils.customer_vendor.receitaws import state_registration
    other_state = {'uf': 'RJ', 'ie': '111', 'situacao_ie': 'Habilitado'}
    inactive = {'uf': 'SP', 'ie': '222', 'situacao_ie': 'Não Habilitado'}
    active = {'uf': 'SP', 'ie': '333', 'situacao_ie': 'HABILITADO'}
    assert state_registration([other_state], 'SP') is None
    assert state_registration([other_state, inactive], 'SP') == inactive
    assert state_registration([other_state, inactive, active], 'sp') == active


@pytest.mark.parametrize('situacao, has_cnae, expected', [
    (None, False, 0),
    (None, True, 2),
    ('Não Habilitado', True, 0),
    ('Habilitado', False, 0),
    ('Habilitado', True, 1),
])
def test_contributor_follows_the_decision_tree(situacao, has_cnae, expected):
    from app.utils.customer_vendor.receitaws import contributor
    registration = None if situacao is None else {'uf': 'SP', 'ie': '123', 'situacao_ie': situacao}
    assert contributor(registration, has_cnae) == expected


def test_cnpj_lookup_returns_main_and_secondary_cnaes(settings):
    from app.utils.customer_vendor.qive import cnpj_lookup
    settings.QIVE_API_ID = settings.QIVE_API_KEY = 'x'
    payload = {'data': {
        'situacao': 'ATIVA', 'nome': 'EMPRESA LTDA', 'uf': 'SP',
        'atividade_principal': [{'code': '41.20-4-00', 'text': 'Construção'}],
        'atividades_secundarias': [{'code': '47.44-0-99', 'text': 'Comércio'}],
    }}
    with patch('app.utils.customer_vendor.qive.requests.get', return_value=_response(payload=payload)), \
            patch('app.utils.customer_vendor.qive.format_municipality', return_value=1):
        assert cnpj_lookup('F00001', '11222333000181')['cnaes'] == ['4120400', '4744099']


def test_cnpj_lookup_without_cnae_is_an_error(settings):
    from app.utils.customer_vendor.qive import cnpj_lookup
    settings.QIVE_API_ID = settings.QIVE_API_KEY = 'x'
    with patch('app.utils.customer_vendor.qive.requests.get',
               return_value=_response(payload={'data': {'situacao': 'ATIVA'}})):
        with pytest.raises(RuntimeError, match='CNAE'):
            cnpj_lookup('F00001', '11222333000181')


@pytest.mark.django_db
def test_contributor_cnae_clean_keeps_only_digits():
    for code, digits in [('41.20-4-00', '4120400'), ('4120400', '4120400'), ('41', '41'), ('41.2', '412'),
                         ('41.20', '4120'), ('41.20-4', '41204')]:
        cnae = ContributorCnae(code=code)
        cnae.full_clean()
        assert cnae.code == digits
    for code in ('4', '41.20-4-001'):
        with pytest.raises(ValidationError):
            ContributorCnae(code=code).full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize('listed, cnaes, expected', [
    ([('41', True)], ['4120400'], True),
    ([('41', True), ('4120400', False)], ['4120400'], False),
    ([('41', True), ('4120400', False)], ['4120400', '4110700'], True),
    ([('41', True), ('412', False)], ['4120400'], False),
    ([('41', False), ('4120400', True)], ['4120400'], True),
    ([('41', True)], ['4321500'], False),
    ([], ['4120400'], False),
])
def test_contributor_cnae_covers_with_the_most_specific_code(listed, cnaes, expected):
    for code, counts in listed:
        ContributorCnae.objects.create(code=code, counts=counts)
    assert ContributorCnae.covers(cnaes) is expected


QIVE_DATA = {
    'status': 'ATIVA', 'code': 'F00001', 'shortName': 'Empresa', 'name': 'Empresa Ltda', 'type': 2,
    'mainNIF': '11.222.333/0001-81', 'zipCode': '01001000', 'streetType': 'R', 'streetName': 'Um',
    'number': '1', 'complement': '', 'districtType': 'B', 'district': 'Centro', 'stateCode': 'SP',
    'cityInternalId': 1, 'phoneNumber': '', 'email': '', 'cnaes': ['1111111', '4120400'],
}


def _register(registros):
    from app.utils.customer_vendor.registration import register_customers_vendors
    with patch('app.utils.customer_vendor.registration.execute_query',
               side_effect=[[], [('F00001', 'C00001', 'A00001')], []]), \
            patch('app.utils.customer_vendor.registration.cnpj_lookup', return_value=dict(QIVE_DATA)), \
            patch('app.utils.customer_vendor.registration.ccc_lookup', side_effect=registros), \
            patch('app.utils.customer_vendor.registration.create_new_customer_vendor') as create:
        result = register_customers_vendors([{'cnpj': '11.222.333/0001-81', 'type': 'f'}])
    return result, create


@pytest.mark.django_db
def test_registration_uses_state_registration_and_cnae_list():
    ContributorCnae.objects.create(code='4120400', counts=True)
    result, create = _register([[
        {'uf': 'RJ', 'ie': '111', 'situacao_ie': 'Habilitado'},
        {'uf': 'SP', 'ie': '222', 'situacao_ie': 'Habilitado'},
    ]])
    assert result['results'][0]['status'] == 'created'
    assert create.call_count == 3
    assert create.call_args.kwargs['stateRegister'] == '222'
    assert create.call_args.kwargs['contributor'] == 1


@pytest.mark.django_db
def test_registration_sends_inactive_state_registration_as_not_contributor():
    ContributorCnae.objects.create(code='4120400', counts=True)
    _, create = _register([[{'uf': 'SP', 'ie': '222', 'situacao_ie': 'Não Habilitado'}]])
    assert create.call_args.kwargs['stateRegister'] == '222'
    assert create.call_args.kwargs['contributor'] == 0


@pytest.mark.django_db
def test_registration_ignores_cnae_that_does_not_count():
    ContributorCnae.objects.create(code='4120400', counts=False)
    _, create = _register([[{'uf': 'SP', 'ie': '222', 'situacao_ie': 'Habilitado'}]])
    assert create.call_args.kwargs['contributor'] == 0


@pytest.mark.django_db
def test_registration_fails_when_receitaws_fails():
    result, create = _register(RuntimeError('Token da ReceitaWS não configurado.'))
    assert result['results'][0]['status'] == 'error'
    assert 'ReceitaWS' in result['results'][0]['message']
    create.assert_not_called()
