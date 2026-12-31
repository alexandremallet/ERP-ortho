"""Décision D104 (22/11/2026) : version 4 du schéma du bilan.

Le diagnostic porte la nature du trouble (dysphagie OU presbyphagie) puis cinq degrés de
sévérité. Les comptes rendus EN COURS passent en version 4, qui garde tous les codes de la
version 3 ; ceux qui avaient déjà une sévérité deviennent « dysphagie » (c'était le seul
trouble prévu). Les comptes rendus finalisés ou envoyés gardent leur version (leur PDF est
archivé ; ils se lisent « dysphagie »).
"""
from django.db import migrations, models

NATURE = "nature_trouble"
SEVERITE = "severite_dysphagie"
NOUVELLES_SEVERITES = ("legere_a_moderee", "moderee_a_severe")


def passer_les_brouillons_en_v4(apps, schema_editor):
    BilanDeglutition = apps.get_model("bilans", "BilanDeglutition")
    for deglutition in BilanDeglutition.objects.filter(version_schema__in=(2, 3),
                                                       bilan__statut="brouillon"):
        donnees = dict(deglutition.donnees or {})
        if donnees.get(SEVERITE) and NATURE not in donnees:
            donnees[NATURE] = {"choix": "dysphagie"}
        deglutition.donnees = donnees
        deglutition.version_schema = 4
        deglutition.save(update_fields=["donnees", "version_schema"])


def revenir_en_v3(apps, schema_editor):
    """Retour arrière : seuls les brouillons sans presbyphagie ni nouveau degré redeviennent
    v3 (la nature « dysphagie » ajoutée est retirée)."""
    BilanDeglutition = apps.get_model("bilans", "BilanDeglutition")
    for deglutition in BilanDeglutition.objects.filter(version_schema=4,
                                                       bilan__statut="brouillon"):
        donnees = dict(deglutition.donnees or {})
        nature = (donnees.get(NATURE) or {}).get("choix")
        severite = (donnees.get(SEVERITE) or {}).get("choix")
        if nature not in (None, "dysphagie") or severite in NOUVELLES_SEVERITES:
            continue
        donnees.pop(NATURE, None)
        deglutition.donnees = donnees
        deglutition.version_schema = 3
        deglutition.save(update_fields=["donnees", "version_schema"])


class Migration(migrations.Migration):

    dependencies = [
        ('bilans', '0005_envoi_signature_dictee_toux'),
    ]

    operations = [
        migrations.AlterField(
            model_name='bilandeglutition',
            name='version_schema',
            field=models.PositiveIntegerField(default=4, editable=False, verbose_name='version du schéma'),
        ),
        migrations.RunPython(passer_les_brouillons_en_v4, revenir_en_v3),
    ]
