"""Avertissements « disque non chiffré » et « sauvegarde en retard » du tableau de bord."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from apps.sauvegarde import controles, disque, service
from apps.socle import avertissements

INSTANT = datetime(2026, 11, 12, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def horloge_fixe(monkeypatch):
    monkeypatch.setattr(controles.horloge, "maintenant", lambda: INSTANT)
    controles.vider_cache()
    yield
    controles.vider_cache()


def test_les_controles_sont_branches_sur_l_accueil():
    assert controles.disque_non_chiffre in avertissements._registre
    assert controles.sauvegarde_en_retard in avertissements._registre


def test_controle_du_disque_desactive_dans_les_tests(settings):
    assert settings.CONTROLE_DISQUE_ACTIF is False
    assert controles.disque_non_chiffre() is None


def test_disque_non_chiffre_donne_une_alerte(settings, monkeypatch):
    settings.CONTROLE_DISQUE_ACTIF = True
    appels = []

    def faux(chemin):
        appels.append(chemin)
        return "Le disque n'est pas chiffré."

    monkeypatch.setattr(disque, "avertissement_disque", faux)
    resultat = controles.disque_non_chiffre()
    assert resultat.niveau == "alerte"
    controles.disque_non_chiffre()
    assert len(appels) == 1, "BitLocker n'est interrogé qu'une fois par heure"


def test_disque_chiffre_ne_dit_rien(settings, monkeypatch):
    settings.CONTROLE_DISQUE_ACTIF = True
    monkeypatch.setattr(disque, "avertissement_disque", lambda chemin: None)
    assert controles.disque_non_chiffre() is None


@pytest.mark.parametrize(
    "etat, niveau",
    [
        (service.EtatSauvegarde(), "alerte"),
        (service.EtatSauvegarde(destination=Path("X:/sauvegardes")), "alerte"),
        (
            service.EtatSauvegarde(
                destination=Path("X:/sauvegardes"), derniere_reussie=INSTANT - timedelta(days=1)
            ),
            "attention",
        ),
        (
            service.EtatSauvegarde(
                destination=Path("X:/sauvegardes"), derniere_reussie=INSTANT - timedelta(hours=1)
            ),
            None,
        ),
    ],
)
def test_sauvegarde_en_retard(monkeypatch, etat, niveau):
    monkeypatch.setattr(service, "lire_etat", lambda dossier: etat)
    resultat = controles.sauvegarde_en_retard()
    assert (resultat.niveau if resultat else None) == niveau
