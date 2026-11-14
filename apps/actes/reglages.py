"""Réglages des actes : l'accès direct (bilan sans ordonnance).

Décision de l'utilisateur du 14/11/2026, à la question « Votre femme travaille-t-elle
parfois sans ordonnance du médecin ? (accès direct) » : « Non pas d'accès direct ».

- Le réglage « Proposer l'accès direct (bilan sans ordonnance) » vit dans les paramètres
  des demandes et des actes (``ParametresDemandes.acces_direct_propose``), désactivé par
  défaut ; il s'édite à l'écran « Demandes › Paramètres ».
- Réglage désactivé : aucun écran ne propose le choix « accès direct », et
  ``services.enregistrer_acte`` refuse un NOUVEL acte en accès direct (ou un acte qui y
  passe) avec ``MESSAGE_ACCES_DIRECT_FERME``. Les actes déjà enregistrés en accès direct
  restent tels quels : lisibles, calculés, facturés comme avant (on ne réécrit pas
  l'historique).
- Réglage activé : tout redevient comme avant.

``acces_direct_propose()`` est la fonction publique à consulter par les autres
applications (ordonnances, bilans, démonstration).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

MESSAGE_ACCES_DIRECT_FERME = (
    "Le bilan sans ordonnance (accès direct) n'est pas proposé : choisissez « Ordonnance ». "
    "Pour le proposer, activez-le dans Demandes › Paramètres."
)
CODE_ACCES_DIRECT_FERME = "acces_direct_ferme"

# Passe-droit limité à un bloc de code (reprise d'historique, jeu de démonstration) :
# jamais exposé à l'écran.
_AUTORISE_ICI: ContextVar[bool] = ContextVar("acces_direct_autorise", default=False)


def acces_direct_propose() -> bool:
    """Vrai si le réglage « Proposer l'accès direct » est activé (faux par défaut).

    Lecture seule : ne crée pas la ligne des paramètres si elle n'existe pas encore.
    """
    from .models import ParametresDemandes

    valeur = (ParametresDemandes.objects.filter(pk=ParametresDemandes.PK_UNIQUE)
              .values_list("acces_direct_propose", flat=True).first())
    return bool(valeur)


def acces_direct_ouvert() -> bool:
    """Réglage activé, ou bloc ``acces_direct_autorise()`` en cours."""
    return _AUTORISE_ICI.get() or acces_direct_propose()


def regler_acces_direct(propose: bool, utilisateur=None):
    """Active ou désactive le réglage ; tracé au journal. Rend les paramètres."""
    from apps.socle.journal import tracer

    from .models import ParametresDemandes

    parametres = ParametresDemandes.charger()
    if parametres.acces_direct_propose != bool(propose):
        parametres.acces_direct_propose = bool(propose)
        parametres.save(update_fields=["acces_direct_propose", "modifie_le"])
        tracer("modification", parametres, utilisateur=utilisateur,
               champ="acces_direct_propose")
    return parametres


@contextmanager
def acces_direct_autorise():
    """Autorise l'enregistrement d'actes en accès direct le temps d'un bloc, quel que soit
    le réglage : reprise d'un historique, jeu de démonstration, tests. Aucun écran ne
    l'utilise."""
    jeton = _AUTORISE_ICI.set(True)
    try:
        yield
    finally:
        _AUTORISE_ICI.reset(jeton)
