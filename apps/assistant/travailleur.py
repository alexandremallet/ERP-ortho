"""Travailleur de l'assistant : un fil unique qui vide la file en arrière-plan.

Le serveur de l'assistant ne traite qu'une demande à la fois : un seul fil, une demande
par passage. Il se réveille toutes les 2 s (`settings.ASSISTANT_INTERVALLE_SECONDES`),
appelle `services.traiter_file(limite=1)` et enchaîne sans attendre tant qu'il reste du
travail. Assistant éteint : il ne fait rien (sauf l'essai de connexion demandé depuis
l'écran Assistant). Hors des heures de travail (décision D76, `apps.assistant.plage`), il
ne joint pas l'ordinateur de l'assistant : `traiter_file` ne rend que les gestes volontaires
(« Réessayer », essai de connexion) ; les autres demandes attendent, sans erreur.

Démarré par `manage.py lancer` à côté de l'entretien périodique ; arrêt propre. Chaque
passage ferme les connexions à la base devenues inutiles (`close_old_connections`) ;
aucune transaction n'est ouverte pendant l'appel au modèle (voir services.traiter).
Même style que apps.socle.entretien.Planificateur.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger("ortho.assistant.travailleur")


def _traiter_un() -> int:
    from . import services

    return services.traiter_file(limite=1)


def _reprendre() -> int:
    from . import services

    # Au démarrage, ce fil est le seul à traiter : toute demande « en cours » a été
    # interrompue par un arrêt brutal.
    return services.reprendre_demandes_interrompues(age_minutes=0)


class Travailleur:
    """Fil démon. Les tests injectent `executer`, `attendre` et `fermer_connexions`."""

    def __init__(self, *, executer: Callable[[], int] = _traiter_un,
                 au_demarrage: Callable[[], object] | None = _reprendre,
                 intervalle_s: float | None = None,
                 attendre: Callable[[float], bool] | None = None,
                 fermer_connexions: Callable[[], None] = close_old_connections):
        self._executer = executer
        self._au_demarrage = au_demarrage
        self._intervalle_s = intervalle_s
        self._arret = threading.Event()
        self._attendre = attendre or self._arret.wait
        self._fermer = fermer_connexions
        self._fil: threading.Thread | None = None
        self._verrou = threading.Lock()
        self.passages = 0
        self.traitees = 0

    @property
    def intervalle_s(self) -> float:
        if self._intervalle_s is not None:
            return self._intervalle_s
        return float(getattr(settings, "ASSISTANT_INTERVALLE_SECONDES", 2))

    @property
    def actif(self) -> bool:
        return self._fil is not None and self._fil.is_alive()

    @property
    def arret_demande(self) -> bool:
        return self._arret.is_set()

    def demarrer(self) -> bool:
        with self._verrou:
            if self._fil is not None:
                return False
            self._fil = threading.Thread(target=self._boucle, name="ortho-assistant",
                                         daemon=True)
            self._fil.start()
            return True

    def arreter(self, delai_s: float | None = 10.0) -> None:
        """Demande l'arrêt ; attend la fin du passage en cours (au plus `delai_s`)."""
        self._arret.set()
        fil = self._fil
        if fil is not None and fil is not threading.current_thread():
            fil.join(delai_s)

    def _proteger(self, fonction) -> int:
        try:
            valeur = fonction()
            return valeur if isinstance(valeur, int) and not isinstance(valeur, bool) else 0
        except Exception as erreur:  # le fil ne meurt jamais d'un passage raté
            logger.error("assistant travailleur passage en échec (%s)", type(erreur).__name__)
            return 0
        finally:
            try:
                self._fermer()
            except Exception as erreur:
                logger.warning("assistant travailleur fermeture des connexions (%s)",
                               type(erreur).__name__)

    def _boucle(self) -> None:
        if self._au_demarrage is not None:
            self._proteger(self._au_demarrage)
        while not self._arret.is_set():
            n = self._proteger(self._executer)
            self.passages += 1
            self.traitees += n
            if self._arret.is_set():
                break
            if n == 0 and self._attendre(self.intervalle_s):
                break
        logger.info("assistant travailleur arrêté après %d passage(s)", self.passages)


_travailleur: Travailleur | None = None
_verrou_global = threading.Lock()


def demarrer(**options) -> Travailleur | None:
    """Démarre le travailleur du processus, une seule fois. Ne fait rien si
    `settings.ASSISTANT_TRAVAILLEUR_AUTO` est faux (tests)."""
    global _travailleur
    if not getattr(settings, "ASSISTANT_TRAVAILLEUR_AUTO", True) and not options:
        return None
    with _verrou_global:
        if _travailleur is None or (_travailleur.arret_demande and not _travailleur.actif):
            _travailleur = Travailleur(**options)
        _travailleur.demarrer()
        return _travailleur


def travailleur() -> Travailleur | None:
    return _travailleur


def arreter() -> None:
    with _verrou_global:
        courant = _travailleur
    if courant is not None:
        courant.arreter()
