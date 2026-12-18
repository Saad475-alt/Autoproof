"""Fonctions métier ajoutées à l'unique modèle véhicule historique.

La voiture canonique reste gestionUtilisateur.Voiture afin de conserver les transactions
et les migrations blockchain déjà enregistrées.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone


class JournalVoiture(models.Model):
    voiture = models.ForeignKey('gestionUtilisateur.Voiture', on_delete=models.PROTECT, related_name='journal')
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=24)
    changements = models.JSONField(default=dict)
    date = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-date', '-pk')

    def __str__(self):
        return f'{self.action} — {self.voiture_id}'


class ReleveKilometrage(models.Model):
    voiture = models.ForeignKey('gestionUtilisateur.Voiture', on_delete=models.PROTECT, related_name='releves')
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    valeur = models.PositiveIntegerField()
    date = models.DateTimeField(default=timezone.now)
    transaction_hash = models.CharField(max_length=66, blank=True)

    class Meta:
        ordering = ('-date', '-pk')

