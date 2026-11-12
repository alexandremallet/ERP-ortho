"""Rangement des fichiers sous `settings.DOCUMENTS_DIR` (brief §11 « Fichiers »).

Arborescence lisible hors application :

    <Lieu>/<NOM Prénom>/<type>/<fichier>   document d'un patient
    <Lieu>/<type>/<fichier>                document d'un lieu sans patient (facture d'établissement)
    _cabinet/<type>/<fichier>              document sans lieu ni patient (relevé bancaire…)

Noms assainis pour Windows, copie atomique, jamais d'écrasement (suffixe -2, -3…),
empreinte SHA-256 et taille en base. Le journal technique ne cite que des identifiants :
le chemin contient le nom du patient.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path

from django.conf import settings
from django.db import transaction

from .models import CheminHorsDocuments, Document, TypeDocument, chemin_sous_documents
from .pdf import empreinte_fichier

logger = logging.getLogger("ortho.documents")

DOSSIER_CABINET = "_cabinet"

# DÉCISION PROVISOIRE : longueurs maximales choisies pour rester sous les 260 caractères
# du chemin Windows classique avec DOCUMENTS_DIR sous %LOCALAPPDATA%.
LONGUEUR_DOSSIER = 50
LONGUEUR_FICHIER = 80

_INTERDITS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_ESPACES = re.compile(r"\s+")
_EXTENSION = re.compile(r"^\.[A-Za-z0-9]{1,10}$")
NOMS_RESERVES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in "123456789¹²³"}
    | {f"LPT{i}" for i in "123456789¹²³"}
)


class DocumentAltere(Exception):
    """Le fichier d'un document a disparu ou ne correspond plus à son empreinte."""


def _nettoyer(texte: str) -> str:
    texte = unicodedata.normalize("NFC", str(texte or ""))
    texte = _INTERDITS.sub("_", texte)
    texte = _ESPACES.sub(" ", texte)
    return texte.strip(" .")


def _hors_reserve(base: str) -> str:
    """Préfixe « _ » un nom réservé de Windows (CON, NUL, COM1… même suivi d'une extension)."""
    racine = base.split(".", 1)[0].rstrip(" ").upper()
    return f"_{base}" if racine in NOMS_RESERVES else base


def assainir_segment(texte: str, *, longueur_max: int = LONGUEUR_DOSSIER, defaut: str = "sans_nom") -> str:
    """Nom de dossier valide sous Windows (caractères interdits, noms réservés, longueur,
    points et espaces finaux)."""
    nom = _nettoyer(texte)[:longueur_max].rstrip(" .")
    nom = _hors_reserve(nom or defaut)
    return nom[:longueur_max].rstrip(" .") or defaut


def assainir_nom_fichier(texte: str, *, longueur_max: int = LONGUEUR_FICHIER) -> str:
    """Nom de fichier valide sous Windows ; l'extension est conservée si elle est simple."""
    nom = _nettoyer(Path(str(texte or "").replace("\\", "/")).name)
    base, extension = os.path.splitext(nom)
    if not _EXTENSION.match(extension):
        base, extension = nom, ""
    extension = extension.lower()
    place = max(1, longueur_max - len(extension))
    base = _hors_reserve(base[:place].rstrip(" .") or "document")
    return base[:place].rstrip(" .") + extension


def dossier_relatif(*, type: str, patient=None, lieu=None) -> tuple[str, ...]:
    """Segments du dossier de rangement, déjà assainis."""
    if lieu is None and patient is not None:
        lieu = patient.lieu_de_vie
    if lieu is None:
        return (DOSSIER_CABINET, type)
    segments = [assainir_segment(lieu.nom_simple or lieu.nom_affichage, defaut=f"lieu_{lieu.pk}")]
    if patient is not None:
        segments.append(assainir_segment(patient.reference, defaut=f"patient_{patient.pk}"))
    segments.append(type)
    return tuple(segments)


def _reserver_destination(dossier: Path, nom: str) -> Path:
    """Crée de façon exclusive un fichier vide au premier nom libre : jamais d'écrasement."""
    base, extension = os.path.splitext(nom)
    racine = Path(settings.DOCUMENTS_DIR)
    rang = 1
    while True:
        suffixe = "" if rang == 1 else f"-{rang}"
        tronque = base[: LONGUEUR_FICHIER - len(extension) - len(suffixe)].rstrip(" .") or "document"
        candidat = dossier / f"{tronque}{suffixe}{extension}"
        relatif = candidat.relative_to(racine).as_posix()
        if not Document.objects.filter(chemin_relatif__iexact=relatif).exists():
            try:
                os.close(os.open(candidat, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return candidat
            except FileExistsError:
                pass
        rang += 1


def _copier(contenu: bytes | Path, destination: Path) -> None:
    """Copie atomique : fichier temporaire du même dossier, puis `os.replace`."""
    fd, temporaire = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".partiel"
    )
    try:
        with os.fdopen(fd, "wb") as sortie:
            if isinstance(contenu, (bytes, bytearray, memoryview)):
                sortie.write(contenu)
            else:
                with open(contenu, "rb") as entree:
                    shutil.copyfileobj(entree, sortie)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def ranger(contenu: bytes | Path, *, type: str, nom: str, patient=None, lieu=None) -> Document:
    """Range `contenu` (octets ou chemin d'un fichier) et renvoie le `Document` créé."""
    if type not in TypeDocument.values:
        raise ValueError(f"Type de document inconnu : {type}")
    if not isinstance(contenu, (bytes, bytearray, memoryview)):
        contenu = Path(contenu)
        if not contenu.is_file():
            raise FileNotFoundError("Fichier source introuvable.")
    for objet in (patient, lieu):
        if objet is not None and objet.pk is None:
            raise ValueError("Le patient et le lieu doivent être enregistrés.")
    if lieu is None and patient is not None:
        lieu = patient.lieu_de_vie

    racine = Path(settings.DOCUMENTS_DIR)
    segments = dossier_relatif(type=type, patient=patient, lieu=lieu)
    dossier = racine.joinpath(*segments)
    chemin_sous_documents("/".join((*segments, "x")))  # refuse toute sortie du dossier
    dossier.mkdir(parents=True, exist_ok=True)
    nom_fichier = assainir_nom_fichier(nom)

    destination = _reserver_destination(dossier, nom_fichier)
    try:
        if not destination.resolve().is_relative_to(racine.resolve()):
            raise CheminHorsDocuments("Le chemin sort du dossier des documents.")
        _copier(contenu, destination)
        with transaction.atomic():
            document = Document.objects.create(
                type=type,
                nom_fichier=destination.name,
                chemin_relatif=destination.relative_to(racine).as_posix(),
                empreinte=empreinte_fichier(destination),
                taille=destination.stat().st_size,
                patient=patient,
                lieu=lieu,
            )
    except BaseException:
        # Fichier jamais enregistré en base : on retire notre propre dépôt.
        destination.unlink(missing_ok=True)
        raise
    logger.info("document range id=%s type=%s taille=%s", document.pk, type, document.taille)
    return document


def ouvrir(document: Document) -> Path:
    """Chemin du fichier, après contrôle de sa présence et de son empreinte."""
    try:
        chemin = document.chemin_absolu
    except CheminHorsDocuments:
        logger.warning("document chemin_invalide id=%s", document.pk)
        raise DocumentAltere("Chemin du document invalide.") from None
    if not chemin.is_file():
        logger.warning("document absent id=%s", document.pk)
        raise DocumentAltere("Le fichier du document est introuvable.")
    if empreinte_fichier(chemin) != document.empreinte:
        logger.warning("document altere id=%s", document.pk)
        raise DocumentAltere("Le fichier du document ne correspond plus à son empreinte.")
    return chemin
