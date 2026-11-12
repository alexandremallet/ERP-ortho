"""Coordonnées manquantes → tâches (brief §6.1, §6.11) — données entièrement fictives."""
from datetime import date

import pytest
from django.urls import reverse

from apps.referentiels import coordonnees
from apps.referentiels.models import Contact, ContactPatient, Lieu, Patient, RoleContact, TypeContact
from apps.socle import taches
from apps.socle.models import Tache

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def lieu():
    return Lieu.objects.create(nom_affichage="Résidence Fictive")


@pytest.fixture
def patient(lieu):
    return Patient.objects.create(nom="Patientfictif", prenom="Odette",
                                  date_naissance=date(1935, 4, 2), lieu_de_vie=lieu)


def _ouvertes(cle):
    return Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE)


def _payeur(patient, **champs):
    contact = Contact.objects.create(nom="Payeur", prenom="Fictif", type=TypeContact.AIDANT, **champs)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.PAYEUR)
    return contact


def _medecin(nom="Medecin", **champs):
    return Contact.objects.create(nom=nom, prenom="Fictif", type=TypeContact.MEDECIN, **champs)


# --- Payeur ---------------------------------------------------------------------------

def test_payeur_sans_coordonnees_ouvre_une_tache(patient):
    payeur = _payeur(patient)
    tache = _ouvertes(coordonnees.cle_payeur(payeur.pk)).get()
    assert tache.type == Tache.Type.COORDONNEES_MANQUANTES
    assert tache.url_cible == reverse("referentiels:contact", args=[payeur.pk])
    assert tache.objet_type == "referentiels.contact" and tache.objet_id == payeur.pk


def test_libelle_sans_nom_de_patient(patient):
    payeur = _payeur(patient)
    medecin = _medecin()
    patient.medecin_traitant = medecin
    patient.save()
    libelles = list(Tache.objects.values_list("libelle", flat=True))
    assert len(libelles) == 3
    for libelle in libelles:
        assert "patientfictif" not in libelle.lower() and "odette" not in libelle.lower()
    # Le payeur porte souvent le nom du patient : son nom ne figure pas non plus dans le
    # libellé ; la tâche mène à sa fiche.
    assert not any(str(payeur) in l for l in libelles)
    assert any("payeur" in l for l in libelles)


def test_payeur_par_defaut_sans_role_payeur_compte_aussi(patient):
    aidant = Contact.objects.create(nom="Aidant", prenom="Fictif")
    lien = ContactPatient.objects.create(patient=patient, contact=aidant, role=RoleContact.AIDANT)
    assert not _ouvertes(coordonnees.cle_payeur(aidant.pk)).exists()
    lien.definir_payeur_par_defaut()
    assert _ouvertes(coordonnees.cle_payeur(aidant.pk)).exists()


def test_payeur_joignable_pas_de_tache(patient):
    avec_mail = _payeur(patient, email="payeur@exemple.invalid")
    assert not Tache.objects.filter(cle=coordonnees.cle_payeur(avec_mail.pk)).exists()
    avec_adresse = Contact.objects.create(nom="Autre", prenom="Fictif", adresse_rue="1 rue Fictive",
                                          code_postal="99000", ville="Villefictive")
    ContactPatient.objects.create(patient=patient, contact=avec_adresse, role=RoleContact.PAYEUR)
    assert not Tache.objects.filter(cle=coordonnees.cle_payeur(avec_adresse.pk)).exists()


def test_e_mail_saisi_en_ligne_clot_la_tache(connecte, patient):
    payeur = _payeur(patient)
    cle = coordonnees.cle_payeur(payeur.pk)
    assert _ouvertes(cle).exists()
    url = reverse("referentiels:edition", args=["contact", payeur.pk, "email"])
    reponse = connecte.post(url, {"email": "payeur@exemple.invalid"}, **HX)
    assert reponse.status_code == 200
    assert not _ouvertes(cle).exists()
    assert Tache.objects.get(cle=cle).statut == Tache.Statut.FAITE
    # E-mail effacé : la tâche revient (une nouvelle, l'ancienne reste « faite »).
    connecte.post(url, {"email": ""}, **HX)
    assert _ouvertes(cle).count() == 1
    assert Tache.objects.filter(cle=cle).count() == 2


def test_tache_annulee_a_la_main_n_est_pas_rouverte(patient):
    payeur = _payeur(patient)
    cle = coordonnees.cle_payeur(payeur.pk)
    taches.clore(cle, statut=Tache.Statut.ANNULEE)
    payeur.save()
    assert not _ouvertes(cle).exists()


def test_idempotence(patient):
    payeur = _payeur(patient)
    payeur.save()
    payeur.save()
    coordonnees.verifier_contact(payeur)
    coordonnees.verifier_tout()
    assert Tache.objects.filter(cle=coordonnees.cle_payeur(payeur.pk)).count() == 1


def test_lien_retire_ou_contact_archive_clot_la_tache(patient):
    payeur = _payeur(patient)
    cle = coordonnees.cle_payeur(payeur.pk)
    payeur.archiver()
    assert not _ouvertes(cle).exists()
    payeur.desarchiver()
    assert _ouvertes(cle).exists()


def test_contact_archive_n_ouvre_pas_de_tache(patient):
    contact = Contact.objects.create(nom="Archive", prenom="Fictif")
    contact.archiver()
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.PAYEUR)
    assert not Tache.objects.filter(cle=coordonnees.cle_payeur(contact.pk)).exists()


def test_patient_archive_ne_compte_plus(patient):
    payeur = _payeur(patient)
    patient.archiver()
    assert not _ouvertes(coordonnees.cle_payeur(payeur.pk)).exists()


# --- Médecin ---------------------------------------------------------------------------

def test_medecin_sans_patient_pas_de_tache():
    medecin = _medecin()
    assert not Tache.objects.filter(objet_id=medecin.pk).exists()


def test_medecin_traitant_sans_e_mail_ni_apicrypt(connecte, patient):
    medecin = _medecin(telephone_secretariat="01 00 00 00 00")
    patient.medecin_traitant = medecin
    patient.save()
    tache = _ouvertes(coordonnees.cle_medecin(medecin.pk)).get()
    assert tache.type == Tache.Type.COORDONNEES_MANQUANTES

    page = connecte.get(reverse("referentiels:medecins_a_appeler")).content.decode()
    assert "Dr MEDECIN Fictif" in page
    assert 'href="tel:0100000000"' in page
    assert "1 patient" in page
    assert f'hx-post="/dossiers/edition/contact/{medecin.pk}/adresse_apicrypt/"' in page

    connecte.post(reverse("referentiels:edition", args=["contact", medecin.pk, "adresse_apicrypt"]),
                  {"adresse_apicrypt": "medecin.fictif@apicrypt.example"}, **HX)
    assert not _ouvertes(coordonnees.cle_medecin(medecin.pk)).exists()
    page = connecte.get(reverse("referentiels:medecins_a_appeler")).content.decode()
    assert "Dr MEDECIN Fictif" not in page


def test_prescripteur_habituel_compte_aussi(patient):
    medecin = _medecin(email="medecin@exemple.invalid")
    patient.prescripteur_habituel = medecin
    patient.save()
    assert not Tache.objects.filter(cle=coordonnees.cle_medecin(medecin.pk)).exists()
    assert _ouvertes(coordonnees.cle_adeli(medecin.pk)).get().type == Tache.Type.ADELI_MANQUANT


def test_adeli_manquant_puis_saisi(patient):
    medecin = _medecin(email="medecin@exemple.invalid")
    patient.medecin_traitant = medecin
    patient.save()
    cle = coordonnees.cle_adeli(medecin.pk)
    assert _ouvertes(cle).exists()
    medecin.adeli = "123456789"
    medecin.save()
    assert not _ouvertes(cle).exists()


def test_changer_de_medecin_clot_les_taches_de_l_ancien(patient):
    ancien, nouveau = _medecin(), _medecin(nom="Autre")
    patient.medecin_traitant = ancien
    patient.save()
    assert _ouvertes(coordonnees.cle_medecin(ancien.pk)).exists()
    patient.medecin_traitant = nouveau
    patient.save()
    assert not _ouvertes(coordonnees.cle_medecin(ancien.pk)).exists()
    assert _ouvertes(coordonnees.cle_medecin(nouveau.pk)).exists()


def test_tri_des_medecins_a_appeler(lieu):
    un, deux = _medecin(nom="Un"), _medecin(nom="Deux")
    Patient.objects.create(nom="A", prenom="Fictif", lieu_de_vie=lieu, medecin_traitant=un)
    Patient.objects.create(nom="B", prenom="Fictif", lieu_de_vie=lieu, medecin_traitant=deux,
                           prescripteur_habituel=deux)
    Patient.objects.create(nom="C", prenom="Fictif", lieu_de_vie=lieu, prescripteur_habituel=deux)
    liste = list(coordonnees.medecins_a_appeler())
    assert [(m.nom, m.nb_patients) for m in liste] == [("Deux", 2), ("Un", 1)]


def test_verifier_tout_rattrape_les_ecritures_sans_signal(patient):
    contact = Contact.objects.create(nom="Silencieux", prenom="Fictif")
    ContactPatient.objects.bulk_create([ContactPatient(patient=patient, contact=contact,
                                                       role=RoleContact.PAYEUR)])
    assert not Tache.objects.filter(cle=coordonnees.cle_payeur(contact.pk)).exists()
    coordonnees.verifier_tout()
    assert _ouvertes(coordonnees.cle_payeur(contact.pk)).exists()
