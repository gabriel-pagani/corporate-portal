import unicodedata
from axes.admin import AccessAttemptAdmin, AccessFailureLogAdmin, AccessLogAdmin
from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django.contrib import admin, messages
from django.contrib.auth import update_session_auth_hash
from django_otp.plugins.otp_totp.admin import TOTPDeviceAdmin
from django_otp.plugins.otp_totp.models import TOTPDevice
from reversion.admin import VersionAdmin
import reversion
from django import forms
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin, GroupAdmin as BaseGroupAdmin
from django.contrib.auth.forms import UserChangeForm
from django.contrib.auth.models import Group as BaseGroup, Permission
from django.db.models import F, Q
from django.http import HttpResponse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from .models import (
    ContributorCnae, ContributorLegalNature, ContributorState, CostCenter, User, Group, Sector, Dashboard, GroupDashboards, TonerLocation, TonerRequest, TonerRequestItem,
    Notification, LoginAttempt, LoginFailure, LoginLog, TwoFactorDevice,
)
from .utils.permissions_report import permissions_report_pdf, user_permissions_report


def without_accents(text):
    # O unaccent do banco tira o acento da coluna; o termo digitado chega como
    # veio. Sem limpar os dois lados, procurar "José" deixaria de encontrar o
    # próprio "José", que é o que a busca achava antes do unaccent existir.
    return ''.join(
        letter for letter in unicodedata.normalize('NFD', text)
        if not unicodedata.combining(letter)
    )


class UnaccentSearchAdmin(admin.ModelAdmin):
    """Busca que ignora acento, nos campos marcados com __unaccent."""

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, without_accents(search_term))


def expense_permission_conflict(permissions, groups, is_superuser=False):
    # Importado aqui: as despesas dependem do app, e não o contrário
    from expenses.roles import conflict_message, expense_codenames

    return conflict_message(expense_codenames(permissions, groups), is_superuser)


class PortalUserChangeForm(UserChangeForm):
    """Recusa o usuário que ficaria com dois papéis nas despesas, pelas permissões diretas ou pelos grupos."""

    def clean(self):
        cleaned_data = super().clean()
        message = expense_permission_conflict(
            cleaned_data.get('user_permissions') or [],
            cleaned_data.get('groups') or [],
            cleaned_data.get('is_superuser', False),
        )
        if message:
            raise forms.ValidationError(message)
        return cleaned_data


class PortalGroupForm(forms.ModelForm):
    """Recusa as permissões que deixariam algum membro do grupo com dois papéis nas despesas."""

    def clean(self):
        cleaned_data = super().clean()
        if not self.instance.pk:
            return cleaned_data
        permissions = list(cleaned_data.get('permissions') or [])
        members = User.objects.filter(groups=self.instance, is_superuser=False).prefetch_related('user_permissions', 'groups')
        for member in members:
            other_groups = [group for group in member.groups.all() if group.pk != self.instance.pk]
            message = expense_permission_conflict(list(member.user_permissions.all()) + permissions, other_groups)
            if message:
                raise forms.ValidationError(f'{message} Com estas permissões, o usuário {member.username} ficaria assim.')
        return cleaned_data


# Users Admin
@admin.register(User)
class UserAdmin(VersionAdmin, UnaccentSearchAdmin, BaseUserAdmin):
    form = PortalUserChangeForm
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
    form = PortalGroupForm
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


@admin.register(ContributorCnae)
class ContributorCnaeAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('code', 'description', 'counts')
    search_fields = ('code', 'description__unaccent')
    list_filter = ('counts',)


@admin.register(ContributorLegalNature)
class ContributorLegalNatureAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('code', 'description', 'counts')
    search_fields = ('code', 'description__unaccent')
    list_filter = ('counts',)


@admin.register(ContributorState)
class ContributorStateAdmin(VersionAdmin):
    list_display = ('code', 'accepts_exempt')
    list_filter = ('accepts_exempt',)


@admin.register(Dashboard)
class DashboardAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('title', 'sector', 'status')
    search_fields = ('title__unaccent', 'sector__name__unaccent')
    filter_horizontal = ('fav_by',)
    list_filter = ('status', 'sector',)
    ordering = ('title',)
    autocomplete_fields = ('sector',)
    readonly_fields = ('get_users_with_access',)

    class Media:
        css = {'all': ('app/css/admin-dashboards.css',)}

    # Mesmas regras do get_user_dashboards: acesso direto, por grupo ou pela permissão de ver todos
    @admin.display(description='Usuários com acesso')
    def get_users_with_access(self, obj):
        if not obj.pk:
            return '-'

        view_all = Permission.objects.filter(codename='view_all_dashboards', content_type__app_label='app')
        view_all_ids = set(
            User.objects.filter(Q(user_permissions__in=view_all) | Q(groups__permissions__in=view_all))
            .values_list('id', flat=True)
        )
        direct_ids = set(obj.user_set.values_list('id', flat=True))
        groups_with_access = {group.id: group.name for group in BaseGroup.objects.filter(perfil__dashboards=obj)}

        users = (
            User.objects.filter(is_active=True)
            .filter(
                Q(id__in=direct_ids) | Q(id__in=view_all_ids) | Q(is_superuser=True)
                | Q(groups__id__in=groups_with_access)
            )
            .distinct()
            .prefetch_related('groups')
            .order_by('username')
        )

        rows = []
        for user in users:
            origins = []
            if user.is_superuser:
                origins.append('Superusuário')
            if user.id in view_all_ids:
                origins.append('Ver todos os dashboards')
            if user.id in direct_ids:
                origins.append('Direto')
            origins += [
                f'Grupo {groups_with_access[group.id]}'
                for group in user.groups.all() if group.id in groups_with_access
            ]
            rows.append((user.get_full_name() or user.username, user.username, ', '.join(origins)))

        if not rows:
            return '-'
        return format_html(
            '<table><thead><tr><th>Nome</th><th>Usuário</th><th>Origem do acesso</th></tr></thead>'
            '<tbody>{}</tbody></table>',
            format_html_join('', '<tr><td>{}</td><td>{}</td><td>{}</td></tr>', rows),
        )


@admin.register(TonerLocation)
class TonerLocationAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('name',)
    search_fields = ('name__unaccent',)


class TonerRequestItemInline(admin.TabularInline):
    model = TonerRequestItem
    extra = 0
    can_delete = False
    fields = ('toner', 'idprd', 'quantity',)
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


# O registro mostra o que foi enviado ao RM; editar aqui não mudaria o pedido de lá
@admin.register(TonerRequest)
class TonerRequestAdmin(UnaccentSearchAdmin):
    list_display = ('created_at', 'status', 'get_items', 'user',)
    search_fields = ('items__toner__name', 'user__username',)
    list_filter = ('status',)
    date_hierarchy = 'created_at'
    inlines = (TonerRequestItemInline,)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user').prefetch_related('items__toner')

    @admin.display(description='Itens')
    def get_items(self, obj):
        return ', '.join(f'{item.toner.name}: {item.quantity}' for item in obj.items.all())

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(VersionAdmin, UnaccentSearchAdmin):
    list_display = ('title', 'level', 'get_recipients', 'start_at', 'end_at', 'is_active', 'get_read_count',)
    search_fields = ('title__unaccent', 'message__unaccent',)
    list_filter = ('level', 'is_active',)
    date_hierarchy = 'start_at'
    filter_horizontal = ('users', 'groups',)
    readonly_fields = ('get_read_by', 'created_by', 'created_at',)
    fieldsets = (
        (None, {
            'fields': ('title', 'message', 'level', 'is_active',)
        }),
        ('Destinatários', {
            'fields': ('users', 'groups',)
        }),
        ('Período de exibição', {
            'fields': ('start_at', 'end_at',)
        }),
        ('Leitura', {
            'fields': ('get_read_by', 'created_by', 'created_at',)
        }),
    )

    def save_model(self, request, obj, form, change):
        if not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('users', 'groups', 'read_by')

    @admin.display(description='Destinatários')
    def get_recipients(self, obj):
        recipients = [user.username for user in obj.users.all()] + [group.name for group in obj.groups.all()]
        return ', '.join(recipients) or 'Todos'

    @admin.display(description='Lida Por')
    def get_read_count(self, obj):
        return len(obj.read_by.all())

    @admin.display(description='Lida Por')
    def get_read_by(self, obj):
        users = [user.get_full_name() or user.username for user in obj.read_by.all()]
        return ', '.join(sorted(users)) or '-'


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
