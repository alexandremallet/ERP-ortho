"""Décision D134 (23/11/2026) : version 5 du schéma du bilan.

« Le logiciel doit exiger le choix du trouble. La presbyphagie n'a pas d'échelle,
contrairement à la dysphagie qui en a 5. »

Les comptes rendus EN COURS (brouillons) de la version 4 passent en version 5, qui garde
toutes les rubriques et tous les codes :

- « presbyphagie » avec un degré : le degré est retiré (le commentaire du diagnostic, rangé
  avec la sévérité, reste) ;
- un degré sans trouble choisi : le degré reste, rien n'est déduit ; le trouble sera
  simplement demandé avant de finaliser.

Les comptes rendus finalisés ou envoyés gardent leur version (leur PDF est archivé).
Logique recopiée ici (et non importée) : une migration ne dépend pas du code qui évolue.
"""
from django.db import migrations, models

NATURE = "nature_trouble"
SEVERITE = "severite_dysphagie"


def _sans_degre_de_presbyphagie(donnees: dict) -> dict:
    donnees = dict(donnees or {})
    nature = (donnees.get(NATURE) or {}).get("choix")
    severite = donnees.get(SEVERITE)
    if nature == "presbyphagie" and isinstance(severite, dict) and severite.get("choix"):
        reste = {k: v for k, v in severite.items() if k != "choix"}
        if reste:
            donnees[SEVERITE] = reste
        else:
            donnees.pop(SEVERITE)
    return donnees


def passer_les_brouillons_en_v5(apps, schema_editor):
    BilanDeglutition = apps.get_model("bilans", "BilanDeglutition")
    for deglutition in BilanDeglutition.objects.filter(version_schema=4,
                                                       bilan__statut="brouillon"):
        deglutition.donnees = _sans_degre_de_presbyphagie(deglutition.donnees)
        deglutition.version_schema = 5
        deglutition.save(update_fields=["donnees", "version_schema"])


def revenir_en_v4(apps, schema_editor):
    """Retour arrière : les brouillons de la version 5 redeviennent version 4 (leurs données
    y sont toutes valides ; un degré retiré ne revient pas)."""
    BilanDeglutition = apps.get_model("bilans", "BilanDeglutition")
    BilanDeglutition.objects.filter(version_schema=5, bilan__statut="brouillon").update(
        version_schema=4)


class Migration(migrations.Migration):

    dependencies = [
        ('bilans', '0006_diagnostic_presbyphagie'),
    ]

    operations = [
        migrations.AlterField(
            model_name='bilandeglutition',
            name='version_schema',
            field=models.PositiveIntegerField(default=5, editable=False, verbose_name='version du schéma'),
        ),
        migrations.RunPython(passer_les_brouillons_en_v5, revenir_en_v4),
    ]
