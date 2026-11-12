"""Rapprochement manuel, paiement partiel, trop-perçu, annulation, signal (brief §7
« Rapprochement », règles 4 et 5)."""
from datetime import date

import pytest

from apps.facturation.models import StatutCreance, StatutFacture
from apps.paiements import operations, rapprochement, soldes
from apps.paiements.models import (
    LigneReleve,
    Paiement,
    StatutLigne,
    StatutTropPercu,
    TropPercu,
)
from apps.paiements.releves import importer_releve
from apps.paiements.signals import paiement_rapproche
from apps.socle.models import Journal, Tache

from .conftest import D, creance_payeur, ofx

pytestmark = pytest.mark.django_db


def _lignes(*montants):
    contenu = ofx([(date(2026, 3, 9), m, f"VIR DIVERS {i}", f"L{i}") for i, m in enumerate(montants)])
    importer_releve(contenu, nom="releve.ofx")
    return list(LigneReleve.objects.order_by("identifiant_banque"))


@pytest.fixture
def facture(acte_d, facturer):
    return facturer(acte_d)


@pytest.fixture
def recus():
    liste = []

    def recepteur(sender, facture, **kwargs):
        liste.append(facture.pk)

    paiement_rapproche.connect(recepteur)
    yield liste
    paiement_rapproche.disconnect(recepteur)


def test_paiement_partiel_garde_le_solde_ouvert(acte_d, facture, utilisateur, recus):
    creance = creance_payeur(acte_d)
    premiere, seconde = _lignes("20.00", "15.35")
    assert rapprochement.propositions(premiere) == []  # montant différent : rien de proposé
    paiement = rapprochement.rapprocher_manuellement(premiere, [(creance, D("20.00"))], utilisateur)
    creance.refresh_from_db()
    assert creance.statut == StatutCreance.OUVERTE
    assert soldes.solde_creance(creance) == D("15.35")
    assert soldes.solde_facture(facture) == D("15.35")
    assert soldes.date_dernier_paiement(facture) == date(2026, 3, 9)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE
    assert recus == []
    assert not TropPercu.objects.exists()
    ouverte = soldes.creances_ouvertes("payeur").get(pk=creance.pk)
    assert ouverte.solde == D("15.35") and ouverte.total_recu == D("20.00")
    # Le solde se rapproche ensuite d'un clic.
    (proposition,) = [p for p in rapprochement.propositions(seconde) if p.type == "directe"] or [None]
    assert proposition is None  # libellé sans nom ni numéro : validation par liste de créances
    rapprochement.valider(seconde, [creance], utilisateur)
    creance.refresh_from_db()
    facture.refresh_from_db()
    assert creance.statut == StatutCreance.SOLDEE
    assert facture.statut == StatutFacture.PAYEE
    assert recus == [facture.pk]  # émis une seule fois, quand la facture est soldée
    soldes.actualiser(creance)
    assert recus == [facture.pk]
    assert paiement.ligne_releve == premiere


def test_trop_percu_cree_un_trop_percu_et_une_tache(acte_d, facture, utilisateur):
    creance = creance_payeur(acte_d)
    (ligne,) = _lignes("40.00")
    with pytest.raises(rapprochement.MontantInvalide):
        rapprochement.valider(ligne, [creance], utilisateur)  # pas une correspondance exacte
    paiement = rapprochement.rapprocher_manuellement(ligne, [(creance, D("35.35"))], utilisateur)
    (trop_percu,) = paiement.trop_percus.all()
    assert trop_percu.montant == D("4.65") and trop_percu.statut == StatutTropPercu.A_TRAITER
    tache = Tache.objects.get(cle=operations.cle_tache_trop_percu(trop_percu.pk), statut="a_faire")
    assert "4,65" in tache.libelle and acte_d.patient.nom not in tache.libelle
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    operations.traiter_trop_percu(trop_percu, StatutTropPercu.REMBOURSE, utilisateur,
                                  note="remboursé par virement")
    tache.refresh_from_db()
    assert tache.statut == "faite"


def test_trop_percu_impute_sur_une_autre_creance(actes_d, utilisateur):
    _, (a1, a2, _) = actes_d
    (ligne,) = _lignes("40.00")
    paiement = rapprochement.rapprocher_manuellement(ligne, [(creance_payeur(a1), D("35.35"))],
                                                     utilisateur)
    (trop_percu,) = paiement.trop_percus.all()
    operations.traiter_trop_percu(trop_percu, StatutTropPercu.IMPUTE, utilisateur,
                                  creance=creance_payeur(a2))
    assert soldes.solde_creance(creance_payeur(a2)) == D("30.70")
    assert paiement.total_alloue == D("40.00")


def test_controles_des_montants(actes_d, utilisateur):
    _, (a1, a2, _) = actes_d
    c1, c2 = creance_payeur(a1), creance_payeur(a2)
    (ligne,) = _lignes("50.00")
    with pytest.raises(rapprochement.MontantInvalide):  # au-delà du solde de la créance
        rapprochement.rapprocher_manuellement(ligne, [(c1, D("40.00"))], utilisateur)
    with pytest.raises(rapprochement.MontantInvalide):  # total au-delà du montant de la ligne
        rapprochement.rapprocher_manuellement(ligne, [(c1, D("35.35")), (c2, D("20.00"))],
                                              utilisateur)
    with pytest.raises(rapprochement.MontantInvalide):  # jamais de float
        rapprochement.rapprocher_manuellement(ligne, [(c1, 10.5)], utilisateur)
    with pytest.raises(rapprochement.MontantInvalide):
        rapprochement.rapprocher_manuellement(ligne, [(c1, D("0"))], utilisateur)
    with pytest.raises(rapprochement.MontantInvalide):
        rapprochement.rapprocher_manuellement(ligne, [(c1, D("1.001"))], utilisateur)
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.rapprocher_manuellement(ligne, [(c1, D("1")), (c1, D("2"))], utilisateur)
    assert not Paiement.objects.exists()
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_RAPPROCHER


def test_un_debit_ne_se_rapproche_pas(acte_d, utilisateur):
    (ligne,) = _lignes("-35.35")
    assert ligne.statut == StatutLigne.IGNOREE
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.valider(ligne, [creance_payeur(acte_d)], utilisateur)
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.remettre_a_rapprocher(ligne)


def test_ignorer_puis_remettre(acte_d, utilisateur):
    (ligne,) = _lignes("10.00")
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.ignorer(ligne, "")
    ligne = rapprochement.ignorer(ligne, "remboursement d'un fournisseur", utilisateur)
    assert ligne.statut == StatutLigne.IGNOREE
    assert ligne not in rapprochement.propositions_en_attente()
    ligne = rapprochement.remettre_a_rapprocher(ligne, utilisateur)
    assert ligne.statut == StatutLigne.A_RAPPROCHER
    assert Journal.objects.filter(action="ligne_releve_statut", objet_id=ligne.pk).count() == 2


def test_annulation_d_un_rapprochement(acte_d, facture, utilisateur, recus):
    creance = creance_payeur(acte_d)
    (ligne,) = _lignes("35.35")
    paiement = rapprochement.valider(ligne, [creance], utilisateur)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.annuler_rapprochement(paiement, "  ", utilisateur)

    paiement = rapprochement.annuler_rapprochement(paiement, "virement d'un homonyme", utilisateur)
    assert paiement.annule_le is not None
    creance.refresh_from_db()
    ligne.refresh_from_db()
    assert creance.statut == StatutCreance.OUVERTE and creance.close_le is None
    assert ligne.statut == StatutLigne.A_RAPPROCHER
    assert soldes.solde_facture(facture) == D("35.35")
    assert soldes.date_dernier_paiement(facture) is None
    # Le paiement annulé, la facture n'est plus « payée » : elle retrouve son état d'avant.
    facture.refresh_from_db()
    assert facture.statut in (StatutFacture.EMISE, StatutFacture.ENVOYEE)
    assert facture.payee_le is None
    assert Journal.objects.filter(action="facture_non_payee", objet_id=facture.pk).exists()
    assert Paiement.objects.filter(pk=paiement.pk).exists()  # rien n'est supprimé
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.annuler_rapprochement(paiement, "deux fois", utilisateur)
    # La ligne se rapproche de nouveau.
    assert rapprochement.propositions_en_attente()[ligne] == []
    rapprochement.valider(ligne, [creance], utilisateur)
    creance.refresh_from_db()
    assert creance.statut == StatutCreance.SOLDEE
    # Le signal part à chaque passage à « payée » : une fois avant l'annulation, une fois après.
    assert recus == [facture.pk, facture.pk]
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE


def test_annulation_refusee_si_trop_percu_rembourse(acte_d, facture, utilisateur):
    (ligne,) = _lignes("40.00")
    paiement = rapprochement.rapprocher_manuellement(
        ligne, [(creance_payeur(acte_d), D("35.35"))], utilisateur)
    operations.traiter_trop_percu(paiement.trop_percus.get(), StatutTropPercu.REMBOURSE, utilisateur)
    with pytest.raises(rapprochement.EtatInvalide):
        rapprochement.annuler_rapprochement(paiement, "erreur", utilisateur)


def test_annulation_close_la_tache_du_trop_percu(acte_d, facture, utilisateur):
    (ligne,) = _lignes("40.00")
    paiement = rapprochement.rapprocher_manuellement(
        ligne, [(creance_payeur(acte_d), D("35.35"))], utilisateur)
    trop_percu = paiement.trop_percus.get()
    rapprochement.annuler_rapprochement(paiement, "erreur de saisie", utilisateur)
    tache = Tache.objects.get(cle=operations.cle_tache_trop_percu(trop_percu.pk))
    assert tache.statut == "annulee"


def test_repartition_vide_tout_en_trop_percu(acte_d, utilisateur):
    (ligne,) = _lignes("35.35")
    paiement = rapprochement.rapprocher_manuellement(ligne, [], utilisateur,
                                                     note="facture déjà payée par chèque")
    assert paiement.trop_percus.get().montant == D("35.35")
    assert paiement.allocations.count() == 0
