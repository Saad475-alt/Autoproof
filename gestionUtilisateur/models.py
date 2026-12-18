import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.urls import reverse
from django.core.validators import RegexValidator
from django.conf import settings
from django.core.files.storage import FileSystemStorage

stockage_prive = FileSystemStorage(location=settings.BASE_DIR / "private_documents")


class Organisation(models.Model):
    class Type(models.TextChoices):
        CONSTRUCTEUR = "constructeur", "Constructeur / importateur"
        GARAGE = "garage", "Garage agréé"
        CONTROLE = "controle", "Centre de contrôle technique"
        ASSUREUR = "assureur", "Compagnie d’assurance"

    class Statut(models.TextChoices):
        EN_ATTENTE = "en_attente", "En attente de vérification"
        REPERTORIEE = "repertoriee", "R\u00e9pertori\u00e9e (non v\u00e9rifi\u00e9e par AutoProof)"
        VERIFIEE = "verifiee", "Vérifiée par l’administrateur"

    nom = models.CharField("nom légal", max_length=180)
    type = models.CharField("type d’organisation", max_length=20, choices=Type.choices)
    numero_enregistrement = models.CharField("numéro d’enregistrement", max_length=80, blank=True)
    identifiant_pseudonyme = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    empreinte_justificatif = models.CharField("empreinte du justificatif", max_length=64)
    statut = models.CharField("statut", max_length=16, choices=Statut.choices, default=Statut.EN_ATTENTE)
    transaction_verification = models.CharField("transaction de vérification", max_length=66, blank=True)
    justificatif_prive = models.FileField("justificatif priv\u00e9", storage=stockage_prive, upload_to="organisations/", blank=True)
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("nom",)
        verbose_name = "organisation"
        verbose_name_plural = "organisations"

    def __str__(self):
        return self.nom


class Utilisateur(AbstractUser):
    """Compte d'une personne ou organisation utilisant le passeport véhicule."""

    class Role(models.TextChoices):
        PROPRIETAIRE = "proprietaire", "Propriétaire"
        GARAGE_AGREE = "garage_agree", "Garage agréé"
        CENTRE_CONTROLE = "centre_controle", "Centre de contrôle"
        CONSTRUCTEUR_IMPORTATEUR = "constructeur_importateur", "Constructeur / Importateur"
        ASSUREUR = "assureur", "Assureur"
        ACHETEUR_POTENTIEL = "acheteur_potentiel", "Acheteur potentiel"
        ADMINISTRATEUR = "administrateur", "Administrateur"


    class StatutInscription(models.TextChoices):
        EN_ATTENTE = "en_attente", "En attente"
        APPROUVEE = "approuvee", "Approuv\u00e9e"
        REFUSEE = "refusee", "Refus\u00e9e"

    statut_inscription = models.CharField(
        "statut de la demande", max_length=12,
        choices=StatutInscription.choices, default=StatutInscription.APPROUVEE,
    )
    date_decision_inscription = models.DateTimeField(null=True, blank=True)
    justificatif_rattachement = models.FileField(
        "preuve de rattachement professionnelle", storage=stockage_prive,
        upload_to="rattachements/", blank=True,
    )
    empreinte_rattachement = models.CharField(max_length=64, blank=True)
    decide_par = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="demandes_traitees",
    )

    email = models.EmailField("adresse e-mail", unique=True)
    telephone = models.CharField("téléphone", max_length=20, blank=True)
    numero_identite = models.CharField(
        "numéro d'identité", max_length=30, blank=True, unique=True, null=True
    )
    role = models.CharField(
        "rôle", max_length=32, choices=Role.choices, default=Role.PROPRIETAIRE
    )
    role_valide = models.BooleanField(
        "rôle vérifié par l’administrateur", default=True
    )
    adresse_blockchain = models.CharField(
        "adresse du portefeuille blockchain", max_length=128, blank=True
    )
    identifiant_pseudonyme = models.UUIDField(
        "identifiant pseudonyme", default=uuid.uuid4, unique=True, editable=False,
    )
    portefeuille_verifie = models.BooleanField("portefeuille vérifié", default=False)
    chain_id = models.PositiveBigIntegerField("identifiant du réseau EVM", null=True, blank=True)
    transaction_role = models.CharField("transaction de rôle blockchain", max_length=66, blank=True)
    role_blockchain_id = models.PositiveSmallIntegerField(
        "rôle actuellement publié sur la blockchain", default=0, editable=False
    )
    adresse_contrat_role = models.CharField(
        "adresse du contrat ayant reçu le rôle", max_length=42, blank=True, editable=False
    )
    deploiement_role = models.CharField(
        "identifiant du déploiement ayant reçu le rôle", max_length=66, blank=True, editable=False
    )
    organisation = models.ForeignKey(
        Organisation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="membres",
    )

    class Meta:
        verbose_name = "utilisateur"
        verbose_name_plural = "utilisateurs"

    def __str__(self):
        return self.get_full_name() or self.username

    @property
    def role_evm_id(self):
        """Rôle à publier sur le contrat (organisations professionnelles uniquement).

        Les propriétaires n'ont pas de rôle on-chain : un portefeuille vérifié suffit,
        la propriété d'un véhicule est portée par le passeport lui-même.
        """
        if self.is_superuser or self.role == self.Role.ADMINISTRATEUR:
            return None
        return {
            self.Role.GARAGE_AGREE: 2,
            self.Role.ASSUREUR: 3,
            self.Role.CENTRE_CONTROLE: 4,
            self.Role.CONSTRUCTEUR_IMPORTATEUR: 5,
        }.get(self.role)

    @property
    def organisation_conforme(self):
        """Vrai si le rôle professionnel est rattaché à une organisation vérifiée du bon type."""
        type_attendu = ROLES_ORGANISATION.get(self.role)
        if not type_attendu:
            return True
        return bool(
            self.organisation_id
            and self.organisation.type == type_attendu
            and self.organisation.statut == Organisation.Statut.VERIFIEE
        )


ROLES_ORGANISATION = {
    Utilisateur.Role.CONSTRUCTEUR_IMPORTATEUR: Organisation.Type.CONSTRUCTEUR,
    Utilisateur.Role.GARAGE_AGREE: Organisation.Type.GARAGE,
    Utilisateur.Role.CENTRE_CONTROLE: Organisation.Type.CONTROLE,
    Utilisateur.Role.ASSUREUR: Organisation.Type.ASSUREUR,
}


class Voiture(models.Model):
    class Statut(models.TextChoices):
        DISPONIBLE = "disponible", "Disponible"
        VENDUE = "vendue", "Vendue"

    class StatutDossier(models.TextChoices):
        BROUILLON = "brouillon", "Brouillon"
        VALIDE = "valide", "Validé"
        ARCHIVE = "archive", "Archivé"

    marque = models.CharField("marque", max_length=80)
    vin = models.CharField(
        "numéro VIN", max_length=17, unique=True, null=True, blank=True,
        validators=[RegexValidator(r"^[A-HJ-NPR-Z0-9]{17}$", "Le VIN doit contenir 17 caractères valides.")],
    )
    modele = models.CharField("modèle", max_length=100)
    annee = models.PositiveSmallIntegerField("année")
    prix = models.DecimalField("prix", max_digits=12, decimal_places=2)
    kilometrage = models.PositiveIntegerField("kilométrage", default=0)
    description = models.TextField("description", blank=True)
    image_url = models.URLField("URL de la photo", blank=True)
    proprietaire = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.PROTECT,
        related_name="vehicules", null=True, blank=True,
    )
    enregistre_par = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.SET_NULL,
        related_name="passeports_enregistres", null=True, blank=True,
        verbose_name="acteur ayant créé le passeport",
    )
    empreinte_identite = models.CharField("empreinte du passeport", max_length=64, blank=True)
    transaction_creation = models.CharField("transaction de création", max_length=66, blank=True)
    certifie_sur_chaine = models.BooleanField("certifié sur la blockchain", default=False)
    chain_id = models.PositiveBigIntegerField("réseau EVM", null=True, blank=True)
    statut = models.CharField("statut", max_length=12, choices=Statut.choices, default=Statut.DISPONIBLE)
    date_ajout = models.DateTimeField("date d’ajout", auto_now_add=True)
    immatriculation = models.CharField("immatriculation", max_length=20, blank=True)
    couleur = models.CharField("couleur", max_length=50, blank=True)
    carburant = models.CharField("carburant", max_length=30, blank=True)
    motorisation = models.CharField("motorisation", max_length=50, blank=True)
    premiere_circulation = models.DateField(
        "première mise en circulation", null=True, blank=True
    )

    dossier_statut = models.CharField(
        max_length=12, choices=StatutDossier.choices, default=StatutDossier.BROUILLON
    )
    dossier_statut_avant_archive = models.CharField(
        max_length=12, default=StatutDossier.BROUILLON
    )
    identifiant_qr = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    date_modification = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-date_ajout",)
        verbose_name = "voiture"
        verbose_name_plural = "voitures"

    def __str__(self):
        return f"{self.marque} {self.modele} ({self.annee})"

    @property
    def champs_manquants(self):
        champs = (
            ("immatriculation", self.immatriculation),
            ("couleur", self.couleur),
            ("carburant", self.carburant),
            ("motorisation", self.motorisation),
            ("première circulation", self.premiere_circulation),
        )
        return [nom for nom, valeur in champs if not valeur]

    @property
    def completude(self):
        total = 5
        return round(100 * (total - len(self.champs_manquants)) / total)

    def get_absolute_url(self):
        return reverse("gestionUtilisateur:car_detail", args=[self.pk])


class EvenementVehicule(models.Model):
    class Type(models.TextChoices):
        CESSION = "cession", "Cession / transfert de propriété"
        KILOMETRAGE = "kilometrage", "Relevé kilométrique"
        ENTRETIEN = "entretien", "Entretien"
        REPARATION = "reparation", "Réparation"
        CONTROLE = "controle", "Contrôle technique"
        SINISTRE = "sinistre", "Sinistre"
        REMPLACEMENT_PIECE = "remplacement_piece", "Remplacement de pièce"
        EXPORTATION = "exportation", "Exportation"
        AUTRE = "autre", "Autre événement"

    voiture = models.ForeignKey(Voiture, on_delete=models.CASCADE, related_name="evenements")
    type_evenement = models.CharField("type d’événement", max_length=32, choices=Type.choices)
    kilometrage = models.PositiveIntegerField("kilométrage", null=True, blank=True)
    kilometrage_chaine = models.PositiveIntegerField("kilométrage confirmé sur la chaîne", default=0)
    description = models.TextField("description privée", blank=True)
    empreinte_document = models.CharField("empreinte du document", max_length=64, blank=True)
    document_prive = models.FileField(
        "document justificatif privé", storage=stockage_prive,
        upload_to="evenements/", blank=True,
    )
    empreinte_sha256 = models.CharField("empreinte SHA-256", max_length=64, unique=True)
    empreinte_globale_apres = models.CharField(
        "empreinte globale après événement", max_length=64, blank=True
    )
    index_chaine = models.PositiveBigIntegerField("index de l’événement sur la chaîne", null=True, blank=True)
    auteur = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.PROTECT,
        related_name="evenements_vehicule",
    )
    transaction_hash = models.CharField("transaction blockchain", max_length=66, blank=True)
    confirme_sur_chaine = models.BooleanField("confirmé sur la blockchain", default=False)
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-date_creation",)
        indexes = [models.Index(fields=("voiture", "date_creation"))]

    def __str__(self):
        return f"{self.get_type_evenement_display()} — {self.voiture}"


class TransfertVehicule(models.Model):
    class Statut(models.TextChoices):
        EN_ATTENTE = "en_attente", "En attente d'acceptation"
        EFFECTUE = "effectue", "Transfert effectué"
        ANNULE = "annule", "Annulé"
        EXPIRE = "expire", "Expiré"

    voiture = models.ForeignKey(Voiture, on_delete=models.PROTECT, related_name="transferts")
    ancien_proprietaire = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.PROTECT,
        related_name="transferts_inities",
    )
    nouveau_proprietaire = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.PROTECT,
        related_name="transferts_recus",
    )
    empreinte_acte_cession = models.CharField("empreinte de l'acte de cession", max_length=64)
    empreinte_globale_apres = models.CharField("empreinte du passeport après transfert", max_length=64)
    transaction_demande = models.CharField("transaction de demande", max_length=66, unique=True)
    transaction_finalisation = models.CharField("transaction de finalisation", max_length=66, blank=True)
    expiration = models.DateTimeField()
    statut = models.CharField(max_length=12, choices=Statut.choices, default=Statut.EN_ATTENTE)
    date_creation = models.DateTimeField(auto_now_add=True)
    date_finalisation = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-date_creation",)
        constraints = [models.UniqueConstraint(
            fields=("voiture",), condition=models.Q(statut="en_attente"),
            name="unique_transfert_en_attente_voiture",
        )]

    def __str__(self):
        return f"Transfert de {self.voiture} ({self.get_statut_display()})"


class AutorisationPartage(models.Model):
    voiture = models.ForeignKey(Voiture, on_delete=models.CASCADE, related_name="autorisations")
    acheteur = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.CASCADE,
        related_name="passeports_partages",
    )
    autorise_par = models.ForeignKey(
        "gestionUtilisateur.Utilisateur", on_delete=models.PROTECT,
        related_name="partages_autorises",
    )
    active = models.BooleanField(default=True)
    expire_le = models.DateTimeField("expiration du partage", null=True, blank=True)
    transaction_hash = models.CharField("transaction blockchain", max_length=66, blank=True)
    confirme_sur_chaine = models.BooleanField("confirmé sur la blockchain", default=False)
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("voiture", "acheteur"), name="unique_partage_voiture_acheteur")]
        ordering = ("-date_creation",)
