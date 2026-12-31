"""Demande de bilan (décisions du 23/11/2026).

- D136 : « premier bilan » ou « renouvellement », choisi à chaque ajout d'un bilan ; les
  demandes existantes restent « premier bilan » (comportement d'avant).
- D137 : attestation de droits notée avant le bilan, comme la carte Vitale.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('actes', '0005_journee_bilans_vides'),
    ]

    operations = [
        migrations.AddField(
            model_name='demande',
            name='attestation_droits_lue',
            field=models.BooleanField(default=False, editable=False, verbose_name='attestation de droits notée avant le bilan'),
        ),
        migrations.AddField(
            model_name='demande',
            name='type_bilan_prevu',
            field=models.CharField(choices=[('bilan_initial', 'Premier bilan'), ('bilan_renouvellement', 'Renouvellement')], default='bilan_initial', editable=False, max_length=25, verbose_name='premier bilan ou renouvellement'),
        ),
    ]
