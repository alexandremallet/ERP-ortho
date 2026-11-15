"""Avertissements du tableau de bord : disque non chiffré, sauvegarde en retard (brief §10)."""
from django.conf import settings
from django.urls import reverse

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
    url = reverse("sauvegarde:ecran")
    if etat.destination is None:
        return Avertissement(
            "alerte",
            "Aucune sauvegarde n'est configurée : choisissez le dossier de destination "
            "(par exemple un dossier Google Drive) et le mot de passe.",
            url=url,
        )
    if service.sauvegarde_due(etat.derniere_reussie, horloge.maintenant()):
        absent = "" if etat.destination.is_dir() else (
            " Le dossier de destination est introuvable : Google Drive est-il ouvert, ou la "
            "clé est-elle branchée ?")
        if etat.derniere_reussie is None:
            return Avertissement("alerte", f"Aucune sauvegarde n'a encore réussi.{absent}", url=url)
        return Avertissement(
            "attention",
            f"Dernière sauvegarde réussie le {etat.derniere_reussie:%d/%m/%Y à %H:%M} : "
            f"celle d'aujourd'hui reste à faire.{absent}",
            url=url,
        )
    return None
