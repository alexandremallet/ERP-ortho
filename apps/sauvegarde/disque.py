"""Contrôle au démarrage du chiffrement du disque (brief §10).

BitLocker s'interroge sans droits administrateur par la propriété shell
`System.Volume.BitLockerProtection` du volume : 1, 3, 5 = protégé (ou en cours de
chiffrement) ; 2, 4 = non protégé ; toute autre valeur, une erreur ou un délai
dépassé donnent INCONNU.
"""
from __future__ import annotations

import os
import re
import subprocess
from enum import Enum
from pathlib import Path
from typing import Callable

DELAI_S = 5.0
_VALEURS_CHIFFRE = {1, 3, 5}
_VALEURS_NON_CHIFFRE = {2, 4}
_LECTEUR = re.compile(r"^[A-Za-z]:$")


class EtatChiffrement(Enum):
    CHIFFRE = "chiffré"
    NON_CHIFFRE = "non chiffré"
    INCONNU = "inconnu"


Executer = Callable[[list[str], float], str]


def _executer_powershell(arguments: list[str], delai_s: float) -> str:
    resultat = subprocess.run(
        arguments,
        capture_output=True,
        text=True,
        timeout=delai_s,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return resultat.stdout


def _est_windows() -> bool:
    return os.name == "nt"


def lecteur_de(chemin: Path) -> str | None:
    """« C: » pour un chemin local ; None pour un chemin réseau ou relatif inexploitable."""
    lecteur = Path(chemin).resolve().drive
    return lecteur.upper() if _LECTEUR.match(lecteur) else None


def commande_bitlocker(lecteur: str) -> list[str]:
    if not _LECTEUR.match(lecteur):  # rien d'autre qu'une lettre de lecteur dans le script
        raise ValueError("Lettre de lecteur invalide.")
    script = (
        f"(New-Object -ComObject Shell.Application).NameSpace('{lecteur}')"
        ".Self.ExtendedProperty('System.Volume.BitLockerProtection')"
    )
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]


def etat_chiffrement_disque(
    chemin: Path, *, executer: Executer = _executer_powershell, delai_s: float = DELAI_S
) -> EtatChiffrement:
    if not _est_windows():
        return EtatChiffrement.INCONNU
    lecteur = lecteur_de(chemin)
    if lecteur is None:
        return EtatChiffrement.INCONNU
    try:
        sortie = executer(commande_bitlocker(lecteur), delai_s)
        valeur = int(str(sortie).strip())
    except Exception:  # délai dépassé, PowerShell absent, sortie vide ou non numérique
        return EtatChiffrement.INCONNU
    if valeur in _VALEURS_CHIFFRE:
        return EtatChiffrement.CHIFFRE
    if valeur in _VALEURS_NON_CHIFFRE:
        return EtatChiffrement.NON_CHIFFRE
    return EtatChiffrement.INCONNU


def avertissement_disque(
    chemin: Path, *, executer: Executer = _executer_powershell
) -> str | None:
    """Texte à afficher à l'accueil si le disque des données n'est pas chiffré."""
    etat = etat_chiffrement_disque(chemin, executer=executer)
    if etat is EtatChiffrement.CHIFFRE:
        return None
    if etat is EtatChiffrement.NON_CHIFFRE:
        return (
            "Le disque qui contient les données n'est pas chiffré par BitLocker. "
            "En cas de perte ou de vol du poste, les données des patients seraient "
            "lisibles : activez BitLocker (Paramètres > Confidentialité et sécurité > "
            "Chiffrement de l'appareil)."
        )
    return (
        "Impossible de vérifier que le disque qui contient les données est chiffré. "
        "Vérifiez que BitLocker est actif sur ce lecteur."
    )
