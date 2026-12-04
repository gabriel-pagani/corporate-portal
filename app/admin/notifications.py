from django.contrib import admin
from reversion.admin import VersionAdmin
from app.models import Notification
from app.admin.base import UnaccentSearchAdmin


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
