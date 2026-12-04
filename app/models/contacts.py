from django.db import models
from django.contrib import admin
from .users import Sector, User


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
