"""Services métier du parc : journal des modifications et relevés kilométriques.

Aucune clé privée n'est jamais utilisée côté Django. Les appels sont signés via MetaMask.
"""
from .models import JournalVoiture, ReleveKilometrage


def journaliser(voiture, auteur, action, changements):
    return JournalVoiture.objects.create(voiture=voiture, auteur=auteur,
                                         action=action, changements=changements)


def releve(voiture, auteur, valeur, transaction_hash=''):
    return ReleveKilometrage.objects.create(voiture=voiture, auteur=auteur,
                         valeur=valeur, transaction_hash=transaction_hash)

