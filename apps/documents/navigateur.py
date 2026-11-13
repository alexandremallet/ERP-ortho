"""Recherche du navigateur Chromium qui imprime les PDF.

Ordre : variable d'environnement ORTHO_NAVIGATEUR_PDF, puis Chrome, puis Edge en repli
(décision de l'utilisateur du 13/11/2026 : « on fait avec Chrome partout »).
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path

VARIABLE = "ORTHO_NAVIGATEUR_PDF"


def candidats(environ: Mapping[str, str]) -> list[Path]:
    x86 = environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    programmes = environ.get("ProgramFiles") or r"C:\Program Files"
    liste = [
        Path(programmes) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    if environ.get("LOCALAPPDATA"):
        liste.append(Path(environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "Application" / "chrome.exe")
    liste += [
        Path(x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(programmes) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    return liste


def trouver_navigateur(
    *,
    environ: Mapping[str, str] | None = None,
    est_fichier: Callable[[Path], bool] = Path.is_file,
) -> Path | None:
    environ = os.environ if environ is None else environ
    explicite = environ.get(VARIABLE)
    if explicite:
        # DÉCISION PROVISOIRE : un chemin explicite invalide ne se replie pas sur Edge
        # ou Chrome ; l'erreur est signalée plutôt que d'imprimer avec un autre outil.
        chemin = Path(explicite)
        return chemin if est_fichier(chemin) else None
    for chemin in candidats(environ):
        if est_fichier(chemin):
            return chemin
    return None
