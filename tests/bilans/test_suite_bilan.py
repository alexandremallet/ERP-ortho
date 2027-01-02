"""Suite du bilan (décisions D150, D151, D153) : facture et demande d'ordonnance en bas de la
page, bilan fait hors du logiciel. Données fictives."""
from datetime import date, timedelta

import pytest
from django.urls import reverse

from apps.actes.models import Acte, BasePriseEnCharge, EtatOrdonnance
from apps.bilans import services
from apps.bilans.models import Bilan, StatutBilan
from apps.documents.models import Envoi, StatutEnvoi
from apps.facturation.models import Facture, StatutFacture
from apps.ordonnances import demandes
from apps.ordonnances.models import DemandeMedecin, PointDemande, StatutDemande
from apps.referentiels.models import ContactPatient, ModeFacturation, RoleContact, TypeContact
from apps.socle.models import Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401

from .conftest import FauxPDF

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def generateurs(settings, cabinet):
    cabinet.iban = "FR7630006000011234567890189"
    cabinet.bic = "AGRIFRPP"
    cabinet.save()
    settings.BILANS_GENERATEUR_PDF = FauxPDF()
    settings.FACTURATION_GENERATEUR_PDF = FauxPDF()


@pytest.fixture
def payeur(patient, creer_contact):
    contact = creer_contact(TypeContact.AIDANT, email=True)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    return contact


def _page(client, bilan):
    reponse = client.get(reverse("bilans:bilan", args=[bilan.pk]))
    assert reponse.status_code == 200
    return reponse.content.decode()


def _bloc(page, ancre):
    bloc = page[page.index(f'id="{ancre}"'):]
    return bloc[:bloc.index("</section>")]


def _preparer(client, bilan):
    client.post(reverse("bilans:suite_facture", args=[bilan.pk]), {"action": "preparer"})
    return Facture.objects.get(statut=StatutFacture.BROUILLON)


def _envoyer(client, bilan, facture, adresse, **plus):
    return client.post(reverse("bilans:suite_facture", args=[bilan.pk]), {
        "action": "envoyer", "facture": facture.pk, "adresse": adresse,
        "confirmation": "oui", **plus}, follow=True).content.decode()


def _nouveau(acte, utilisateur):  # noqa: F811
    return services.creer_pour_acte(acte, utilisateur)


def test_facture_relue_puis_envoyee_depuis_le_bilan(connecte, acte, payeur, utilisateur):  # noqa: F811
    bilan = _nouveau(acte, utilisateur)
    page = _page(connecte, bilan)
    assert page.index('id="fiche"') < page.index('id="facture"') < page.index('id="ordonnance"')
    assert "Afficher la facture" in _bloc(page, "facture")
    assert Facture.objects.count() == 0  # afficher la page n'écrit rien
    facture = _preparer(connecte, bilan)
    bloc = _bloc(_page(connecte, bilan), "facture")
    assert "srcdoc" in bloc and payeur.email in bloc and "Envoyer la facture" in bloc
    assert Envoi.objects.count() == 0 and not facture.numero
    # Sans la case, rien.
    _envoyer(connecte, bilan, facture, payeur.email, confirmation="")
    assert Facture.objects.get().est_brouillon
    page = _envoyer(connecte, bilan, facture, payeur.email)
    facture.refresh_from_db()
    envoi = Envoi.objects.get()
    assert facture.statut == StatutFacture.ENVOYEE and envoi.statut == StatutEnvoi.ENVOYE
    assert envoi.adresse == payeur.email and facture.numero in page
    # Le message affiché avant l'envoi est celui qui est parti.
    assert envoi.objet in bloc
    # Double clic : un seul envoi.
    _envoyer(connecte, bilan, facture, payeur.email)
    assert Envoi.objects.count() == 1


def test_facture_adresse_changee_ou_dimanche_rien_ne_part(connecte, acte, payeur, utilisateur,  # noqa: F811
                                                          monkeypatch):
    bilan = _nouveau(acte, utilisateur)
    facture = _preparer(connecte, bilan)
    assert "a changé" in _envoyer(connecte, bilan, facture, "autre@exemple.invalid")
    monkeypatch.setattr("apps.socle.horloge.aujourdhui", lambda: date(2026, 3, 8))  # dimanche
    assert "dimanche" in _envoyer(connecte, bilan, facture, payeur.email)
    assert "Envoyer la facture" not in _bloc(_page(connecte, bilan), "facture")
    facture.refresh_from_db()
    assert facture.est_brouillon and Envoi.objects.count() == 0


def test_facture_sans_payeur_le_dit(connecte, acte, utilisateur):  # noqa: F811
    bilan = _nouveau(acte, utilisateur)
    facture = _preparer(connecte, bilan)
    assert "Aucun payeur" in _bloc(_page(connecte, bilan), "facture")
    assert "rien n" in _envoyer(connecte, bilan, facture, "")
    assert Facture.objects.get().est_brouillon


def test_facture_refaite_si_l_acte_a_change(connecte, acte, payeur, utilisateur):  # noqa: F811
    from apps.actes.services import enregistrer_acte

    bilan = _nouveau(acte, utilisateur)
    facture = _preparer(connecte, bilan)
    a = Acte.objects.get(pk=acte.pk)
    a.carte_vitale = False  # montant total au payeur
    enregistrer_acte(a)
    _envoyer(connecte, bilan, facture, payeur.email)
    assert Envoi.objects.count() == 0
    assert not Facture.objects.exclude(numero="").exists()


@pytest.fixture
def acte_etablissement(lieu, creer_patient, creer_acte, medecin):
    lieu.mode_facturation = ModeFacturation.ETABLISSEMENT_PAR_PATIENT
    lieu.email_facturation = "compta@exemple.invalid"
    lieu.save()
    acte = creer_acte(creer_patient(lieu, medecin_traitant=medecin),
                      etat_ordonnance=EtatOrdonnance.ABSENTE)
    assert acte.circuit == "A"
    return acte


def test_etablissement_par_patient_facture_puis_ordonnance(connecte, acte_etablissement,  # noqa: F811
                                                           utilisateur, medecin):
    """Bilan demandé en urgence dans un EHPAD qui paie : la facture part, puis l'ordonnance
    est demandée au médecin ; la demande reste ouverte jusqu'à sa réception."""
    acte = acte_etablissement
    bilan = _nouveau(acte, utilisateur)
    facture = _preparer(connecte, bilan)
    _envoyer(connecte, bilan, facture, "compta@exemple.invalid")
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ENVOYEE
    assert "Demander l'ordonnance" in _bloc(_page(connecte, bilan), "ordonnance")
    connecte.post(reverse("bilans:suite_ordonnance", args=[bilan.pk]))
    point = PointDemande.objects.get(acte=acte)
    assert point.hors_attente and point.demande_ordonnance
    demande = point.demande
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER  # rien n'est parti
    bloc = _bloc(_page(connecte, bilan), "ordonnance")
    assert "Confirmer et envoyer" in bloc and acte.patient.nom.upper() in bloc
    reponse = connecte.post(
        reverse("ordonnances:confirmer_envoi", args=[demande.pk, demande.envoi_id]),
        {"retour_bilan": bilan.pk})
    assert reponse.url == reverse("bilans:bilan", args=[bilan.pk]) + "#ordonnance"
    demande.refresh_from_db()
    assert demande.statut != StatutDemande.A_ENVOYER
    assert "J'ai reçu l'ordonnance" in _bloc(_page(connecte, bilan), "ordonnance")
    # Réception et contrôle, l'acte étant déjà facturé.
    from apps.ordonnances import services as service_ordonnances

    recue = demandes.recevoir_ordonnance_corrigee(point, b"%PDF-1.4\n%%EOF\n", nom="o.pdf",
                                                  utilisateur=utilisateur)
    for champ, valeur in (("date_ordonnance", acte.date + timedelta(days=1)),
                          ("signature_presente", True), ("prescripteur_identifie", True),
                          ("patient_identifie", True), ("libelle_conforme", True),
                          ("mention_a_domicile", True), ("zone_ald", "hors_ald")):
        if hasattr(recue, champ):
            setattr(recue, champ, valeur)
    recue.save()
    try:
        service_ordonnances.controler(recue, utilisateur)
    except service_ordonnances.ControleIncomplet as erreur:
        pytest.fail(str(erreur))
    point.refresh_from_db()
    assert not point.actif


def test_demande_ne_touche_pas_les_autres_medecins(acte, lieu, creer_patient, creer_acte,
                                                   creer_contact, utilisateur):  # noqa: F811
    autre = creer_contact(email=True)
    creer_acte(creer_patient(lieu, medecin_traitant=autre), prescripteur=autre,
               etat_ordonnance=EtatOrdonnance.ABSENTE)
    a = creer_acte(acte.patient, etat_ordonnance=EtatOrdonnance.ABSENTE,
                   prescripteur=acte.prescripteur)
    assert a.circuit == "E"
    demande = demandes.preparer_demande_de_l_acte(a, utilisateur)
    assert DemandeMedecin.objects.get() == demande and demande.medecin == acte.prescripteur
    assert demandes.preparer_demande_de_l_acte(a, utilisateur) == demande
    assert PointDemande.objects.count() == 1 and not PointDemande.objects.get().hors_attente


def test_ordonnance_conforme_ou_acces_direct_rien_a_demander(connecte, acte, utilisateur):  # noqa: F811
    bilan = _nouveau(acte, utilisateur)
    page = _page(connecte, bilan)
    assert "rien à demander" in _bloc(page, "ordonnance")
    Acte.objects.filter(pk=acte.pk).update(base_prise_en_charge=BasePriseEnCharge.ACCES_DIRECT)
    page = _page(connecte, bilan)
    assert "accès direct" in _bloc(page, "ordonnance")


def test_bilan_fait_hors_logiciel(connecte, acte, payeur, utilisateur):  # noqa: F811
    """Ancien bilan : trame vide, noté envoyé sans PDF ni message, facture possible."""
    bilan = _nouveau(acte, utilisateur)
    connecte.post(reverse("bilans:fait_hors_logiciel", args=[bilan.pk]))
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.ENVOYE and bilan.fait_hors_logiciel
    assert Envoi.objects.count() == 0
    assert not Tache.objects.filter(type=Tache.Type.CRBO, statut=Tache.Statut.A_FAIRE).exists()
    page = _page(connecte, bilan)
    assert "hors du logiciel" in page and 'id="envoi"' not in page
    assert connecte.get(reverse("bilans:liste")).status_code == 200
    facture = _preparer(connecte, bilan)
    _envoyer(connecte, bilan, facture, payeur.email)
    assert Facture.objects.get().statut == StatutFacture.ENVOYEE
    services.rouvrir(bilan, "Essai fictif", utilisateur)
    assert Bilan.objects.get(pk=bilan.pk).est_brouillon
    assert _page(connecte, bilan)


def test_sans_destinataire_un_envoi_parti_suffit(acte, medecin, utilisateur):  # noqa: F811
    bilan = _nouveau(acte, utilisateur)
    bilan.destinataire = None
    bilan.save()
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=FauxPDF())
    assert bilan.destinataire_id is None
    envoi = services.preparer_envoi(bilan, "email", destinataire=medecin)
    services.envoyer(bilan, envoi, utilisateur)
    assert Bilan.objects.get(pk=bilan.pk).statut == StatutBilan.ENVOYE
