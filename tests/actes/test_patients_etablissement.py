"""Liste des patients d'un établissement : états, archivage, suppression définitive, et
« créer puis programmer la visite » (demandes du 01/01/2027) ; données fictives."""
from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes.models import Acte, CanalDemande, Demande, Nomenclature, StatutDemande, Visite
from apps.bilans import services as bilans
from apps.bilans.models import StatutBilan
from apps.referentiels import views
from apps.referentiels.models import Contact, ContactPatient, Patient, RoleContact, TypeContact
from apps.socle import horloge
from apps.socle.models import Journal
from tests.actes.conftest import CODE_BILAN
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db
JOUR = date(2026, 3, 2)


@pytest.fixture
def patient(grille, lieu, creer_patient):
    return creer_patient(lieu)


def _nomme(creer_patient, lieu, nom):
    cree = creer_patient(lieu)
    cree.nom = nom
    cree.save()
    return cree


def _page(client, url):
    reponse = client.get(url)
    assert reponse.status_code == 200
    return reponse.content.decode()


def _etats(lieu):
    return {p.nom: (p.etat_groupe, p.etat_detail) for p in views._patients_du_lieu(lieu)}


# --- États ------------------------------------------------------------------------------------


def test_etats_des_patients(grille, lieu, creer_patient, creer_acte, utilisateur, connecte):  # noqa: F811
    jamais_vu = _nomme(creer_patient, lieu, "Jamaisvu")
    attendu = _nomme(creer_patient, lieu, "Attendu")
    en_cours = _nomme(creer_patient, lieu, "Encours")
    envoye = _nomme(creer_patient, lieu, "Envoye")
    revu = _nomme(creer_patient, lieu, "Revu")
    archive = _nomme(creer_patient, lieu, "Archive")
    archive.archiver()
    demande = dem.creer_demande(date=JOUR, canal=CanalDemande.EMAIL, patient=attendu)
    dem.planifier([demande], JOUR + timedelta(days=7), lieu)
    bilans.creer_pour_acte(creer_acte(patient=en_cours, date=JOUR), utilisateur)
    for p in (envoye, revu):
        bilan = bilans.creer_pour_acte(creer_acte(patient=p, date=JOUR), utilisateur)
        type(bilan).objects.filter(pk=bilan.pk).update(statut=StatutBilan.ENVOYE)
    # Bilan envoyé, puis nouvelle demande : le patient redevient « à voir ».
    dem.creer_demande(date=JOUR, canal=CanalDemande.EMAIL, patient=revu)

    etats = _etats(lieu)
    assert etats[jamais_vu.nom] == ("a_voir", "pas de visite programmée")
    assert etats[attendu.nom] == ("a_voir", "visite programmée le 09/03/2026")
    assert etats[en_cours.nom] == ("en_cours", "compte rendu à terminer")
    assert etats[envoye.nom] == ("envoye", "bilan du 02/03/2026")
    assert etats[revu.nom] == ("a_voir", "visite à programmer")
    assert etats[archive.nom] == ("archives", "")

    page = _page(connecte, reverse("referentiels:lieu", args=[lieu.pk]))
    titres = [page.index(t) for t in ("À voir <", "Bilan à terminer ou à envoyer <",
                                      "Bilan réalisé et envoyé <", "Archivés <")]
    assert titres == sorted(titres)
    assert "Ouvrir le compte rendu" in page and "Programmer la visite" in page
    assert reverse("referentiels:supprimer_patient", args=[jamais_vu.pk]) in page


def test_acte_de_bilan_sans_compte_rendu(grille, lieu, creer_patient, creer_acte):
    p = _nomme(creer_patient, lieu, "Sanscr")
    creer_acte(patient=p, date=JOUR)
    assert _etats(lieu)[p.nom] == ("en_cours", "compte rendu à commencer")
    (ligne,) = views._patients_du_lieu(lieu)
    assert ligne.libelle_bilan == "Commencer le compte rendu"
    assert ligne.url_bilan == reverse("bilans:acte", args=[Acte.objects.get().pk])


# --- Archivage depuis la liste ----------------------------------------------------------------


def test_archiver_depuis_la_liste_revient_a_l_etablissement(connecte, patient):  # noqa: F811
    lieu_url = reverse("referentiels:lieu", args=[patient.lieu_de_vie_id])
    reponse = connecte.post(reverse("referentiels:archiver", args=["patient", patient.pk]),
                            {"retour": "lieu"})
    patient.refresh_from_db()
    assert patient.est_archive and reponse.url == lieu_url
    reponse = connecte.post(reverse("referentiels:desarchiver", args=["patient", patient.pk]),
                            {"retour": "lieu"})
    patient.refresh_from_db()
    assert not patient.est_archive and reponse.url == lieu_url
    # Sans « retour », comme avant : la fiche du patient.
    reponse = connecte.post(reverse("referentiels:archiver", args=["patient", patient.pk]))
    assert reponse.url == reverse("referentiels:patient", args=[patient.pk])


# --- Suppression définitive -------------------------------------------------------------------


def test_suppression_d_un_patient_sans_piece(connecte, patient):  # noqa: F811
    contact = Contact.objects.create(nom="Aidante", prenom="Fictive", type=TypeContact.AIDANT)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.AIDANT)
    attente = dem.creer_demande(date=JOUR, canal=CanalDemande.EMAIL, patient=patient)
    url = reverse("referentiels:supprimer_patient", args=[patient.pk])
    page = _page(connecte, url)
    assert "ne peut pas être annulée" in page and "1 contact" in page and "1 demande" in page
    assert Patient.objects.filter(pk=patient.pk).exists()  # la page seule ne supprime rien

    pk, lieu_pk = patient.pk, patient.lieu_de_vie_id
    reponse = connecte.post(url)
    assert reponse.url == reverse("referentiels:lieu", args=[lieu_pk])
    assert not Patient.objects.filter(pk=pk).exists()
    assert not ContactPatient.objects.exists() and Contact.objects.filter(pk=contact.pk).exists()
    attente.refresh_from_db()
    assert attente.statut == StatutDemande.ANNULEE and attente.patient_id is None
    assert attente.nom_patient_libre == "Patient supprimé"
    trace = Journal.objects.get(action="patient_supprime")
    assert trace.objet_id == pk and "Fictif" not in str(trace.detail)
    assert connecte.get(url).status_code == 404


def test_suppression_refusee_des_qu_une_piece_existe(connecte, patient, creer_acte):  # noqa: F811
    creer_acte(patient=patient, date=JOUR)
    url = reverse("referentiels:supprimer_patient", args=[patient.pk])
    page = _page(connecte, url)
    assert "ne peut pas être supprimé" in page and "1 acte" in page
    assert "Archiver ce patient" in page and "Supprimer définitivement</button>" not in page
    assert connecte.post(url).status_code == 409
    assert Patient.objects.filter(pk=patient.pk).exists() and Acte.objects.count() == 1
    with pytest.raises(ValidationError):
        views.supprimer_definitivement(patient, None)
    # Le modèle refuse toujours la suppression ordinaire.
    with pytest.raises(ValidationError):
        patient.delete()


def test_une_demande_en_attente_ne_retient_pas_le_patient(patient, creer_acte):
    assert views.obstacles_suppression(patient) == []
    dem.creer_demande(date=JOUR, canal=CanalDemande.EMAIL, patient=patient)
    assert views.obstacles_suppression(patient) == []
    # Une demande devenue un acte, elle, le retient (avec l'acte).
    demande = Demande.objects.get()
    Demande.objects.filter(pk=demande.pk).update(acte=creer_acte(patient=patient, date=JOUR))
    assert {"1 acte", "1 demande de bilan"} <= set(views.obstacles_suppression(patient))


def test_session_exigee_pour_supprimer(client, patient):
    url = reverse("referentiels:supprimer_patient", args=[patient.pk])
    assert client.post(url).status_code == 302
    assert Patient.objects.filter(pk=patient.pk).exists()


# --- Créer puis programmer la visite ----------------------------------------------------------


def test_creer_et_programmer_la_visite(connecte, grille, lieu, monkeypatch):  # noqa: F811
    monkeypatch.setattr(horloge, "aujourdhui", lambda: JOUR)
    page = _page(connecte, reverse("referentiels:lieu", args=[lieu.pk]))
    assert 'name="suite" value="programmer"' in page
    reponse = connecte.post(reverse("referentiels:creer_patient"),
                            {"nom": "Nouvelle", "prenom": "Rose", "lieu_de_vie": lieu.pk,
                             "suite": "programmer"})
    cree = Patient.objects.get(nom="Nouvelle")
    url = reverse("actes:programmer", args=[cree.pk])
    assert reponse.url == url
    page = _page(connecte, url)
    assert "Jour de la visite" in page and "Demande reçue par" in page

    assert connecte.post(url, {"canal": CanalDemande.EMAIL}).status_code == 422  # sans jour
    assert not Demande.objects.exists()
    jour = JOUR + timedelta(days=3)
    reponse = connecte.post(url, {"date": jour.isoformat(), "demi_journee": "matin",
                                  "canal": CanalDemande.TELEPHONE})
    assert reponse.url == reverse("referentiels:lieu", args=[lieu.pk])
    demande = Demande.objects.get()
    visite = Visite.objects.get()
    assert demande.patient == cree and demande.statut == StatutDemande.PLANIFIEE
    assert demande.date == JOUR and demande.canal == CanalDemande.TELEPHONE
    assert demande.nomenclature_prevue is None or isinstance(demande.nomenclature_prevue,
                                                             Nomenclature)
    assert demande.visite == visite and visite.date == jour and visite.lieu == lieu
    assert visite.demi_journee == "matin"
    # L'établissement liste la visite ; l'écran ne programme pas deux fois.
    page = _page(connecte, reverse("referentiels:lieu", args=[lieu.pk]))
    assert "Visite du" in page and "NOUVELLE Rose" in page and "Voir la visite" in page
    assert "Visite déjà programmée" in _page(connecte, url)
    connecte.post(url, {"date": jour.isoformat(), "canal": CanalDemande.EMAIL})
    assert Demande.objects.count() == 1


def test_un_deuxieme_patient_rejoint_la_meme_visite(connecte, grille, lieu, creer_patient):  # noqa: F811
    jour = JOUR + timedelta(days=3)
    for nom in ("Premier", "Second"):
        p = _nomme(creer_patient, lieu, nom)
        connecte.post(reverse("actes:programmer", args=[p.pk]),
                      {"date": jour.isoformat(), "canal": CanalDemande.EMAIL})
    assert Visite.objects.count() == 1 and Demande.objects.count() == 2


def test_programmer_quand_le_lieu_a_deja_des_actes(connecte, patient, creer_patient, creer_acte):  # noqa: F811
    """Panne du 01/01/2027 : l'acte habituel du lieu était passé par son identifiant."""
    acte = creer_acte(patient=creer_patient(patient.lieu_de_vie), date=JOUR)
    for p in (patient, creer_patient(patient.lieu_de_vie)):  # d'après l'acte, puis la demande
        reponse = connecte.post(reverse("actes:programmer", args=[p.pk]),
                                {"date": (JOUR + timedelta(days=3)).isoformat(),
                                 "canal": CanalDemande.EMAIL})
        assert reponse.status_code == 302
        assert Demande.objects.get(patient=p).nomenclature_prevue == acte.nomenclature


def test_programmer_reprend_la_demande_en_attente(connecte, patient):  # noqa: F811
    attente = dem.creer_demande(date=JOUR, canal=CanalDemande.REPONDEUR, patient=patient)
    url = reverse("actes:programmer", args=[patient.pk])
    assert "attend déjà un jour" in _page(connecte, url)
    connecte.post(url, {"date": (JOUR + timedelta(days=1)).isoformat(),
                        "canal": CanalDemande.REPONDEUR})
    attente.refresh_from_db()
    assert Demande.objects.count() == 1 and attente.statut == StatutDemande.PLANIFIEE


def test_la_suite_survit_a_l_alerte_d_homonyme(connecte, patient):  # noqa: F811
    donnees = {"nom": patient.nom, "prenom": patient.prenom,
               "lieu_de_vie": patient.lieu_de_vie_id, "suite": "programmer"}
    page = connecte.post(reverse("referentiels:creer_patient"), donnees).content.decode()
    assert "Existe peut-être déjà" in page and 'name="suite" value="programmer"' in page
    reponse = connecte.post(reverse("referentiels:creer_patient"),
                            {**donnees, "creer_quand_meme": "1"})
    assert "/programmer/" in reponse.url


def test_patient_archive_pas_de_programmation(connecte, patient):  # noqa: F811
    patient.archiver()
    reponse = connecte.post(reverse("actes:programmer", args=[patient.pk]),
                            {"date": JOUR.isoformat(), "canal": CanalDemande.EMAIL})
    assert reponse.url == reverse("referentiels:patient", args=[patient.pk])
    assert not Demande.objects.exists()


# --- Prévenir l'établissement (D149) ----------------------------------------------------------


def test_annonce_proposee_aux_infirmieres_et_a_la_direction(connecte, patient):  # noqa: F811
    from apps.referentiels.models import ContactLieu

    lieu = patient.lieu_de_vie
    type(lieu).objects.filter(pk=lieu.pk).update(email="")
    for nom, genre in (("Direction", TypeContact.DIRECTEUR), ("Ideb", TypeContact.INFIRMIERE),
                       ("Idea", TypeContact.INFIRMIERE), ("Docteur", TypeContact.MEDECIN),
                       ("Famille", TypeContact.AIDANT)):
        contact = Contact.objects.create(nom=nom, prenom="Fictif", type=genre,
                                         email=f"{nom.lower()}@exemple.invalid")
        ContactLieu.objects.create(contact=contact, lieu=lieu)
    connecte.post(reverse("actes:programmer", args=[patient.pk]),
                  {"date": (JOUR + timedelta(days=3)).isoformat(), "canal": CanalDemande.EMAIL})
    visite = Visite.objects.get()
    destinataires = dem.destinataires_annonce(visite)
    assert [d.adresse.split("@")[0] for d in destinataires] == ["idea", "ideb", "direction"]
    url = reverse("actes:annonce_visite", args=[visite.pk])
    assert "ideb@exemple.invalid" in _page(connecte, url)
    reponse = connecte.post(reverse("actes:preparer_annonce", args=[visite.pk]),
                            {"destinataire": destinataires[1].cle})
    assert "?envoi=" in reponse.url and "Confirmer et envoyer" in _page(connecte, reponse.url)
