"""Outils communs des tests d'interface : attentes d'état observable, fichiers fictifs."""
from __future__ import annotations

import struct
import zlib
from contextlib import contextmanager


def champ_bloc(controle):
    """Bloc ``.champ`` qui contient un contrôle d'édition en ligne."""
    return controle.locator("xpath=ancestor::div[contains(concat(' ', @class, ' '), ' champ ')][1]")


@contextmanager
def attendre_edition(page):
    """Attend la réponse de la vue d'édition en ligne déclenchée dans le bloc ``with``,
    puis la fin du remplacement HTMX."""
    with page.expect_response(lambda r: "/edition/" in r.url
                              and r.request.method == "POST") as info:
        yield info
    attendre_htmx(page)


def attendre_htmx(page):
    """Plus aucune requête HTMX en cours ni remplacement en attente."""
    page.wait_for_function(
        "() => !document.querySelector('.htmx-request, .htmx-swapping, .htmx-settling')")


@contextmanager
def attendre_reponse(page, morceau: str, methode: str = "POST"):
    with page.expect_response(lambda r: morceau in r.url
                              and r.request.method == methode) as info:
        yield info
    attendre_htmx(page)


def png_fictif(largeur: int = 120, hauteur: int = 80, couleur=(200, 30, 30)) -> bytes:
    """PNG fictif généré par le test : moitié haute colorée, moitié basse blanche, pour
    distinguer l'orientation."""
    lignes = bytearray()
    for y in range(hauteur):
        lignes.append(0)
        pixel = bytes(couleur) if y < hauteur // 2 else b"\xff\xff\xff"
        lignes += pixel * largeur

    def bloc(type_, donnees):
        return (struct.pack(">I", len(donnees)) + type_ + donnees
                + struct.pack(">I", zlib.crc32(type_ + donnees) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(bytes(lignes)))
            + bloc(b"IEND", b""))


def deposer_fichier(page, selecteur_zone: str, nom: str, contenu: bytes, type_mime: str):
    """Glisser-déposer simulé d'un fichier sur une zone (DataTransfer réel du navigateur)."""
    page.evaluate(
        """([selecteur, nom, octets, type]) => {
            const zone = document.querySelector(selecteur);
            const fichier = new File([new Uint8Array(octets)], nom, {type});
            const dt = new DataTransfer();
            dt.items.add(fichier);
            for (const evenement of ["dragenter", "dragover", "drop"]) {
                zone.dispatchEvent(new DragEvent(evenement, {bubbles: true, cancelable: true,
                                                              dataTransfer: dt}));
            }
        }""",
        [selecteur_zone, nom, list(contenu), type_mime])
