from django.db import migrations, models


def reanalyse(apps, schema_editor):
    """
    Refaz a análise das competências salvas para marcar a declaração ou o
    afastamento das ausências parciais, com os relatórios que já estão guardados.
    Como na 0007, roda a análise do código atual e só onde já há competência.
    """
    from journey_audit.audit import analyse
    from journey_audit.models import Competency

    for competency in Competency.objects.select_for_update().order_by('start_date'):
        analyse(competency)
        competency.save(update_fields=['analysed_rows'])


class Migration(migrations.Migration):

    dependencies = [
        ('journey_audit', '0007_reanalyse_competencies'),
    ]

    operations = [
        migrations.AddField(
            model_name='occurrence',
            name='declaration',
            field=models.CharField(blank=True, help_text='Na ausência parcial: a declaração que o relatório de ausências traz no dia.', max_length=255, verbose_name='Declaração encontrada'),
        ),
        migrations.AddField(
            model_name='occurrence',
            name='leave',
            field=models.CharField(blank=True, help_text='Na ausência parcial: os afastamentos do dia, do relatório de afastamentos ou do de ausências.', max_length=255, verbose_name='Afastamento encontrado'),
        ),
        migrations.AlterField(
            model_name='occurrence',
            name='minutes',
            field=models.PositiveIntegerField(blank=True, help_text='O tempo que a ocorrência mede: as horas extras do dia, o que faltou para 1h de intervalo, o tempo de infração da interjornada ou as horas realizadas no sábado e no domingo.', null=True, verbose_name='Minutos'),
        ),
        migrations.AlterField(
            model_name='occurrence',
            name='type',
            field=models.CharField(choices=[('I', 'Batidas ímpares'), ('F', 'Falta a confirmar'), ('M', 'Intervalo sem marcações suficientes'), ('J', 'Intrajornada inferior a 1h'), ('N', 'Interjornada inferior a 11h'), ('E', 'Horas extras'), ('H', 'Horas extras acima de 2h'), ('S', 'Saldo negativo de jornada'), ('A', 'Afastamento informado'), ('B', 'Alerta de sábado em Serviços/Obras'), ('D', 'Trabalho em domingo não previsto')], max_length=1, verbose_name='Ocorrência'),
        ),
        migrations.AlterField(
            model_name='sourcereport',
            name='type',
            field=models.CharField(choices=[('I', 'Batidas ímpares'), ('A', 'Ausências'), ('S', 'Sumarizado'), ('W', 'Sumarizado de sábado e domingo'), ('N', 'Interjornada'), ('L', 'Afastamentos'), ('B', 'Banco de horas')], max_length=1, verbose_name='Relatório'),
        ),
        migrations.RunPython(reanalyse, migrations.RunPython.noop),
    ]
