"""Refonte du 01/01/2027 (D141) : hiérarchie Établissement › Patient › Acte, et demandes de
l'utilisatrice sur les fiches (données fictives)."""
from datetime import date

import pytest
from django.urls import reverse

from apps.referentiels.forms import medecins_du_lieu
from apps.referentiels.models import (ALD, Contact, ContactLieu, Lieu, ModeFacturation, Patient,
                                      TypeContact, TypeLieu)
from apps.socle import horloge

pytestmark = pytest.mark.django_db


@pytest.fixture
def ehpad():
    return Lieu.objects.create(nom_affichage="Résidence fictive des Essais", type=TypeLieu.EHPAD,
                               code_postal="99000")


@pytest.fixture
def patient(ehpad):
    return Patient.objects.create(nom="Testard", prenom="Hélène", lieu_de_vie=ehpad,
                                  date_naissance=date(1935, 4, 2))


def _page(client, url):
    reponse = client.get(url)
    assert reponse.status_code == 200
    return reponse.content.decode()


def _medecin(nom, lieu=None):
    medecin = Contact.objects.create(nom=nom, prenom="Fictif", type=TypeContact.MEDECIN)
    if lieu is not None:
        ContactLieu.objects.create(contact=medecin, lieu=lieu)
    return medecin


# --- Établissements ---------------------------------------------------------------------------


def test_liste_des_etablissements_et_des_domiciles(connecte, ehpad, patient):
    domicile = Lieu.objects.create(nom_affichage="Domicile fictif", type=TypeLieu.DOMICILE)
    Patient.objects.create(nom="Chezelle", prenom="Rose", lieu_de_vie=domicile)
    ferme = Lieu.objects.create(nom_affichage="Lieu fermé fictif")
    ferme.archiver()
    page = _page(connecte, reverse("referentiels:etablissements"))
    assert reverse("referentiels:lieu", args=[ehpad.pk]) in page and "1 patient" in page
    assert "Patients à domicile" in page and "CHEZELLE Rose" in page
    assert "Lieu fermé fictif" not in page
    assert "Lieu fermé fictif" in _page(connecte, reverse("referentiels:etablissements")
                                        + "?archives=1")
    # Recherche d'un patient : son établissement, et lui dessous ; fragment seul pour HTMX.
    fragment = connecte.get(reverse("referentiels:etablissements") + "?q=testard",
                            HTTP_HX_REQUEST="true").content.decode()
    assert "TESTARD Hélène" in fragment and "<html" not in fragment
    assert "Domicile fictif" not in fragment


def test_apres_la_connexion_on_arrive_sur_les_etablissements(settings):
    assert settings.LOGIN_REDIRECT_URL == "referentiels:etablissements"


def test_fil_d_ariane_et_onglets(connecte, ehpad, patient):
    page = _page(connecte, reverse("referentiels:lieu", args=[ehpad.pk]))
    assert 'aria-label="Où suis-je"' in page
    assert 'data-panneau="patients" >' in page and 'data-panneau="contacts" hidden' in page
    assert reverse("actes:demarrer", args=[patient.pk]) in page
    page = _page(connecte, reverse("referentiels:lieu", args=[ehpad.pk]) + "?onglet=contacts")
    assert 'data-panneau="patients" hidden' in page and 'data-panneau="contacts" >' in page
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    assert f'<a href="{reverse("referentiels:lieu", args=[ehpad.pk])}">' in page
    assert "Démarrer l'acte" in page and 'data-panneau="actes" >' in page


def test_creer_un_patient_dans_l_etablissement(connecte, ehpad):
    page = _page(connecte, reverse("referentiels:lieu", args=[ehpad.pk]))
    assert "Nouveau patient dans cet établissement" in page
    assert f'name="lieu_de_vie" value="{ehpad.pk}"' in page
    reponse = connecte.post(reverse("referentiels:creer_patient"),
                            {"nom": "Nouvelle", "prenom": "Rose", "lieu_de_vie": ehpad.pk})
    cree = Patient.objects.get(nom="Nouvelle")
    assert cree.lieu_de_vie == ehpad
    assert reponse.url == reverse("referentiels:patient", args=[cree.pk])


# --- Fiche du patient -------------------------------------------------------------------------


def test_medecin_traitant_seulement_ceux_de_l_etablissement(connecte, ehpad, patient):
    sur_place = _medecin("Surplace", ehpad)
    ailleurs = _medecin("Ailleurs")
    assert list(medecins_du_lieu(patient)) == [sur_place]
    url = reverse("referentiels:edition", args=["patient", patient.pk, "medecin_traitant"])
    assert connecte.post(url, {"medecin_traitant": ailleurs.pk},
                         HTTP_HX_REQUEST="true").status_code == 422
    assert connecte.post(url, {"medecin_traitant": sur_place.pk},
                         HTTP_HX_REQUEST="true").status_code == 200
    # Un médecin déjà choisi reste proposé, même s'il n'est plus rattaché.
    ContactLieu.objects.all().delete()
    patient.refresh_from_db()
    assert list(medecins_du_lieu(patient)) == [sur_place]
    # À domicile : aucun médecin ne se rattache à un domicile, tous sont proposés.
    domicile = Lieu.objects.create(nom_affichage="Domicile fictif", type=TypeLieu.DOMICILE)
    chez_lui = Patient.objects.create(nom="Chezlui", prenom="Jean", lieu_de_vie=domicile)
    assert set(medecins_du_lieu(chez_lui)) == {sur_place, ailleurs}


@pytest.mark.parametrize("mode, propose", [
    (ModeFacturation.ASSURANCE_MALADIE, True),
    (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, False),
    (ModeFacturation.ETABLISSEMENT_MENSUEL, False)])
def test_ald_non_proposee_quand_l_etablissement_paie(connecte, ehpad, patient, mode, propose):
    Lieu.objects.filter(pk=ehpad.pk).update(mode_facturation=mode)
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]) + "?onglet=fiche")
    assert (f"champ-referentiels-patient-{patient.pk}-ald\"" in page) is propose
    # Champs retirés de l'écran (les valeurs déjà saisies restent en base).
    assert f"-{patient.pk}-ald_date" not in page
    assert f"-{patient.pk}-mesure_protection" not in page


def test_deces_oui_non(connecte, patient, monkeypatch):
    monkeypatch.setattr(horloge, "aujourdhui", lambda: date(2027, 1, 1))
    url = reverse("referentiels:deces", args=[patient.pk])
    fiche = reverse("referentiels:patient", args=[patient.pk]) + "?onglet=fiche"
    assert f"-{patient.pk}-date_deces" not in _page(connecte, fiche)
    assert connecte.get(url).status_code == 405
    connecte.post(url, {"deces": "oui"})
    patient.refresh_from_db()
    assert patient.date_deces == date(2027, 1, 1)
    page = _page(connecte, fiche)
    # La date reste corrigeable : elle est reprise dans le courrier au notaire.
    assert f"-{patient.pk}-date_deces" in page and "Succession" in page
    assert "Démarrer l'acte" not in page
    connecte.post(url, {"deces": "n'importe quoi"})
    patient.refresh_from_db()
    assert patient.est_decede
    connecte.post(url, {"deces": "non"})
    patient.refresh_from_db()
    assert patient.date_deces is None


def test_deces_refuse_sur_un_patient_archive(connecte, patient):
    patient.archiver()
    connecte.post(reverse("referentiels:deces", args=[patient.pk]), {"deces": "oui"})
    patient.refresh_from_db()
    assert patient.date_deces is None


def test_types_de_contact_d_etablissement():
    libelles = dict(TypeContact.choices)
    for code in ("directeur", "directeur_adjoint", "medecin_coord", "hotesse_repas"):
        assert code in libelles
        assert len(code) <= Contact._meta.get_field("type").max_length
    assert ALD.INCONNUE in ALD.values
