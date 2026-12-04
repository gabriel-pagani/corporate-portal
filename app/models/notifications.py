from django.db import models
from django.contrib.auth.models import Group as BaseGroup
from django.core.exceptions import ValidationError
from django.utils import timezone
from .users import User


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
