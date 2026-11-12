"""Signaux des ordonnances (branchés dans ``OrdonnancesConfig.ready``).

- ``Acte`` enregistré : tâches « ordonnance à obtenir ou corriger » et, en accès direct,
  « CRBO au médecin traitant » et « dépôt au DMP » (idempotent).
- ``Contact`` enregistré (y compris par l'édition en ligne) : l'adresse saisie pendant
  l'appel prépare l'envoi de la demande en attente, après validation ; un numéro ADELI
  saisi est retiré des demandes non envoyées.
"""
from django.db.models.signals import post_save

_UID = "ordonnances."


def _acte_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from . import services

    services.synchroniser_taches_acte(instance)


def _contact_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    from . import demandes

    demandes.contact_modifie(instance)


def brancher() -> None:
    from apps.actes.models import Acte
    from apps.referentiels.models import Contact

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID + "acte")
    post_save.connect(_contact_enregistre, sender=Contact, dispatch_uid=_UID + "contact")
