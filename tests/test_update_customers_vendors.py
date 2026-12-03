import csv
from unittest.mock import Mock, patch

import pytest
import requests
from django.core.management import CommandError, call_command

COMMAND = 'app.management.commands.update_customers_vendors'
# Dois CNPJs válidos, um repetido em outro formato, um CPF e um CNPJ com dígito errado
ROWS = [
    ('04.252.011/0001-10', 'F00002'),
    ('11.222.333/0001-81', 'C00001'),
    ('11222333000181', 'A00009'),
    ('123.456.789-09', 'C00003'),
    ('11.222.333/0001-80', 'C00004'),
]


def ok(cnpj, type_, days, dry_run=False):
    return {'cnpj': cnpj, 'status': 'updated', 'message': 'ok', 'codcfo': 'X'}


def run(tmp_path, register=ok, rows=ROWS, **options):
    report = tmp_path / 'resultado.csv'
    with patch(f'{COMMAND}.execute_query', return_value=rows), \
            patch(f'{COMMAND}.register_customer_vendor', side_effect=register) as mock, \
            patch(f'{COMMAND}.time.sleep'):
        try:
            call_command('update_customers_vendors', report=str(report), **options)
        finally:
            lines = list(csv.DictReader(report.open(encoding='utf-8'))) if report.exists() else []
    return mock, lines


def test_processes_each_valid_cnpj_once_with_the_type_of_its_code(tmp_path):
    mock, lines = run(tmp_path)
    assert [c.args for c in mock.call_args_list] == [('04252011000110', 'f', 30), ('11222333000181', 'c', 30)]
    assert [(line['cnpj'], line['status'], line['codcfo']) for line in lines] == [
        ('04252011000110', 'updated', 'X'), ('11222333000181', 'updated', 'X'),
    ]


def test_reports_the_round_time_and_the_average_per_cnpj(tmp_path):
    from io import StringIO
    out = StringIO()
    # Um segundo a cada leitura do relógio: começo, 2 por CNPJ (início e espera) e fim
    with patch(f'{COMMAND}.time.monotonic', side_effect=[0, 1, 2, 3, 4, 125]):
        run(tmp_path, stdout=out)
    assert 'Fim da rodada em 0:02:05 (62,5 s por CNPJ)' in out.getvalue()
    out = StringIO()
    run(tmp_path, stdout=out)
    assert 'Fim da rodada em 0:00:00: nada a fazer' in out.getvalue()


def test_limit_takes_the_next_pending_cnpjs(tmp_path):
    mock, _ = run(tmp_path, limit=1)
    assert mock.call_count == 1
    mock, lines = run(tmp_path, limit=1)
    assert [c.args[0] for c in mock.call_args_list] == ['11222333000181']
    assert len(lines) == 2


@pytest.mark.parametrize('limit', [0, -1])
def test_limit_must_be_at_least_1(tmp_path, limit):
    with pytest.raises(CommandError, match='pelo menos 1'):
        run(tmp_path, limit=limit)


def test_limit_has_no_ceiling(tmp_path):
    mock, _ = run(tmp_path, limit=1000)
    assert mock.call_count == 2


def test_resumes_skipping_done_and_retrying_errors(tmp_path):
    def first(cnpj, type_, days, dry_run=False):
        if cnpj == '04252011000110':
            raise RuntimeError('CNPJ com situação irregular')
        return {'cnpj': '11.222.333/0001-81', 'status': 'deactivated', 'message': 'inativado', 'codcfo': 'C00001'}

    _, lines = run(tmp_path, register=first)
    assert [(line['cnpj'], line['status']) for line in lines] == [
        ('04.252.011/0001-10', 'error'), ('11.222.333/0001-81', 'deactivated'),
    ]
    assert 'irregular' in lines[0]['mensagem']
    mock, _ = run(tmp_path)
    assert [c.args[0] for c in mock.call_args_list] == ['04252011000110']


@pytest.mark.parametrize('status_code', [402, 429])
def test_quota_or_rate_limit_stops_without_writing_that_cnpj(tmp_path, status_code):
    def quota(cnpj, type_, days, dry_run=False):
        if cnpj == '11222333000181':
            raise requests.HTTPError(f'{status_code} Error', response=Mock(status_code=status_code))
        return ok(cnpj, type_, days)

    with pytest.raises(CommandError, match='11.222.333/0001-81'):
        run(tmp_path, register=quota)
    _, lines = run(tmp_path, register=quota, rows=[])
    assert [line['cnpj'] for line in lines] == ['04252011000110']


def test_other_http_errors_become_error_lines(tmp_path):
    def broken(cnpj, type_, days, dry_run=False):
        raise requests.HTTPError('500 Error', response=Mock(status_code=500))

    _, lines = run(tmp_path, register=broken)
    assert [line['status'] for line in lines] == ['error', 'error']


def test_days_reaches_the_ccc_lookup(tmp_path):
    mock, _ = run(tmp_path, days=365, limit=1)
    assert mock.call_args.args[2] == 365
    from app.utils.customer_vendor.receitaws import ccc_lookup
    with patch('app.utils.customer_vendor.receitaws.settings') as settings, \
            patch('app.utils.customer_vendor.receitaws.requests.get') as get:
        settings.RECEITAWS_TOKEN = 'token'
        get.return_value.json.return_value = {'status': 'OK', 'registros': []}
        ccc_lookup('11222333000181', 365)
    assert get.call_args.args[0].endswith('/days/365')


def test_writes_a_log_per_cnpj_with_each_step_and_the_error(tmp_path):
    import logging
    from app.utils.customer_vendor.logs import log_step, logger

    def register(cnpj, type_, days, dry_run=False):
        log_step('Qive (cnpj_lookup)', {'status': 'ATIVA'})
        if cnpj == '11222333000181':
            raise RuntimeError('CNPJ com situação irregular')
        return ok(cnpj, type_, days)

    run(tmp_path, register=register)
    logs = tmp_path / 'resultado'
    ok_log = (logs / '04252011000110.log').read_text(encoding='utf-8')
    error_log = (logs / '11222333000181.log').read_text(encoding='utf-8')
    assert 'CNPJ 04.252.011/0001-10' in ok_log
    assert 'Qive (cnpj_lookup)' in ok_log and '"status": "ATIVA"' in ok_log
    assert 'Resultado' in ok_log and '"status": "updated"' in ok_log
    assert 'Traceback' in error_log and 'situação irregular' in error_log
    assert '"status": "error"' in error_log
    # Fora do comando o log volta a ficar desligado
    assert not logger.isEnabledFor(logging.DEBUG)


def test_retry_rewrites_the_log_of_the_cnpj(tmp_path):
    from app.utils.customer_vendor.logs import log_step

    def first(cnpj, type_, days, dry_run=False):
        log_step('primeira tentativa')
        raise RuntimeError('falhou')

    def second(cnpj, type_, days, dry_run=False):
        log_step('segunda tentativa')
        return ok(cnpj, type_, days)

    run(tmp_path, register=first, limit=1)
    run(tmp_path, register=second, limit=1)
    text = (tmp_path / 'resultado' / '04252011000110.log').read_text(encoding='utf-8')
    assert 'segunda tentativa' in text and 'primeira tentativa' not in text


def test_report_has_name_situation_and_contributor(tmp_path):
    from app.utils.customer_vendor.registration import RegistrationError

    def register(cnpj, type_, days, dry_run=False):
        if cnpj == '11222333000181':
            raise RegistrationError('CNPJ com situação irregular', {'name': 'Outra Ltda', 'situation': 'INAPTA'})
        return {**ok(cnpj, type_, days), 'name': 'Empresa Ltda', 'situation': 'ATIVA', 'contributor': 'Isento'}

    _, lines = run(tmp_path, register=register)
    assert [(line['razao_social'], line['situacao'], line['contribuinte'], line['status']) for line in lines] == [
        ('Empresa Ltda', 'ATIVA', 'Isento', 'updated'), ('Outra Ltda', 'INAPTA', '', 'error'),
    ]


def test_dry_run_reaches_the_registration_and_resumes_on_its_own_status(tmp_path):
    def simulate(cnpj, type_, days, dry_run=False):
        return {'cnpj': cnpj, 'status': 'simulated', 'message': 'Simulação', 'contributor': 'Contribuinte'}

    mock, _ = run(tmp_path, register=simulate, dry_run=True, limit=1)
    assert mock.call_args.kwargs == {'dry_run': True}
    mock, lines = run(tmp_path, register=simulate, dry_run=True)
    assert [c.args[0] for c in mock.call_args_list] == ['11222333000181']
    assert [line['status'] for line in lines] == ['simulated', 'simulated']
    # A simulação não conta como feito para a rodada de verdade
    mock, _ = run(tmp_path)
    assert mock.call_count == 2
    assert mock.call_args.kwargs == {'dry_run': False}


def test_old_report_is_rewritten_with_the_new_columns(tmp_path):
    report = tmp_path / 'resultado.csv'
    report.write_text('data,cnpj,status,codcfo,mensagem\r\n2026-12-01,04252011000110,updated,X,ok\r\n', encoding='utf-8')
    mock, lines = run(tmp_path)
    assert [c.args[0] for c in mock.call_args_list] == ['11222333000181']
    assert list(lines[0]) == ['data', 'cnpj', 'razao_social', 'situacao', 'contribuinte', 'status', 'codcfo', 'mensagem']
    assert [(line['cnpj'], line['razao_social']) for line in lines] == [('04252011000110', ''), ('11222333000181', '')]
