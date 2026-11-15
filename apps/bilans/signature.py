"""Image de la signature des comptes rendus (décision D86).

« Je veux pouvoir déposer l'image de la signature dans les paramètres du logiciel (elle
reste sur la Surface) : elle s'imprimera sur chaque compte rendu. »

- L'image est rangée dans le dossier des DONNÉES, sous l'arborescence des documents
  (``_cabinet/autre/``) : elle part dans la sauvegarde avec les autres documents, jamais
  dans le logiciel (ni dépôt, ni ``static/``). Chemin et empreinte en base (``Document``).
- PNG ou JPEG seulement, 2 Mo au plus, vérifiés par leur contenu (pas par le nom du
  fichier) ; dimensions lues dans l'en-tête de l'image.
- Remplacer ou retirer l'image ne supprime aucun fichier : l'ancien document reste archivé.
- Journal : identifiants seulement.
"""
from __future__ import annotations

import base64
import logging
import struct

from django.db import transaction

from apps.documents import stockage
from apps.documents.models import TypeDocument
from apps.socle.journal import tracer

from .models import ParametresBilans

logger = logging.getLogger("ortho.bilans")

# DÉCISION PROVISOIRE : 2 Mo au plus, 5000 pixels de côté au plus. Une signature
# photographiée ou scannée pèse bien moins ; la limite évite un PDF démesuré.
TAILLE_MAX = 2 * 1024 * 1024
COTE_MAX = 5000
NOM_FICHIER = "signature-comptes-rendus"

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
# Marqueurs JPEG « début d'image » qui portent les dimensions (SOF0 à SOF15, sauf DHT,
# JPG et DAC).
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class ImageInvalide(ValueError):
    """Message simple, affiché tel quel à l'utilisatrice."""


def _dimensions_png(contenu: bytes) -> tuple[int, int]:
    if len(contenu) < 24 or contenu[12:16] != b"IHDR":
        raise ImageInvalide("Ce fichier PNG est abîmé.")
    return struct.unpack(">II", contenu[16:24])


def _dimensions_jpeg(contenu: bytes) -> tuple[int, int]:
    i = 2
    while i + 4 <= len(contenu):
        if contenu[i] != 0xFF:
            i += 1
            continue
        marqueur = contenu[i + 1]
        if marqueur in (0xD8, 0x01) or 0xD0 <= marqueur <= 0xD7 or marqueur == 0xFF:
            i += 1 if marqueur == 0xFF else 2
            continue
        if marqueur == 0xD9:
            break
        longueur = struct.unpack(">H", contenu[i + 2:i + 4])[0]
        if marqueur in _SOF and i + 9 <= len(contenu):
            hauteur, largeur = struct.unpack(">HH", contenu[i + 5:i + 9])
            return largeur, hauteur
        if longueur < 2:
            break
        i += 2 + longueur
    raise ImageInvalide("Ce fichier JPEG est abîmé.")


def lire_image(contenu: bytes) -> tuple[str, str, int, int]:
    """(type MIME, extension, largeur, hauteur) d'une image PNG ou JPEG ; ImageInvalide
    sinon (contenu vérifié, quel que soit le nom du fichier)."""
    if not contenu:
        raise ImageInvalide("Le fichier est vide.")
    if len(contenu) > TAILLE_MAX:
        raise ImageInvalide(f"Image trop lourde : {TAILLE_MAX // (1024 * 1024)} Mo au plus.")
    if contenu.startswith(PNG):
        mime, extension = "image/png", ".png"
        largeur, hauteur = _dimensions_png(contenu)
    elif contenu.startswith(JPEG):
        mime, extension = "image/jpeg", ".jpg"
        largeur, hauteur = _dimensions_jpeg(contenu)
    else:
        raise ImageInvalide("Ce fichier n'est pas une image PNG ou JPEG.")
    if not (0 < largeur <= COTE_MAX and 0 < hauteur <= COTE_MAX):
        raise ImageInvalide(f"Dimensions de l'image refusées ({COTE_MAX} pixels de côté "
                            "au plus).")
    return mime, extension, largeur, hauteur


def deposer(contenu: bytes, utilisateur):
    """Range l'image et la retient pour les comptes rendus ; rend le Document créé."""
    mime, extension, largeur, hauteur = lire_image(contenu)
    document = None
    try:
        with transaction.atomic():
            parametres = ParametresBilans.objects.select_for_update().get(
                pk=ParametresBilans.charger().pk)
            document = stockage.ranger(contenu, type=TypeDocument.AUTRE,
                                       nom=NOM_FICHIER + extension)
            precedent = parametres.image_signature_id
            parametres.image_signature = document
            parametres.save(update_fields=["image_signature"])
            tracer("signature_deposee", parametres, utilisateur=utilisateur,
                   document=document.pk, precedent=precedent, largeur=largeur,
                   hauteur=hauteur)
    except BaseException:
        if document is not None:
            try:
                document.chemin_absolu.unlink(missing_ok=True)
            except (OSError, ValueError):
                logger.warning("bilans signature fichier_orphelin document=%s", document.pk)
        raise
    logger.info("bilans signature deposee document=%s", document.pk)
    return document


def retirer(utilisateur) -> None:
    """Plus d'image sur les comptes rendus (le fichier reste archivé)."""
    with transaction.atomic():
        parametres = ParametresBilans.charger()
        precedent = parametres.image_signature_id
        if precedent is None:
            return
        parametres.image_signature = None
        parametres.save(update_fields=["image_signature"])
        tracer("signature_retiree", parametres, utilisateur=utilisateur, document=precedent)


def image_en_donnees(parametres: ParametresBilans | None = None) -> str:
    """``data:`` de l'image retenue, pour l'intégrer au compte rendu (aucune ressource
    externe) ; chaîne vide sans image, ou si le fichier a disparu ou changé (empreinte)."""
    parametres = parametres or ParametresBilans.charger()
    document = parametres.image_signature
    if document is None:
        return ""
    try:
        contenu = stockage.ouvrir(document).read_bytes()
        mime = lire_image(contenu)[0]
    except (stockage.DocumentAltere, OSError, ImageInvalide):
        logger.warning("bilans signature illisible document=%s", document.pk)
        return ""
    return f"data:{mime};base64,{base64.b64encode(contenu).decode('ascii')}"
