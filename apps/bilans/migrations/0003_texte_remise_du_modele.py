"""Texte de remise à l'équipe soignante repris du modèle de compte rendu (décision D50).

Une base restée sur l'ancien texte par défaut, jamais modifié à la main (trace
« modification » au journal), prend le texte du modèle. Un texte personnalisé est gardé.
"""
from django.db import migrations

ANCIEN = "Un exemplaire de ce compte rendu est remis à l'équipe soignante."
NOUVEAU = ("Remis à l’équipe soignante pour servir et faire valoir ce que de droit "
           "(copie au médecin prescripteur).")


def appliquer(apps, schema_editor):
    Parametres = apps.get_model("bilans", "ParametresBilans")
    Journal = apps.get_model("socle", "Journal")
    parametres = Parametres.objects.filter(pk=1).first()
    if parametres is None or parametres.texte_remise_equipe != ANCIEN:
        return
    modifie = any(
        (e.detail or {}).get("champ") == "texte_remise_equipe"
        for e in Journal.objects.filter(objet_type="bilans.parametresbilans",
                                        action="modification").only("detail")
    )
    if not modifie:
        parametres.texte_remise_equipe = NOUVEAU
        parametres.save(update_fields=["texte_remise_equipe"])


class Migration(migrations.Migration):

    dependencies = [
        ("bilans", "0002_modele_crbo_d23_d50"),
        ("socle", "0004_mot_de_passe_facultatif"),
    ]

    operations = [
        migrations.RunPython(appliquer, migrations.RunPython.noop),
    ]
