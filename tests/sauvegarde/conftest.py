"""Fixtures des tests de sauvegarde : base et documents FICTIFS, dans tmp_path.

Le vrai gestionnaire d'identifiants n'est jamais touché : keyring est remplacé
par un trousseau qui refuse tout, et les commandes reçoivent un CoffreMemoire.
"""
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

import keyring
import pytest
from keyring.backends.fail import Keyring as TrousseauRefus

from apps.sauvegarde import chiffrement
from apps.sauvegarde.coffre import CoffreMemoire

PARIS = ZoneInfo("Europe/Paris")
PHRASE = "phrase d'essai fictive, très longue"

PATIENTS_FICTIFS = [
    (1, "FICTIF-ALPHA", "Camille", "1930-01-01"),
    (2, "FICTIF-BETA", "Dominique", "1931-02-02"),
    (3, "FICTIF-GAMMA", "Élise", "1932-03-03"),
]

DOCUMENTS_FICTIFS = {
    "Lieu-Essai/FICTIF-ALPHA/ordonnances/ordonnance-essai-zebre.jpg": b"\xff\xd8\xff" + b"image fictive " * 500,
    "Lieu-Essai/FICTIF-BETA/crbo/crbo-essai-girafe.pdf": b"%PDF-1.7 compte rendu fictif " * 200,
    "divers/note-essai-okapi.txt": "Texte fictif accentué : déglutition €".encode("utf-8"),
}


@pytest.fixture(autouse=True)
def _scrypt_rapide(monkeypatch):
    # Coût réduit pour la vitesse des tests ; le format lit le coût dans l'en-tête.
    monkeypatch.setattr(chiffrement, "LOG2_N_DEFAUT", 12)


@pytest.fixture(autouse=True)
def _trousseau_interdit():
    precedent = keyring.get_keyring()
    keyring.set_keyring(TrousseauRefus())
    yield
    keyring.set_keyring(precedent)


@pytest.fixture
def phrase():
    return PHRASE


@pytest.fixture
def maintenant():
    return datetime(2026, 11, 12, 21, 30, 5, tzinfo=PARIS)


def creer_base(chemin, *, wal=True):
    with closing(sqlite3.connect(chemin)) as connexion:
        if wal:
            connexion.execute("PRAGMA journal_mode=WAL")
        connexion.execute(
            "CREATE TABLE patient (id INTEGER PRIMARY KEY, nom TEXT, prenom TEXT, naissance TEXT)"
        )
        connexion.executemany("INSERT INTO patient VALUES (?, ?, ?, ?)", PATIENTS_FICTIFS)
        connexion.commit()
    return chemin


def contenu_base(chemin):
    with closing(sqlite3.connect(chemin)) as connexion:
        return connexion.execute("SELECT * FROM patient ORDER BY id").fetchall()


@pytest.fixture
def donnees(tmp_path):
    """Dossier de données fictif : base WAL + trois documents."""
    dossier = tmp_path / "donnees"
    dossier.mkdir()
    base = creer_base(dossier / "ortho.sqlite3")
    documents = dossier / "documents"
    for relatif, contenu in DOCUMENTS_FICTIFS.items():
        fichier = documents / relatif
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_bytes(contenu)
    return {"dossier": dossier, "base": base, "documents": documents}


@pytest.fixture
def destination(tmp_path):
    dossier = tmp_path / "support-externe"
    dossier.mkdir()
    return dossier


@pytest.fixture
def coffre_memoire(monkeypatch):
    coffre = CoffreMemoire()
    monkeypatch.setattr(
        "apps.sauvegarde.management.commands.sauvegarder.coffre_par_defaut", lambda: coffre
    )
    return coffre
