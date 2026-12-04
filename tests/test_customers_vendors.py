from unittest.mock import Mock, patch
import json

import pytest
import requests
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from app.models import ContributorCnae, ContributorLegalNature, ContributorState, User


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
    with patch('app.views.customers_vendors.register_customers_vendors') as register:
        assert client.get(url).status_code == 403
        assert client.post(url, {'cnpj': '123'}).status_code == 403
        register.assert_not_called()
    assert url.encode() not in client.get(reverse('app:home')).content


@pytest.mark.django_db
@pytest.mark.parametrize('status', ['created', 'updated', 'deactivated', 'error'])
def test_registration_shows_service_message(client, operator, status):
    entry = {'cnpj': '11.222.333/0001-81', 'type': 'a'}
    data = {
        'summary': {'total': 1, 'created': 0, 'updated': 0, 'deactivated': 0, 'errors': 0},
        'results': [{'cnpj': entry['cnpj'], 'status': status, 'message': 'Mensagem do cadastro <teste>'}],
    }
    with patch('app.views.customers_vendors.register_customers_vendors', return_value=data) as register:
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
    with patch('app.views.customers_vendors.register_customers_vendors') as register:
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
        'summary': {'total': 2, 'created': 1, 'updated': 0, 'errors': 1},
        'results': [
            {'status': 'created', 'message': 'Primeiro cadastrado'},
            {'status': 'error', 'message': 'Segundo com erro'},
        ],
    }
    with patch('app.views.customers_vendors.register_customers_vendors', return_value=data) as register:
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
    with patch('app.views.customers_vendors.register_customers_vendors') as register:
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
    with patch('app.views.customers_vendors.register_customers_vendors') as register:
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
        'natureza_juridica': '206-2 - Sociedade Empresária Limitada',
        'atividade_principal': [{'code': '41.20-4-00', 'text': 'Construção'}],
        'atividades_secundarias': [{'code': '47.44-0-99', 'text': 'Comércio'}],
    }}
    with patch('app.utils.customer_vendor.qive.requests.get', return_value=_response(payload=payload)), \
            patch('app.utils.customer_vendor.qive.format_municipality', return_value=1):
        data = cnpj_lookup('11222333000181')
    assert data['cnaes'] == ['4120400', '4744099']
    assert data['legalNature'] == '2062'


def test_cnpj_lookup_without_legal_nature_is_an_error(settings):
    from app.utils.customer_vendor.qive import cnpj_lookup
    settings.QIVE_API_ID = settings.QIVE_API_KEY = 'x'
    payload = {'data': {'situacao': 'ATIVA', 'atividade_principal': [{'code': '41.20-4-00'}]}}
    with patch('app.utils.customer_vendor.qive.requests.get', return_value=_response(payload=payload)):
        with pytest.raises(RuntimeError, match='natureza jurídica'):
            cnpj_lookup('11222333000181')


def test_cnpj_lookup_without_cnae_is_an_error(settings):
    from app.utils.customer_vendor.qive import cnpj_lookup
    settings.QIVE_API_ID = settings.QIVE_API_KEY = 'x'
    with patch('app.utils.customer_vendor.qive.requests.get',
               return_value=_response(payload={'data': {'situacao': 'ATIVA'}})):
        with pytest.raises(RuntimeError, match='CNAE'):
            cnpj_lookup('11222333000181')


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


@pytest.mark.django_db
def test_contributor_legal_nature_clean_keeps_only_digits():
    for code, digits in [('206-2', '2062'), ('2', '2'), ('20', '20'), ('206', '206')]:
        nature = ContributorLegalNature(code=code)
        nature.full_clean()
        assert nature.code == digits
    for code in ('', '206-22'):
        with pytest.raises(ValidationError):
            ContributorLegalNature(code=code).full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize('listed, nature, expected', [
    ([('2', True), ('3', False)], '3069', '3'),
    ([('2', True), ('2135', False)], '2135', '2135'),
    ([('2', True), ('2135', False)], '2062', '2'),
    ([('2', True)], '1015', None),
])
def test_contributor_legal_nature_matches_the_most_specific_code(listed, nature, expected):
    for code, counts in listed:
        ContributorLegalNature.objects.create(code=code, counts=counts)
    match = ContributorLegalNature.match(nature)
    assert (match.code if match else None) == expected


QIVE_DATA = {
    'status': 'ATIVA', 'shortName': 'Empresa', 'name': 'Empresa Ltda',
    'mainNIF': '11.222.333/0001-81', 'zipCode': '01001000', 'streetType': 'R', 'streetName': 'Um',
    'number': '1', 'complement': '', 'districtType': 'B', 'district': 'Centro', 'stateCode': 'SP',
    'cityInternalId': 1, 'phoneNumber': '', 'email': '', 'cnaes': ['1111111', '4120400'],
    'legalNature': '2062',
}


NEW_CODES = [('F00001', 'C00001', 'A00001')]


def _register(registros, queries=None, type_='f', with_update=False):
    """Roda o cadastro com o RM simulado; `queries` são as respostas do execute_query, em ordem."""
    from app.utils.customer_vendor.registration import register_customers_vendors
    with patch('app.utils.customer_vendor.registration.execute_query',
               side_effect=queries or [[], NEW_CODES, []]) as query, \
            patch('app.utils.customer_vendor.registration.cnpj_lookup', return_value=dict(QIVE_DATA)), \
            patch('app.utils.customer_vendor.registration.ccc_lookup', side_effect=registros), \
            patch('app.utils.customer_vendor.registration.create_new_customer_vendor') as create, \
            patch('app.utils.customer_vendor.registration.update_customer_vendor') as update:
        result = register_customers_vendors([{'cnpj': '11.222.333/0001-81', 'type': type_}])
    assert not query.side_effect or not list(query.side_effect), 'sobrou resposta do execute_query'
    return (result, create, update) if with_update else (result, create)


@pytest.mark.django_db
def test_registration_summary_reports_the_total_time():
    with patch('app.utils.customer_vendor.registration.monotonic', side_effect=[100.0, 112.3456]):
        result, _ = _register(SP_ACTIVE)
    assert result['summary']['seconds'] == 12.35


@pytest.mark.django_db
def test_registration_refuses_cnpj_with_more_than_one_record_in_a_company():
    # Um cadastro por contrato (CDC, Finame): o RM recusa alterar, e o nome do contrato não pode virar o da Receita
    existing = [(1, 'F01286'), (1, 'F07443'), (5, 'F01286'), (6, 'F01286')]
    from app.utils.customer_vendor.registration import register_customers_vendors
    with patch('app.utils.customer_vendor.registration.execute_query', side_effect=[existing]), \
            patch('app.utils.customer_vendor.registration.cnpj_lookup') as qive, \
            patch('app.utils.customer_vendor.registration.update_customer_vendor') as update:
        result = register_customers_vendors([{'cnpj': '11.222.333/0001-81', 'type': 'f'}])
    assert result['results'][0]['status'] == 'error'
    assert 'mais de um cadastro na mesma coligada (1: 2)' in result['results'][0]['message']
    qive.assert_not_called()
    update.assert_not_called()


@pytest.mark.django_db
def test_registration_fits_the_complement_in_the_fcfo_column():
    from app.utils.customer_vendor.registration import register_customers_vendors
    long = 'Andar T I Sl S101 A S1602       T Ii Sl C101 A C1602      Tiii Sl N101 A N1602'
    with patch('app.utils.customer_vendor.registration.execute_query', side_effect=[[], NEW_CODES, []]) as query, \
            patch('app.utils.customer_vendor.registration.cnpj_lookup', return_value={**QIVE_DATA, 'complement': long}), \
            patch('app.utils.customer_vendor.registration.ccc_lookup', side_effect=SP_ACTIVE), \
            patch('app.utils.customer_vendor.registration.create_new_customer_vendor'):
        register_customers_vendors([{'cnpj': '11.222.333/0001-81', 'type': 'f'}])
    # FCFO.COMPLEMENTO é varchar(60): os espaços repetidos saem e o resto é cortado
    complement = query.call_args.args[1][1]
    assert complement == 'Andar T I Sl S101 A S1602 T Ii Sl C101 A C1602 Tiii Sl N101 A N1602'[:60]


@pytest.mark.django_db
def test_registration_uses_state_registration_and_cnae_list():
    ContributorCnae.objects.create(code='4120400', counts=True)
    ContributorLegalNature.objects.create(code='2', counts=True)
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
@pytest.mark.parametrize('listed', [[], [('3', False)], [('2', False)], [('2', True), ('206', False)]])
def test_registration_legal_nature_without_a_record_that_counts_beats_the_cnae(listed):
    # Natureza 2062: sem cadastro (só o 3) ou desmarcada é não contribuinte, mesmo com CNAE e IE ativa
    ContributorCnae.objects.create(code='4120400', counts=True)
    for code, counts in listed:
        ContributorLegalNature.objects.create(code=code, counts=counts)
    _, create = _register(SP_ACTIVE)
    assert create.call_args.kwargs['stateRegister'] == '222'
    assert create.call_args.kwargs['contributor'] == 0


@pytest.mark.django_db
def test_registration_lets_the_cnae_decide_when_the_legal_nature_counts():
    ContributorCnae.objects.create(code='4120400', counts=True)
    ContributorLegalNature.objects.create(code='2', counts=True)
    _, create = _register(SP_ACTIVE)
    assert create.call_args.kwargs['contributor'] == 1


@pytest.mark.django_db
@pytest.mark.parametrize('listed, expected', [
    ([], 2),
    ([('RJ', False)], 2),
    ([('SP', True)], 2),
    ([('SP', False)], 0),
])
def test_registration_exempt_depends_on_the_state(listed, expected):
    # Sem IE na UF (SP) e com CNAE: isento, salvo se a UF estiver cadastrada sem aceitar isento
    ContributorCnae.objects.create(code='4120400', counts=True)
    ContributorLegalNature.objects.create(code='2', counts=True)
    for code, accepts in listed:
        ContributorState.objects.create(code=code, accepts_exempt=accepts)
    _, create = _register([[]])
    assert create.call_args.kwargs['contributor'] == expected


@pytest.mark.django_db
def test_contributor_state_accepts_only_known_states():
    ContributorState(code='SP').full_clean()
    with pytest.raises(ValidationError):
        ContributorState(code='XX').full_clean()


@pytest.mark.django_db
def test_registration_ignores_cnae_that_does_not_count():
    ContributorCnae.objects.create(code='4120400', counts=False)
    _, create = _register([[{'uf': 'SP', 'ie': '222', 'situacao_ie': 'Habilitado'}]])
    assert create.call_args.kwargs['contributor'] == 0


@pytest.mark.django_db
def test_registration_fails_when_receitaws_fails():
    # Falha antes de reservar código: só a consulta de existência roda
    result, create = _register(RuntimeError('Token da ReceitaWS não configurado.'), queries=[[]])
    assert result['results'][0]['status'] == 'error'
    assert 'ReceitaWS' in result['results'][0]['message']
    create.assert_not_called()


SP_ACTIVE = [[{'uf': 'SP', 'ie': '222', 'situacao_ie': 'Habilitado'}]]


def _saved(mock):
    return [(c.kwargs['companyId'], c.kwargs['code'], c.kwargs.get('type')) for c in mock.call_args_list]


@pytest.mark.django_db
def test_registration_creates_new_cnpj_with_the_same_next_code_everywhere():
    result, create, update = _register(SP_ACTIVE, type_='c', with_update=True)
    assert result['results'][0]['status'] == 'created'
    assert result['summary']['created'] == 1
    assert _saved(create) == [('1', 'C00001', 1), ('5', 'C00001', 1), ('6', 'C00001', 1)]
    update.assert_not_called()


@pytest.mark.django_db
def test_registration_starts_a_series_without_codes_at_00001():
    # A FCFO não tem nenhum código A: a consulta do próximo código devolve NULL para essa série
    result, create = _register(SP_ACTIVE, queries=[[], [('F25131', 'C18268', None)], []], type_='a')
    assert result['results'][0]['status'] == 'created'
    assert _saved(create) == [('1', 'A00001', 3), ('5', 'A00001', 3), ('6', 'A00001', 3)]


@pytest.mark.django_db
def test_registration_updates_cnpj_registered_in_every_company():
    existing = [(1, 'C00010'), (5, 'C00010'), (6, 'C00010')]
    result, create, update = _register(SP_ACTIVE, queries=[existing, []], with_update=True)
    assert result['results'][0]['status'] == 'updated'
    assert result['results'][0]['codcfo'] == 'C00010'
    assert result['summary']['updated'] == 1
    assert _saved(update) == [('1', 'C00010', None), ('5', 'C00010', None), ('6', 'C00010', None)]
    assert update.call_args.kwargs['stateRegister'] == '222'
    create.assert_not_called()


@pytest.mark.django_db
def test_registration_creates_missing_companies_with_the_existing_code_when_free():
    result, create, update = _register(SP_ACTIVE, queries=[[(1, 'C00010')], [], [], []], with_update=True)
    assert result['results'][0]['status'] == 'updated'
    assert _saved(update) == [('1', 'C00010', None)]
    assert _saved(create) == [('5', 'C00010', 1), ('6', 'C00010', 1)]


@pytest.mark.django_db
def test_registration_uses_next_code_where_the_existing_code_belongs_to_another_cnpj():
    queries = [[(1, 'C00010 ')], [(1,)], [('F00099', 'C00099', 'A00099')], [], []]
    result, create, _ = _register(SP_ACTIVE, queries=queries, type_='c', with_update=True)
    assert _saved(create) == [('5', 'C00099', 1), ('6', 'C00010', 1)]
    assert result['results'][0]['codcfo'] == 'C00010, C00099'


@pytest.mark.django_db
def test_registration_keeps_each_company_code():
    queries = [[(1, 'C00010'), (5, 'A00007')], [], []]
    result, create, update = _register(SP_ACTIVE, queries=queries, type_='f', with_update=True)
    assert _saved(update) == [('1', 'C00010', None), ('5', 'A00007', None)]
    assert _saved(create) == [('6', 'C00010', 1)]
    assert 'C00010, A00007' in result['results'][0]['message']


LOOKUP_FIELDS = {
    'shortName': 'Empresa', 'name': 'Empresa Ltda', 'mainNIF': '11.222.333/0001-81', 'stateRegister': '222',
    'zipCode': '01001000', 'streetType': 'R', 'streetName': 'Um', 'number': '1', 'districtType': 'B',
    'district': 'Centro', 'stateCode': 'SP', 'cityInternalId': '10', 'phoneNumber': '', 'email': '',
    'contributor': 1,
}


@pytest.fixture
def rm_session(settings):
    settings.RM_API_ROOT_URL, settings.RM_USER, settings.RM_PASSWORD = 'http://rm/', 'u', 'p'
    session = Mock()
    session.post.return_value = session.put.return_value = _response()
    with patch('app.utils.customer_vendor.rm.requests.Session', return_value=session):
        yield session


def test_update_customer_vendor_only_changes_the_updatable_fields(rm_session):
    from app.utils.customer_vendor.rm import update_customer_vendor
    current = {
        'companyId': '1', 'code': 'C00001', 'companyInternalId': '1|C00001', 'type': 1, 'entityType': 'F',
        'registerSituation': 0, 'fuelOperationType': 1, 'complementaryFields': {'codcoligada': 1, 'x': 'y'},
        'name': 'Antigo', 'stateRegister': '111', 'contributor': 0,
        'listOfContacts': [{'contactInformationName': 'Fulano'}],
        'address': {
            'complement': 'Sala 1', 'country': {'countryInternalId': '2', 'countryDescription': 'Argentina'},
            'state': {'stateCode': 'RJ'}, 'city': {'cityInternalId': '9', 'cityDescription': 'Antiga'},
            'communicationInformation': {'phoneNumber': '1', 'dedicadedFax': 0, 'contactName': 'Fulano'},
        },
    }
    rm_session.get.return_value = _response(payload=current)
    update_customer_vendor(companyId='1', code='C00001', **LOOKUP_FIELDS)

    url = 'http://rm/api/fin/v1/CustomerVendor/1|C00001'
    assert rm_session.get.call_args.args[0] == url
    assert rm_session.put.call_args.args[0] == url
    sent = rm_session.put.call_args.kwargs['json']
    # Os dados da consulta prevalecem, mesmo vazios
    assert (sent['name'], sent['stateRegister'], sent['contributor']) == ('Empresa Ltda', '222', 1)
    assert sent['address']['communicationInformation'] == {
        'phoneNumber': '', 'dedicadedFax': 0, 'contactName': 'Fulano', 'email': '',
    }
    # País, UF e cidade trocados inteiros, sem sobrar a descrição antiga
    assert sent['address']['city'] == {'cityInternalId': '10'}
    assert sent['address']['state'] == {'stateCode': 'SP'}
    assert sent['address']['country'] == {'countryInternalId': '1', 'countryDescription': 'Brasil'}
    assert sent['entityType'] == 'J'
    # Nada além disso muda nem aparece
    lookup_keys = {'entityType', 'shortName', 'name', 'mainNIF', 'stateRegister', 'address', 'contributor'}
    assert {k: v for k, v in sent.items() if k not in lookup_keys} == {
        k: v for k, v in current.items() if k not in lookup_keys
    }
    assert set(sent) == set(current) | lookup_keys
    assert sent['address']['complement'] == 'Sala 1'
    rm_session.post.assert_not_called()


def test_create_customer_vendor_sends_the_fixed_fields(rm_session):
    from app.utils.customer_vendor.rm import create_new_customer_vendor
    create_new_customer_vendor(companyId='5', code='F00002', type=2, **LOOKUP_FIELDS)
    assert rm_session.post.call_args.args[0] == 'http://rm/api/fin/v1/CustomerVendor'
    sent = rm_session.post.call_args.kwargs['json']
    assert (sent['companyInternalId'], sent['type'], sent['registerSituation']) == ('5|F00002', 2, 1)
    assert sent['complementaryFields'] == {'codcoligada': 5, 'codcfo': 'F00002'}
    assert sent['address']['country'] == {'countryInternalId': '1', 'countryDescription': 'Brasil'}
    assert sent['address']['state'] == {'stateCode': 'SP'}
    assert (sent['entityType'], sent['stateRegister']) == ('J', '222')


def test_update_customer_vendor_logs_what_changes(rm_session, caplog):
    import logging
    from app.utils.customer_vendor.rm import update_customer_vendor
    caplog.set_level(logging.DEBUG, logger='app.customer_vendor')
    rm_session.get.return_value = _response(payload={
        'name': 'Antigo', 'address': {'city': {'cityInternalId': '9', 'cityDescription': 'Antiga'}},
    })
    update_customer_vendor(companyId='1', code='C00001', **LOOKUP_FIELDS)
    assert 'RM: cadastro antes da alteração na coligada 1 (C00001)' in caplog.text
    assert '"cityDescription": "Antiga"' in caplog.text
    assert 'RM: PUT na coligada 1 (C00001)' in caplog.text
    assert "name: 'Antigo' -> 'Empresa Ltda'" in caplog.text
    assert "address.city.cityDescription: 'Antiga' -> None" in caplog.text


def test_rm_error_logs_the_response_body(rm_session, caplog):
    import logging
    from app.utils.customer_vendor.rm import update_customer_vendor
    caplog.set_level(logging.DEBUG, logger='app.customer_vendor')
    rm_session.get.return_value = _response(payload={'name': 'Antigo'})
    rm_session.put.return_value = _response(400)
    rm_session.put.return_value.text = '{"message": "Campo inválido"}'
    with pytest.raises(requests.HTTPError):
        update_customer_vendor(companyId='1', code='C00001', **LOOKUP_FIELDS)
    assert 'HTTP 400' in caplog.text and 'Campo inválido' in caplog.text


@pytest.mark.django_db
def test_registration_logs_each_step(caplog):
    import logging
    ContributorCnae.objects.create(code='41', counts=True)
    ContributorLegalNature.objects.create(code='2', counts=True)
    caplog.set_level(logging.DEBUG, logger='app.customer_vendor')
    _register(SP_ACTIVE)
    titles = [record.args[0] for record in caplog.records if record.name == 'app.customer_vendor']
    assert titles == [
        'Cadastros na FCFO (coligada: CODCFO)', 'Qive (cnpj_lookup)', 'Situação na Receita: ATIVA',
        'ReceitaWS (ccc_lookup)', 'IE da UF SP (state_registration)', 'CNAEs (ContributorCnae.covers)',
        'Natureza jurídica (ContributorLegalNature.match)', 'Contribuinte (contributor)', 'Campos para o RM', 'CODCFO por coligada (company_codes)', 'FCFO atualizada',
    ]
    assert '"41": true' in caplog.text
    assert '1 - Contribuinte' in caplog.text


def test_log_step_does_nothing_while_the_log_is_off():
    from app.utils.customer_vendor.logs import log_step
    value = Mock()
    log_step('etapa', value)
    value.assert_not_called()


def _register_with_status(status, existing):
    """Cadastro com a situação da Receita trocada; devolve o resultado e os mocks do RM e da ReceitaWS."""
    from app.utils.customer_vendor.registration import register_customers_vendors
    with patch('app.utils.customer_vendor.registration.execute_query', side_effect=[existing, NEW_CODES, []]), \
            patch('app.utils.customer_vendor.registration.cnpj_lookup', return_value={**QIVE_DATA, 'status': status}), \
            patch('app.utils.customer_vendor.registration.ccc_lookup', side_effect=SP_ACTIVE) as ccc, \
            patch('app.utils.customer_vendor.registration.create_new_customer_vendor') as create, \
            patch('app.utils.customer_vendor.registration.update_customer_vendor') as update, \
            patch('app.utils.customer_vendor.registration.deactivate_customer_vendor') as deactivate:
        result = register_customers_vendors([{'cnpj': '11.222.333/0001-81', 'type': 'c'}])
    return result, {'ccc': ccc, 'create': create, 'update': update, 'deactivate': deactivate}


@pytest.mark.django_db
def test_registration_deactivates_existing_cnpj_that_is_closed():
    result, mocks = _register_with_status('Baixada', [(1, 'C00010'), (5, 'A00007')])
    assert result['results'][0]['status'] == 'deactivated'
    assert result['results'][0]['codcfo'] == 'C00010, A00007'
    assert result['summary']['deactivated'] == 1
    assert [(c.kwargs['companyId'], c.kwargs['code']) for c in mocks['deactivate'].call_args_list] == [
        ('1', 'C00010'), ('5', 'A00007'),
    ]
    # Só inativa: não consulta a ReceitaWS, não atualiza e não cria na coligada que falta
    for name in ('ccc', 'create', 'update'):
        mocks[name].assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize('status, existing', [
    ('BAIXADA', []),
    ('SUSPENSA', [(1, 'C00010')]),
    ('INAPTA', [(1, 'C00010')]),
    ('NULA', [(1, 'C00010')]),
])
def test_registration_errors_on_other_irregular_situations(status, existing):
    result, mocks = _register_with_status(status, existing)
    assert result['results'][0]['status'] == 'error'
    assert 'situação irregular' in result['results'][0]['message']
    for mock in mocks.values():
        mock.assert_not_called()


def test_deactivate_customer_vendor_only_changes_the_situation(rm_session):
    from app.utils.customer_vendor.rm import deactivate_customer_vendor
    current = {'companyId': '1', 'code': 'C00001', 'registerSituation': 1, 'name': 'Empresa',
               'address': {'city': {'cityInternalId': '9'}}, 'listOfContacts': [{'contactInformationName': 'Fulano'}]}
    rm_session.get.return_value = _response(payload=current)
    deactivate_customer_vendor(companyId='1', code='C00001')
    assert rm_session.put.call_args.args[0] == 'http://rm/api/fin/v1/CustomerVendor/1|C00001'
    assert rm_session.put.call_args.kwargs['json'] == {**current, 'registerSituation': 0}


def _entries(count):
    # O limite é conferido antes da validação, então o CNPJ não precisa ser válido
    return [{'cnpj': str(index), 'type': 'c'} for index in range(count)]


@pytest.mark.django_db
def test_api_rejects_more_than_ten_cnpjs(client, settings):
    settings.API_TOKEN = 'token'
    url = reverse('app:customers-vendors-api')
    data = {'summary': {'total': 10, 'created': 10, 'updated': 0, 'deactivated': 0, 'errors': 0}, 'results': []}
    with patch('app.views.customers_vendors.register_customers_vendors', return_value=data) as register:
        too_many = client.post(url, json.dumps(_entries(11)), content_type='application/json', HTTP_X_API_KEY='token')
        register.assert_not_called()
        ok = client.post(url, json.dumps(_entries(10)), content_type='application/json', HTTP_X_API_KEY='token')
    assert too_many.status_code == 400
    assert too_many.json()['detail'] == 'Envie no máximo 10 CNPJs por requisição.'
    assert ok.status_code == 200
    register.assert_called_once()


@pytest.mark.django_db
def test_screen_rejects_more_than_ten_cnpjs_and_keeps_the_list(client, operator):
    entries = _entries(11)
    with patch('app.views.customers_vendors.register_customers_vendors') as register:
        response = client.post(reverse('app:customers-vendors'), {'customers_vendors': json.dumps(entries)})
    register.assert_not_called()
    assert response.context['batch_error'] == 'Cadastre no máximo 10 CNPJs por vez.'
    assert response.context['pending'] == entries
    assert b'data-max-entries="10"' in response.content


@pytest.mark.django_db
def test_registration_result_carries_name_situation_and_contributor():
    ContributorCnae.objects.create(code='4120400', counts=True)
    ContributorLegalNature.objects.create(code='2', counts=True)
    result, _ = _register(SP_ACTIVE)
    item = result['results'][0]
    assert (item['name'], item['situation'], item['contributor']) == ('Empresa Ltda', 'ATIVA', 'Contribuinte')


def _dry_run(status, existing):
    from app.utils.customer_vendor.registration import register_customer_vendor
    with patch('app.utils.customer_vendor.registration.execute_query', side_effect=[existing]) as query, \
            patch('app.utils.customer_vendor.registration.cnpj_lookup', return_value={**QIVE_DATA, 'status': status}), \
            patch('app.utils.customer_vendor.registration.ccc_lookup', side_effect=SP_ACTIVE), \
            patch('app.utils.customer_vendor.registration.create_new_customer_vendor') as create, \
            patch('app.utils.customer_vendor.registration.update_customer_vendor') as update, \
            patch('app.utils.customer_vendor.registration.deactivate_customer_vendor') as deactivate:
        result = register_customer_vendor('11222333000181', 'c', dry_run=True)
    # Só a consulta dos cadastros na FCFO: nenhum UPDATE e nenhuma chamada de gravação no RM
    assert query.call_count == 1
    for mock in (create, update, deactivate):
        mock.assert_not_called()
    return result


@pytest.mark.django_db
@pytest.mark.parametrize('existing, action, codcfo', [([], 'cadastrado', ''), ([(1, 'C00010')], 'atualizado', 'C00010')])
def test_registration_dry_run_classifies_without_writing(existing, action, codcfo):
    ContributorCnae.objects.create(code='4120400', counts=True)
    ContributorLegalNature.objects.create(code='2', counts=True)
    result = _dry_run('ATIVA', existing)
    assert result['status'] == 'simulated' and result['codcfo'] == codcfo
    assert (result['name'], result['situation'], result['contributor']) == ('Empresa Ltda', 'ATIVA', 'Contribuinte')
    assert f'seria {action}' in result['message']


@pytest.mark.django_db
def test_registration_dry_run_does_not_deactivate_a_closed_cnpj():
    result = _dry_run('BAIXADA', [(1, 'C00010')])
    assert result['status'] == 'simulated' and 'seria inativado' in result['message']
    assert result['situation'] == 'BAIXADA'


@pytest.mark.django_db
def test_irregular_situation_error_carries_name_and_situation():
    from app.utils.customer_vendor.registration import RegistrationError, register_customer_vendor
    with patch('app.utils.customer_vendor.registration.execute_query', side_effect=[[]]), \
            patch('app.utils.customer_vendor.registration.cnpj_lookup', return_value={**QIVE_DATA, 'status': 'INAPTA'}):
        with pytest.raises(RegistrationError) as error:
            register_customer_vendor('11222333000181', 'c')
    assert error.value.info == {'name': 'Empresa Ltda', 'situation': 'INAPTA'}
