from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    AutorisationPartage, EvenementVehicule, Organisation, TransfertVehicule,
    Utilisateur, Voiture,
)


@admin.register(Utilisateur)
class UtilisateurAdmin(UserAdmin):
    model = Utilisateur
    list_display = (
        "username", "email", "first_name", "last_name", "role",
        "role_blockchain_id", "is_active",
    )
    list_filter = ("role", "role_blockchain_id", "is_active", "is_staff")
    search_fields = ("username", "email", "first_name", "last_name", "numero_identite")
    fieldsets = UserAdmin.fieldsets + (
        ("Informations metier et blockchain", {"fields": (
            "telephone", "numero_identite", "role", "organisation",
            "adresse_blockchain", "portefeuille_verifie", "chain_id",
            "identifiant_pseudonyme", "role_blockchain_id", "transaction_role",
        )}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Informations metier", {"fields": (
            "email", "telephone", "numero_identite", "role", "organisation",
        )}),
    )
    readonly_fields = (
        "adresse_blockchain", "portefeuille_verifie", "chain_id",
        "identifiant_pseudonyme", "role_blockchain_id", "transaction_role",
    )


@admin.register(Voiture)
class VoitureAdmin(admin.ModelAdmin):
    list_display = (
        "vin", "marque", "modele", "annee", "proprietaire",
        "certifie_sur_chaine", "statut",
    )
    list_filter = ("statut", "marque", "annee")
    search_fields = ("marque", "modele", "description")
    readonly_fields = (
        "vin", "marque", "modele", "annee", "kilometrage", "proprietaire",
        "empreinte_identite", "transaction_creation", "certifie_sur_chaine",
        "chain_id", "statut",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Organisation)
class OrganisationAdmin(admin.ModelAdmin):
    list_display = ("nom", "type", "statut", "date_creation")
    list_filter = ("type", "statut")
    search_fields = ("nom", "numero_enregistrement")
    readonly_fields = (
        "identifiant_pseudonyme", "empreinte_justificatif",
        "transaction_verification", "statut",
    )

    def has_add_permission(self, request):
        return False


@admin.register(EvenementVehicule)
class EvenementVehiculeAdmin(admin.ModelAdmin):
    list_display = (
        "voiture", "type_evenement", "kilometrage_chaine", "index_chaine",
        "auteur", "confirme_sur_chaine", "date_creation",
    )
    readonly_fields = (
        "empreinte_sha256", "empreinte_document", "empreinte_globale_apres",
        "kilometrage_chaine", "index_chaine", "transaction_hash",
        "confirme_sur_chaine",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TransfertVehicule)
class TransfertVehiculeAdmin(admin.ModelAdmin):
    list_display = (
        "voiture", "ancien_proprietaire", "nouveau_proprietaire",
        "statut", "expiration", "date_finalisation",
    )
    list_filter = ("statut",)
    search_fields = (
        "voiture__vin", "ancien_proprietaire__username",
        "nouveau_proprietaire__username", "transaction_demande",
    )
    readonly_fields = (
        "voiture", "ancien_proprietaire", "nouveau_proprietaire",
        "empreinte_acte_cession", "empreinte_globale_apres",
        "transaction_demande", "transaction_finalisation", "expiration",
        "statut", "date_creation", "date_finalisation",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AutorisationPartage)
class AutorisationPartageAdmin(admin.ModelAdmin):
    list_display = ("voiture", "acheteur", "active", "date_creation")
    readonly_fields = ("transaction_hash", "confirme_sur_chaine")
