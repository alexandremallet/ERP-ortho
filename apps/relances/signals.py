"""Signaux des relances : les arrêts du brief §6.7 « Arrêts » et §7 règles 2 et 3.

- ``paiement_rapproche`` (facture soldée) : relances en cours annulées, tâches closes ;
- avoir émis sur une facture : relances en cours annulées ;
- décès enregistré sur la fiche patient : relances suspendues, tâche de décision.

Les récepteurs tournent dans la transaction de l'événement : s'ils échouent, rien n'est
enregistré.
"""
from django.db.models.signals import post_save

_UID = "relances."


def _paiement_rapproche(sender, facture=None, utilisateur=None, **kwargs):
    if facture is None:
        return
    from .services import arreter_apres_paiement

    arreter_apres_paiement(facture, utilisateur)


def _avoir_enregistre(sender, instance, created=False, raw=False, **kwargs):
    if raw or not created:
        return
    from .services import arreter_apres_avoir

    arreter_apres_avoir(instance)


def _patient_enregistre(sender, instance, raw=False, **kwargs):
    if raw or instance.date_deces is None:
        return
    from .services import suspendre_pour_deces

    suspendre_pour_deces(instance)


def brancher() -> None:
    from apps.facturation.models import Avoir
    from apps.paiements.signals import paiement_rapproche
    from apps.referentiels.models import Patient

    paiement_rapproche.connect(_paiement_rapproche, dispatch_uid=_UID + "paiement")
    post_save.connect(_avoir_enregistre, sender=Avoir, dispatch_uid=_UID + "avoir")
    post_save.connect(_patient_enregistre, sender=Patient, dispatch_uid=_UID + "deces")
