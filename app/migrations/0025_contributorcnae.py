from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('app', '0024_user_session_version'),
    ]

    operations = [
        migrations.CreateModel(
            name='ContributorCnae',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(error_messages={'unique': 'Este CNAE já está cadastrado.'}, help_text='Divisão (41), grupo (41.2), classe (41.20-4) ou subclasse (41.20-4-00). O código mais específico decide.', max_length=10, unique=True, verbose_name='CNAE')),
                ('description', models.CharField(blank=True, max_length=255, verbose_name='Descrição')),
                ('counts', models.BooleanField(default=False, verbose_name='Contabiliza?')),
            ],
            options={
                'verbose_name': 'CNAE de Contribuinte',
                'verbose_name_plural': 'CNAEs de Contribuinte',
                'ordering': ['code'],
            },
        ),
    ]
