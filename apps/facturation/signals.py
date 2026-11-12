"""Signaux de la facturation : les créances suivent chaque enregistrement d'un acte
(saisie, recalcul de la visite, édition en ligne)."""
from django.db.models.signals import post_save

_UID = "facturation.creances.acte"


def _acte_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from .creances import synchroniser_creances

    synchroniser_creances(instance)


def brancher() -> None:
    from apps.actes.models import Acte

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID)
