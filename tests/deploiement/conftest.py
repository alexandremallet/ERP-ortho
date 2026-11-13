"""Outils communs aux tests du déploiement.

Ces tests n'écrivent que dans des dossiers temporaires : jamais sur le vrai bureau, dans
le vrai dossier « Démarrage » ni dans %LOCALAPPDATA%\\OrthoGestion. Par précaution, les
scripts PowerShell sont lancés avec LOCALAPPDATA et APPDATA redirigés vers le dossier
temporaire du test : une valeur par défaut oubliée y atterrirait, pas dans le vrai.
"""
from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
DEPLOIEMENT = RACINE / "deploiement"


def charger_preparer_paquet():
    nom = "deploiement_preparer_paquet"
    if nom in sys.modules:
        return sys.modules[nom]
    spec = importlib.util.spec_from_file_location(nom, DEPLOIEMENT / "preparer_paquet.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[nom] = module  # les dataclasses relisent leur module dans sys.modules
    spec.loader.exec_module(module)
    return module


def chemin_powershell() -> Path | None:
    racine = os.environ.get("SystemRoot") or r"C:\Windows"
    chemin = Path(racine) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return chemin if chemin.is_file() else None


def chrome_present() -> bool:
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        racine = os.environ.get(variable)
        if racine and (Path(racine) / "Google/Chrome/Application/chrome.exe").is_file():
            return True
    return False


def port_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def powershell():
    chemin = chemin_powershell()
    if chemin is None:
        pytest.skip("Windows PowerShell absent : tests des scripts d'installation sautés.")
    return chemin


@pytest.fixture
def environnement_isole(tmp_path):
    """Variables d'environnement propres pour les scripts : rien du poste de test."""
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("ORTHO_", "PYTHON", "DJANGO_", "PIP_", "VIRTUAL_ENV"))}
    faux_local = tmp_path / "faux-localappdata"
    faux_roaming = tmp_path / "faux-appdata"
    faux_local.mkdir()
    faux_roaming.mkdir()
    env["LOCALAPPDATA"] = str(faux_local)
    env["APPDATA"] = str(faux_roaming)
    return env


def lancer_ps(powershell: Path, script: Path, *arguments: str, env: dict, cwd: Path,
              timeout: int = 900) -> tuple[int, str]:
    resultat = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(script), *arguments],
        capture_output=True, env=env, cwd=str(cwd), timeout=timeout,
    )
    texte = (resultat.stdout + b"\n" + resultat.stderr).decode("utf-8", errors="replace")
    return resultat.returncode, texte


def fichiers(dossier: Path) -> set[str]:
    if not dossier.exists():
        return set()
    return {p.relative_to(dossier).as_posix() for p in dossier.rglob("*")}
