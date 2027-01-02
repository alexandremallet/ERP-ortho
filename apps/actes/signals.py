"""Signaux des actes (branchés dans ``ActesConfig.ready``).

- ``Ordonnance`` créée : rattachée d'office à la demande de bilan ouverte du même patient
  qui n'a pas encore d'ordonnance (décision D24, ``demandes.rattacher_ordonnance_d_office``).
- ``Patient`` dont l'ALD change, ``Lieu`` dont le mode de facturation ou la distance change (édition en
  ligne des fiches, notamment) : le circuit des actes non figés concernés peut changer,
  leurs visites sont recalculées — un acte qui sort de l'attente reçoit alors le
  déplacement de sa visite (décision D10). Une erreur de calcul n'empêche jamais
  l'enregistrement de la fiche : elle est journalisée (identifiants seulement).
"""
import logging

from django.db.models.signals import post_save, pre_save

logger = logging.getLogger("ortho.actes")

_UID = "actes."


def _ordonnance_enregistree(sender, instance, created=False, raw=False, **kwargs):
    if raw or not created:
        return
    from .demandes import rattacher_ordonnance_d_office

    rattacher_ordonnance_d_office(instance)


def _km_avant(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._actes_km_avant = ()
    if raw or instance.pk is None or (update_fields is not None
                                      and "km_aller_retour" not in update_fields):
        return
    instance._actes_km_avant = tuple(sender.objects.filter(pk=instance.pk).values_list(
        "km_aller_retour", flat=True))


def _memoriser(champ: str):
    def avant(sender, instance, raw=False, update_fields=None, **kwargs):
        instance._actes_avant = None
        if raw or instance.pk is None:
            return
        if update_fields is not None and champ not in update_fields:
            return
        instance._actes_avant = sender.objects.filter(pk=instance.pk).values_list(
            champ, flat=True).first()
    return avant


def _recalculer(visites) -> None:
    from django.core.exceptions import ValidationError

    from regles.circuits import FaitsIncoherents
    from regles.tarifs import AucuneGrilleEnVigueur

    from .services import recalculer_visite

    for visite in visites:
        try:
            recalculer_visite(visite)
        except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError, ValidationError) as erreur:
            logger.warning("recalcul_impossible visite=%s erreur=%s", visite.pk,
                           type(erreur).__name__)


def _visites_a_revoir(**filtre):
    from .models import Acte, Visite

    ids = (Acte.objects.filter(fige_le__isnull=True, **filtre)
           .values_list("visite_id", flat=True).distinct())
    return Visite.objects.filter(pk__in=list(ids)).order_by("date", "pk")


def _patient_enregistre(sender, instance, raw=False, created=False, **kwargs):
    avant = getattr(instance, "_actes_avant", None)
    instance._actes_avant = None
    if raw or created or avant is None or avant == instance.ald:
        return
    _recalculer(_visites_a_revoir(patient_id=instance.pk))


def _lieu_enregistre(sender, instance, raw=False, created=False, **kwargs):
    avant = getattr(instance, "_actes_avant", None)
    instance._actes_avant = None
    # Distance corrigée (décision D158) : les actes pas encore facturés suivent.
    km_avant = getattr(instance, "_actes_km_avant", ())
    instance._actes_km_avant = ()
    km_change = bool(km_avant) and km_avant[0] != instance.km_aller_retour
    mode_change = avant is not None and avant != instance.mode_facturation
    if raw or created or not (km_change or mode_change):
        return
    _recalculer(_visites_a_revoir(visite__lieu_id=instance.pk))


def brancher() -> None:
    from apps.ordonnances.models import Ordonnance
    from apps.referentiels.models import Lieu, Patient

    post_save.connect(_ordonnance_enregistree, sender=Ordonnance,
                      dispatch_uid=_UID + "ordonnance_demande")
    pre_save.connect(_memoriser("ald"), sender=Patient, dispatch_uid=_UID + "patient_avant",
                     weak=False)
    post_save.connect(_patient_enregistre, sender=Patient, dispatch_uid=_UID + "patient")
    pre_save.connect(_memoriser("mode_facturation"), sender=Lieu,
                     dispatch_uid=_UID + "lieu_avant", weak=False)
    pre_save.connect(_km_avant, sender=Lieu, dispatch_uid=_UID + "lieu_km_avant")
    post_save.connect(_lieu_enregistre, sender=Lieu, dispatch_uid=_UID + "lieu")
