"""Entretien périodique (brief §11 « Tâches planifiées », §3 « les envois attendent le
retour de la connexion »).

Pas de serveur permanent : tant que l'application tourne, un fil d'exécution lance les
fonctions de `settings.ENTRETIEN_FONCTIONS` au démarrage, puis toutes les
`settings.ENTRETIEN_INTERVALLE_MINUTES`. Rien ne tourne quand l'application est fermée ;
tout se rattrape à l'ouverture suivante.

Chaque fonction est sans argument obligatoire et idempotente. Une fonction introuvable
ou en échec est notée au rapport et au journal technique (chemin et type d'erreur
seulement, jamais de donnée) sans empêcher les suivantes.

Une fonction qui porte l'attribut `entretien_sans_transaction = True` (la sauvegarde,
longue et qui ne doit pas bloquer les écritures de l'interface) s'exécute hors
transaction ; les autres s'exécutent chacune dans leur propre transaction.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime

from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from . import horloge

logger = logging.getLogger("ortho.entretien")

OK = "ok"
INTROUVABLE = "introuvable"
ERREUR = "erreur"


@dataclass(frozen=True)
class ResultatFonction:
    chemin: str
    statut: str  # OK, INTROUVABLE ou ERREUR
    duree_s: float = 0.0
    resultat: int | None = None  # nombre d'envois repris, de tâches ouvertes…
    detail: str = ""  # code court rendu par la fonction (ex. motif de la sauvegarde)
    erreur: str = ""  # type de l'erreur seulement, jamais son message

    @property
    def reussi(self) -> bool:
        return self.statut == OK


@dataclass(frozen=True)
class RapportEntretien:
    debut: datetime
    duree_s: float
    resultats: tuple[ResultatFonction, ...] = field(default_factory=tuple)

    @property
    def en_echec(self) -> tuple[ResultatFonction, ...]:
        return tuple(r for r in self.resultats if not r.reussi)

    @property
    def reussi(self) -> bool:
        return not self.en_echec

    def lignes(self) -> list[str]:
        """Texte lisible du rapport (commande `manage.py entretien`)."""
        debut = timezone.localtime(self.debut) if timezone.is_aware(self.debut) else self.debut
        lignes = [f"Entretien du {debut:%d/%m/%Y %H:%M:%S} "
                  f"({len(self.resultats)} fonction(s), {self.duree_s:.2f} s)"]
        for r in self.resultats:
            morceaux = [f"{r.statut:<11}", r.chemin, f"{r.duree_s:.2f} s"]
            if r.resultat is not None:
                morceaux.append(f"résultat {r.resultat}")
            if r.detail:
                morceaux.append(r.detail)
            if r.erreur:
                morceaux.append(f"erreur {r.erreur}")
            lignes.append("  " + " · ".join(morceaux))
        return lignes


def _resultat_entier(valeur) -> int | None:
    if isinstance(valeur, bool):
        return None
    if isinstance(valeur, int):
        return valeur
    if isinstance(valeur, (list, tuple, set, frozenset)):
        return len(valeur)
    return None


def _detail(valeur) -> str:
    """Code court rendu par la fonction (attribut `motif`), s'il ressemble à un code."""
    motif = getattr(valeur, "motif", "")
    if isinstance(motif, str) and len(motif) <= 40 and motif.replace("_", "").isalnum():
        return motif
    return ""


_verrou_passage = threading.Lock()
_dernier_rapport: RapportEntretien | None = None


def dernier_rapport() -> RapportEntretien | None:
    """Rapport du dernier passage dans ce processus (en mémoire), ou None."""
    return _dernier_rapport


def _executer_une(chemin: str, chronometre: Callable[[], float]) -> ResultatFonction:
    debut = chronometre()
    try:
        fonction = import_string(chemin)
    except ImportError as erreur:
        logger.warning("entretien fonction=%s introuvable (%s)", chemin, type(erreur).__name__)
        return ResultatFonction(chemin, INTROUVABLE, chronometre() - debut,
                                erreur=type(erreur).__name__)
    try:
        if getattr(fonction, "entretien_sans_transaction", False):
            valeur = fonction()
        else:
            with transaction.atomic():
                valeur = fonction()
    except Exception as erreur:  # une fonction en échec n'empêche pas les suivantes
        # Ni message ni trace : ils peuvent contenir une donnée (brief §10).
        logger.error("entretien fonction=%s en échec (%s)", chemin, type(erreur).__name__)
        return ResultatFonction(chemin, ERREUR, chronometre() - debut,
                                erreur=type(erreur).__name__)
    return ResultatFonction(chemin, OK, chronometre() - debut,
                            resultat=_resultat_entier(valeur), detail=_detail(valeur))


def executer_tout(fonctions: Iterable[str] | None = None, *,
                  chronometre: Callable[[], float] = time.monotonic) -> RapportEntretien:
    """Un passage d'entretien : chaque fonction, dans l'ordre, chacune isolée."""
    global _dernier_rapport
    chemins = list(settings.ENTRETIEN_FONCTIONS if fonctions is None else fonctions)
    with _verrou_passage:  # jamais deux passages simultanés dans le processus
        debut, top = horloge.maintenant(), chronometre()
        resultats = tuple(_executer_une(chemin, chronometre) for chemin in chemins)
        rapport = RapportEntretien(debut=debut, duree_s=chronometre() - top, resultats=resultats)
        _dernier_rapport = rapport
    logger.info("entretien passage fonctions=%d echecs=%d duree=%.2fs",
                len(resultats), len(rapport.en_echec), rapport.duree_s)
    return rapport


# --- Planificateur --------------------------------------------------------------------


def intervalle_secondes() -> float:
    return float(settings.ENTRETIEN_INTERVALLE_MINUTES) * 60


class Planificateur:
    """Fil d'exécution démon : un passage au démarrage, puis un à chaque intervalle.

    `attendre(secondes) -> bool` rend True si l'arrêt est demandé pendant l'attente ;
    par défaut, attente interruptible sur un `threading.Event`. Les tests injectent
    `executer`, `attendre` et `fermer_connexions` : aucun `sleep` réel.
    """

    def __init__(self, *, executer: Callable[[], object] = executer_tout,
                 intervalle_s: float | None = None,
                 attendre: Callable[[float], bool] | None = None,
                 fermer_connexions: Callable[[], None] = close_old_connections):
        self._executer = executer
        self._intervalle_s = intervalle_s
        self._arret = threading.Event()
        self._attendre = attendre or self._arret.wait
        self._fermer = fermer_connexions
        self._fil: threading.Thread | None = None
        self._verrou = threading.Lock()
        self.passages = 0

    @property
    def intervalle_s(self) -> float:
        return intervalle_secondes() if self._intervalle_s is None else self._intervalle_s

    @property
    def actif(self) -> bool:
        return self._fil is not None and self._fil.is_alive()

    def demarrer(self) -> bool:
        """Lance le fil ; rend False s'il a déjà été lancé (jamais deux fils)."""
        with self._verrou:
            if self._fil is not None:
                return False
            self._fil = threading.Thread(target=self._boucle, name="ortho-entretien", daemon=True)
            self._fil.start()
            return True

    def arreter(self, delai_s: float | None = 10.0) -> None:
        """Demande l'arrêt et attend la fin du passage en cours (au plus `delai_s`)."""
        self._arret.set()
        fil = self._fil
        if fil is not None and fil is not threading.current_thread():
            fil.join(delai_s)

    @property
    def arret_demande(self) -> bool:
        return self._arret.is_set()

    def _passage(self) -> None:
        try:
            self._executer()
        except Exception as erreur:  # le fil ne meurt jamais d'un passage raté
            logger.error("entretien passage en échec (%s)", type(erreur).__name__)
        finally:
            self.passages += 1
            try:
                self._fermer()
            except Exception as erreur:
                logger.warning("entretien fermeture des connexions (%s)", type(erreur).__name__)

    def _boucle(self) -> None:
        while not self._arret.is_set():
            self._passage()
            if self._arret.is_set() or self._attendre(self.intervalle_s):
                break
        logger.info("entretien planificateur arrêté après %d passage(s)", self.passages)


_planificateur: Planificateur | None = None
_verrou_global = threading.Lock()


def demarrer(**options) -> Planificateur:
    """Démarre le planificateur du processus, une seule fois ; rend celui qui tourne."""
    global _planificateur
    with _verrou_global:
        if _planificateur is None or (_planificateur.arret_demande and not _planificateur.actif):
            _planificateur = Planificateur(**options)
        _planificateur.demarrer()
        return _planificateur


def planificateur() -> Planificateur | None:
    return _planificateur


def arreter() -> None:
    """Arrête le planificateur du processus, s'il tourne."""
    with _verrou_global:
        courant = _planificateur
    if courant is not None:
        courant.arreter()
