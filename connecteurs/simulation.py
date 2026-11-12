"""Connecteurs de simulation (brief §9) : rien ne quitte le poste.

Chaque envoi simulé laisse une trace dans une boîte d'envoi locale,
`<dossier>/simulation/boite_envoi/` :
- e-mail, Apicrypt, MSSanté : un fichier `.eml` valide, pièces jointes comprises ;
- courrier : un `.json` (adresse, options) et une copie du PDF ;
- SMS : un `.json`.

Les identifiants rendus sont `SIMU-<SERVICE>-<numéro à 6 chiffres>`.
# DÉCISION PROVISOIRE : numéro séquentiel dans la boîte d'envoi (déterministe pour un
# même état de la boîte, unique dans la boîte), plutôt qu'une empreinte du contenu, qui
# donnerait le même identifiant à deux envois identiques.

`hors_ligne = True` simule une panne réseau (ErreurReseau), `refuser = True` un refus
définitif du service (ErreurConnecteur). Aucun import de Django ici.
"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import tempfile
from dataclasses import asdict
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid
from pathlib import Path

from .base import (
    CourrierSortant,
    ErreurConnecteur,
    ErreurReseau,
    MessageSortant,
    ResultatEnvoi,
    SmsSortant,
)

SOUS_DOSSIER = Path("simulation") / "boite_envoi"
DOMAINE_SIMULATION = "simulation.invalid"


def boite_envoi(dossier: Path) -> Path:
    return Path(dossier) / SOUS_DOSSIER


def _ecrire_atomiquement(destination: Path, contenu: bytes) -> None:
    fd, temporaire = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".partiel"
    )
    try:
        with os.fdopen(fd, "wb") as sortie:
            sortie.write(contenu)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def _copier_atomiquement(source: Path, destination: Path) -> None:
    fd, temporaire = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".partiel"
    )
    try:
        with os.fdopen(fd, "wb") as sortie, open(source, "rb") as entree:
            shutil.copyfileobj(entree, sortie)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


class _BoiteSimulee:
    """Base commune : boîte d'envoi, numérotation, pannes simulées, mémoire des envois."""

    simule = True
    service = "SIMU"
    extension = ".json"

    def __init__(self, dossier: Path):
        self.dossier = boite_envoi(dossier)
        self.hors_ligne = False
        self.refuser = False
        self.envoyes: list = []
        self.resultats: list[ResultatEnvoi] = []

    def _controler_pannes(self) -> None:
        if self.hors_ligne:
            raise ErreurReseau("Simulation : service injoignable.")
        if self.refuser:
            raise ErreurConnecteur("Simulation : envoi refusé par le service.")

    def _prefixe(self) -> str:
        return f"SIMU-{self.service}-"

    def _reserver(self) -> tuple[str, Path]:
        """Réserve le prochain identifiant libre (création exclusive du fichier)."""
        self.dossier.mkdir(parents=True, exist_ok=True)
        prefixe = self._prefixe()
        numeros = [
            int(f.stem[len(prefixe):])
            for f in self.dossier.glob(f"{prefixe}*{self.extension}")
            if f.stem[len(prefixe):].isdigit()
        ]
        numero = max(numeros, default=0) + 1
        while True:
            identifiant = f"{prefixe}{numero:06d}"
            chemin = self.dossier / f"{identifiant}{self.extension}"
            try:
                os.close(os.open(chemin, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except FileExistsError:
                numero += 1
                continue
            return identifiant, chemin

    def _memoriser(self, sortant, identifiant: str, detail: str) -> ResultatEnvoi:
        resultat = ResultatEnvoi(identifiant_externe=identifiant, simule=True, detail=detail)
        self.envoyes.append(sortant)
        self.resultats.append(resultat)
        return resultat


class MessagerieSimulee(_BoiteSimulee):
    """E-mail, Apicrypt et MSSanté : écrit un `.eml` au lieu d'envoyer."""

    service = "MSG"
    extension = ".eml"

    def __init__(self, dossier: Path, expediteur: str = f"cabinet@{DOMAINE_SIMULATION}"):
        super().__init__(dossier)
        self.expediteur = expediteur

    def envoyer(self, message: MessageSortant) -> ResultatEnvoi:
        self._controler_pannes()
        for _, chemin in message.pieces:
            if not Path(chemin).is_file():
                raise ErreurConnecteur("Simulation : pièce jointe introuvable.")
        identifiant, chemin = self._reserver()
        try:
            courriel = EmailMessage()
            courriel["From"] = self.expediteur
            courriel["To"] = message.adresse
            courriel["Subject"] = message.objet
            courriel["Date"] = formatdate(localtime=True)
            courriel["Message-ID"] = make_msgid(idstring=identifiant, domain=DOMAINE_SIMULATION)
            courriel["X-Ortho-Simulation"] = "oui"
            courriel["X-Ortho-Canal"] = message.canal
            courriel["X-Ortho-Identifiant"] = identifiant
            if message.reference:
                courriel["X-Ortho-Reference"] = message.reference
            courriel.set_content(message.corps or "")
            for nom, piece in message.pieces:
                type_mime, _ = mimetypes.guess_type(nom)
                principal, secondaire = (type_mime or "application/octet-stream").split("/", 1)
                courriel.add_attachment(
                    Path(piece).read_bytes(), maintype=principal, subtype=secondaire, filename=nom
                )
            _ecrire_atomiquement(chemin, courriel.as_bytes(policy=SMTP))
        except BaseException:
            chemin.unlink(missing_ok=True)
            raise
        return self._memoriser(message, identifiant, f"simulation:{message.canal}")


class CourrierSimule(_BoiteSimulee):
    """Courrier simple ou recommandé : écrit un `.json` et copie le PDF."""

    service = "COURRIER"

    def __init__(self, dossier: Path):
        super().__init__(dossier)
        # Statut renvoyé par `suivre`, modifiable par les tests (ex. « avis_recu »).
        self.statuts: dict[str, str] = {}

    def envoyer(self, courrier: CourrierSortant) -> ResultatEnvoi:
        self._controler_pannes()
        if not Path(courrier.pdf).is_file():
            raise ErreurConnecteur("Simulation : PDF du courrier introuvable.")
        identifiant, chemin = self._reserver()
        copie = self.dossier / f"{identifiant}.pdf"
        try:
            _copier_atomiquement(Path(courrier.pdf), copie)
            trace = {
                "identifiant": identifiant,
                "simulation": True,
                "adresse": asdict(courrier.adresse),
                "recommande": courrier.recommande,
                "avis_de_reception": courrier.avis_de_reception,
                "pdf": copie.name,
                "reference": courrier.reference,
            }
            _ecrire_atomiquement(
                chemin, json.dumps(trace, ensure_ascii=False, indent=2).encode("utf-8")
            )
        except BaseException:
            copie.unlink(missing_ok=True)
            chemin.unlink(missing_ok=True)
            raise
        self.statuts.setdefault(identifiant, "depose")
        type_ = "recommande_ar" if courrier.avis_de_reception else (
            "recommande" if courrier.recommande else "simple")
        return self._memoriser(courrier, identifiant, f"simulation:courrier_{type_}")

    def suivre(self, identifiant_externe: str) -> str:
        if self.hors_ligne:
            raise ErreurReseau("Simulation : service injoignable.")
        if identifiant_externe in self.statuts:
            return self.statuts[identifiant_externe]
        if (self.dossier / f"{identifiant_externe}.json").is_file():
            return "depose"
        raise ErreurConnecteur("Simulation : courrier inconnu.")


class SmsSimule(_BoiteSimulee):
    """SMS : écrit un `.json`."""

    service = "SMS"

    def envoyer(self, sms: SmsSortant) -> ResultatEnvoi:
        self._controler_pannes()
        identifiant, chemin = self._reserver()
        trace = {
            "identifiant": identifiant,
            "simulation": True,
            "numero": sms.numero,
            "texte": sms.texte,
            "reference": sms.reference,
        }
        try:
            _ecrire_atomiquement(
                chemin, json.dumps(trace, ensure_ascii=False, indent=2).encode("utf-8")
            )
        except BaseException:
            chemin.unlink(missing_ok=True)
            raise
        return self._memoriser(sms, identifiant, "simulation:sms")
