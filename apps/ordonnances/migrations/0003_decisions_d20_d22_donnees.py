"""Décisions D20 et D22 sur une base existante.

- D20 : « une ordonnance corrigée datée après le bilan est acceptée ». Une base restée à
  l'ancienne valeur par défaut (non) passe à oui. Si l'utilisateur avait réglé ce point
  lui-même (trace « modification » au journal), son choix est gardé.
- D22 : l'ordre par défaut des moyens de contact devient e-mail, Apicrypt, MSSanté,
  courrier. Une base restée sur l'ancien ordre par défaut (Apicrypt, e-mail) et jamais
  modifiée à la main passe au nouvel ordre.

Le recontrôle des ordonnances concernées (actes débloqués vers l'Assurance Maladie) ne se
fait pas ici : une migration ne voit que les modèles historiques. Il est noté dans
``recontroles_a_faire`` et exécuté juste après la migration, avec le code à jour, par le
service existant ``recontroler_apres_changement_de_parametre``
(``apps.ordonnances.signals._apres_migration``).
"""
from django.db import migrations

ANCIEN_ORDRE = ["apicrypt", "email"]
NOUVEL_ORDRE = ["email", "apicrypt", "mssante", "courrier"]
CHAMP_D20 = "regularisation_posterieure_acceptee"


def _modifie_a_la_main(Journal, champ: str) -> bool:
    entrees = Journal.objects.filter(
        objet_type="ordonnances.parametresordonnances",
        action__in=("modification", "parametre_controle_modifie"),
    )
    return any((e.detail or {}).get("champ") == champ for e in entrees.only("detail"))


def appliquer(apps, schema_editor):
    Parametres = apps.get_model("ordonnances", "ParametresOrdonnances")
    Journal = apps.get_model("socle", "Journal")
    parametres = Parametres.objects.filter(pk=1).first()
    if parametres is None:
        return  # base neuve : les nouvelles valeurs par défaut s'appliqueront
    champs = []
    if not parametres.regularisation_posterieure_acceptee \
            and not _modifie_a_la_main(Journal, CHAMP_D20):
        parametres.regularisation_posterieure_acceptee = True
        a_faire = list(parametres.recontroles_a_faire or [])
        a_faire.append([CHAMP_D20, False, True])
        parametres.recontroles_a_faire = a_faire
        champs += [CHAMP_D20, "recontroles_a_faire"]
    if list(parametres.ordre_canaux or []) == ANCIEN_ORDRE \
            and not _modifie_a_la_main(Journal, "ordre_canaux"):
        parametres.ordre_canaux = list(NOUVEL_ORDRE)
        champs.append("ordre_canaux")
    if champs:
        # Modèle historique : aucun signal, aucun recontrôle ici (voir plus haut).
        parametres.save(update_fields=champs)


class Migration(migrations.Migration):

    dependencies = [
        ("ordonnances", "0002_decisions_d20_d22"),
        ("socle", "0004_mot_de_passe_facultatif"),
    ]

    operations = [
        migrations.RunPython(appliquer, migrations.RunPython.noop),
    ]
