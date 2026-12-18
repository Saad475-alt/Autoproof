from datetime import date
import re
from django import forms
from django.core.exceptions import ValidationError
from gestionUtilisateur.models import Utilisateur, Voiture


class FicheForm(forms.ModelForm):
    class Meta:
        model = Voiture
        fields = ('immatriculation', 'couleur', 'carburant', 'motorisation', 'premiere_circulation', 'description', 'image_url')
        widgets = {'premiere_circulation': forms.DateInput(attrs={'type': 'date'}),
                   'description': forms.Textarea(attrs={'rows': 4})}

    def clean_premiere_circulation(self):
        value = self.cleaned_data.get('premiere_circulation')
        if value and value > date.today():
            raise ValidationError('La date de première circulation ne peut pas être future.')
        return value


class PartageTemporaireForm(forms.Form):
    beneficiaire = forms.ModelChoiceField(label='Acheteur potentiel', queryset=Utilisateur.objects.none())
    duree = forms.IntegerField(label='Durée en jours', min_value=1, max_value=90, initial=30)

    def __init__(self, *args, acteur=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Le partage sert à montrer le passeport à un acheteur : les professionnels voient déjà
        # les véhicules certifiés, ils n'ont donc pas à figurer dans la liste.
        qs = Utilisateur.objects.filter(is_active=True, role=Utilisateur.Role.ACHETEUR_POTENTIEL)
        if acteur and acteur.pk:
            qs = qs.exclude(pk=acteur.pk)
        self.fields['beneficiaire'].queryset = qs.order_by('username')


class AssocierProprietaireInitialForm(forms.Form):
    proprietaire = forms.ModelChoiceField(
        label="Acheteur / proprietaire", queryset=Utilisateur.objects.none(),
    )
    transaction_hash = forms.CharField(widget=forms.HiddenInput, max_length=66)

    def __init__(self, *args, chain_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proprietaire"].queryset = Utilisateur.objects.filter(
            is_active=True, role_valide=True, portefeuille_verifie=True,
            chain_id=chain_id, role=Utilisateur.Role.PROPRIETAIRE,
        ).exclude(adresse_blockchain="").order_by("username")

    def clean_transaction_hash(self):
        value = self.cleaned_data["transaction_hash"].lower()
        if not re.fullmatch(r"0x[0-9a-f]{64}", value):
            raise ValidationError("Hash de transaction invalide.")
        return value
