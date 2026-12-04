from django.db import models
from django.contrib import admin
from .users import User


class TonerLocation(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name='Impressora / Setor')

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']
        verbose_name = 'Local de Toner'
        verbose_name_plural = 'Locais de Toner'


class Toner(models.Model):
    name = models.CharField(
        max_length=100,
        unique=True,
        error_messages={'unique': 'Já existe um toner cadastrado com este nome.'},
        verbose_name='Modelo'
    )
    location = models.ForeignKey(
        TonerLocation,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        verbose_name='Impressora / Setor'
    )
    observations = models.CharField(max_length=255, blank=True, verbose_name='Observação')
    quantity = models.PositiveIntegerField(default=0, verbose_name='Quantidade')
    minimum_quantity = models.PositiveIntegerField(
        default=1,
        verbose_name='Quantidade Mínima',
        help_text='Quando a quantidade chegar a este valor o toner é sinalizado para compra.',
    )
    idprd = models.PositiveIntegerField(
        blank=True,
        null=True,
        unique=True,
        error_messages={'unique': 'Já existe um toner cadastrado com este IDPRD.'},
        verbose_name='IDPRD',
        help_text='Código do produto no RM. Sem ele o toner não pode ser solicitado pelo portal.',
    )
    requested_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name='Quantidade Solicitada',
        help_text='Quantidade pedida ao RM e ainda não recebida. Diminui conforme as entradas são registradas.',
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Atualizado em')

    @property
    def is_low(self):
        return self.quantity <= self.minimum_quantity

    # O que haverá em estoque quando chegar tudo o que já foi solicitado
    @property
    def expected_quantity(self):
        return self.quantity + self.requested_quantity

    @admin.display(boolean=True, description='Estoque OK')
    def is_stock_ok(self):
        return not self.is_low

    def __str__(self):
        return f'{self.name} ({self.location})' if self.location else self.name

    class Meta:
        ordering = ['location__name', 'name']
        verbose_name = 'Toner'
        verbose_name_plural = 'Toners'
        permissions = [
            ('request_toner', 'Can request toners'),
        ]


class TonerMovement(models.Model):
    ENTRY = 'E'
    EXIT = 'S'
    TYPES = [
        (ENTRY, 'Entrada'),
        (EXIT, 'Saída'),
    ]

    toner = models.ForeignKey(Toner, on_delete=models.CASCADE, related_name='movements', verbose_name='Toner')
    type = models.CharField(max_length=1, choices=TYPES, verbose_name='Tipo')
    quantity = models.PositiveIntegerField(verbose_name='Quantidade')
    reason = models.CharField(max_length=255, blank=True, verbose_name='Motivo')
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name='Usuário'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Data')

    def __str__(self):
        return f'{self.get_type_display()} de {self.quantity} - {self.toner}'

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Movimentação de Toner'
        verbose_name_plural = 'Movimentações de Toner'


class TonerRequest(models.Model):
    SENT = 'E'
    FAILED = 'F'
    NO_RESPONSE = 'S'
    STATUS = [
        (SENT, 'Enviada ao RM'),
        (FAILED, 'Falha no envio'),
        # Sem resposta a tempo o RM pode ter criado o pedido mesmo assim
        (NO_RESPONSE, 'Sem resposta do RM'),
    ]

    status = models.CharField(max_length=1, choices=STATUS, verbose_name='Situação')
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name='Usuário'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Data')

    def __str__(self):
        return f'Solicitação {self.pk} - {self.get_status_display()}'

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Solicitação de Toner'
        verbose_name_plural = 'Solicitações de Toner'


class TonerRequestItem(models.Model):
    request = models.ForeignKey(TonerRequest, on_delete=models.CASCADE, related_name='items', verbose_name='Solicitação')
    toner = models.ForeignKey(Toner, on_delete=models.CASCADE, related_name='request_items', verbose_name='Toner')
    # O IDPRD enviado fica guardado mesmo que o do toner seja corrigido depois
    idprd = models.PositiveIntegerField(verbose_name='IDPRD')
    quantity = models.PositiveIntegerField(verbose_name='Quantidade')

    def __str__(self):
        return f'{self.quantity} - {self.toner}'

    class Meta:
        ordering = ['-request__created_at', 'id']
        verbose_name = 'Item da Solicitação'
        verbose_name_plural = 'Itens da Solicitação'
