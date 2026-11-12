"""Horloge unique de l'application.

Tout code qui dépend de l'heure (verrouillage, échéances, relances) passe par ces
fonctions : les tests les remplacent par une horloge simulée, sans `sleep`.
"""
from datetime import date, datetime

from django.utils import timezone


def maintenant() -> datetime:
    """Date et heure courantes, avec fuseau."""
    return timezone.now()


def aujourdhui() -> date:
    """Date du jour dans le fuseau du cabinet (settings.TIME_ZONE)."""
    return timezone.localdate(maintenant())
