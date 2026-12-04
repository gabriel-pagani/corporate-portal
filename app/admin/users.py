import reversion
from axes.admin import AccessAttemptAdmin, AccessFailureLogAdmin, AccessLogAdmin
from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django.contrib import admin, messages
from django.contrib.auth import update_session_auth_hash
from django_otp.plugins.otp_totp.admin import TOTPDeviceAdmin
from django_otp.plugins.otp_totp.models import TOTPDevice
from reversion.admin import VersionAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin, GroupAdmin as BaseGroupAdmin
from django.contrib.auth.models import Group as BaseGroup
from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone
from app.models import (
    CostCenter, User, Group, Sector, GroupDashboards, LoginAttempt, LoginFailure, LoginLog, TwoFactorDevice,
)
from app.utils.permissions_report import permissions_report_pdf, user_permissions_report
from app.admin.base import UnaccentSearchAdmin


# Users Admin
@admin.register(User)
class UserAdmin(VersionAdmin, UnaccentSearchAdmin, BaseUserAdmin):
    list_display = ('username', 'first_name', 'last_name', 'email', 'last_login', 'is_staff', 'is_superuser', 'is_active',)
    search_fields = ('username', 'email', 'first_name__unaccent', 'last_name__unaccent', 'observations__unaccent',)
    list_filter = ('is_active', 'is_staff', 'is_superuser', 'groups', 'sector', 'cost_center',)
    filter_horizontal = ('groups', 'user_permissions', 'dashboards',)
    autocomplete_fields = ('sector', 'cost_center',)
    model = User
    ordering = ('username',)
    actions = ('deactivate_users', 'logout_users', 'permissions_report',)
    fieldsets = (
        (None, {
            'fields': ('username', 'password',)
        }),
        ('Informações pessoais', {
            'fields': ('first_name', 'last_name',)
        }),
        ('Informações corporativas', {
            'fields': ('email', 'sector', 'cost_center',)
        }),
        ('Permissões', {
            'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions', 'dashboards',)
        }),
        ('Datas importantes', {
            'fields': ('last_login', 'date_joined',)
        }),
        ('Observações', {
            'fields': ('observations',)
        }),
    )
    add_fieldsets = (
        (None, {
            'fields': ('username', 'password1', 'password2',),
        }),
    )

    @admin.action(description='Desativar usuários selecionados')
    def deactivate_users(self, request, queryset):
        updated = queryset.filter(is_active=True).update(is_active=False)
        self.message_user(
            request,
            f'{updated} usuário(s) desativado(s) com sucesso.',
            messages.SUCCESS,
        )

    @admin.action(description='Deslogar usuários selecionados')
    def logout_users(self, request, queryset):
        updated = queryset.update(session_version=F('session_version') + 1)
        # Quem seleciona a si mesmo encerra as outras sessões, não a que está usando
        if queryset.filter(pk=request.user.pk).exists():
            request.user.refresh_from_db(fields=['session_version'])
            update_session_auth_hash(request, request.user)
        self.message_user(
            request,
            f'{updated} usuário(s) deslogado(s) com sucesso.',
            messages.SUCCESS,
        )

    @admin.action(description='Gerar relatório de permissões dos usuários selecionados')
    def permissions_report(self, request, queryset):
        pdf = permissions_report_pdf(
            user_permissions_report(queryset),
            request.user.get_full_name() or request.user.username,
        )
        file_name = f'relatorio-permissoes-{timezone.localtime():%Y%m%d-%H%M}.pdf'
        return HttpResponse(pdf, content_type='application/pdf', headers={
            'Content-Disposition': f'attachment; filename="{file_name}"',
        })


# Groups Admin
reversion.register(BaseGroup)
reversion.register(Group)
reversion.register(GroupDashboards)
admin.site.unregister(BaseGroup)
class GroupDashboardsInline(admin.StackedInline):
    model = GroupDashboards
    can_delete = False
    verbose_name_plural = 'Dashboards'
    filter_horizontal = ('dashboards',)
    fields = ('dashboards',)

@admin.register(Group)
class GroupAdmin(VersionAdmin, UnaccentSearchAdmin, BaseGroupAdmin):
    search_fields = ('name__unaccent',)
    inlines = (GroupDashboardsInline,)


@admin.register(Sector)
class SectorAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('name',)
    search_fields = ('name__unaccent',)


@admin.register(CostCenter)
class CostCenterAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('code', 'name', 'is_active',)
    search_fields = ('code', 'name__unaccent',)
    list_filter = ('is_active',)


# Acesso e segundo fator: os mesmos admins das bibliotecas, nos proxies do
# Sistema, para tudo ficar num grupo só e em português
for original, proxy, model_admin in (
    (AccessAttempt, LoginAttempt, AccessAttemptAdmin),
    (AccessFailureLog, LoginFailure, AccessFailureLogAdmin),
    (AccessLog, LoginLog, AccessLogAdmin),
    (TOTPDevice, TwoFactorDevice, TOTPDeviceAdmin),
):
    if admin.site.is_registered(original):
        admin.site.unregister(original)
    admin.site.register(proxy, model_admin)
