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


def test_coffre_memoire_effacer():
    coffre = CoffreMemoire({"secret": "valeur fictive"})
    assert coffre.effacer("secret") is True
    assert coffre.lire("secret") is None
    assert coffre.effacer("secret") is False  # déjà absent : sans erreur


def test_coffre_windows_effacer_trousseau_indisponible():
    coffre = CoffreWindows(service="OrthoGestion-test")
    with pytest.raises(ErreurCoffre):
        coffre.effacer("phrase_sauvegarde")


def test_coffre_windows_effacer_par_keyring():
    """Trousseau factice en mémoire : jamais le vrai gestionnaire d'identifiants."""
    import keyring
    from keyring.backend import KeyringBackend
    from keyring.errors import PasswordDeleteError

    class TrousseauMemoire(KeyringBackend):
        priority = 1

        def __init__(self):
            super().__init__()
            self.valeurs = {}

        def get_password(self, service, nom):
            return self.valeurs.get((service, nom))

        def set_password(self, service, nom, valeur):
            self.valeurs[(service, nom)] = valeur

        def delete_password(self, service, nom):
            if (service, nom) not in self.valeurs:
                raise PasswordDeleteError("absent")
            del self.valeurs[(service, nom)]

    precedent = keyring.get_keyring()
    keyring.set_keyring(TrousseauMemoire())
    try:
        coffre = CoffreWindows(service="OrthoGestion-test")
        coffre.ecrire("secret", "valeur fictive")
        assert coffre.lire("secret") == "valeur fictive"
        assert coffre.effacer("secret") is True
        assert coffre.lire("secret") is None
        assert coffre.effacer("secret") is False  # déjà absent : sans erreur
    finally:
        keyring.set_keyring(precedent)
