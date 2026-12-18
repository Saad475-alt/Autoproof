"""Répertoire marocain de structures réelles : présence publique != habilitation AutoProof."""
from django.core.management.base import BaseCommand
from gestionUtilisateur.models import Organisation

# Références publiques consultables, à la date de création du catalogue.
# AUCUNE société ci-dessous n'est considérée vérifiée/agréée par AutoProof.
ORGANISATIONS = (
    ("assureur", "Wafa Assurance"),
    ("assureur", "RMA - Royale Marocaine d'Assurance"),
    ("assureur", "AtlantaSanad Assurance"),
    ("assureur", "Sanlam Maroc"),
    ("assureur", "AXA Assurance Maroc"),
    ("controle", "DEKRA Automotive Maroc"),
    ("controle", "SGS Maroc"),
    ("garage", "Rahmouni Auto Service - Casablanca"),
    ("garage", "Atelier Central Carrasco - Kénitra"),
    ("garage", "New Top Auto - Benslimane"),
    ("garage", "Toyota du Maroc - Centre de service Casablanca"),
    ("garage", "Toyota du Maroc - Marrakech"),
    ("constructeur", "Renault Commerce Maroc"),
    ("constructeur", "Auto Hall"),
    ("constructeur", "Toyota du Maroc"),
)

class Command(BaseCommand):
    help = "Ajoute les organisations réelles au catalogue (sans certification automatique)."

    def handle(self, *args, **options):
        nouveaux = 0
        for type_, nom in ORGANISATIONS:
            if not Organisation.objects.filter(nom__iexact=nom, type=type_).exists():
                Organisation.objects.create(
                    nom=nom, type=type_, statut=Organisation.Statut.REPERTORIEE,
                    empreinte_justificatif="",
                )
                nouveaux += 1
        self.stdout.write(self.style.SUCCESS(f"{nouveaux} organisation(s) ajoutée(s). Catalogue : {len(ORGANISATIONS)} références. Aucune n'est certifiée par AutoProof."))
