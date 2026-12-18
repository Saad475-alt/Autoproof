from django.contrib import admin
from .models import JournalVoiture, ReleveKilometrage


@admin.register(JournalVoiture)
class JournalVoitureAdmin(admin.ModelAdmin):
    list_display = ('voiture', 'action', 'auteur', 'date')
    readonly_fields = ('voiture', 'action', 'auteur', 'date', 'changements')
    def has_add_permission(self, request):
        return False
    def has_change_permission(self, request, obj=None):
        return False
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReleveKilometrage)
class ReleveKilometrageAdmin(admin.ModelAdmin):
    list_display = ('voiture', 'valeur', 'date', 'auteur')
    readonly_fields = ('voiture', 'valeur', 'date', 'auteur', 'transaction_hash')
    def has_add_permission(self, request):
        return False
    def has_change_permission(self, request, obj=None):
        return False
    def has_delete_permission(self, request, obj=None):
        return False

