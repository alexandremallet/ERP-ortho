"""Heures de travail de l'assistant (décision D76 du 15/11/2026).

« L'ordinateur est allumé entre 18H et 20H » : c'est l'ordinateur de la maison où tourne le
modèle. Hors de ces heures, le travailleur n'essaie pas de le joindre (ni erreur, ni
incident, ni essai compté) ; les demandes attendent « en attente » et l'écran dit
simplement « L'assistant reprendra à 18 h ». Un geste volontaire de l'utilisateur
(« Réessayer », « Tester la connexion ») part à toute heure.

Heures en heure locale du cabinet (``settings.TIME_ZONE``), lues dans ``ParametresIA``
(``heure_debut``, ``heure_fin``, ``a_toute_heure``). Une plage peut passer minuit (22 h →
6 h) ; même heure de début et de fin : à toute heure. Toute lecture de l'heure passe par
``apps.socle.horloge`` (les tests la simulent).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from django.utils import timezone

from apps.socle import horloge


def _parametres(parametres=None):
    if parametres is not None:
        return parametres
    from .models import ParametresIA

    return ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE).first() or ParametresIA()


def _local(instant=None) -> datetime:
    return timezone.localtime(instant or horloge.maintenant())


def toujours(parametres=None) -> bool:
    p = _parametres(parametres)
    return bool(p.a_toute_heure) or p.heure_debut % 24 == p.heure_fin % 24


def dans_la_plage(parametres=None, instant=None) -> bool:
    """Vrai si l'ordinateur de l'assistant est censé être allumé à cet instant."""
    p = _parametres(parametres)
    if toujours(p):
        return True
    local = _local(instant)
    minute = local.hour * 60 + local.minute
    debut, fin = p.heure_debut * 60, p.heure_fin * 60
    if debut < fin:
        return debut <= minute < fin
    return minute >= debut or minute < fin  # plage qui passe minuit


def prochaine_reprise(parametres=None, instant=None) -> datetime | None:
    """Début de la prochaine plage (avec fuseau), ou None si l'on est dans la plage."""
    p = _parametres(parametres)
    if dans_la_plage(p, instant):
        return None
    local = _local(instant)
    jour = local.date()
    reprise = timezone.make_aware(datetime.combine(jour, time(p.heure_debut % 24)))
    if reprise <= local:
        reprise = timezone.make_aware(datetime.combine(jour + timedelta(days=1),
                                                       time(p.heure_debut % 24)))
    return reprise


def heure(instant) -> str:
    """« 18 h », « 18 h 12 » (heure locale)."""
    local = timezone.localtime(instant)
    return f"{local.hour} h" if not local.minute else f"{local.hour} h {local.minute:02d}"


def quand(instant, maintenant=None) -> str:
    """« à 18 h », « demain à 18 h », « le 17/11 à 18 h »."""
    local = timezone.localtime(instant)
    aujourd_hui = _local(maintenant).date()
    if local.date() == aujourd_hui:
        return f"à {heure(instant)}"
    if local.date() == aujourd_hui + timedelta(days=1):
        return f"demain à {heure(instant)}"
    if local.date() == aujourd_hui - timedelta(days=1):
        return f"hier à {heure(instant)}"
    return f"le {local:%d/%m} à {heure(instant)}"


def texte_reprise(parametres=None, instant=None) -> str:
    """« L'assistant reprendra à 18 h » (« demain à 18 h » si l'heure est passée), ou « »
    dans la plage."""
    reprise = prochaine_reprise(parametres, instant)
    if reprise is None:
        return ""
    return f"L'assistant reprendra {quand(reprise, instant)}"


def texte_plage(parametres=None) -> str:
    """« de 18 h à 20 h », ou « à toute heure »."""
    p = _parametres(parametres)
    if toujours(p):
        return "à toute heure"

    def libelle(h: int) -> str:
        return "minuit" if h % 24 == 0 else f"{h} h"

    return f"de {libelle(p.heure_debut)} à {libelle(p.heure_fin)}"
