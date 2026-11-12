"""Tarifs et parts (brief §7 « Tarifs et parts », §12 lot 2), arrondi, pureté de regles/."""

import ast
import sys
from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from regles.argent import arrondir
from regles.tarifs import (
    AucuneGrilleEnVigueur,
    GrillesEnConflit,
    PartsActe,
    PartsIncoherentes,
    grille_en_vigueur,
    montant_acte,
    parts_acte,
    valider_parts_publiees,
)

DOSSIER_REGLES = Path(__file__).resolve().parents[2] / "regles"


# --- Arrondi -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("montant", "attendu"),
    [
        ("88.374", "88.37"),
        ("61.854", "61.85"),
        ("0.005", "0.01"),
        ("0.015", "0.02"),
        ("0.025", "0.03"),
        ("2.675", "2.68"),
        ("53.022", "53.02"),
        ("10", "10.00"),
    ],
)
def test_arrondir_demi_superieur(montant, attendu):
    assert arrondir(Decimal(montant)) == Decimal(attendu)
    assert str(arrondir(Decimal(montant))) == attendu


@pytest.mark.parametrize("interdit", [0.1, "1.00", True])
def test_arrondir_refuse_float_texte_et_booleen(interdit):
    with pytest.raises(TypeError):
        arrondir(interdit)


# --- Montant d'un acte ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("coefficient", "attendu"),
    [
        ("33.99", "88.37"),  # bilan initial, §12 lot 2
        ("23.79", "61.85"),  # bilan de renouvellement, §7 Tarifs règle 2
    ],
)
def test_montant_acte_au_01_03_2026(grille_2026, coefficient, attendu):
    grille = grille_en_vigueur([grille_2026], date(2026, 3, 1))
    assert montant_acte(Decimal(coefficient), grille) == Decimal(attendu)


def test_renouvellement_30_pour_cent_plus_bas(coefficient_bilan, coefficient_renouvellement):
    # §4 : 33,99 devient 23,79 (coefficients stockés tous deux par la nomenclature).
    assert (coefficient_bilan * Decimal("0.7")).quantize(Decimal("0.01")) == coefficient_renouvellement


def test_montant_acte_refuse_un_float(grille_2026):
    with pytest.raises(TypeError):
        montant_acte(33.99, grille_2026)


# --- Grille en vigueur ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("date_acte", "valeur_attendue", "montant_attendu"),
    [
        (date(2026, 2, 1), "2.50", "84.98"),  # acte passé : garde l'ancien tarif
        (date(2026, 2, 22), "2.50", "84.98"),  # veille du changement
        (date(2026, 2, 23), "2.60", "88.37"),  # jour d'effet
        (date(2026, 3, 1), "2.60", "88.37"),
    ],
)
def test_grille_en_vigueur_a_la_date_de_l_acte(
    grille_2025, grille_2026, coefficient_bilan, date_acte, valeur_attendue, montant_attendu
):
    for ordre in ([grille_2025, grille_2026], [grille_2026, grille_2025]):
        grille = grille_en_vigueur(ordre, date_acte)
        assert grille.valeur_lettre_cle_amo == Decimal(valeur_attendue)
        assert montant_acte(coefficient_bilan, grille) == Decimal(montant_attendu)


def test_aucune_grille_en_vigueur(grille_2026):
    with pytest.raises(AucuneGrilleEnVigueur):
        grille_en_vigueur([grille_2026], date(2026, 2, 22))
    with pytest.raises(AucuneGrilleEnVigueur):
        grille_en_vigueur([], date(2026, 3, 1))


def test_deux_grilles_a_la_meme_date_sont_refusees(grille_2026):
    doublon = replace(grille_2026, valeur_lettre_cle_amo=Decimal("2.70"))
    with pytest.raises(GrillesEnConflit):
        grille_en_vigueur([grille_2026, doublon], date(2026, 3, 1))


def test_grille_gelee(grille_2026):
    with pytest.raises(FrozenInstanceError):
        grille_2026.valeur_lettre_cle_amo = Decimal("3")


@pytest.mark.parametrize(
    ("champ", "valeur", "erreur"),
    [
        ("valeur_lettre_cle_amo", 2.6, TypeError),
        ("tarif_km", Decimal("-0.38"), ValueError),
        ("taux_part_obligatoire", Decimal("1.2"), ValueError),
        ("taux_part_obligatoire_indemnites", 0.6, TypeError),
        ("coefficients_ifn", {Decimal("15.6")}, TypeError),
        ("coefficients_ifn", frozenset({15.6}), TypeError),
        ("duree_ifs_jours", Decimal("35"), TypeError),
        ("duree_ifs_jours", -1, ValueError),
    ],
)
def test_grille_refuse_les_valeurs_invalides(grille_2026, champ, valeur, erreur):
    with pytest.raises(erreur):
        replace(grille_2026, **{champ: valeur})


# --- Parts ---------------------------------------------------------------------------


def test_bilan_parts_publiees_fno(grille_2026, coefficient_bilan, parts_fno_bilan):
    tarif = montant_acte(coefficient_bilan, grille_2026)
    parts = parts_acte(tarif, grille_2026, ald_en_rapport=False, parts_publiees=parts_fno_bilan)
    assert parts == PartsActe(Decimal("88.37"), Decimal("53.02"), Decimal("35.35"))


def test_bilan_parts_par_le_taux(grille_2026, coefficient_bilan):
    tarif = montant_acte(coefficient_bilan, grille_2026)
    parts = parts_acte(tarif, grille_2026, ald_en_rapport=False)
    assert parts == PartsActe(Decimal("88.37"), Decimal("53.02"), Decimal("35.35"))


@pytest.mark.parametrize("avec_parts_publiees", [False, True])
def test_bilan_en_rapport_avec_l_ald_pris_en_charge_a_100(
    grille_2026, coefficient_bilan, parts_fno_bilan, avec_parts_publiees
):
    tarif = montant_acte(coefficient_bilan, grille_2026)
    parts = parts_acte(
        tarif,
        grille_2026,
        ald_en_rapport=True,
        parts_publiees=parts_fno_bilan if avec_parts_publiees else None,
    )
    assert parts.part_obligatoire == Decimal("88.37")
    assert parts.ticket_moderateur == 0


def test_renouvellement_parts_par_le_taux(grille_2026, coefficient_renouvellement):
    tarif = montant_acte(coefficient_renouvellement, grille_2026)
    parts = parts_acte(tarif, grille_2026, ald_en_rapport=False)
    assert tarif == Decimal("61.85")
    assert parts.part_obligatoire == Decimal("37.11")  # 61,85 × 0,60 = 37,11
    assert parts.part_obligatoire + parts.ticket_moderateur == tarif


@pytest.mark.parametrize(
    ("tarif", "part_obligatoire", "ticket_moderateur"),
    [
        ("88.37", "53.02", "35.36"),  # un centime de trop
        ("88.37", "53.00", "35.35"),  # un manque
        ("88.37", "-1.00", "89.37"),  # part négative
    ],
)
def test_parts_incoherentes_refusees(tarif, part_obligatoire, ticket_moderateur):
    with pytest.raises(PartsIncoherentes):
        valider_parts_publiees(Decimal(tarif), Decimal(part_obligatoire), Decimal(ticket_moderateur))
    with pytest.raises(PartsIncoherentes):
        PartsActe(Decimal(tarif), Decimal(part_obligatoire), Decimal(ticket_moderateur))


def test_parts_publiees_coherentes_acceptees():
    valider_parts_publiees(Decimal("88.37"), Decimal("53.02"), Decimal("35.35"))


def test_parts_publiees_d_un_autre_tarif_refusees(grille_2026, parts_fno_bilan):
    with pytest.raises(PartsIncoherentes):
        parts_acte(Decimal("61.85"), grille_2026, ald_en_rapport=False, parts_publiees=parts_fno_bilan)


# --- Pureté du module regles/ --------------------------------------------------------


def _sources_regles():
    fichiers = sorted(DOSSIER_REGLES.glob("*.py"))
    assert fichiers, "aucun fichier trouvé dans regles/"
    return [(f.name, ast.parse(f.read_text(encoding="utf-8"))) for f in fichiers]


def _modules_importes(arbre):
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            for alias in noeud.names:
                yield alias.name
        elif isinstance(noeud, ast.ImportFrom):
            yield noeud.module or ""


@pytest.mark.parametrize(("nom", "arbre"), _sources_regles())
def test_regles_n_importe_pas_django(nom, arbre):
    importes = list(_modules_importes(arbre))
    assert not [m for m in importes if m.split(".")[0] == "django"], nom


@pytest.mark.parametrize(("nom", "arbre"), _sources_regles())
def test_regles_n_importe_que_la_bibliotheque_standard(nom, arbre):
    for module in _modules_importes(arbre):
        racine = module.split(".")[0]
        assert racine == "regles" or racine in sys.stdlib_module_names, f"{nom} : {module}"


@pytest.mark.parametrize(("nom", "arbre"), _sources_regles())
def test_regles_sans_horloge_ni_float(nom, arbre):
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Attribute):
            assert noeud.attr not in {"today", "now", "utcnow", "time"}, f"{nom} lit l'horloge"
        if isinstance(noeud, ast.Constant):
            assert not isinstance(noeud.value, float), f"{nom} contient un float littéral"
        if isinstance(noeud, ast.Name):
            assert noeud.id != "float", f"{nom} utilise float"
