"""Décision D114 (22/11/2026) : courrier au médecin quand le bilan n'est pas encore fait.
La demande par défaut devient « pourriez-vous établir pour chaque patient concerné une
ordonnance de régularisation ? » au lieu de « une nouvelle ordonnance ? ». Aucune date
n'y est imposée au médecin (la formule n'admet aucune variable).

Une base restée exactement sur l'ancienne valeur par défaut passe à la nouvelle ; un texte
modifié par l'utilisateur est gardé tel quel. Le courrier du bilan déjà fait ne change pas.
"""
from django.db import migrations, models

ANCIENNE = (
    "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
    "patient concerné une nouvelle ordonnance ?"
)
NOUVELLE = (
    "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
    "patient concerné une ordonnance de régularisation ?"
)


def appliquer(apps, schema_editor):
    Parametres = apps.get_model("ordonnances", "ParametresOrdonnances")
    Parametres.objects.filter(phrase_nouvelle_ordonnance=ANCIENNE).update(
        phrase_nouvelle_ordonnance=NOUVELLE)


def revenir(apps, schema_editor):
    Parametres = apps.get_model("ordonnances", "ParametresOrdonnances")
    Parametres.objects.filter(phrase_nouvelle_ordonnance=NOUVELLE).update(
        phrase_nouvelle_ordonnance=ANCIENNE)


class Migration(migrations.Migration):

    dependencies = [
        ("ordonnances", "0004_decision_d89"),
    ]

    operations = [
        migrations.AlterField(
            model_name="parametresordonnances",
            name="phrase_nouvelle_ordonnance",
            field=models.TextField(
                default=NOUVELLE,
                verbose_name="demande d'ordonnance, bilans à venir (aucune variable)",
            ),
        ),
        migrations.RunPython(appliquer, revenir),
    ]
