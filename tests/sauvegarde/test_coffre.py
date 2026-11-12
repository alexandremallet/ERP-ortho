import pytest

from apps.sauvegarde.coffre import Coffre, CoffreMemoire, CoffreWindows, ErreurCoffre, coffre_par_defaut


def test_coffre_memoire():
    coffre = CoffreMemoire()
    assert isinstance(coffre, Coffre)
    assert coffre.lire("phrase_sauvegarde") is None
    coffre.ecrire("phrase_sauvegarde", "valeur fictive")
    assert coffre.lire("phrase_sauvegarde") == "valeur fictive"
    assert "valeur fictive" not in repr(coffre)
    with pytest.raises(ValueError):
        coffre.ecrire("x", "")


def test_coffre_par_defaut_est_windows():
    coffre = coffre_par_defaut()
    assert isinstance(coffre, CoffreWindows) and coffre.service == "OrthoGestion"


def test_coffre_windows_trousseau_indisponible():
    """Dans les tests, keyring est remplacé par un trousseau qui refuse tout (conftest)."""
    coffre = CoffreWindows(service="OrthoGestion-test")
    with pytest.raises(ErreurCoffre):
        coffre.lire("phrase_sauvegarde")
    with pytest.raises(ErreurCoffre):
        coffre.ecrire("phrase_sauvegarde", "valeur fictive")
