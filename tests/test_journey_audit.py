import io
import json
import zipfile
from datetime import date
from importlib import import_module
import pytest
from django.apps import apps
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from app.models import User
from journey_audit.models import BankHoursNote, Competency, Occurrence, OccurrenceTreatment, SourceReport
from journey_audit.analysis import (
    balance_minutes, clock_minutes, duration_minutes, employee_id, format_minutes, is_services_works, parse_day,
    schedule_code, schedule_has_split,
)
from journey_audit.audit import current_period


START = '2026-10-21'
END = '2026-11-20'

DELETION_NOTE = 'A exclusão remove permanentemente'.encode()

# A escala com intervalo em todos os dias da semana: o intervalo é cobrado
SPLIT = '08:00 às 12:00 e 13:00 às 17:00'

SUMMARY_HEADER = [
    'Matrícula', 'Nome', 'Dia', 'Localização', 'Escala',
    'Batida 1', 'Batida 2', 'Batida 3', 'Batida 4', 'Batida 5', 'Batida 6', 'Extra',
]

SUMMARY = [
    ['001', 'Ana Souza', '21/10/2026', 'RH', SPLIT, '08:00', '12:00', '12:30', '17:00', '', '', '02:30'],
    ['001', 'Ana Souza', '22/10/2026', 'RH', SPLIT, '08:00', '12:00', '', '', '', '', '00:45'],
    ['2', 'Bruno Lima', '23/10/2026', 'Frota', '', '', '', '', '', '', '', ''],
    ['2', 'Bruno Lima', '25/10/2026', 'Frota', '', '08:00', '12:00', '13:00', '17:00', '', '', ''],
    # Fora da competência e sem matrícula: não entram na análise
    ['001', 'Ana Souza', '20/10/2026', 'RH', '', '08:00', '12:00', '12:10', '17:00', '', '', ''],
    ['', 'Sem matrícula', '24/10/2026', 'RH', '', '08:00', '12:00', '12:10', '17:00', '', '', ''],
]

ODD_PUNCHES = [
    ['Matrícula', 'Dia', 'Batidas', 'Entrada 1', 'Saída 1', 'Entrada 2'],
    ['0002', '25/10/2026', '08:00 12:00 13:00', '08:00', '12:00', '13:00'],
]

ABSENCES = [
    ['Matrícula', 'Dia', 'Ausência integral', 'Ausência parcial', 'Falta', 'Afastamentos'],
    ['2', '23/10/2026', 'Sim', '-01:30', '', 'Atestado médico'],
]

REST = [
    # O cabeçalho do relatório de intervalos pode vir com espaços repetidos
    ['Matrícula', 'Nome', 'Data do registro', 'Tipo de   intervalo', 'Tempo de Infração', 'Localização', 'Cargo', '1ª batida', '2ª batida'],
    ['001', 'Ana Souza', '22/10/2026', 'Interjornada', '-02:15', 'Matriz', 'Analista', '22:00', '07:15'],
    ['2', 'Bruno Lima', '25/10/2026', 'Interjornada', '00:30', '', 'Motorista', '', ''],
    # Outro tipo de intervalo, sem tempo de infração ou fora da competência não entram
    ['3', 'Carla Dias', '22/10/2026', 'Intrajornada', '00:20', 'Matriz', '', '', ''],
    ['3', 'Carla Dias', '23/10/2026', 'Interjornada', '', 'Matriz', '', '', ''],
    ['3', 'Carla Dias', '20/10/2026', 'Interjornada', '01:00', 'Matriz', '', '', ''],
]

LEAVES = [
    ['Matrícula', 'Nome', 'Data início', 'Data fim', 'Motivo', 'ID Afastamento', 'Localização'],
    # O dia 20 fica fora da competência; o dia 22 aparece em dois documentos
    ['001', 'Ana Souza', '20/10/2026', '22/10/2026', 'Atestado Médico', '10', 'Matriz'],
    ['001', 'Ana Souza', '22/10/2026', '22/10/2026', 'Declaração Odontológica', '11', 'Matriz'],
    ['2', 'Bruno Lima', '23/10/2026', '23/10/2026', 'Declaração Médico/Odontológica', '12', ''],
    # Suspensão não é atestado, e o atestado fora da competência não conta
    ['2', 'Bruno Lima', '25/10/2026', '26/10/2026', 'Suspensão', '13', ''],
    ['3', 'Carla Dias', '01/10/2026', '05/10/2026', 'Atestado Médico', '14', 'Matriz'],
]

BANK_HOURS = [
    ['Matrícula', 'Nome do colaborador', 'Função', 'Localização', 'Saldo anterior', 'SALDO'],
    ['001', 'Ana Souza', 'Pedreira', 'Curitiba', '10:00', '-01:30'],
    ['2', 'Bruno Lima', '', 'Londrina', '00:00', '12:15'],
    # Sem saldo válido ou sem matrícula, a linha fica de fora
    ['3', 'Carla Dias', '', 'Curitiba', '01:00', 'pendente'],
    ['', 'Sem matrícula', '', 'Curitiba', '01:00', '02:00'],
]


def make_user(*codenames, username='operador'):
    user = User.objects.create_user(username=username, password='senha', first_name='Operador', last_name='RH')
    user.user_permissions.set(Permission.objects.filter(
        content_type__app_label__in=['app', 'journey_audit'], codename__in=codenames,
    ))
    return user


def post_json(client, url, data):
    return client.post(url, data=json.dumps(data), content_type='application/json')


def csv_file(rows, name='relatorio.csv', delimiter=';', encoding='utf-8'):
    content = '\r\n'.join(delimiter.join(row) for row in rows)
    return SimpleUploadedFile(name, content.encode(encoding), content_type='text/csv')


def upload(client, report_type, file, start=START, end=END):
    return client.post(reverse('journey_audit:reports-api'), {
        'start_date': start, 'end_date': end, 'type': report_type, 'file': file,
    })


def occurrences(competency=None, **filters):
    queryset = Occurrence.objects.filter(**filters)
    if competency:
        queryset = queryset.filter(competency=competency)
    return {(o.employee_id, o.day.isoformat(), o.type): o for o in queryset}


@pytest.fixture
def editor(client):
    user = make_user('view_competency', 'change_competency')
    client.force_login(user)
    return user


@pytest.fixture
def imported(client, editor):
    assert upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY])).status_code == 201
    return Competency.objects.get()


def make_occurrence(
    competency, day, type=Occurrence.ODD_PUNCHES, employee='10', evidence='Batidas do relatório: 08:00.', location='RH',
    **fields,
):
    return Occurrence.objects.create(
        competency=competency, day=day, employee_id=employee, employee_name=f'Colaborador {employee}',
        location=location, type=type, evidence=evidence, **fields,
    )


def test_duration_reads_clock_hours_and_day_fractions():
    assert duration_minutes('02:30') == 150
    assert duration_minutes('-00:45') == -45
    assert duration_minutes('01:30:30') == 90.5
    assert duration_minutes('1,5') == 90
    assert duration_minutes('0.0625') == 90
    assert duration_minutes('') == 0
    assert duration_minutes('abc') == 0


def test_clock_minutes_needs_a_time():
    assert clock_minutes('08:05') == 485
    assert clock_minutes('08:00:59') == 480
    assert clock_minutes('0.5') == 720
    assert clock_minutes('') is None
    assert clock_minutes('8h') is None
    assert clock_minutes('0') is None


def test_balance_reads_signed_hours():
    assert balance_minutes('-01:30') == -90
    assert balance_minutes('+12:00') == 720
    assert balance_minutes(' - 02:00:59 ') == -120
    assert balance_minutes('1,5') == 90
    assert balance_minutes('-0.25') == -15
    assert balance_minutes('00:00') == 0
    assert balance_minutes('') is None
    assert balance_minutes('pendente') is None


def test_format_minutes_rounds_half_up():
    assert format_minutes(150) == '2h 30min'
    assert format_minutes(-90) == '-1h 30min'
    assert format_minutes(59.5) == '1h 00min'


def test_parse_day_accepts_brazilian_iso_and_excel_dates():
    assert parse_day('21/10/2026') == date(2026, 10, 21)
    assert parse_day('1/2/2026') == date(2026, 2, 1)
    assert parse_day('2026-10-21T00:00:00') == date(2026, 10, 21)
    assert parse_day('46320') == date(2026, 10, 25)
    assert parse_day('31/02/2026') is None
    assert parse_day('amanhã') is None


def test_employee_id_matches_across_reports():
    assert employee_id('00123') == '123'
    assert employee_id('123.0') == '123'
    assert employee_id('000') == '0'
    assert employee_id('A12') == 'A12'


@pytest.mark.parametrize('today, period', [
    (date(2026, 10, 30), (date(2026, 10, 21), date(2026, 11, 20))),
    (date(2026, 10, 20), (date(2026, 9, 21), date(2026, 10, 20))),
    (date(2026, 1, 5), (date(2025, 12, 21), date(2026, 1, 20))),
    (date(2026, 12, 21), (date(2026, 12, 21), date(2027, 1, 20))),
    (date(2026, 2, 21), (date(2026, 2, 21), date(2026, 3, 20))),
])
def test_current_period_runs_from_the_21st_to_the_20th(today, period):
    assert current_period(today) == period


@pytest.mark.django_db
def test_page_requires_view_permission(client):
    client.force_login(make_user())
    assert client.get(reverse('journey_audit:audit')).status_code == 403


@pytest.mark.django_db
def test_viewer_cannot_import_or_treat(client):
    client.force_login(make_user('view_competency'))
    content = client.get(reverse('journey_audit:audit')).content
    assert b'data-report-input' not in content
    assert b'id="treatment-form"' not in content

    response = upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY]))
    assert response.status_code == 403
    assert not Competency.objects.exists()


@pytest.mark.django_db
def test_editor_sees_import_and_treatment(client, editor):
    content = client.get(reverse('journey_audit:audit')).content
    assert b'data-report-input="S"' in content
    assert b'data-report-input="N"' in content
    assert b'data-report-input="L"' in content
    assert b'data-report-input="B"' in content
    assert b'data-report-input="W"' in content
    assert b'id="treatment-form"' in content
    assert DELETION_NOTE not in content


@pytest.mark.django_db
def test_home_links_to_the_audit_only_with_permission(client):
    client.force_login(make_user())
    assert reverse('journey_audit:audit').encode() not in client.get(reverse('app:home')).content

    client.force_login(make_user('view_competency', username='rh'))
    assert reverse('journey_audit:audit').encode() in client.get(reverse('app:home')).content


@pytest.mark.django_db
def test_api_rejects_anonymous(client):
    assert client.get(reverse('journey_audit:competencies-api')).status_code == 401
    assert client.get(reverse('journey_audit:recurrence-api')).status_code == 401
    assert client.get(reverse('journey_audit:indicators-api')).status_code == 401
    assert client.get(reverse('journey_audit:evolution-api')).status_code == 401
    assert client.get(reverse('journey_audit:employee-comparison-api')).status_code == 401


@pytest.mark.django_db
def test_import_builds_occurrences_from_the_three_reports(client, editor):
    # Sem o Sumarizado não há dia para analisar, em qualquer ordem de envio
    assert upload(client, SourceReport.ODD_PUNCHES, csv_file(ODD_PUNCHES)).status_code == 201
    assert upload(client, SourceReport.ABSENCES, csv_file(ABSENCES)).status_code == 201
    assert not Occurrence.objects.exists()

    response = upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY], name='sumarizado.csv'))
    assert response.status_code == 201

    competency = Competency.objects.get()
    assert (competency.start_date, competency.end_date, competency.created_by) == (date(2026, 10, 21), date(2026, 11, 20), editor)
    assert competency.analysed_rows == 4

    found = occurrences()
    assert {key: o.evidence for key, o in found.items()} == {
        ('1', '2026-10-21', Occurrence.SHORT_BREAK): 'Batida 2: 12:00 · Batida 3: 12:30 · Intervalo calculado: 0h 30min.',
        ('1', '2026-10-21', Occurrence.LONG_OVERTIME): 'Extra informada no sumarizado: 02:30 (2h 30min).',
        ('1', '2026-10-22', Occurrence.MISSING_BREAK): (
            'Batida 1: 08:00 · Batida 2: 12:00. Não foi possível confirmar o intervalo pelas posições Batida 2 e Batida 3.'
        ),
        ('1', '2026-10-22', Occurrence.OVERTIME): 'Extra informada no sumarizado: 00:45 (0h 45min).',
        ('2', '2026-10-23', Occurrence.ABSENCE): 'Relatório de ausências: Ausência integral: Sim. Confirmar se a falta procede.',
        ('2', '2026-10-23', Occurrence.NEGATIVE_BALANCE): (
            'Ausência parcial informada: -01:30 (-1h 30min). '
            'Pode decorrer de atraso, saída antecipada ou intervalo; informação para conferência. '
            'Declaração ou afastamento encontrado: Atestado médico.'
        ),
        ('2', '2026-10-23', Occurrence.LEAVE): 'Afastamento: Atestado médico',
        ('2', '2026-10-25', Occurrence.ODD_PUNCHES): 'Batidas do relatório: 08:00 12:00 13:00.',
        # Sem escala, todo dia com batida pede a conferência manual do intervalo
        ('2', '2026-10-25', Occurrence.MISSING_BREAK): (
            'Escala não identificada (não informada). Batida 1: 08:00 · Batida 2: 12:00 · Batida 3: 13:00 · '
            'Batida 4: 17:00. Conferir manualmente se havia intervalo previsto.'
        ),
    }
    ana = found[('1', '2026-10-21', Occurrence.SHORT_BREAK)]
    assert (ana.employee_name, ana.location, ana.scale) == ('Ana Souza', 'RH', SPLIT)
    # O intervalo guarda o que faltou para 1h; as horas extras, o tempo do dia
    assert {key: o.minutes for key, o in found.items() if o.minutes is not None} == {
        ('1', '2026-10-21', Occurrence.SHORT_BREAK): 30,
        ('1', '2026-10-21', Occurrence.LONG_OVERTIME): 150,
        ('1', '2026-10-22', Occurrence.OVERTIME): 45,
    }

    payload = response.json()
    assert len(payload['occurrences']) == 9
    # A escala não identificada só pede conferência: a prioridade é média
    priorities = {(item['employee_id'], item['day'], item['type']): item['priority'] for item in payload['occurrences']}
    assert priorities[('1', '2026-10-22', Occurrence.MISSING_BREAK)] == 'Alta'
    assert priorities[('2', '2026-10-25', Occurrence.MISSING_BREAK)] == 'Média'
    assert priorities[('2', '2026-10-25', Occurrence.ODD_PUNCHES)] == 'Alta'
    assert payload['analysed_rows'] == 4
    assert payload['leaves'] is None
    assert {code: report['row_count'] for code, report in payload['reports'].items()} == {'I': 1, 'A': 1, 'S': 6}
    assert payload['reports']['S']['file_name'] == 'sumarizado.csv'
    assert payload['reports']['S']['uploaded_by'] == 'Operador RH'


@pytest.mark.django_db
def test_rest_report_brings_the_interjornada_on_its_own(client, editor):
    assert upload(client, SourceReport.REST, csv_file(REST)).status_code == 201

    found = occurrences()
    assert set(found) == {('1', '2026-10-22', Occurrence.SHORT_REST), ('2', '2026-10-25', Occurrence.SHORT_REST)}
    ana = found[('1', '2026-10-22', Occurrence.SHORT_REST)]
    assert (ana.employee_name, ana.location, ana.scale, ana.minutes) == ('Ana Souza', 'Matriz', 'Analista', 135)
    assert ana.evidence == 'Tipo de intervalo: Interjornada · Tempo de Infração: -02:15 · 1ª batida: 22:00 · 2ª batida: 07:15'
    assert found[('2', '2026-10-25', Occurrence.SHORT_REST)].location == 'Não informado'

    # Sem localização no relatório de intervalos, fica a do Sumarizado no mesmo dia
    assert upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY])).status_code == 201
    bruno = occurrences(type=Occurrence.SHORT_REST)[('2', '2026-10-25', Occurrence.SHORT_REST)]
    assert (bruno.location, bruno.minutes, bruno.evidence) == ('Frota', 30, 'Tipo de intervalo: Interjornada · Tempo de Infração: 00:30')


@pytest.mark.django_db
def test_bank_hours_report_reads_only_the_saldo_column(client, editor, imported):
    assert client.post(reverse('journey_audit:competency-finish-api', args=[imported.id])).status_code == 200

    response = upload(client, SourceReport.BANK_HOURS, csv_file(BANK_HOURS))
    assert response.status_code == 201
    payload = response.json()
    assert payload['reports']['B']['row_count'] == 2
    assert payload['bank_hours'] == [
        {
            'employee_id': '1', 'employee_name': 'Ana Souza', 'role': 'Pedreira', 'location': 'Curitiba', 'balance': -90,
            'note': '', 'note_by': '', 'note_at': None,
        },
        {
            'employee_id': '2', 'employee_name': 'Bruno Lima', 'role': '', 'location': 'Londrina', 'balance': 735,
            'note': '', 'note_by': '', 'note_at': None,
        },
    ]
    # O banco de horas não mexe nas ocorrências nem reabre a conferência
    assert len(payload['occurrences']) == 5
    imported.refresh_from_db()
    assert imported.finished_at is not None

    response = upload(client, SourceReport.BANK_HOURS, csv_file([
        ['MATRICULA', 'Nome', 'LOCALIZACAO', 'Saldo de banco de horas'], ['5', 'Davi', '', '+02:00'],
    ]))
    assert [(row['employee_name'], row['role'], row['location'], row['balance']) for row in response.json()['bank_hours']] == [
        ('Davi', '', 'Não informado', 120),
    ]
    # Sem a coluna Função, o Cargo faz as vezes dela
    response = upload(client, SourceReport.BANK_HOURS, csv_file([['Matrícula', 'Cargo', 'Localização', 'SALDO'], ['5', 'Servente', 'Obra', '01:00']]))
    assert response.json()['bank_hours'][0]['role'] == 'Servente'

    # A localização vem só da coluna Localização: a Filial não a substitui
    response = upload(client, SourceReport.BANK_HOURS, csv_file([['Matrícula', 'Filial', 'SALDO'], ['1', 'Curitiba', '01:00']]))
    assert response.status_code == 400
    assert response.json()['detail'].startswith('A planilha do banco de horas precisa ter a coluna Localização.')

    response = upload(client, SourceReport.BANK_HOURS, csv_file([['Matrícula', 'Localização', 'Saldo anterior'], ['1', 'Curitiba', '01:00']]))
    assert response.status_code == 400
    assert response.json()['detail'].startswith('Não encontrei linhas com matrícula e coluna SALDO válida.')


@pytest.mark.django_db
def test_bank_hours_notes_are_shared_and_need_change_permission(client, editor):
    assert upload(client, SourceReport.BANK_HOURS, csv_file(BANK_HOURS)).status_code == 201
    competency = Competency.objects.get()
    url = reverse('journey_audit:bank-hours-note-api', args=[competency.id])

    response = post_json(client, url, {'employee_id': '1', 'note': 'Supervisor vai justificar.'})
    assert response.status_code == 200
    assert (response.json()['note'], response.json()['note_by']) == ('Supervisor vai justificar.', 'Operador RH')
    assert post_json(client, url, {'employee_id': '1', 'note': 'Justificado. '}).status_code == 200
    assert post_json(client, url, {'note': 'Sem matrícula.'}).status_code == 400
    assert (BankHoursNote.objects.get().note, BankHoursNote.objects.get().updated_by) == ('Justificado.', editor)

    rows = client.get(reverse('journey_audit:competency-api', args=[competency.id])).json()['bank_hours']
    assert [(row['employee_id'], row['note']) for row in rows] == [('1', 'Justificado.'), ('2', '')]

    client.force_login(make_user('view_competency', username='consulta'))
    assert post_json(client, url, {'employee_id': '2', 'note': 'Visto.'}).status_code == 403


@pytest.mark.django_db
def test_reimport_keeps_treatments_and_hides_what_left_the_reports(client, editor, imported):
    missing_break = occurrences(type=Occurrence.MISSING_BREAK)[('1', '2026-10-22', Occurrence.MISSING_BREAK)]
    url = reverse('journey_audit:treatments-api', args=[missing_break.id])
    assert post_json(client, url, {
        'treatment': Occurrence.BREAK_RECORDED, 'note': 'Intervalo lançado no Ahgora.', 'responsible': 'Carla',
    }).status_code == 201

    # O dia 22 foi corrigido no Ahgora, e a Ana mudou de localização
    corrected = [SUMMARY_HEADER, [*SUMMARY[0][:3], 'Financeiro', *SUMMARY[0][4:]], *SUMMARY[2:]]
    response = upload(client, SourceReport.SUMMARY, csv_file(corrected))
    assert response.status_code == 201
    assert all(item['id'] != missing_break.id for item in response.json()['occurrences'])

    missing_break.refresh_from_db()
    assert (missing_break.in_reports, missing_break.treatment, missing_break.note) == (
        False, Occurrence.BREAK_RECORDED, 'Intervalo lançado no Ahgora.',
    )
    assert occurrences(type=Occurrence.SHORT_BREAK)[('1', '2026-10-21', Occurrence.SHORT_BREAK)].location == 'Financeiro'

    # Voltando ao relatório, volta à conferência com a tratativa que já tinha
    assert upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY])).status_code == 201
    missing_break.refresh_from_db()
    assert (missing_break.in_reports, missing_break.treatment) == (True, Occurrence.BREAK_RECORDED)
    assert Occurrence.objects.count() == 5
    assert SourceReport.objects.get().file_name == 'relatorio.csv'


@pytest.mark.django_db
def test_summary_location_comes_from_the_location_or_the_city(client, editor):
    rows = [
        ['Matrícula', 'Nome', 'Dia', 'Departamento', 'Localização', 'Cidade', 'Batida 1'],
        ['7', 'Célia', '21/10/2026', 'Frota', 'Curitiba', 'Londrina', '08:00'],
        # Sem localização na linha, fica a cidade; o departamento é o setor, e não a localização
        ['8', 'Davi', '21/10/2026', 'Frota', '', 'Londrina', '08:00'],
        ['9', 'Eva', '21/10/2026', 'Frota', '', '', '08:00'],
    ]
    assert upload(client, SourceReport.SUMMARY, csv_file(rows)).status_code == 201
    assert {o.employee_id: o.location for o in Occurrence.objects.all()} == {'7': 'Curitiba', '8': 'Londrina', '9': 'Não informado'}


@pytest.mark.django_db
def test_csv_in_windows_encoding_with_commas(client, editor):
    rows = [['Matrícula', 'Nome', 'Dia', 'Batida 1'], ['7', 'Célia', '21/10/2026', '08:00']]
    response = upload(client, SourceReport.SUMMARY, csv_file(rows, delimiter=',', encoding='cp1252'))
    assert response.status_code == 201

    occurrence = Occurrence.objects.get()
    assert (occurrence.employee_name, occurrence.location, occurrence.type) == (
        'Célia', 'Não informado', Occurrence.MISSING_BREAK,
    )


def xlsx_file(rows, name='sumarizado.xlsx'):
    """Um .xlsx mínimo: textos compartilhados, números e texto inline, como os do Ahgora."""
    strings = []

    def cell(reference, value):
        if isinstance(value, (int, float)):
            return f'<c r="{reference}"><v>{value}</v></c>'
        if value.startswith('inline:'):
            return f'<c r="{reference}" t="inlineStr"><is><t>{value[7:]}</t></is></c>'
        strings.append(value)
        return f'<c r="{reference}" t="s"><v>{len(strings) - 1}</v></c>'

    sheet_rows = ''.join(
        f'<row r="{number}">' + ''.join(cell(f'{chr(65 + column)}{number}', value) for column, value in enumerate(row) if value != '') + '</row>'
        for number, row in enumerate(rows, start=1)
    )
    namespace = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    relationships = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('xl/workbook.xml', (
            f'<workbook xmlns="{namespace}" xmlns:r="{relationships}">'
            '<sheets><sheet name="Relatório" sheetId="1" r:id="rId7"/></sheets></workbook>'
        ))
        archive.writestr('xl/_rels/workbook.xml.rels', (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId7" Type="worksheet" Target="worksheets/dados.xml"/></Relationships>'
        ))
        archive.writestr('xl/worksheets/dados.xml', f'<worksheet xmlns="{namespace}"><sheetData>{sheet_rows}</sheetData></worksheet>')
        archive.writestr('xl/sharedStrings.xml', (
            f'<sst xmlns="{namespace}">' + ''.join(f'<si><t>{text}</t></si>' for text in strings) + '</sst>'
        ))
    return SimpleUploadedFile(name, buffer.getvalue())


@pytest.mark.django_db
def test_xlsx_report_is_read_from_the_first_sheet(client, editor):
    # Matrícula e data como número, horários como fração do dia
    rows = [
        ['MATRICULA', 'Nome', 'Dia', 'Localização', 'Escala', 'Batida 1', 'Batida 2', 'Batida 3', 'Extra'],
        [42, 'inline:Davi Rocha', 46320, 'Portaria', '07:00 às 12:00 e 12:30 às 16:00', '07:00', 0.5, 0.520833333333333, '03:00'],
    ]
    assert upload(client, SourceReport.SUMMARY, xlsx_file(rows)).status_code == 201

    found = occurrences()
    assert set(found) == {('42', '2026-10-25', Occurrence.SHORT_BREAK), ('42', '2026-10-25', Occurrence.LONG_OVERTIME)}
    short_break = found[('42', '2026-10-25', Occurrence.SHORT_BREAK)]
    assert (short_break.employee_name, short_break.location) == ('Davi Rocha', 'Portaria')
    assert short_break.evidence.endswith('Intervalo calculado: 0h 30min.')


@pytest.mark.django_db
@pytest.mark.parametrize('file, message', [
    (SimpleUploadedFile('ponto.xls', b'antigo'), 'O formato .xls antigo não é compatível.'),
    (SimpleUploadedFile('ponto.pdf', b'%PDF'), 'Formato não reconhecido. Selecione um arquivo .xlsx ou .csv.'),
    (SimpleUploadedFile('ponto.xlsx', b'nao e zip'), 'O arquivo não parece ser um Excel .xlsx válido.'),
    (SimpleUploadedFile('ponto.csv', b'\r\n;;\r\n'), 'A planilha está vazia.'),
])
def test_rejects_unreadable_files(client, editor, file, message):
    response = upload(client, SourceReport.SUMMARY, file)
    assert response.status_code == 400
    assert response.json()['detail'].startswith(message)
    assert not Competency.objects.exists()


@pytest.mark.django_db
def test_rejects_report_without_the_key_columns(client, editor):
    response = upload(client, SourceReport.ABSENCES, csv_file([['Matrícula', 'Data'], ['1', '21/10/2026']]))
    assert response.status_code == 400
    assert response.json()['detail'] == 'O arquivo não tem a coluna Dia. Confira se é mesmo o relatório "Ausências".'

    response = upload(client, SourceReport.SUMMARY, csv_file([['Nome'], ['Ana']]))
    assert response.json()['detail'].startswith('O arquivo não tem as colunas Matrícula e Dia.')

    response = upload(client, SourceReport.REST, csv_file([['Matrícula', 'Dia'], ['1', '21/10/2026']]))
    assert response.json()['detail'] == (
        'O arquivo não tem as colunas Data do registro, Tipo de intervalo e Tempo de Infração. '
        'Confira se é mesmo o relatório "Interjornada".'
    )


@pytest.mark.django_db
def test_rejects_spreadsheet_that_expands_too_much(client, editor, monkeypatch):
    monkeypatch.setattr('journey_audit.reports.MAX_UNCOMPRESSED_SIZE', 100)
    rows = [SUMMARY_HEADER, *SUMMARY]
    response = upload(client, SourceReport.SUMMARY, xlsx_file(rows))
    assert response.status_code == 400
    assert response.json()['detail'] == 'A planilha é grande demais para ser importada.'


@pytest.mark.django_db
def test_rejects_period_ending_before_it_starts(client, editor):
    response = upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY]), start=END, end=START)
    assert response.status_code == 400
    assert response.json()['detail'] == 'O fim da competência deve ser igual ou posterior ao início.'


@pytest.mark.django_db
def test_treatment_requires_note_and_responsible(client, editor, imported):
    occurrence = Occurrence.objects.get(type=Occurrence.MISSING_BREAK, employee_id='1')
    url = reverse('journey_audit:treatments-api', args=[occurrence.id])

    response = post_json(client, url, {'treatment': Occurrence.BREAK_RECORDED, 'note': '  ', 'responsible': 'Carla'})
    assert response.status_code == 400
    assert response.json()['detail'] == 'Registre uma observação antes de salvar a tratativa.'

    response = post_json(client, url, {'treatment': Occurrence.BREAK_RECORDED, 'note': 'Conferido.', 'responsible': ''})
    assert response.json()['detail'] == 'Informe quem realizou a conferência.'
    assert not OccurrenceTreatment.objects.exists()


@pytest.mark.django_db
def test_treatment_must_fit_the_occurrence(client, editor, imported):
    missing_break = Occurrence.objects.get(type=Occurrence.MISSING_BREAK, employee_id='1')
    response = post_json(client, reverse('journey_audit:treatments-api', args=[missing_break.id]), {
        'treatment': Occurrence.ADJUSTED, 'note': 'Ajustado.', 'responsible': 'Carla',
    })
    assert response.status_code == 400
    assert response.json()['detail'] == 'Escolha um resultado válido para esta ocorrência.'

    short_break = Occurrence.objects.get(type=Occurrence.SHORT_BREAK)
    response = post_json(client, reverse('journey_audit:treatments-api', args=[short_break.id]), {
        'treatment': '', 'note': 'Visto.', 'responsible': 'Carla',
    })
    assert response.status_code == 400
    assert response.json()['detail'] == 'Esta ocorrência é informativa e não pede tratativa.'


@pytest.mark.django_db
def test_treatments_are_kept_in_history(client, editor, imported):
    occurrence = Occurrence.objects.get(type=Occurrence.MISSING_BREAK, employee_id='1')
    url = reverse('journey_audit:treatments-api', args=[occurrence.id])

    # Pendente com observação: registra o andamento sem concluir a tratativa
    response = post_json(client, url, {'treatment': '', 'note': 'Aguardando o gestor.', 'responsible': 'Carla'})
    assert response.status_code == 201
    assert response.json()['occurrence']['treatment'] == ''

    response = post_json(client, url, {
        'treatment': Occurrence.NOT_NEEDED, 'note': 'Jornada de meio período.', 'responsible': 'Carla',
    })
    assert response.status_code == 201
    assert response.json()['occurrence']['note'] == 'Jornada de meio período.'

    occurrence.refresh_from_db()
    assert (occurrence.treatment, occurrence.responsible) == (Occurrence.NOT_NEEDED, 'Carla')
    assert occurrence.treated_at is not None

    history = client.get(url).json()['treatments']
    assert [(entry['treatment'], entry['note'], entry['user']) for entry in history] == [
        (Occurrence.NOT_NEEDED, 'Jornada de meio período.', 'Operador RH'),
        ('', 'Aguardando o gestor.', 'Operador RH'),
    ]


@pytest.mark.django_db
def test_one_adjustment_per_employee_in_each_calendar_month(client, editor):
    previous = Competency.objects.create(start_date=date(2026, 9, 21), end_date=date(2026, 10, 20))
    current = Competency.objects.create(start_date=date(2026, 10, 21), end_date=date(2026, 11, 20))
    make_occurrence(previous, date(2026, 10, 15), treatment=Occurrence.ADJUSTED)
    same_month = make_occurrence(current, date(2026, 10, 25))
    next_month = make_occurrence(current, date(2026, 11, 3))
    other_employee = make_occurrence(current, date(2026, 10, 26), employee='11')

    def treat(occurrence, treatment):
        return post_json(client, reverse('journey_audit:treatments-api', args=[occurrence.id]), {
            'treatment': treatment, 'note': 'Conferido.', 'responsible': 'Carla',
        })

    # O ajuste de outubro já foi usado, ainda que na competência anterior
    response = treat(same_month, Occurrence.ADJUSTED)
    assert response.status_code == 400
    assert response.json()['detail'].startswith('Já existe ajuste realizado para esta matrícula no mês.')
    assert treat(same_month, Occurrence.ADJUSTMENT_REFUSED).status_code == 201
    assert treat(next_month, Occurrence.ADJUSTED).status_code == 201
    assert treat(other_employee, Occurrence.ADJUSTED).status_code == 201
    # Salvar de novo o mesmo dia não conta como segundo ajuste
    assert treat(next_month, Occurrence.ADJUSTED).status_code == 201


@pytest.mark.django_db
def test_treatment_requires_change_permission(client, imported):
    client.force_login(make_user('view_competency', username='consulta'))
    occurrence = Occurrence.objects.get(type=Occurrence.MISSING_BREAK, employee_id='1')
    url = reverse('journey_audit:treatments-api', args=[occurrence.id])

    assert client.get(url).status_code == 200
    response = post_json(client, url, {'treatment': '', 'note': 'Visto.', 'responsible': 'Carla'})
    assert response.status_code == 403


@pytest.mark.django_db
def test_recurrence_adds_up_every_competency(client, editor):
    previous = Competency.objects.create(start_date=date(2026, 9, 21), end_date=date(2026, 10, 20))
    current = Competency.objects.create(start_date=date(2026, 10, 21), end_date=date(2026, 11, 20))
    make_occurrence(previous, date(2026, 10, 1), treatment=Occurrence.ADJUSTED)
    make_occurrence(current, date(2026, 10, 25))
    # A ocorrência que saiu do relatório continua contando
    make_occurrence(current, date(2026, 11, 2), in_reports=False)
    make_occurrence(current, date(2026, 10, 25), employee='11')
    make_occurrence(current, date(2026, 10, 25), type=Occurrence.SHORT_BREAK, employee='12')
    # Ficam o nome e a localização do dia mais recente
    make_occurrence(current, date(2026, 11, 5), location='Frota')

    employees = client.get(reverse('journey_audit:recurrence-api')).json()['employees']
    assert employees == [
        {
            'employee_id': '10', 'employee_name': 'Colaborador 10', 'location': 'Frota', 'count': 4, 'adjustments': 1,
            'days': ['2026-10-01', '2026-10-25', '2026-11-02', '2026-11-05'],
        },
        {
            'employee_id': '11', 'employee_name': 'Colaborador 11', 'location': 'RH', 'count': 1, 'adjustments': 0,
            'days': ['2026-10-25'],
        },
    ]


@pytest.mark.django_db
def test_rankings_add_up_the_breaks_of_each_employee(client, editor):
    previous = Competency.objects.create(start_date=date(2026, 9, 21), end_date=date(2026, 10, 20))
    current = Competency.objects.create(start_date=date(2026, 10, 21), end_date=date(2026, 11, 20))
    make_occurrence(previous, date(2026, 10, 1), type=Occurrence.SHORT_BREAK, minutes=20)
    make_occurrence(current, date(2026, 10, 22), type=Occurrence.SHORT_BREAK, minutes=15, location='Obras')
    # O que saiu dos relatórios não entra no ranking
    make_occurrence(current, date(2026, 10, 23), type=Occurrence.SHORT_BREAK, minutes=50, in_reports=False)
    make_occurrence(current, date(2026, 10, 22), type=Occurrence.SHORT_REST, employee='11', minutes=135)
    make_occurrence(current, date(2026, 10, 22), type=Occurrence.OVERTIME, minutes=60)

    # Somando as competências, ficam o nome e a localização do dia mais recente
    assert client.get(reverse('journey_audit:indicators-api')).json()['rankings'] == {
        'J': [{'employee_id': '10', 'employee_name': 'Colaborador 10', 'location': 'Obras', 'count': 2, 'minutes': 35}],
        'N': [{'employee_id': '11', 'employee_name': 'Colaborador 11', 'location': 'RH', 'count': 1, 'minutes': 135}],
    }
    response = client.get(reverse('journey_audit:competency-indicators-api', args=[previous.id]))
    assert response.json()['rankings'] == {
        'J': [{'employee_id': '10', 'employee_name': 'Colaborador 10', 'location': 'RH', 'count': 1, 'minutes': 20}],
        'N': [],
    }
    assert client.get(reverse('journey_audit:competency-indicators-api', args=[999])).status_code == 404


@pytest.mark.django_db
def test_evolution_totals_each_competency(client, editor, imported):
    assert upload(client, SourceReport.BANK_HOURS, csv_file(BANK_HOURS)).status_code == 201
    assert upload(client, SourceReport.LEAVES, csv_file(LEAVES)).status_code == 201
    other = Competency.objects.create(start_date=date(2020, 1, 21), end_date=date(2020, 2, 20))
    make_occurrence(other, date(2020, 1, 25), type=Occurrence.OVERTIME, employee='99', minutes=30)
    make_occurrence(other, date(2020, 1, 25), type=Occurrence.SHORT_REST, employee='99', minutes=60)
    # O que saiu dos relatórios não soma
    make_occurrence(other, date(2020, 1, 26), type=Occurrence.OVERTIME, employee='99', minutes=100, in_reports=False)

    # O banco tem -01:30 e 12:15; os atestados são os dois documentos da Ana e
    # o do Bruno. Sem os relatórios, banco e atestados ficam em branco.
    rows = client.get(reverse('journey_audit:evolution-api')).json()['competencies']
    assert [
        (row['start_date'], row['types'], row['bank_hours'], row['bank_positive'], row['bank_negative'], row['medical_leaves'])
        for row in rows
    ] == [
        ('2020-01-21', {'E': 1, 'N': 1}, None, None, None, None),
        (START, {'J': 1, 'H': 1, 'M': 2, 'E': 1}, 645, 735, -90, 3),
    ]


@pytest.mark.django_db
def test_competency_list_counts_what_is_still_in_the_reports(client, editor, imported):
    Occurrence.objects.filter(type=Occurrence.LONG_OVERTIME).update(in_reports=False)
    Occurrence.objects.filter(type=Occurrence.MISSING_BREAK).update(treatment=Occurrence.BREAK_RECORDED)

    competency = client.get(reverse('journey_audit:competencies-api')).json()['competencies'][0]
    assert (competency['start_date'], competency['end_date'], competency['reports']) == (START, END, ['S'])
    assert (competency['occurrence_count'], competency['pending_count']) == (4, 0)


@pytest.mark.django_db
def test_finish_marks_the_review_and_a_new_report_reopens_it(client, editor, imported):
    response = client.post(reverse('journey_audit:competency-finish-api', args=[imported.id]))
    assert response.status_code == 200
    assert response.json()['competency']['finished_by'] == 'Operador RH'

    imported.refresh_from_db()
    assert (imported.finished_by, imported.finished_at is not None) == (editor, True)

    assert upload(client, SourceReport.ABSENCES, csv_file(ABSENCES)).status_code == 201
    imported.refresh_from_db()
    assert (imported.finished_by, imported.finished_at) == (None, None)


@pytest.mark.django_db
def test_delete_requires_permission_and_takes_everything(client, editor, imported):
    url = reverse('journey_audit:competency-api', args=[imported.id])
    occurrence = Occurrence.objects.get(type=Occurrence.MISSING_BREAK, employee_id='1')
    post_json(client, reverse('journey_audit:treatments-api', args=[occurrence.id]), {
        'treatment': Occurrence.NOT_NEEDED, 'note': 'Conferido.', 'responsible': 'Carla',
    })
    assert client.delete(url).status_code == 403

    client.force_login(make_user('view_competency', 'delete_competency', username='admin-rh'))
    assert DELETION_NOTE in client.get(reverse('journey_audit:audit')).content
    assert client.delete(url).status_code == 200
    assert not Competency.objects.exists()
    assert not SourceReport.objects.exists()
    assert not Occurrence.objects.exists()
    assert not OccurrenceTreatment.objects.exists()


@pytest.mark.django_db
def test_page_opens_the_competency_of_the_current_period(client, editor):
    start, end = current_period()
    competency = Competency.objects.create(start_date=start, end_date=end)
    make_occurrence(competency, start, employee='77')
    Competency.objects.create(start_date=date(2020, 1, 21), end_date=date(2020, 2, 20))

    response = client.get(reverse('journey_audit:audit'))
    assert response.status_code == 200
    period = response.context['period']
    assert (period['start_date'], period['end_date']) == (start.isoformat(), end.isoformat())
    assert [item['employee_id'] for item in response.context['competency']['occurrences']] == ['77']
    assert [item['start_date'] for item in response.context['competencies']] == [start.isoformat(), '2020-01-21']


@pytest.mark.django_db
def test_detail_returns_the_selected_competency(client, editor, imported):
    other = Competency.objects.create(start_date=date(2020, 1, 21), end_date=date(2020, 2, 20))
    make_occurrence(other, date(2020, 1, 25), employee='88')

    payload = client.get(reverse('journey_audit:competency-api', args=[other.id])).json()
    assert payload['competency']['start_date'] == '2020-01-21'
    assert [item['employee_id'] for item in payload['occurrences']] == ['88']
    assert payload['reports'] == {}


@pytest.mark.django_db
def test_migration_fills_the_minutes_from_the_evidence():
    competency = Competency.objects.create(start_date=date(2026, 10, 21), end_date=date(2026, 11, 20))
    short_break = make_occurrence(
        competency, date(2026, 10, 21), type=Occurrence.SHORT_BREAK,
        evidence='Batida 2: 12:00 · Batida 3: 12:20 · Intervalo calculado: 0h 20min.',
    )
    overtime = make_occurrence(
        competency, date(2026, 10, 21), type=Occurrence.LONG_OVERTIME,
        evidence='Extra informada no sumarizado: 02:30 (2h 30min).',
    )
    odd_punches = make_occurrence(competency, date(2026, 10, 22))

    import_module('journey_audit.migrations.0003_occurrence_minutes').fill_minutes(apps, None)
    for occurrence in (short_break, overtime, odd_punches):
        occurrence.refresh_from_db()
    assert (short_break.minutes, overtime.minutes, odd_punches.minutes) == (40, 150, None)


def test_schedule_code_is_the_start_of_the_scale():
    assert schedule_code('97.1 - Seg a Sex 08:00 às 17:00') == '97.1'
    assert schedule_code('1.11 - 12x36') == '1.11'
    assert schedule_code(' 1.1') == '1.1'
    assert schedule_code('NaN:NaN') == ''
    assert schedule_code('') == ''


@pytest.mark.parametrize('scale, day, split', [
    # Sem dia na escala, ela vale para a semana inteira
    ('08:00 às 12:00 e 13:00 às 17:00', date(2026, 10, 25), True),
    ('08:00 - 12:00 / 13:00 - 17:00', date(2026, 10, 25), True),
    ('08:00 às 14:00', date(2026, 10, 25), False),
    # De segunda a sexta, a segunda e a sexta também
    ('97.1 - Seg a Sex 07:30 às 11:30 e 12:30 às 17:18', date(2026, 10, 26), True),
    ('97.1 - Seg a Sex 07:30 às 11:30 e 12:30 às 17:18', date(2026, 10, 28), True),
    ('97.1 - Seg a Sex 07:30 às 11:30 e 12:30 às 17:18', date(2026, 10, 30), True),
    ('97.1 - Seg a Sex 07:30 às 11:30 e 12:30 às 17:18', date(2026, 10, 31), False),
    # Cada trecho com o seu horário; o sábado sem intervalo
    ('Seg a Qui 08:00 às 12:00 e 13:00 às 18:00 Sex 08:00 às 12:00 e 13:00 às 17:00 Sáb 08:00 às 12:00', date(2026, 10, 29), True),
    ('Seg a Qui 08:00 às 12:00 e 13:00 às 18:00 Sex 08:00 às 12:00 e 13:00 às 17:00 Sáb 08:00 às 12:00', date(2026, 10, 30), True),
    ('Seg a Qui 08:00 às 12:00 e 13:00 às 18:00 Sex 08:00 às 12:00 e 13:00 às 17:00 Sáb 08:00 às 12:00', date(2026, 10, 31), False),
    # O intervalo de dias atravessa o fim de semana; a lista de dias não
    ('Qui a Dom 07:00 às 12:00 e 13:00 às 16:00', date(2026, 10, 25), True),
    ('Qui a Dom 07:00 às 12:00 e 13:00 às 16:00', date(2026, 10, 27), False),
    ('Seg, Qua e Sex 08:00 às 12:00 e 13:00 às 17:00', date(2026, 10, 28), True),
    ('Seg, Qua e Sex 08:00 às 12:00 e 13:00 às 17:00', date(2026, 10, 27), False),
    # A escala só com o código não diz se há intervalo
    ('97.1 - Seg a Sex', date(2026, 10, 27), False),
    ('', date(2026, 10, 27), None),
    ('NaN:NaN', date(2026, 10, 27), None),
])
def test_schedule_tells_the_days_with_a_break(scale, day, split):
    assert schedule_has_split(scale, day) is split


def test_services_works_department():
    assert is_services_works('Serviços/Obras')
    assert is_services_works('SERVICOS / OBRAS')
    assert is_services_works('servicos_obras')
    assert is_services_works('Obras')
    assert not is_services_works('Obras civis')
    assert not is_services_works('RH')
    assert not is_services_works('')


@pytest.mark.django_db
def test_rest_days_and_schedule_decide_when_the_break_is_charged(client, editor):
    header = ['Matrícula', 'Nome', 'Dia', 'Escala', 'Batida 1', 'Batida 2', 'Batida 3', 'Batida 4', 'Extra']
    short = ['08:00', '12:00', '12:20', '17:00']
    weekdays = 'Seg a Sex 08:00 às 12:00 e 13:00 às 17:00'
    every_day = '08:00 às 12:00 e 13:00 às 17:00'
    rows = [
        header,
        # 97.1 descansa no sábado e no domingo; a hora extra do sábado continua contando
        ['9', 'Eva', '24/10/2026', f'97.1 - {every_day}', *short, '01:00'],
        ['9', 'Eva', '25/10/2026', f'97.1 - {every_day}', '08:00', '12:00', '', '', ''],
        ['9', 'Eva', '23/10/2026', f'97.1 - {weekdays}', *short, ''],
        # 125.1 descansa na sexta e no sábado
        ['13', 'Iara', '23/10/2026', f'125.1 - {every_day}', *short, ''],
        ['13', 'Iara', '22/10/2026', f'125.1 - {every_day}', *short, ''],
        # A 12x36 não fixa dia da semana
        ['10', 'Fábio', '24/10/2026', f'1.11 - 12x36 {every_day}', *short, ''],
        # O sábado fora da escala, ou a jornada sem intervalo, não cobra o intervalo
        ['11', 'Gil', '24/10/2026', f'117.1 - {weekdays}', *short, ''],
        ['14', 'Joana', '22/10/2026', '06:00 às 12:00', *short, ''],
        # Com a escala não identificada, o intervalo é conferido à mão
        ['12', 'Hugo', '24/10/2026', 'NaN:NaN', *short, ''],
    ]
    assert upload(client, SourceReport.SUMMARY, csv_file(rows)).status_code == 201

    interval = 'Batida 2: 12:00 · Batida 3: 12:20 · Intervalo calculado: 0h 20min.'
    assert {key: o.evidence for key, o in occurrences().items() if o.type != Occurrence.OVERTIME} == {
        ('9', '2026-10-23', Occurrence.SHORT_BREAK): interval,
        ('13', '2026-10-22', Occurrence.SHORT_BREAK): interval,
        ('10', '2026-10-24', Occurrence.SHORT_BREAK): interval,
        ('12', '2026-10-24', Occurrence.MISSING_BREAK): (
            'Escala não identificada (NaN:NaN). Batida 1: 08:00 · Batida 2: 12:00 · Batida 3: 12:20 · Batida 4: 17:00. '
            'Conferir manualmente se havia intervalo previsto.'
        ),
    }
    assert set(occurrences(type=Occurrence.OVERTIME)) == {('9', '2026-10-24', Occurrence.OVERTIME)}


@pytest.mark.django_db
def test_services_works_stays_out_of_the_audit(client, editor):
    header = ['Matrícula', 'Nome', 'Dia', 'Localização', 'Departamento', 'Escala', 'Batida 1', 'Batida 2', 'Batida 3', 'Extra']
    rows = [
        header,
        ['1', 'Ana', '21/10/2026', 'Matriz', 'RH', SPLIT, '08:00', '12:00', '12:20', '03:00'],
        ['5', 'Davi', '21/10/2026', 'Obra Norte', 'RH', SPLIT, '08:00', '12:00', '12:20', '03:00'],
        ['5', 'Davi', '22/10/2026', 'Obra Norte', 'RH', SPLIT, '08:00', '12:00', '', ''],
    ]
    rest = [
        ['Matrícula', 'Nome', 'Data do registro', 'Tipo de intervalo', 'Tempo de Infração', 'Departamento'],
        ['1', 'Ana', '22/10/2026', 'Interjornada', '01:00', 'RH'],
        ['6', 'Edu', '22/10/2026', 'Interjornada', '01:00', 'Serviços/Obras'],
        # O dia que o Sumarizado põe no Serviços/Obras também sai, venha o departamento ou não
        ['5', 'Davi', '21/10/2026', 'Interjornada', '01:00', ''],
    ]
    assert upload(client, SourceReport.SUMMARY, csv_file(rows)).status_code == 201
    assert upload(client, SourceReport.REST, csv_file(rest)).status_code == 201
    davi = occurrences(employee_id='5')
    missing_break = davi[('5', '2026-10-22', Occurrence.MISSING_BREAK)]
    post_json(client, reverse('journey_audit:treatments-api', args=[missing_break.id]), {
        'treatment': Occurrence.BREAK_RECORDED, 'note': 'Lançado.', 'responsible': 'Carla',
    })

    # O Davi passa para o Serviços/Obras: o que não foi tratado sai, o tratado fica fora da conferência
    moved = [header, rows[1], *[[*row[:4], 'Serviços/Obras', *row[5:]] for row in rows[2:]]]
    response = upload(client, SourceReport.SUMMARY, csv_file(moved))
    assert response.status_code == 201
    assert response.json()['analysed_rows'] == 1
    assert set(occurrences()) == {
        ('1', '2026-10-21', Occurrence.SHORT_BREAK),
        ('1', '2026-10-21', Occurrence.LONG_OVERTIME),
        ('1', '2026-10-22', Occurrence.SHORT_REST),
        ('5', '2026-10-22', Occurrence.MISSING_BREAK),
    }
    missing_break.refresh_from_db()
    assert (missing_break.in_reports, missing_break.treatment) == (False, Occurrence.BREAK_RECORDED)


@pytest.mark.django_db
def test_migration_reanalyses_the_saved_competencies(client, editor, imported):
    # A competência foi analisada com as regras antigas: o intervalo do Bruno não existia
    Occurrence.objects.filter(type=Occurrence.MISSING_BREAK, employee_id='2').delete()
    imported.analysed_rows = 0
    imported.save()

    import_module('journey_audit.migrations.0007_reanalyse_competencies').reanalyse(apps, None)
    imported.refresh_from_db()
    assert imported.analysed_rows == 4
    assert ('2', '2026-10-25', Occurrence.MISSING_BREAK) in occurrences()


@pytest.mark.django_db
def test_leaves_report_does_not_touch_the_occurrences(client, editor, imported):
    assert client.post(reverse('journey_audit:competency-finish-api', args=[imported.id])).status_code == 200
    before = set(occurrences())

    response = upload(client, SourceReport.LEAVES, csv_file(LEAVES, name='afastamentos.csv'))
    assert response.status_code == 201
    report = response.json()['reports']['L']
    assert (report['file_name'], report['row_count']) == ('afastamentos.csv', 5)
    # Não cria nem tira ocorrência, nem reabre a conferência
    assert set(occurrences()) == before
    imported.refresh_from_db()
    assert imported.finished_at is not None


@pytest.mark.django_db
def test_rejects_leaves_report_without_the_period_and_the_reason(client, editor):
    response = upload(client, SourceReport.LEAVES, csv_file([['Matrícula', 'Nome'], ['1', 'Ana']]))
    assert response.status_code == 400
    assert response.json()['detail'] == (
        'O arquivo não tem as colunas Data início ou Dia e Motivo ou Tipo de afastamento ou Afastamento ou Descrição. '
        'Confira se é mesmo o relatório "Afastamentos".'
    )


@pytest.mark.django_db
def test_medical_leaves_ranking_counts_documents_and_days(client, editor, imported):
    url = reverse('journey_audit:competency-indicators-api', args=[imported.id])
    assert client.get(url).json()['medical_leaves'] == []

    assert upload(client, SourceReport.LEAVES, csv_file(LEAVES)).status_code == 201
    assert client.get(url).json()['medical_leaves'] == [
        {
            'employee_id': '1', 'employee_name': 'Ana Souza', 'location': 'Matriz', 'count': 2, 'days': 2,
            'reasons': ['Atestado Médico', 'Declaração Odontológica'],
        },
        {
            'employee_id': '2', 'employee_name': 'Bruno Lima', 'location': 'Não informado', 'count': 1, 'days': 1,
            'reasons': ['Declaração Médico/Odontológica'],
        },
    ]

    # Somando as competências, os dias de cada uma se somam, e o atestado que
    # atravessa duas competências, nos dois relatórios, conta uma vez só. O
    # relatório pode trazer o motivo com outro nome de coluna, e o Dia no lugar do período.
    assert upload(client, SourceReport.LEAVES, csv_file([
        ['Matrícula', 'Nome', 'Data início', 'Data fim', 'Tipo de afastamento', 'ID Afastamento'],
        ['1', 'Ana Souza', '20/11/2026', '22/11/2026', 'Atestado médico', '20'],
        ['5', 'Eva', '19/12/2026', '22/12/2026', 'Atestado Médico', '30'],
    ]), start='2026-11-21', end='2026-12-20').status_code == 201
    assert upload(client, SourceReport.LEAVES, csv_file([
        ['Matrícula', 'Nome', 'Dia', 'Data início', 'Data fim', 'Motivo', 'ID Afastamento'],
        ['5', 'Eva', '', '19/12/2026', '22/12/2026', 'Atestado Médico', '30'],
        ['6', '', '21/12/2026', '', '', 'Declaração Médica', ''],
    ]), start='2026-12-21', end='2027-01-20').status_code == 201
    ranking = client.get(reverse('journey_audit:indicators-api')).json()['medical_leaves']
    assert [(row['employee_id'], row['employee_name'], row['count'], row['days']) for row in ranking] == [
        ('1', 'Ana Souza', 3, 4),
        ('2', 'Bruno Lima', 1, 1),
        ('5', 'Eva', 1, 4),
        ('6', 'Sem nome', 1, 1),
    ]


@pytest.mark.django_db
def test_treatment_shows_the_leaves_of_the_day_without_reclassifying(client, editor, imported):
    assert upload(client, SourceReport.ODD_PUNCHES, csv_file(ODD_PUNCHES)).status_code == 201
    odd_punches = Occurrence.objects.get(type=Occurrence.ODD_PUNCHES)
    missing_break = Occurrence.objects.get(type=Occurrence.MISSING_BREAK, employee_id='1')

    def leaves(occurrence):
        return client.get(reverse('journey_audit:treatments-api', args=[occurrence.id])).json()['leaves']

    # Sem o relatório de afastamentos, não há o que cruzar
    assert leaves(odd_punches) is None

    assert upload(client, SourceReport.LEAVES, csv_file(LEAVES)).status_code == 201
    assert leaves(odd_punches) == [{'reason': 'Suspensão', 'start': '2026-10-25', 'end': '2026-10-26'}]
    assert leaves(missing_break) == [
        {'reason': 'Atestado Médico', 'start': '2026-10-20', 'end': '2026-10-22'},
        {'reason': 'Declaração Odontológica', 'start': '2026-10-22', 'end': '2026-10-22'},
    ]
    assert leaves(make_occurrence(imported, date(2026, 10, 30), employee='1')) == []

    # A batida ímpar continua batida ímpar
    odd_punches.refresh_from_db()
    assert odd_punches.type == Occurrence.ODD_PUNCHES


@pytest.mark.django_db
def test_competency_lists_the_leaves_of_the_month(client, editor, imported):
    rows = [
        ['Matrícula', 'Nome', 'Dia', 'Data início', 'Data fim', 'Motivo', 'ID Afastamento', 'Localização', 'Departamento'],
        # O mesmo afastamento repetido em cada dia conta uma vez
        ['1', 'Ana', '', '25/10/2026', '27/10/2026', 'Atestado Médico', '7', 'Matriz', 'RH'],
        ['1', 'Ana', '', '25/10/2026', '27/10/2026', 'Atestado Médico', '7', 'Matriz', 'RH'],
        # Sem a Data fim, o afastamento segue até o fim da competência
        ['2', 'Bruno', '', '15/11/2026', '', 'Licença INSS', '', 'Frota', 'RH'],
        # Sem ID, cada dia do relatório é um afastamento
        ['3', 'Carla', '26/10/2026', '', '', 'Suspensão', '', '', 'RH'],
        ['3', 'Carla', '27/10/2026', '', '', 'Suspensão', '', '', 'RH'],
        # O dia já contado da Ana não conta de novo; o Serviços/Obras e a totalização ficam de fora
        ['1', 'Ana', '26/10/2026', '', '', 'Declaração de comparecimento', '', 'Matriz', 'RH'],
        ['4', 'Davi', '26/10/2026', '', '', 'Atestado Médico', '', 'Obra', 'Serviços/Obras'],
        ['', 'Total', '', '', '', 'Atestado Médico', '', '', ''],
    ]
    response = upload(client, SourceReport.LEAVES, csv_file(rows))
    assert response.status_code == 201
    leaves = response.json()['leaves']
    assert sorted((event['employee_id'], event['reason'], event['medical'], event['periods']) for event in leaves['events']) == [
        ('1', 'Atestado Médico', True, [['2026-10-25', '2026-10-27']]),
        ('1', 'Declaração de comparecimento', True, [['2026-10-26', '2026-10-26']]),
        ('2', 'Licença INSS', False, [['2026-11-15', None]]),
        ('3', 'Suspensão', False, [['2026-10-26', '2026-10-26']]),
        ('3', 'Suspensão', False, [['2026-10-27', '2026-10-27']]),
    ]
    # 3 dias da Ana, 6 do Bruno (15 a 20/11) e 2 da Carla
    assert leaves['days'] == 11

    # O afastamento em aberto cobre os dias depois do início
    def leaves_of(day):
        occurrence = make_occurrence(imported, day, employee='2')
        return client.get(reverse('journey_audit:treatments-api', args=[occurrence.id])).json()['leaves']

    assert leaves_of(date(2026, 11, 14)) == []
    assert leaves_of(date(2026, 11, 18)) == [{'reason': 'Licença INSS', 'start': '2026-11-15', 'end': None}]


@pytest.mark.django_db
def test_employee_comparison_puts_each_competency_side_by_side(client, editor):
    previous = Competency.objects.create(start_date=date(2026, 9, 21), end_date=date(2026, 10, 20))
    current = Competency.objects.create(start_date=date(2026, 10, 21), end_date=date(2026, 11, 20))
    make_occurrence(previous, date(2026, 10, 1), type=Occurrence.SHORT_BREAK, minutes=20)
    make_occurrence(current, date(2026, 10, 22), type=Occurrence.SHORT_BREAK, minutes=15, location='Obras')
    make_occurrence(current, date(2026, 10, 23), type=Occurrence.SHORT_BREAK, minutes=10, location='Obras')
    make_occurrence(current, date(2026, 10, 24), type=Occurrence.SHORT_BREAK, in_reports=False)
    make_occurrence(current, date(2026, 10, 22), type=Occurrence.OVERTIME, employee='11', minutes=90)
    url = reverse('journey_audit:employee-comparison-api')

    def compare(indicator, *competencies):
        response = client.get(url, {'indicator': indicator, 'competencies': [item.id for item in competencies]})
        assert response.status_code == 200
        return response.json()['employees']

    assert compare('intra', previous, current) == [{
        'employee_id': '10', 'employee_name': 'Colaborador 10', 'location': 'Obras',
        'types': ['Intrajornada inferior a 1h'], 'values': {str(previous.id): 1, str(current.id): 2}, 'days': {},
    }]
    # Só quem tem registro nas competências escolhidas
    assert compare('intra', previous)[0]['values'] == {str(previous.id): 1}
    assert [(row['employee_id'], row['values']) for row in compare('extra', previous, current)] == [
        ('11', {str(current.id): 90}),
    ]
    assert [(row['employee_id'], row['values']) for row in compare('occurrences', current)] == [
        ('10', {str(current.id): 2}), ('11', {str(current.id): 1}),
    ]

    assert upload(client, SourceReport.BANK_HOURS, csv_file(BANK_HOURS)).status_code == 201
    assert upload(client, SourceReport.LEAVES, csv_file(LEAVES)).status_code == 201
    assert [(row['employee_id'], row['location'], row['values']) for row in compare('bank', previous, current)] == [
        ('1', 'Curitiba', {str(current.id): -90}), ('2', 'Londrina', {str(current.id): 735}),
    ]
    medical = compare('medical', current)
    assert [(row['employee_id'], row['values'], row['days'], row['types']) for row in medical] == [
        ('1', {str(current.id): 2}, {str(current.id): 2}, ['Atestado Médico', 'Declaração Odontológica']),
        ('2', {str(current.id): 1}, {str(current.id): 1}, ['Declaração Médico/Odontológica']),
    ]

    assert client.get(url, {'indicator': 'occurrences', 'types': 'Z'}).status_code == 400
    assert client.get(url, {'indicator': 'outro'}).status_code == 400
    assert client.get(url, {'indicator': 'intra', 'competencies': 'x'}).status_code == 400
    assert client.get(url, {'indicator': 'intra'}).json() == {'employees': []}


@pytest.mark.django_db
def test_employee_comparison_counts_the_chosen_types_and_lists_everyone_in_the_summary(client, editor, imported):
    # Outra ocorrência também põe o colaborador na lista, com zero nos tipos escolhidos
    make_occurrence(imported, date(2026, 10, 30), type=Occurrence.SHORT_BREAK, employee='99')
    url = reverse('journey_audit:employee-comparison-api')

    def compare(*types):
        response = client.get(url, {'indicator': 'occurrences', 'competencies': [imported.id], 'types': types})
        assert response.status_code == 200
        return {row['employee_id']: row['values'].get(str(imported.id), 0) for row in response.json()['employees']}

    # O Bruno está no Sumarizado sem hora extra: entra com zero
    assert compare(Occurrence.OVERTIME) == {'1': 1, '2': 0, '99': 0}
    assert compare(Occurrence.OVERTIME, Occurrence.LONG_OVERTIME) == {'1': 2, '2': 0, '99': 0}
    assert compare()['99'] == 1


WEEKEND_HEADER = [
    'Matrícula', 'Nome', 'Dia', 'Localização', 'Departamento', 'Escala',
    'Batida 1', 'Batida 2', 'Batida 3', 'Batida 4',
]

WEEKEND = [
    # Sábado de Serviços/Obras na 1.7: mais de 4h, ou batida depois das 12h mesmo com menos
    ['001', 'Ana Souza', '24/10/2026', 'Obra Norte', 'Serviços/Obras', '1.7 Obras', '08:00', '12:30', '', ''],
    ['5', 'Eva Rocha', '24/10/2026', 'Obra Sul', 'Serviços/Obras', '1.7 Obras', '09:00', '12:30', '', ''],
    # Na 1.9, só mais de 4h somadas pelos pares de batidas, comece quando começar
    ['6', 'Fábio Reis', '24/10/2026', 'Obra Sul', 'Serviços/Obras', '1.9 Obras', '10:00', '13:00', '', ''],
    ['7', 'Gil Prado', '24/10/2026', 'Obra Sul', 'Serviços/Obras', '1.9 Obras', '07:00', '11:00', '12:00', '13:00'],
    # Exatamente 4h não é alerta
    ['8', 'Hugo Melo', '24/10/2026', 'Obra Sul', 'Serviços/Obras', '1.9 Obras', '07:00', '11:00', '', ''],
    # Vale o Departamento, não a Localização; e só as escalas 1.7 e 1.9
    ['3', 'Carla Dias', '24/10/2026', 'Serviços/Obras', 'Administrativo', '1.9 Obras', '07:00', '13:00', '', ''],
    ['2', 'Bruno Lima', '24/10/2026', 'Frota', 'Serviços/Obras', '97.1 Seg a Sex', '07:00', '11:00', '12:00', '16:00'],
    # Domingo trabalhado com descanso no domingo da escala
    ['2', 'Bruno Lima', '25/10/2026', 'Frota', '', '97.1 Seg a Sex', '08:00', '12:00', '', ''],
    # A 12x36 não tem descanso fixo; sem batida e fora da competência também não entram
    ['3', 'Carla Dias', '25/10/2026', 'Matriz', '', '1.11 12x36', '07:00', '19:00', '', ''],
    ['4', 'Davi', '25/10/2026', 'Matriz', '', '97.1 Seg a Sex', '', '', '', ''],
    ['4', 'Davi', '18/10/2026', 'Matriz', '', '97.1 Seg a Sex', '08:00', '12:00', '', ''],
]


@pytest.mark.django_db
def test_weekend_report_finds_saturday_alerts_of_services_works_and_unexpected_sundays(client, editor, imported):
    response = upload(client, SourceReport.WEEKEND, csv_file([WEEKEND_HEADER, *WEEKEND]))
    assert response.status_code == 201
    assert response.json()['reports']['W']['row_count'] == 11

    found = occurrences(type__in=Occurrence.WEEKEND_TYPES)
    assert {key: (o.location, o.minutes, o.evidence) for key, o in found.items()} == {
        ('1', '2026-10-24', Occurrence.SATURDAY_WITHOUT_BREAK): (
            'Obra Norte', 270,
            'Batida 1: 08:00 · Batida 2: 12:30. Escala 1.7, Departamento Serviços/Obras: 4h 30min trabalhadas '
            'pelas batidas. Regra: batida depois das 12h ou mais de 4h trabalhadas.',
        ),
        ('5', '2026-10-24', Occurrence.SATURDAY_WITHOUT_BREAK): (
            'Obra Sul', 210,
            'Batida 1: 09:00 · Batida 2: 12:30. Escala 1.7, Departamento Serviços/Obras: 3h 30min trabalhadas '
            'pelas batidas. Regra: batida depois das 12h ou mais de 4h trabalhadas.',
        ),
        ('7', '2026-10-24', Occurrence.SATURDAY_WITHOUT_BREAK): (
            'Obra Sul', 300,
            'Batida 1: 07:00 · Batida 2: 11:00 · Batida 3: 12:00 · Batida 4: 13:00. Escala 1.9, Departamento '
            'Serviços/Obras: 5h 00min trabalhadas pelas batidas. Regra: mais de 4h trabalhadas.',
        ),
        ('2', '2026-10-25', Occurrence.SUNDAY_WORK): (
            'Frota', 240, 'Batida 1: 08:00 · Batida 2: 12:00. A escala 97.1 Seg a Sex prevê descanso no domingo.',
        ),
    }
    # O relatório de fim de semana não entra na contagem do Sumarizado
    imported.refresh_from_db()
    assert imported.analysed_rows == 4

    # Importar o Sumarizado de novo não tira o sábado da obra
    assert upload(client, SourceReport.SUMMARY, csv_file([SUMMARY_HEADER, *SUMMARY])).status_code == 201
    assert set(occurrences(type__in=Occurrence.WEEKEND_TYPES)) == set(found)


@pytest.mark.django_db
def test_saturday_alert_is_treated_and_the_sunday_is_informative(client, editor):
    assert upload(client, SourceReport.WEEKEND, csv_file([WEEKEND_HEADER, *WEEKEND])).status_code == 201
    saturday = Occurrence.objects.get(type=Occurrence.SATURDAY_WITHOUT_BREAK, employee_id='1')
    sunday = Occurrence.objects.get(type=Occurrence.SUNDAY_WORK)
    # O ajuste mensal é só da batida ímpar: não impede o ajuste do sábado
    make_occurrence(saturday.competency, date(2026, 10, 22), employee='1', treatment=Occurrence.ADJUSTED)

    def treat(occurrence, treatment):
        return post_json(client, reverse('journey_audit:treatments-api', args=[occurrence.id]), {
            'treatment': treatment, 'note': 'Ajuste lançado no Ahgora.', 'responsible': 'Carla',
        })

    assert treat(saturday, Occurrence.BREAK_RECORDED).status_code == 400
    assert treat(saturday, Occurrence.ADJUSTED).status_code == 201
    assert treat(sunday, Occurrence.ADJUSTED).status_code == 400
    history = client.get(reverse('journey_audit:treatments-api', args=[saturday.id])).json()['treatments']
    assert [entry['treatment'] for entry in history] == [Occurrence.ADJUSTED]


@pytest.mark.django_db
def test_partial_absence_shows_whether_a_document_was_found(client, editor, imported):
    absences = [
        ['Matrícula', 'Dia', 'Ausência parcial', 'Declaração'],
        ['001', '21/10/2026', '-00:30', ''],
        ['001', '22/10/2026', '-00:20', ''],
        ['2', '25/10/2026', '-01:00', 'Declaração de comparecimento'],
    ]
    assert upload(client, SourceReport.ABSENCES, csv_file(absences)).status_code == 201
    assert client.post(reverse('journey_audit:competency-finish-api', args=[imported.id])).status_code == 200

    def documents():
        return {
            (item['employee_id'], item['day']): (item['declaration'], item['leave'])
            for item in client.get(reverse('journey_audit:competency-api', args=[imported.id])).json()['occurrences']
            if item['type'] == Occurrence.NEGATIVE_BALANCE
        }

    assert documents() == {
        ('1', '2026-10-21'): ('', ''), ('1', '2026-10-22'): ('', ''), ('2', '2026-10-25'): ('Declaração de comparecimento', ''),
    }
    assert Occurrence.objects.get(type=Occurrence.NEGATIVE_BALANCE, employee_id='1', day=date(2026, 10, 21)).evidence.endswith(
        'Nenhuma declaração ou afastamento encontrado nos relatórios importados.'
    )

    # O relatório de afastamentos chegado depois também conta, sem reabrir a conferência
    assert upload(client, SourceReport.LEAVES, csv_file(LEAVES)).status_code == 201
    assert documents() == {
        ('1', '2026-10-21'): ('', 'Atestado Médico'),
        ('1', '2026-10-22'): ('', 'Atestado Médico, Declaração Odontológica'),
        ('2', '2026-10-25'): ('Declaração de comparecimento', 'Suspensão'),
    }
    assert Occurrence.objects.get(type=Occurrence.NEGATIVE_BALANCE, employee_id='1', day=date(2026, 10, 22)).evidence.endswith(
        'Declaração ou afastamento encontrado: Atestado Médico, Declaração Odontológica.'
    )
    imported.refresh_from_db()
    assert imported.finished_at is not None


@pytest.mark.django_db
def test_migration_marks_the_documents_of_the_saved_partial_absences(client, editor, imported):
    assert upload(client, SourceReport.ABSENCES, csv_file(ABSENCES)).status_code == 201
    # A competência foi analisada antes da indicação da declaração
    Occurrence.objects.update(declaration='', leave='')

    import_module('journey_audit.migrations.0008_weekend_and_partial_absence_documents').reanalyse(apps, None)
    assert Occurrence.objects.get(type=Occurrence.NEGATIVE_BALANCE).leave == 'Atestado médico'
