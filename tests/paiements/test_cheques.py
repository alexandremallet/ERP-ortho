"""Chèques, remises de chèques et rapprochement de la remise (brief §6.6 étape 3, §7 règle 3)."""
from datetime import date

import pytest

from apps.facturation.models import StatutCreance, StatutFacture
from apps.paiements import cheques, rapprochement, soldes
from apps.paiements.models import LigneReleve, ModePaiement, StatutLigne
from apps.paiements.operations import EtatInvalide, MontantInvalide
from apps.paiements.releves import importer_releve

from .conftest import D, creance_payeur, ofx

pytestmark = pytest.mark.django_db


def test_saisie_remise_et_rapprochement(actes_d, facturer, utilisateur):
    _, (a1, a2, a3) = actes_d
    f1, f2 = facturer(a1), facturer(a2)
    c1, c2 = creance_payeur(a1), creance_payeur(a2)
    ch1 = cheques.saisir_cheque(date=date(2026, 3, 5), montant=D("35.35"), payeur=c1.payeur,
                                creances=[c1], numero_cheque="0000001", utilisateur=utilisateur)
    ch2 = cheques.saisir_cheque(date=date(2026, 3, 6), montant=D("35.35"), payeur=c2.payeur,
                                creances=[c2], utilisateur=utilisateur)
    assert ch1.mode == ModePaiement.CHEQUE and ch1.numero_cheque == "0000001"
    for facture in (f1, f2):
        facture.refresh_from_db()
        assert facture.statut == StatutFacture.PAYEE
    assert list(cheques.cheques_hors_remise()) == [ch1, ch2]

    remise = cheques.creer_remise([ch1, ch2], date(2026, 3, 7), utilisateur)
    assert remise.total == D("70.70")
    assert list(cheques.cheques_hors_remise()) == []
    with pytest.raises(EtatInvalide):
        cheques.creer_remise([ch1], date(2026, 3, 7), utilisateur)

    importer_releve(ofx([(date(2026, 3, 9), "70.70", "REMISE CHEQUES 1234567", "R1")]),
                    nom="releve.ofx")
    ligne = LigneReleve.objects.get()
    (proposition,) = rapprochement.propositions(ligne)
    assert proposition.type == "remise_cheques" and proposition.remise == remise
    assert proposition.total == D("70.70")
    assert rapprochement.valider(ligne, proposition, utilisateur) == remise
    ligne.refresh_from_db()
    remise.refresh_from_db()
    assert ligne.statut == StatutLigne.RAPPROCHEE and remise.ligne_releve == ligne
    assert rapprochement.remises_ouvertes().count() == 0
    # Un chèque d'une remise rapprochée ne s'annule pas sans défaire ce rapprochement.
    with pytest.raises(EtatInvalide):
        cheques.annuler_cheque(ch1, "chèque refusé", utilisateur)
    rapprochement.annuler_rapprochement_remise(remise, "erreur", utilisateur)
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_RAPPROCHER
    cheques.annuler_cheque(ch1, "chèque refusé par la banque", utilisateur)
    c1.refresh_from_db()
    assert c1.statut == StatutCreance.OUVERTE
    assert remise.total == D("35.35")


def test_cheque_reparti_dans_l_ordre_avec_trop_percu(actes_d, utilisateur):
    _, (a1, a2, _) = actes_d
    c1, c2 = creance_payeur(a1), creance_payeur(a2)
    cheque = cheques.saisir_cheque(date=date(2026, 3, 5), montant=D("80.00"), payeur=None,
                                   creances=[c2, c1], utilisateur=utilisateur)
    assert [(a.creance_id, a.montant) for a in cheque.allocations.order_by("pk")] == [
        (c2.pk, D("35.35")), (c1.pk, D("35.35"))]
    assert cheque.trop_percus.get().montant == D("9.30")
    assert soldes.solde_creance(c1) == 0 and soldes.solde_creance(c2) == 0


def test_cheque_partiel(acte_d, utilisateur):
    creance = creance_payeur(acte_d)
    cheques.saisir_cheque(date=date(2026, 3, 5), montant=D("10.00"), payeur=creance.payeur,
                          creances=[creance], utilisateur=utilisateur)
    assert soldes.solde_creance(creance) == D("25.35")
    creance.refresh_from_db()
    assert creance.statut == StatutCreance.OUVERTE


def test_cheque_controles(acte_d, utilisateur):
    creance = creance_payeur(acte_d)
    with pytest.raises(MontantInvalide):
        cheques.saisir_cheque(date=date(2026, 3, 5), montant=D("-1"), payeur=None,
                              creances=[creance], utilisateur=utilisateur)
    with pytest.raises(MontantInvalide):
        cheques.saisir_cheque(date=date(2026, 3, 5), montant=35.35, payeur=None,
                              creances=[creance], utilisateur=utilisateur)
    with pytest.raises(EtatInvalide):
        cheques.creer_remise([], date(2026, 3, 7), utilisateur)
