"""Réduction des images avant de les montrer à l'assistant.

Le serveur de l'assistant compte environ 0,15 s par jeton d'entrée : une photo de
1100 × 1400 px (750 jetons) prend plus de 3 minutes, la même à 640 px de large (300
jetons) 1 à 1,5 minute, pour une lecture aussi juste. Les compétences qui lisent une
image appellent donc `reduire` dans leur `preparer` :

    from apps.assistant.images import reduire
    image = reduire(contenu, "image/jpeg")          # ImageIA, plus grand côté ≤ 800 px

Aucune bibliothèque nouvelle : la réduction passe par le navigateur Chrome (ou Edge)
sans interface déjà utilisé pour les PDF (apps/documents/navigateur.py), qui affiche
l'image à la taille voulue dans une page locale et en fait une capture PNG, dans un
dossier temporaire supprimé ensuite. Aucun accès réseau (mêmes garde-fous que les PDF).

Si le navigateur est introuvable ou échoue, l'image d'origine est rendue telle quelle
(jamais d'erreur) et le journal technique le dit, sans nom de fichier ni contenu.

Tests : `with reducteur_impose(lambda contenu, type_mime, cote_max: ImageIA(...)):`.
"""
from __future__ import annotations

import logging
import shutil
import struct
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from connecteurs.ia import ImageIA

logger = logging.getLogger("ortho.assistant.images")

COTE_MAX_DEFAUT = 800
DELAI_NAVIGATEUR_S = 60
_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

Reducteur = Callable[[bytes, str, int], ImageIA]
_reducteur_impose: Reducteur | None = None


@contextmanager
def reducteur_impose(fonction: Reducteur):
    """Remplace la réduction (tests) le temps du bloc `with`."""
    global _reducteur_impose
    precedent = _reducteur_impose
    _reducteur_impose = fonction
    try:
        yield fonction
    finally:
        _reducteur_impose = precedent


# --- Dimensions lues dans l'en-tête du fichier, sans bibliothèque -----------------------


def dimensions(contenu: bytes, type_mime: str) -> tuple[int, int] | None:
    """(largeur, hauteur) en pixels, ou None si l'en-tête est illisible."""
    try:
        if type_mime == "image/png":
            if contenu[:8] != b"\x89PNG\r\n\x1a\n" or contenu[12:16] != b"IHDR":
                return None
            return struct.unpack(">II", contenu[16:24])
        if type_mime == "image/jpeg":
            return _dimensions_jpeg(contenu)
        if type_mime == "image/webp":
            return _dimensions_webp(contenu)
    except (struct.error, IndexError):
        return None
    return None


def _dimensions_jpeg(contenu: bytes) -> tuple[int, int] | None:
    if contenu[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(contenu):
        if contenu[i] != 0xFF:
            i += 1
            continue
        marqueur = contenu[i + 1]
        if marqueur in (0xD8, 0x01) or 0xD0 <= marqueur <= 0xD7 or marqueur == 0xFF:
            i += 1 if marqueur == 0xFF else 2
            continue
        longueur = struct.unpack(">H", contenu[i + 2:i + 4])[0]
        if marqueur in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD,
                        0xCE, 0xCF):
            hauteur, largeur = struct.unpack(">HH", contenu[i + 5:i + 9])
            return largeur, hauteur
        i += 2 + longueur
    return None


def _dimensions_webp(contenu: bytes) -> tuple[int, int] | None:
    if contenu[:4] != b"RIFF" or contenu[8:12] != b"WEBP":
        return None
    morceau = contenu[12:16]
    if morceau == b"VP8 ":
        largeur, hauteur = struct.unpack("<HH", contenu[26:30])
        return largeur & 0x3FFF, hauteur & 0x3FFF
    if morceau == b"VP8L":
        b = contenu[21:25]
        largeur = 1 + (((b[1] & 0x3F) << 8) | b[0])
        hauteur = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
        return largeur, hauteur
    if morceau == b"VP8X":
        largeur = 1 + int.from_bytes(contenu[24:27], "little")
        hauteur = 1 + int.from_bytes(contenu[27:30], "little")
        return largeur, hauteur
    return None


def taille_cible(largeur: int, hauteur: int, cote_max: int) -> tuple[int, int]:
    """Taille réduite, proportions gardées, plus grand côté ≤ cote_max (jamais agrandie)."""
    plus_grand = max(largeur, hauteur)
    if plus_grand <= cote_max:
        return largeur, hauteur
    rapport = cote_max / plus_grand
    return max(1, round(largeur * rapport)), max(1, round(hauteur * rapport))


# --- Navigateur sans interface -------------------------------------------------------------------


def _lancer(arguments: list[str], delai_s: float) -> None:
    resultat = subprocess.run(arguments, capture_output=True, timeout=delai_s,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if resultat.returncode != 0:
        raise OSError(f"code de sortie {resultat.returncode}")


def arguments_capture(navigateur: Path, page: Path, sortie: Path, profil: Path,
                      largeur: int, hauteur: int) -> list[str]:
    return [
        str(navigateur),
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        f"--window-size={largeur},{hauteur}",
        f"--screenshot={sortie}",
        f"--user-data-dir={profil}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        # Aucun flux sortant : ni résolution de noms, ni connexion directe.
        "--host-resolver-rules=MAP * ~NOTFOUND",
        "--proxy-server=127.0.0.1:9",
        "--proxy-bypass-list=<-loopback>",
        page.as_uri(),
    ]


def _supprimer_dossier(dossier: Path) -> None:
    # Le navigateur peut garder quelques instants des fichiers du profil ouverts.
    for _ in range(10):
        shutil.rmtree(dossier, ignore_errors=True)
        if not dossier.exists():
            return
        time.sleep(0.2)


def _page(nom_image: str, largeur: int, hauteur: int) -> str:
    # image-orientation: none → l'image est affichée telle qu'enregistrée (les
    # ordonnances sont déjà redressées par l'application), dimensions prévisibles.
    return ("<!doctype html><html><head><meta charset='utf-8'><style>"
            "html,body{margin:0;padding:0;background:#fff;overflow:hidden}"
            f"img{{display:block;width:{largeur}px;height:{hauteur}px;"
            "image-orientation:none}</style></head>"
            f"<body><img src='{nom_image}' alt=''></body></html>")


def reduire_par_navigateur(contenu: bytes, type_mime: str, cote_max: int, *,
                           navigateur: Path | None = None,
                           lanceur: Callable[[list[str], float], None] = _lancer) -> ImageIA:
    """Réduction par capture d'écran du navigateur ; lève une exception si elle échoue."""
    from apps.documents.navigateur import trouver_navigateur

    taille = dimensions(contenu, type_mime)
    if taille is None:
        raise ValueError("dimensions illisibles")
    largeur, hauteur = taille_cible(*taille, cote_max)
    navigateur = navigateur or trouver_navigateur()
    if navigateur is None:
        raise FileNotFoundError("navigateur introuvable")
    dossier = Path(tempfile.mkdtemp(prefix="ortho-image-"))
    try:
        nom_image = f"source.{_EXTENSIONS[type_mime]}"
        (dossier / nom_image).write_bytes(contenu)
        page = dossier / "page.html"
        page.write_text(_page(nom_image, largeur, hauteur), encoding="utf-8")
        sortie = dossier / "capture.png"
        lanceur(arguments_capture(navigateur, page, sortie, dossier / "profil", largeur,
                                  hauteur), DELAI_NAVIGATEUR_S)
        if not sortie.is_file():
            raise OSError("aucune capture produite")
        resultat = sortie.read_bytes()
    finally:
        _supprimer_dossier(dossier)
    taille_obtenue = dimensions(resultat, "image/png")
    if taille_obtenue is None:
        raise ValueError("capture illisible")
    if max(taille_obtenue) > cote_max:
        raise ValueError("capture trop grande")
    return ImageIA(resultat, "image/png")


def reduire(contenu: bytes, type_mime: str, cote_max: int = COTE_MAX_DEFAUT) -> ImageIA:
    """Image prête pour l'assistant : PNG dont le plus grand côté fait au plus `cote_max`
    pixels. Déjà assez petite, ou réduction impossible : l'image d'origine telle quelle."""
    if _reducteur_impose is not None:
        return _reducteur_impose(contenu, type_mime, cote_max)
    taille = dimensions(contenu, type_mime)
    if taille is not None and max(taille) <= cote_max:
        return ImageIA(contenu, type_mime)
    try:
        return reduire_par_navigateur(contenu, type_mime, cote_max)
    except subprocess.TimeoutExpired:
        motif = "delai_depasse"
    except Exception as erreur:  # jamais d'erreur pour l'appelant : l'original suffit
        motif = type(erreur).__name__
    # Ni nom de fichier ni contenu : seulement le motif et la taille en octets.
    logger.warning("assistant réduction d'image impossible (%s) : image d'origine gardée, "
                   "%d octets", motif, len(contenu))
    return ImageIA(contenu, type_mime)
