import re
import requests
from django.conf import settings
from app.utils.customer_vendor.formatter import (
    format_name,
    suffix_remover,
    format_zipcode,
    format_street,
    format_number,
    format_district,
    format_municipality,
    format_phone,
)


def _fetch(cnpj: str) -> dict:
    """Os dados do CNPJ como a Qive manda, sem tratamento."""
    if not settings.QIVE_API_ID or not settings.QIVE_API_KEY:
        raise RuntimeError('Credenciais da Qive não configuradas.')

    formatted_cnpj = cnpj.replace(".", "").replace("/", "").replace("-", "").strip()

    url = f"https://api.arquivei.com.br/v1/cnpj/{formatted_cnpj}"

    headers = {
        "X-API-ID": settings.QIVE_API_ID,
        "X-API-KEY": settings.QIVE_API_KEY,
        "X-Use-ApiGateway": "always",
    }

    r = requests.get(url, headers=headers, timeout=30)
    r.raise_for_status()
    resp = r.json()

    data = resp.get("data", {})

    if (isinstance(resp, dict) and resp.get("status") == "ERROR") or data.get("status") == "ERROR":
        raise RuntimeError(resp.get("message"))

    return data


def form_fields(cnpj: str) -> dict:
    """O que a Qive preenche no formulário de cadastro, já com os nomes dos campos dele."""
    data = _fetch(cnpj)
    return {
        "name": (data.get("nome") or "").strip(),
        "trade_name": (data.get("fantasia") or "").strip(),
        "zip_code": re.sub(r"\D", "", data.get("cep") or ""),
        "street": (data.get("logradouro") or "").strip().title(),
        "number": format_number(data.get("numero")),
        "district": (data.get("bairro") or "").strip().title(),
        "city": (data.get("municipio") or "").strip().title(),
        "state": (data.get("uf") or "").strip().upper(),
        "email": (data.get("email") or "").strip().lower(),
        "phone": re.sub(r"\D", "", format_phone(data.get("telefone") or "")),
    }


def cnpj_lookup(cnpj: str) -> dict:
    data = _fetch(cnpj)

    # Sem o CNAE não dá para decidir o contributor; melhor falhar que cadastrar errado
    if "atividade_principal" not in data:
        raise RuntimeError('A Qive não retornou o CNAE do CNPJ.')
    # A natureza que não contabiliza vence o CNAE: sem ela o contributor também sairia errado
    if not data.get("natureza_juridica"):
        raise RuntimeError('A Qive não retornou a natureza jurídica do CNPJ.')
    activities = (data.get("atividade_principal") or []) + (data.get("atividades_secundarias") or [])

    return {
        "status": data.get("situacao", ""),
        "shortName": suffix_remover(format_name(data.get("fantasia", ""))) if data.get("fantasia") else suffix_remover(format_name(data.get("nome", ""))),
        "name": format_name(data.get("nome", "")),
        "mainNIF": data.get("cnpj", cnpj).strip(),
        "zipCode": format_zipcode(data.get("cep", "")),
        "streetType": format_street(data.get("logradouro", ""))[0],
        "streetName": format_street(data.get("logradouro", ""))[1],
        "number": format_number(data.get("numero", "")),
        "complement": data.get("complemento", "").title().strip(),
        "districtType": format_district(data.get("bairro", ""))[0],
        "district": format_district(data.get("bairro", ""))[1],
        "stateCode": data.get("uf", "").upper().strip(),
        "cityInternalId": format_municipality(data.get("municipio", ""), data.get("uf", "")),
        "phoneNumber": format_phone(data.get("telefone", "")),
        "email": data.get("email", "").lower().strip(),
        # "206-2 - Sociedade Empresária Limitada" -> "2062"
        "legalNature": re.sub(r"\D", "", data["natureza_juridica"].split(" - ")[0]),
        "cnaes": [re.sub(r"\D", "", activity.get("code") or "") for activity in activities],
    }
