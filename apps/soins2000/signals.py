"""Signaux de Soins 2000 (branchés dans ``Soins2000Config.ready``).

- ``Acte`` enregistré (saisie, recalcul de la visite, contrôle d'ordonnance) : la saisie
  Soins 2000 suit l'acte (``services.synchroniser``, idempotent).
- ``Creance`` CPAM enregistrée (soldée, rouverte) : la saisie passe « payée » ou revient.
"""
from django.db.models.signals import post_save

_UID = "soins2000."


def _acte_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from . import services

    services.synchroniser(instance)


def _creance_enregistree(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from apps.facturation.models import Debiteur

    if instance.debiteur != Debiteur.CPAM or instance.acte_id is None:
        return
    from apps.actes.models import Acte

    from . import services

    services.synchroniser(Acte(pk=instance.acte_id))


def brancher() -> None:
    from apps.actes.models import Acte
    from apps.facturation.models import Creance

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID + "acte")
    post_save.connect(_creance_enregistree, sender=Creance, dispatch_uid=_UID + "creance")
