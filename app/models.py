import os
import re
import uuid
from django.db import models
from django.contrib import admin
from django.conf import settings
from django.contrib.auth.models import AbstractUser, Group as BaseGroup
from django.core.exceptions import ValidationError
from django.utils.crypto import salted_hmac
from django.urls import reverse
from django.utils import timezone
from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django_otp.plugins.otp_totp.models import TOTPDevice
from .validators import valid_url
from .utils.dashboards.metabase import generate_metabase_dashboard_url


class Sector(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name='Setor')

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']
        verbose_name = 'Setor'
        verbose_name_plural = 'Setores'


class Dashboard(models.Model):
    STATUS = [
        ('D', 'Em Desenvolvimento'),
        ('M', 'Em Manutenção'),
        ('P', 'Em Produção'),
    ]

    title = models.CharField(max_length=150, unique=True, verbose_name='Título')
    sector = models.ForeignKey(
        Sector,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        verbose_name='Setor'
    )
    metabase_code = models.PositiveSmallIntegerField(blank=True, null=True, unique=True, verbose_name='Código do Metabase')
    powerbi_url = models.CharField(blank=True, null=True, unique=True, validators=[valid_url], verbose_name='Link do Power BI')
    status = models.CharField(max_length=1, choices=STATUS, default="D", verbose_name='Situação')
    fav_by = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, verbose_name='Favoritado Por')

    @property
    def metabase_url(self):
        if self.metabase_code:
            return generate_metabase_dashboard_url(self.metabase_code)
        return None

    def get_absolute_url(self):
        return reverse('app:dashboard', args=[self.id])

    def clean(self):
        if self.metabase_code and self.powerbi_url:
            raise ValidationError(
                'Preencha apenas o campo "Código do Metabase" ou o campo "Link do Power BI".'
            )

    def __str__(self) -> str:
        return self.title

    class Meta:
        verbose_name = 'Dashboard'
        verbose_name_plural = 'Dashboards'
        ordering = ['title']
        permissions = [
            ("view_all_dashboards", "Can view all Dashboards"),
        ]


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


class User(AbstractUser):
    email = models.EmailField(blank=True, null=True, verbose_name='Endereço de email')
    observations = models.TextField(blank=True, null=True, verbose_name='Observações')
    dashboards = models.ManyToManyField(Dashboard, blank=True, verbose_name='Dashboards')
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


class GroupDashboards(models.Model):
    group = models.OneToOneField(BaseGroup, on_delete=models.CASCADE, related_name='perfil', primary_key=True, verbose_name='Grupo')
    dashboards = models.ManyToManyField(Dashboard, blank=True, verbose_name='Dashboards')

    def __str__(self):
        return self.group.name


class Contact(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        verbose_name='Usuário'
    )
    name = models.CharField(max_length=100, blank=True, verbose_name='Nome')
    number = models.CharField(max_length=100, blank=True, verbose_name='Número')
    sector = models.ForeignKey(
        Sector,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        verbose_name='Setor'
    )
    machine = models.CharField(max_length=100, blank=True, verbose_name='Máquina')

    @admin.display(description='Nome')
    def get_display_name(self):
        if self.user:
            return self.user.get_full_name() or self.user.username
        return self.name or '-'

    def __str__(self):
        return self.get_display_name()

    class Meta:
        ordering = ['name']
        verbose_name = 'Contato'
        verbose_name_plural = 'Contatos'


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


class Notification(models.Model):
    INFO = 'I'
    WARNING = 'A'
    URGENT = 'U'
    LEVELS = [
        (INFO, 'Informação'),
        (WARNING, 'Aviso'),
        (URGENT, 'Urgente'),
    ]

    title = models.CharField(max_length=150, verbose_name='Título')
    message = models.TextField(verbose_name='Mensagem')
    level = models.CharField(max_length=1, choices=LEVELS, default=INFO, verbose_name='Nível')
    users = models.ManyToManyField(
        User,
        blank=True,
        related_name='notifications',
        verbose_name='Usuários',
        help_text='Deixe usuários e grupos em branco para enviar a todos.',
    )
    groups = models.ManyToManyField(
        BaseGroup,
        blank=True,
        related_name='notifications',
        verbose_name='Grupos',
    )
    start_at = models.DateTimeField(default=timezone.now, verbose_name='Exibir a partir de')
    end_at = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name='Exibir até',
        help_text='Depois desta data a notificação sai do mural e deixa de aparecer como alerta. Deixe em branco para mantê-la no mural.',
    )
    is_active = models.BooleanField(default=True, verbose_name='Ativa')
    read_by = models.ManyToManyField(
        User,
        blank=True,
        related_name='read_notifications',
        verbose_name='Lida Por',
    )
    views = models.PositiveIntegerField(default=0, verbose_name='Visualizações')
    created_by = models.ForeignKey(
        User,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name='created_notifications',
        verbose_name='Autor',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Criada em')

    def clean(self):
        if self.end_at and self.start_at and self.end_at <= self.start_at:
            raise ValidationError({'end_at': 'A data final deve ser posterior à data inicial.'})

    def __str__(self):
        return self.title

    class Meta:
        ordering = ['-start_at']
        verbose_name = 'Notificação'
        verbose_name_plural = 'Notificações'


class LibraryFolder(models.Model):
    name = models.CharField(
        max_length=100,
        unique=True,
        error_messages={'unique': 'Já existe uma pasta com este nome.'},
        verbose_name='Nome',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Criada em')

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']
        verbose_name = 'Pasta da Biblioteca'
        verbose_name_plural = 'Pastas da Biblioteca'


def library_upload_to(instance, filename):
    # O nome guardado no disco é sorteado: o original vai no file_name e volta
    # só no download. Assim dois envios com o mesmo nome não se atropelam, e o
    # caminho no disco não diz nada sobre o documento.
    extension = os.path.splitext(filename)[1].lower()
    return f'library/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{extension}'


class LibraryDocument(models.Model):
    title = models.CharField(max_length=150, verbose_name='Título')
    description = models.TextField(blank=True, verbose_name='Descrição')
    folder = models.ForeignKey(
        LibraryFolder,
        on_delete=models.PROTECT,
        related_name='documents',
        verbose_name='Pasta',
    )
    file = models.FileField(upload_to=library_upload_to, max_length=255, verbose_name='Arquivo')
    file_name = models.CharField(max_length=255, verbose_name='Nome do arquivo')
    file_size = models.PositiveBigIntegerField(default=0, verbose_name='Tamanho')
    users = models.ManyToManyField(
        User,
        blank=True,
        related_name='library_documents',
        verbose_name='Usuários',
        help_text='Deixe usuários e grupos em branco para liberar a todos.',
    )
    groups = models.ManyToManyField(
        BaseGroup,
        blank=True,
        related_name='library_documents',
        verbose_name='Grupos',
    )
    downloads = models.PositiveIntegerField(default=0, verbose_name='Downloads')
    created_by = models.ForeignKey(
        User,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name='created_library_documents',
        verbose_name='Autor',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Criado em')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Atualizado em')

    def __str__(self):
        return self.title

    class Meta:
        ordering = ['title']
        verbose_name = 'Documento da Biblioteca'
        verbose_name_plural = 'Documentos da Biblioteca'


class ServiceAccess(models.Model):
    CONTACTS = 'contacts'
    NOTIFICATIONS = 'notifications'
    TICKETS = 'tickets'
    LIBRARY = 'library'
    DASHBOARDS = 'dashboards'
    TONERS = 'toners'
    CUSTOMERS_VENDORS = 'customers-vendors'
    JOURNEY_AUDIT = 'journey-audit'
    EXPENSES = 'expenses'
    SERVICES = [
        (CONTACTS, 'Lista de Contatos'),
        (NOTIFICATIONS, 'Mural de Notificações'),
        (TICKETS, 'Central de Chamados'),
        (LIBRARY, 'Biblioteca'),
        (DASHBOARDS, 'Central de Dashboards'),
        (TONERS, 'Controle de Toners'),
        (CUSTOMERS_VENDORS, 'Clientes e Fornecedores'),
        (JOURNEY_AUDIT, 'Auditoria de Jornada'),
        (EXPENSES, 'Despesas'),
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
