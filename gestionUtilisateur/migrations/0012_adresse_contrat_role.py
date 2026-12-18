from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gestionUtilisateur", "0011_proprietaires_sans_role_blockchain"),
    ]

    operations = [
        migrations.AddField(
            model_name="utilisateur",
            name="adresse_contrat_role",
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=42,
                verbose_name="adresse du contrat ayant reçu le rôle",
            ),
        ),
        migrations.AddField(
            model_name="utilisateur",
            name="deploiement_role",
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=66,
                verbose_name="identifiant du déploiement ayant reçu le rôle",
            ),
        ),
    ]
