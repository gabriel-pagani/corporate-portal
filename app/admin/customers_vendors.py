from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from reversion.admin import VersionAdmin
from app.models import (
    ContributorCnae, ContributorLegalNature, ContributorState,
    CustomerVendorLink, CustomerVendorRegistration, CustomerVendorDocument,
)
from app.utils.customer_vendor.questions import SECTIONS, YES_NO
from app.admin.base import UnaccentSearchAdmin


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


class ReadOnlyAdmin(admin.ModelAdmin):
    """Só para conferir: quem preenche é o formulário."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class CustomerVendorDocumentInline(admin.TabularInline):
    model = CustomerVendorDocument
    fields = ('kind', 'download', 'uploaded_at')
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description='Arquivo')
    def download(self, obj):
        return format_html('<a href="{}">{}</a>', reverse('app:customer-vendor-document', args=[obj.pk]), obj.file_name)


@admin.register(CustomerVendorRegistration)
class CustomerVendorRegistrationAdmin(VersionAdmin, ReadOnlyAdmin, UnaccentSearchAdmin):
    list_display = ('document', 'name', 'updated_at', 'updated_by')
    search_fields = ('document', 'name__unaccent')
    fields = ('document', 'name', 'answers_table', 'updated_by', 'created_at', 'updated_at')
    readonly_fields = fields
    inlines = [CustomerVendorDocumentInline]

    @admin.display(description='Respostas')
    def answers_table(self, obj):
        rows = [
            (question['label'], dict(question.get('choices', YES_NO)).get(value, value))
            for section in SECTIONS for question in section['questions']
            if (value := obj.answers.get(question['key'])) is not None
        ]
        return format_html('<table>{}</table>', format_html_join('', '<tr><th>{}</th><td>{}</td></tr>', rows))


@admin.register(CustomerVendorLink)
class CustomerVendorLinkAdmin(ReadOnlyAdmin):
    list_display = ('kind', 'document', 'created_by', 'created_at', 'expires_at', 'used_at')
    list_filter = ('kind',)
    search_fields = ('document',)
    exclude = ('token',)
