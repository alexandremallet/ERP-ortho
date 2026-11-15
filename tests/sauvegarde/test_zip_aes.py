"""Format ZIP chiffré AES-256 « WinZip AE-2 » (décision D96) : écriture et relecture.

La preuve qu'un logiciel indépendant relit ce format est dans `test_7zip.py` ; ici, le
format est vérifié pièce par pièce, avec des données fictives."""
import hashlib
import hmac
import io
import os
import struct
import zipfile
from datetime import datetime

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from apps.sauvegarde import zip_aes
from apps.sauvegarde.chiffrement import ErreurChiffrement, FichierCorrompu, PhraseIncorrecte

MDP = "mot de passe fictif, assez long !"
DATE = datetime(2026, 11, 15, 10, 30, 42)
MORCEAU = 64  # petits morceaux : plusieurs tours de boucle dès quelques centaines d'octets


def _archive(donnees: bytes, *, mdp=MDP, forcer_zip64=False, lisez_moi=b"mode d'emploi fictif",
             taille_morceau=MORCEAU) -> bytes:
    sortie = io.BytesIO()
    zip_aes.ecrire_archive(
        sortie,
        claires=[zip_aes.EntreeClaire("LISEZ-MOI.txt", lisez_moi)],
        chiffrees=[zip_aes.EntreeChiffree("sauvegarde.zip", io.BytesIO(donnees), len(donnees))],
        mot_de_passe=mdp, date=DATE, forcer_zip64=forcer_zip64, taille_morceau=taille_morceau,
    )
    return sortie.getvalue()


def _lire(archive: bytes, mdp=MDP, nom="sauvegarde.zip") -> bytes:
    sortie = io.BytesIO()
    zip_aes.extraire(io.BytesIO(archive), nom, sortie, mdp, taille_morceau=MORCEAU)
    return sortie.getvalue()


@pytest.mark.parametrize("forcer_zip64", [False, True])
@pytest.mark.parametrize("taille", [0, 1, 15, 16, 17, MORCEAU, MORCEAU + 1, 10 * MORCEAU + 7, 70_001])
def test_aller_retour(taille, forcer_zip64):
    donnees = os.urandom(taille)
    archive = _archive(donnees, forcer_zip64=forcer_zip64)
    assert _lire(archive) == donnees
    assert _lire(archive, nom="LISEZ-MOI.txt") == b"mode d'emploi fictif"
    # Taille exacte : en-têtes + sel (16) + vérificateur (2) + données + HMAC (10).
    infos = zip_aes.lister(io.BytesIO(archive))
    assert infos[1].taille_compressee == taille + 28 and infos[1].taille == taille


def test_champs_de_la_norme_ae2():
    archive = _archive(b"contenu fictif")
    infos = zip_aes.lister(io.BytesIO(archive))
    chiffree = infos[1]
    assert chiffree.methode == 99 and chiffree.drapeaux & 0x1 and chiffree.crc == 0
    assert chiffree.aes == (2, 3, 0)  # AE-2, AES-256, données stockées
    # En-tête local : version 51, méthode 99, champ 0x9901 de 7 octets « AE ».
    position = chiffree.position
    (signature, version, drapeaux, methode, _, _, crc, _, _, l_nom,
     l_extra) = struct.unpack_from("<IHHHHHIIIHH", archive, position)
    assert (signature, version, methode, crc) == (0x04034B50, 51, 99, 0)
    extra = archive[position + 30 + l_nom:position + 30 + l_nom + l_extra]
    assert extra == struct.pack("<HHH2sBH", 0x9901, 7, 2, b"AE", 3, 0)
    # Date MS-DOS : 15/11/2026 10:30:42.
    _, _, _, _, heure, jour = struct.unpack_from("<IHHHHH", archive, position)
    assert heure == (10 << 11) | (30 << 5) | 21 and jour == (46 << 9) | (11 << 5) | 15


def test_cles_flux_et_hmac_conformes_a_la_norme():
    """Recalcul indépendant : PBKDF2-HMAC-SHA1 à 1000 tours, compteur petit-boutiste à
    partir de 1 (chaque bloc obtenu par le mode CTR de `cryptography` avec ce compteur
    comme valeur initiale), HMAC-SHA1 du texte chiffré tronqué à 10 octets."""
    donnees = os.urandom(16 * 5 + 3)
    archive = _archive(donnees)
    chiffree = zip_aes.lister(io.BytesIO(archive))[1]
    debut = chiffree.debut_donnees
    sel, verificateur = archive[debut:debut + 16], archive[debut + 16:debut + 18]
    chiffre = archive[debut + 18:debut + 18 + len(donnees)]
    mac = archive[debut + 18 + len(donnees):debut + 28 + len(donnees)]

    cles = hashlib.pbkdf2_hmac("sha1", MDP.encode(), sel, 1000, 66)
    cle_aes, cle_hmac = cles[:32], cles[32:64]
    assert verificateur == cles[64:]
    flux = b"".join(
        Cipher(algorithms.AES(cle_aes), modes.CTR(n.to_bytes(16, "little"))).encryptor()
        .update(bytes(16))
        for n in range(1, 7)
    )
    assert bytes(a ^ b for a, b in zip(chiffre, flux)) == donnees
    assert mac == hmac.new(cle_hmac, chiffre, "sha1").digest()[:10]


def test_mode_d_emploi_lisible_par_un_lecteur_zip_ordinaire():
    archive = _archive(b"x" * 100, lisez_moi="Ouvrez avec 7-Zip.".encode())
    with zipfile.ZipFile(io.BytesIO(archive)) as lecteur:
        assert lecteur.namelist() == ["LISEZ-MOI.txt", "sauvegarde.zip"]
        assert lecteur.read("LISEZ-MOI.txt") == "Ouvrez avec 7-Zip.".encode()
        with pytest.raises((RuntimeError, NotImplementedError)):  # chiffrée : refusée
            lecteur.read("sauvegarde.zip")


def test_sel_aleatoire_deux_archives_differentes():
    assert _archive(b"meme contenu") != _archive(b"meme contenu")


def test_mauvais_mot_de_passe_avant_toute_ecriture():
    archive = _archive(os.urandom(500))
    sortie = io.BytesIO()
    with pytest.raises(PhraseIncorrecte):
        zip_aes.extraire(io.BytesIO(archive), "sauvegarde.zip", sortie, "autre mot de passe")
    assert sortie.getvalue() == b""


def test_mot_de_passe_vide_refuse():
    with pytest.raises(ValueError):
        _archive(b"x", mdp="")
    with pytest.raises(PhraseIncorrecte):
        _lire(_archive(b"x"), mdp="")


def _position_donnees(archive: bytes) -> int:
    return zip_aes.lister(io.BytesIO(archive))[1].debut_donnees


@pytest.mark.parametrize("decalage", [18, 18 + 100, -11, -30])
def test_octet_modifie_refuse(decalage):
    archive = bytearray(_archive(os.urandom(300)))
    debut = _position_donnees(bytes(archive))
    fin = debut + 300 + 28
    position = debut + decalage if decalage >= 0 else fin + decalage + 1
    archive[position] ^= 0x01
    with pytest.raises(FichierCorrompu):
        _lire(bytes(archive))


def test_verificateur_modifie_vu_comme_mot_de_passe_incorrect():
    archive = bytearray(_archive(b"contenu fictif"))
    archive[_position_donnees(bytes(archive)) + 16] ^= 0x01
    with pytest.raises(PhraseIncorrecte):
        _lire(bytes(archive))


@pytest.mark.parametrize("forcer_zip64", [False, True])
@pytest.mark.parametrize("coupe", [1, 10, 22, 100, 400])
def test_fichier_tronque_refuse(coupe, forcer_zip64):
    archive = _archive(os.urandom(300), forcer_zip64=forcer_zip64)
    with pytest.raises(FichierCorrompu):
        _lire(archive[:-coupe])


def test_octets_ajoutes_refuses():
    with pytest.raises(FichierCorrompu):
        _lire(_archive(b"contenu fictif") + b"\x00")


def test_mode_d_emploi_modifie_refuse():
    archive = bytearray(_archive(b"contenu", lisez_moi=b"mode d'emploi fictif"))
    archive[archive.index(b"mode d'emploi")] ^= 0x01
    with pytest.raises(FichierCorrompu):
        _lire(bytes(archive))


def test_entree_absente():
    with pytest.raises(FichierCorrompu):
        _lire(_archive(b"x"), nom="autre.zip")


def test_taille_changee_pendant_l_ecriture():
    for source, taille in ((io.BytesIO(b"abc"), 5), (io.BytesIO(b"abcdef"), 5)):
        with pytest.raises(ErreurChiffrement):
            zip_aes.ecrire_archive(io.BytesIO(), claires=[], mot_de_passe=MDP, date=DATE,
                                   chiffrees=[zip_aes.EntreeChiffree("x", source, taille)])


def test_lecture_et_ecriture_par_morceaux_bornes():
    """Ni l'écriture ni la lecture ne chargent le fichier entier : morceaux bornés."""

    class Surveille(io.BytesIO):
        lecture_max = 0

        def read(self, n=-1):
            assert n is not None and n >= 0, "lecture complète interdite"
            Surveille.lecture_max = max(Surveille.lecture_max, n)
            return super().read(n)

    donnees = os.urandom(50 * MORCEAU)
    sortie = io.BytesIO()
    zip_aes.ecrire_archive(sortie, claires=[], mot_de_passe=MDP, date=DATE, taille_morceau=MORCEAU,
                           chiffrees=[zip_aes.EntreeChiffree("x", Surveille(donnees), len(donnees))])
    assert Surveille.lecture_max == MORCEAU
    Surveille.lecture_max = 0
    retour = io.BytesIO()
    zip_aes.extraire(Surveille(sortie.getvalue()), "x", retour, MDP, taille_morceau=MORCEAU)
    assert retour.getvalue() == donnees
    assert Surveille.lecture_max <= max(MORCEAU, 0xFFFF + 22 + 20)  # fin de fichier comprise


def test_flux_de_cle_identique_quel_que_soit_le_decoupage():
    cle = bytes(range(32))
    donnees = os.urandom(1000)
    entier = zip_aes._CompteurAES(cle).appliquer(donnees)
    morceaux = zip_aes._CompteurAES(cle)
    decoupe = b"".join(morceaux.appliquer(donnees[i:i + 7]) for i in range(0, 1000, 7))
    assert decoupe == entier


@pytest.mark.parametrize(
    ("mot_de_passe", "portable"),
    [("Mot-de-passe fictif #2026 !", True), ("~ espaces et signes @{}[]", True),
     ("accentué", False), ("guillemets « »", False), ("tabulation\t", False), ("€uro", False)],
)
def test_mot_de_passe_portable(mot_de_passe, portable):
    assert zip_aes.mot_de_passe_portable(mot_de_passe) is portable


def test_lecture_windows_1252_en_repli():
    """Une archive dont le mot de passe accentué a été encodé comme le fait 7-Zip 22 sous
    Windows (page de code 1252) se relit aussi."""
    accentue = "mot de passe fictif très sûr"
    archive = _archive(b"contenu fictif", mdp="provisoire")
    sel_pos = _position_donnees(archive)
    sel = archive[sel_pos:sel_pos + 16]
    # Réécrit l'entrée avec des clés tirées de l'encodage 1252.
    cles = zip_aes._deriver(accentue.encode("cp1252"), sel)
    chiffre = zip_aes._CompteurAES(cles.aes).appliquer(b"contenu fictif")
    mac = hmac.new(cles.hmac, chiffre, "sha1").digest()[:10]
    refaite = (archive[:sel_pos + 16] + cles.verificateur + chiffre + mac
               + archive[sel_pos + 18 + len(chiffre) + 10:])
    assert _lire(refaite, mdp=accentue) == b"contenu fictif"
