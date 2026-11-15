"""Sauvegarde quotidienne automatique (brief §10 « Sauvegarde quotidienne chiffrée »).

`sauvegarder_si_due` est appelée par l'entretien périodique (apps.socle.entretien) au
démarrage puis à intervalle régulier : elle ne fait quelque chose que si la sauvegarde
du jour reste à faire, qu'une destination est mémorisée ET présente (Google Drive
ouvert, ou support externe branché) et que le mot de passe est dans le gestionnaire
d'identifiants. Sinon elle
dit pourquoi, sans rien écrire. Elle ne lève jamais d'exception vers le planificateur
et ne crée jamais de dossier : un support absent n'est pas remplacé par le disque interne.

`sauvegarder_maintenant` sert au bouton « Sauvegarder maintenant » : mêmes contrôles,
sauf celui de l'échéance.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from django.utils import timezone

from apps.socle import horloge
from apps.socle.journal import tracer

from . import service
from .coffre import NOM_PHRASE_SAUVEGARDE, Coffre, ErreurCoffre, coffre_par_defaut
from .management.commands.sauvegarder import chemins, journaux_de

logger = logging.getLogger("ortho.sauvegarde")

FAITE = "faite"
PAS_DUE = "pas_due"
SANS_DESTINATION = "sans_destination"
DESTINATION_ABSENTE = "destination_absente"
SANS_PHRASE = "sans_phrase"
ECHEC = "echec"

MESSAGES = {
    FAITE: "Sauvegarde réussie et relue.",
    PAS_DUE: "La sauvegarde du jour est déjà faite.",
    SANS_DESTINATION: "Aucun dossier de destination n'est choisi.",
    DESTINATION_ABSENTE: "Le dossier de destination est introuvable : Google Drive est-il "
                         "ouvert, ou la clé (le disque) est-elle branchée ?",
    SANS_PHRASE: "Le mot de passe de la sauvegarde n'est pas défini dans le gestionnaire "
                 "d'identifiants.",
    ECHEC: "La sauvegarde a échoué (voir le journal technique).",
}

# Le planificateur et le bouton « Sauvegarder maintenant » ne travaillent jamais ensemble.
_verrou = threading.Lock()


@dataclass(frozen=True)
class ResultatAuto:
    motif: str
    fichier: Path | None = None

    @property
    def faite(self) -> bool:
        return self.motif == FAITE

    @property
    def message(self) -> str:
        return MESSAGES[self.motif]


def _maintenant(maintenant: datetime | None) -> datetime:
    instant = maintenant or horloge.maintenant()
    return timezone.localtime(instant) if timezone.is_aware(instant) else instant


def _lire_phrase(coffre: Coffre) -> str | None:
    try:
        return coffre.lire(NOM_PHRASE_SAUVEGARDE)
    except ErreurCoffre as erreur:
        logger.warning("sauvegarde coffre indisponible (%s)", type(erreur).__name__)
        return None


def _executer(maintenant: datetime, coffre: Coffre, *, forcer: bool, utilisateur) -> ResultatAuto:
    base, documents, dossier_donnees = chemins()
    etat = service.lire_etat(dossier_donnees)
    if not forcer and not service.sauvegarde_due(etat.derniere_reussie, maintenant):
        return ResultatAuto(PAS_DUE)
    if etat.destination is None:
        return ResultatAuto(SANS_DESTINATION)
    if not etat.destination.is_dir():  # jamais de mkdir : le support est peut-être débranché
        return ResultatAuto(DESTINATION_ABSENTE)
    phrase = _lire_phrase(coffre)
    if not phrase:
        return ResultatAuto(SANS_PHRASE)
    try:
        fichier = service.sauvegarder(base=base, documents=documents,
                                      destination=etat.destination, phrase=phrase,
                                      maintenant=maintenant,
                                      journaux=journaux_de(dossier_donnees))
    except Exception as erreur:
        # Ni message ni chemin : seulement le type d'erreur (brief §10).
        logger.error("sauvegarde en échec (%s)", type(erreur).__name__)
        tracer("sauvegarde_echec", utilisateur=utilisateur, erreur=type(erreur).__name__,
               automatique=not forcer)
        return ResultatAuto(ECHEC)
    service.ecrire_etat(dossier_donnees, service.EtatSauvegarde(
        derniere_reussie=maintenant, destination=etat.destination, dernier_fichier=fichier.name))
    tracer("sauvegarde", utilisateur=utilisateur, fichier=fichier.name,
           taille=fichier.stat().st_size, automatique=not forcer)
    return ResultatAuto(FAITE, fichier)


def _protege(maintenant, coffre, *, forcer: bool, utilisateur=None) -> ResultatAuto:
    try:
        with _verrou:
            return _executer(_maintenant(maintenant), coffre or coffre_par_defaut(),
                             forcer=forcer, utilisateur=utilisateur)
    except Exception as erreur:  # jamais d'exception vers le planificateur ni l'écran
        logger.error("sauvegarde automatique en échec (%s)", type(erreur).__name__)
        try:
            tracer("sauvegarde_echec", utilisateur=utilisateur, erreur=type(erreur).__name__,
                   automatique=not forcer)
        except Exception:
            pass
        return ResultatAuto(ECHEC)


def sauvegarder_si_due(maintenant: datetime | None = None, *, coffre: Coffre | None = None
                       ) -> ResultatAuto:
    """Lance la sauvegarde du jour si elle est due et possible ; sinon dit pourquoi."""
    return _protege(maintenant, coffre, forcer=False)


# Longue (copie de la base et des documents) : hors transaction, pour ne pas bloquer
# les écritures de l'interface pendant la copie (voir apps.socle.entretien).
sauvegarder_si_due.entretien_sans_transaction = True


def sauvegarder_maintenant(*, coffre: Coffre | None = None, utilisateur=None,
                           maintenant: datetime | None = None) -> ResultatAuto:
    """Bouton « Sauvegarder maintenant » : même si celle du jour est déjà faite."""
    return _protege(maintenant, coffre, forcer=True, utilisateur=utilisateur)
