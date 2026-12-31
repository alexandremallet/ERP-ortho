"""Décision D135 (23/11/2026) : un choix d'ALD fait à la main synchronise l'ordonnance et la
fiche du patient.

Nouveau champ ``Ordonnance.zone_ald_suit_fiche`` : vrai quand l'ordonnance ne porte ni
partie ni mention ALD et que sa zone a été choisie (fenêtre « ALD / Hors ALD / Inconnu »)
ou reprise de la fiche (décision D80). Cette zone n'est pas imposée par le papier : elle
suit ensuite la fiche du patient. Faux pour toutes les ordonnances existantes : leur zone
est gardée telle quelle (on ne sait pas d'où elle vient).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("ordonnances", "0005_decision_d114"),
    ]

    operations = [
        migrations.AddField(
            model_name="ordonnance",
            name="zone_ald_suit_fiche",
            field=models.BooleanField(
                default=False, editable=False,
                verbose_name="zone ALD reprise de la fiche du patient",
            ),
        ),
    ]
