"""Relances des factures d'établissement (brief §6.8 « Les relances suivent le calendrier
de la section 7 », §7 « Référence de paiement » règle 3) : même calendrier, destinataire
= e-mail de facturation de l'entité (à défaut du lieu), sans contact ; pas de SMS ; pas
de logique de décès ni de mesure de protection."""
import html
import zipfile
from datetime import date

import pytest

from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation import etablissements as etab
from apps.facturation import services as facturation
from apps.facturation.models import Facture, StatutFacture
from apps.paiements import rapprochement
from apps.paiements.models import LigneReleve
from apps.paiements.releves import importer_releve
from apps.referentiels.models import EntiteFacturation, Lieu, ModeFacturation, Patient, TypeLieu
from apps.relances import revue, services
from apps.relances.dossier import exporter_dossier
from apps.relances.models import ParametresRelances, Relance, StatutRelance
from apps.socle.models import Journal, Tache

from .conftest import NOTE_CLINIQUE, D, ofx, releve_neutre

pytestmark = pytest.mark.django_db

FEVRIER = (date(2026, 2, 1), date(2026, 2, 28))
EMAIL_EHPAD = "compta-ehpad@exemple.invalid"


def _site(mode=ModeFacturation.ETABLISSEMENT_MENSUEL, *, adresse=True, telephone=""):
    lieu = Lieu.objects.create(
        nom_affichage="Résidence des Essais", nom_simple="Essais", type=TypeLieu.EHPAD,
        code_postal="00000" if adresse else "", ville="Villefictive" if adresse else "",
        adresse_ligne1="2 avenue des Essais" if adresse else "",
        email_facturation="compta-site@exemple.invalid", mode_facturation=mode,
        km_aller_retour=D("30"), telephone=telephone,
    )
    entite = EntiteFacturation.objects.create(
        lieu=lieu, nom="EHPAD des Essais", email_facturation=EMAIL_EHPAD)
    return lieu, entite


@pytest.fixture
def emettre_etablissement(creer_acte, utilisateur, faux_pdf, cabinet):
    """Deux résidents, deux bilans en février ; facture émise puis envoyée à J0."""

    def _faire(lieu, entite, *, n=2) -> Facture:
        for i in range(n):
            resident = Patient.objects.create(
                nom=f"Resident{lieu.pk}{i}", prenom="Fictif", date_naissance=date(1935, 1, 1),
                lieu_de_vie=lieu, entite_facturation=entite)
            acte = creer_acte(resident, date=date(2026, 2, 24 + i), carte_vitale=False)
            assert acte.circuit in ("A", "B")
        factures = etab.preparer_brouillons_etablissement(lieu, *FEVRIER)
        resultat = []
        for brouillon in factures:
            facture = facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
            envoi = facturation.preparer_envoi(facture)
            facture = facturation.envoyer(facture, envoi, utilisateur)
            assert facture.statut == StatutFacture.ENVOYEE
            resultat.append(Facture.objects.get(pk=facture.pk))
        return resultat[0] if len(resultat) == 1 else resultat

    return _faire


@pytest.fixture
def mensuelle(emettre_etablissement):
    lieu, entite = _site()
    facture = emettre_etablissement(lieu, entite)
    assert facture.est_etablissement and facture.patient_id is None
    assert facture.reference_paiement == facture.numero
    return facture


def _due(facture):
    (due,) = [d for d in services.relances_dues() if d.facture.pk == facture.pk]
    return due


def _residents(facture):
    return [c.patient.nom for c in facture.creances.select_related("patient")]


def test_relance_1_a_j30_a_l_email_de_facturation_validee_par_lot(mensuelle, facture, horloge,
                                                                 utilisateur):
    horloge.jour(29)
    assert services.relances_dues() == []
    horloge.jour(30)
    assert {d.facture.pk for d in services.relances_dues()} == {mensuelle.pk, facture.pk}
    due = _due(mensuelle)
    assert due.etablissement and due.code == "relance_1" and due.montant == mensuelle.total
    (propose,) = due.destinataires
    assert propose.contact is None and propose.coche and propose.identifiant == services.ETABLISSEMENT
    assert propose.email == EMAIL_EHPAD and propose.nom == "EHPAD des Essais"
    assert propose.canaux_possibles == ("email",)
    assert due.destinataires_coches == [services.ETABLISSEMENT]

    relance = services.preparer_relance(mensuelle, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    (envoi,) = relance.envois.all()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    assert envoi.canal == CanalEnvoi.EMAIL and envoi.adresse == EMAIL_EHPAD
    assert envoi.destinataire is None and list(envoi.pieces.all()) == [mensuelle.document]
    assert mensuelle.numero in envoi.objet and mensuelle.numero in envoi.corps
    assert not any(nom in envoi.corps for nom in _residents(mensuelle))
    assert relance.destinataire_nom == "EHPAD des Essais"
    assert relance.destinataire_email == EMAIL_EHPAD
    assert not relance.destinataires.exists()

    rapport = services.valider_lot([relance], utilisateur)
    assert rapport.envoyees == [relance.pk]
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE


def test_pas_de_sms_ni_de_contact_pour_un_etablissement(mensuelle, horloge, creer_contact):
    parametres = ParametresRelances.charger()
    parametres.sms_actif = True
    parametres.save()
    horloge.jour(30)
    (propose,) = _due(mensuelle).destinataires
    assert "sms" not in propose.canaux_possibles + propose.autres_canaux
    with pytest.raises(services.DestinataireInvalide):
        services.preparer_relance(mensuelle, "relance_1", [creer_contact()])
    relance = services.preparer_relance(mensuelle, "relance_1", [], canaux=["email", "sms"])
    assert [e.canal for e in relance.envois.all()] == ["email"]
    assert {"contact": "etablissement", "canal": "sms",
            "motif": "sms_etablissement"} in relance.signalements


def test_arret_au_paiement_rapprochement_manuel(mensuelle, horloge, traiter_jour, utilisateur):
    for n in range(0, 50):
        horloge.jour(n)
        traiter_jour(mensuelle, valider=(n < 45))
    relance_2 = mensuelle.relances.get(etape="relance_2")
    assert relance_2.statut == StatutRelance.A_CONFIRMER

    horloge.jour(50)
    importer_releve(ofx([(date(2026, 4, 21), f"{mensuelle.total:.2f}",
                          f"VIR EHPAD FACT {mensuelle.numero}", "ETAB1")]),
                    nom="releve-etab.ofx", utilisateur=utilisateur)
    ligne = LigneReleve.objects.get(identifiant_banque="ETAB1")
    repartition = [(c, c.montant) for c in mensuelle.creances.all()]
    assert len(repartition) == 2
    rapprochement.rapprocher_manuellement(ligne, repartition, utilisateur)
    mensuelle.refresh_from_db()
    assert mensuelle.statut == StatutFacture.PAYEE
    relance_2.refresh_from_db()
    assert relance_2.statut == StatutRelance.ANNULEE and relance_2.motif_annulation == "paiement"
    assert all(e.statut == StatutEnvoi.ANNULE for e in relance_2.envois.all())
    for n in range(50, 96):
        horloge.jour(n)
        assert traiter_jour(mensuelle) == []


def test_arret_automatique_sans_utilisateur_trace(mensuelle, horloge, utilisateur):
    horloge.jour(30)
    relance = services.preparer_relance(mensuelle, "relance_1", [])
    services.arreter_apres_paiement(mensuelle)  # signal sans utilisateur
    (envoi,) = relance.envois.all()
    assert envoi.statut == StatutEnvoi.ANNULE
    entree = Journal.objects.get(action="envoi_annule", objet_id=envoi.pk)
    assert entree.utilisateur is None
    assert entree.detail["automatique"] is True and entree.detail["motif"] == "paiement"


def test_relance_3_courrier_a_l_adresse_figee_range_avec_le_lieu(mensuelle, avancer_jusqua,
                                                                pdf_relances, utilisateur):
    avancer_jusqua(mensuelle, "relance_3")
    due = _due(mensuelle)
    relance = services.preparer_relance(mensuelle, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur, generer_pdf=pdf_relances)
    (courrier,) = relance.envois.all()
    assert courrier.canal == CanalEnvoi.COURRIER_SIMPLE and courrier.destinataire is None
    assert courrier.adresse.splitlines()[0] == "EHPAD des Essais"
    assert courrier.adresse.splitlines()[-1] == "00000 VILLEFICTIVE"
    (piece,) = courrier.pieces.all()
    assert piece.lieu == mensuelle.lieu and piece.patient is None
    assert relance.tache_appel is None  # l'appel ne remplace le courrier que faute d'adresse
    lettre = html.unescape(pdf_relances.htmls[-1])
    assert "EHPAD des Essais" in lettre and mensuelle.numero in lettre
    assert not any(nom in lettre for nom in _residents(mensuelle))
    services.valider_lot([relance], utilisateur)


def test_relance_3_sans_adresse_tache_d_appel_au_telephone_du_lieu(emettre_etablissement,
                                                                  avancer_jusqua, utilisateur):
    lieu, entite = _site(adresse=False, telephone="01 00 00 00 42")
    facture = emettre_etablissement(lieu, entite, n=1)
    # Adresse figée incomplète (le nom du site seul) : aucun courrier possible.
    assert facture.destinataire_adresse.strip() == "Résidence des Essais"
    assert services.coordonnees_etablissement(facture).adresse_postale == ""
    avancer_jusqua(facture, "relance_3")
    relance = services.preparer_relance(facture, "relance_3", [], utilisateur=utilisateur)
    assert not relance.envois.exists()
    tache = relance.tache_appel
    assert tache.type == Tache.Type.APPEL and tache.cle == f"relance:{facture.pk}:appel"
    assert tache.champs_saisis["telephone"] == "01 00 00 00 42"
    assert tache.champs_saisis["lieu"] == lieu.pk
    assert "établissement" in tache.libelle
    services.valider_lot([relance], utilisateur)
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ENVOYEE


def test_mise_en_demeure_adressee_a_l_etablissement(mensuelle, avancer_jusqua, pdf_relances,
                                                   utilisateur, tmp_path):
    avancer_jusqua(mensuelle, "mise_en_demeure")
    due = _due(mensuelle)
    assert due.mise_en_demeure and due.destinataires[0].canaux_possibles == (
        "recommande_ar", "email")
    relance = services.preparer_mise_en_demeure(mensuelle, generer_pdf=pdf_relances)
    envois = {e.canal: e for e in relance.envois.all()}
    assert envois["recommande_ar"].adresse.splitlines()[0] == "EHPAD des Essais"
    assert envois["email"].adresse == EMAIL_EHPAD
    assert relance.document.lieu == mensuelle.lieu and relance.document.patient is None
    lettre = html.unescape(pdf_relances.htmls[-1])
    for mention in ("MISE EN DEMEURE", "EHPAD des Essais", "2 avenue des Essais",
                    mensuelle.numero, "au plus tard le"):
        assert mention in lettre
    with pytest.raises(services.MiseEnDemeureHorsLot):
        services.valider_lot([relance], utilisateur)
    relance = services.valider_mise_en_demeure(relance, utilisateur, confirmation=True)
    assert relance.statut == StatutRelance.ENVOYEE and relance.numero_suivi
    relance = services.enregistrer_avis_reception(relance, b"%PDF-1.4 avis", "Avis.pdf", utilisateur)
    assert relance.avis_reception.lieu == mensuelle.lieu

    chemin = exporter_dossier(mensuelle, tmp_path, utilisateur)
    with zipfile.ZipFile(chemin) as archive:
        noms = archive.namelist()
        contenus = b"".join(archive.read(n) for n in noms)
    assert "preuves.csv" in noms and "chronologie.txt" in noms
    assert any(n.startswith("relances/04-mise_en_demeure-lettre") for n in noms)
    assert "avis_reception/Avis.pdf" in noms
    assert NOTE_CLINIQUE.encode() not in contenus


def test_revue_avec_un_melange_de_factures(mensuelle, facture, horloge, utilisateur):
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "MIX")
    etat = revue.etat_revue()
    assert {d.facture.pk for d in etat.relances_proposables} == {mensuelle.pk, facture.pk}
    assert etat.etape(4).compteurs["relances_dues"] == 2
    revue.ouvrir_tache_revue()


def test_ni_deces_ni_mesure_de_protection_sur_une_facture_d_etablissement(
        emettre_etablissement, horloge, utilisateur):
    lieu, entite = _site(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    facture = emettre_etablissement(lieu, entite, n=1)
    assert facture.patient_id is not None  # circuit A : une facture par résident
    patient = facture.patient
    patient.mesure_protection = "tutelle"
    patient.date_deces = date(2026, 3, 20)
    patient.save()
    assert not Tache.objects.filter(cle=f"relance:{facture.pk}:deces").exists()
    assert not services.faits_de(facture).patient_decede
    assert services.destinataire_par_defaut(facture) is None
    horloge.jour(30)
    due = _due(facture)
    assert due.destinataires[0].contact is None
    assert facture.reference_paiement in services.preparer_relance(
        facture, "relance_1", [services.ETABLISSEMENT]).envois.get().objet
