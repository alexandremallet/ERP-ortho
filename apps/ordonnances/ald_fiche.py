"""Décision D135 (23/11/2026) : ALD — un choix fait à la main synchronise l'ordonnance et la
fiche du patient (question 31 : « quand je coche ALD ou que ce soit cela synchronise
tout »). Complète la décision D80 (ordonnance sans mention ALD : la fiche décide ; sans
information nulle part, l'utilisateur choisit ALD, Hors ALD ou Inconnu).

Ordonnance → fiche : ``apres_choix_zone``, appelé là où l'utilisateur fixe lui-même la zone
ALD d'une ordonnance — la case « Zone ALD » de la liste de contrôle (``views.case``) et la
validation d'une proposition de l'assistant (``ia.accepter`` : fenêtre « ALD / Hors ALD /
Inconnu », zone lue sur le papier, zone reprise de la fiche). Une proposition que
l'utilisateur n'a pas validée ne synchronise rien.

- fiche « ALD inconnue » : la fiche reçoit la valeur choisie (oui ou non), dans la même
  transaction, puis tout ce qui en dépend est recalculé (``recalculer_patient``) ;
- fiche qui dit le contraire : rien n'est écrasé en silence. L'écran de l'ordonnance
  demande « Mettre la fiche à jour ? » (``etat`` rend ``A_CONFIRMER``) : « Oui »
  (``mettre_fiche_a_jour``) synchronise ; « Non » (``garder_la_fiche``) garde le
  désaccord, la question ALD part au médecin comme avant ;
- « Inconnu » : rien ne change (``ia`` n'appelle pas ce module) ;
- établissement qui paie lui-même ses soins (D102) : l'ALD n'y change rien, rien n'est
  écrit.

Fiche → ordonnances : ``recalculer_patient``, appelé aussi par le signal ``post_save`` du
patient (édition en ligne de la fiche) : les zones qui ne viennent pas du papier
(``Ordonnance.zone_ald_suit_fiche``) prennent la valeur de la fiche, les ordonnances
contrôlées dont le verdict ne correspond plus sont recontrôlées (le circuit des actes en
attente suit), et la question ALD disparaît des courriers au médecin en préparation (un
envoi déjà prêt est refait, rien n'était parti). Un courrier déjà envoyé ne change pas.

La date de l'ALD (``ald_date``) n'est jamais inventée. Journal : codes et identifiants
seulement, jamais la valeur de l'ALD ni le nom du patient.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.referentiels.models import ALD, Patient
from apps.socle.journal import tracer
from apps.socle.models import Journal

from .models import Ordonnance, Verdict, ZoneALD

logger = logging.getLogger("ortho.ordonnances")

DECISION = "D135"
# Même code que la réponse du médecin (``demandes.repondre_ald``), source différente.
ACTION_FICHE = "patient_ald_renseignee"
SOURCE_CHOIX = "choix_zone_ordonnance"
ACTION_SYNCHRO = "ordonnance_ald_fiche_mise_a_jour"
ACTION_DESACCORD = "ordonnance_ald_desaccord_garde"
SOURCE_FICHE = "fiche_patient"

# États affichés sur l'écran de l'ordonnance.
AUCUN = ""
MISE_A_JOUR = "mise_a_jour"
A_CONFIRMER = "a_confirmer"

_LIBELLES_ZONE = {ZoneALD.ALD: "Partie ALD", ZoneALD.HORS_ALD: "Hors ALD"}

# Vrai pendant qu'un service enregistre la fiche et recalcule lui-même : le signal du
# patient ne recalcule pas une seconde fois.
_RECALCUL_GERE: ContextVar[bool] = ContextVar("ordonnances_ald_recalcul_gere", default=False)


@contextmanager
def recalcul_gere():
    """L'appelant recalcule lui-même après avoir enregistré la fiche du patient."""
    jeton = _RECALCUL_GERE.set(True)
    try:
        yield
    finally:
        _RECALCUL_GERE.reset(jeton)


def ald_de_zone(zone) -> str | None:
    """Zone de l'ordonnance → ALD de la fiche (« Partie ALD » → oui, « Hors ALD » → non)."""
    if zone == ZoneALD.ALD:
        return ALD.OUI
    if zone == ZoneALD.HORS_ALD:
        return ALD.NON
    return None


def zone_de_ald(ald) -> str | None:
    """ALD de la fiche → zone ; None si la fiche dit « inconnue »."""
    if ald == ALD.OUI:
        return ZoneALD.ALD
    if ald == ALD.NON:
        return ZoneALD.HORS_ALD
    return None


def message_mise_a_jour(reference: str, ald: str) -> str:
    return f"La fiche de {reference} est mise à jour : ALD {ald}."


@dataclass(frozen=True)
class EtatFiche:
    """Ce que l'écran de l'ordonnance montre sur l'accord entre sa zone et la fiche."""

    mode: str = AUCUN
    reference: str = ""
    ald_fiche: str = ""        # ce que dit la fiche : « oui », « non »
    ald_ordonnance: str = ""   # ce que dit l'ordonnance : « oui », « non »
    libelle_zone: str = ""     # « Partie ALD » ou « Hors ALD »

    @property
    def a_confirmer(self) -> bool:
        return self.mode == A_CONFIRMER

    @property
    def mise_a_jour(self) -> bool:
        return self.mode == MISE_A_JOUR

    @property
    def message(self) -> str:
        return message_mise_a_jour(self.reference, self.ald_ordonnance) if self.mise_a_jour else ""


@dataclass(frozen=True)
class Synchro:
    """Résultat d'une synchronisation : fiche écrite ou non, ordonnances recontrôlées."""

    etat: EtatFiche
    ecrite: bool = False
    message: str = ""
    recontrolees: tuple[int, ...] = ()


def _en_usage(ordonnance: Ordonnance) -> bool:
    """Ordonnance qui décide encore de quelque chose : ni remplacée par une ordonnance
    corrigée, ni seulement liée à des actes déjà facturés (figés)."""
    if ordonnance.remplacee_par.exists():
        return False
    actes = list(ordonnance.actes.all())
    return not actes or any(not acte.est_fige for acte in actes)


def _concernee(ordonnance: Ordonnance) -> bool:
    """Sa zone compte pour la fiche : renseignée, ALD exigée (D102), ordonnance en usage."""
    return (ald_de_zone(ordonnance.zone_ald) is not None and ordonnance.zone_ald_exigee
            and _en_usage(ordonnance))


def _charger(ordonnance: Ordonnance) -> Ordonnance:
    return Ordonnance.objects.select_related("patient__lieu_de_vie").get(pk=ordonnance.pk)


def _dernieres_entrees(ordonnance: Ordonnance) -> dict[str, int]:
    """Numéro de la dernière entrée du journal, par sorte : changement de la zone,
    fiche mise à jour, désaccord gardé (0 : aucune). L'ordre du journal fait foi."""
    from .services import ACTION_CASE

    dernieres = {"zone": 0, "synchro": 0, "desaccord": 0}
    entrees = (Journal.objects.filter(objet_type=Ordonnance._meta.label_lower,
                                      objet_id=ordonnance.pk,
                                      action__in=(ACTION_CASE, ACTION_SYNCHRO, ACTION_DESACCORD))
               .order_by("pk").values_list("pk", "action", "detail"))
    for pk, action, detail in entrees:
        if action == ACTION_CASE:
            if (detail or {}).get("champ") == "zone_ald":
                dernieres["zone"] = pk
        elif action == ACTION_SYNCHRO:
            dernieres["synchro"] = pk
        else:
            dernieres["desaccord"] = pk
    return dernieres


def etat(ordonnance: Ordonnance) -> EtatFiche:
    """Accord entre la zone ALD de l'ordonnance et la fiche du patient, pour l'écran :

    - ``MISE_A_JOUR`` : la fiche a été mise à jour d'après cette ordonnance, depuis son
      dernier changement de zone ;
    - ``A_CONFIRMER`` : la fiche dit le contraire et l'utilisateur n'a pas encore répondu
      « Non » depuis le dernier changement de zone ;
    - ``AUCUN`` sinon (fiche « inconnue » comprise : la question part au médecin).
    Lecture seule."""
    ordonnance = _charger(ordonnance)
    voulue = ald_de_zone(ordonnance.zone_ald)
    if not _concernee(ordonnance):
        return EtatFiche()
    patient = ordonnance.patient
    valeurs = {"reference": patient.reference, "ald_fiche": patient.ald,
               "ald_ordonnance": voulue, "libelle_zone": _LIBELLES_ZONE[ordonnance.zone_ald]}
    dernieres = _dernieres_entrees(ordonnance)
    if patient.ald == voulue:
        if dernieres["synchro"] > dernieres["zone"]:
            return EtatFiche(MISE_A_JOUR, **valeurs)
        return EtatFiche()
    if patient.ald not in (ALD.OUI, ALD.NON):
        return EtatFiche()
    if dernieres["desaccord"] > dernieres["zone"]:
        return EtatFiche()
    return EtatFiche(A_CONFIRMER, **valeurs)


def _ecrire(ordonnance: Ordonnance, voulue: str, utilisateur) -> Synchro:
    """Écrit l'ALD sur la fiche du patient, trace, puis recalcule tout ce qui en dépend,
    dans une seule transaction. ``ald_date`` n'est pas touchée."""
    with transaction.atomic():
        patient = Patient.objects.get(pk=ordonnance.patient_id)
        patient.ald = voulue
        with recalcul_gere():
            patient.save(update_fields=["ald", "modifie_le"])
        # Journal : ni la valeur ni le nom du patient.
        tracer(ACTION_FICHE, patient, utilisateur=utilisateur, source=SOURCE_CHOIX,
               ordonnance=ordonnance.pk, decision=DECISION)
        tracer(ACTION_SYNCHRO, ordonnance, utilisateur=utilisateur, patient=patient.pk,
               decision=DECISION)
        recontrolees = recalculer_patient(patient, utilisateur)
    logger.info("ald_fiche_synchronisee ordonnance=%s patient=%s recontrolees=%s",
                ordonnance.pk, patient.pk, len(recontrolees))
    return Synchro(etat(ordonnance), True, message_mise_a_jour(patient.reference, voulue),
                   tuple(recontrolees))


def apres_choix_zone(ordonnance: Ordonnance, utilisateur=None) -> Synchro:
    """La zone ALD de l'ordonnance vient d'être fixée par l'utilisateur (case cochée, ou
    proposition de l'assistant validée) : fiche « inconnue » → écrite aussitôt ; fiche
    contraire → rien d'écrit, confirmation demandée à l'écran ; fiche identique ou ALD non
    exigée → rien. Jamais appelé pour « Inconnu »."""
    ordonnance = _charger(ordonnance)
    if not _concernee(ordonnance):
        return Synchro(EtatFiche())
    voulue = ald_de_zone(ordonnance.zone_ald)
    if ordonnance.patient.ald == ALD.INCONNUE:
        return _ecrire(ordonnance, voulue, utilisateur)
    return Synchro(etat(ordonnance))


def mettre_fiche_a_jour(ordonnance: Ordonnance, utilisateur=None) -> Synchro:
    """« Oui, mettre à jour » : la fiche du patient prend la valeur de l'ordonnance, même
    si elle disait le contraire. Rien à faire si elle dit déjà la même chose."""
    ordonnance = _charger(ordonnance)
    if not _concernee(ordonnance):
        return Synchro(EtatFiche())
    voulue = ald_de_zone(ordonnance.zone_ald)
    if ordonnance.patient.ald == voulue:
        return Synchro(etat(ordonnance))
    return _ecrire(ordonnance, voulue, utilisateur)


def garder_la_fiche(ordonnance: Ordonnance, utilisateur=None) -> None:
    """« Non, poser la question au médecin » : la fiche n'est pas modifiée ; le désaccord
    reste, le contrôle pose la question ALD au médecin (comportement d'avant D135). La
    confirmation n'est plus proposée tant que la zone ne change pas."""
    tracer(ACTION_DESACCORD, ordonnance, utilisateur=utilisateur, decision=DECISION)


# --- Fiche → ordonnances --------------------------------------------------------------------


def zones_suivent_fiche(patient: Patient, utilisateur=None) -> list[int]:
    """Zones non imposées par le papier (``zone_ald_suit_fiche``) alignées sur la fiche du
    patient quand elle dit oui ou non. Le verdict ne change qu'au recontrôle. Rend les
    ordonnances modifiées."""
    from .services import ACTION_CASE

    zone = zone_de_ald(Patient.objects.filter(pk=patient.pk).values_list("ald", flat=True).get())
    if zone is None:
        return []
    modifiees = []
    for ordonnance in (Ordonnance.objects.filter(patient_id=patient.pk, zone_ald_suit_fiche=True)
                       .exclude(zone_ald=zone).order_by("pk")):
        if not _en_usage(ordonnance):
            continue
        ordonnance.zone_ald = zone
        ordonnance.save(update_fields=["zone_ald", "modifie_le"])
        tracer(ACTION_CASE, ordonnance, utilisateur=utilisateur, champ="zone_ald",
               source=SOURCE_FICHE, decision=DECISION)
        modifiees.append(ordonnance.pk)
    return modifiees


def recalculer_patient(patient: Patient, utilisateur=None) -> list[int]:
    """Après un changement de l'ALD sur la fiche du patient : zones qui suivent la fiche,
    recontrôle des ordonnances contrôlées dont le verdict enregistré ne correspond plus
    (``services.verdict_perime`` ; le circuit des actes en attente suit, un acte figé
    n'est jamais touché, une facture totale décidée n'est pas défaite), puis question ALD
    retirée des courriers en préparation (``demandes.questions_ald_reglees``). Rend les
    ordonnances recontrôlées. Une ordonnance qui ne se recontrôle pas est laissée telle
    quelle (journal technique)."""
    from . import demandes

    avant = demandes.points_en_preparation(patient)
    zones_suivent_fiche(patient, utilisateur)
    recontrolees = recontroler_perimees(patient, utilisateur)
    demandes.questions_ald_reglees(patient, avant, utilisateur)
    return recontrolees


def recontroler_perimees(patient: Patient, utilisateur=None, *, exclure=()) -> list[int]:
    """Recontrôle les ordonnances contrôlées du patient dont le verdict enregistré ne
    correspond plus aux faits (fiche du patient comprise). Rend celles recontrôlées."""
    from . import services

    recontrolees = []
    for ordonnance in (Ordonnance.objects.filter(patient_id=patient.pk)
                       .exclude(verdict=Verdict.A_CONTROLER).exclude(pk__in=list(exclure))
                       .order_by("pk")):
        if ordonnance.remplacee_par.exists() or not ordonnance.cases_renseignees:
            continue
        try:
            if not services.verdict_perime(ordonnance):
                continue
            with transaction.atomic():
                services.controler(ordonnance, utilisateur)
        except (services.ControleIncomplet, ValidationError, ValueError, LookupError) as erreur:
            logger.warning("ald_fiche recontrole ordonnance=%s echec=%s", ordonnance.pk,
                           type(erreur).__name__)
            continue
        recontrolees.append(ordonnance.pk)
    return recontrolees


def fiche_modifiee(patient: Patient) -> None:
    """Receveur du signal : l'ALD de la fiche a changé ailleurs (édition en ligne de la
    fiche, autre écran). Un échec n'empêche jamais l'enregistrement de la fiche."""
    if _RECALCUL_GERE.get():
        return
    try:
        with transaction.atomic():
            recalculer_patient(patient)
    except (ValidationError, ValueError, LookupError, OSError) as erreur:
        logger.warning("ald_fiche recalcul patient=%s echec=%s", patient.pk,
                       type(erreur).__name__)
