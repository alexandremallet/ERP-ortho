"""Archivage automatique des patients terminés (décision D154).

Un patient s'archive tout seul quand TOUT est vrai :
- son dernier acte est un bilan, et chacun de ses bilans est envoyé ou téléchargé ;
- chaque acte réalisé est réglé : plus aucune somme attendue (payeur, établissement, CPAM) ;
- rien n'est en cours : visite demandée, ordonnance demandée au médecin, feuille de soins.

Archiver ne supprime rien et se défait d'un clic. Un patient désarchivé à la main le reste
jusqu'à son prochain acte. Si un paiement est annulé, l'archivage automatique se défait.
"""
import logging

from django.db import transaction
from django.db.models import F, Q

from apps.actes.models import Acte, Demande, Realisation, StatutDemande
from apps.referentiels.models import Patient
from apps.socle.journal import tracer

from .models import Creance, Facture, StatutCreance, StatutFeuilleSoins

logger = logging.getLogger("ortho.facturation")


def _regle(acte: Acte) -> bool:
    statuts = set(Creance.objects.filter(acte=acte).exclude(statut=StatutCreance.ANNULEE)
                  .values_list("statut", flat=True))
    return statuts == {StatutCreance.SOLDEE}


def _remis(acte: Acte) -> bool:
    bilan = getattr(acte, "bilan", None)
    if bilan is None or bilan.est_brouillon:
        return False
    return bilan.statut == "envoye" or bilan.telecharge_le is not None


def est_termine(patient: Patient) -> bool:
    from apps.bilans.services import est_acte_de_bilan
    from apps.ordonnances.models import PointDemande

    actes = list(Acte.objects.filter(patient=patient, realisation=Realisation.REALISE)
                 .select_related("bilan").order_by("date", "pk"))
    if not actes or not est_acte_de_bilan(actes[-1]):
        return False
    if any(est_acte_de_bilan(a) and not _remis(a) for a in actes):
        return False
    if Demande.objects.filter(patient=patient, statut__in=(
            StatutDemande.A_PLANIFIER, StatutDemande.PLANIFIEE)).exists():
        return False
    if PointDemande.objects.filter(patient=patient, actif=True).exists():
        return False
    if Facture.objects.filter(patient=patient,
                              statut_feuille_soins=StatutFeuilleSoins.A_FAIRE).exists():
        return False
    return all(_regle(a) for a in actes)


def _candidats():
    """Patients actifs ayant un bilan ; un désarchivé à la main, seulement s'il a depuis un
    nouvel acte."""
    return Patient.objects.filter(archive_le__isnull=True, actes__bilan__isnull=False).filter(
        Q(desarchive_le__isnull=True) | Q(actes__cree_le__gt=F("desarchive_le"))).distinct()


def archiver_patients_termines() -> int:
    """Entretien périodique, idempotent. Rend le nombre de patients archivés."""
    n = 0
    for patient in list(_candidats()):
        if est_termine(patient):
            with transaction.atomic():
                patient.archiver(automatique=True)
                tracer("archivage_automatique", patient)
            n += 1
    for patient in Patient.objects.filter(archive_le__isnull=False, archive_automatique=True):
        if not est_termine(patient):
            with transaction.atomic():
                patient.desarchiver(automatique=True)
                tracer("desarchivage_automatique", patient)
    if n:
        logger.info("archivage automatique patients=%s", n)
    return n
