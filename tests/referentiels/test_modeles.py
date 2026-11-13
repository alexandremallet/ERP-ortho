"""Modèles des référentiels (brief §6.1) — données entièrement fictives."""
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.referentiels.models import (
    ALD,
    Contact,
    ContactPatient,
    EntiteFacturation,
    Lieu,
    MesureProtection,
    ModeFacturation,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.referentiels.normalisation import chiffres, cle

pytestmark = pytest.mark.django_db


@pytest.fixture
def lieu():
    return Lieu.objects.create(
        nom_affichage="Résidence Les Tilleuls (fictive)",
        nom_simple="Les Tilleuls",
        type=TypeLieu.EHPAD,
        code_postal="99000",
    )


@pytest.fixture
def patient(lieu):
    return Patient.objects.create(
        nom="Testard", prenom="Odette", date_naissance=date(1935, 4, 2), lieu_de_vie=lieu
    )


def contact(nom, prenom="", type=TypeContact.AIDANT, **champs):
    return Contact.objects.create(nom=nom, prenom=prenom, type=type, **champs)


# --- Normalisation ----------------------------------------------------------


@pytest.mark.parametrize(
    "a, b",
    [
        ("Résidence  Les Tilleuls", "RESIDENCE LES-TILLEULS"),
        ("Éléonore", "eleonore"),
        ("  Dupont-Fictif ", "dupont fictif"),
    ],
)
def test_cle_ignore_accents_casse_et_ponctuation(a, b):
    assert cle(a) == cle(b)


def test_cle_vide():
    assert cle(None) == "" and cle("") == ""


def test_chiffres():
    assert chiffres("06 00 00 00 00") == "0600000000"


# --- Archivage, jamais de suppression ---------------------------------------


def test_un_lieu_s_archive_et_ne_se_supprime_pas(lieu):
    with pytest.raises(ValidationError):
        lieu.delete()
    with pytest.raises(ValidationError):
        Lieu.objects.all().delete()
    lieu.archiver()
    assert lieu.est_archive
    assert Lieu.objects.actifs().count() == 0
    assert Lieu.objects.archives().count() == 1
    lieu.desarchiver()
    assert Lieu.objects.actifs().count() == 1


def test_un_patient_ne_se_supprime_pas(patient):
    with pytest.raises(ValidationError):
        patient.delete()


# --- Lieux et entités ---------------------------------------------------------


def test_mode_de_facturation_par_defaut_assurance_maladie(lieu):
    assert lieu.mode_facturation == ModeFacturation.ASSURANCE_MALADIE
    assert not lieu.en_dotation_globale
    lieu.mode_facturation = ModeFacturation.ETABLISSEMENT_MENSUEL
    assert lieu.en_dotation_globale


def test_valeurs_alignees_sur_les_regles():
    from regles.circuits import ALDPatient, ModeFacturationLieu

    assert {m.value for m in ModeFacturationLieu} == set(ModeFacturation.values)
    assert {a.value for a in ALDPatient} == set(ALD.values)


def test_un_site_porte_plusieurs_entites(lieu):
    EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD")
    EntiteFacturation.objects.create(lieu=lieu, nom="SMR")
    assert lieu.entites.count() == 2
    with pytest.raises(IntegrityError), transaction.atomic():
        EntiteFacturation.objects.create(lieu=lieu, nom="SMR")


def test_entite_de_facturation_du_meme_lieu(patient):
    autre = Lieu.objects.create(nom_affichage="Autre site (fictif)")
    patient.entite_facturation = EntiteFacturation.objects.create(lieu=autre, nom="SMR")
    with pytest.raises(ValidationError):
        patient.full_clean()


def test_cle_de_rapprochement_du_lieu(lieu):
    doublon = Lieu(nom_affichage="LES TILLEULS", nom_simple="les tilleuls", code_postal="99000")
    assert doublon.calculer_cle() == lieu.cle_rapprochement


# --- Contacts -----------------------------------------------------------------


@pytest.mark.parametrize(
    "champ, valeur, valide",
    [
        ("rpps", "12345678901", True),
        ("rpps", "1234", False),
        ("adeli", "123456789", True),
        ("adeli", "12345678A", False),
    ],
)
def test_identifiants_du_prescripteur(champ, valeur, valide):
    c = Contact(nom="Fictif", type=TypeContact.MEDECIN, **{champ: valeur})
    if valide:
        c.full_clean()
    else:
        with pytest.raises(ValidationError):
            c.full_clean()


def test_coordonnees_d_un_payeur():
    assert not contact("Sanscoord").joignable_comme_payeur
    assert contact("Avecmail", email="payeur@exemple.invalid").joignable_comme_payeur
    assert contact(
        "Avecadresse", adresse_rue="1 rue Inventée", code_postal="99000", ville="Villefictive"
    ).joignable_comme_payeur


def test_coordonnees_d_un_medecin():
    assert not contact("Docsans", type=TypeContact.MEDECIN).joignable_comme_medecin
    assert contact(
        "Docapi", type=TypeContact.MEDECIN, adresse_apicrypt="doc@exemple.invalid"
    ).joignable_comme_medecin


def test_un_contact_se_rattache_a_plusieurs_lieux(lieu):
    autre = Lieu.objects.create(nom_affichage="Autre site (fictif)")
    c = contact("Coordo", type=TypeContact.IDEC)
    c.lieux.add(lieu, autre)
    assert c.lieux.count() == 2 and lieu.contacts.count() == 1


# --- Patients -------------------------------------------------------------------


def test_reference_de_paiement(patient):
    assert patient.reference == "TESTARD Odette"
    assert str(patient) == "TESTARD Odette"


def test_ald_inconnue_par_defaut(patient):
    assert patient.ald == ALD.INCONNUE


@pytest.mark.parametrize("nir, valide", [("", True), ("2" * 15, True), ("123", False), ("2" * 14 + "A", False)])
def test_numero_de_securite_sociale_facultatif_sur_15_chiffres(patient, nir, valide):
    patient.numero_securite_sociale = nir
    if valide:
        patient.full_clean()
    else:
        with pytest.raises(ValidationError):
            patient.full_clean()


def test_un_seul_payeur_par_defaut(patient):
    a = ContactPatient.objects.create(
        patient=patient, contact=contact("Payeurun"), role=RoleContact.PAYEUR, payeur_par_defaut=True
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        ContactPatient.objects.create(
            patient=patient,
            contact=contact("Payeurdeux"),
            role=RoleContact.PAYEUR,
            payeur_par_defaut=True,
        )
    b = ContactPatient.objects.create(
        patient=patient, contact=contact("Payeurdeux"), role=RoleContact.PAYEUR
    )
    b.definir_payeur_par_defaut()
    a.refresh_from_db()
    assert not a.payeur_par_defaut
    assert patient.payeur_par_defaut().nom == "Payeurdeux"


def test_un_contact_peut_tenir_plusieurs_roles(patient):
    c = contact("Fillefictive")
    ContactPatient.objects.create(patient=patient, contact=c, role=RoleContact.PAYEUR)
    ContactPatient.objects.create(patient=patient, contact=c, role=RoleContact.AIDANT)
    with pytest.raises(IntegrityError), transaction.atomic():
        ContactPatient.objects.create(patient=patient, contact=c, role=RoleContact.AIDANT)


def test_la_facture_va_au_payeur_par_defaut(patient):
    payeur = contact("Payeur")
    ContactPatient.objects.create(
        patient=patient, contact=payeur, role=RoleContact.PAYEUR, payeur_par_defaut=True
    )
    assert patient.destinataire_facture() == payeur


def test_sous_protection_la_facture_va_au_representant_legal(patient):
    payeur, tuteur = contact("Payeur"), contact("Tuteur", type=TypeContact.TUTEUR_CURATEUR)
    ContactPatient.objects.create(
        patient=patient, contact=payeur, role=RoleContact.PAYEUR, payeur_par_defaut=True
    )
    ContactPatient.objects.create(
        patient=patient, contact=tuteur, role=RoleContact.REPRESENTANT_LEGAL
    )
    patient.mesure_protection = MesureProtection.TUTELLE
    patient.save()
    assert patient.sous_protection
    assert patient.destinataire_facture() == tuteur


def test_sans_destinataire(patient):
    assert patient.destinataire_facture() is None


def test_cle_de_rapprochement_du_patient(patient):
    doublon = Patient(nom="TESTARD", prenom="odette", date_naissance=date(1935, 4, 2))
    assert doublon.calculer_cle() == patient.cle_rapprochement
    homonyme = Patient(nom="Testard", prenom="Odette", date_naissance=date(1940, 1, 1))
    assert homonyme.calculer_cle() != patient.cle_rapprochement


def test_un_lien_archive_ne_recoit_plus_les_factures(patient):
    from django.utils import timezone

    payeur, tuteur = contact("Payeur"), contact("Tuteur", type=TypeContact.TUTEUR_CURATEUR)
    lien_payeur = ContactPatient.objects.create(
        patient=patient, contact=payeur, role=RoleContact.PAYEUR, payeur_par_defaut=True
    )
    lien_tuteur = ContactPatient.objects.create(
        patient=patient, contact=tuteur, role=RoleContact.REPRESENTANT_LEGAL
    )
    patient.mesure_protection = MesureProtection.TUTELLE
    patient.save()
    assert patient.destinataire_facture() == tuteur

    lien_tuteur.archive_le = timezone.now()
    lien_tuteur.save()
    assert patient.representant_legal() is None
    assert patient.destinataire_facture() == payeur

    lien_payeur.archive_le = timezone.now()
    lien_payeur.save()
    assert patient.payeur_par_defaut() is None
    assert patient.destinataire_facture() is None


def test_ordre_des_moyens_de_contact_d_un_medecin():
    defaut = ["email", "apicrypt", "mssante", "courrier"]
    medecin = contact("Docordre", type=TypeContact.MEDECIN)
    assert medecin.canaux_ordonnes(defaut) == defaut
    medecin.canal_prefere = "apicrypt"
    assert medecin.canaux_ordonnes(defaut) == ["apicrypt", "email", "mssante", "courrier"]
    medecin.ordre_canaux = ["courrier", "email", "inconnu"]
    assert medecin.canaux_ordonnes(defaut) == ["courrier", "email", "apicrypt", "mssante"]


def test_notaire_de_la_succession(patient):
    assert patient.notaire() is None
    notaire = contact("Maitrefictif", type=TypeContact.NOTAIRE)
    ContactPatient.objects.create(patient=patient, contact=notaire, role=RoleContact.NOTAIRE)
    assert patient.notaire() == notaire
