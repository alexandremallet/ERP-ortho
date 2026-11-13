"""Fixtures communes aux tests de la messagerie réelle (tests/connecteurs, tests/documents).

Garde-fous actifs dans chaque test qui les importe :
- aucune connexion réseau hors de 127.0.0.1 (ni résolution de nom) ;
- le vrai gestionnaire d'identifiants n'est jamais touché (trousseau « refus ») ;
- le logiciel de messagerie du poste n'est jamais lancé.
"""
import socket

import keyring
import pytest
from keyring.backends.fail import Keyring as TrousseauRefus

from connecteurs import brouillon as module_brouillon

from .faux_smtp import FauxServeurSmtp, Reglages, fabriquer_certificats

BOUCLE = {"127.0.0.1", "localhost", "::1"}


@pytest.fixture(autouse=True)
def _reseau_local_seulement(monkeypatch):
    origine = socket.create_connection
    violations = []

    def connexion(adresse, *args, **kwargs):
        hote = adresse[0]
        if hote not in BOUCLE:
            violations.append(hote)
            raise ConnectionRefusedError("Test : connexion hors de la boucle locale interdite.")
        return origine(adresse, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", connexion)
    yield
    assert not violations, f"Tentative de connexion sortante : {violations}"


@pytest.fixture(autouse=True)
def _trousseau_interdit():
    precedent = keyring.get_keyring()
    keyring.set_keyring(TrousseauRefus())
    yield
    keyring.set_keyring(precedent)


@pytest.fixture(autouse=True)
def _lanceur_interdit(monkeypatch):
    def interdit(chemin):
        raise AssertionError("Le logiciel de messagerie du poste ne s'ouvre jamais en test.")

    monkeypatch.setattr(module_brouillon, "ouvrir_avec_le_logiciel_par_defaut", interdit)


@pytest.fixture(scope="session")
def certificats(tmp_path_factory):
    return fabriquer_certificats(tmp_path_factory.mktemp("certificats-fictifs"))


@pytest.fixture
def faux_serveur(certificats):
    """Fabrique de faux serveurs : `faux_serveur(tls="ssl", refuser_auth=True…)`."""
    demarres = []

    def fabriquer(**reglages):
        serveur = FauxServeurSmtp(certificats=certificats, reglages=Reglages(**reglages))
        demarres.append(serveur)
        return serveur

    yield fabriquer
    for serveur in demarres:
        serveur.arreter()
