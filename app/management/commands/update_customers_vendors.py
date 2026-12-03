import csv
import logging
import re
import time
from datetime import timedelta
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from app.utils.customer_vendor.connection import execute_query
from app.utils.customer_vendor.logs import log_step, logger
from app.utils.customer_vendor.receitaws import MAX_DAYS
from app.utils.customer_vendor.registration import format_cnpj, register_customer_vendor
from app.utils.customer_vendor.validator import is_valid_cnpj

PILOT_MAX = 50
# A ReceitaWS aceita 20 consultas por minuto; a Qive (600/min) não limita
SECONDS_PER_CNPJ = 60 / 20
DONE = {'created', 'updated', 'deactivated'}
FIELDS = ['data', 'cnpj', 'razao_social', 'situacao', 'contribuinte', 'status', 'codcfo', 'mensagem']
REPORT = '/app/media_root/atualizacao_clientes_fornecedores.csv'
DRY_RUN_REPORT = '/app/media_root/simulacao_clientes_fornecedores.csv'


class Command(BaseCommand):
    help = 'Passa os CNPJs da FCFO (coligadas 1, 5 e 6) pelo cadastro do portal, retomando de onde parou.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, help=f'Piloto: processa só os N próximos CNPJs (1 a {PILOT_MAX}).')
        parser.add_argument('--days', type=int, default=MAX_DAYS, help='Defasagem aceita no CCC da ReceitaWS.')
        parser.add_argument('--report',
                            help=f'CSV com o resultado de cada CNPJ; também guarda o progresso. Padrão: {REPORT} '
                                 f'({DRY_RUN_REPORT} com --dry-run). O log de cada CNPJ vai para a pasta de mesmo nome.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Só classifica e gera o CSV, sem gravar nada no RM (gasta cota da Qive e da ReceitaWS).')

    def handle(self, *args, limit=None, days=MAX_DAYS, report=None, dry_run=False, **options):
        if limit is not None and not 1 <= limit <= PILOT_MAX:
            raise CommandError(f'O --limit vai de 1 a {PILOT_MAX}.')

        report = Path(report or (DRY_RUN_REPORT if dry_run else REPORT))
        done = set()
        if report.exists():
            with report.open(encoding='utf-8', newline='') as file:
                reader = csv.DictReader(file)
                rows = list(reader)
            finished = {'simulated'} if dry_run else DONE
            done = {re.sub(r'\D', '', row['cnpj']) for row in rows if row['status'] in finished}
            if reader.fieldnames != FIELDS:
                # Relatório de antes das colunas novas: regrava com o cabeçalho atual para o append não desalinhar
                with report.open('w', encoding='utf-8', newline='') as file:
                    writer = csv.DictWriter(file, fieldnames=FIELDS)
                    writer.writeheader()
                    writer.writerows(rows)

        pending = [(cnpj, type_) for cnpj, type_ in self.base() if cnpj not in done]
        if limit:
            pending = pending[:limit]
        if dry_run:
            self.stdout.write('Simulação: nada é gravado no RM.')
        self.stdout.write(f'{len(done)} já feitos, {len(pending)} nesta rodada.')

        logs = report.with_suffix('')
        logs.mkdir(parents=True, exist_ok=True)

        new_file = not report.exists()
        counts = {}
        round_started = time.monotonic()
        with report.open('a', encoding='utf-8', newline='') as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            if new_file:
                writer.writeheader()
            for index, (cnpj, type_) in enumerate(pending, start=1):
                started = time.monotonic()
                result = self.register(cnpj, type_, days, logs / f'{cnpj}.log', dry_run)

                writer.writerow({
                    'data': timezone.localtime().isoformat(timespec='seconds'),
                    'cnpj': result['cnpj'],
                    'razao_social': result.get('name', ''),
                    'situacao': result.get('situation', ''),
                    'contribuinte': result.get('contributor', ''),
                    'status': result['status'],
                    'codcfo': result.get('codcfo', ''),
                    'mensagem': result['message'],
                })
                file.flush()
                counts[result['status']] = counts.get(result['status'], 0) + 1
                self.stdout.write(f'{index}/{len(pending)} {result["cnpj"]} {result["status"]}')
                time.sleep(max(0, SECONDS_PER_CNPJ - (time.monotonic() - started)))

        elapsed = time.monotonic() - round_started
        # A média por CNPJ é o que serve para estimar a base inteira
        average = f' ({elapsed / len(pending):.1f} s por CNPJ)'.replace('.', ',') if pending else ''
        self.stdout.write(
            f'Fim da rodada em {timedelta(seconds=round(elapsed))}{average}: {counts or "nada a fazer"}. '
            f'Resultado em {report}, logs em {logs}.'
        )

    @staticmethod
    def register(cnpj, type_, days, log_path, dry_run=False):
        """Cadastra um CNPJ gravando cada etapa em `log_path` (refeito a cada tentativa)."""
        handler = logging.FileHandler(log_path, mode='w', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(message)s', '%Y-%m-%d %H:%M:%S'))
        level = logger.level
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
        try:
            log_step(f'CNPJ {format_cnpj(cnpj)}', f'Tipo para cadastro novo: {type_}')
            try:
                result = register_customer_vendor(cnpj, type_, days, dry_run=dry_run)
            except requests.HTTPError as error:
                logger.debug('Erro', exc_info=True)
                if error.response is not None and error.response.status_code in (402, 429):
                    raise CommandError(
                        f'Parado em {format_cnpj(cnpj)}: cota ou limite esgotado ({error}). '
                        'Rode de novo quando renovar; o progresso está salvo.'
                    )
                result = {'cnpj': format_cnpj(cnpj), 'status': 'error', 'message': str(error)}
            except Exception as error:
                logger.debug('Erro', exc_info=True)
                # O erro depois da Qive traz a razão social e a situação para o relatório
                result = {'cnpj': format_cnpj(cnpj), 'status': 'error', 'message': str(error), **getattr(error, 'info', {})}
            log_step('Resultado', result)
            return result
        finally:
            logger.removeHandler(handler)
            logger.setLevel(level)
            handler.close()

    @staticmethod
    def base():
        """CNPJs distintos da FCFO, com o tipo tirado do código que já têm. CPFs ficam de fora."""
        # Sem a pontuação, só o CNPJ tem 14 dígitos (o CPF tem 11)
        rows = execute_query(
            "SELECT CGCCFO, MIN(CODCFO) FROM FCFO WHERE CODCOLIGADA IN (1,5,6) "
            "AND LEN(REPLACE(REPLACE(REPLACE(CGCCFO, '.', ''), '/', ''), '-', '')) = 14 "
            "GROUP BY CGCCFO ORDER BY CGCCFO"
        )
        # O dígito verificador ainda barra o 00.000.000/0000-00; os dígitos juntam o mesmo CNPJ gravado com espaço
        seen = set()
        for document, code in rows:
            cnpj = re.sub(r'\D', '', document or '')
            if cnpj in seen or not is_valid_cnpj(cnpj):
                continue
            seen.add(cnpj)
            yield cnpj, {'C': 'c', 'F': 'f'}.get((code or '').strip()[:1].upper(), 'a')
