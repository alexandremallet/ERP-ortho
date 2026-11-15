"""Fiches lues par l'assistant, créées seulement après relecture (décision D79) : homonymes
(accents, casse, RPPS), réutilisation d'une fiche existante, création puis rattachements,
« Tout accepter » qui les laisse de côté, écran de relecture. Données fictives ; aucun
appel au modèle (les fiches sont déposées directement, comme le font les compétences)."""
import json
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes.models import CanalDemande
from apps.assistant import essais
from apps.assistant import services as assistant
from apps.assistant.models import DemandeIA, Proposition, StatutProposition
from apps.referentiels import fiches_proposees as fiches
from apps.referentiels.models import (
    ALD,
    Contact,
    ContactLieu,
    ContactPatient,
    Lieu,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

NOM_TEMOIN = "Temoinfictif"  # ne doit jamais apparaître dans le journal


@pytest.fixture
def lieu(db):
    return Lieu.objects.create(nom_affichage="Résidence fictive des Saules",
                               type=TypeLieu.EHPAD, code_postal="00000", ville="Ville-Exemple")


@pytest.fixture
def autre_lieu(db):
    return Lieu.objects.create(nom_affichage="Clinique fictive du Parc", type=TypeLieu.CLINIQUE,
                               code_postal="00000")


@pytest.fixture
def patient(lieu):
    return Patient.objects.create(nom="Patientfictif", prenom="Jeanne", lieu_de_vie=lieu,
                                  date_naissance=date(1940, 2, 3), ald=ALD.INCONNUE)


@pytest.fixture
def demande(lieu):
    return dem.creer_demande(date=date(2026, 11, 2), canal=CanalDemande.EMAIL,
                             nom_patient_libre="INCONNUFICTIF Zoé", lieu=lieu)


def _contact(nom, prenom="", type_=TypeContact.IDEC, **autres):
    return Contact.objects.create(type=type_, nom=nom, prenom=prenom, **autres)


# --- Homonymes ----------------------------------------------------------------------------------


def test_homonymes_sans_accents_ni_casse_prenom_proche_d_abord(lieu):
    marie = _contact("Dupônt", "Marie")
    ContactLieu.objects.create(contact=marie, lieu=lieu)
    claire = _contact("DUPONT", "Claire", TypeContact.AIDANT, telephone_portable="06 00 00 00 01")
    compose = _contact("Dupont-Fictif", "M.")
    _contact("Durand", "Marie")
    archive = _contact("Dupont", "Marie")
    archive.archiver()
    trouves = fiches.homonymes_contact({"nom": "DUPONT", "prenom": "marie", "type": "idec"})
    objets = [h.objet for h in trouves]
    # Toutes les Mme DUPONT actives, la plus proche d'abord ; jamais une fiche archivée.
    assert objets[0] == marie and set(objets) == {marie, claire, compose}
    assert trouves[0].proche and trouves[0].raison == "même nom et même prénom"
    assert "Rattaché(e) à : Résidence fictive des Saules" in trouves[0].details
    h_claire = next(h for h in trouves if h.objet == claire)
    assert not h_claire.proche and "Téléphone : 06 00 00 00 01" in h_claire.details
    assert next(h for h in trouves if h.objet == compose).proche  # initiale « M. »


def test_homonymes_meme_rpps_certain_autre_rpps_ecarte():
    meme = _contact("Nomdifferent", "Alexis", TypeContact.MEDECIN, rpps="10101234567")
    autre = _contact("Regulfictif", "Alexis", TypeContact.MEDECIN, rpps="10101234999")
    sans = _contact("Regulfictif", "A.", TypeContact.MEDECIN)
    trouves = fiches.homonymes_contact({"nom": "REGULFICTIF", "prenom": "Alexis",
                                        "type": "medecin", "rpps": "1010 123 4567"})
    assert [h.objet for h in trouves] == [meme, sans]
    assert trouves[0].certain and trouves[0].raison == "même numéro RPPS"
    assert autre not in [h.objet for h in trouves]  # un autre RPPS : une autre personne


def test_prenom_proche():
    assert fiches.prenom_proche("A.", "Alexis") and fiches.prenom_proche("Héléne", "helene")
    assert fiches.prenom_proche("Alex", "Alexis")
    assert not fiches.prenom_proche("Claire", "Marie") and not fiches.prenom_proche("", "Marie")


def test_homonymes_patient_date_de_naissance(patient, lieu):
    autre = Patient.objects.create(nom="PATIENTFICTIF", prenom="Jeanne", lieu_de_vie=lieu,
                                   date_naissance=date(1950, 5, 6))
    trouves = fiches.homonymes_patient({"nom": "patientfictif", "prenom": "Jeanne",
                                        "date_naissance": "1940-02-03"})
    assert trouves[0].objet == patient and trouves[0].certain
    h_autre = next(h for h in trouves if h.objet == autre)
    assert h_autre.raison == "même nom, autre date de naissance" and not h_autre.proche
    assert "Né(e) le 03/02/1940" in trouves[0].details
    assert any(d.startswith("Vit à : Résidence fictive des Saules") for d in trouves[0].details)


# --- Dépôt et garde-fous --------------------------------------------------------------------


def _fiche_demandeur(demande, lieu, **valeurs):
    return fiches.proposer(
        "contact", {"type": TypeContact.IDEC, "nom": "Coordfictive", "prenom": "Alix",
                    **valeurs},
        objet=demande, cibles={"lieu": lieu.pk, "demande": demande.pk}, role="demandeur",
        explication="Personne qui a écrit l'e-mail.")


def test_proposer_rien_n_est_cree_et_une_seule_fiche_par_role(demande, lieu):
    avant = Contact.objects.count()
    premiere = _fiche_demandeur(demande, lieu)
    seconde = _fiche_demandeur(demande, lieu, prenom="Alexia")
    premiere.refresh_from_db()
    assert premiere.statut == StatutProposition.PERIMEE and seconde.ouverte
    assert Contact.objects.count() == avant
    assert seconde.champ == "fiche:contact:demandeur" and seconde.a_relire
    assert seconde.valeur_affichee == "COORDFICTIVE Alexia (IDEC)"
    assert seconde.demande.competence == fiches.CODE and seconde.demande.statut == "terminee"
    assert seconde.url_relecture == reverse("referentiels:fiche_a_relire", args=[seconde.pk])


def test_jamais_creee_sans_relecture(demande, lieu, utilisateur):
    proposition = _fiche_demandeur(demande, lieu)
    with pytest.raises(ValidationError, match="Relire la fiche"):
        assistant.accepter(proposition, utilisateur)
    erreurs = {}
    assert assistant.tout_accepter(demande, utilisateur, erreurs) == [] and not erreurs
    proposition.refresh_from_db()
    assert proposition.ouverte and not Contact.objects.exists()
    # Même avec le drapeau, il faut un geste de l'écran (créer ou reprendre).
    with pytest.raises(ValidationError, match="Relire la fiche"):
        assistant.accepter(proposition, utilisateur, relue=True)
    assert not Contact.objects.exists()


def test_le_bouton_accepter_generique_refuse(connecte, demande, lieu):
    essais.allumer()
    proposition = _fiche_demandeur(demande, lieu)
    reponse = connecte.post(reverse("assistant:accepter", args=[proposition.pk]),
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422 and "Relire la fiche" in reponse.content.decode()
    assert not Contact.objects.exists()


# --- Écran de relecture ---------------------------------------------------------------------


def test_ecran_formulaire_pre_rempli_et_homonymes(connecte, demande, lieu):
    deja = _contact("Coordfictive", "Alix")
    proposition = _fiche_demandeur(demande, lieu)
    html = connecte.get(reverse("referentiels:fiche_a_relire", args=[proposition.pk])).content.decode()
    assert 'value="Coordfictive"' in html and 'value="Alix"' in html
    assert '<option value="idec" selected>' in html
    assert "Déjà dans le logiciel ?" in html and "C'est cette personne" in html
    assert f'name="existant" value="{deja.pk}"' in html
    assert "Créer la fiche" in html and "Ignorer" in html
    assert "Résidence fictive des Saules" in html  # où la fiche sera rattachée


def test_creer_avec_les_valeurs_relues_puis_rattacher(connecte, demande, lieu):
    proposition = _fiche_demandeur(demande, lieu)
    url = reverse("referentiels:fiche_a_relire_creer", args=[proposition.pk])
    champs = {"fiche-type": TypeContact.IDEC, "fiche-nom": "Coordfictive",
              "fiche-prenom": "Alexia", "fiche-telephone_portable": "06 00 00 00 02",
              "fiche-email": "pas-une-adresse", "fiche-rpps": ""}
    reponse = connecte.post(url, champs)
    assert reponse.status_code == 422 and not Contact.objects.exists()
    reponse = connecte.post(url, {**champs, "fiche-email": "idec@exemple.invalid"})
    assert reponse.status_code == 302 and reponse["Location"] == reverse("actes:demande",
                                                                         args=[demande.pk])
    contact = Contact.objects.get()
    assert (contact.type, contact.nom, contact.prenom, contact.email) == (
        TypeContact.IDEC, "Coordfictive", "Alexia", "idec@exemple.invalid")
    assert ContactLieu.objects.filter(contact=contact, lieu=lieu).exists()
    demande.refresh_from_db()
    assert demande.demandeur == contact
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.CORRIGEE
    assert proposition.valeur_retenue["geste"] == "creer"


def test_c_est_cette_personne_reutilise_la_fiche(connecte, demande, lieu):
    deja = _contact("Coordfictive", "Alix")
    proposition = _fiche_demandeur(demande, lieu)
    reponse = connecte.post(reverse("referentiels:fiche_a_relire_reprendre",
                                    args=[proposition.pk]),
                            {"existant": deja.pk, "suite": "/dossiers/fiches-a-relire/"})
    assert reponse.status_code == 302 and reponse["Location"] == "/dossiers/fiches-a-relire/"
    assert Contact.objects.count() == 1
    demande.refresh_from_db()
    assert demande.demandeur == deja
    assert ContactLieu.objects.filter(contact=deja, lieu=lieu).exists()


def test_suite_externe_refusee(connecte, demande, lieu):
    proposition = _fiche_demandeur(demande, lieu)
    reponse = connecte.post(reverse("referentiels:fiche_a_relire_ignorer", args=[proposition.pk]),
                            {"suite": "https://exemple.invalid/"})
    assert reponse["Location"] == reverse("actes:demande", args=[demande.pk])
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.IGNOREE and not Contact.objects.exists()


def test_fiche_patient_creee_devient_le_patient_de_la_demande(connecte, demande, lieu,
                                                              autre_lieu):
    proposition = fiches.proposer(
        "patient", {"nom": "INCONNUFICTIF", "prenom": "Zoé", "date_naissance": "1938-04-05"},
        objet=demande, cibles={"lieu": lieu.pk, "demande": demande.pk}, role="patient")
    html = connecte.get(reverse("referentiels:fiche_a_relire", args=[proposition.pk])).content.decode()
    assert 'value="1938-04-05"' in html
    assert f'<option value="{lieu.pk}" selected>' in html  # lieu de vie proposé
    reponse = connecte.post(reverse("referentiels:fiche_a_relire_creer", args=[proposition.pk]), {
        "fiche-nom": "Inconnufictif", "fiche-prenom": "Zoé",
        "fiche-date_naissance": "1938-04-05", "fiche-lieu_de_vie": lieu.pk})
    assert reponse.status_code == 302
    nouveau = Patient.objects.get(nom="Inconnufictif")
    assert nouveau.lieu_de_vie == lieu and nouveau.date_naissance == date(1938, 4, 5)
    demande.refresh_from_db()
    assert demande.patient == nouveau


def test_fiche_patient_rapprochee_d_un_homonyme(connecte, demande, patient):
    proposition = fiches.proposer(
        "patient", {"nom": "PATIENTFICTIF", "prenom": "jeanne"}, objet=demande,
        cibles={"lieu": demande.lieu_id, "demande": demande.pk}, role="patient")
    html = connecte.get(reverse("referentiels:fiche_a_relire", args=[proposition.pk])).content.decode()
    assert "PATIENTFICTIF Jeanne" in html and "Né(e) le 03/02/1940" in html
    connecte.post(reverse("referentiels:fiche_a_relire_reprendre", args=[proposition.pk]),
                  {"existant": patient.pk})
    demande.refresh_from_db()
    assert demande.patient == patient and Patient.objects.count() == 1


def test_medecin_rattache_au_patient_seulement_si_vide(utilisateur, lieu, patient):
    traitant = _contact("Traitantfictif", "Paul", TypeContact.MEDECIN)
    patient.medecin_traitant = traitant
    patient.save()
    proposition = fiches.proposer(
        "contact", {"type": TypeContact.MEDECIN, "nom": "Regulfictif", "prenom": "Alexis",
                    "rpps": "10101234567"},
        objet=patient, cibles={"patient": patient.pk, "lieu": lieu.pk}, role="prescripteur")
    valeurs = {"type": "medecin", "nom": "Regulfictif", "prenom": "Alexis",
               "rpps": "10101234567"}
    assistant.accepter(proposition, utilisateur, {"geste": "creer", "valeurs": valeurs},
                       relue=True)
    medecin = Contact.objects.get(nom="Regulfictif")
    assert medecin.rpps == "10101234567"
    patient.refresh_from_db()
    assert patient.medecin_traitant == traitant           # déjà renseigné : inchangé
    assert patient.prescripteur_habituel == medecin       # vide : renseigné
    assert ContactLieu.objects.filter(contact=medecin, lieu=lieu).exists()
    assert "prescripteur habituel de PATIENTFICTIF Jeanne" in proposition.rattachements


def test_aidant_lie_au_patient_pas_a_l_ehpad(utilisateur, lieu, patient):
    proposition = fiches.proposer(
        "contact", {"type": TypeContact.AIDANT, "nom": "Famillefictive", "prenom": "Luc"},
        objet=patient, cibles={"patient": patient.pk, "lieu": lieu.pk}, role="demandeur")
    assistant.accepter(proposition, utilisateur, {"geste": "creer", "valeurs": {
        "type": "aidant", "nom": "Famillefictive", "prenom": "Luc"}}, relue=True)
    aidant = Contact.objects.get(nom="Famillefictive")
    assert ContactPatient.objects.filter(patient=patient, contact=aidant,
                                         role=RoleContact.AIDANT).exists()
    assert not ContactLieu.objects.filter(contact=aidant).exists()


def test_reprendre_une_fiche_archivee_refuse(utilisateur, demande, lieu):
    deja = _contact("Coordfictive", "Alix")
    deja.archiver()
    proposition = _fiche_demandeur(demande, lieu)
    with pytest.raises(ValidationError, match="n'existe plus ou est archivée"):
        assistant.accepter(proposition, utilisateur, {"geste": "reprendre", "id": deja.pk},
                           relue=True)
    proposition.refresh_from_db()
    assert proposition.ouverte


def test_journal_sans_nom(utilisateur, demande, lieu):
    proposition = _fiche_demandeur(demande, lieu, nom=NOM_TEMOIN)
    assistant.accepter(proposition, utilisateur, {"geste": "creer", "valeurs": {
        "type": "idec", "nom": NOM_TEMOIN, "prenom": "Alix"}}, relue=True)
    tout = json.dumps([[j.action, j.objet_type, j.detail] for j in Journal.objects.all()],
                      ensure_ascii=False)
    assert NOM_TEMOIN.lower() not in tout.lower()
    assert Journal.objects.filter(action="ia_fiche_proposee").exists()
    assert Journal.objects.filter(action="ia_fiche_relue", detail__geste="creer").exists()


# --- « À vérifier » et listes ------------------------------------------------------------------


def test_a_verifier_montre_la_fiche_et_tout_accepter_la_laisse(connecte, demande, lieu):
    essais.allumer()
    proposition = _fiche_demandeur(demande, lieu)
    html = connecte.get(reverse("assistant:a_verifier")).content.decode()
    assert "Relire la fiche" in html
    assert (reverse("referentiels:fiche_a_relire", args=[proposition.pk])
            + "?suite=/assistant/a-verifier/") in html.replace("%2F", "/")
    assert "Demande de bilan du 02/11/2026" in html
    proposition.refresh_from_db()
    assert proposition.ouverte


def test_liste_des_fiches_a_relire(connecte, demande, lieu):
    vide = connecte.get(reverse("referentiels:fiches_a_relire")).content.decode()
    assert "Aucune fiche à relire" in vide
    _fiche_demandeur(demande, lieu)
    html = connecte.get(reverse("referentiels:fiches_a_relire")).content.decode()
    assert "COORDFICTIVE Alix (IDEC)" in html and "Relire la fiche" in html


def test_adresses_sous_session_et_actions_en_post(client, connecte, demande, lieu):
    proposition = _fiche_demandeur(demande, lieu)
    for nom in ("fiche_a_relire_creer", "fiche_a_relire_reprendre", "fiche_a_relire_ignorer"):
        assert connecte.get(reverse(f"referentiels:{nom}", args=[proposition.pk])).status_code == 405
    connecte.logout()
    for url in (reverse("referentiels:fiches_a_relire"),
                reverse("referentiels:fiche_a_relire", args=[proposition.pk])):
        reponse = client.get(url)
        assert reponse.status_code == 302 and "connexion" in reponse["Location"]
    # Une proposition d'une autre compétence ne s'ouvre pas ici.
    autre = Proposition.objects.create(
        demande=DemandeIA.objects.create(competence="actes.demande_email"), champ="x",
        libelle="x", valeur={})
    assert connecte.get(reverse("referentiels:fiche_a_relire", args=[autre.pk])).status_code \
        in (302, 404)
