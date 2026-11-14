"""Candidats d'une ligne du relevé sans proposition des règles (assistant, décision du
14/11/2026) : liste courte préparée sans intelligence. Données fictives."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from regles.rapprochement import (
    CreanceOuverte,
    LigneReleve,
    SorteCandidat,
    TypeDebiteur,
    candidats_ligne,
    contient_mots,
    contient_numero,
)

D = Decimal
JOUR = date(2026, 4, 6)


def ligne(montant: str, libelle: str = "VIR SEPA SANS REFERENCE") -> LigneReleve:
    return LigneReleve("L1", JOUR, libelle, D(montant))


def payeur(identifiant, solde, *, numero="", patient="", nom_payeur="", cle="c1", age=30):
    return CreanceOuverte(identifiant, TypeDebiteur.PAYEUR, D(solde),
                          JOUR - timedelta(days=age), nom_patient=patient, nom_payeur=nom_payeur,
                          numero_facture=numero, cle_payeur=cle)


def cpam(identifiant, solde):
    return CreanceOuverte(identifiant, TypeDebiteur.CPAM, D(solde), JOUR - timedelta(days=40))


def resume(candidats):
    return [(c.sorte, c.creances) for c in candidats]


@pytest.mark.parametrize("montant, creances, attendu", [
    # Montant égal au reste dû d'une facture.
    ("35.35", [payeur("A", "35.35", numero="2026-0001")],
     [(SorteCandidat.MONTANT_EGAL, ("A",))]),
    # Une facture de deux actes : ses créances forment un seul candidat.
    ("70.70", [payeur("A", "35.35", numero="2026-0001"), payeur("B", "35.35", numero="2026-0001")],
     [(SorteCandidat.MONTANT_EGAL, ("A", "B"))]),
    # Somme de deux factures d'un même payeur.
    ("55.35", [payeur("A", "35.35", numero="2026-0001", age=40),
               payeur("B", "20.00", numero="2026-0002", age=20)],
     [(SorteCandidat.SOMME, ("A", "B"))]),
    # Deux factures de payeurs différents ne s'additionnent pas.
    ("55.35", [payeur("A", "35.35", numero="2026-0001", cle="c1"),
               payeur("B", "20.00", numero="2026-0002", cle="c2")], []),
    # Somme de trois factures d'un même payeur.
    ("60.00", [payeur("A", "10.00", numero="2026-0001"), payeur("B", "20.00", numero="2026-0002"),
               payeur("C", "30.00", numero="2026-0003")],
     [(SorteCandidat.SOMME, ("A", "B", "C"))]),
    # Montant inférieur au reste dû : paiement partiel.
    ("25.35", [payeur("A", "35.35", numero="2026-0001")],
     [(SorteCandidat.PARTIEL, ("A",))]),
    # Montant supérieur à tout reste dû et aucune somme : aucun candidat.
    ("500.00", [payeur("A", "35.35", numero="2026-0001")], []),
    # Les créances CPAM ne sont jamais candidates (règle de combinaison à part).
    ("88.37", [cpam("C1", "88.37")], []),
    # Créance déjà soldée : ignorée.
    ("35.35", [payeur("A", "0.00", numero="2026-0001")], []),
    # Un débit ne cherche rien.
    ("-35.35", [payeur("A", "35.35", numero="2026-0001")], []),
])
def test_candidats_par_cas(montant, creances, attendu):
    assert resume(candidats_ligne(ligne(montant), creances)) == attendu


def test_ordre_egal_puis_somme_puis_partiel_par_ecart():
    creances = [
        payeur("P1", "80.00", numero="2026-0010", cle="c9"),     # partiel, écart 30
        payeur("P2", "60.00", numero="2026-0011", cle="c8"),     # partiel, écart 10
        payeur("S1", "30.00", numero="2026-0012", cle="c1"),     # somme avec S2
        payeur("S2", "20.00", numero="2026-0013", cle="c1"),
        payeur("E1", "50.00", numero="2026-0014", cle="c7"),     # égal
    ]
    trouves = candidats_ligne(ligne("50.00"), creances)
    assert resume(trouves) == [
        (SorteCandidat.MONTANT_EGAL, ("E1",)),
        (SorteCandidat.SOMME, ("S1", "S2")),
        (SorteCandidat.PARTIEL, ("P2",)),
        (SorteCandidat.PARTIEL, ("P1",)),
    ]
    assert [c.ecart for c in trouves] == [D("0.00"), D("0.00"), D("10.00"), D("30.00")]
    assert trouves[1].total == D("50.00")


def test_un_nom_du_libelle_passe_devant():
    creances = [
        payeur("E1", "50.00", numero="2026-0001", patient="Exemplaire", cle="c1"),
        payeur("P1", "70.00", numero="2026-0002", patient="Dupond", nom_payeur="Dupond", cle="c2"),
    ]
    trouves = candidats_ligne(ligne("50.00", "VIR DUPOND J P"), creances)
    assert resume(trouves) == [(SorteCandidat.PARTIEL, ("P1",)),
                               (SorteCandidat.MONTANT_EGAL, ("E1",))]
    assert trouves[0].indices == 1 and trouves[1].indices == 0


def test_plafond_de_huit():
    creances = [payeur(f"A{i}", "35.35", numero=f"2026-{i:04d}", cle=f"c{i}", age=60 - i)
                for i in range(12)]
    trouves = candidats_ligne(ligne("35.35"), creances)
    assert len(trouves) == 8
    # Les plus anciennes d'abord à vraisemblance égale.
    assert [c.creances[0] for c in trouves] == [f"A{i}" for i in range(8)]
    assert len(candidats_ligne(ligne("35.35"), creances, maximum=3)) == 3


def test_aucun_candidat_sans_creance():
    assert candidats_ligne(ligne("35.35"), []) == ()


def test_parametres_invalides():
    with pytest.raises(ValueError):
        candidats_ligne(ligne("35.35"), [], maximum=0)


def test_contient_mots_et_numero():
    assert contient_mots("VIR SEPA Dupond-J.P. 2026", "dupond j p")
    assert not contient_mots("VIR SEPA DUPONDE", "dupond")
    assert contient_numero("VIR FACT 20260012", "2026-0012")
    assert contient_numero("VIR FACT 2026-0012", "2026-0012")
    assert not contient_numero("VIR FACT 2026", "2026-0012")
