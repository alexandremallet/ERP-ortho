"""Critère du brief §12, lot 4 : sur un relevé fictif, chaque virement nominatif trouve sa
facture et un virement CPAM groupé sa combinaison ; rien n'est rapproché sans validation."""
import json
from datetime import date, datetime, timezone as tz

import pytest
from django.urls import reverse

from apps.facturation import etablissements as etab
from apps.facturation.models import (
    Creance,
    ParametresFacturation,
    StatutCreance,
    StatutFacture,
)
from apps.facturation.services import emettre, preparer_brouillons
from apps.paiements import rapprochement, soldes
from apps.referentiels.models import EntiteFacturation, ModeFacturation, Patient
from apps.paiements.models import LigneReleve, ModePaiement, Paiement, StatutLigne
from apps.paiements.releves import importer_releve
from apps.paiements.signals import paiement_rapproche
from apps.socle.models import Journal, Tache

from .conftest import D, creance_cpam, creance_payeur, montant_ofx, ofx

pytestmark = pytest.mark.django_db


@pytest.fixture
def scenario(actes_d, facturer, lieu, creer_acte, creer_patient):
    ancre, actes = actes_d
    # Une autre créance CPAM, plus récente, qui ne doit pas entrer dans la combinaison.
    autre = creer_acte(creer_patient(lieu), date=date(2026, 3, 1))
    factures = [facturer(a) for a in actes]
    patient_1 = actes[0].patient
    payeur_2 = creance_payeur(actes[1]).payeur
    cpam = [creance_cpam(ancre), creance_cpam(actes[0]), creance_cpam(actes[1])]
    total_cpam = sum((c.montant for c in cpam), D("0"))
    contenu = ofx([
        (date(2026, 3, 9), "35.35", f"VIR SEPA {patient_1.nom.upper()} {patient_1.prenom.upper()}", "T1"),
        (date(2026, 3, 9), "35.35", f"VIR SEPA M OU MME {payeur_2.nom.upper()}", "T2"),
        (date(2026, 3, 10), "35.35", f"VIREMENT REF {factures[2].numero}", "T3"),
        (date(2026, 3, 11), montant_ofx(total_cpam), "VIR CPAM DU FICTIF REMB SOINS", "T4"),
        (date(2026, 3, 12), "12.34", "VIR SANS RAPPORT", "T5"),
        (date(2026, 3, 12), "-50.00", "PRLV ABONNEMENT", "T6"),
    ])
    rapport = importer_releve(contenu, nom="releve.ofx")
    lignes = {l.identifiant_banque: l for l in LigneReleve.objects.all()}
    return {"actes": actes, "factures": factures, "cpam": cpam, "autre": autre,
            "lignes": lignes, "rapport": rapport, "ancre": ancre}


def test_import_ne_rapproche_rien(scenario):
    rapport = scenario["rapport"]
    assert (rapport.lues, rapport.nouvelles, rapport.deja_connues, rapport.ignorees) == (6, 6, 0, 1)
    lignes = scenario["lignes"]
    assert lignes["T6"].statut == StatutLigne.IGNOREE
    assert all(lignes[t].statut == StatutLigne.A_RAPPROCHER for t in ("T1", "T2", "T3", "T4", "T5"))
    # Propositions calculées : rien n'est rapproché sans validation.
    en_attente = rapprochement.propositions_en_attente()
    assert len(en_attente) == 5
    assert not Paiement.objects.exists()
    assert not Creance.objects.exclude(statut=StatutCreance.OUVERTE).exists()
    assert all(f.statut == StatutFacture.EMISE for f in scenario["factures"])


def test_chaque_virement_nominatif_trouve_sa_facture(scenario):
    lignes, actes, factures = scenario["lignes"], scenario["actes"], scenario["factures"]
    for fitid, i in (("T1", 0), ("T2", 1), ("T3", 2)):
        (premiere, *_) = rapprochement.propositions(lignes[fitid])
        assert premiere.type == "directe"
        assert [c.pk for c in premiere.creances] == [creance_payeur(actes[i]).pk]
        assert premiere.factures == (factures[i],)
        assert premiere.total == D("35.35")
        assert actes[i].patient.nom not in premiere.explication


def test_virement_cpam_groupe_trouve_sa_combinaison(scenario):
    (proposition,) = rapprochement.propositions(scenario["lignes"]["T4"])
    assert proposition.type == "cpam_groupee"
    assert [c.pk for c in proposition.creances] == [c.pk for c in scenario["cpam"]]
    assert proposition.total == scenario["lignes"]["T4"].montant


def test_ligne_sans_correspondance_reste_a_expliquer(scenario):
    ligne = scenario["lignes"]["T5"]
    assert rapprochement.propositions(ligne) == []
    assert ligne in rapprochement.lignes_a_expliquer()
    ligne = rapprochement.classer_a_expliquer(ligne, "à demander à la banque")
    assert ligne.statut == StatutLigne.A_EXPLIQUER
    assert ligne in rapprochement.lignes_a_expliquer()


def test_validation_solde_les_creances_et_paie_les_factures(scenario, utilisateur):
    recus = []

    def recepteur(sender, facture, **kwargs):
        recus.append(facture.pk)

    paiement_rapproche.connect(recepteur)
    try:
        lignes = scenario["lignes"]
        for fitid in ("T1", "T2", "T3", "T4"):
            (premiere, *_) = rapprochement.propositions(lignes[fitid])
            rapprochement.valider(lignes[fitid], premiere, utilisateur)
    finally:
        paiement_rapproche.disconnect(recepteur)

    for facture in scenario["factures"]:
        facture.refresh_from_db()
        assert facture.statut == StatutFacture.PAYEE and facture.payee_le
        assert soldes.solde_facture(facture) == 0
    assert sorted(recus) == sorted(f.pk for f in scenario["factures"])  # une fois chacune
    for acte in scenario["actes"]:
        assert creance_payeur(acte).statut == StatutCreance.SOLDEE
    for creance in scenario["cpam"]:
        creance.refresh_from_db()
        assert creance.statut == StatutCreance.SOLDEE
    assert creance_cpam(scenario["autre"]).statut == StatutCreance.OUVERTE
    assert creance_cpam(scenario["actes"][2]).statut == StatutCreance.OUVERTE
    for fitid in ("T1", "T2", "T3", "T4"):
        lignes[fitid].refresh_from_db()
        assert lignes[fitid].statut == StatutLigne.RAPPROCHEE
    assert lignes["T5"].statut == StatutLigne.A_RAPPROCHER
    cpam = Paiement.objects.get(ligne_releve=lignes["T4"])
    assert cpam.mode == ModePaiement.CPAM and cpam.payeur is None
    assert cpam.allocations.count() == 3
    direct = Paiement.objects.get(ligne_releve=lignes["T1"])
    assert direct.mode == ModePaiement.VIREMENT
    assert direct.payeur == creance_payeur(scenario["actes"][0]).payeur
    # Une ligne rapprochée ne se propose plus et ne se valide pas deux fois.
    assert rapprochement.propositions(lignes["T1"]) == []
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.valider(lignes["T1"], [creance_payeur(scenario["actes"][0])], utilisateur)


def test_journal_et_taches_sans_nom_de_patient(scenario, utilisateur):
    lignes = scenario["lignes"]
    for fitid in ("T1", "T4"):
        (premiere, *_) = rapprochement.propositions(lignes[fitid])
        rapprochement.valider(lignes[fitid], premiere, utilisateur)
    noms = {a.patient.nom for a in (*scenario["actes"], scenario["ancre"], scenario["autre"])}
    noms |= {c.payeur.nom for c in Creance.objects.filter(payeur__isnull=False)}
    for entree in Journal.objects.all():
        texte = json.dumps(entree.detail, default=str)
        assert not any(nom in texte for nom in noms), entree.action
    for tache in Tache.objects.all():
        assert not any(nom in tache.libelle for nom in noms)


# --- Facture qui porte plusieurs actes : le virement paie la facture, pas l'acte --------


@pytest.fixture
def recus():
    liste = []

    def recepteur(sender, facture, **kwargs):
        liste.append(facture.pk)

    paiement_rapproche.connect(recepteur)
    yield liste
    paiement_rapproche.disconnect(recepteur)


@pytest.fixture
def facture_mensuelle(creer_lieu, creer_acte, cabinet, utilisateur, faux_pdf, horloge):
    """Facture mensuelle d'établissement de deux actes (deux résidents, deux visites)."""
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL, km=D("30"))
    EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD Rapprochement Fictif")
    for n, jour in enumerate((date(2026, 3, 1), date(2026, 3, 2)), start=1):
        resident = Patient.objects.create(nom=f"Residentfictif{n}", prenom=f"Prenom{n}",
                                          date_naissance=date(1935, 2, n), lieu_de_vie=lieu)
        acte = creer_acte(resident, date=jour, carte_vitale=False)
        assert acte.circuit == "B"
    horloge.instant = datetime(2026, 4, 2, 9, 0, tzinfo=tz.utc)
    (brouillon,) = etab.preparer_brouillons_etablissement(lieu, date(2026, 3, 1), date(2026, 3, 31))
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert Creance.objects.filter(facture=facture).count() == 2
    return facture


@pytest.fixture
def facture_regroupee(lieu, ancrer, creer_acte, creer_patient, cabinet, utilisateur, faux_pdf):
    """Facture du ticket modérateur d'un patient qui regroupe deux actes (70,70 €)."""
    parametres = ParametresFacturation.charger()
    parametres.regroupement_jours = 7
    parametres.save()
    patient = creer_patient(lieu)
    for jour in (date(2026, 3, 1), date(2026, 3, 2)):
        ancrer(lieu, jour)  # l'ancre ALD porte le déplacement
        creer_acte(patient, date=jour)
    (brouillon,) = preparer_brouillons(patient=patient)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert facture.total == D("70.70")
    assert Creance.objects.filter(facture=facture, debiteur="payeur").count() == 2
    return facture


def _ligne(libelle, montant, fitid="FE1", jour=date(2026, 4, 8)):
    importer_releve(ofx([(jour, montant_ofx(montant), libelle, fitid)]), nom=f"releve-{fitid}.ofx")
    return LigneReleve.objects.get(identifiant_banque=fitid)


def _facture_entiere(ligne):
    return [p for p in rapprochement.propositions(ligne) if p.type == rapprochement.TYPE_FACTURE]


def test_facture_mensuelle_proposee_par_son_numero_puis_validee(facture_mensuelle, utilisateur,
                                                              recus):
    facture = facture_mensuelle
    ligne = _ligne(f"VIR EHPAD FACTURE {facture.numero}", facture.total)
    (premiere, *_) = rapprochement.propositions(ligne)
    assert premiere.type == "facture_entiere"
    assert premiere.factures == (facture,) and premiere.facture == facture
    assert premiere.total == facture.total == ligne.montant
    assert {c.pk for c in premiere.creances} == set(
        Creance.objects.filter(facture=facture).values_list("pk", flat=True))
    assert premiere.explication == (
        f"Même montant que la facture n° {facture.numero} ; numéro de facture dans le libellé")
    assert premiere.identifiant.startswith("facture_entiere:")
    # Rien n'est rapproché sans validation.
    assert not Paiement.objects.exists()
    assert not Creance.objects.filter(facture=facture).exclude(statut=StatutCreance.OUVERTE).exists()
    assert ligne not in rapprochement.lignes_a_expliquer()

    paiement = rapprochement.valider(ligne, premiere, utilisateur)
    assert Paiement.objects.count() == 1
    assert paiement.allocations.count() == 2
    assert paiement.mode == ModePaiement.VIREMENT and paiement.payeur is None
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE and soldes.solde_facture(facture) == 0
    assert set(Creance.objects.filter(facture=facture).values_list("statut", flat=True)) == {
        StatutCreance.SOLDEE}
    assert recus == [facture.pk]  # le signal part une fois pour la facture
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.RAPPROCHEE
    assert Journal.objects.filter(action="ligne_rapprochee", objet_id=ligne.pk,
                                  detail__type="facture_entiere").exists()


def test_facture_mensuelle_proposee_par_le_nom_de_l_entite(facture_mensuelle):
    ligne = _ligne("VIR SEPA EHPAD RAPPROCHEMENT FICTIF MARS", facture_mensuelle.total)
    (proposition,) = _facture_entiere(ligne)
    assert proposition.facture == facture_mensuelle
    assert "nom de l'établissement" in proposition.explication


def test_facture_mensuelle_proposee_par_le_nom_du_lieu(facture_mensuelle):
    lieu = facture_mensuelle.lieu
    ligne = _ligne(f"VIR {lieu.nom_simple.upper()}", facture_mensuelle.total)
    (proposition,) = _facture_entiere(ligne)
    assert proposition.facture == facture_mensuelle


def test_facture_mensuelle_paiement_partiel_reste_manuel(facture_mensuelle):
    ligne = _ligne(f"VIR EHPAD FACTURE {facture_mensuelle.numero}", D("100.00"))
    assert rapprochement.propositions(ligne) == []
    assert ligne in rapprochement.lignes_a_expliquer()


def test_facture_regroupee_proposee_par_le_nom_du_patient(facture_regroupee, utilisateur, recus):
    facture = facture_regroupee
    ligne = _ligne(f"VIR SEPA {facture.patient.nom.upper()} {facture.patient.prenom.upper()}",
                   facture.total)
    (premiere, *_) = rapprochement.propositions(ligne)
    assert premiere.type == "facture_entiere" and premiere.facture == facture
    assert len(premiere.creances) == 2 and premiere.total == D("70.70")
    assert "nom du patient" in premiere.explication
    assert facture.patient.nom not in premiere.explication
    assert not Paiement.objects.exists()

    paiement = rapprochement.valider(ligne, premiere, utilisateur)
    assert paiement.allocations.count() == 2
    assert paiement.payeur == facture.destinataire
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    assert all(c.statut == StatutCreance.SOLDEE
               for c in Creance.objects.filter(facture=facture, debiteur="payeur"))
    assert recus == [facture.pk]


def test_facture_entiere_perimee_refusee(facture_regroupee, utilisateur):
    facture = facture_regroupee
    ligne = _ligne(f"VIR REF {facture.numero}", facture.total)
    (proposition,) = _facture_entiere(ligne)
    acompte = _ligne("VIR DIVERS", D("10.00"), fitid="FE2")
    premiere = Creance.objects.filter(facture=facture, debiteur="payeur").first()
    rapprochement.rapprocher_manuellement(acompte, [(premiere, D("10.00"))], utilisateur)
    with pytest.raises(rapprochement.MontantInvalide):
        rapprochement.valider(ligne, proposition, utilisateur)
    # Le solde de la facture (60,70 €) se propose de nouveau en entier.
    solde = _ligne(f"VIR REF {facture.numero}", D("60.70"), fitid="FE3")
    (proposition,) = _facture_entiere(solde)
    assert proposition.total == D("60.70")


def test_vue_valide_une_facture_entiere(client, facture_mensuelle, utilisateur):
    client.force_login(utilisateur)
    ligne = _ligne(f"VIR EHPAD FACTURE {facture_mensuelle.numero}", facture_mensuelle.total)
    (proposition,) = _facture_entiere(ligne)
    reponse = client.post(reverse("paiements:valider", args=[ligne.pk]),
                          {"proposition": proposition.identifiant})
    assert reponse.status_code == 302
    facture_mensuelle.refresh_from_db()
    assert facture_mensuelle.statut == StatutFacture.PAYEE


def test_etape_2_affiche_la_facture_entiere(client, facture_mensuelle, utilisateur):
    client.force_login(utilisateur)
    _ligne(f"VIR EHPAD FACTURE {facture_mensuelle.numero}", facture_mensuelle.total)
    page = client.get(reverse("relances:revue") + "?etape=2").content.decode()
    assert "Facture entière" in page
    assert f"Facture n° {facture_mensuelle.numero} — 2 actes — " in page


def test_proposition_perimee_refusee(scenario, utilisateur):
    lignes, actes = scenario["lignes"], scenario["actes"]
    (proposition, *_) = rapprochement.propositions(lignes["T1"])
    # Entre-temps, la créance reçoit un paiement partiel par une autre opération.
    rapprochement.rapprocher_manuellement(lignes["T5"], [(creance_payeur(actes[0]), D("12.34"))],
                                          utilisateur)
    with pytest.raises(rapprochement.MontantInvalide):
        rapprochement.valider(lignes["T1"], proposition, utilisateur)
    lignes["T1"].refresh_from_db()
    assert lignes["T1"].statut == StatutLigne.A_RAPPROCHER
