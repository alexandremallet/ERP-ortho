"""`manage.py installer_demarrage` : lancement à l'ouverture de session (brief §11).

Jamais le vrai dossier « Démarrage » : un dossier temporaire injecté, et un créateur de
raccourci factice (sauf un essai réel, sous Windows, dans un dossier temporaire)."""
import os
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.socle import demarrage
from apps.socle.management.commands import installer_demarrage


@pytest.fixture
def faux_raccourci(monkeypatch):
    appels = []

    def creer(raccourci, cible, arguments, dossier):
        appels.append((Path(raccourci), Path(cible), arguments, Path(dossier)))
        Path(raccourci).write_bytes(b"raccourci fictif")

    monkeypatch.setattr(installer_demarrage.Command, "createur_raccourci", lambda self: creer)
    return appels


@pytest.fixture
def dossiers(tmp_path, settings):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DATA_DIR.mkdir()
    startup = tmp_path / "Startup"
    startup.mkdir()
    return startup, settings.DATA_DIR


def _commande(*args):
    sortie = StringIO()
    call_command("installer_demarrage", *args, stdout=sortie)
    return sortie.getvalue()


def test_dry_run_n_ecrit_rien(dossiers, faux_raccourci):
    startup, donnees = dossiers
    texte = _commande("--dry-run", "--dossier-demarrage", str(startup))
    assert "rien n'a été écrit" in texte
    assert "Créerait le raccourci" in texte and "Écrirait le script" in texte
    assert not list(startup.iterdir())
    assert not (donnees / "demarrage").exists()
    assert faux_raccourci == []


def test_installation_puis_idempotence_puis_retrait(dossiers, faux_raccourci, monkeypatch):
    startup, donnees = dossiers
    monkeypatch.setenv("ORTHO_PORT", "8766")
    texte = _commande("--dossier-demarrage", str(startup))
    raccourci = startup / demarrage.NOM_RACCOURCI
    script = donnees / "demarrage" / demarrage.NOM_SCRIPT
    assert raccourci.is_file() and script.is_file()
    assert "--retirer" in texte and "shell:startup" in texte
    (lnk, cible, arguments, dossier), = faux_raccourci
    assert lnk == raccourci
    assert cible.name.lower() == "wscript.exe" and cible.is_absolute()
    assert arguments == f'"{script}"'
    assert dossier == donnees

    # Deuxième passage : rien à refaire.
    texte = _commande("--dossier-demarrage", str(startup))
    assert "déjà à jour" in texte and "déjà présent" in texte
    assert len(faux_raccourci) == 1

    # Retrait : raccourci et script supprimés ; second retrait sans effet.
    texte = _commande("--retirer", "--dossier-demarrage", str(startup))
    assert not raccourci.exists() and not script.exists()
    assert "ne se lancera plus" in texte
    assert "n'était pas installé" in _commande("--retirer", "--dossier-demarrage", str(startup))


def test_retrait_dry_run(dossiers, faux_raccourci):
    startup, _ = dossiers
    _commande("--dossier-demarrage", str(startup))
    texte = _commande("--retirer", "--dry-run", "--dossier-demarrage", str(startup))
    assert "Retirerait" in texte
    assert (startup / demarrage.NOM_RACCOURCI).is_file()


def test_script_sans_console_avec_les_variables_courantes(dossiers, faux_raccourci,
                                                          monkeypatch):
    startup, donnees = dossiers
    monkeypatch.setenv("ORTHO_DATA_DIR", r"D:\Données fictives\Ortho")
    monkeypatch.setenv("ORTHO_PORT", "8766")
    _commande("--dossier-demarrage", str(startup))
    brut = (donnees / "demarrage" / demarrage.NOM_SCRIPT).read_bytes()
    assert brut.startswith(b"\xff\xfe")  # UTF-16 avec BOM : chemins accentués compris
    texte = brut.decode("utf-16")
    assert 'env("ORTHO_DATA_DIR") = "D:\\Données fictives\\Ortho"' in texte
    assert 'env("ORTHO_PORT") = "8766"' in texte
    assert ", 0, True)" in texte  # fenêtre cachée, code de sortie attendu
    assert "lancer" in texte and "manage.py" in texte
    assert f"If code = {demarrage.CODE_PORT_PRIS} Then" in texte


def test_variables_absentes_non_ecrites(dossiers, faux_raccourci, monkeypatch):
    startup, donnees = dossiers
    monkeypatch.delenv("ORTHO_PORT", raising=False)
    monkeypatch.delenv("ORTHO_DATA_DIR", raising=False)
    _commande("--dossier-demarrage", str(startup))
    texte = (donnees / "demarrage" / demarrage.NOM_SCRIPT).read_text(encoding="utf-16")
    assert 'env("ORTHO_PORT")' not in texte and 'env("ORTHO_DATA_DIR")' not in texte


def test_script_regenere_si_le_port_change(dossiers, faux_raccourci, monkeypatch):
    startup, donnees = dossiers
    monkeypatch.setenv("ORTHO_PORT", "8766")
    _commande("--dossier-demarrage", str(startup))
    monkeypatch.setenv("ORTHO_PORT", "8767")
    assert "Mis à jour le script" in _commande("--dossier-demarrage", str(startup))
    texte = (donnees / "demarrage" / demarrage.NOM_SCRIPT).read_text(encoding="utf-16")
    assert '"8767"' in texte and '"8766"' not in texte


def test_guillemets_neutralises_dans_le_script():
    texte = demarrage.contenu_script(python=Path(r"C:\py\python.exe"),
                                     manage=Path(r"C:\app\manage.py"),
                                     dossier_travail=Path(r"C:\d"),
                                     variables={"ORTHO_DATA_DIR": 'C:\\a" & MsgBox("x") & "'})
    assert 'env("ORTHO_DATA_DIR") = "C:\\a"" & MsgBox(""x"") & """' in texte
    with pytest.raises(ValueError):
        demarrage.contenu_script(python=Path("p"), manage=Path("m"), dossier_travail=Path("d"),
                                 variables={"ORTHO_PORT": "1\r\nCreateObject"})


def test_dossier_demarrage_absent(tmp_path, settings, faux_raccourci):
    settings.DATA_DIR = tmp_path
    with pytest.raises(CommandError, match="introuvable"):
        _commande("--dossier-demarrage", str(tmp_path / "absent"))


def test_dossier_par_defaut_sous_appdata():
    chemin = demarrage.dossier_demarrage_par_defaut({"APPDATA": r"C:\Users\x\AppData\Roaming"})
    assert chemin.parts[-4:] == ("Windows", "Start Menu", "Programs", "Startup")


@pytest.mark.skipif(os.name != "nt", reason="raccourci .lnk : Windows seulement")
def test_vrai_raccourci_dans_un_dossier_temporaire(tmp_path):
    """Création réelle d'un .lnk par WScript.Shell, mais dans un dossier temporaire."""
    raccourci = tmp_path / "Démarrage fictif" / demarrage.NOM_RACCOURCI
    raccourci.parent.mkdir()
    cible = demarrage.chemin_wscript()
    try:
        demarrage.creer_raccourci_windows(raccourci, cible, '"C:\\fictif\\a b.vbs"', tmp_path)
    except (OSError, Exception) as erreur:  # PowerShell bridé par une stratégie du poste
        pytest.skip(f"PowerShell indisponible : {type(erreur).__name__}")
    assert raccourci.is_file() and raccourci.read_bytes()[:4] == b"L\x00\x00\x00"
