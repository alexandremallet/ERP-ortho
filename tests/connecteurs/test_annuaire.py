"""Connecteur de l'Annuaire Santé : simulation par défaut, mode réel indisponible, aucun
appel réseau (brief §1, §9). Données entièrement fictives."""
import ast
import csv
from pathlib import Path

import pytest

import connecteurs.annuaire as module_connecteur
from connecteurs import registre
from connecteurs.annuaire import (ENTETE_MSSANTE, ENTETE_PERSONNES, NOM_FICHIER_MSSANTE,
                                  NOM_FICHIER_PERSONNES, AnnuaireSimule, ConnecteurAnnuaire,
                                  FichiersAnnuaire, ecrire_fichier_personnes, ligne_personne)
from connecteurs.base import ConnecteurReelIndisponible, ErreurReseau

RACINE = Path(__file__).resolve().parents[2]
BIBLIOTHEQUES_RESEAU = {"socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx",
                        "aiohttp", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib",
                        "xmlrpc", "websocket", "websockets"}


@pytest.fixture
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.CONNECTEURS_MODE_SIMULATION = True
    return settings.DATA_DIR


def _lire(chemin: Path) -> list[list[str]]:
    with open(chemin, encoding="utf-8", newline="") as f:
        return list(csv.reader(f, delimiter="|", quoting=csv.QUOTE_NONE))


def _imports(chemin: Path) -> set[str]:
    arbre = ast.parse(chemin.read_text(encoding="utf-8"))
    noms = set()
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            noms.update(a.name.split(".")[0] for a in noeud.names)
        elif isinstance(noeud, ast.ImportFrom) and noeud.module and noeud.level == 0:
            noms.add(noeud.module.split(".")[0])
    return noms


def test_simulation_par_defaut(donnees):
    connecteur = registre.annuaire()
    assert isinstance(connecteur, AnnuaireSimule)
    assert isinstance(connecteur, ConnecteurAnnuaire)
    assert connecteur.simule is True


def test_mode_reel_indisponible_avec_mode_d_emploi(donnees, settings):
    settings.CONNECTEURS_MODE_SIMULATION = False
    with pytest.raises(ConnecteurReelIndisponible) as erreur:
        registre.annuaire()
    message = str(erreur.value)
    assert NOM_FICHIER_PERSONNES in message and NOM_FICHIER_MSSANTE in message
    assert "importer_annuaire" in message


def test_remplacement_pour_les_tests(donnees):
    faux = AnnuaireSimule(personnes=[], mssante=[])
    registre._remplacements["annuaire"] = faux
    try:
        assert registre.annuaire() is faux
    finally:
        registre._remplacements.pop("annuaire", None)
    assert registre.annuaire() is not faux


def test_simulation_depose_des_fichiers_de_meme_forme(tmp_path):
    fichiers = AnnuaireSimule().telecharger(tmp_path / "sources")
    assert isinstance(fichiers, FichiersAnnuaire) and fichiers.simule
    assert fichiers.personnes.name == NOM_FICHIER_PERSONNES
    assert fichiers.mssante.name == NOM_FICHIER_MSSANTE
    personnes = _lire(fichiers.personnes)
    assert tuple(personnes[0]) == ENTETE_PERSONNES and len(personnes[0]) == 56
    assert all(len(l) == 56 for l in personnes[1:]) and len(personnes) > 3
    mssante = _lire(fichiers.mssante)
    assert tuple(mssante[0]) == ENTETE_MSSANTE and len(mssante[0]) == 31
    assert all(len(l) == 31 for l in mssante[1:])
    # Aucun fichier temporaire laissé derrière.
    assert sorted(p.name for p in (tmp_path / "sources").iterdir()) == sorted(
        [NOM_FICHIER_PERSONNES, NOM_FICHIER_MSSANTE])


def test_simulation_hors_ligne(tmp_path):
    connecteur = AnnuaireSimule()
    connecteur.hors_ligne = True
    with pytest.raises(ErreurReseau):
        connecteur.telecharger(tmp_path)
    assert not any(tmp_path.iterdir())


def test_ecriture_refuse_une_colonne_inconnue(tmp_path):
    with pytest.raises(KeyError):
        ecrire_fichier_personnes(tmp_path / "x.txt", [{"Colonne inventée": "1"}])
    assert not any(p.name.endswith(".partiel") for p in tmp_path.iterdir())


def test_ligne_personne_par_noms_de_colonnes():
    ligne = ligne_personne(rpps="19999990001", nom="LEFICTIF", prenom="Hélène")
    assert ligne["Identifiant PP"] == "19999990001"
    assert ligne["Code profession"] == "10"
    assert set(ligne) <= set(ENTETE_PERSONNES)


def test_aucune_bibliotheque_reseau_dans_l_annuaire_local():
    for chemin in (RACINE / "apps" / "referentiels" / "annuaire.py",
                   Path(module_connecteur.__file__),
                   RACINE / "apps" / "referentiels" / "management" / "commands" / "importer_annuaire.py"):
        assert not (_imports(chemin) & BIBLIOTHEQUES_RESEAU), chemin.name
