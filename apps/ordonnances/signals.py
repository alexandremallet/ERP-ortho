"""Signaux des ordonnances (branchés dans ``OrdonnancesConfig.ready``).

- ``Acte`` enregistré : tâches « ordonnance à obtenir ou corriger », « en attente de la
  décision de la CPAM » et, en accès direct, « CRBO au médecin traitant » et « dépôt au
  DMP » (idempotent).
- ``Contact`` enregistré (y compris par l'édition en ligne) : l'adresse saisie pendant
  l'appel prépare l'envoi de la demande en attente, après validation ; un numéro ADELI
  saisi est retiré des demandes non envoyées.
- ``ParametresOrdonnances`` enregistré (écran des paramètres, édition en ligne, admin) :
  un paramètre du contrôle qui change recontrôle les ordonnances concernées
  (``services.recontroler_apres_changement_de_parametre``). Le résultat est laissé sur
  l'instance (``_recontroles``) pour l'écran ; l'utilisateur, s'il est posé sur
  l'instance (``_utilisateur_modification``), est repris au journal.
"""
from django.db.models.signals import post_save, pre_save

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


def _champs_controle(update_fields) -> tuple[str, ...]:
    from .services import CHAMPS_PARAMETRES_CONTROLE

    if update_fields is None:
        return CHAMPS_PARAMETRES_CONTROLE
    return tuple(c for c in CHAMPS_PARAMETRES_CONTROLE if c in set(update_fields))


def _parametres_avant(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._controle_avant = None
    if raw or instance.pk is None:
        return
    champs = _champs_controle(update_fields)
    if champs:
        instance._controle_avant = sender.objects.filter(pk=instance.pk).values(*champs).first()


def _parametres_enregistres(sender, instance, raw=False, **kwargs):
    avant = getattr(instance, "_controle_avant", None)
    instance._controle_avant = None
    instance._recontroles = ()
    if raw or not avant:
        return
    from . import services

    utilisateur = getattr(instance, "_utilisateur_modification", None)
    resultats = []
    for champ, ancienne in avant.items():
        nouvelle = bool(getattr(instance, champ))
        if bool(ancienne) != nouvelle:
            resultats.append(services.recontroler_apres_changement_de_parametre(
                champ, bool(ancienne), nouvelle, utilisateur=utilisateur))
    instance._recontroles = tuple(resultats)


def brancher() -> None:
    from apps.actes.models import Acte
    from apps.referentiels.models import Contact

    from .models import ParametresOrdonnances

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID + "acte")
    post_save.connect(_contact_enregistre, sender=Contact, dispatch_uid=_UID + "contact")
    pre_save.connect(_parametres_avant, sender=ParametresOrdonnances,
                     dispatch_uid=_UID + "parametres_avant")
    post_save.connect(_parametres_enregistres, sender=ParametresOrdonnances,
                      dispatch_uid=_UID + "parametres")
