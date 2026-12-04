import re
from django.db import models
from django.core.exceptions import ValidationError


class ContributorCnae(models.Model):
    """CNAEs que fazem o cliente/fornecedor ser contribuinte (ou isento) do ICMS no RM."""
    # Cabe o código formatado (41.20-4-00); o clean guarda só os dígitos
    code = models.CharField(
        max_length=10,
        unique=True,
        error_messages={'unique': 'Este CNAE já está cadastrado.'},
        help_text='Divisão (41), grupo (41.2), classe (41.20-4) ou subclasse (41.20-4-00). O código mais específico decide.',
        verbose_name='CNAE',
    )
    description = models.CharField(max_length=255, blank=True, verbose_name='Descrição')
    counts = models.BooleanField(default=False, verbose_name='Contabiliza?')

    def clean(self):
        self.code = re.sub(r'\D', '', self.code)
        if not 2 <= len(self.code) <= 7:
            raise ValidationError({'code': 'Informe de 2 a 7 dígitos do CNAE (divisão, grupo, classe ou subclasse).'})

    @classmethod
    def matches(cls, cnaes) -> dict:
        """Os códigos cadastrados que são começo de algum dos CNAEs, com o "Contabiliza?" de cada um."""
        prefixes = {cnae[:size] for cnae in cnaes for size in range(2, 8)}
        return dict(cls.objects.filter(code__in=prefixes).order_by('code').values_list('code', 'counts'))

    @classmethod
    def covers(cls, cnaes, counts=None) -> bool:
        """Algum dos CNAEs conta? Cada um segue o cadastro mais específico que seja começo dele."""
        counts = cls.matches(cnaes) if counts is None else counts
        for cnae in cnaes:
            best = max((code for code in counts if cnae.startswith(code)), key=len, default=None)
            if best is not None and counts[best]:
                return True
        return False

    def __str__(self):
        return f'{self.code} - {self.description}' if self.description else self.code

    class Meta:
        ordering = ['code']
        verbose_name = 'CNAE de Contribuinte'
        verbose_name_plural = 'CNAEs de Contribuinte'


class ContributorLegalNature(models.Model):
    """Naturezas jurídicas que permitem o cliente/fornecedor ser contribuinte; sem cadastro que contabilize, é não contribuinte."""
    # Cabe o código formatado (206-2); o clean guarda só os dígitos
    code = models.CharField(
        max_length=5,
        unique=True,
        error_messages={'unique': 'Esta natureza jurídica já está cadastrada.'},
        help_text='Começo do código (2, 20, 206) ou o código inteiro (206-2). O código mais específico decide.',
        verbose_name='Natureza jurídica',
    )
    description = models.CharField(max_length=255, blank=True, verbose_name='Descrição')
    counts = models.BooleanField(default=False, verbose_name='Contabiliza?')

    def clean(self):
        self.code = re.sub(r'\D', '', self.code)
        if not 1 <= len(self.code) <= 4:
            raise ValidationError({'code': 'Informe de 1 a 4 dígitos da natureza jurídica.'})

    @classmethod
    def match(cls, nature: str):
        """O cadastro mais específico que seja começo da natureza, ou None."""
        prefixes = [nature[:size] for size in range(1, len(nature) + 1)]
        return max(cls.objects.filter(code__in=prefixes), key=lambda item: len(item.code), default=None)

    def __str__(self):
        return f'{self.code} - {self.description}' if self.description else self.code

    class Meta:
        ordering = ['code']
        verbose_name = 'Natureza Jurídica de Contribuinte'
        verbose_name_plural = 'Naturezas Jurídicas de Contribuinte'


STATES = (
    'AC', 'AL', 'AM', 'AP', 'BA', 'CE', 'DF', 'ES', 'GO', 'MA', 'MG', 'MS', 'MT', 'PA',
    'PB', 'PE', 'PI', 'PR', 'RJ', 'RN', 'RO', 'RR', 'RS', 'SC', 'SE', 'SP', 'TO',
)


class ContributorState(models.Model):
    """UFs e se aceitam o contribuinte isento; a UF sem cadastro aceita."""
    code = models.CharField(
        max_length=2,
        unique=True,
        choices=[(state, state) for state in STATES],
        error_messages={'unique': 'Esta UF já está cadastrada.'},
        verbose_name='UF',
    )
    accepts_exempt = models.BooleanField(default=False, verbose_name='Aceita isento?')

    @classmethod
    def accepts(cls, state: str) -> bool:
        """Só a UF cadastrada com "Aceita isento?" desmarcado recusa o isento."""
        return not cls.objects.filter(code=state.upper(), accepts_exempt=False).exists()

    def __str__(self):
        return self.code

    class Meta:
        ordering = ['code']
        verbose_name = 'UF do Contribuinte Isento'
        verbose_name_plural = 'UFs do Contribuinte Isento'
