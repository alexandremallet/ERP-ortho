"""Brouillon dans le logiciel de messagerie du poste (brief §9 « Messagerie » : « à
défaut, brouillon créé dans la messagerie »). Aucun import de Django ici.

Le message complet (pièces jointes comprises) est écrit en `.eml` avec l'en-tête
`X-Unsent: 1`, que les logiciels de messagerie de bureau ouvrent comme un message prêt
à envoyer, puis ouvert avec le logiciel par défaut du poste. Rien ne part tant que
l'utilisatrice n'a pas cliqué « Envoyer » dans sa messagerie : l'application garde
l'envoi « à envoyer depuis la messagerie » jusqu'à ce qu'elle note « Je l'ai envoyé »
(`apps.documents.envois.enregistrer_envoi_manuel`).

Le nom du fichier ne contient jamais de nom de patient : `envoi-<id>.eml`.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
import uuid
from collections.abc import Callable
from email.policy import SMTP
from pathlib import Path

from .base import ErreurConnecteur, MessageSortant, ResultatEnvoi
from .smtp import CANAL_EMAIL, REFUS_CANAL_SECURISE, construire_courriel

logger = logging.getLogger("ortho.messagerie")

DETAIL_BROUILLON = "brouillon"
DETAIL_BROUILLON_NON_OUVERT = "brouillon:non_ouvert"


def ouvrir_avec_le_logiciel_par_defaut(chemin: Path) -> None:
    """Ouvre le fichier avec l'application associée (Windows). Lève OSError sinon."""
    lancer = getattr(os, "startfile", None)
    if lancer is None:
        raise OSError("Ouverture automatique disponible sous Windows seulement.")
    lancer(str(chemin))


def _ecrire_atomiquement(destination: Path, contenu: bytes) -> None:
    fd, temporaire = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.",
                                      suffix=".partiel")
    try:
        with os.fdopen(fd, "wb") as sortie:
            sortie.write(contenu)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def nom_de_fichier(reference: str) -> str:
    propre = re.sub(r"[^A-Za-z0-9-]", "", reference or "")[:40]
    return f"{propre or 'brouillon-' + uuid.uuid4().hex[:12]}.eml"


class MessagerieBrouillon:
    """Crée un brouillon au lieu d'envoyer. `lanceur(chemin)` ouvre le fichier."""

    simule = False
    # L'ouverture d'une fenêtre ne se fait qu'à la demande de l'utilisatrice, jamais
    # depuis l'entretien périodique.
    interactif = True

    def __init__(self, dossier: Path, *, expediteur_adresse: str, expediteur_nom: str = "",
                 repondre_a: str = "", lanceur: Callable[[Path], None] | None = None):
        self.dossier = Path(dossier)
        self.expediteur_adresse = expediteur_adresse
        self.expediteur_nom = expediteur_nom
        self.repondre_a = repondre_a
        self._lanceur = lanceur

    def __repr__(self) -> str:
        return "MessagerieBrouillon()"

    def _lancer(self, chemin: Path) -> None:
        (self._lanceur or ouvrir_avec_le_logiciel_par_defaut)(chemin)

    def chemin(self, reference: str) -> Path:
        return self.dossier / nom_de_fichier(reference)

    def envoyer(self, message: MessageSortant) -> ResultatEnvoi:
        if message.canal != CANAL_EMAIL:
            raise ErreurConnecteur(REFUS_CANAL_SECURISE)
        try:
            courriel, message_id = construire_courriel(
                message, expediteur_adresse=self.expediteur_adresse,
                expediteur_nom=self.expediteur_nom, repondre_a=self.repondre_a)
        except ValueError as erreur:
            raise ErreurConnecteur(f"{erreur} Aucun brouillon n'a été créé.") from None
        courriel["X-Unsent"] = "1"
        self.dossier.mkdir(parents=True, exist_ok=True)
        chemin = self.chemin(message.reference)
        _ecrire_atomiquement(chemin, courriel.as_bytes(policy=SMTP))
        detail = DETAIL_BROUILLON if self.ouvrir(chemin) else DETAIL_BROUILLON_NON_OUVERT
        logger.info("messagerie brouillon reference=%s issue=%s", chemin.stem, detail)
        return ResultatEnvoi(identifiant_externe=message_id, simule=False, detail=detail)

    def ouvrir(self, chemin: Path) -> bool:
        """Ouvre (ou rouvre) un brouillon existant ; rend False si l'ouverture échoue."""
        chemin = Path(chemin)
        if not chemin.is_file():
            return False
        try:
            self._lancer(chemin)
        except OSError as erreur:
            logger.warning("messagerie brouillon ouverture impossible (%s)",
                           type(erreur).__name__)
            return False
        return True
