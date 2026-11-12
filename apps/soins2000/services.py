"""Suivi de la saisie dans Soins 2000 (brief §6.10, §6.11 « fiche Soins 2000 à saisir »).

- ``synchroniser(acte)`` : appelé à chaque enregistrement d'un acte (et d'une créance
  CPAM), idempotent. Concerne les actes réalisés des circuits Assurance Maladie (C, D) et
  les actes en attente (E) dont la carte Vitale a été lue. Tant que la saisie n'est pas
  marquée faite, son statut se déduit de l'acte : « carte lue sans ordonnance » en E,
  « prêt à facturer » en C ou D. Elle passe « payée » quand la créance CPAM de l'acte est
  soldée.
- ``marquer_facture`` / ``marquer_rejete`` : gestes de l'utilisatrice, après sa saisie
  dans Soins 2000. L'application ne facture rien elle-même.
- ``ouvrir_dossier`` : ouvre l'Explorateur Windows sur l'image de l'ordonnance, sur le
  poste même (l'application tourne sur 127.0.0.1) ; rien ne sort du poste.

Journal d'audit et journaux techniques : identifiants seulement, jamais de nom de
patient, de motif saisi ni de note.
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.actes.models import Acte, CircuitFacturation, Realisation
from apps.documents.models import CheminHorsDocuments
from apps.facturation.models import Creance, Debiteur, StatutCreance
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache

from . import fiche
from .models import STATUTS_CALCULES, SaisieSoins2000, StatutSaisie

logger = logging.getLogger("ortho.soins2000")

MOTIF_OBLIGATOIRE = "Le motif du rejet est obligatoire."


class SaisieImpossible(ValidationError):
    """Le geste demandé ne correspond pas au statut de la saisie."""


class DossierInaccessible(Exception):
    """L'image de l'ordonnance ne peut pas être montrée dans l'Explorateur."""


# --- Tâches (aucun nom de patient) --------------------------------------------------------


def cle_tache_saisie(acte_id: int) -> str:
    return f"soins2000:acte:{acte_id}"


def cle_tache_rejet(acte_id: int) -> str:
    return f"soins2000:rejet:{acte_id}"


def _designation(acte: Acte) -> str:
    return f"acte n°{acte.pk} du {acte.date:%d/%m/%Y}"


def libelle_tache_saisie(acte: Acte) -> str:
    return f"Fiche Soins 2000 à saisir : {_designation(acte)}"


def libelle_tache_rejet(acte: Acte) -> str:
    return f"Rejet Soins 2000 à traiter : {_designation(acte)}"


def url_fiche(acte_id: int) -> str:
    return reverse("soins2000:fiche", args=[acte_id])


def _synchroniser_taches(saisie: SaisieSoins2000, utilisateur=None) -> None:
    acte = saisie.acte
    cle = cle_tache_saisie(acte.pk)
    if saisie.dans_la_liste and saisie.statut == StatutSaisie.PRET_A_FACTURER:
        # Une tâche close automatiquement (annulée) revient avec le besoin ; une tâche
        # close à la main comme faite ne revient pas.
        derniere = Tache.objects.filter(cle=cle).order_by("-cree_le", "-id").first()
        rouvrir = derniere is not None and derniere.statut == Tache.Statut.ANNULEE
        taches.ouvrir(Tache.Type.SOINS2000, libelle_tache_saisie(acte), cle=cle, objet=acte,
                      url_cible=url_fiche(acte.pk), rouvrir=rouvrir, utilisateur=utilisateur)
    elif saisie.marquee:
        taches.clore(cle, statut=Tache.Statut.FAITE, utilisateur=utilisateur)
    else:
        taches.clore(cle, statut=Tache.Statut.ANNULEE, utilisateur=utilisateur)
    if saisie.statut != StatutSaisie.REJETE:
        taches.clore(cle_tache_rejet(acte.pk), statut=Tache.Statut.FAITE, utilisateur=utilisateur)


# --- Statut ---------------------------------------------------------------------------


def concerne(acte: Acte) -> bool:
    """Acte à passer dans Soins 2000 (brief §6.10)."""
    if acte.realisation != Realisation.REALISE:
        return False
    if acte.circuit in fiche.CIRCUITS_ASSURANCE_MALADIE:
        return True
    return acte.circuit == CircuitFacturation.E and bool(acte.carte_vitale)


def statut_calcule(acte: Acte) -> str:
    """Statut déduit de l'acte, tant que la saisie n'est pas marquée faite.

    # DÉCISION PROVISOIRE : un acte en E pour une ALD à préciser (ordonnance conforme)
    # est aussi « carte lue sans ordonnance » : la saisie s'arrête après l'étape 3.
    """
    if acte.circuit in fiche.CIRCUITS_ASSURANCE_MALADIE:
        return StatutSaisie.PRET_A_FACTURER
    return StatutSaisie.CARTE_LUE_SANS_ORDONNANCE


def cpam_soldee(acte: Acte) -> bool:
    """Vrai si la créance CPAM de l'acte est soldée (et aucune autre n'est ouverte)."""
    statuts = set(
        Creance.objects.filter(acte_id=acte.pk, debiteur=Debiteur.CPAM)
        .exclude(statut=StatutCreance.ANNULEE).values_list("statut", flat=True)
    )
    return StatutCreance.SOLDEE in statuts and StatutCreance.OUVERTE not in statuts


def _changer_statut(saisie: SaisieSoins2000, statut: str, champs: set, utilisateur=None,
                    **detail) -> None:
    ancien = saisie.statut
    saisie.statut = statut
    champs.add("statut")
    tracer("soins2000_statut", saisie, utilisateur=utilisateur, acte=saisie.acte_id,
           de=ancien, vers=statut, **detail)


def synchroniser(acte: Acte, utilisateur=None) -> SaisieSoins2000 | None:
    """Met la saisie de l'acte en accord avec l'acte et sa créance CPAM. Idempotente.

    Rend la saisie (créée si l'acte est concerné), ou None si l'acte n'en a pas.
    """
    if acte is None or acte.pk is None:
        return None
    with transaction.atomic():
        acte = Acte.objects.filter(pk=acte.pk).first()
        if acte is None:
            return None
        dedans = concerne(acte)
        saisie = SaisieSoins2000.objects.select_for_update().filter(acte=acte).first()
        if saisie is None:
            if not dedans:
                return None
            saisie = SaisieSoins2000.objects.create(acte=acte, statut=statut_calcule(acte))
            tracer("soins2000_saisie_ouverte", saisie, utilisateur=utilisateur, acte=acte.pk,
                   statut=saisie.statut)
        champs: set[str] = set()
        if saisie.dans_la_liste != dedans:
            saisie.dans_la_liste = dedans
            champs.add("dans_la_liste")
            tracer("soins2000_liste", saisie, utilisateur=utilisateur, acte=acte.pk,
                   dans_la_liste=dedans)
        if dedans and saisie.statut in STATUTS_CALCULES:
            attendu = statut_calcule(acte)
            if saisie.statut != attendu:
                _changer_statut(saisie, attendu, champs, utilisateur)

        # Paiement (brief §6.10 « payé ») : la créance CPAM soldée vaut preuve.
        soldee = cpam_soldee(acte)
        if soldee and saisie.statut in (StatutSaisie.PRET_A_FACTURER, StatutSaisie.FACTURE,
                                        StatutSaisie.REJETE):
            saisie.paye_le = horloge.maintenant()
            champs.add("paye_le")
            _changer_statut(saisie, StatutSaisie.PAYE, champs, utilisateur)
        elif not soldee and saisie.statut == StatutSaisie.PAYE:
            # Paiement annulé : la saisie revient où elle en était.
            saisie.paye_le = None
            champs.add("paye_le")
            retour = StatutSaisie.FACTURE if saisie.facture_le else statut_calcule(acte)
            _changer_statut(saisie, retour, champs, utilisateur)

        if champs:
            saisie.save(update_fields=[*sorted(champs), "modifie_le"])
        saisie.acte = acte
        _synchroniser_taches(saisie, utilisateur)
    return saisie


def actualiser_paiements() -> int:
    """Repasse les saisies susceptibles de changer avec un paiement CPAM (idempotent).
    Rend le nombre de saisies dont le statut a changé."""
    changees = 0
    suivies = SaisieSoins2000.objects.filter(statut__in=(
        StatutSaisie.PRET_A_FACTURER, StatutSaisie.FACTURE, StatutSaisie.REJETE,
        StatutSaisie.PAYE,
    )).values_list("acte_id", "statut")
    for acte_id, statut in list(suivies):
        saisie = synchroniser(Acte(pk=acte_id))
        if saisie is not None and saisie.statut != statut:
            changees += 1
    return changees


# --- Gestes de l'utilisatrice --------------------------------------------------------------


def marquer_facture(saisie: SaisieSoins2000, utilisateur) -> SaisieSoins2000:
    """L'acte a été facturé dans Soins 2000 par l'utilisatrice (pas par l'application)."""
    with transaction.atomic():
        saisie = SaisieSoins2000.objects.select_for_update().select_related("acte").get(
            pk=saisie.pk)
        if saisie.statut in (StatutSaisie.FACTURE, StatutSaisie.PAYE):
            return saisie
        if saisie.statut not in (StatutSaisie.PRET_A_FACTURER, StatutSaisie.REJETE):
            raise SaisieImpossible(
                "L'acte n'est pas prêt à facturer : ordonnance ou ALD encore en attente.")
        champs = {"facture_le"}
        saisie.facture_le = horloge.maintenant()
        _changer_statut(saisie, StatutSaisie.FACTURE, champs, utilisateur)
        saisie.save(update_fields=[*sorted(champs), "modifie_le"])
        _synchroniser_taches(saisie, utilisateur)
    return synchroniser(saisie.acte, utilisateur)


def marquer_rejete(saisie: SaisieSoins2000, motif: str, utilisateur) -> SaisieSoins2000:
    """Soins 2000 ou l'Assurance Maladie a rejeté l'acte : motif obligatoire, tâche ouverte."""
    motif = (motif or "").strip()
    if not motif:
        raise ValidationError({"motif": MOTIF_OBLIGATOIRE})
    with transaction.atomic():
        saisie = SaisieSoins2000.objects.select_for_update().select_related("acte").get(
            pk=saisie.pk)
        if saisie.statut not in (StatutSaisie.PRET_A_FACTURER, StatutSaisie.FACTURE,
                                 StatutSaisie.REJETE):
            raise SaisieImpossible("Seul un acte prêt à facturer ou facturé peut être rejeté.")
        champs = {"rejete_le", "motif_rejet"}
        saisie.rejete_le = horloge.maintenant()
        saisie.motif_rejet = motif
        if saisie.statut != StatutSaisie.REJETE:
            _changer_statut(saisie, StatutSaisie.REJETE, champs, utilisateur)
        else:
            tracer("soins2000_rejet_complete", saisie, utilisateur=utilisateur,
                   acte=saisie.acte_id)
        saisie.save(update_fields=[*sorted(champs), "modifie_le"])
        acte = saisie.acte
        taches.ouvrir(Tache.Type.SOINS2000, libelle_tache_rejet(acte),
                      cle=cle_tache_rejet(acte.pk), objet=acte, url_cible=url_fiche(acte.pk),
                      rouvrir=True, utilisateur=utilisateur)
        _synchroniser_taches(saisie, utilisateur)
    return saisie


# --- Dossier de l'ordonnance ------------------------------------------------------------


def sur_windows() -> bool:
    return os.name == "nt"


def _lanceur_systeme(arguments: list[str]) -> None:
    """Lance l'Explorateur Windows, sans shell (arguments passés en liste)."""
    subprocess.Popen(arguments, shell=False, close_fds=True)  # noqa: S603


def chemin_image(acte: Acte) -> Path:
    """Chemin vérifié de l'image de l'ordonnance (export redressé, sinon scan d'origine).

    Lève ``DossierInaccessible`` si aucune image n'est rangée, si le fichier a disparu ou
    changé, ou si le chemin sort du dossier des documents.
    """
    image = fiche.image_ordonnance(acte)
    if image is None:
        raise DossierInaccessible("Aucune image d'ordonnance n'est rangée pour cet acte.")
    if image.chemin is None or not image.intacte:
        raise DossierInaccessible("Le fichier de l'ordonnance est introuvable ou a changé.")
    racine = Path(settings.DOCUMENTS_DIR).resolve()
    chemin = image.chemin.resolve()
    if not chemin.is_relative_to(racine) or chemin == racine:
        raise CheminHorsDocuments("Le chemin sort du dossier des documents.")
    return chemin


def ouvrir_dossier(acte: Acte, *, lanceur=None) -> bool:
    """Montre l'image de l'ordonnance dans l'Explorateur Windows (``explorer.exe /select``).

    Rend False hors Windows ou si le lancement échoue : la fiche affiche alors le chemin à
    copier. ``lanceur`` (liste d'arguments → None) est injectable pour les tests.
    """
    chemin = chemin_image(acte)
    if lanceur is None:
        if not sur_windows():
            return False
        lanceur = _lanceur_systeme
    try:
        lanceur(["explorer.exe", "/select,", str(chemin)])
    except OSError:
        logger.warning("soins2000 explorateur_echec acte=%s", acte.pk)
        return False
    logger.info("soins2000 dossier_ouvert acte=%s", acte.pk)
    return True
