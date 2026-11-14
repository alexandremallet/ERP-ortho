"""Réglage « Proposer l'accès direct (bilan sans ordonnance) », désactivé par défaut
(décision de l'utilisateur du 14/11/2026 : « Non pas d'accès direct »)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("actes", "0003_deplacement_choisi"),
    ]

    operations = [
        migrations.AddField(
            model_name="parametresdemandes",
            name="acces_direct_propose",
            field=models.BooleanField(
                default=False,
                help_text="Laissez décoché si tous les bilans se font sur ordonnance du médecin.",
                verbose_name="Proposer l'accès direct (bilan sans ordonnance)",
            ),
        ),
    ]
