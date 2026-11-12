"""Demandes de bilan et visites (brief §5 étapes 1-2, §6.2, §8 « Demande ») — services.

Données fictives : lieux, patients et contacts inventés, adresses en « .invalid ».
"""
import re
from datetime import date, datetime, timedelta, timezone as tz
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError

from apps.actes import demandes as dem
from apps.actes.models import (
    Acte,
    CanalDemande,
    Demande,
    Nomenclature,
    NoteSeance,
    ParametresDemandes,
    StatutDemande,
    Visite,
)
from apps.documents import envois
from apps.documents.models import StatutEnvoi
from apps.documents.stockage import ouvrir
from apps.ordonnances import services as services_ordonnances
from apps.ordonnances.models import Verdict
from apps.referentiels.models import (
    Contact,
    ContactLieu,
    ContactPatient,
    Lieu,
    ModeFacturation,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.referentiels.views import historique_patient
from apps.socle.models import ParametresCabinet, Tache

from .conftest import CODE_BILAN

pytestmark = pytest.mark.django_db

IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive pour les tests "
DATE_DEMANDE = date(2026, 3, 2)
DATE_VISITE = date(2026, 3, 12)
MOTIF_CLINIQUE = "Dysphagie fictive aux liquides"
NOTE_SECRETE = "Note confidentielle fictive"
DATE_JJ_MM_AAAA = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b")


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)
    return Path(settings.DATA_DIR)


@pytest.fixture(autouse=True)
def cabinet(db):
    parametres = ParametresCabinet.charger()
    parametres.nom = "Orthofictive"
    parametres.prenom = "Camille"
    parametres.save()
    return parametres


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    instant = datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: instant)
    return instant


@pytest.fixture
def bilan(grille) -> Nomenclature:
    return Nomenclature.objects.get(code=CODE_BILAN)


@pytest.fixture
def ehpad(creer_lieu) -> Lieu:
    lieu = creer_lieu(email="accueil-ehpad@exemple.invalid")
    return lieu


@pytest.fixture
def medecin(db) -> Contact:
    return Contact.objects.create(type=TypeContact.MEDECIN, nom="Docteurfictif", prenom="Dominique",
                                  email="dr.fictif@exemple.invalid")


@pytest.fixture
def idec(ehpad) -> Contact:
    contact = Contact.objects.create(type=TypeContact.IDEC, nom="Coordfictive", prenom="Alix",
                                     email="idec@exemple.invalid")
    ContactLieu.objects.create(contact=contact, lieu=ehpad)
    return contact


def _payeur(patient, email="famille@exemple.invalid") -> Contact:
    payeur = Contact.objects.create(type=TypeContact.AIDANT, nom="Payeurfictif", prenom="Claude",
                                    email=email)
    ContactPatient.objects.create(patient=patient, contact=payeur, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    return payeur


def _demande(**kwargs) -> Demande:
    valeurs = {"date": DATE_DEMANDE, "canal": CanalDemande.EMAIL, "motif": "Bilan de déglutition"}
    valeurs.update(kwargs)
    return dem.creer_demande(**valeurs)


def _controler(ordonnance, **cases):
    valeurs = {"signature_presente": True, "prescripteur_identifie": True,
               "patient_identifie": True, "libelle_conforme": True, "zone_ald": "hors_ald",
               "date_ordonnance": date(2026, 3, 1)}
    valeurs.update(cases)
    for champ, valeur in valeurs.items():
        setattr(ordonnance, champ, valeur)
    ordonnance.save()
    return services_ordonnances.controler(ordonnance)


# --- Saisie --------------------------------------------------------------------------


def test_demande_avec_patient_le_lieu_se_deduit_du_lieu_de_vie(ehpad, creer_patient, bilan, idec):
    patient = creer_patient(ehpad)
    demande = _demande(patient=patient, demandeur=idec, nomenclature_prevue=bilan)
    assert demande.lieu == ehpad
    assert demande.statut == StatutDemande.A_PLANIFIER
    assert demande.nom_patient_libre == ""
    assert demande.designation_patient == patient.reference
    assert "Fictif" not in str(demande)  # aucun nom dans la représentation (journaux)


def test_demande_sans_patient_identifie_garde_le_nom_donne(ehpad):
    demande = _demande(nom_patient_libre="Mme Inconnuefictive", lieu=ehpad)
    assert demande.patient is None and demande.lieu == ehpad
    assert demande.designation_patient == "Mme Inconnuefictive"
    with pytest.raises(ValidationError):
        _demande(lieu=ehpad)  # ni patient ni nom


def test_identifier_le_patient_plus_tard(ehpad, creer_patient):
    demande = _demande(nom_patient_libre="Monsieur X fictif")
    assert demande.lieu is None
    patient = creer_patient(ehpad)
    demande = dem.identifier_patient(demande, patient)
    assert demande.patient == patient and demande.lieu == ehpad


def test_ordonnance_importee_des_la_saisie_rangee_et_liee(ehpad, creer_patient, bilan, medecin):
    patient = creer_patient(ehpad)
    patient.prescripteur_habituel = medecin
    patient.save()
    demande = _demande(patient=patient, nomenclature_prevue=bilan)
    ordonnance = dem.importer_ordonnance(demande, IMAGE, extension=".png")
    demande.refresh_from_db()
    assert demande.ordonnance == ordonnance
    assert ordonnance.patient == patient and ordonnance.prescripteur == medecin
    assert ordonnance.nomenclature_prevue == bilan
    assert ordonnance.verdict == Verdict.A_CONTROLER
    assert ouvrir(ordonnance.document).read_bytes() == IMAGE  # original intact
    assert dem.etat_ordonnance(demande) == dem.EtatOrdonnanceDemande.A_CONTROLER
    with pytest.raises(dem.DemandeInvalide):
        dem.importer_ordonnance(demande, IMAGE, extension=".png")  # déjà une ordonnance


def test_pas_d_ordonnance_sans_patient_identifie(ehpad):
    demande = _demande(nom_patient_libre="Patient fictif", lieu=ehpad)
    with pytest.raises(dem.DemandeInvalide):
        dem.importer_ordonnance(demande, IMAGE, extension=".png")


def test_demande_dans_l_historique_du_patient_sans_motif(ehpad, creer_patient):
    patient = creer_patient(ehpad)
    demande = _demande(patient=patient, motif=MOTIF_CLINIQUE)
    elements = [e for e in historique_patient(patient) if "Demande" in e[1]]
    assert elements == [(DATE_DEMANDE, "Demande de bilan — à planifier",
                         f"/actes/demandes/{demande.pk}/")]


# --- Planification ---------------------------------------------------------------------


def test_choisir_un_jour_cree_une_seule_visite(ehpad, creer_lieu, creer_patient):
    d1 = _demande(patient=creer_patient(ehpad))
    d2 = _demande(patient=creer_patient(ehpad))
    visite = dem.planifier([d1], DATE_VISITE, ehpad)
    encore = dem.planifier([d2], DATE_VISITE, ehpad)
    assert encore == visite
    assert Visite.objects.filter(date=DATE_VISITE, lieu=ehpad).count() == 1
    for d in (d1, d2):
        d.refresh_from_db()
        assert d.statut == StatutDemande.PLANIFIEE and d.visite == visite
    autre = _demande(patient=creer_patient(creer_lieu()))
    with pytest.raises(dem.DemandeInvalide):
        dem.planifier([autre], DATE_VISITE, ehpad)  # autre lieu
    with pytest.raises(dem.DemandeInvalide):
        dem.planifier([d1], DATE_VISITE, ehpad)  # déjà planifiée


def test_deplacer_puis_remettre_a_planifier(ehpad, creer_patient):
    demande = _demande(patient=creer_patient(ehpad))
    premiere = dem.planifier([demande], DATE_VISITE, ehpad)
    demande = dem.deplacer(demande, DATE_VISITE + timedelta(days=7), None)
    assert demande.visite.date == DATE_VISITE + timedelta(days=7)
    assert Visite.objects.filter(pk=premiere.pk).exists()  # rien ne se supprime
    demande = dem.deplacer(demande, None, None)
    assert demande.statut == StatutDemande.A_PLANIFIER and demande.visite is None


# --- E-mail d'annonce -------------------------------------------------------------------


@pytest.fixture
def visite_annoncee(ehpad, creer_patient, bilan, medecin):
    """Trois patients : A payeur joignable sans ordonnance, B sans payeur ordonnance
    conforme, C non identifié ; D ordonnance non conforme."""
    a, b, d = creer_patient(ehpad), creer_patient(ehpad), creer_patient(ehpad)
    _payeur(a)
    _payeur(d)
    for p in (a, b, d):
        p.prescripteur_habituel = medecin
        p.save()
    da = _demande(patient=a, nomenclature_prevue=bilan, motif=MOTIF_CLINIQUE, note=NOTE_SECRETE)
    db = _demande(patient=b, nomenclature_prevue=bilan)
    _controler(dem.importer_ordonnance(db, IMAGE, extension=".png"))
    dc = _demande(nom_patient_libre="Mme Sansfiche", lieu=ehpad, nomenclature_prevue=bilan)
    dd = _demande(patient=d, nomenclature_prevue=bilan)
    _controler(dem.importer_ordonnance(dd, IMAGE, extension=".png"), signature_presente=False)
    visite = dem.planifier([da, db, dc, dd], DATE_VISITE, ehpad)
    return visite, {"a": a, "b": b, "d": d}


def _ligne(corps: str, debut: str) -> str:
    lignes = [l for l in corps.splitlines() if l.startswith(f"- {debut}")]
    assert len(lignes) == 1, (debut, corps)
    return lignes[0]


def test_annonce_liste_chaque_patient_et_ses_pieces(visite_annoncee, bilan):
    visite, p = visite_annoncee
    objet, corps = dem.composer_annonce(visite)
    assert "12/03/2026" in objet and visite.lieu.nom_affichage in objet
    intitule = f"« {bilan.libelle} »"

    ligne_a = _ligne(corps, p["a"].reference)
    assert "carte Vitale ou attestation de droits" in ligne_a
    assert intitule in ligne_a
    assert "réglera la facture" not in ligne_a  # payeur joignable : rien à demander

    ligne_b = _ligne(corps, p["b"].reference)
    assert "ordonnance reçue, merci" in ligne_b and intitule not in ligne_b
    assert "réglera la facture" in ligne_b  # aucun payeur : coordonnées demandées

    ligne_c = _ligne(corps, "Mme Sansfiche")
    assert "réglera la facture" in ligne_c and intitule in ligne_c

    ligne_d = _ligne(corps, p["d"].reference)
    assert "demande de correction" in ligne_d and intitule not in ligne_d

    assert corps.count("« à domicile »") == 1  # rappel général, une fois
    assert "Camille Orthofictive" in corps


def test_annonce_ne_demande_aucune_date_et_aucune_donnee_clinique(visite_annoncee):
    visite, p = visite_annoncee
    acte = dem.creer_acte(Demande.objects.get(patient=p["b"]))
    NoteSeance.objects.create(acte=acte, texte=NOTE_SECRETE)
    objet, corps = dem.composer_annonce(visite)
    assert DATE_JJ_MM_AAAA.findall(corps) == ["12/03/2026"]  # seule la date de la visite
    assert DATE_JJ_MM_AAAA.findall(objet) == ["12/03/2026"]
    for interdit in (MOTIF_CLINIQUE, NOTE_SECRETE, "dater", "datée", "date de l'ordonnance",
                     "né(e)"):
        assert interdit not in corps and interdit not in objet
    for patient in p.values():
        assert f"{patient.date_naissance:%d/%m/%Y}" not in corps


def test_pas_de_rappel_a_domicile_si_aucune_ordonnance_a_etablir(ehpad, creer_patient, bilan):
    demande = _demande(patient=creer_patient(ehpad), nomenclature_prevue=bilan)
    _controler(dem.importer_ordonnance(demande, IMAGE, extension=".png"))
    visite = dem.planifier([demande], DATE_VISITE, ehpad)
    assert "à domicile" not in dem.composer_annonce(visite)[1]


def test_dotation_globale_ni_vitale_ni_payeur(creer_lieu, creer_patient, bilan):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL, email="compta@exemple.invalid")
    visite = dem.planifier([_demande(patient=creer_patient(lieu), nomenclature_prevue=bilan)],
                           DATE_VISITE, lieu)
    corps = dem.composer_annonce(visite)[1]
    assert "carte Vitale" not in corps and "réglera la facture" not in corps
    assert bilan.libelle in corps


def test_rien_ne_part_sans_confirmation(visite_annoncee, idec, django_user_model):
    visite, _ = visite_annoncee
    cles = [d.cle for d in dem.destinataires_annonce(visite)]
    assert cles[0] == "lieu" and f"contact:{idec.pk}" in cles
    envoi = dem.preparer_annonce(visite, "lieu")
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    assert envoi.adresse == "accueil-ehpad@exemple.invalid"
    assert envoi.corps == dem.composer_annonce(visite)[1]
    with pytest.raises(envois.EnvoiNonConfirme):
        envois.expedier(envoi)
    utilisateur = django_user_model.objects.create_user("ortho-fictive", password="x-fictif-1")
    envoi = envois.expedier(envois.confirmer(envoi, utilisateur))
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    # Un nouvel aperçu remplace l'aperçu précédent encore à confirmer.
    premier = dem.preparer_annonce(visite, f"contact:{idec.pk}")
    second = dem.preparer_annonce(visite, f"contact:{idec.pk}")
    premier.refresh_from_db()
    assert premier.statut == StatutEnvoi.ANNULE and second.statut == StatutEnvoi.A_CONFIRMER
    with pytest.raises(dem.DemandeInvalide):
        dem.preparer_annonce(visite, "contact:999999")


def test_modele_de_l_annonce_modifiable(visite_annoncee):
    visite, p = visite_annoncee
    parametres = ParametresDemandes.charger()
    parametres.ligne_patient = "* {patient} — à préparer : {pieces}"
    parametres.full_clean()
    parametres.save()
    corps = dem.composer_annonce(visite)[1]
    assert f"* {p['a'].reference} — à préparer : " in corps
    parametres.ligne_patient = "* {patient} {date_naissance}"
    with pytest.raises(ValidationError) as erreur:
        parametres.full_clean()
    assert "ligne_patient" in erreur.value.message_dict
    parametres.ligne_patient = "{patient} {pieces"
    with pytest.raises(ValidationError):
        parametres.full_clean()


def test_domicile_pas_d_annonce_a_un_etablissement(db, creer_patient):
    domicile = Lieu.objects.create(nom_affichage="Domicile fictif", type=TypeLieu.DOMICILE,
                                   email="adresse-du-lieu@exemple.invalid", km_aller_retour=12)
    ContactLieu.objects.create(lieu=domicile, contact=Contact.objects.create(
        type=TypeContact.IDEC, nom="Ssiadfictive", email="ssiad@exemple.invalid"))
    patient = creer_patient(domicile)
    sans_email = Contact.objects.create(type=TypeContact.AIDANT, nom="Aidantfictif")
    visite = dem.planifier([_demande(patient=patient, demandeur=sans_email)], DATE_VISITE, domicile)
    assert dem.destinataires_annonce(visite) == []
    with pytest.raises(dem.DemandeInvalide):
        dem.preparer_annonce(visite, "lieu")
    aidant = Contact.objects.create(type=TypeContact.AIDANT, nom="Aidantemail",
                                    email="aidant@exemple.invalid")
    dem.planifier([_demande(patient=patient, demandeur=aidant)], DATE_VISITE, domicile)
    assert [d.adresse for d in dem.destinataires_annonce(visite)] == ["aidant@exemple.invalid"]


# --- De la demande à l'acte -----------------------------------------------------------------


def test_creer_l_acte_preremplit_et_rattache_l_ordonnance(ehpad, creer_patient, bilan, medecin):
    patient = creer_patient(ehpad)
    patient.prescripteur_habituel = medecin
    patient.save()
    demande = _demande(patient=patient, nomenclature_prevue=bilan)
    ordonnance = dem.importer_ordonnance(demande, IMAGE, extension=".png")
    with pytest.raises(dem.DemandeInvalide):
        dem.creer_acte(demande)  # pas encore planifiée
    visite = dem.planifier([demande], DATE_VISITE, ehpad)
    acte = dem.creer_acte(demande)
    assert (acte.patient, acte.nomenclature, acte.prescripteur, acte.visite, acte.date) == (
        patient, bilan, medecin, visite, DATE_VISITE)
    assert acte in ordonnance.actes.all()
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.REALISEE and demande.acte == acte
    with pytest.raises(dem.DemandeInvalide):
        dem.creer_acte(demande)  # une seule fois
    assert Acte.objects.filter(patient=patient).count() == 1


def test_creer_l_acte_exige_patient_et_acte_envisage(ehpad, creer_patient, grille):
    sans_patient = _demande(nom_patient_libre="Fictif sans fiche", lieu=ehpad)
    sans_acte = _demande(patient=creer_patient(ehpad))
    dem.planifier([sans_patient, sans_acte], DATE_VISITE, ehpad)
    for demande in (sans_patient, sans_acte):
        with pytest.raises(dem.DemandeInvalide):
            dem.creer_acte(demande)
    assert not Acte.objects.exists()


def test_annulation_avec_note_jamais_de_suppression(ehpad, creer_patient):
    demande = _demande(patient=creer_patient(ehpad))
    with pytest.raises(dem.DemandeInvalide):
        dem.annuler(demande, "  ")
    demande = dem.annuler(demande, "Patient hospitalisé, demande retirée par l'IDEC")
    assert demande.statut == StatutDemande.ANNULEE and demande.annulee_le is not None
    assert demande.note_annulation.startswith("Patient hospitalisé")
    with pytest.raises(ValidationError):
        demande.delete()
    with pytest.raises(ValidationError):
        Demande.objects.all().delete()
    with pytest.raises(dem.DemandeInvalide):
        dem.annuler(demande, "deux fois")


# --- Tâche des demandes anciennes ----------------------------------------------------------


def test_tache_des_demandes_anciennes(ehpad, creer_patient):
    patient = creer_patient(ehpad)
    ancienne = _demande(patient=patient, date=DATE_DEMANDE - timedelta(days=15))
    recente = _demande(patient=creer_patient(ehpad), date=DATE_DEMANDE - timedelta(days=3))
    assert dem.signaler_demandes_anciennes(DATE_DEMANDE) == 1
    assert dem.signaler_demandes_anciennes(DATE_DEMANDE) == 1  # idempotente
    taches = Tache.objects.filter(cle__startswith="demande:")
    assert taches.count() == 1
    tache = taches.get()
    assert tache.cle == f"demande:{ancienne.pk}:attente" and tache.type == Tache.Type.LIBRE
    assert tache.ouverte and tache.url_cible == f"/actes/demandes/{ancienne.pk}/"
    assert patient.nom not in tache.libelle and patient.prenom not in tache.libelle
    assert not Tache.objects.filter(cle=f"demande:{recente.pk}:attente").exists()

    dem.planifier([ancienne], DATE_VISITE, ehpad)
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    dem.signaler_demandes_anciennes(DATE_DEMANDE)
    assert Tache.objects.filter(cle__startswith="demande:", statut=Tache.Statut.A_FAIRE).count() == 0
    # Délai paramétrable.
    parametres = ParametresDemandes.charger()
    parametres.delai_attente_jours = 2
    parametres.save()
    assert dem.signaler_demandes_anciennes(DATE_DEMANDE) == 1
    assert Tache.objects.get(cle=f"demande:{recente.pk}:attente").ouverte
