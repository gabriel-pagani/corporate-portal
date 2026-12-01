import requests
from django.conf import settings

# Defasagem máxima aceita no CCC: a IE muda pouco e o cache gasta menos cota
MAX_DAYS = 30

NOT_CONTRIBUTOR, CONTRIBUTOR, EXEMPT = 0, 1, 2


def ccc_lookup(cnpj: str, days: int = MAX_DAYS) -> list:
    """Inscrições estaduais do CNPJ (só dígitos) no Cadastro Centralizado de Contribuinte."""
    if not settings.RECEITAWS_TOKEN:
        raise RuntimeError('Token da ReceitaWS não configurado.')

    # A API responde 504 depois de 50 s quando a fonte não resolve
    r = requests.get(
        f"https://receitaws.com.br/v1/ccc/{cnpj}/days/{days}",
        headers={"Authorization": f"Bearer {settings.RECEITAWS_TOKEN}"},
        timeout=60,
    )
    r.raise_for_status()
    resp = r.json()

    if resp.get("status") == "ERROR":
        raise RuntimeError(resp.get("message"))

    return resp.get("registros") or []


def is_active(registration: dict) -> bool:
    # "Não habilitado" não começa com "HABILITAD"
    return (registration.get("situacao_ie") or "").strip().upper().startswith("HABILITAD")


def state_registration(registrations: list, uf: str):
    """A IE da UF do cadastro: a habilitada, senão a primeira da UF. IEs de outros estados não contam."""
    same_state = [r for r in registrations if (r.get("uf") or "").upper() == uf.upper() and r.get("ie")]
    return next((r for r in same_state if is_active(r)), same_state[0] if same_state else None)


def contributor(registration, has_cnae: bool) -> int:
    if registration is None:
        return EXEMPT if has_cnae else NOT_CONTRIBUTOR
    return CONTRIBUTOR if is_active(registration) and has_cnae else NOT_CONTRIBUTOR
