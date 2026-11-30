from django.conf import settings
from django.db import models


class Competency(models.Model):
    start_date = models.DateField(verbose_name='Início')
    end_date = models.DateField(verbose_name='Fim')
    analysed_rows = models.PositiveIntegerField(
        default=0,
        verbose_name='Registros analisados',
        help_text='Linhas do Sumarizado que caíram dentro da competência na última análise.',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='+',
        verbose_name='Criada por'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Criada em')
    finished_at = models.DateTimeField(blank=True, null=True, verbose_name='Conferência finalizada em')
    finished_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='+',
        verbose_name='Finalizada por'
    )

    def __str__(self):
        return f'{self.start_date:%d/%m/%Y} a {self.end_date:%d/%m/%Y}'

    class Meta:
        ordering = ['-start_date', '-end_date']
        verbose_name = 'Competência'
        verbose_name_plural = 'Competências'
        constraints = [
            models.UniqueConstraint(
                fields=['start_date', 'end_date'],
                name='unique_competency_period',
                violation_error_message='Já existe uma competência com este período.',
            ),
        ]


class SourceReport(models.Model):
    ODD_PUNCHES = 'I'
    ABSENCES = 'A'
    SUMMARY = 'S'
    WEEKEND = 'W'
    REST = 'N'
    BANK_HOURS = 'B'
    LEAVES = 'L'
    TYPES = [
        (ODD_PUNCHES, 'Batidas ímpares'),
        (ABSENCES, 'Ausências'),
        (SUMMARY, 'Sumarizado'),
        (WEEKEND, 'Sumarizado de sábado e domingo'),
        (REST, 'Interjornada'),
        (LEAVES, 'Afastamentos'),
        (BANK_HOURS, 'Banco de horas'),
    ]
    # Relatórios que não geram ocorrência e não reabrem a conferência. Os
    # afastamentos ainda refazem a análise: dizem se a ausência parcial tem
    # declaração ou afastamento
    INFORMATIVE = (BANK_HOURS, LEAVES)

    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name='reports', verbose_name='Competência')
    type = models.CharField(max_length=1, choices=TYPES, verbose_name='Relatório')
    file_name = models.CharField(max_length=255, verbose_name='Arquivo')
    # Só as colunas que a análise usa: o relatório é guardado para a competência
    # poder ser analisada de novo quando chegar um dos outros. O banco de horas e
    # os afastamentos não entram na análise: as linhas deles são os saldos de cada
    # colaborador e os períodos de afastamento, consultados à parte.
    rows = models.JSONField(default=list, verbose_name='Linhas')
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name='Enviado por'
    )
    uploaded_at = models.DateTimeField(auto_now=True, verbose_name='Enviado em')

    def __str__(self):
        return f'{self.get_type_display()} - {self.competency}'

    class Meta:
        ordering = ['competency', 'type']
        verbose_name = 'Relatório do Ahgora'
        verbose_name_plural = 'Relatórios do Ahgora'
        constraints = [
            models.UniqueConstraint(fields=['competency', 'type'], name='unique_report_per_competency'),
        ]


class Occurrence(models.Model):
    ODD_PUNCHES = 'I'
    ABSENCE = 'F'
    MISSING_BREAK = 'M'
    SHORT_BREAK = 'J'
    SHORT_REST = 'N'
    OVERTIME = 'E'
    LONG_OVERTIME = 'H'
    NEGATIVE_BALANCE = 'S'
    LEAVE = 'A'
    SATURDAY_WITHOUT_BREAK = 'B'
    SUNDAY_WORK = 'D'
    TYPES = [
        (ODD_PUNCHES, 'Batidas ímpares'),
        (ABSENCE, 'Falta a confirmar'),
        (MISSING_BREAK, 'Intervalo sem marcações suficientes'),
        (SHORT_BREAK, 'Intrajornada inferior a 1h'),
        (SHORT_REST, 'Interjornada inferior a 11h'),
        (OVERTIME, 'Horas extras'),
        (LONG_OVERTIME, 'Horas extras acima de 2h'),
        (NEGATIVE_BALANCE, 'Saldo negativo de jornada'),
        (LEAVE, 'Afastamento informado'),
        (SATURDAY_WITHOUT_BREAK, 'Alerta de sábado em Serviços/Obras'),
        (SUNDAY_WORK, 'Trabalho em domingo não previsto'),
    ]
    # Vêm do Sumarizado de sábado e domingo, que traz também as obras
    WEEKEND_TYPES = (SATURDAY_WITHOUT_BREAK, SUNDAY_WORK)

    ADJUSTED = 'A'
    ADJUSTMENT_REFUSED = 'R'
    ABSENCE_CONFIRMED = 'F'
    JUSTIFIED_CERTIFICATE = 'T'
    JUSTIFIED_DECLARATION = 'D'
    JUSTIFIED_OTHER = 'O'
    SUSPENSION = 'S'
    BREAK_RECORDED = 'L'
    NOT_NEEDED = 'C'
    NOT_APPLICABLE = 'N'
    TREATMENTS = [
        (ADJUSTED, 'Ajuste realizado'),
        (ADJUSTMENT_REFUSED, 'Ajuste recusado — ajuste mensal já utilizado'),
        (ABSENCE_CONFIRMED, 'Falta confirmada'),
        (JUSTIFIED_CERTIFICATE, 'Justificada — atestado'),
        (JUSTIFIED_DECLARATION, 'Justificada — declaração'),
        (JUSTIFIED_OTHER, 'Justificada — outro motivo'),
        (SUSPENSION, 'Suspensão'),
        (BREAK_RECORDED, 'Intervalo lançado'),
        (NOT_NEEDED, 'Não necessário após conferência'),
        (NOT_APPLICABLE, 'Não procede'),
    ]

    # Só estes tipos pedem conferência do RH; os demais são alertas informativos.
    # A tratativa em branco é a ocorrência ainda pendente.
    TREATMENTS_BY_TYPE = {
        ODD_PUNCHES: (ADJUSTED, ADJUSTMENT_REFUSED, NOT_APPLICABLE),
        ABSENCE: (
            ABSENCE_CONFIRMED, JUSTIFIED_CERTIFICATE, JUSTIFIED_DECLARATION, JUSTIFIED_OTHER,
            SUSPENSION, NOT_APPLICABLE,
        ),
        MISSING_BREAK: (BREAK_RECORDED, NOT_NEEDED),
        SATURDAY_WITHOUT_BREAK: (ADJUSTED, NOT_APPLICABLE),
    }

    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name='occurrences', verbose_name='Competência')
    day = models.DateField(verbose_name='Data')
    employee_id = models.CharField(max_length=30, verbose_name='Matrícula')
    employee_name = models.CharField(max_length=150, verbose_name='Colaborador')
    location = models.CharField(max_length=150, verbose_name='Localização')
    scale = models.CharField(max_length=255, blank=True, verbose_name='Escala')
    type = models.CharField(max_length=1, choices=TYPES, verbose_name='Ocorrência')
    evidence = models.TextField(verbose_name='Evidência')
    minutes = models.PositiveIntegerField(
        blank=True,
        null=True,
        verbose_name='Minutos',
        help_text='O tempo que a ocorrência mede: as horas extras do dia, o que faltou para 1h de intervalo, '
                  'o tempo de infração da interjornada ou as horas realizadas no sábado e no domingo.',
    )
    declaration = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Declaração encontrada',
        help_text='Na ausência parcial: a declaração que o relatório de ausências traz no dia.',
    )
    leave = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Afastamento encontrado',
        help_text='Na ausência parcial: os afastamentos do dia, do relatório de afastamentos ou do de ausências.',
    )
    in_reports = models.BooleanField(
        default=True,
        verbose_name='Presente nos relatórios',
        help_text='Desmarcada quando a ocorrência deixa de aparecer num relatório importado depois. '
                  'Ela sai da conferência, mas continua contando na recorrência e no ajuste mensal.',
    )
    treatment = models.CharField(max_length=1, choices=TREATMENTS, blank=True, verbose_name='Tratativa')
    note = models.TextField(blank=True, verbose_name='Observação')
    responsible = models.CharField(max_length=150, blank=True, verbose_name='Responsável')
    treated_at = models.DateTimeField(blank=True, null=True, verbose_name='Tratada em')

    @property
    def is_actionable(self):
        return self.type in self.TREATMENTS_BY_TYPE

    def __str__(self):
        return f'{self.get_type_display()} - {self.employee_name} ({self.day:%d/%m/%Y})'

    class Meta:
        ordering = ['day', 'employee_name', 'employee_id', 'type']
        verbose_name = 'Ocorrência de Jornada'
        verbose_name_plural = 'Ocorrências de Jornada'
        constraints = [
            models.UniqueConstraint(
                fields=['competency', 'day', 'employee_id', 'type'],
                name='unique_occurrence_per_competency',
            ),
        ]


class OccurrenceTreatment(models.Model):
    occurrence = models.ForeignKey(Occurrence, on_delete=models.CASCADE, related_name='treatments', verbose_name='Ocorrência')
    treatment = models.CharField(max_length=1, choices=Occurrence.TREATMENTS, blank=True, verbose_name='Tratativa')
    note = models.TextField(verbose_name='Observação')
    responsible = models.CharField(max_length=150, verbose_name='Responsável')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name='Usuário'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Data')

    def __str__(self):
        return f'{self.get_treatment_display() or "Pendente"} - {self.occurrence}'

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name = 'Tratativa de Ocorrência'
        verbose_name_plural = 'Tratativas de Ocorrência'


class BankHoursNote(models.Model):
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name='bank_hours_notes', verbose_name='Competência')
    employee_id = models.CharField(max_length=30, verbose_name='Matrícula')
    note = models.TextField(blank=True, verbose_name='Observação')
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name='Atualizada por'
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Atualizada em')

    def __str__(self):
        return f'{self.employee_id} - {self.competency}'

    class Meta:
        ordering = ['competency', 'employee_id']
        verbose_name = 'Observação do Banco de Horas'
        verbose_name_plural = 'Observações do Banco de Horas'
        constraints = [
            models.UniqueConstraint(fields=['competency', 'employee_id'], name='unique_bank_hours_note_per_employee'),
        ]
