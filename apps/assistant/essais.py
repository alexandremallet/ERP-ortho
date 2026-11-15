"""Outils de test pour les applications qui branchent une compétence sur l'assistant.

Exemple (pytest, base de test) :

    from apps.assistant import essais, services

    def test_lecture_ordonnance(db, ordonnance):
        essais.allumer()                                   # l'assistant est éteint par défaut
        with essais.reponses_simulees({
            "ordonnances.lecture": {"date": "2026-03-12", "signature": True},
        }) as client:
            demande = services.demander("ordonnances.lecture", objet=ordonnance)
            services.traiter(demande)                      # ou services.traiter_file()
        assert client.requetes[0].images                   # ce qui aurait été envoyé
        proposition = services.propositions_de(ordonnance).get(champ="date")
        services.accepter(proposition, utilisateur)        # applique par la compétence

Une valeur du dictionnaire peut être un dict (réponse JSON, vérifiée contre le schéma
de la requête), un texte, ou une fonction `requete -> dict | str` qui peut aussi lever
`connecteurs.ia.IAInjoignable` ou `ReponseIAInvalide` pour simuler une panne. Un code
absent du dictionnaire rend une réponse invalide.

Aucun réseau : le client simulé remplace tout client, y compris dans le travailleur.
"""
from __future__ import annotations

from contextlib import contextmanager

from connecteurs.ia import ClientIASimule, RequeteIA, ReponseIAInvalide

from . import services
from .models import ParametresIA


def _repartiteur(reponses: dict):
    def repondre(requete: RequeteIA):
        if requete.competence not in reponses:
            raise ReponseIAInvalide(f"Pas de réponse simulée pour « {requete.competence} ».")
        valeur = reponses[requete.competence]
        return valeur(requete) if callable(valeur) else valeur

    return repondre


@contextmanager
def reponses_simulees(reponses: dict):
    """Remplace le client de l'assistant par un ClientIASimule ; rend ce client (sa
    liste `requetes` garde chaque requête reçue)."""
    client = ClientIASimule(reponses=_repartiteur(dict(reponses)))
    precedent = services._client_impose
    services._client_impose = client
    try:
        yield client
    finally:
        services._client_impose = precedent


def allumer(**reglages) -> ParametresIA:
    """Allume l'assistant (pour un test). `reglages` : autres champs de ParametresIA.

    Par défaut, pour que les tests ne dépendent pas de l'heure : l'assistant travaille à
    toute heure (`a_toute_heure=True`, décision D76) et les aides « à la demande » sont
    affichées (`aides_a_la_demande=True`, décision D74). Un test de ces réglages les
    redonne : ``allumer(a_toute_heure=False)``, ``allumer(aides_a_la_demande=False)``."""
    parametres = ParametresIA.charger()
    parametres.active = True
    parametres.a_toute_heure = True
    parametres.aides_a_la_demande = True
    for nom, valeur in reglages.items():
        setattr(parametres, nom, valeur)
    parametres.save()
    return parametres
