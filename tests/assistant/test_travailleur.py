"""Travailleur en arrière-plan, commande `assistant_traiter`, réglages des tests."""
import io
import time

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command

from apps.assistant import essais, services, travailleur
from apps.assistant.models import DemandeIA, ParametresIA
from apps.socle.management.commands import lancer
from connecteurs.ia import ClientIALocal, ClientIASimule

from .conftest import CODE


def _attendre(condition, delai_s=10.0):
    fin = time.monotonic() + delai_s
    while time.monotonic() < fin:
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_travailleur_traite_puis_s_arrete(tache):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)
    t = travailleur.Travailleur(intervalle_s=0.05)
    assert t.demarrer() is True and t.demarrer() is False
    try:
        assert _attendre(lambda: DemandeIA.objects.get(pk=demande.pk).statut == "terminee")
    finally:
        t.arreter(delai_s=5)
    assert not t.actif and t.traitees >= 1


@pytest.mark.django_db
def test_travailleur_ne_fait_rien_si_eteint(tache):
    DemandeIA.objects.create(competence=CODE, objet_type="socle.tache", objet_id=tache.pk)
    assert services.traiter_file(limite=1) == 0
    assert DemandeIA.objects.get().statut == "en_attente"


def test_boucle_sans_attente_reelle():
    resultats = iter([1, 1, 0, 0])
    attentes = []

    def attendre(secondes):
        attentes.append(secondes)
        return len(attentes) >= 2  # arrêt demandé à la seconde attente

    t = travailleur.Travailleur(executer=lambda: next(resultats), au_demarrage=None,
                                intervalle_s=2, attendre=attendre,
                                fermer_connexions=lambda: None)
    t._boucle()
    assert t.passages == 4 and t.traitees == 2
    assert attentes == [2, 2]  # on n'attend que quand il n'y avait rien à faire


def test_un_passage_en_echec_ne_tue_pas_le_fil():
    appels = []

    def executer():
        appels.append(1)
        raise RuntimeError("panne")

    t = travailleur.Travailleur(executer=executer, au_demarrage=None, intervalle_s=0,
                                attendre=lambda s: len(appels) >= 3,
                                fermer_connexions=lambda: None)
    t._boucle()
    assert len(appels) == 3


def test_pas_de_travailleur_automatique_dans_les_tests():
    assert travailleur.demarrer() is None


def test_lancer_demarre_et_arrete_l_assistant(monkeypatch, settings):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    appels = []
    monkeypatch.setattr(lancer, "deja_en_service", lambda a: False)
    monkeypatch.setattr(lancer, "appliquer_migrations", lambda: appels.append("migrate"))
    monkeypatch.setattr(lancer, "servir", lambda a: appels.append("servir"))
    monkeypatch.setattr(lancer, "demarrer_entretien", lambda: appels.append("entretien"))
    monkeypatch.setattr(lancer, "arreter_entretien", lambda: appels.append("arret"))
    monkeypatch.setattr(lancer, "demarrer_assistant", lambda: appels.append("assistant"))
    monkeypatch.setattr(lancer, "arreter_assistant", lambda: appels.append("arret_assistant"))
    call_command("lancer", "--sans-navigateur", "--port", "8797", stdout=io.StringIO())
    assert appels == ["migrate", "entretien", "assistant", "servir", "arret_assistant", "arret"]


@pytest.mark.django_db
def test_commande_assistant_traiter(tache):
    essais.allumer()
    services.demander(CODE, objet=tache)
    services.demander(CODE, objet=tache)
    sortie = io.StringIO()
    call_command("assistant_traiter", "--limite", "1", stdout=sortie)
    assert "1 demande(s) traitée(s)" in sortie.getvalue()
    call_command("assistant_traiter", stdout=sortie)
    assert DemandeIA.objects.filter(statut="terminee").count() == 2


# --- Réglages des tests ------------------------------------------------------------------

@pytest.mark.django_db
def test_settings_test_client_reel_impossible(settings):
    assert isinstance(services.client_courant(), ClientIASimule)
    settings.ASSISTANT_SIMULE = False  # même en forçant : jamais de client réel
    ParametresIA.objects.update_or_create(pk=1, defaults={"url": "http://127.0.0.1:1234",
                                                           "modele": "m", "active": True})
    with pytest.raises(ImproperlyConfigured):
        services.client_courant()


@pytest.mark.django_db
def test_parametres_singleton_eteint_et_clean():
    from django.core.exceptions import ValidationError

    p = ParametresIA.charger()
    assert (p.active, p.url, p.modele, p.delai_secondes, p.raisonnement, p.essais_max) == \
        (False, "", "", 600, False, 3)
    p.url = "http://8.8.8.8:1234"
    with pytest.raises(ValidationError):
        p.full_clean()
    with pytest.raises(ValidationError):
        p.delete()


def test_client_local_construit_sans_reseau():
    client = ClientIALocal("http://192.168.1.134:1234", "m")
    assert client.url == "http://192.168.1.134:1234"
