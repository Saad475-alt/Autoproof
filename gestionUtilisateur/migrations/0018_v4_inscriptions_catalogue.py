# Merge V4 signup approval, private evidence storage and public organization catalog
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import migrations, models
import django.db.models.deletion


CATALOGUE = (
    ("assureur", "Wafa Assurance"),
    ("assureur", "RMA - Royale Marocaine d'Assurance"),
    ("assureur", "AtlantaSanad Assurance"),
    ("assureur", "Sanlam Maroc"),
    ("assureur", "AXA Assurance Maroc"),
    ("controle", "DEKRA Automotive Maroc"),
    ("controle", "SGS Maroc"),
    ("garage", "Rahmouni Auto Service - Casablanca"),
    ("garage", "Atelier Central Carrasco - Kenitra"),
    ("garage", "New Top Auto - Benslimane"),
    ("garage", "Toyota du Maroc - Centre de service Casablanca"),
    ("garage", "Toyota du Maroc - Marrakech"),
    ("constructeur", "Renault Commerce Maroc"),
    ("constructeur", "Auto Hall"),
    ("constructeur", "Toyota du Maroc"),
)


def charger_catalogue(apps, schema_editor):
    Organisation = apps.get_model("gestionUtilisateur", "Organisation")
    for type_, nom in CATALOGUE:
        if not Organisation.objects.filter(nom__iexact=nom, type=type_).exists():
            Organisation.objects.create(
                nom=nom, type=type_, statut="repertoriee", empreinte_justificatif=""
            )


class Migration(migrations.Migration):
    dependencies = [("gestionUtilisateur", "0017_voiture_date_modification_voiture_dossier_statut_and_more")]

    operations = [
        migrations.AddField(
            model_name="organisation",
            name="justificatif_prive",
            field=models.FileField(
                blank=True,
                storage=FileSystemStorage(location=settings.BASE_DIR / "private_documents"),
                upload_to="organisations/",
                verbose_name="justificatif priv\u00e9",
            ),
        ),
        migrations.AlterField(
            model_name="organisation",
            name="statut",
            field=models.CharField(
                choices=[
                    ("en_attente", "En attente de v\u00e9rification"),
                    ("repertoriee", "R\u00e9pertori\u00e9e (non v\u00e9rifi\u00e9e par AutoProof)"),
                    ("verifiee", "V\u00e9rifi\u00e9e par l\u2019administrateur"),
                ],
                default="en_attente",
                max_length=16,
                verbose_name="statut",
            ),
        ),
        migrations.AddField(
            model_name="utilisateur",
            name="statut_inscription",
            field=models.CharField(
                choices=[
                    ("en_attente", "En attente"),
                    ("approuvee", "Approuv\u00e9e"),
                    ("refusee", "Refus\u00e9e"),
                ],
                default="approuvee",
                max_length=12,
                verbose_name="statut de la demande",
            ),
        ),
        migrations.AddField(
            model_name="utilisateur",
            name="date_decision_inscription",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="utilisateur",
            name="justificatif_rattachement",
            field=models.FileField(
                blank=True,
                storage=FileSystemStorage(location=settings.BASE_DIR / "private_documents"),
                upload_to="rattachements/",
                verbose_name="preuve de rattachement professionnelle",
            ),
        ),
        migrations.AddField(
            model_name="utilisateur",
            name="empreinte_rattachement",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="utilisateur",
            name="decide_par",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="demandes_traitees",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.RunPython(charger_catalogue, migrations.RunPython.noop),
    ]
