from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gestionUtilisateur", "0007_organisation_utilisateur_organisation"),
    ]

    operations = [
        migrations.AddField(
            model_name="utilisateur",
            name="role_blockchain_id",
            field=models.PositiveSmallIntegerField(
                default=0,
                editable=False,
                verbose_name="rôle actuellement publié sur la blockchain",
            ),
        ),
        migrations.AddField(
            model_name="evenementvehicule",
            name="empreinte_globale_apres",
            field=models.CharField(
                blank=True,
                max_length=64,
                verbose_name="empreinte globale après événement",
            ),
        ),
        migrations.AddField(
            model_name="evenementvehicule",
            name="index_chaine",
            field=models.PositiveBigIntegerField(
                blank=True,
                null=True,
                verbose_name="index de l’événement sur la chaîne",
            ),
        ),
        migrations.AddField(
            model_name="evenementvehicule",
            name="kilometrage_chaine",
            field=models.PositiveIntegerField(
                default=0,
                verbose_name="kilométrage confirmé sur la chaîne",
            ),
        ),
        migrations.AlterField(
            model_name="evenementvehicule",
            name="type_evenement",
            field=models.CharField(
                choices=[
                    ("kilometrage", "Relevé kilométrique"),
                    ("entretien", "Entretien"),
                    ("reparation", "Réparation"),
                    ("controle", "Contrôle technique"),
                    ("sinistre", "Sinistre"),
                    ("remplacement_piece", "Remplacement de pièce"),
                    ("exportation", "Exportation"),
                    ("autre", "Autre événement"),
                ],
                max_length=32,
                verbose_name="type d’événement",
            ),
        ),
        migrations.AlterField(
            model_name="organisation",
            name="statut",
            field=models.CharField(
                choices=[
                    ("en_attente", "En attente de vérification"),
                    ("verifiee", "Vérifiée par l’administrateur"),
                ],
                default="en_attente",
                max_length=16,
                verbose_name="statut",
            ),
        ),
    ]
