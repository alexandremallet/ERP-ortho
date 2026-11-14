"""Notes libres du bilan, lues par l'assistant (décision D60) ; jamais imprimées."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("bilans", "0003_texte_remise_du_modele"),
    ]

    operations = [
        migrations.AddField(
            model_name="bilan",
            name="notes_dictees",
            field=models.TextField(
                blank=True,
                help_text="Jamais imprimées ni envoyées : elles servent seulement à l'assistant.",
                verbose_name="notes libres",
            ),
        ),
    ]
