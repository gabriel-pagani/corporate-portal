import requests
from requests.auth import HTTPBasicAuth
from django.conf import settings

from app.utils.customer_vendor.logs import changes, log_step


CUSTOMER_VENDOR_PATH = '/api/fin/v1/CustomerVendor'

INACTIVE = 0  # registerSituation do cadastro inativo (FCFO.ATIVO = 0)

# Objetos de referência do endereço: trocados inteiros, senão sobra a descrição antiga (ex.: cityDescription)
REPLACED_ADDRESS_KEYS = ('country', 'state', 'city')


def _session() -> requests.Session:
    if not settings.RM_API_ROOT_URL or not settings.RM_USER or not settings.RM_PASSWORD:
        raise RuntimeError('Credenciais do TOTVS RM não configuradas.')

    session = requests.Session()
    session.auth = HTTPBasicAuth(settings.RM_USER, settings.RM_PASSWORD)
    session.headers.update({"Accept": "application/json"})
    return session


def _url(*parts: str) -> str:
    return '/'.join([f"{settings.RM_API_ROOT_URL.rstrip('/')}{CUSTOMER_VENDOR_PATH}", *parts])


def _merge(current: dict, new: dict) -> dict:
    """Junta `new` em `current`, campo a campo dentro dos objetos."""
    return {**current, **{
        key: _merge(current[key], value) if isinstance(value, dict) and isinstance(current.get(key), dict) else value
        for key, value in new.items()
    }}


def _updatable_fields(
    shortName: str,
    name: str,
    mainNIF: str,
    stateRegister: str,
    zipCode: str,
    streetType: str,
    streetName: str,
    number: str,
    districtType: str,
    district: str,
    stateCode: str,
    cityInternalId: str,
    phoneNumber: str,
    email: str,
    contributor: int,
) -> dict:
    """Tudo o que a atualização pode mudar no RM: os dados da Qive e da ReceitaWS, mais país e tipo de pessoa."""
    return {
        "entityType": "J",  # Pessoa jurídica
        "shortName": shortName,
        "name": name,
        "mainNIF": mainNIF,
        "stateRegister": stateRegister,
        "address": {
            "zipCode": zipCode,
            "streetType": streetType,
            "streetName": streetName,
            "number": number,
            "districtType": districtType,
            "district": district,
            "country": {
                "countryInternalId": "1",
                "countryDescription": "Brasil"
            },
            "state": {
                "stateCode": stateCode
            },
            "city": {
                "cityInternalId": cityInternalId
            },
            "communicationInformation": {
                "phoneNumber": phoneNumber,
                "email": email
            }
        },
        "contributor": contributor,
    }


def _log_response(resp):
    # O raise_for_status não leva o corpo, que é onde o RM diz o motivo da recusa
    log_step('RM respondeu', f'HTTP {resp.status_code}' + (f'\n{resp.text}' if resp.status_code >= 400 else ''))


def create_new_customer_vendor(companyId: str, code: str, type: int, **lookup):
    payload = {
        "companyId": companyId,
        "code": code,
        "companyInternalId": f"{companyId}|{code}",
        "type": type,
        "registerSituation": 1,  # Ativo
        "fuelOperationType": 3,  # Nenhum
        "complementaryFields": {
            "codcoligada": int(companyId),
            "codcfo": code
        },
        **_updatable_fields(**lookup),
    }

    log_step(f'RM: POST na coligada {companyId} ({code})', payload)
    resp = _session().post(_url(), json=payload, timeout=30)
    _log_response(resp)
    resp.raise_for_status()


def _read_and_put(companyId: str, code: str, change):
    """O PUT do RM substitui o registro inteiro: lê o registro, aplica `change` e grava de volta."""
    session = _session()
    url = _url(f"{companyId}|{code}")

    resp = session.get(url, timeout=30)
    resp.raise_for_status()

    current = resp.json()
    log_step(f'RM: cadastro antes da alteração na coligada {companyId} ({code})', current)
    new = change(current)
    log_step(f'RM: PUT na coligada {companyId} ({code}), o que muda', lambda: changes(current, new))
    resp = session.put(url, json=new, timeout=30)
    _log_response(resp)
    resp.raise_for_status()


def update_customer_vendor(companyId: str, code: str, **lookup):
    """Troca só os campos de `_updatable_fields`; o resto do registro fica como está."""
    fields = _updatable_fields(**lookup)

    def change(record):
        record = _merge(record, fields)
        record['address'].update({key: fields['address'][key] for key in REPLACED_ADDRESS_KEYS})
        return record

    _read_and_put(companyId, code, change)


def deactivate_customer_vendor(companyId: str, code: str):
    """Inativa o cadastro sem mexer em mais nada."""
    _read_and_put(companyId, code, lambda record: {**record, "registerSituation": INACTIVE})
