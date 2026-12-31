"""Heures de travail de l'assistant (décision D76 du 15/11/2026, complétée par D121 du
22/11/2026).

« Le modèle local est présent sans cesse, mais l'utilisateur travaille sur la tablette de 8H à
18H alors que de 18H à 20H le modèle peut tourner à fond sans perturber personne, de 23H à 6H
aussi si besoin. » L'ordinateur de la maison travaille donc dans DEUX plages : la première
(18 h – 20 h par défaut) et une seconde, facultative, qui peut passer minuit (23 h – 6 h par
défaut). Hors de ces plages, le travailleur n'essaie pas de le joindre (ni erreur, ni
incident, ni essai compté) ; les demandes attendent « en attente » et l'écran dit simplement
« L'assistant reprendra à 23 h ». Un geste volontaire de l'utilisateur (« Réessayer »,
« Tester la connexion ») part à toute heure.

Heures en heure locale du cabinet (``settings.TIME_ZONE``), heures pleines, lues dans
``ParametresIA`` (``heure_debut``, ``heure_fin``, ``heure_debut_2``, ``heure_fin_2``,
``a_toute_heure``). Une plage peut passer minuit ; première plage avec la même heure de début
et de fin : à toute heure. Seconde plage vide (ou même heure de début et de fin) : ignorée.
Toute lecture de l'heure passe par ``apps.socle.horloge`` (les tests la simulent).

Décision D108 du 22/11/2026 : ces heures ne concernent que le modèle de la maison. Le
modèle payant répond à toute heure (voir ``file_ouverte``). Décision D132 du 23/11/2026 :
le modèle payant est le réglage par défaut ; sans clé, ses demandes attendent la clé, pas
une heure.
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


def plages(parametres=None) -> list[tuple[int, int]]:
    """Plages (début, fin) en heures pleines, dans l'ordre : la première, puis la seconde
    si elle est complète et non vide."""
    p = _parametres(parametres)
    resultat = [(p.heure_debut, p.heure_fin)]
    debut_2 = getattr(p, "heure_debut_2", None)
    fin_2 = getattr(p, "heure_fin_2", None)
    if debut_2 is not None and fin_2 is not None and debut_2 % 24 != fin_2 % 24:
        resultat.append((debut_2, fin_2))
    return resultat


def _dans(debut: int, fin: int, minute: int) -> bool:
    debut, fin = (debut % 24) * 60, (fin % 24) * 60
    if debut < fin:
        return debut <= minute < fin
    return minute >= debut or minute < fin  # plage qui passe minuit (fin à 24 h : minuit)


def dans_la_plage(parametres=None, instant=None) -> bool:
    """Vrai si l'ordinateur de l'assistant est censé travailler à cet instant (dans l'une
    des deux plages)."""
    p = _parametres(parametres)
    if toujours(p):
        return True
    local = _local(instant)
    minute = local.hour * 60 + local.minute
    return any(_dans(debut, fin, minute) for debut, fin in plages(p))


def fournisseur(parametres=None) -> str:
    return getattr(_parametres(parametres), "fournisseur", "maison") or "maison"


def file_ouverte(parametres=None, instant=None) -> bool:
    """Vrai si les demandes partent maintenant (décision D108).

    Les heures de travail ne valent que pour l'ordinateur de la maison : le modèle payant
    répond à toute heure. « Maison d'abord » : hors des plages de la maison, les demandes
    partent vers le modèle payant s'il est prêt (bibliothèque et clé présentes)."""
    p = _parametres(parametres)
    choix = fournisseur(p)
    if choix == "payant":
        # Décision D132 : à toute heure, pourvu que la clé soit là ; sans clé, les demandes
        # attendent (rien ne part), sans rapport avec les heures de la maison.
        from . import services  # services importe ce module

        return services.payant_disponible(p)
    if dans_la_plage(p, instant):
        return True
    if choix == "maison_puis_payant":
        from . import services  # services importe ce module

        return services.etat_payant(p).pret
    return False


def prochaine_reprise(parametres=None, instant=None) -> datetime | None:
    """Début de la prochaine plage (avec fuseau), ou None si l'on est dans une plage."""
    p = _parametres(parametres)
    if dans_la_plage(p, instant):
        return None
    local = _local(instant)
    jour = local.date()
    candidats = []
    for debut, _fin in plages(p):
        reprise = timezone.make_aware(datetime.combine(jour, time(debut % 24)))
        if reprise <= local:
            reprise = timezone.make_aware(datetime.combine(jour + timedelta(days=1),
                                                           time(debut % 24)))
        candidats.append(reprise)
    return min(candidats)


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
    """« L'assistant reprendra à 23 h » (« demain à 18 h » si l'heure est passée), ou « »
    dans une plage (ou quand le modèle payant prend le relais, voir `file_ouverte`).
    Modèle payant seul (D132) : les heures de la maison ne le concernent pas ; « » s'il est
    prêt, sinon ce qu'il attend, sans point final (« L'assistant attend sa clé. Pour que
    l'assistant travaille, collez la clé dans Plus → Assistant »), voir
    `services.attente_payant`."""
    if fournisseur(parametres) == "payant":
        from . import services  # services importe ce module

        return services.attente_payant(_parametres(parametres)).rstrip(".")
    if file_ouverte(parametres, instant):
        return ""
    reprise = prochaine_reprise(parametres, instant)
    if reprise is None:
        return ""
    return f"L'assistant reprendra {quand(reprise, instant)}"


def _libelle(h: int) -> str:
    return "minuit" if h % 24 == 0 else f"{h} h"


def texte_plage(parametres=None) -> str:
    """« de 18 h à 20 h et de 23 h à 6 h », « de 18 h à 20 h », ou « à toute heure »."""
    p = _parametres(parametres)
    if toujours(p):
        return "à toute heure"
    return " et ".join(f"de {_libelle(debut)} à {_libelle(fin)}" for debut, fin in plages(p))
