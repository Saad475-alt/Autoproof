import json
import re

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.db.models import Q

from .models import (
    ROLES_ORGANISATION, AutorisationPartage, EvenementVehicule, Organisation,
    Utilisateur, Voiture,
)


class ProfilUtilisateurForm(forms.ModelForm):
    """Informations personnelles modifiables sans toucher à l'identité blockchain."""

    class Meta:
        model = Utilisateur
        fields = ("first_name", "last_name", "email", "telephone")
        labels = {
            "first_name": "Prénom",
            "last_name": "Nom",
            "email": "Adresse e-mail",
            "telephone": "Téléphone",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True


class UtilisateurModificationForm(forms.ModelForm):
    class Meta:
        model = Utilisateur
        fields = (
            "first_name", "last_name", "email", "telephone",
            "numero_identite", "role", "organisation", "role_valide", "is_active",
        )
        labels = {
            "first_name": "Prénom", "last_name": "Nom",
            "email": "Adresse e-mail", "telephone": "Téléphone",
            "numero_identite": "Numéro d’identité", "role": "Rôle",
            "organisation": "Organisation professionnelle",
            "role_valide": "Rôle vérifié par l’administrateur",
            "is_active": "Compte actif",
        }
        help_texts = {
            "role_valide": "Cochez cette case après avoir vérifié que la personne exerce bien le rôle demandé.",
            "is_active": "Le compte ne peut être activé que si son rôle est validé.",
        }

    def __init__(self, *args, autorise_admin=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not autorise_admin:
            self.fields["role"].choices = tuple(
                choice for choice in self.fields["role"].choices
                if choice[0] != Utilisateur.Role.ADMINISTRATEUR
            )
        self.fields["organisation"].queryset = Organisation.objects.filter(
            statut=Organisation.Statut.VERIFIEE
        )

    def clean(self):
        cleaned = super().clean()
        _valider_affectation_organisation(self, cleaned)
        if cleaned.get("is_active") and not cleaned.get("role_valide"):
            self.add_error(
                "role_valide",
                "Validez le rôle avant d’activer le compte.",
            )
        return cleaned


class UtilisateurCreationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Utilisateur
        fields = (
            "username",
            "first_name",
            "last_name",
            "email",
            "role",
            "telephone",
            "numero_identite",
            "organisation",
        )
        labels = {
            "username": "Nom d’utilisateur",
            "first_name": "Prénom",
            "last_name": "Nom",
            "email": "Adresse e-mail",
            "role": "Rôle sur la plateforme",
            "telephone": "Téléphone",
            "numero_identite": "Numéro d’identité",
            "organisation": "Organisation professionnelle",
        }
        help_texts = {
            "username": "Identifiant utilisé pour se connecter.",
            "role": "Les droits dans l’application dépendent de ce profil.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organisation"].queryset = Organisation.objects.filter(
            statut=Organisation.Statut.VERIFIEE
        )

    def clean(self):
        cleaned = super().clean()
        _valider_affectation_organisation(self, cleaned)
        return cleaned

    def save(self, commit=True):
        utilisateur = super().save(commit=False)
        # Seul un administrateur connecté crée des comptes. Le rôle
        # Administrateur leur donne accès à l’administration Django.
        utilisateur.is_staff = (
            utilisateur.role == Utilisateur.Role.ADMINISTRATEUR
        )
        if commit:
            utilisateur.save()
        return utilisateur


class InscriptionUtilisateurForm(UserCreationForm):
    """Inscription des particuliers et demande contr\u00f4l\u00e9e des professionnels."""

    role = forms.ChoiceField(
        choices=tuple(
            choice for choice in Utilisateur.Role.choices
            if choice[0] != Utilisateur.Role.ADMINISTRATEUR
        ),
        label="R\u00f4le souhait\u00e9",
    )
    organisation = forms.ModelChoiceField(
        queryset=Organisation.objects.none(), required=False,
        label="Organisation",
        empty_label="Choisir une organisation r\u00e9pertori\u00e9e…",
    )
    justificatif_rattachement = forms.FileField(
        required=False, label="Preuve de rattachement (PDF, PNG ou JPG, 5 Mo max)",
    )
    nouvelle_organisation = forms.BooleanField(
        required=False, label="Mon organisation n\u2019est pas dans la liste",
    )
    nom_organisation = forms.CharField(
        max_length=180, required=False, label="Nom l\u00e9gal de l\u2019organisation",
    )
    numero_enregistrement_organisation = forms.CharField(
        max_length=80, required=False, label="Num\u00e9ro d\u2019enregistrement de l\u2019organisation",
    )
    justificatif_organisation = forms.FileField(
        required=False, label="Justificatif officiel (PDF, PNG ou JPG, 5 Mo max)",
    )

    class Meta(UserCreationForm.Meta):
        model = Utilisateur
        fields = (
            "username", "first_name", "last_name", "email", "telephone",
            "numero_identite", "role", "organisation",
        )
        labels = {
            "username": "Nom d\u2019utilisateur", "first_name": "Pr\u00e9nom",
            "last_name": "Nom", "email": "Adresse e-mail",
            "telephone": "T\u00e9l\u00e9phone (facultatif)",
            "numero_identite": "Num\u00e9ro d\u2019identit\u00e9 (facultatif)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organisation"].queryset = Organisation.objects.filter(
            statut__in=(Organisation.Statut.VERIFIEE, Organisation.Statut.REPERTORIEE)
        )
        for name in ("first_name", "last_name", "email"):
            self.fields[name].required = True

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if Utilisateur.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Cette adresse e-mail est d\u00e9j\u00e0 utilis\u00e9e.")
        return email

    @staticmethod
    def _verifier_document(document):
        if document:
            if document.size > 5 * 1024 * 1024:
                raise forms.ValidationError("Le document ne doit pas d\u00e9passer 5 Mo.")
            import os
            if os.path.splitext(document.name)[1].lower() not in (".pdf", ".png", ".jpg", ".jpeg"):
                raise forms.ValidationError("Formats accept\u00e9s : PDF, PNG ou JPG.")
            header = document.read(8)
            document.seek(0)
            if not (
                header.startswith(b"%PDF-")
                or header.startswith(b"\x89PNG\r\n\x1a\n")
                or header.startswith(b"\xff\xd8\xff")
            ):
                raise forms.ValidationError("Le contenu ne correspond pas au type de fichier annonc\u00e9.")
        return document

    def clean_justificatif_rattachement(self):
        return self._verifier_document(self.cleaned_data.get("justificatif_rattachement"))

    def clean_justificatif_organisation(self):
        return self._verifier_document(self.cleaned_data.get("justificatif_organisation"))

    def clean(self):
        data = super().clean()
        role = data.get("role")
        expected = ROLES_ORGANISATION.get(role)
        organisation = data.get("organisation")
        nouveau = data.get("nouvelle_organisation")
        if expected:
            if nouveau:
                if organisation:
                    self.add_error("organisation", "Choisissez une organisation existante ou demandez-en une nouvelle.")
                if not data.get("nom_organisation"):
                    self.add_error("nom_organisation", "Indiquez le nom l\u00e9gal de l\u2019organisation.")
                if not data.get("numero_enregistrement_organisation"):
                    self.add_error("numero_enregistrement_organisation", "Indiquez le num\u00e9ro d\u2019enregistrement.")
                if not data.get("justificatif_organisation"):
                    self.add_error("justificatif_organisation", "Ajoutez un justificatif officiel.")
                nom = (data.get("nom_organisation") or "").strip()
                if nom and Organisation.objects.filter(nom__iexact=nom, type=expected).exists():
                    self.add_error("nom_organisation", "Cette organisation existe d\u00e9j\u00e0. Choisissez-la dans la liste.")
            else:
                if not organisation:
                    self.add_error("organisation", "Choisissez une organisation ou demandez son ajout.")
                elif organisation.type != expected:
                    self.add_error("organisation", "Le type d\u2019organisation ne correspond pas au r\u00f4le.")
                if not data.get("justificatif_rattachement"):
                    self.add_error("justificatif_rattachement", "Ajoutez une preuve de rattachement.")
        elif organisation or nouveau or any(data.get(name) for name in (
            "nom_organisation", "numero_enregistrement_organisation",
            "justificatif_organisation", "justificatif_rattachement",
        )):
            self.add_error("role", "Les particuliers n\u2019ont pas \u00e0 fournir d\u2019organisation.")
        return data

    def save(self, commit=True):
        utilisateur = super().save(commit=False)
        utilisateur.role = self.cleaned_data["role"]
        autonome = utilisateur.role in {
            Utilisateur.Role.PROPRIETAIRE, Utilisateur.Role.ACHETEUR_POTENTIEL,
        }
        utilisateur.role_valide = autonome
        utilisateur.statut_inscription = (
            Utilisateur.StatutInscription.APPROUVEE if autonome
            else Utilisateur.StatutInscription.EN_ATTENTE
        )
        utilisateur.is_active = autonome
        utilisateur.is_staff = False
        utilisateur.is_superuser = False
        utilisateur.role_blockchain_id = 0
        utilisateur.transaction_role = ""
        if commit:
            utilisateur.save()
        return utilisateur


class CreationVoitureForm(forms.ModelForm):
    transaction_hash = forms.CharField(widget=forms.HiddenInput, max_length=66)
    proprietaire = forms.ModelChoiceField(
        queryset=Utilisateur.objects.none(), required=False,
        label="Proprietaire actuel du vehicule",
    )

    class Meta:
        model = Voiture
        fields = ("vin", "marque", "modele", "annee", "kilometrage", "proprietaire", "description", "image_url")
        labels = {
            "vin": "VIN", "marque": "Marque", "modele": "Modele",
            "annee": "Annee", "kilometrage": "Kilometrage actuel",
            "description": "Description", "image_url": "URL photo",
        }

    def __init__(self, *args, chain_id=None, est_garage=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.est_garage = est_garage
        self.fields["vin"].required = True
        self.fields["proprietaire"].required = est_garage
        proprietaires = Utilisateur.objects.filter(
            is_active=True, role_valide=True, portefeuille_verifie=True,
            role=Utilisateur.Role.PROPRIETAIRE, chain_id=chain_id,
        ).exclude(adresse_blockchain="").order_by("username")
        self.fields["proprietaire"].queryset = proprietaires if est_garage else Utilisateur.objects.none()
        wallets = {
            str(user.pk): user.adresse_blockchain
            for user in self.fields["proprietaire"].queryset
        }
        self.fields["proprietaire"].widget.attrs["data-wallets"] = json.dumps(wallets)

    def clean_vin(self):
        return self.cleaned_data["vin"].strip().upper()


class EvenementVehiculeForm(forms.ModelForm):
    document = forms.FileField(required=False, label="Document justificatif (conservé dans le dossier privé)")
    transaction_hash = forms.CharField(widget=forms.HiddenInput, max_length=66)
    nonce = forms.CharField(widget=forms.HiddenInput, max_length=64)

    def clean_document(self):
        document = self.cleaned_data.get("document")
        if not document:
            return document
        if document.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Le justificatif ne doit pas dépasser 10 Mo.")
        import os
        extension = os.path.splitext(document.name)[1].lower()
        if extension not in (".pdf", ".png", ".jpg", ".jpeg"):
            raise forms.ValidationError("Formats acceptés : PDF, PNG ou JPG.")
        header = document.read(8)
        document.seek(0)
        if not (header.startswith(b"%PDF-") or header.startswith(b"\x89PNG\r\n\x1a\n") or header.startswith(b"\xff\xd8\xff")):
            raise forms.ValidationError("Le contenu ne correspond pas au type de fichier annoncé.")
        return document

    class Meta:
        model = EvenementVehicule
        fields = ("type_evenement", "kilometrage", "description")
        labels = {
            "type_evenement": "Type d’événement", "kilometrage": "Kilométrage",
            "description": "Détails privés (conservés hors chaîne)",
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("type_evenement") == EvenementVehicule.Type.KILOMETRAGE and cleaned.get("kilometrage") is None:
            self.add_error("kilometrage", "Le relevé kilométrique est obligatoire pour cet événement.")
        return cleaned


class PartagePasseportForm(forms.ModelForm):
    action = forms.ChoiceField(
        choices=(("grant", "Autoriser"), ("revoke", "Révoquer")),
    )
    duree = forms.IntegerField(
        label="Durée en jours", min_value=1, max_value=90, initial=30,
    )

    class Meta:
        model = AutorisationPartage
        fields = ("acheteur",)
        labels = {"acheteur": "Acheteur autorisé à consulter le passeport"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["acheteur"].queryset = Utilisateur.objects.filter(
            is_active=True,
            role=Utilisateur.Role.ACHETEUR_POTENTIEL,
        )


class DemandeTransfertVehiculeForm(forms.Form):
    nouveau_proprietaire = forms.ModelChoiceField(
        queryset=Utilisateur.objects.none(), label="Nouveau propriétaire",
    )
    acte_cession = forms.FileField(
        label="Acte de cession (seule son empreinte sera conservée)",
    )
    transaction_hash = forms.CharField(widget=forms.HiddenInput, max_length=66)

    def __init__(self, *args, proprietaire, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["nouveau_proprietaire"].queryset = Utilisateur.objects.filter(
            is_active=True,
            role_valide=True,
            portefeuille_verifie=True,
            chain_id=proprietaire.chain_id,
            # Un véhicule ne se cède qu'à un compte « Propriétaire » (pas à un professionnel).
            role=Utilisateur.Role.PROPRIETAIRE,
        ).exclude(pk=proprietaire.pk).exclude(
            Q(is_superuser=True) | Q(role=Utilisateur.Role.ADMINISTRATEUR)
        ).order_by("username")

    def clean_transaction_hash(self):
        value = self.cleaned_data["transaction_hash"].lower()
        if not re.fullmatch(r"0x[0-9a-f]{64}", value):
            raise forms.ValidationError("Hash de transaction invalide.")
        return value

    def clean_acte_cession(self):
        document = self.cleaned_data["acte_cession"]
        if document.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Le document dépasse la limite de 10 Mo.")
        return document


class OrganisationCreationForm(forms.ModelForm):
    justificatif = forms.FileField(label="Justificatif légal (non conservé)")

    class Meta:
        model = Organisation
        fields = ("nom", "type", "numero_enregistrement")
        labels = {
            "nom": "Nom légal", "type": "Type d’organisation",
            "numero_enregistrement": "Numéro d’enregistrement",
        }


def _valider_affectation_organisation(form, cleaned):
    role = cleaned.get("role")
    organisation = cleaned.get("organisation")
    expected_type = ROLES_ORGANISATION.get(role)
    if expected_type and not organisation:
        form.add_error("organisation", "Ce rôle professionnel doit être rattaché à une organisation vérifiée.")
    elif expected_type and organisation and organisation.type != expected_type:
        form.add_error("organisation", "Le type d’organisation ne correspond pas au rôle choisi.")
    elif not expected_type and organisation:
        form.add_error("organisation", "Seuls les rôles professionnels peuvent être rattachés à une organisation.")
