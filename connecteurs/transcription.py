"""Transcription des messages vocaux reçus par e-mail (décision D75 du 15/11/2026).

« Ce message vocal est transmis en MP3 dans une pièce jointe e-mail. L'IA parcourt la boîte
mail, extrait ce vocal et le transcrit. » Aucun import de Django ici.

- ``ConnecteurTranscription.transcrire(contenu, nom) -> str`` : le texte dit dans le fichier
  audio ; lève ``ErreurTranscription`` (le message vocal attend alors qu'on l'écoute).
- ``TranscriptionSimulee`` : texte donné par le test ; sinon, pour la démonstration, le
  fichier ``<dossier simulé>/transcriptions/<empreinte SHA-256 du fichier audio>.txt``.
- ``TranscriptionIndisponible`` (hors simulation) : aucun moteur choisi. Essai fait le
  15/11/2026 : le modèle local de l'utilisateur refuse l'audio. Le choix du moteur
  (programme de transcription sur un ordinateur de la maison, ou service externe sous
  contrat) est une question posée à l'utilisateur. D'ici là, chaque message vocal crée une
  tâche « Écouter le message vocal » : on l'écoute dans la page et on tape ce qui est dit.

Journal technique : taille et issue seulement ; jamais le texte transcrit.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Protocol, runtime_checkable

from .boite_reception import SOUS_DOSSIER_TRANSCRIPTIONS, dossier_simule

logger = logging.getLogger("ortho.transcription")

LONGUEUR_TRANSCRIPTION_MAX = 8000


class ErreurTranscription(Exception):
    """La transcription n'a pas abouti (message simple, sans donnée)."""


class MoteurAbsent(ErreurTranscription):
    """Aucun moteur de transcription n'est branché."""


@runtime_checkable
class ConnecteurTranscription(Protocol):
    simule: bool

    def transcrire(self, contenu: bytes, nom: str) -> str:
        ...


def empreinte(contenu: bytes) -> str:
    return hashlib.sha256(contenu or b"").hexdigest()


def _nettoyer(texte: str) -> str:
    texte = (texte or "").replace("\r\n", "\n").strip()
    return texte[:LONGUEUR_TRANSCRIPTION_MAX]


class TranscriptionSimulee:
    """Transcription sans moteur. ``textes`` : {empreinte SHA-256: texte} ; ``texte`` :
    réponse unique ; sinon le fichier de démonstration. ``indisponible = True`` simule
    l'absence de moteur, ``echec = True`` une transcription ratée."""

    simule = True

    def __init__(self, dossier_donnees: Path | None = None, *, textes: dict | None = None,
                 texte: str | None = None):
        self.dossier = (dossier_simule(dossier_donnees) / SOUS_DOSSIER_TRANSCRIPTIONS
                        if dossier_donnees is not None else None)
        self.textes = dict(textes or {})
        self.texte = texte
        self.indisponible = False
        self.echec = False
        self.appels: list[tuple[str, int]] = []

    def transcrire(self, contenu: bytes, nom: str) -> str:
        cle = empreinte(contenu)
        self.appels.append((cle, len(contenu or b"")))
        if self.indisponible:
            raise MoteurAbsent("Simulation : aucun moteur de transcription.")
        if self.echec:
            raise ErreurTranscription("Simulation : le message vocal n'a pas pu être transcrit.")
        if cle in self.textes:
            return _nettoyer(self.textes[cle])
        if self.texte is not None:
            return _nettoyer(self.texte)
        if self.dossier is not None:
            fichier = self.dossier / f"{cle}.txt"
            if fichier.is_file():
                return _nettoyer(fichier.read_text(encoding="utf-8"))
        raise MoteurAbsent("Simulation : aucune transcription prévue pour ce fichier.")


class TranscriptionIndisponible:
    """Hors simulation, tant qu'aucun moteur n'est choisi : rien n'est transcrit."""

    simule = False

    def transcrire(self, contenu: bytes, nom: str) -> str:
        logger.info("transcription indisponible taille=%d", len(contenu or b""))
        raise MoteurAbsent("Aucun moteur de transcription n'est installé : écoutez le message "
                           "et tapez ce qui est dit.")


__all__ = ["ErreurTranscription", "MoteurAbsent", "ConnecteurTranscription",
           "TranscriptionSimulee", "TranscriptionIndisponible", "empreinte"]
