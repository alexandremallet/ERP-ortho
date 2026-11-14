"""Outils des tests de l'écran « À vérifier » et des compléments du socle : compétences
factices supplémentaires (titre et lien d'objet, présentation propre, valeurs typées)."""
from __future__ import annotations

import dataclasses

from apps.assistant import essais, registre, services
from apps.assistant.registre import Competence, ProjetProposition

from .conftest import SCHEMA

CODE_VALEURS = "test.valeurs"
CODE_PROPRE = "test.propre"
CODE_AUTRE = "test.autre"
ACCEPTEES: list[tuple[str, object]] = []


def _preparer(demande):
    from connecteurs.ia import RequeteIA

    return RequeteIA(systeme="Propose.", utilisateur="?", schema=SCHEMA, max_jetons=50)


def _interpreter(demande, reponse):
    """Les valeurs viennent de l'entrée de la demande (test) : la réponse simulée ne sert
    qu'à faire aboutir la demande."""
    return [ProjetProposition(champ=champ, libelle=champ.capitalize(), valeur=valeur)
            for champ, valeur in (demande.entree.get("valeurs") or {}).items()]


def _accepter(proposition, utilisateur, valeur):
    ACCEPTEES.append((proposition.champ, valeur))


def titre_tache(tache):
    return f"Tâche fictive n°{tache.pk}"


def url_tache(tache):
    return f"/taches/?tache={tache.pk}"


def competence(code, **options) -> Competence:
    base = Competence(code=code, libelle=f"Compétence {code}", preparer=_preparer,
                      interpreter=_interpreter, accepter=_accepter,
                      exemple=lambda demande: {"libelle": "x"})
    return dataclasses.replace(base, **options)


def brancher(*competences: Competence):
    for c in competences:
        registre.enregistrer(c)
    ACCEPTEES.clear()


def debrancher(*codes: str):
    for code in codes:
        registre._competences.pop(code, None)


def preparer(objet, code, valeurs: dict, cle: str = ""):
    """Une demande traitée tout de suite : une proposition par valeur."""
    essais.allumer()
    with essais.reponses_simulees({code: {"libelle": "x"}}):
        demande = services.demander(code, objet=objet, entree={"valeurs": valeurs}, cle=cle)
        return services.traiter(demande)
