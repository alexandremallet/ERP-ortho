"""Avertissements affichés en tête du tableau de bord.

Chaque application enregistre ses contrôles (dans son `AppConfig.ready()`) :

    from apps.socle import avertissements

    @avertissements.enregistrer
    def disque_non_chiffre():
        if not disque_chiffre():
            return avertissements.Avertissement("alerte", "Le disque n'est pas chiffré.")

Une fonction renvoie None, un Avertissement ou une liste d'Avertissement. Une
fonction qui échoue n'empêche pas l'affichage des autres.
"""
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass

logger = logging.getLogger("ortho.avertissements")

NIVEAUX = ("alerte", "attention", "info")  # du plus grave au moins grave


@dataclass(frozen=True)
class Avertissement:
    niveau: str
    message: str
    url: str = ""  # écran où l'avertissement se règle, facultatif

    def __post_init__(self):
        if self.niveau not in NIVEAUX:
            raise ValueError(f"Niveau inconnu : {self.niveau!r} (attendu : {NIVEAUX})")


_registre: list[Callable[[], object]] = []


def enregistrer(fonction: Callable[[], object]) -> Callable[[], object]:
    """Ajoute un contrôle au registre (idempotent). Utilisable comme décorateur."""
    if fonction not in _registre:
        _registre.append(fonction)
    return fonction


def retirer(fonction: Callable[[], object]) -> None:
    """Retire un contrôle (utile aux tests)."""
    if fonction in _registre:
        _registre.remove(fonction)


def collecter() -> list[Avertissement]:
    resultats: list[Avertissement] = []
    for fonction in list(_registre):
        try:
            sortie = fonction()
        except Exception as erreur:  # un contrôle cassé ne doit pas masquer les autres
            # Type d'erreur seulement : ni message ni trace, qui peuvent contenir une
            # donnée de patient (brief §10, journaux techniques).
            logger.error("contrôle d'avertissement en échec : %s (%s)", fonction.__qualname__,
                         type(erreur).__name__)
            resultats.append(Avertissement(
                "attention", "Un contrôle n'a pas pu s'exécuter (voir le journal technique)."))
            continue
        if sortie is None:
            continue
        if isinstance(sortie, Avertissement):
            resultats.append(sortie)
        elif isinstance(sortie, Iterable):
            resultats.extend(a for a in sortie if isinstance(a, Avertissement))
    return sorted(resultats, key=lambda a: NIVEAUX.index(a.niveau))
