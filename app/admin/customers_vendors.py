from django.contrib import admin
from reversion.admin import VersionAdmin
from app.models import ContributorCnae, ContributorLegalNature, ContributorState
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
