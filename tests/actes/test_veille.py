"""Veille des tarifs (brief §7 « Tarifs et parts », règle 6 ; §6.11) — données fictives."""
from datetime import date

import pytest
from django.urls import reverse

from apps.actes import veille
from apps.actes.models import GrilleTarifaire
from apps.socle import avertissements, taches
from apps.socle.models import Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db


def _taches_de_veille():
    return Tache.objects.filter(type=Tache.Type.VEILLE_NGAP)


def test_une_tache_par_mois_idempotente():
    premiere = veille.ouvrir_tache_de_veille(date(2026, 3, 5))
    assert veille.ouvrir_tache_de_veille(date(2026, 3, 28)).pk == premiere.pk
    assert _taches_de_veille().count() == 1
    assert premiere.cle == "veille_ngap:2026-03"
    assert premiere.url_cible == reverse("actes:tarifs")
    assert premiere.ouverte

    suivante = veille.ouvrir_tache_de_veille(date(2026, 4, 1))
    assert suivante.pk != premiere.pk and suivante.cle == "veille_ngap:2026-04"
    assert _taches_de_veille().count() == 2


def test_tache_du_mois_close_pas_rouverte():
    tache = veille.ouvrir_tache_de_veille(date(2026, 3, 5))
    taches.clore(tache.cle)
    assert veille.ouvrir_tache_de_veille(date(2026, 3, 20)).pk == tache.pk
    assert _taches_de_veille().filter(statut=Tache.Statut.A_FAIRE).count() == 0
    assert veille.ouvrir_tache_de_veille(date(2026, 4, 2)).ouverte


def test_controle_enregistre_dans_le_registre():
    assert veille.controle_des_tarifs in avertissements._registre


def test_aucune_grille_en_vigueur(monkeypatch):
    monkeypatch.setattr("apps.socle.horloge.aujourdhui", lambda: date(2026, 5, 10))
    messages = [a.message for a in veille.controle_des_tarifs()]
    assert any("Aucune grille tarifaire en vigueur aujourd'hui" in m for m in messages)
    assert _taches_de_veille().get().cle == "veille_ngap:2026-05"


def test_grille_non_validee_puis_validee(monkeypatch, grille):
    monkeypatch.setattr("apps.socle.horloge.aujourdhui", lambda: date(2026, 3, 1))
    resultats = veille.controle_des_tarifs()
    assert [a.niveau for a in resultats] == ["attention"]
    assert "Grille tarifaire non validée" in resultats[0].message
    assert resultats[0].url == reverse("actes:tarifs")

    grille.validee_le = grille.cree_le
    grille.save()
    assert veille.controle_des_tarifs() == []
    # Avant la date d'effet de la seule grille : aucune grille en vigueur.
    monkeypatch.setattr("apps.socle.horloge.aujourdhui", lambda: date(2026, 1, 1))
    assert [a.niveau for a in veille.controle_des_tarifs()] == ["alerte"]
    assert GrilleTarifaire.objects.count() == 1


def test_accueil_ouvre_la_tache_du_mois(connecte, monkeypatch, grille):  # noqa: F811
    monkeypatch.setattr("apps.socle.horloge.aujourdhui", lambda: date(2026, 3, 1))
    page = connecte.get("/").content.decode()
    assert "Grille tarifaire non validée" in page
    assert "Veille tarifaire 03/2026" in page
    connecte.get("/")
    assert _taches_de_veille().count() == 1


def test_empreinte_de_la_source_non_branchee():
    # Aucun appel réseau : la comparaison d'empreinte n'est pas implémentée.
    assert veille.empreinte_source_a_verifier() is None
