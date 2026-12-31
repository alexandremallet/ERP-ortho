"""Circuits de facturation et répartition (brief §6.5, §7 tableau des circuits et concordance ALD)."""

from decimal import Decimal

import pytest

from regles.circuits import (
    MOTIF_ALD_A_PRECISER,
    MOTIF_BASCULE_PAYEUR,
    MOTIF_DOTATION_GLOBALE,
    MOTIF_ORDONNANCE_ABSENTE,
    MOTIF_ORDONNANCE_NON_CONFORME,
    MOTIF_SANS_VITALE_NI_ATTESTATION,
    ALDPatient,
    Circuit,
    EtatBase,
    FaitsActe,
    FaitsIncoherents,
    ModeFacturationLieu,
    Repartition,
    ResultatCircuit,
    ZoneALD,
    ald_et_prescripteur_exiges,
    concordance_ald,
    determiner_circuit,
    repartir,
    zone_ald_exigee,
)
from regles.tarifs import PartsActe, montant_acte, parts_acte

AM = ModeFacturationLieu.ASSURANCE_MALADIE
PAR_PATIENT = ModeFacturationLieu.ETABLISSEMENT_PAR_PATIENT
MENSUEL = ModeFacturationLieu.ETABLISSEMENT_MENSUEL
CONFORME = EtatBase.ORDONNANCE_CONFORME
NON_CONFORME = EtatBase.ORDONNANCE_NON_CONFORME
ABSENTE = EtatBase.ORDONNANCE_ABSENTE
ACCES_DIRECT = EtatBase.ACCES_DIRECT
OUI, NON, INCONNUE = ALDPatient.OUI, ALDPatient.NON, ALDPatient.INCONNUE


def _faits(
    mode=AM,
    vitale=True,
    etat=CONFORME,
    zone=ZoneALD.HORS_ALD,
    ald=NON,
    declare=None,
    bascule=False,
):
    return FaitsActe(
        mode_facturation_lieu=mode,
        vitale_ou_attestation=vitale,
        etat_base=etat,
        zone_ald_ordonnance=zone,
        ald_patient=ald,
        ald_en_rapport_declare=declare,
        bascule_payeur_decidee=bascule,
    )


# --- Tableau de concordance ALD (§7, contrôle des ordonnances règle 3) ----------------


@pytest.mark.parametrize(
    ("zone", "ald_patient", "concordant"),
    [
        (ZoneALD.ALD, OUI, True),
        (ZoneALD.ALD, NON, False),
        (ZoneALD.ALD, INCONNUE, False),
        (ZoneALD.HORS_ALD, OUI, False),
        (ZoneALD.HORS_ALD, NON, True),
        (ZoneALD.HORS_ALD, INCONNUE, False),
    ],
)
def test_concordance_ald(zone, ald_patient, concordant):
    assert concordance_ald(zone, ald_patient) is concordant


# --- Tableau des circuits (§7) --------------------------------------------------------


@pytest.mark.parametrize(
    ("faits", "attendu"),
    [
        # A et B : dotation globale, quoi que disent les autres faits.
        pytest.param(_faits(mode=PAR_PATIENT), ResultatCircuit(Circuit.A, None, (MOTIF_DOTATION_GLOBALE,)), id="A"),
        pytest.param(
            _faits(mode=PAR_PATIENT, vitale=False, etat=ABSENTE, zone=None, ald=INCONNUE),
            ResultatCircuit(Circuit.A, None, (MOTIF_DOTATION_GLOBALE,)),
            id="A-sans-vitale-ni-ordonnance",
        ),
        pytest.param(_faits(mode=MENSUEL), ResultatCircuit(Circuit.B, None, (MOTIF_DOTATION_GLOBALE,)), id="B"),
        pytest.param(
            _faits(mode=MENSUEL, etat=CONFORME, zone=None, bascule=True),
            ResultatCircuit(Circuit.B, None, (MOTIF_DOTATION_GLOBALE,)),
            id="B-faits-incomplets-ignores",
        ),
        # C : Vitale, ordonnance conforme en zone ALD, fiche ALD oui.
        pytest.param(_faits(zone=ZoneALD.ALD, ald=OUI), ResultatCircuit(Circuit.C, True, ()), id="C"),
        # D : Vitale, ordonnance conforme hors ALD, fiche ALD non.
        pytest.param(_faits(zone=ZoneALD.HORS_ALD, ald=NON), ResultatCircuit(Circuit.D, False, ()), id="D"),
        # E : ordonnance absente ou non conforme, ou ALD à préciser.
        pytest.param(
            _faits(etat=ABSENTE, zone=None),
            ResultatCircuit(Circuit.E, None, (MOTIF_ORDONNANCE_ABSENTE,)),
            id="E-ordonnance-absente",
        ),
        pytest.param(
            _faits(etat=NON_CONFORME, zone=ZoneALD.HORS_ALD, ald=NON),
            ResultatCircuit(Circuit.E, None, (MOTIF_ORDONNANCE_NON_CONFORME,)),
            id="E-ordonnance-non-conforme",
        ),
        pytest.param(
            _faits(etat=NON_CONFORME, zone=ZoneALD.HORS_ALD, ald=OUI),
            ResultatCircuit(Circuit.E, None, (MOTIF_ORDONNANCE_NON_CONFORME, MOTIF_ALD_A_PRECISER)),
            id="E-non-conforme-et-ald-discordante",
        ),
        pytest.param(
            _faits(etat=NON_CONFORME, zone=None, ald=INCONNUE),
            ResultatCircuit(Circuit.E, None, (MOTIF_ORDONNANCE_NON_CONFORME,)),
            id="E-non-conforme-zone-inconnue",
        ),
        pytest.param(
            _faits(zone=ZoneALD.ALD, ald=NON),
            ResultatCircuit(Circuit.E, None, (MOTIF_ALD_A_PRECISER,)),
            id="E-ald-ordonnance-fiche-non",
        ),
        pytest.param(
            _faits(zone=ZoneALD.ALD, ald=INCONNUE),
            ResultatCircuit(Circuit.E, None, (MOTIF_ALD_A_PRECISER,)),
            id="E-ald-ordonnance-fiche-inconnue",
        ),
        pytest.param(
            _faits(zone=ZoneALD.HORS_ALD, ald=OUI),
            ResultatCircuit(Circuit.E, None, (MOTIF_ALD_A_PRECISER,)),
            id="E-hors-ald-ordonnance-fiche-oui",
        ),
        pytest.param(
            _faits(zone=ZoneALD.HORS_ALD, ald=INCONNUE),
            ResultatCircuit(Circuit.E, None, (MOTIF_ALD_A_PRECISER,)),
            id="E-hors-ald-ordonnance-fiche-inconnue",
        ),
        # F : ni Vitale ni attestation, ALD ou non.
        pytest.param(
            _faits(vitale=False, zone=ZoneALD.HORS_ALD, ald=NON),
            ResultatCircuit(Circuit.F, None, (MOTIF_SANS_VITALE_NI_ATTESTATION,)),
            id="F-hors-ald",
        ),
        pytest.param(
            _faits(vitale=False, zone=ZoneALD.ALD, ald=OUI),
            ResultatCircuit(Circuit.F, None, (MOTIF_SANS_VITALE_NI_ATTESTATION,)),
            id="F-ald",
        ),
        pytest.param(
            _faits(vitale=False, etat=ABSENTE, zone=None, ald=INCONNUE),
            ResultatCircuit(Circuit.F, None, (MOTIF_SANS_VITALE_NI_ATTESTATION,)),
            id="F-sans-ordonnance",
        ),
        pytest.param(
            _faits(vitale=False, etat=ACCES_DIRECT, zone=None, ald=OUI, declare=True),
            ResultatCircuit(Circuit.F, None, (MOTIF_SANS_VITALE_NI_ATTESTATION,)),
            id="F-acces-direct",
        ),
    ],
)
def test_tableau_des_circuits(faits, attendu):
    assert determiner_circuit(faits) == attendu


# --- Bascules E → F (§7 : ordonnance non obtenue après le délai) ----------------------


@pytest.mark.parametrize(
    ("faits", "motifs_attendus"),
    [
        pytest.param(
            _faits(etat=ABSENTE, zone=None, bascule=True),
            (MOTIF_ORDONNANCE_ABSENTE, MOTIF_BASCULE_PAYEUR),
            id="absente",
        ),
        pytest.param(
            _faits(etat=NON_CONFORME, bascule=True),
            (MOTIF_ORDONNANCE_NON_CONFORME, MOTIF_BASCULE_PAYEUR),
            id="non-conforme",
        ),
        pytest.param(
            _faits(zone=ZoneALD.ALD, ald=INCONNUE, bascule=True),
            (MOTIF_ALD_A_PRECISER, MOTIF_BASCULE_PAYEUR),
            id="ald-a-preciser",
        ),
        pytest.param(
            _faits(etat=ACCES_DIRECT, zone=None, ald=INCONNUE, bascule=True),
            (MOTIF_ALD_A_PRECISER, MOTIF_BASCULE_PAYEUR),
            id="acces-direct-ald-a-preciser",
        ),
    ],
)
def test_bascule_e_vers_f_decidee(faits, motifs_attendus):
    assert determiner_circuit(faits) == ResultatCircuit(Circuit.F, None, motifs_attendus)


@pytest.mark.parametrize(
    ("faits", "circuit"),
    [
        pytest.param(_faits(zone=ZoneALD.ALD, ald=OUI, bascule=True), Circuit.C, id="C-reste-C"),
        pytest.param(_faits(zone=ZoneALD.HORS_ALD, ald=NON, bascule=True), Circuit.D, id="D-reste-D"),
        pytest.param(_faits(mode=PAR_PATIENT, etat=ABSENTE, zone=None, bascule=True), Circuit.A, id="A-reste-A"),
    ],
)
def test_bascule_sans_effet_hors_attente(faits, circuit):
    """La bascule ne concerne que l'attente : elle ne change ni A, B, C ni D."""
    assert determiner_circuit(faits).circuit is circuit


def test_sans_bascule_l_attente_ne_bascule_jamais_seule():
    assert determiner_circuit(_faits(etat=ABSENTE, zone=None)).circuit is Circuit.E


# --- Accès direct (DÉCISION PROVISOIRE dans regles/circuits.py) -----------------------


@pytest.mark.parametrize(
    ("ald_patient", "declare", "circuit", "ald_en_rapport"),
    [
        (OUI, True, Circuit.C, True),
        (OUI, False, Circuit.D, False),
        (OUI, None, Circuit.E, None),
        (NON, None, Circuit.D, False),
        (NON, False, Circuit.D, False),
        (NON, True, Circuit.D, False),
        (INCONNUE, None, Circuit.E, None),
        (INCONNUE, True, Circuit.E, None),
        (INCONNUE, False, Circuit.E, None),
    ],
)
def test_acces_direct(ald_patient, declare, circuit, ald_en_rapport):
    resultat = determiner_circuit(_faits(etat=ACCES_DIRECT, zone=None, ald=ald_patient, declare=declare))
    assert resultat.circuit is circuit
    assert resultat.ald_en_rapport is ald_en_rapport
    if circuit is Circuit.E:
        assert resultat.motifs == (MOTIF_ALD_A_PRECISER,)


def test_ordonnance_conforme_sans_zone_ald_refusee():
    with pytest.raises(FaitsIncoherents):
        determiner_circuit(_faits(etat=CONFORME, zone=None))


# --- Décision D102 : en dotation globale, ALD et prescripteur ne bloquent rien -------------


@pytest.mark.parametrize("mode, exiges", [(AM, True), (PAR_PATIENT, False), (MENSUEL, False)])
def test_ald_et_prescripteur_exiges_seulement_pour_l_assurance_maladie(mode, exiges):
    assert ald_et_prescripteur_exiges(mode) is exiges


@pytest.mark.parametrize(
    "mode, etat, exigee",
    [
        (AM, CONFORME, True),
        (AM, NON_CONFORME, False),
        (AM, ABSENTE, False),
        (AM, ACCES_DIRECT, False),
        (PAR_PATIENT, CONFORME, False),
        (PAR_PATIENT, NON_CONFORME, False),
        (PAR_PATIENT, ABSENTE, False),
        (MENSUEL, CONFORME, False),
        (MENSUEL, NON_CONFORME, False),
        (MENSUEL, ABSENTE, False),
    ],
)
def test_zone_ald_exigee(mode, etat, exigee):
    assert zone_ald_exigee(mode, etat) is exigee


@pytest.mark.parametrize("mode, circuit", [(PAR_PATIENT, Circuit.A), (MENSUEL, Circuit.B)])
@pytest.mark.parametrize("etat", [CONFORME, NON_CONFORME, ABSENTE])
@pytest.mark.parametrize("ald", [OUI, NON, INCONNUE])
@pytest.mark.parametrize("vitale", [True, False])
def test_dotation_globale_sans_zone_ald_ni_ald_connue(mode, circuit, etat, ald, vitale):
    """Ordonnance conforme sans zone ALD, ALD patient inconnue : rien ne bloque (D102)."""
    resultat = determiner_circuit(_faits(mode=mode, vitale=vitale, etat=etat, zone=None, ald=ald))
    assert resultat == ResultatCircuit(circuit, None, (MOTIF_DOTATION_GLOBALE,))


@pytest.mark.parametrize(
    "motif",
    [
        MOTIF_DOTATION_GLOBALE,
        MOTIF_SANS_VITALE_NI_ATTESTATION,
        MOTIF_ORDONNANCE_ABSENTE,
        MOTIF_ORDONNANCE_NON_CONFORME,
        MOTIF_ALD_A_PRECISER,
        MOTIF_BASCULE_PAYEUR,
    ],
)
def test_motifs_sont_des_phrases_courtes(motif):
    assert isinstance(motif, str) and 0 < len(motif) <= 80


def test_valeurs_des_circuits():
    assert [c.value for c in Circuit] == ["A", "B", "C", "D", "E", "F"]


# --- Répartition (§6.5) ---------------------------------------------------------------


@pytest.fixture
def parts_bilan(grille_2026, coefficient_bilan, parts_fno_bilan):
    tarif = montant_acte(coefficient_bilan, grille_2026)
    return parts_acte(tarif, grille_2026, ald_en_rapport=False, parts_publiees=parts_fno_bilan)


@pytest.mark.parametrize(
    ("circuit", "cpam", "payeur", "etablissement"),
    [
        (Circuit.A, "0", "0", "88.37"),
        (Circuit.B, "0", "0", "88.37"),
        (Circuit.C, "88.37", "0", "0"),  # ALD avec Vitale : créance CPAM de 88,37 €
        (Circuit.D, "53.02", "35.35", "0"),  # hors ALD avec Vitale : facture de 35,35 €
        (Circuit.E, "0", "0", "0"),
        (Circuit.F, "0", "88.37", "0"),  # sans Vitale : facture de 88,37 €
    ],
)
def test_repartir_sans_deplacement(grille_2026, parts_bilan, circuit, cpam, payeur, etablissement):
    repartition = repartir(circuit, parts_bilan, Decimal("0"), grille_2026)
    assert repartition == Repartition(Decimal(cpam), Decimal(payeur), Decimal(etablissement))


@pytest.mark.parametrize(
    ("circuit", "cpam", "payeur", "etablissement"),
    [
        (Circuit.A, "0", "0", "100.75"),
        (Circuit.B, "0", "0", "100.75"),
        (Circuit.C, "100.75", "0", "0"),
        # D : 53,02 + arrondi(12,38 × 0,60 = 7,428) = 60,45 ; 35,35 + (12,38 − 7,43) = 40,30.
        (Circuit.D, "60.45", "40.30", "0"),
        (Circuit.E, "0", "0", "0"),
        (Circuit.F, "0", "100.75", "0"),
    ],
)
def test_repartir_avec_deplacement(grille_2026, parts_bilan, circuit, cpam, payeur, etablissement):
    deplacement = Decimal("12.38")  # IFD 2,50 + IK 9,88
    repartition = repartir(circuit, parts_bilan, deplacement, grille_2026)
    assert repartition == Repartition(Decimal(cpam), Decimal(payeur), Decimal(etablissement))


@pytest.mark.parametrize("circuit", [c for c in Circuit if c is not Circuit.E])
@pytest.mark.parametrize("deplacement", ["0", "0.01", "2.50", "4.03", "12.38", "13.33", "29.99"])
@pytest.mark.parametrize(
    "parts",
    [
        PartsActe(Decimal("88.37"), Decimal("53.02"), Decimal("35.35")),
        PartsActe(Decimal("61.85"), Decimal("37.11"), Decimal("24.74")),
        PartsActe(Decimal("40.56"), Decimal("24.34"), Decimal("16.22")),
    ],
)
def test_invariant_total_hors_attente(grille_2026, circuit, deplacement, parts):
    repartition = repartir(circuit, parts, Decimal(deplacement), grille_2026)
    assert repartition.total == parts.tarif + Decimal(deplacement)
    assert min(repartition.part_cpam, repartition.part_payeur, repartition.part_etablissement) >= 0


def test_repartir_refuse_un_float(grille_2026, parts_bilan):
    with pytest.raises(TypeError):
        repartir(Circuit.D, parts_bilan, 12.38, grille_2026)


def test_repartir_utilise_le_taux_des_indemnites_et_non_celui_des_actes(grille_2026, parts_bilan):
    from dataclasses import replace

    grille = replace(grille_2026, taux_part_obligatoire_indemnites=Decimal("1"))
    repartition = repartir(Circuit.D, parts_bilan, Decimal("12.38"), grille)
    assert repartition.part_cpam == Decimal("65.40")  # 53,02 + 12,38
    assert repartition.part_payeur == Decimal("35.35")
