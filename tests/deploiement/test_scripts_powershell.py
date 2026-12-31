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


def test_icone_relancer_reconnue_et_jamais_confondue(powershell, tmp_path, environnement_isole):
    """D98 : l'icône « Relancer » vise relancer-ortho.vbs ; « Raccourci-EstLeNotre » ne
    confond pas les deux icônes ; une icône étrangère du même nom n'est pas écrasée."""
    bureau, donnees = tmp_path / "bureau", tmp_path / "donnees"
    (donnees / "demarrage").mkdir(parents=True)
    bureau.mkdir()
    (donnees / "demarrage/relancer-ortho.vbs").write_text("' fictif", encoding="utf-16")
    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding $false;"
        ". $env:ORTHO_COMMUN;"
        "$ch=[pscustomobject]@{ScriptRelance=(Join-Path $env:ORTHO_DONNEES 'demarrage\\relancer-ortho.vbs');"
        "RaccourciRelance=(Join-Path $env:ORTHO_BUREAU $script:NomRaccourciRelance);"
        "Donnees=$env:ORTHO_DONNEES;Icone=(Join-Path $env:ORTHO_DONNEES 'absente.ico')};"
        "Write-Output ('pose=' + (Poser-IconeRelance $ch));"
        "Write-Output ('relance=' + (Raccourci-EstLeNotre $ch.RaccourciRelance $script:NomScriptRelance));"
        "Write-Output ('confondue=' + (Raccourci-EstLeNotre $ch.RaccourciRelance));"
        # Une icône étrangère du même nom : laissée telle quelle.
        "Remove-Item -LiteralPath $ch.RaccourciRelance;"
        "Creer-Raccourci -Chemin $ch.RaccourciRelance -Cible 'C:\\Windows\\notepad.exe' -Arguments 'x.txt' "
        "-DossierTravail $env:ORTHO_DONNEES -Icone '' -Description 'autre';"
        "Write-Output ('etrangere=' + (Poser-IconeRelance $ch));"
        "Write-Output ('cible=' + (New-Object -ComObject WScript.Shell).CreateShortcut($ch.RaccourciRelance).TargetPath)"
    )
    env = {**environnement_isole, "ORTHO_COMMUN": str(DEPLOIEMENT / "commun.ps1"),
           "ORTHO_DONNEES": str(donnees), "ORTHO_BUREAU": str(bureau)}
    resultat = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                               "Bypass", "-Command", script], capture_output=True, env=env,
                              cwd=str(tmp_path), timeout=120)
    texte = resultat.stdout.decode("utf-8", "replace")
    assert resultat.returncode == 0, texte + resultat.stderr.decode("utf-8", "replace")
    assert "pose=True" in texte and "relance=True" in texte and "confondue=False" in texte
    assert "etrangere=False" in texte and "notepad.exe" in texte.lower()
    assert "un autre fichier porte déjà le nom" in texte


def test_desinstaller_sans_installation(powershell, paquet, tmp_path, environnement_isole):
    cibles, arguments = _dossiers_cibles(tmp_path)
    code, texte = lancer_ps(powershell, paquet / "application/deploiement/desinstaller.ps1",
                            *arguments, "-Simulation", "-SansQuestion",
                            env=environnement_isole, cwd=tmp_path)
    assert code == 0, texte
    assert "rien à retirer" in texte
    assert not (tmp_path / "cibles").exists()
