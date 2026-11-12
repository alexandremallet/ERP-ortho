"""Avertissements du tableau de bord : disque non chiffré, sauvegarde en retard (brief §10)."""
from django.conf import settings

from apps.socle import horloge
from apps.socle.avertissements import Avertissement

from . import disque, service

# Interroger BitLocker lance PowerShell : on garde la réponse une heure par processus.
_DUREE_CACHE_S = 3600
_cache_disque: dict = {}


def vider_cache() -> None:
    _cache_disque.clear()


def disque_non_chiffre():
    """Vérification au démarrage que le disque des données est chiffré ; avertissement sinon."""
    if not getattr(settings, "CONTROLE_DISQUE_ACTIF", True):
        return None
    instant = horloge.maintenant().timestamp()
    if not _cache_disque or instant - _cache_disque["instant"] > _DUREE_CACHE_S:
        _cache_disque["message"] = disque.avertissement_disque(settings.DATA_DIR)
        _cache_disque["instant"] = instant
    message = _cache_disque["message"]
    return Avertissement("alerte", message) if message else None


def sauvegarde_en_retard():
    """Sauvegarde quotidienne : signale l'absence de destination ou un jour sans sauvegarde."""
    etat = service.lire_etat(settings.DATA_DIR)
    if etat.destination is None:
        return Avertissement(
            "alerte",
            "Aucune sauvegarde n'est configurée. Branchez le support externe puis lancez "
            "« manage.py sauvegarder --destination <dossier> ».",
        )
    if service.sauvegarde_due(etat.derniere_reussie, horloge.maintenant()):
        if etat.derniere_reussie is None:
            return Avertissement("alerte", "Aucune sauvegarde n'a encore réussi.")
        return Avertissement(
            "attention",
            f"Dernière sauvegarde réussie le {etat.derniere_reussie:%d/%m/%Y à %H:%M} : "
            "celle d'aujourd'hui reste à faire.",
        )
    return None
