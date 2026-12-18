from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gestionUtilisateur", "0008_passeportvehicule_v2"),
    ]

    operations = [
        migrations.AddField(
            model_name="utilisateur",
            name="role_valide",
            field=models.BooleanField(
                default=True,
                verbose_name="rôle vérifié par l’administrateur",
            ),
        ),
    ]
