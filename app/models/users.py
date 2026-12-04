from django.db import models
from django.contrib.auth.models import AbstractUser, Group as BaseGroup
from django.core.exceptions import ValidationError
from django.utils.crypto import salted_hmac
from django.utils import timezone
from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django_otp.plugins.otp_totp.models import TOTPDevice


class Sector(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name='Setor')

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']
        verbose_name = 'Setor'
        verbose_name_plural = 'Setores'


class CostCenter(models.Model):
    code = models.CharField(
        max_length=30,
        unique=True,
        error_messages={'unique': 'Já existe um centro de custo com este código.'},
        verbose_name='Código',
    )
    name = models.CharField(max_length=150, verbose_name='Nome')
    is_active = models.BooleanField(
        default=True,
        verbose_name='Ativo',
    )

    def __str__(self):
        return f'{self.code} - {self.name}'

    class Meta:
        ordering = ['code']
        verbose_name = 'Centro de Custo'
        verbose_name_plural = 'Centros de Custo'


class User(AbstractUser):
    email = models.EmailField(blank=True, null=True, verbose_name='Endereço de email')
    observations = models.TextField(blank=True, null=True, verbose_name='Observações')
    dashboards = models.ManyToManyField('Dashboard', blank=True, verbose_name='Dashboards')
    cost_center = models.ForeignKey(
        CostCenter,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name='users',
        verbose_name='Centro de custo',
    )
    sector = models.ForeignKey(
        Sector,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name='users',
        verbose_name='Setor',
    )
    # As sessões ficam no cache, sem índice por usuário: para derrubar as de
    # alguém, este número entra no hash que o Django confere a cada requisição
    session_version = models.PositiveIntegerField(default=0, editable=False)

    class Meta(AbstractUser.Meta):
        permissions = [
            ('register_customers_suppliers', 'Can register customers and suppliers'),
        ]

    def clean(self):
        super().clean()
        if self.email:
            email = User.objects.filter(email=self.email).exclude(pk=self.pk)
            if email.exists():
                raise ValidationError({'email': 'Já existe um usuário com este e-mail.'})

    def _get_session_auth_hash(self, secret=None):
        # Na versão 0 o hash é o de sempre, para quem já está logado não cair
        # quando o campo chegar
        if not self.session_version:
            return super()._get_session_auth_hash(secret=secret)
        key_salt = f'app.User.get_session_auth_hash.{self.session_version}'
        return salted_hmac(key_salt, self.password, secret=secret, algorithm='sha256').hexdigest()


class Group(BaseGroup):
    class Meta:
        proxy = True
        verbose_name = BaseGroup._meta.verbose_name
        verbose_name_plural = BaseGroup._meta.verbose_name_plural
        app_label = 'app'


class ServiceAccess(models.Model):
    CONTACTS = 'contacts'
    NOTIFICATIONS = 'notifications'
    TICKETS = 'tickets'
    LIBRARY = 'library'
    DASHBOARDS = 'dashboards'
    TONERS = 'toners'
    CUSTOMERS_VENDORS = 'customers-vendors'
    JOURNEY_AUDIT = 'journey-audit'
    SERVICES = [
        (CONTACTS, 'Lista de Contatos'),
        (NOTIFICATIONS, 'Mural de Notificações'),
        (TICKETS, 'Central de Chamados'),
        (LIBRARY, 'Biblioteca'),
        (DASHBOARDS, 'Central de Dashboards'),
        (TONERS, 'Controle de Toners'),
        (CUSTOMERS_VENDORS, 'Clientes e Fornecedores'),
        (JOURNEY_AUDIT, 'Auditoria de Jornada'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='service_accesses', verbose_name='Usuário')
    service = models.CharField(max_length=30, choices=SERVICES, verbose_name='Serviço')
    count = models.PositiveIntegerField(default=0, verbose_name='Acessos')
    last_accessed_at = models.DateTimeField(default=timezone.now, verbose_name='Último acesso')

    def __str__(self):
        return f'{self.user} - {self.get_service_display()} ({self.count})'

    class Meta:
        ordering = ['user', '-count']
        verbose_name = 'Acesso a Serviço'
        verbose_name_plural = 'Acessos a Serviços'
        constraints = [
            models.UniqueConstraint(fields=['user', 'service'], name='unique_service_access_per_user'),
        ]


class HomeLayout(models.Model):
    """
    Os cards da home como o usuário arrumou: a ordem, os que ficam ocultos e a
    altura dos que ele redimensionou.

    Sem layout salvo a home segue a ordem dos acessos. O serviço que o usuário
    passar a ter depois de arrumar entra no fim, visível.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='home_layout', verbose_name='Usuário')
    order = models.JSONField(default=list, blank=True, verbose_name='Ordem')
    hidden = models.JSONField(default=list, blank=True, verbose_name='Ocultos')
    sizes = models.JSONField(default=dict, blank=True, verbose_name='Alturas')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Atualizado em')

    def __str__(self):
        return f'Home de {self.user}'

    class Meta:
        verbose_name = 'Layout da Home'
        verbose_name_plural = 'Layouts da Home'


# Os modelos do axes e do segundo fator aparecem no admin junto com os do
# Sistema, com nome em português: são proxies, a tabela continua a da biblioteca.
class LoginAttempt(AccessAttempt):
    class Meta:
        proxy = True
        verbose_name = 'Tentativa de Acesso'
        verbose_name_plural = 'Tentativas de Acesso'


class LoginFailure(AccessFailureLog):
    class Meta:
        proxy = True
        verbose_name = 'Falha de Acesso'
        verbose_name_plural = 'Falhas de Acesso'


class LoginLog(AccessLog):
    class Meta:
        proxy = True
        verbose_name = 'Registro de Acesso'
        verbose_name_plural = 'Registros de Acesso'


class TwoFactorDevice(TOTPDevice):
    class Meta:
        proxy = True
        verbose_name = 'Dispositivo 2FA'
        verbose_name_plural = 'Dispositivos 2FA'
