"""Réduction des images avant l'assistant (apps/assistant/images.py)."""
import logging
import struct
import zlib
from pathlib import Path

import pytest

from apps.assistant import images
from apps.documents.navigateur import trouver_navigateur
from connecteurs.ia import ImageIA


def fabriquer_png(largeur: int, hauteur: int) -> bytes:
    """PNG fictif en niveaux de gris (dégradé), fabriqué sans bibliothèque."""
    def morceau(type_, donnees):
        return (struct.pack(">I", len(donnees)) + type_ + donnees
                + struct.pack(">I", zlib.crc32(type_ + donnees) & 0xFFFFFFFF))

    lignes = b"".join(b"\x00" + bytes((x * 255 // max(1, largeur - 1)) for x in range(largeur))
                      for _ in range(hauteur))
    return (b"\x89PNG\r\n\x1a\n"
            + morceau(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 0, 0, 0, 0))
            + morceau(b"IDAT", zlib.compress(lignes, 9)) + morceau(b"IEND", b""))


def faux_jpeg(largeur: int, hauteur: int) -> bytes:
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, hauteur, largeur, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


def faux_webp(largeur: int, hauteur: int) -> bytes:
    vp8x = b"VP8X" + struct.pack("<I", 10) + b"\x00\x00\x00\x00" \
        + (largeur - 1).to_bytes(3, "little") + (hauteur - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", 4 + len(vp8x)) + b"WEBP" + vp8x


def test_dimensions_lues_dans_l_en_tete():
    assert images.dimensions(fabriquer_png(30, 20), "image/png") == (30, 20)
    assert images.dimensions(faux_jpeg(1100, 1400), "image/jpeg") == (1100, 1400)
    assert images.dimensions(faux_webp(1600, 900), "image/webp") == (1600, 900)
    assert images.dimensions(b"pas une image", "image/png") is None
    assert images.dimensions(b"\xff\xd8\xff", "image/jpeg") is None


@pytest.mark.parametrize("taille,cote,attendu", [
    ((1100, 1400), 800, (629, 800)),
    ((1600, 900), 800, (800, 450)),
    ((640, 480), 800, (640, 480)),  # jamais agrandie
])
def test_taille_cible(taille, cote, attendu):
    assert images.taille_cible(*taille, cote) == attendu


def test_image_deja_petite_rendue_telle_quelle(monkeypatch):
    appels = []
    monkeypatch.setattr(images, "reduire_par_navigateur", lambda *a, **k: appels.append(1))
    contenu = fabriquer_png(40, 30)
    image = images.reduire(contenu, "image/png")
    assert image == ImageIA(contenu, "image/png") and appels == []


def test_reduction_par_faux_navigateur(tmp_path):
    vus = {}

    def lanceur(arguments, delai_s):
        vus["arguments"] = arguments
        taille = next(a for a in arguments if a.startswith("--window-size="))
        largeur, hauteur = map(int, taille.split("=", 1)[1].split(","))
        sortie = Path(next(a for a in arguments if a.startswith("--screenshot="))
                      .split("=", 1)[1])
        sortie.write_bytes(fabriquer_png(largeur, hauteur))
        vus["dossier"] = sortie.parent

    image = images.reduire_par_navigateur(faux_jpeg(1100, 1400), "image/jpeg", 800,
                                          navigateur=tmp_path / "chrome.exe", lanceur=lanceur)
    assert image.type_mime == "image/png"
    assert images.dimensions(image.contenu, "image/png") == (629, 800)
    arguments = vus["arguments"]
    assert "--headless=new" in arguments and "--window-size=629,800" in arguments
    assert "--host-resolver-rules=MAP * ~NOTFOUND" in arguments
    assert not vus["dossier"].exists()  # dossier temporaire nettoyé


def test_navigateur_introuvable_rend_l_original(monkeypatch, caplog):
    monkeypatch.setattr("apps.documents.navigateur.trouver_navigateur", lambda **k: None)
    caplog.set_level(logging.DEBUG)
    contenu = faux_jpeg(1100, 1400)
    image = images.reduire(contenu, "image/jpeg")
    assert image == ImageIA(contenu, "image/jpeg")
    assert "image d'origine gardée" in caplog.text
    assert "FileNotFoundError" in caplog.text


def test_echec_du_navigateur_rend_l_original(monkeypatch, caplog, tmp_path):
    def en_panne(contenu, type_mime, cote_max):
        raise OSError(r"C:\patients\NOM-FICTIF\ordonnance.jpg")

    monkeypatch.setattr(images, "reduire_par_navigateur", en_panne)
    caplog.set_level(logging.DEBUG)
    contenu = faux_webp(1600, 900)
    assert images.reduire(contenu, "image/webp") == ImageIA(contenu, "image/webp")
    assert "NOM-FICTIF" not in caplog.text and "ordonnance" not in caplog.text


def test_reducteur_impose_pour_les_tests():
    faux = ImageIA(b"reduite", "image/png")
    with images.reducteur_impose(lambda contenu, type_mime, cote_max: faux):
        assert images.reduire(faux_jpeg(2000, 2000), "image/jpeg") is faux
    assert images.reduire(fabriquer_png(10, 10), "image/png").contenu != b"reduite"


@pytest.mark.navigateur
@pytest.mark.skipif(trouver_navigateur() is None, reason="aucun navigateur Chrome ou Edge")
def test_reduction_reelle_par_le_navigateur():
    source = fabriquer_png(1100, 1400)
    image = images.reduire(source, "image/png", cote_max=640)
    assert image.type_mime == "image/png"
    largeur, hauteur = images.dimensions(image.contenu, "image/png")
    assert max(largeur, hauteur) <= 640
    assert (largeur, hauteur) == (503, 640)
