from django.db import migrations


def retirer_role_proprietaire(apps, schema_editor):
    """Les propriétaires n'ont plus de rôle on-chain (contrat v3).

    Le rôle EVM 1 publié sur l'ancien contrat n'a plus de sens : on le retire
    de la base pour que le changement de portefeuille ne soit plus bloqué.
    """
    Utilisateur = apps.get_model("gestionUtilisateur", "Utilisateur")
    Utilisateur.objects.filter(role="proprietaire").update(
        role_blockchain_id=0, transaction_role=""
    )


class Migration(migrations.Migration):

    dependencies = [
        ("gestionUtilisateur", "0010_alter_evenementvehicule_type_evenement_and_more"),
    ]

    operations = [
        migrations.RunPython(retirer_role_proprietaire, migrations.RunPython.noop),
    ]
