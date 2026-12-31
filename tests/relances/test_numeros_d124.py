"""Tâches d'appel et numéros multiples (décision D124 du 22/11/2026) : la tâche d'appel
d'une relance affiche le numéro principal, puis les « Autres numéros » de la fiche ; un
portable parmi les autres numéros compte pour « Trouver le téléphone ou l'e-mail ».
Données fictives ; aucun envoi réel.
"""
from datetime import timedelta

import pytest
from django.urls import reverse

from apps.referentiels import telephones
from apps.relances import services
from apps.socle.models import Tache

from .test_etablissements import _site, emettre_etablissement  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

FIXE = "01 00 00 00 61"
NUIT = "01 00 00 00 62"
PORTABLE = "06 00 00 00 63"


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


def _etape_5(client) -> str:
    reponse = client.get(f"{reverse('relances:revue')}?etape=5")
    assert reponse.status_code == 200
    return reponse.content.decode()


def test_tache_d_appel_d_un_etablissement_tous_ses_numeros(emettre_etablissement,
                                                          avancer_jusqua, utilisateur,
                                                          connecte):
    lieu, entite = _site(adresse=False, telephone=FIXE)
    telephones.ajouter(lieu, NUIT, note="accueil de nuit")
    telephones.ajouter(lieu, PORTABLE, note="cadre de santé")
    facture = emettre_etablissement(lieu, entite, n=1)
    assert services.coordonnees_etablissement(facture).telephones == (FIXE, NUIT, PORTABLE)
    avancer_jusqua(facture, "relance_3")
    relance = services.preparer_relance(facture, "relance_3", [], utilisateur=utilisateur)
    tache = relance.tache_appel
    assert tache.type == Tache.Type.APPEL
    assert tache.champs_saisis["telephone"] == FIXE               # le principal d'abord
    assert tache.champs_saisis["telephones"] == [FIXE, NUIT, PORTABLE]
    page = _etape_5(connecte)
    positions = [page.index(f'href="tel:{n.replace(" ", "")}"') for n in (FIXE, NUIT, PORTABLE)]
    assert positions == sorted(positions)


def test_tache_d_appel_etablissement_sans_numero_principal(emettre_etablissement,
                                                          avancer_jusqua, utilisateur):
    lieu, entite = _site(adresse=False)
    telephones.ajouter(lieu, NUIT)
    facture = emettre_etablissement(lieu, entite, n=1)
    avancer_jusqua(facture, "relance_3")
    relance = services.preparer_relance(facture, "relance_3", [], utilisateur=utilisateur)
    assert relance.tache_appel.champs_saisis["telephone"] == NUIT
    assert not any(s.get("motif") == "telephone_manquant" for s in relance.signalements)


def test_tache_d_appel_du_payeur_portable_puis_autres(ancre, creer_acte, creer_patient,
                                                     creer_contact, emettre_et_envoyer,
                                                     avancer_jusqua, utilisateur, connecte):
    payeur = creer_contact(adresse=False)
    payeur.telephone_fixe = FIXE
    payeur.telephone_portable = PORTABLE
    payeur.save()
    telephones.ajouter(payeur, NUIT, note="travail")
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    avancer_jusqua(facture, "relance_3")
    relance = services.preparer_relance(facture, "relance_3", [payeur], utilisateur=utilisateur)
    saisis = relance.tache_appel.champs_saisis
    assert saisis["telephone"] == PORTABLE                     # portable, sinon fixe
    assert saisis["telephones"] == [PORTABLE, FIXE, NUIT]
    page = _etape_5(connecte)
    for numero in (PORTABLE, FIXE, NUIT):
        assert f'href="tel:{numero.replace(" ", "")}"' in page
    assert page.count('href="tel:0600000063"') == 1           # sans doublon


def test_portable_dans_les_autres_numeros_suffit_pour_la_regle_trouver(ancre, creer_contact):
    payeur = creer_contact(adresse=False)
    payeur.email = ""
    payeur.telephone_portable = ""
    payeur.save()
    assert not payeur.a_un_portable
    telephones.ajouter(payeur, PORTABLE)
    assert payeur.a_un_portable
    assert services.relance_sans_moyen_de_contact(payeur) is False
