"""Scripts PowerShell du déploiement : syntaxe, formats Windows, mode simulation.

Ces tests ne créent rien hors du dossier temporaire du test ; ils sautent proprement si
Windows PowerShell est absent.
"""
from __future__ import annotations

import subprocess

import pytest

from .conftest import DEPLOIEMENT, RACINE, charger_preparer_paquet, chrome_present, fichiers, lancer_ps

SCRIPTS = ("commun.ps1", "installer.ps1", "mettre-a-jour.ps1", "desinstaller.ps1")
LANCEURS = ("Installer.cmd", "Mettre-a-jour.cmd", "Desinstaller.cmd")


@pytest.mark.parametrize("nom", SCRIPTS)
def test_analyse_syntaxique_sans_erreur(powershell, nom):
    commande = (
        "$e=$null;$t=$null;"
        "[void][System.Management.Automation.Language.Parser]::ParseFile($env:ORTHO_SCRIPT_A_LIRE,[ref]$t,[ref]$e);"
        "foreach($x in $e){Write-Output ('{0}: {1}' -f $x.Extent.StartLineNumber,$x.Message)};"
        "exit $e.Count"
    )
    resultat = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", commande],
        capture_output=True, timeout=120,
        env={**__import__("os").environ, "ORTHO_SCRIPT_A_LIRE": str(DEPLOIEMENT / nom)},
    )
    assert resultat.returncode == 0, resultat.stdout.decode("utf-8", "replace")


@pytest.mark.parametrize("nom", SCRIPTS)
def test_scripts_en_utf8_avec_bom(nom):
    octets = (DEPLOIEMENT / nom).read_bytes()
    assert octets.startswith(b"\xef\xbb\xbf"), "PowerShell 5.1 lirait les accents de travers"
    octets[3:].decode("utf-8")


@pytest.mark.parametrize("nom", LANCEURS)
def test_lanceurs_cmd(nom):
    octets = (DEPLOIEMENT / nom).read_bytes()
    texte = octets.decode("ascii")  # cmd.exe et les accents ne font pas bon ménage
    assert "-ExecutionPolicy Bypass -File" in texte
    assert "-NoProfile" in texte
    assert "Set-ExecutionPolicy" not in texte and "reg " not in texte.lower()
    # La dernière commande tient sur une ligne : la fenêtre ne relit pas le fichier ensuite.
    assert texte.rstrip().splitlines()[-1].endswith("& exit /b")


def test_aucun_reglage_permanent_dans_les_scripts():
    for nom in SCRIPTS:
        texte = (DEPLOIEMENT / nom).read_text(encoding="utf-8-sig")
        for interdit in ("Set-ExecutionPolicy", "SetEnvironmentVariable", "New-ItemProperty",
                         "Set-ItemProperty", "RunAs", "setx"):
            assert interdit not in texte, f"{nom} : {interdit}"


@pytest.fixture
def paquet(tmp_path):
    pp = charger_preparer_paquet()
    return pp.construire(RACINE, tmp_path / "sortie").dossier


def _dossiers_cibles(tmp_path):
    cibles = {nom: tmp_path / "cibles" / nom for nom in ("installe", "donnees", "bureau", "demarrage")}
    return cibles, ["-Destination", str(cibles["installe"]), "-DossierDonnees", str(cibles["donnees"]),
                    "-DossierBureau", str(cibles["bureau"]), "-DossierDemarrage", str(cibles["demarrage"])]


def test_installer_en_simulation_ne_cree_rien(powershell, paquet, tmp_path, environnement_isole):
    if not chrome_present():
        pytest.skip("Google Chrome absent de ce poste : l'installateur s'arrêterait à l'étape 3.")
    cibles, arguments = _dossiers_cibles(tmp_path)
    avant = fichiers(tmp_path)
    code, texte = lancer_ps(powershell, paquet / "application/deploiement/installer.ps1",
                            *arguments, "-Simulation", "-SansQuestion",
                            env=environnement_isole, cwd=tmp_path)
    assert code == 0, texte
    for numero in range(1, 9):
        assert f"Étape {numero} sur 8" in texte, texte
    assert "[Simulation] Je ferais" in texte
    assert "rien n'a été écrit" in texte
    assert fichiers(tmp_path) == avant, "la simulation a écrit quelque chose"
    assert not (tmp_path / "cibles").exists()
    assert not (tmp_path / "faux-localappdata" / "OrthoGestion").exists()


def test_installer_refuse_de_tourner_depuis_le_depot(powershell, tmp_path, environnement_isole):
    """Lancé depuis le dépôt (et non depuis un paquet), il refuse : sinon il copierait
    .git, .venv et tout le reste."""
    cibles, arguments = _dossiers_cibles(tmp_path)
    code, texte = lancer_ps(powershell, DEPLOIEMENT / "installer.ps1", *arguments, "-SansQuestion",
                            env=environnement_isole, cwd=tmp_path)
    assert code == 1
    assert "dossier du paquet" in texte
    assert "Exception" not in texte and "CategoryInfo" not in texte, "trace technique à l'écran"
    assert not (tmp_path / "cibles").exists()


def test_mise_a_jour_sans_installation(powershell, paquet, tmp_path, environnement_isole):
    cibles, arguments = _dossiers_cibles(tmp_path)
    code, texte = lancer_ps(powershell, paquet / "application/deploiement/mettre-a-jour.ps1",
                            *arguments, "-SansQuestion", "-SansLancement",
                            env=environnement_isole, cwd=tmp_path)
    assert code == 1
    assert "n'est pas installé" in texte and "Installer.cmd" in texte
    assert not (tmp_path / "cibles").exists()


def test_desinstaller_sans_installation(powershell, paquet, tmp_path, environnement_isole):
    cibles, arguments = _dossiers_cibles(tmp_path)
    code, texte = lancer_ps(powershell, paquet / "application/deploiement/desinstaller.ps1",
                            *arguments, "-Simulation", "-SansQuestion",
                            env=environnement_isole, cwd=tmp_path)
    assert code == 0, texte
    assert "rien à retirer" in texte
    assert not (tmp_path / "cibles").exists()
