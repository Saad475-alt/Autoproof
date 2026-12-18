from django.db import migrations


def initialiser_reprise(apps, schema_editor):
    Voiture = apps.get_model('gestionUtilisateur', 'Voiture')
    Journal = apps.get_model('voitures', 'JournalVoiture')
    Releve = apps.get_model('voitures', 'ReleveKilometrage')
    for voiture in Voiture.objects.all().iterator():
        Journal.objects.create(
            voiture_id=voiture.pk, auteur_id=None, action='reprise',
            changements={'État initial': {'avant': '', 'apres': 'Données existantes reprises sans effacement'}},
        )
        Releve.objects.create(voiture_id=voiture.pk, auteur_id=None,
                              valeur=voiture.kilometrage, transaction_hash=voiture.transaction_creation)


class Migration(migrations.Migration):
    dependencies = [('voitures', '0001_initial')]
    operations = [migrations.RunPython(initialiser_reprise, migrations.RunPython.noop)]
