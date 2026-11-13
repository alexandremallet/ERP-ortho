"""Registre : simulation par défaut, mode réel impossible tant qu'aucun connecteur réel n'existe."""
from pathlib import Path

import pytest

from connecteurs import registre
from connecteurs.base import ConnecteurReelIndisponible
from connecteurs.simulation import CourrierSimule, MessagerieSimulee, SmsSimule


@pytest.fixture
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.CONNECTEURS_MODE_SIMULATION = True
    return settings.DATA_DIR


def test_simulation_par_defaut_dans_le_dossier_des_donnees(donnees):
    messagerie = registre.messagerie()
    assert isinstance(messagerie, MessagerieSimulee)
    assert messagerie.dossier == Path(donnees) / "simulation" / "boite_envoi"
    assert isinstance(registre.courrier(), CourrierSimule)
    assert isinstance(registre.sms(), SmsSimule)
    assert registre.dossier_boite_envoi() == messagerie.dossier


@pytest.mark.parametrize("canal, attendu", [
    ("email", MessagerieSimulee), ("apicrypt", MessagerieSimulee), ("mssante", MessagerieSimulee),
    ("courrier_simple", CourrierSimule), ("recommande_ar", CourrierSimule), ("sms", SmsSimule),
])
def test_connecteur_par_canal(donnees, canal, attendu):
    assert isinstance(registre.pour_canal(canal), attendu)
    assert registre.simulation_active(canal) is True


def test_canal_inconnu(donnees):
    with pytest.raises(ValueError):
        registre.pour_canal("pigeon")


@pytest.fixture
def sans_fournisseur(monkeypatch):
    monkeypatch.setattr(registre, "_fournisseur_messagerie", None)


def test_garde_fou_coupe_sans_messagerie_reelle(donnees, settings, sans_fournisseur):
    """Garde-fou coupé, messagerie non configurée : l'e-mail reste en simulation ;
    Apicrypt, MSSanté, courrier et SMS n'ont aucun connecteur (rien ne part)."""
    settings.CONNECTEURS_MODE_SIMULATION = False
    assert isinstance(registre.messagerie(), MessagerieSimulee)
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)
    assert registre.simulation_active("email") is True
    for canal in ("apicrypt", "mssante", "courrier_simple", "recommande_ar", "sms"):
        with pytest.raises(ConnecteurReelIndisponible):
            registre.pour_canal(canal)
        assert registre.simulation_active(canal) is False
    for fabrique in (registre.courrier, registre.sms):
        with pytest.raises(ConnecteurReelIndisponible):
            fabrique()
    assert not (Path(donnees) / "simulation").exists()


class _Reel:
    simule = False

    def envoyer(self, message):
        raise AssertionError("jamais appelé ici")


def test_messagerie_reelle_seulement_hors_garde_fou(donnees, settings, monkeypatch):
    reel = _Reel()
    appels = []
    monkeypatch.setattr(registre, "_fournisseur_messagerie",
                        lambda: appels.append(1) or reel)
    # Garde-fou actif : le fournisseur n'est même pas consulté (aucune lecture de base).
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)
    assert registre.simulation_active("email") is True and appels == []
    settings.CONNECTEURS_MODE_SIMULATION = False
    assert registre.pour_canal("email") is reel
    assert registre.simulation_active("email") is False
    # Apicrypt et MSSanté ne passent jamais par la messagerie ordinaire.
    for canal in ("apicrypt", "mssante"):
        with pytest.raises(ConnecteurReelIndisponible):
            registre.pour_canal(canal)
    monkeypatch.setattr(registre, "_fournisseur_messagerie", lambda: None)
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)


def test_definir_fournisseur(monkeypatch):
    monkeypatch.setattr(registre, "_fournisseur_messagerie", None)
    fournisseur = lambda: None  # noqa: E731
    registre.definir_fournisseur_messagerie(fournisseur)
    assert registre._fournisseur_messagerie is fournisseur


def test_fournisseur_declare_par_documents():
    from apps.documents.messagerie import connecteur_reel

    assert registre._fournisseur_messagerie is connecteur_reel


def test_canal_de_messagerie_inconnu():
    with pytest.raises(ValueError):
        registre.messagerie("pigeon")


def test_remplacer_puis_restaurer(donnees):
    faux = MessagerieSimulee(Path(donnees) / "autre")
    with registre.remplacer(messagerie=faux):
        assert registre.messagerie() is faux
        assert registre.pour_canal("apicrypt") is faux
        interne = SmsSimule(Path(donnees) / "x")
        with registre.remplacer(sms=interne, messagerie=MessagerieSimulee(Path(donnees))):
            assert registre.sms() is interne
        assert registre.messagerie() is faux
    assert registre.messagerie() is not faux
