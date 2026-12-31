"""Essai réel, de bout en bout, dans un dossier temporaire :

paquet construit -> installation -> réinstallation (= mise à jour, données intactes) ->
mise à jour vers une seconde version -> mise à jour cassée (ancienne version remise) ->
désinstallation (données toujours là).

Sans réseau : les roues (bibliothèques) sont reconstituées depuis l'environnement qui
exécute les tests (voir roues_locales.py), puis installées par l'installateur comme sur
la Surface (`pip install --no-index --find-links roues`). Jamais le vrai bureau, le vrai
dossier « Démarrage » ni %LOCALAPPDATA%\\OrthoGestion : tout est passé en paramètre, et
LOCALAPPDATA / APPDATA sont redirigés vers le dossier temporaire par précaution.

Lent (plusieurs minutes) : il crée un vrai environnement Python et une vraie base.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from .conftest import RACINE, charger_preparer_paquet, chrome_present, lancer_ps, port_libre
from .roues_locales import fabriquer_roues

NOM_LNK = "Gestion orthophonique.lnk"
NOM_LNK_RELANCE = "Relancer Gestion orthophonique.lnk"


def _vrais_raccourcis() -> dict[str, bool]:
    """Présence des raccourcis dans le VRAI bureau et le VRAI dossier « Démarrage »."""
    profil = Path(os.environ.get("USERPROFILE", Path.home()))
    appdata = os.environ.get("APPDATA")
    chemins = [profil / dossier / nom for dossier in ("Desktop", "OneDrive/Desktop")
               for nom in (NOM_LNK, NOM_LNK_RELANCE)]
    if appdata:
        chemins.append(Path(appdata) / "Microsoft/Windows/Start Menu/Programs/Startup" / NOM_LNK)
    return {str(c): c.exists() for c in chemins}


def _arguments_raccourci(powershell: Path, raccourci: Path) -> str:
    """Arguments d'un .lnk, lus par WScript.Shell (lecture seule)."""
    resultat = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding $false;"
         "(New-Object -ComObject WScript.Shell).CreateShortcut($env:ORTHO_LNK_A_LIRE).Arguments"],
        capture_output=True, timeout=60, env={**os.environ, "ORTHO_LNK_A_LIRE": str(raccourci)})
    return resultat.stdout.decode("utf-8", "replace").strip()


def _requete(base: Path, sql: str, *params):
    with closing(sqlite3.connect(base)) as connexion:
        resultat = connexion.execute(sql, params).fetchall()
        connexion.commit()
    return resultat


def _copier_paquet(source: Path, cible: Path, version: str) -> Path:
    shutil.copytree(source, cible, ignore=shutil.ignore_patterns("roues"))
    # Les roues ne changent pas d'une version à l'autre : on les relie sans recopier.
    (cible / "roues").mkdir()
    for roue in (source / "roues").glob("*.whl"):
        os.link(roue, cible / "roues" / roue.name)
    texte = (cible / "VERSION.txt").read_text(encoding="utf-8-sig")
    lignes = [f"Version : {version}" if l.startswith("Version :") else l for l in texte.splitlines()]
    (cible / "VERSION.txt").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return cible


def test_installation_mise_a_jour_desinstallation(powershell, tmp_path, environnement_isole):
    if not chrome_present():
        pytest.skip("Google Chrome absent de ce poste : l'installateur s'arrêterait à l'étape 3.")
    vrais_avant = _vrais_raccourcis()

    # --- Paquet version 1, avec ses roues fabriquées sans réseau -------------------------
    pp = charger_preparer_paquet()
    v1 = pp.construire(RACINE, tmp_path / "sortie").dossier
    fabriquer_roues(v1 / "application/requirements.txt", v1 / "roues")
    v1 = _copier_paquet(v1, tmp_path / "paquet-v1", "essai-1")

    installe, donnees = tmp_path / "installe", tmp_path / "donnees"
    bureau, demarrage = tmp_path / "bureau", tmp_path / "demarrage"
    bureau.mkdir()
    demarrage.mkdir()
    communs = ["-Destination", str(installe), "-DossierDonnees", str(donnees),
               "-DossierBureau", str(bureau), "-DossierDemarrage", str(demarrage),
               "-Port", str(port_libre()), "-SansQuestion"]

    def lancer(paquet: Path, script: str, *extra: str) -> str:
        code, texte = lancer_ps(powershell, paquet / "application/deploiement" / script,
                                *communs, *extra, env=environnement_isole, cwd=tmp_path)
        lancer.code = code
        assert "CategoryInfo" not in texte and "FullyQualifiedErrorId" not in texte, texte
        return texte

    # --- 1. Installation --------------------------------------------------------------
    texte = lancer(v1, "installer.ps1", "-SansLancement")
    assert lancer.code == 0, texte
    assert "L'installation est terminée" in texte
    assert "sans Internet" in texte
    base = donnees / "ortho.sqlite3"
    assert base.is_file()
    assert _requete(base, "SELECT count(*) FROM actes_nomenclature")[0][0] == 30
    assert _requete(base, "SELECT count(*) FROM django_migrations")[0][0] > 0
    assert (installe / "application/manage.py").is_file()
    assert (installe / "environnement/Scripts/python.exe").is_file()
    assert (bureau / NOM_LNK).is_file()
    assert (demarrage / NOM_LNK).is_file()
    assert (donnees / "demarrage/lancer-ortho.vbs").is_file()
    # Icône « Relancer » (D98) : vers le script de relance, sans console.
    assert (bureau / NOM_LNK_RELANCE).is_file()
    assert (donnees / "demarrage/relancer-ortho.vbs").is_file()
    assert "relancer-ortho.vbs" in _arguments_raccourci(powershell, bureau / NOM_LNK_RELANCE)
    assert _arguments_raccourci(powershell, bureau / NOM_LNK).endswith('\\lancer-ortho.vbs"')
    assert not (demarrage / NOM_LNK_RELANCE).exists()  # pas de relance à l'ouverture de session
    assert "Relancer" in texte
    infos = json.loads((installe / "installation.json").read_text(encoding="utf-8"))
    assert infos["version"] == "essai-1" and Path(infos["dossier_donnees"]) == donnees
    assert list((donnees / "journaux").glob("installation-*.txt"))
    assert not (tmp_path / "faux-localappdata/OrthoGestion").exists()

    # Des « données » à protéger : une table témoin dans la base, un document.
    _requete(base, "CREATE TABLE essai_temoin (valeur TEXT)")
    _requete(base, "INSERT INTO essai_temoin VALUES ('intact')")
    (donnees / "documents").mkdir(exist_ok=True)
    (donnees / "documents/ordonnance-fictive.txt").write_text("FICTIF", encoding="utf-8")

    def donnees_intactes():
        assert _requete(base, "SELECT valeur FROM essai_temoin") == [("intact",)]
        assert _requete(base, "SELECT count(*) FROM actes_nomenclature")[0][0] == 30
        assert (donnees / "documents/ordonnance-fictive.txt").read_text(encoding="utf-8") == "FICTIF"

    # --- 2. Réinstallation : propose (et fait) la mise à jour, données intactes ---------
    texte = lancer(v1, "installer.ps1", "-SansLancement")
    assert lancer.code == 0, texte
    assert "déjà installé" in texte and "Mise à jour" in texte
    donnees_intactes()

    # --- 3. Mise à jour vers une seconde version --------------------------------------
    # Installation d'avant l'icône « Relancer » : la mise à jour doit la poser.
    (bureau / NOM_LNK_RELANCE).unlink()
    (donnees / "demarrage/relancer-ortho.vbs").unlink()
    v2 = _copier_paquet(v1, tmp_path / "paquet-v2", "essai-2")
    (v2 / "application/MARQUEUR-VERSION-2.txt").write_text("v2", encoding="utf-8")
    copies_avant = set((donnees / "avant-mise-a-jour").glob("*.sqlite3"))
    texte = lancer(v2, "mettre-a-jour.ps1", "-SansLancement")
    assert lancer.code == 0, texte
    assert "La mise à jour est terminée" in texte
    assert (installe / "application/MARQUEUR-VERSION-2.txt").is_file()
    assert json.loads((installe / "installation.json").read_text(encoding="utf-8"))["version"] == "essai-2"
    nouvelles = set((donnees / "avant-mise-a-jour").glob("*.sqlite3")) - copies_avant
    assert len(nouvelles) == 1, "une copie de sécurité datée attendue"
    copie = nouvelles.pop()
    assert _requete(copie, "SELECT valeur FROM essai_temoin") == [("intact",)]
    assert not list(installe.glob("*.ancien*")) and not list(installe.glob("*.nouvel*"))
    assert (bureau / NOM_LNK_RELANCE).is_file()
    assert (donnees / "demarrage/relancer-ortho.vbs").is_file()
    donnees_intactes()

    # --- 4. Mise à jour cassée : l'ancienne version est remise ------------------------
    v3 = _copier_paquet(v2, tmp_path / "paquet-v3", "essai-3-cassee")
    (v3 / "application/MARQUEUR-VERSION-2.txt").unlink()
    with open(v3 / "application/config/settings.py", "a", encoding="utf-8") as f:
        f.write("\nraise RuntimeError('paquet volontairement cassé pour le test')\n")
    # Liste des bibliothèques modifiée : l'environnement est refait, puis doit être remis.
    with open(v3 / "application/requirements.txt", "a", encoding="utf-8") as f:
        f.write("# liste modifiée pour le test\n")
    texte = lancer(v3, "mettre-a-jour.ps1", "-SansLancement", "-Automatique")  # D140
    assert lancer.code == 1, texte
    assert "J'ai remis l'ancienne version" in texte
    assert (installe / "application/MARQUEUR-VERSION-2.txt").is_file()
    assert "volontairement cassé" not in (installe / "application/config/settings.py").read_text(encoding="utf-8")
    assert json.loads((installe / "installation.json").read_text(encoding="utf-8"))["version"] == "essai-2"
    assert (installe / "environnement/Scripts/python.exe").is_file()
    assert not list(installe.glob("*.ancien*")) and not list(installe.glob("*.nouvel*"))
    donnees_intactes()

    # L'ancienne version remise fonctionne : une nouvelle mise à jour passe, lancée comme le
    # fait le logiciel lui-même (D140).
    texte = lancer(v2, "mettre-a-jour.ps1", "-SansLancement", "-Automatique")
    assert "Ne fermez pas cette fenêtre" in texte
    assert lancer.code == 0, texte
    donnees_intactes()

    # --- 5. Désinstallation : logiciel retiré, données toujours là --------------------
    texte = lancer(v2, "desinstaller.ps1")
    assert lancer.code == 0, texte
    assert "PAS été supprimées" in texte
    assert not (installe / "application").exists()
    assert not (installe / "environnement").exists()
    assert not (installe / "installation.json").exists()
    assert not (bureau / NOM_LNK).exists()
    assert not (bureau / NOM_LNK_RELANCE).exists()
    assert not (demarrage / NOM_LNK).exists()
    assert not (donnees / "demarrage/lancer-ortho.vbs").exists()
    assert not (donnees / "demarrage/relancer-ortho.vbs").exists()
    donnees_intactes()
    assert list((donnees / "avant-mise-a-jour").glob("*.sqlite3"))
    assert list((donnees / "journaux").glob("*.txt"))

    assert _vrais_raccourcis() == vrais_avant, "le vrai bureau ou le vrai dossier Démarrage a changé"
    assert not (tmp_path / "faux-localappdata/OrthoGestion").exists()
