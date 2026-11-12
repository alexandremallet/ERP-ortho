"""Signaux des bilans (branchés dans ``BilansConfig.ready``).

``Acte`` enregistré : tâches « CRBO à rédiger » et « CRBO à envoyer » (idempotent).
"""
from django.db.models.signals import post_save

_UID = "bilans."


def _acte_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from . import services

    services.synchroniser_taches(instance)


def brancher() -> None:
    from apps.actes.models import Acte

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID + "acte")
