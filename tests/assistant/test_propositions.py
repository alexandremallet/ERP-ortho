"""Propositions : l'assistant propose, l'utilisateur vérifie."""
import pytest
from django.core.exceptions import ValidationError

from apps.assistant import essais, services
from apps.assistant.models import Proposition
from apps.socle.models import Journal

from .conftest import CODE

pytestmark = pytest.mark.django_db


@pytest.fixture
def propositions(tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé", "note": "Une note"}}):
        services.traiter(services.demander(CODE, objet=tache))
    return list(services.propositions_de(tache))


def test_accepter_applique_par_le_metier(tache, utilisateur, propositions):
    libelle = propositions[0]
    resultat = services.accepter(libelle, utilisateur)
    assert resultat.statut == "acceptee" and resultat.valeur_retenue == "Proposé"
    assert resultat.decidee_par == utilisateur and resultat.decidee_le is not None
    tache.refresh_from_db()
    assert tache.libelle == "Proposé"
    entree = Journal.objects.get(action="ia_proposition_acceptee")
    assert entree.detail["champ"] == "libelle" and entree.detail["corrigee"] is False


def test_valeur_corrigee(tache, utilisateur, propositions):
    resultat = services.accepter(propositions[0], utilisateur, "Corrigé à la main")
    assert resultat.statut == "corrigee"
    assert resultat.valeur == "Proposé"  # la proposition d'origine est gardée
    assert resultat.valeur_retenue == "Corrigé à la main"
    tache.refresh_from_db()
    assert tache.libelle == "Corrigé à la main"


def test_valeur_identique_reste_acceptee(utilisateur, propositions):
    assert services.accepter(propositions[0], utilisateur, " Proposé ").statut == "acceptee"


def test_validation_error_du_metier(tache, utilisateur, propositions):
    with pytest.raises(ValidationError) as erreur:
        services.accepter(propositions[0], utilisateur, "refus")
    assert "refusée par le métier" in str(erreur.value)
    propositions[0].refresh_from_db()
    assert propositions[0].statut == "proposee"
    assert propositions[0].valeur_retenue is None
    tache.refresh_from_db()
    assert tache.libelle == "Tâche fictive"
    assert not Journal.objects.filter(action="ia_proposition_acceptee").exists()


def test_ignorer(utilisateur, propositions):
    resultat = services.ignorer(propositions[1], utilisateur)
    assert resultat.statut == "ignoree"
    assert Journal.objects.filter(action="ia_proposition_ignoree").count() == 1
    with pytest.raises(ValidationError):
        services.accepter(propositions[1], utilisateur)


def test_tout_accepter(tache, utilisateur, propositions):
    acceptees = services.tout_accepter(tache, utilisateur)
    assert len(acceptees) == 2
    assert not services.propositions_de(tache).exists()
    assert services.propositions_de(tache, ouvertes=False).count() == 2


def test_on_ne_supprime_jamais(propositions):
    with pytest.raises(ValidationError):
        propositions[0].delete()
    with pytest.raises(ValidationError):
        Proposition.objects.all().delete()
    with pytest.raises(ValidationError):
        propositions[0].demande.delete()
