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

Pour l'écran « À vérifier » (tout ce que l'assistant a préparé, regroupé par objet) et
le tableau « Ce que l'assistant sait faire » de l'écran de réglages, tous facultatifs :

- `titre_objet(objet) -> str` : titre lisible de l'objet (« Ordonnance du 12/03/2026 ») ;
  sans lui, le libellé de la compétence. Jamais appelé avec None.
- `url_objet(objet) -> str` : adresse de l'écran où l'objet se vérifie (identifiants
  seulement dans l'adresse) ; sans lui, pas de lien « Ouvrir ».
- `presentation` : `"standard"` (défaut : l'écran « À vérifier » affiche les propositions
  et les fait accepter, comme la balise `{% propositions %}`) ou `"propre"` (l'application
  a sa propre présentation : l'écran n'affiche que le titre, le nombre et « Ouvrir »).
- `description` : une phrase simple sur ce que fait la compétence.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured
from django.db import models

from connecteurs.ia import ErreurIA


class ErreurDefinitive(ErreurIA):
    """Levée par `preparer` ou `interpreter` : la demande passe tout de suite « en échec »
    avec ce message (simple, sans donnée : il s'affiche à l'écran), sans appel au modèle
    s'il n'a pas encore eu lieu, et sans nouvel essai. Exemple : « L'assistant ne sait
    lire que les photos. » pour un PDF."""


@dataclass(frozen=True)
class ProjetProposition:
    champ: str
    libelle: str
    valeur: object
    valeur_affichee: str = ""
    explication: str = ""
    objet: models.Model | None = None  # objet visé ; par défaut celui de la demande
    # Information seulement : on ne peut que la marquer « Vu » (ni « Accepter » ni
    # « Corriger »), et « Tout accepter » l'ignore. Exemple : « Le nom lu ne correspond
    # pas au patient du dossier ».
    information: bool = False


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
    # Écran « À vérifier » et tableau des compétences (voir l'en-tête du module).
    titre_objet: Callable | None = None
    url_objet: Callable | None = None
    presentation: str = "standard"
    description: str = ""


PRESENTATION_STANDARD = "standard"
PRESENTATION_PROPRE = "propre"
PRESENTATIONS = (PRESENTATION_STANDARD, PRESENTATION_PROPRE)

_competences: dict[str, Competence] = {}


def enregistrer(competence: Competence) -> None:
    """Déclare une compétence ; un nouvel appel avec le même code remplace."""
    if not competence.code or len(competence.code) > 100:
        raise ImproperlyConfigured("Le code d'une compétence fait 1 à 100 caractères.")
    if not callable(competence.preparer) or not callable(competence.interpreter):
        raise ImproperlyConfigured("Une compétence a besoin de `preparer` et `interpreter`.")
    if competence.presentation not in PRESENTATIONS:
        raise ImproperlyConfigured("`presentation` vaut « standard » ou « propre ».")
    for nom in ("titre_objet", "url_objet"):
        valeur = getattr(competence, nom)
        if valeur is not None and not callable(valeur):
            raise ImproperlyConfigured(f"`{nom}` doit être une fonction (ou None).")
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


def est_standard(code: str) -> bool:
    """Vrai si les propositions de cette compétence s'affichent et s'acceptent avec la
    présentation du socle. Une compétence inconnue (plus déclarée) ne l'est pas."""
    trouvee = _competences.get(code)
    return trouvee is not None and trouvee.presentation == PRESENTATION_STANDARD
