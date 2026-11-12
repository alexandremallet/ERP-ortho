"""Rapprochement bancaire (brief §6.6, §7 « Rapprochement », §12 lot 4). Données fictives."""

from dataclasses import FrozenInstanceError
from datetime import date, timedelta
from decimal import Decimal

import pytest

from regles.rapprochement import (
    CreanceOuverte,
    LigneReleve,
    ParametresRapprochement,
    Proposition,
    RemiseOuverte,
    Repartition,
    TypeDebiteur,
    TypeProposition,
    normaliser_libelle,
    proposer,
    repartir_paiement,
)

D = Decimal
JOUR = date(2026, 4, 6)


def ligne(libelle: str, montant: str, identifiant: str = "L1") -> LigneReleve:
    return LigneReleve(identifiant, JOUR, libelle, D(montant))


def creance_payeur(identifiant, solde, *, patient="", payeur="", numero="", age=30):
    return CreanceOuverte(
        identifiant,
        TypeDebiteur.PAYEUR,
        D(solde),
        JOUR - timedelta(days=age),
        nom_patient=patient,
        nom_payeur=payeur,
        numero_facture=numero,
    )


def creance_cpam(identifiant, solde, age):
    return CreanceOuverte(identifiant, TypeDebiteur.CPAM, D(solde), JOUR - timedelta(days=age))


# Créances fictives ouvertes : trois familles, un établissement, huit créances CPAM.
CREANCES_PAYEURS = (
    creance_payeur("F42", "35.35", patient="Testard Odette", payeur="Fictif Paul", numero="2026-0042"),
    creance_payeur("F43", "88.37", patient="Lefèvre Élise", payeur="Durand-Exemple Marc", numero="2026-0043"),
    creance_payeur("F44", "35.35", patient="Martineau Jules", payeur="Martineau Anne", numero="2026-0044"),
    CreanceOuverte(
        "E01", TypeDebiteur.ETABLISSEMENT, D("277.49"), JOUR - timedelta(days=20),
        nom_payeur="EHPAD Les Tilleuls Fictifs", numero_facture="2026-0050",
    ),
)
CREANCES_CPAM = (
    creance_cpam("C1", "88.37", 70),  # la plus ancienne
    creance_cpam("C2", "12.00", 65),
    creance_cpam("C3", "61.85", 60),
    creance_cpam("C4", "40.00", 55),
    creance_cpam("C5", "53.02", 50),
    creance_cpam("C6", "100.00", 45),
    creance_cpam("C7", "37.11", 40),
    creance_cpam("C8", "88.37", 10),  # même montant que C1, plus récente
)
TOUTES = CREANCES_PAYEURS + CREANCES_CPAM


# --- Normalisation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("VIR SEPA Lefèvre Élise", "vir sepa lefevre elise"),
        ("  REF: TESTARD-Odette / 2026-0042 ", "ref testard odette 2026 0042"),
        ("C.P.A.M. DU NORD", "c p a m du nord"),
        ("Cœur", "coeur"),
        ("STRASSE", "strasse"),
        ("Straße", "strasse"),
        ("", ""),
    ],
)
def test_normaliser_libelle(texte, attendu):
    assert normaliser_libelle(texte) == attendu


# --- Critère du lot 4 : chaque virement nominatif trouve sa facture ---------------------


@pytest.mark.parametrize(
    ("libelle", "montant", "attendu", "critere"),
    [
        # par le nom du patient, insensible aux accents et à la casse
        ("VIR SEPA LEFEVRE ELISE BILAN", "88.37", "F43", "nom du patient"),
        ("vir sepa lefèvre élise", "88.37", "F43", "nom du patient"),
        # par le nom du payeur
        ("VIREMENT DE M FICTIF PAUL", "35.35", "F42", "nom du payeur"),
        ("VIR DURAND EXEMPLE MARC", "88.37", "F43", "nom du payeur"),
        # par le numéro de facture, avec ou sans tiret
        ("VIR REF 2026-0042", "35.35", "F42", "numéro de facture"),
        ("VIR REF 20260042", "35.35", "F42", "numéro de facture"),
        ("VIR EHPAD FACT 2026-0050", "277.49", "E01", "numéro de facture"),
        # la référence « NOM Prénom – n° » recopiée : le numéro l'emporte
        ("VIR TESTARD ODETTE - 2026-0042", "35.35", "F42", "numéro de facture"),
    ],
)
def test_virement_nominatif_trouve_sa_facture(
    parametres_rapprochement, libelle, montant, attendu, critere
):
    propositions = proposer(ligne(libelle, montant), TOUTES, (), parametres_rapprochement)
    assert propositions, "aucune proposition"
    premiere = propositions[0]
    assert premiere.type is TypeProposition.DIRECTE
    assert premiere.creances == (attendu,)
    assert premiere.remise is None
    assert critere in premiere.explication


def test_releve_fictif_complet(parametres_rapprochement):
    releve = (
        ligne("VIR SEPA TESTARD ODETTE", "35.35", "L1"),
        ligne("VIR LEFEVRE ELISE", "88.37", "L2"),
        ligne("VIR MARTINEAU ANNE FACT 2026-0044", "35.35", "L3"),
        ligne("VIR CPAM NORD PAIEMENT SOINS", "203.24", "L4"),  # 88,37 + 61,85 + 53,02
        ligne("PRLV EDF FICTIF", "-54.10", "L5"),
        ligne("VIR INCONNU", "12.34", "L6"),
    )
    resultats = {l.identifiant: proposer(l, TOUTES, (), parametres_rapprochement) for l in releve}
    assert resultats["L1"][0].creances == ("F42",)
    assert resultats["L2"][0].creances == ("F43",)
    assert resultats["L3"][0].creances == ("F44",)
    assert resultats["L4"][0].type is TypeProposition.CPAM_GROUPEE
    assert resultats["L4"][0].creances == ("C1", "C3", "C5")
    assert resultats["L5"] == ()
    assert resultats["L6"] == ()


def test_meme_montant_libelle_sans_rapport_pas_de_directe(parametres_rapprochement):
    propositions = proposer(ligne("VIR SEPA DUPONT-FICTIF", "35.35"), TOUTES, (), parametres_rapprochement)
    assert propositions == ()


def test_bon_nom_mauvais_montant_pas_de_directe(parametres_rapprochement):
    propositions = proposer(ligne("VIR TESTARD ODETTE", "30.00"), TOUTES, (), parametres_rapprochement)
    assert propositions == ()


@pytest.mark.parametrize(
    ("libelle", "trouve"),
    [
        ("VIR MARTIN JULES", False),  # « MARTIN » n'est pas « MARTINEAU »
        ("VIR MARTINEAU JULES", True),
        ("VIR MARTINEAUX JULES", False),
    ],
)
def test_nom_en_mots_entiers(parametres_rapprochement, libelle, trouve):
    creances = (creance_payeur("F44", "35.35", patient="Martineau Jules"),)
    assert bool(proposer(ligne(libelle, "35.35"), creances, (), parametres_rapprochement)) is trouve
    creances = (creance_payeur("F99", "35.35", patient="Martin Jules"),)
    attendu = libelle == "VIR MARTIN JULES"
    assert bool(proposer(ligne(libelle, "35.35"), creances, (), parametres_rapprochement)) is attendu


def test_nom_vide_ne_correspond_jamais(parametres_rapprochement):
    creances = (creance_payeur("F1", "35.35"),)  # aucun nom, aucun numéro
    assert proposer(ligne("VIR QUELCONQUE", "35.35"), creances, (), parametres_rapprochement) == ()
    assert proposer(ligne("", "35.35"), creances, (), parametres_rapprochement) == ()


def test_numero_partiel_ne_correspond_pas(parametres_rapprochement):
    creances = (creance_payeur("F42", "35.35", numero="2026-0042"),)
    assert proposer(ligne("VIR REF 2026-00421", "35.35"), creances, (), parametres_rapprochement) == ()


def test_plusieurs_directes_le_numero_puis_le_patient_puis_le_payeur(parametres_rapprochement):
    creances = (
        creance_payeur("PAR_PAYEUR", "35.35", payeur="Fictif Paul"),
        creance_payeur("PAR_PATIENT", "35.35", patient="Testard Odette"),
        creance_payeur("PAR_NUMERO", "35.35", numero="2026-0042"),
    )
    propositions = proposer(
        ligne("VIR FICTIF PAUL TESTARD ODETTE 2026-0042", "35.35"),
        creances,
        (),
        parametres_rapprochement,
    )
    assert [p.creances for p in propositions] == [("PAR_NUMERO",), ("PAR_PATIENT",), ("PAR_PAYEUR",)]


def test_creance_soldee_ignoree(parametres_rapprochement):
    creances = (creance_payeur("F42", "0.00", numero="2026-0042"),)
    assert proposer(ligne("VIR 2026-0042", "0.00"), creances, (), parametres_rapprochement) == ()


def test_l_explication_ne_cite_aucun_nom(parametres_rapprochement):
    propositions = proposer(ligne("VIR TESTARD ODETTE", "35.35"), TOUTES, (), parametres_rapprochement)
    assert "testard" not in propositions[0].explication.casefold()


# --- Critère du lot 4 : un virement CPAM groupé trouve sa combinaison --------------------


def _cpam(libelle, montant, parametres, creances=CREANCES_CPAM):
    propositions = proposer(ligne(libelle, montant), creances, (), parametres)
    return [p for p in propositions if p.type is TypeProposition.CPAM_GROUPEE]


def test_virement_cpam_groupe_trouve_sa_combinaison(parametres_rapprochement):
    # 88,37 + 61,85 + 53,02 = 203,24 parmi 8 créances.
    (proposition,) = _cpam("VIR CPAM DU NORD FICTIVE", "203.24", parametres_rapprochement)
    assert proposition.creances == ("C1", "C3", "C5")
    assert proposition.remise is None


def test_virement_cpam_plusieurs_solutions_les_plus_anciennes_d_abord(parametres_rapprochement):
    # 88,37 seul : C1 (70 j) ou C8 (10 j) → C1.
    (proposition,) = _cpam("VIR CPAM", "88.37", parametres_rapprochement)
    assert proposition.creances == ("C1",)
    # 100,00 : C1 + C2 = 100,37 ne tombe pas juste ; seule solution, C6.
    (proposition,) = _cpam("VIR CPAM", "100.00", parametres_rapprochement)
    assert proposition.creances == ("C6",)
    # 140,00 : aucune solution ne contient C1, C2 ni C3 ; la première est C4 + C6.
    (proposition,) = _cpam("VIR CPAM", "140.00", parametres_rapprochement)
    assert proposition.creances == ("C4", "C6")


def test_virement_cpam_cas_ambigu_deterministe(parametres_rapprochement):
    creances = (
        creance_cpam("A", "10.00", 90),
        creance_cpam("B", "20.00", 80),
        creance_cpam("C", "30.00", 70),
        creance_cpam("D", "10.00", 60),
        creance_cpam("E", "20.00", 50),
    )
    # 30,00 : A+B, C, D+E, A+E, B+D → A+B (la plus ancienne, puis la suivante).
    for ordre in (creances, tuple(reversed(creances))):
        (proposition,) = _cpam("VIREMENT C.P.A.M.", "30.00", parametres_rapprochement, ordre)
        assert proposition.creances == ("A", "B")
    # 40,00 : A+C, A+B+D, B+E, C+D, … → A+B+D (A, puis B si possible, etc.)
    (proposition,) = _cpam("VIR ASSURANCE MALADIE", "40.00", parametres_rapprochement, creances)
    assert proposition.creances == ("A", "B", "D")


def test_virement_cpam_sans_solution(parametres_rapprochement):
    assert _cpam("VIR CPAM", "1.00", parametres_rapprochement) == []
    assert proposer(ligne("VIR CPAM", "1.00"), CREANCES_CPAM, (), parametres_rapprochement) == ()


def test_virement_cpam_n_utilise_que_les_creances_cpam(parametres_rapprochement):
    # 35,35 n'existe qu'en créance payeur : pas de combinaison CPAM.
    assert _cpam("VIR CPAM", "35.35", parametres_rapprochement, TOUTES) == []


def test_sans_motif_cpam_pas_de_combinaison(parametres_rapprochement):
    assert proposer(ligne("VIR SEPA DIVERS", "203.24"), CREANCES_CPAM, (), parametres_rapprochement) == ()


def test_motif_cpam_en_mots_entiers(parametres_rapprochement):
    assert _cpam("VIR XCPAMX", "88.37", parametres_rapprochement) == []
    assert _cpam("vir cpam nord", "88.37", parametres_rapprochement) != []


def test_combinaison_bornee_aux_plus_anciennes():
    parametres = ParametresRapprochement(motifs_cpam=("CPAM",), max_creances_combinaison=3)
    # Les 3 plus anciennes : C1, C2, C3 ; C5 (53,02) est hors de la borne.
    assert _cpam("VIR CPAM", "61.85", parametres) != []
    assert _cpam("VIR CPAM", "53.02", parametres) == []


def test_combinaison_sur_beaucoup_de_creances(parametres_rapprochement):
    creances = tuple(creance_cpam(f"X{i:02d}", f"{50 + i}.{i:02d}", 100 - i) for i in range(40))
    cible = creances[5].solde + creances[17].solde + creances[39].solde
    (proposition,) = _cpam("VIR CPAM", str(cible), parametres_rapprochement, creances)
    assert sum(c.solde for c in creances if c.identifiant in proposition.creances) == cible


def test_virement_cpam_direct_et_groupe_sans_doublon(parametres_rapprochement):
    creances = (
        CreanceOuverte("C1", TypeDebiteur.CPAM, D("88.37"), JOUR, numero_facture="2026-0099"),
    )
    propositions = proposer(ligne("VIR CPAM 2026-0099", "88.37"), creances, (), parametres_rapprochement)
    assert [p.type for p in propositions] == [TypeProposition.DIRECTE]


# --- Remise de chèques -------------------------------------------------------------------


def test_remise_de_cheques(parametres_rapprochement):
    remises = (
        RemiseOuverte("R2", JOUR - timedelta(days=2), D("123.72")),
        RemiseOuverte("R1", JOUR - timedelta(days=9), D("123.72")),
        RemiseOuverte("R3", JOUR, D("50.00")),
    )
    propositions = proposer(ligne("REMISE CHEQUES 0001234", "123.72"), TOUTES, remises, parametres_rapprochement)
    assert [(p.type, p.remise) for p in propositions] == [
        (TypeProposition.REMISE_CHEQUES, "R1"),
        (TypeProposition.REMISE_CHEQUES, "R2"),
    ]
    assert all(p.creances == () for p in propositions)


def test_ordre_directe_puis_cpam_puis_remise(parametres_rapprochement):
    creances = (
        creance_payeur("F1", "88.37", patient="Testard Odette"),
        creance_cpam("C1", "88.37", 30),
    )
    remises = (RemiseOuverte("R1", JOUR, D("88.37")),)
    propositions = proposer(
        ligne("VIR CPAM TESTARD ODETTE", "88.37"), creances, remises, parametres_rapprochement
    )
    assert [p.type for p in propositions] == [
        TypeProposition.DIRECTE,
        TypeProposition.CPAM_GROUPEE,
        TypeProposition.REMISE_CHEQUES,
    ]


# --- File « à expliquer » ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("libelle", "montant"),
    [
        ("VIR INCONNU", "12.34"),
        ("VIR TESTARD ODETTE", "-35.35"),  # débit : jamais de proposition
        ("VIR CPAM", "-88.37"),
        ("VIR TESTARD ODETTE", "0.00"),
        ("REMISE CHEQUES", "0.00"),
    ],
)
def test_ligne_sans_correspondance(parametres_rapprochement, libelle, montant):
    remises = (RemiseOuverte("R0", JOUR, D("0.00")),)
    assert proposer(ligne(libelle, montant), TOUTES, remises, parametres_rapprochement) == ()


# --- Répartition d'un paiement -----------------------------------------------------------


def test_repartir_paiement_exact():
    creances = (creance_payeur("F1", "35.35"), creance_payeur("F2", "53.02"))
    assert repartir_paiement(D("88.37"), creances) == Repartition(
        allocations=(("F1", D("35.35")), ("F2", D("53.02"))), trop_percu=D("0.00")
    )


def test_repartir_paiement_partiel_le_solde_reste_ouvert():
    creances = (creance_payeur("F1", "35.35"), creance_payeur("F2", "53.02"))
    repartition = repartir_paiement(D("50.00"), creances)
    assert repartition.allocations == (("F1", D("35.35")), ("F2", D("14.65")))
    assert repartition.trop_percu == 0
    # ordre donné respecté
    repartition = repartir_paiement(D("50.00"), tuple(reversed(creances)))
    assert repartition.allocations == (("F2", D("50.00")),)


def test_repartir_paiement_trop_percu():
    creances = (creance_payeur("F1", "35.35"),)
    repartition = repartir_paiement(D("40.00"), creances)
    assert repartition.allocations == (("F1", D("35.35")),)
    assert repartition.trop_percu == D("4.65")


def test_repartir_paiement_ignore_les_creances_soldees():
    creances = (creance_payeur("F0", "0.00"), creance_payeur("F1", "35.35"))
    assert repartir_paiement(D("35.35"), creances).allocations == (("F1", D("35.35")),)


def test_repartir_paiement_sans_creance_tout_en_trop_percu():
    assert repartir_paiement(D("12.00"), ()) == Repartition((), D("12.00"))


@pytest.mark.parametrize(("montant", "erreur"), [(D("-1"), ValueError), (35.35, TypeError)])
def test_repartir_paiement_refuse(montant, erreur):
    with pytest.raises(erreur):
        repartir_paiement(montant, ())


# --- Validation des faits ----------------------------------------------------------------


@pytest.mark.parametrize(
    "fabrique",
    [
        lambda: LigneReleve("L", JOUR, "VIR", 12.5),
        lambda: LigneReleve("L", "2026-04-06", "VIR", D("12.50")),
        lambda: CreanceOuverte("C", "cpam", D("1"), JOUR),
        lambda: CreanceOuverte("C", TypeDebiteur.CPAM, 1.0, JOUR),
        lambda: CreanceOuverte("C", TypeDebiteur.CPAM, D("1"), JOUR, nom_patient=None),
        lambda: RemiseOuverte("R", JOUR, 10.0),
    ],
)
def test_faits_invalides_refuses(fabrique):
    with pytest.raises(TypeError):
        fabrique()


@pytest.mark.parametrize(
    ("motifs", "borne", "erreur"),
    [
        (["CPAM"], 10, TypeError),
        (("",), 10, ValueError),
        (("  ..",), 10, ValueError),
        (("CPAM",), 0, ValueError),
        (("CPAM",), True, TypeError),
    ],
)
def test_parametres_invalides_refuses(motifs, borne, erreur):
    with pytest.raises(erreur):
        ParametresRapprochement(motifs_cpam=motifs, max_creances_combinaison=borne)


def test_creance_a_plus_de_deux_decimales_refusee_dans_la_combinaison(parametres_rapprochement):
    creances = (creance_cpam("C1", "10.005", 10),)
    with pytest.raises(ValueError):
        proposer(ligne("VIR CPAM", "10.00"), creances, (), parametres_rapprochement)


def test_proposition_gelee():
    proposition = Proposition(TypeProposition.DIRECTE, ("F1",), None, "x")
    with pytest.raises(FrozenInstanceError):
        proposition.creances = ()
