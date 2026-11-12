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


def test_mode_reel_indisponible(donnees, settings):
    settings.CONNECTEURS_MODE_SIMULATION = False
    for fabrique in (registre.messagerie, registre.courrier, registre.sms):
        with pytest.raises(ConnecteurReelIndisponible):
            fabrique()
    assert registre.simulation_active("email") is False
    assert not (Path(donnees) / "simulation").exists()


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
