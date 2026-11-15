"""Décision D89 : courrier au médecin quand le bilan n'est pas encore fait, patients vus
chez eux. La phrase d'ouverture par défaut devient « Je vais réaliser à domicile dans les
prochains jours les bilans orthophoniques ci-dessous. »

Une base restée sur l'ancienne valeur par défaut passe à la nouvelle ; un texte modifié
par l'utilisateur (différent de l'ancienne valeur par défaut) est gardé tel quel.
"""
from django.db import migrations, models

ANCIENNE = "Je dois réaliser {etablissement} les bilans orthophoniques ci-dessous."
NOUVELLE = (
    "Je vais réaliser {etablissement} dans les prochains jours les bilans "
    "orthophoniques ci-dessous."
)
# Même décision pour les bilans à faire dans un établissement.
ANCIENNE_ETABLISSEMENT = (
    "À la demande de {etablissement}, je dois réaliser les bilans orthophoniques "
    "ci-dessous."
)
NOUVELLE_ETABLISSEMENT = (
    "À la demande de {etablissement}, je vais réaliser dans les prochains jours les "
    "bilans orthophoniques ci-dessous."
)


def appliquer(apps, schema_editor):
    Parametres = apps.get_model("ordonnances", "ParametresOrdonnances")
    Parametres.objects.filter(introduction_domicile_a_venir=ANCIENNE).update(
        introduction_domicile_a_venir=NOUVELLE)
    Parametres.objects.filter(introduction_actes_a_venir=ANCIENNE_ETABLISSEMENT).update(
        introduction_actes_a_venir=NOUVELLE_ETABLISSEMENT)


def revenir(apps, schema_editor):
    Parametres = apps.get_model("ordonnances", "ParametresOrdonnances")
    Parametres.objects.filter(introduction_domicile_a_venir=NOUVELLE).update(
        introduction_domicile_a_venir=ANCIENNE)
    Parametres.objects.filter(introduction_actes_a_venir=NOUVELLE_ETABLISSEMENT).update(
        introduction_actes_a_venir=ANCIENNE_ETABLISSEMENT)


class Migration(migrations.Migration):

    dependencies = [
        ("ordonnances", "0003_decisions_d20_d22_donnees"),
    ]

    operations = [
        migrations.AlterField(
            model_name="parametresordonnances",
            name="introduction_domicile_a_venir",
            field=models.TextField(
                default=NOUVELLE,
                verbose_name="introduction, bilans à faire chez le patient ({etablissement})",
            ),
        ),
        migrations.AlterField(
            model_name="parametresordonnances",
            name="introduction_actes_a_venir",
            field=models.TextField(
                default=NOUVELLE_ETABLISSEMENT,
                verbose_name="introduction, actes à venir ({etablissement})",
            ),
        ),
        migrations.RunPython(appliquer, revenir),
    ]
