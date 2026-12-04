from django.db import models
from django.conf import settings
from django.contrib.auth.models import Group as BaseGroup
from django.core.exceptions import ValidationError
from django.urls import reverse
from app.validators import valid_url
from app.utils.dashboards.metabase import generate_metabase_dashboard_url
from .users import Sector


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


class GroupDashboards(models.Model):
    group = models.OneToOneField(BaseGroup, on_delete=models.CASCADE, related_name='perfil', primary_key=True, verbose_name='Grupo')
    dashboards = models.ManyToManyField(Dashboard, blank=True, verbose_name='Dashboards')

    def __str__(self):
        return self.group.name
