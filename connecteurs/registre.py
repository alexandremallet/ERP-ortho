"""Choix de l'implémentation des connecteurs (brief §9, §11 « Connecteurs »).

- Mode simulation (`settings.CONNECTEURS_MODE_SIMULATION`, défaut et tests) : boîte
  d'envoi locale sous `settings.DATA_DIR`.
- Mode réel : aucun connecteur réel n'existe encore (décisions du brief §14) ; toute
  demande lève `ConnecteurReelIndisponible`, donc rien ne peut partir.

Les tests injectent leur propre connecteur avec `remplacer(...)`.
Les canaux `apicrypt` et `mssante` passent pour l'instant par la messagerie.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from .base import (
    CANAL_SMS,
    CANAUX_COURRIER,
    CANAUX_MESSAGERIE,
    ConnecteurCourrier,
    ConnecteurMessagerie,
    ConnecteurReelIndisponible,
    ConnecteurSms,
)
from .simulation import CourrierSimule, MessagerieSimulee, SmsSimule, boite_envoi

_remplacements: dict[str, object] = {}


def mode_simulation() -> bool:
    return bool(getattr(settings, "CONNECTEURS_MODE_SIMULATION", True))


def dossier_boite_envoi() -> Path:
    return boite_envoi(Path(settings.DATA_DIR))


def _indisponible(service: str):
    raise ConnecteurReelIndisponible(
        f"Aucun connecteur réel pour le service « {service} » : les envois restent en "
        "attente tant que le mode simulation est coupé (brief §14)."
    )


def messagerie() -> ConnecteurMessagerie:
    if "messagerie" in _remplacements:
        return _remplacements["messagerie"]
    if mode_simulation():
        return MessagerieSimulee(Path(settings.DATA_DIR))
    _indisponible("messagerie")


def courrier() -> ConnecteurCourrier:
    if "courrier" in _remplacements:
        return _remplacements["courrier"]
    if mode_simulation():
        return CourrierSimule(Path(settings.DATA_DIR))
    _indisponible("courrier")


def sms() -> ConnecteurSms:
    if "sms" in _remplacements:
        return _remplacements["sms"]
    if mode_simulation():
        return SmsSimule(Path(settings.DATA_DIR))
    _indisponible("sms")


def service_du_canal(canal: str) -> str:
    """« messagerie », « courrier » ou « sms » pour un canal d'envoi."""
    if canal in CANAUX_MESSAGERIE:
        return "messagerie"
    if canal in CANAUX_COURRIER:
        return "courrier"
    if canal == CANAL_SMS:
        return "sms"
    raise ValueError(f"Canal d'envoi inconnu : {canal}")


def pour_canal(canal: str):
    """Connecteur qui porte le canal (email, apicrypt, mssante → messagerie, etc.)."""
    return {"messagerie": messagerie, "courrier": courrier, "sms": sms}[service_du_canal(canal)]()


def simulation_active(canal: str) -> bool:
    """Vrai si un envoi sur ce canal partirait vers une simulation (drapeau de l'aperçu)."""
    service = service_du_canal(canal)
    if service in _remplacements:
        return bool(getattr(_remplacements[service], "simule", False))
    return mode_simulation()


@contextmanager
def remplacer(*, messagerie=None, courrier=None, sms=None):
    """Injecte des connecteurs le temps d'un bloc `with` (tests), puis restaure."""
    nouveaux = {
        nom: connecteur
        for nom, connecteur in (("messagerie", messagerie), ("courrier", courrier), ("sms", sms))
        if connecteur is not None
    }
    anciens = {nom: _remplacements[nom] for nom in nouveaux if nom in _remplacements}
    _remplacements.update(nouveaux)
    try:
        yield
    finally:
        for nom in nouveaux:
            _remplacements.pop(nom, None)
        _remplacements.update(anciens)
