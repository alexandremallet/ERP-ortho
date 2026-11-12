import io
import os

import pytest

from apps.sauvegarde.chiffrement import (
    TAILLE_BLOC_MIN,
    TAILLE_TAG,
    FichierCorrompu,
    PhraseIncorrecte,
    chiffrer_fichier,
    chiffrer_flux,
    dechiffrer_fichier,
    dechiffrer_flux,
)

TAILLE_ENTETE_TOTALE = 39 + 32 + 32
BLOC = TAILLE_BLOC_MIN  # petits blocs : plusieurs blocs dès quelques Kio


def _chiffrer(donnees: bytes, phrase="phrase fictive", taille_bloc=BLOC) -> bytes:
    sortie = io.BytesIO()
    chiffrer_flux(io.BytesIO(donnees), sortie, phrase, taille_bloc=taille_bloc)
    return sortie.getvalue()


def _dechiffrer(chiffre: bytes, phrase="phrase fictive") -> bytes:
    sortie = io.BytesIO()
    dechiffrer_flux(io.BytesIO(chiffre), sortie, phrase)
    return sortie.getvalue()


@pytest.mark.parametrize("taille", [0, 1, BLOC - 1, BLOC, BLOC + 1, 3 * BLOC, 5 * BLOC + 17])
def test_aller_retour_toutes_tailles(taille):
    donnees = os.urandom(taille)
    chiffre = _chiffrer(donnees)
    nb_blocs = max(1, -(-taille // BLOC))
    assert len(chiffre) == TAILLE_ENTETE_TOTALE + taille + nb_blocs * TAILLE_TAG
    assert _dechiffrer(chiffre) == donnees


def test_cout_scrypt_reel_et_en_tete():
    """Hors tests, le coût par défaut est N = 2**17, r = 8, p = 1, écrit dans l'en-tête."""
    from apps.sauvegarde.chiffrement import MAGIC, ParametresScrypt

    assert ParametresScrypt() == ParametresScrypt(17, 8, 1)
    chiffre = _chiffrer(b"x")
    assert chiffre[:8] == MAGIC and chiffre[8] == 1 and chiffre[9:12] == bytes([12, 8, 1])


def test_deux_chiffrements_differents_sel_et_nonce_aleatoires():
    assert _chiffrer(b"meme contenu") != _chiffrer(b"meme contenu")


def test_phrase_incorrecte():
    with pytest.raises(PhraseIncorrecte):
        _dechiffrer(_chiffrer(b"secret fictif"), phrase="autre phrase")


def test_phrase_normalisee_nfc():
    compose = "café fictif"
    decompose = "café fictif"
    assert _dechiffrer(_chiffrer(b"x", phrase=compose), phrase=decompose) == b"x"


def test_phrase_vide_refusee():
    with pytest.raises(ValueError):
        _chiffrer(b"x", phrase="")


@pytest.mark.parametrize("coupe", [1, TAILLE_TAG, BLOC + TAILLE_TAG, 2 * (BLOC + TAILLE_TAG)])
def test_troncature_detectee(coupe):
    """Coupé en plein bloc ou pile à une frontière de bloc : toujours détecté."""
    chiffre = _chiffrer(os.urandom(3 * BLOC + 100))
    tronque = chiffre[: TAILLE_ENTETE_TOTALE + coupe]
    with pytest.raises(FichierCorrompu):
        _dechiffrer(tronque)


def test_troncature_du_dernier_bloc_entier():
    donnees = os.urandom(3 * BLOC)  # trois blocs pleins : couper le dernier laisse une frontière
    chiffre = _chiffrer(donnees)
    with pytest.raises(FichierCorrompu):
        _dechiffrer(chiffre[: -(BLOC + TAILLE_TAG)])


def test_en_tete_incomplet():
    with pytest.raises(FichierCorrompu):
        _dechiffrer(_chiffrer(b"abc")[:50])


def test_blocs_ajoutes_detectes():
    chiffre = _chiffrer(os.urandom(2 * BLOC + 5))
    with pytest.raises(FichierCorrompu):
        _dechiffrer(chiffre + chiffre[TAILLE_ENTETE_TOTALE:TAILLE_ENTETE_TOTALE + BLOC + TAILLE_TAG])


def test_blocs_permutes_detectes():
    chiffre = _chiffrer(os.urandom(3 * BLOC + 5))
    t = BLOC + TAILLE_TAG
    debut = TAILLE_ENTETE_TOTALE
    b0, b1 = chiffre[debut:debut + t], chiffre[debut + t:debut + 2 * t]
    permute = chiffre[:debut] + b1 + b0 + chiffre[debut + 2 * t:]
    with pytest.raises(FichierCorrompu):
        _dechiffrer(permute)


@pytest.mark.parametrize("position", [TAILLE_ENTETE_TOTALE, TAILLE_ENTETE_TOTALE + BLOC + 3, -1])
def test_octet_modifie_dans_les_blocs(position):
    chiffre = bytearray(_chiffrer(os.urandom(2 * BLOC + 50)))
    chiffre[position] ^= 0x01
    with pytest.raises(FichierCorrompu):
        _dechiffrer(bytes(chiffre))


@pytest.mark.parametrize(
    "position",
    [
        0,  # magic
        8,  # version
        9,  # coût scrypt
        12,  # taille de bloc
        20,  # sel
        36,  # préfixe de nonce
        39,  # empreinte de l'en-tête
    ],
)
def test_en_tete_modifie(position):
    chiffre = bytearray(_chiffrer(b"contenu fictif"))
    chiffre[position] ^= 0x01
    with pytest.raises(FichierCorrompu):
        _dechiffrer(bytes(chiffre))


def test_verificateur_modifie_vu_comme_phrase_incorrecte():
    chiffre = bytearray(_chiffrer(b"contenu fictif"))
    chiffre[39 + 32] ^= 0x01
    with pytest.raises(PhraseIncorrecte):
        _dechiffrer(bytes(chiffre))


def test_fichiers_et_aucune_sortie_si_corrompu(tmp_path):
    source = tmp_path / "clair.bin"
    source.write_bytes(os.urandom(5000))
    chiffre = tmp_path / "chiffre.bin"
    chiffrer_fichier(source, chiffre, "phrase fictive", taille_bloc=BLOC)
    retour = tmp_path / "retour.bin"
    dechiffrer_fichier(chiffre, retour, "phrase fictive")
    assert retour.read_bytes() == source.read_bytes()

    abime = bytearray(chiffre.read_bytes())
    abime[-1] ^= 0xFF
    chiffre.write_bytes(bytes(abime))
    sortie = tmp_path / "sortie.bin"
    with pytest.raises(FichierCorrompu):
        dechiffrer_fichier(chiffre, sortie, "phrase fictive")
    assert not sortie.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["chiffre.bin", "clair.bin", "retour.bin"]


def test_flux_lu_par_blocs_sans_tout_charger():
    """Le chiffrement ne lit jamais plus d'un bloc à la fois dans l'entrée."""

    class EntreeSurveillee(io.BytesIO):
        lecture_max = 0

        def read(self, n=-1):
            assert n is not None and n > 0, "lecture complète interdite"
            EntreeSurveillee.lecture_max = max(EntreeSurveillee.lecture_max, n)
            return super().read(n)

    sortie = io.BytesIO()
    chiffrer_flux(EntreeSurveillee(os.urandom(10 * BLOC)), sortie, "p", taille_bloc=BLOC)
    assert EntreeSurveillee.lecture_max == BLOC
    retour = io.BytesIO()
    dechiffrer_flux(EntreeSurveillee(sortie.getvalue()), retour, "p")
    assert EntreeSurveillee.lecture_max == BLOC + TAILLE_TAG
