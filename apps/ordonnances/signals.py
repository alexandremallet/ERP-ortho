"""Signaux des ordonnances (branchés dans ``OrdonnancesConfig.ready``).

- ``Acte`` enregistré : tâches « ordonnance à obtenir ou corriger », « en attente de la
  décision de la CPAM » et, en accès direct, « CRBO au médecin traitant » et « dépôt au
  DMP » (idempotent).
- ``Contact`` enregistré (y compris par l'édition en ligne) : l'adresse saisie pendant
  l'appel prépare l'envoi de la demande en attente, après validation ; un numéro ADELI
  saisi est retiré des demandes non envoyées.
- ``Patient`` dont l'ALD change (édition en ligne de la fiche, notamment ; décision D135) :
  zones ALD qui suivent la fiche, recontrôle des ordonnances concernées, question ALD
  retirée des courriers en préparation (``ald_fiche.fiche_modifiee``). Un service qui
  enregistre lui-même la fiche et recalcule (``ald_fiche.recalcul_gere``) n'est pas doublé.
- ``ParametresOrdonnances`` enregistré (écran des paramètres, édition en ligne, admin) :
  un paramètre du contrôle qui change recontrôle les ordonnances concernées
  (``services.recontroler_apres_changement_de_parametre``). Le résultat est laissé sur
  l'instance (``_recontroles``) pour l'écran ; l'utilisateur, s'il est posé sur
  l'instance (``_utilisateur_modification``), est repris au journal.
- Après ``migrate`` (``post_migrate``) : les recontrôles notés par une migration de données
  (``ParametresOrdonnances.recontroles_a_faire``, décision D20) sont exécutés avec le code
  à jour, puis effacés.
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


def _patient_avant(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._ordonnances_ald_avant = None
    if raw or instance.pk is None:
        return
    if update_fields is not None and "ald" not in set(update_fields):
        return
    instance._ordonnances_ald_avant = (sender.objects.filter(pk=instance.pk)
                                       .values_list("ald", flat=True).first())


def _patient_enregistre(sender, instance, raw=False, created=False, **kwargs):
    """Décision D135 : l'ALD de la fiche a changé (édition en ligne comprise) ; les
    ordonnances du patient, ses actes en attente et les courriers en préparation suivent."""
    avant = getattr(instance, "_ordonnances_ald_avant", None)
    instance._ordonnances_ald_avant = None
    if raw or created or avant is None or avant == instance.ald:
        return
    from . import ald_fiche

    ald_fiche.fiche_modifiee(instance)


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


def executer_recontroles_en_attente() -> list:
    """Recontrôles notés par une migration de données (``recontroles_a_faire``) :
    exécutés une fois, avec le code à jour, puis effacés. Idempotent."""
    from django.db import DatabaseError

    from . import services
    from .models import ParametresOrdonnances

    try:
        parametres = ParametresOrdonnances.objects.filter(pk=ParametresOrdonnances.PK_UNIQUE).first()
    except DatabaseError:
        return []
    if parametres is None or not parametres.recontroles_a_faire:
        return []
    resultats = []
    for champ, ancienne, nouvelle in list(parametres.recontroles_a_faire):
        if bool(getattr(parametres, champ)) != bool(nouvelle):
            continue  # changé de nouveau entre-temps : rien à refaire
        resultats.append(services.recontroler_apres_changement_de_parametre(
            champ, bool(ancienne), bool(nouvelle)))
    ParametresOrdonnances.objects.filter(pk=parametres.pk).update(recontroles_a_faire=[])
    return resultats


def _apres_migration(sender, **kwargs):
    executer_recontroles_en_attente()


def brancher() -> None:
    from django.apps import apps as registre_apps
    from django.db.models.signals import post_migrate

    from apps.actes.models import Acte
    from apps.referentiels.models import Contact, Patient

    from .models import ParametresOrdonnances

    post_migrate.connect(_apres_migration, sender=registre_apps.get_app_config("ordonnances"),
                         dispatch_uid=_UID + "apres_migration")

    post_save.connect(_acte_enregistre, sender=Acte, dispatch_uid=_UID + "acte")
    post_save.connect(_contact_enregistre, sender=Contact, dispatch_uid=_UID + "contact")
    pre_save.connect(_patient_avant, sender=Patient, dispatch_uid=_UID + "patient_avant")
    post_save.connect(_patient_enregistre, sender=Patient, dispatch_uid=_UID + "patient_ald")
    pre_save.connect(_parametres_avant, sender=ParametresOrdonnances,
                     dispatch_uid=_UID + "parametres_avant")
    post_save.connect(_parametres_enregistres, sender=ParametresOrdonnances,
                      dispatch_uid=_UID + "parametres")
