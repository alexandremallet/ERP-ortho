"""Signaux de la facturation.

- Les créances suivent chaque enregistrement d'un acte (saisie, recalcul de la visite,
  édition en ligne).
- ``facture_annulee`` est émis une fois, dans la transaction de ``services.annuler_facture``,
  quand une facture émise est annulée (décision D30). Arguments : ``sender=Facture``,
  ``facture`` (à jour) et ``utilisateur``. Les relances s'y abonnent pour arrêter les
  étapes à venir de la facture. Si un récepteur échoue, rien n'est enregistré.
"""
from django.db.models.signals import post_save
from django.dispatch import Signal

_UID = "facturation.creances.acte"

facture_annulee = Signal()


def _acte_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from .creances import synchroniser_creances

    synchroniser_creances(instance)


def brancher() -> None:
    from apps.actes.models import Acte

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID)
