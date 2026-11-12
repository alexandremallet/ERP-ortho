"""Critère du brief §12, lot 4 : sur un relevé fictif, chaque virement nominatif trouve sa
facture et un virement CPAM groupé sa combinaison ; rien n'est rapproché sans validation."""
import json
from datetime import date

import pytest

from apps.facturation.models import Creance, StatutCreance, StatutFacture
from apps.paiements import rapprochement, soldes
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
