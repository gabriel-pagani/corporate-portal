import re
from collections import Counter
from time import monotonic
from app.utils.customer_vendor.connection import execute_query
from app.utils.customer_vendor.logs import log_step
from app.models import ContributorCnae, ContributorLegalNature, ContributorState
from app.utils.customer_vendor.qive import cnpj_lookup
from app.utils.customer_vendor.receitaws import EXEMPT, MAX_DAYS, NOT_CONTRIBUTOR, ccc_lookup, contributor, state_registration
from app.utils.customer_vendor.rm import create_new_customer_vendor, deactivate_customer_vendor, update_customer_vendor
from app.utils.customer_vendor.validator import is_valid_cnpj


COMPANY_IDS = ('1', '5', '6')

# Cada CNPJ leva alguns segundos (Qive, ReceitaWS, RM) e o nginx desiste da requisição em 60 s
MAX_ENTRIES = 10

CONTRIBUTOR_LABELS = {0: 'Não contribuinte', 1: 'Contribuinte', 2: 'Isento'}

TYPE_LABELS = {
    'c': 'cliente',
    'f': 'fornecedor',
    'a': 'cliente/fornecedor',
}

NEXT_CODE_QUERY = """
    SELECT
        'F' + RIGHT('00000' + CAST((CAST(SUBSTRING((SELECT TOP 1 CODCFO FROM FCFO WHERE CODCFO LIKE 'F%' AND CODCOLIGADA in (1,5,6) ORDER BY CODCFO DESC), 2, 5) AS INT) + 1) AS VARCHAR), 5) AS COD_FOR,
        'C' + RIGHT('00000' + CAST((CAST(SUBSTRING((SELECT TOP 1 CODCFO FROM FCFO WHERE CODCFO LIKE 'C%' AND CODCOLIGADA in (1,5,6) ORDER BY CODCFO DESC), 2, 5) AS INT) + 1) AS VARCHAR), 5) AS COD_CLI,
        'A' + RIGHT('00000' + CAST((CAST(SUBSTRING((SELECT TOP 1 CODCFO FROM FCFO WHERE CODCFO LIKE 'A%' AND CODCOLIGADA in (1,5,6) ORDER BY CODCFO DESC), 2, 5) AS INT) + 1) AS VARCHAR), 5) AS COD_CLIFOR
"""


class RegistrationError(RuntimeError):
    """Erro depois da consulta à Qive: leva a razão social e a situação para o relatório do comando."""

    def __init__(self, message: str, info: dict):
        super().__init__(message)
        self.info = info


def format_cnpj(cnpj: str) -> str:
    return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"


def sanitize_entry(entry: dict) -> dict:
    """Normaliza e valida um item da lista, replicando as regras de `add_cnpj_to_list`."""
    raw_cnpj = str(entry.get('cnpj') or '').strip()
    cnpj = re.sub(r"\D", "", raw_cnpj)

    type_ = str(entry.get('type') or '').strip().lower()

    if not cnpj:
        raise ValueError('Campo "cnpj" obrigatório!')

    if not re.fullmatch(r'(?:[0-9]{14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2})', raw_cnpj) or not is_valid_cnpj(cnpj):
        raise ValueError('Cnpj inválido!')

    if type_ not in TYPE_LABELS:
        raise ValueError('Campo "type" deve ser "c" (cliente), "f" (fornecedor) ou "a" (ambos).')

    return {'cnpj': cnpj, 'type': type_}


def customer_vendor_type(code: str) -> int:
    # 1 = Cliente | 2 = Fornecedor | 3 = Ambos, pelo prefixo do CODCFO; só vale para o cadastro novo
    return {'C': 1, 'F': 2}.get(code[:1].upper(), 3)


def next_code(type_: str) -> str:
    cod_for, cod_cli, cod_clifor = execute_query(NEXT_CODE_QUERY)[0]
    # A consulta devolve NULL para a série que ainda não tem nenhum código (hoje, a A)
    return {'f': cod_for, 'c': cod_cli, 'a': cod_clifor}[type_] or f'{type_.upper()}00001'


def company_codes(existing: dict, type_: str) -> dict:
    """CODCFO de cada coligada: o que ela já tem; senão o do CNPJ em outra coligada, se estiver livre; senão o próximo."""
    preferred = next((existing[company_id] for company_id in COMPANY_IDS if company_id in existing), None)
    new_code = None
    codes = {}
    for company_id in COMPANY_IDS:
        if company_id in existing:
            codes[company_id] = existing[company_id]
        elif preferred and not execute_query(
            "SELECT 1 FROM FCFO WHERE CODCOLIGADA = ? AND CODCFO = ?", (company_id, preferred),
        ):
            codes[company_id] = preferred
        else:
            new_code = new_code or next_code(type_)
            codes[company_id] = new_code
    return codes


def register_customer_vendor(cnpj: str, type_: str, days: int = MAX_DAYS, dry_run: bool = False) -> dict:
    """Cadastra o CNPJ nas coligadas, ou atualiza onde ele já existe. Retorna o resultado da operação.

    Com `dry_run`, só classifica: consulta Qive e ReceitaWS, mas não grava nada no RM.
    """
    formatted_cnpj = format_cnpj(cnpj)
    label = TYPE_LABELS[type_]

    rows = execute_query(
        "SELECT CODCOLIGADA, CODCFO FROM FCFO WHERE CODCOLIGADA IN (1,5,6) AND CGCCFO = ?",
        (formatted_cnpj,),
    )
    # Há CNPJ com um cadastro por contrato (CDC, Finame): o RM recusa alterar, e o nome do contrato se perderia
    per_company = Counter(str(company_id) for company_id, _ in rows)
    repeated = ', '.join(f'{company_id}: {count}' for company_id, count in sorted(per_company.items()) if count > 1)
    if repeated:
        log_step('Cadastros na FCFO (coligada: CODCFO)', [f'{company_id}|{code.strip()}' for company_id, code in rows])
        raise RuntimeError(f'CNPJ com mais de um cadastro na mesma coligada ({repeated}): acerte no RM.')
    existing = {str(company_id): code.strip() for company_id, code in rows}
    log_step('Cadastros na FCFO (coligada: CODCFO)', existing or 'Nenhum: cadastro novo.')

    data = cnpj_lookup(cnpj=cnpj)
    log_step('Qive (cnpj_lookup)', data)
    status = data['status'].upper()
    info = {'name': data['name'], 'situation': status}

    # Baixada é definitiva: o cadastro existente só é inativado, sem gastar consulta da ReceitaWS
    if status == 'BAIXADA' and existing:
        log_step(f'Situação na Receita: {status}', 'Já existe no RM: só inativa.')
        codcfo = ', '.join(dict.fromkeys(existing.values()))
        if dry_run:
            return {'cnpj': formatted_cnpj, 'status': 'simulated', 'codcfo': codcfo, **info,
                    'message': 'Simulação: seria inativado, nada foi gravado.'}
        for company_id, code in existing.items():
            deactivate_customer_vendor(companyId=company_id, code=code)
        return {
            'cnpj': formatted_cnpj,
            'status': 'deactivated',
            'message': f'O cadastro {formatted_cnpj} foi inativado porque o CNPJ está baixado na Receita! CODCFO: {codcfo}',
            'codcfo': codcfo,
            **info,
        }

    if status != 'ATIVA':
        log_step(f'Situação na Receita: {status}', 'Irregular: para aqui.')
        raise RegistrationError('CNPJ com situação irregular', info)
    log_step(f'Situação na Receita: {status}', 'Segue para a ReceitaWS.')

    # Consultado só depois da situação, para não gastar cota da ReceitaWS com CNPJ irregular
    registrations = ccc_lookup(cnpj, days)
    log_step('ReceitaWS (ccc_lookup)', registrations)
    registration = state_registration(registrations, data['stateCode'])
    log_step(f"IE da UF {data['stateCode']} (state_registration)", registration or 'Sem IE nessa UF.')

    matched = ContributorCnae.matches(data['cnaes'])
    has_cnae = ContributorCnae.covers(data['cnaes'], matched)
    log_step('CNAEs (ContributorCnae.covers)', {
        'cnaes_do_cnpj': data['cnaes'], 'cadastrados_que_casam': matched, 'covers': has_cnae,
    })
    nature = ContributorLegalNature.match(data['legalNature'])
    log_step('Natureza jurídica (ContributorLegalNature.match)', {
        'natureza_do_cnpj': data['legalNature'],
        'cadastro_que_casa': {nature.code: nature.counts} if nature else None,
    })
    data['stateRegister'] = registration['ie'] if registration else ''
    # Só a natureza cadastrada que contabiliza deixa o CNAE decidir; sem cadastro ou desmarcada, vence o CNAE
    data['contributor'] = contributor(registration, has_cnae) if nature and nature.counts else NOT_CONTRIBUTOR
    if data['contributor'] == EXEMPT:
        accepts = ContributorState.accepts(data['stateCode'])
        log_step(f"UF {data['stateCode']} aceita isento? (ContributorState.accepts)", 'Sim.' if accepts else 'Não: vira não contribuinte.')
        if not accepts:
            data['contributor'] = NOT_CONTRIBUTOR
    log_step('Contribuinte (contributor)', f"{data['contributor']} - {CONTRIBUTOR_LABELS[data['contributor']]}")
    info['contributor'] = CONTRIBUTOR_LABELS[data['contributor']]
    if dry_run:
        return {'cnpj': formatted_cnpj, 'status': 'simulated', 'codcfo': ', '.join(dict.fromkeys(existing.values())),
                **info, 'message': f"Simulação: seria {'atualizado' if existing else 'cadastrado'}, nada foi gravado."}

    fields = {key: data[key] for key in (
        'shortName', 'name', 'mainNIF', 'stateRegister', 'zipCode', 'streetType', 'streetName', 'number',
        'districtType', 'district', 'stateCode', 'cityInternalId', 'phoneNumber', 'email', 'contributor',
    )}
    log_step('Campos para o RM', fields)
    codes = company_codes(existing, type_)
    log_step('CODCFO por coligada (company_codes)', codes)

    for company_id, code in codes.items():
        if company_id in existing:
            update_customer_vendor(companyId=company_id, code=code, **fields)
        else:
            create_new_customer_vendor(companyId=company_id, code=code, type=customer_vendor_type(code), **fields)

    # FCFO.COMPLEMENTO é varchar(60); a Receita manda complementos maiores, com espaços repetidos
    complement = ' '.join(data['complement'].split())[:60] or None
    execute_query(
        "UPDATE FCFO SET CONTRIBUINTE = ?, COMPLEMENTO = ? WHERE CODCOLIGADA IN (1,5,6) AND CGCCFO = ?",
        (data['contributor'], complement, formatted_cnpj),
    )
    log_step('FCFO atualizada', {'CONTRIBUINTE': data['contributor'], 'COMPLEMENTO': complement})

    codcfo = ', '.join(dict.fromkeys(codes.values()))
    if existing:
        return {
            'cnpj': formatted_cnpj,
            'status': 'updated',
            'message': f'O cadastro {formatted_cnpj} foi atualizado! CODCFO: {codcfo}',
            'codcfo': codcfo,
            **info,
        }
    return {
        'cnpj': formatted_cnpj,
        'status': 'created',
        'message': f'Sucesso ao cadastrar o {label} {formatted_cnpj}! CODCFO: {codcfo}',
        'codcfo': codcfo,
        **info,
    }


def register_customers_vendors(entries: list) -> dict:
    """Processa a lista de CNPJs e retorna o resultado de cada um."""
    started = monotonic()
    results = []
    seen = set()

    for entry in entries:
        if not isinstance(entry, dict):
            results.append({
                'cnpj': None,
                'status': 'error',
                'message': 'Cada item deve ser um objeto com "cnpj" e "type".',
            })
            continue

        try:
            item = sanitize_entry(entry)
        except ValueError as e:
            results.append({
                'cnpj': entry.get('cnpj'),
                'status': 'error',
                'message': str(e),
            })
            continue

        if item['cnpj'] in seen:
            results.append({
                'cnpj': format_cnpj(item['cnpj']),
                'status': 'error',
                'message': 'Esse cnpj está duplicado na requisição!',
            })
            continue

        seen.add(item['cnpj'])

        try:
            results.append(register_customer_vendor(item['cnpj'], item['type']))
        except Exception as e:
            results.append({
                'cnpj': format_cnpj(item['cnpj']),
                'status': 'error',
                'message': f'Erro ao cadastrar o {TYPE_LABELS[item["type"]]} {format_cnpj(item["cnpj"])}! ERRO: {e}',
            })

    summary = {
        'total': len(results),
        'created': sum(1 for r in results if r['status'] == 'created'),
        'updated': sum(1 for r in results if r['status'] == 'updated'),
        'deactivated': sum(1 for r in results if r['status'] == 'deactivated'),
        'errors': sum(1 for r in results if r['status'] == 'error'),
        # Tempo da requisição inteira, para estimar quanto leva a base toda
        'seconds': round(monotonic() - started, 2),
    }

    return {'summary': summary, 'results': results}
