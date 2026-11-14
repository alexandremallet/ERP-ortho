"""Registre des compétences de l'assistant.

Une compétence est un usage précis de l'assistant (« Lire l'ordonnance »…). Chaque
application métier déclare les siennes dans son `AppConfig.ready()` :

    from apps.assistant.registre import Competence, enregistrer
    enregistrer(Competence(code="ordonnances.lecture", libelle="Lire l'ordonnance",
                           preparer=..., interpreter=..., accepter=..., exemple=...))

- `preparer(demande) -> RequeteIA` : construit la question (lit la base et les fichiers
  au moment du traitement, jamais pendant la requête web).
- `interpreter(demande, reponse) -> list[ProjetProposition]` : transforme la réponse en
  propositions ; NE TOUCHE PAS à la base.
- `accepter(proposition, utilisateur, valeur)` : applique la valeur retenue par les
  services du métier, dans une transaction ; peut lever `ValidationError` (la
  proposition reste alors « proposée » et le message s'affiche).
- `exemple(demande) -> dict | str` : réponse d'exemple du mode simulé (démonstration,
  tests).
- `apres(demande)` : facultatif, appelé après l'enregistrement des propositions.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured
from django.db import models


@dataclass(frozen=True)
class ProjetProposition:
    champ: str
    libelle: str
    valeur: object
    valeur_affichee: str = ""
    explication: str = ""
    objet: models.Model | None = None  # objet visé ; par défaut celui de la demande


@dataclass(frozen=True)
class Competence:
    code: str
    libelle: str
    preparer: Callable
    interpreter: Callable
    accepter: Callable | None = None
    exemple: Callable | None = None
    apres: Callable | None = None
    # Compétence traitée même quand l'assistant est éteint (essai de connexion, demandé
    # explicitement depuis l'écran des réglages). Réservé au socle.
    hors_interrupteur: bool = False


_competences: dict[str, Competence] = {}


def enregistrer(competence: Competence) -> None:
    """Déclare une compétence ; un nouvel appel avec le même code remplace."""
    if not competence.code or len(competence.code) > 100:
        raise ImproperlyConfigured("Le code d'une compétence fait 1 à 100 caractères.")
    if not callable(competence.preparer) or not callable(competence.interpreter):
        raise ImproperlyConfigured("Une compétence a besoin de `preparer` et `interpreter`.")
    _competences[competence.code] = competence


def competence(code: str) -> Competence:
    """La compétence de ce code ; lève LookupError avec un message clair sinon."""
    try:
        return _competences[code]
    except KeyError:
        raise LookupError(f"Compétence de l'assistant inconnue : « {code} ». Elle doit être "
                          "déclarée par `apps.assistant.registre.enregistrer` dans le "
                          "`ready()` de son application.") from None


def competence_ou_none(code: str) -> Competence | None:
    return _competences.get(code)


def toutes() -> list[Competence]:
    return sorted(_competences.values(), key=lambda c: c.code)
