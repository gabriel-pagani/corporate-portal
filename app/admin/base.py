import unicodedata
from django.contrib import admin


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
