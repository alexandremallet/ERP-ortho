"""Déplacement (brief §4 IF/IK, §7 « Déplacement », contrôle des ordonnances règle 4)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from regles.circuits import Circuit, repartir
from regles.deplacement import (
    ActeDeVisite,
    ChoixPorteur,
    Deplacement,
    TypeIF,
    calculer_deplacement,
    choisir_acte_porteur,
    indemnite_kilometrique,
    montant_indemnite_forfaitaire,
    type_indemnite_forfaitaire,
)
from regles.tarifs import montant_acte, parts_acte

DATE_ACTE = date(2026, 3, 1)


# --- Indemnité kilométrique ----------------------------------------------------------


@pytest.mark.parametrize(
    ("km", "attendu"),
    [
        (Decimal("30"), "9.88"),  # 26 × 0,38, §7 Déplacement règle 3
        (30, "9.88"),
        (Decimal("3"), "0.00"),  # sous l'abattement
        (Decimal("4"), "0.00"),  # égal à l'abattement
        (Decimal("0"), "0.00"),
        (Decimal("5"), "0.38"),
        (Decimal("12.5"), "3.23"),  # 8,5 × 0,38 = 3,23
    ],
)
def test_indemnite_kilometrique(grille_2026, km, attendu):
    assert indemnite_kilometrique(km, grille_2026) == Decimal(attendu)


@pytest.mark.parametrize(("km", "erreur"), [(30.0, TypeError), (Decimal("-1"), ValueError)])
def test_indemnite_kilometrique_refuse(grille_2026, km, erreur):
    with pytest.raises(erreur):
        indemnite_kilometrique(km, grille_2026)


# --- Indemnité forfaitaire -----------------------------------------------------------


@pytest.mark.parametrize(
    ("coefficient", "sortie_hospitalisation", "attendu"),
    [
        ("33.99", None, TypeIF.IFD),
        ("15.6", None, TypeIF.IFN),
        ("15.60", None, TypeIF.IFN),
        ("15.7", None, TypeIF.IFN),
        ("15.5", None, TypeIF.IFD),
        ("33.99", DATE_ACTE, TypeIF.IFS),  # jour de sortie
        ("33.99", DATE_ACTE - timedelta(days=35), TypeIF.IFS),  # 35e jour : oui
        ("33.99", DATE_ACTE - timedelta(days=36), TypeIF.IFD),  # 36e jour : non
        ("33.99", DATE_ACTE + timedelta(days=1), TypeIF.IFD),  # sortie après l'acte
        ("15.6", DATE_ACTE - timedelta(days=10), TypeIF.IFN),  # IFN prioritaire (provisoire)
    ],
)
def test_type_indemnite_forfaitaire(grille_2026, coefficient, sortie_hospitalisation, attendu):
    assert (
        type_indemnite_forfaitaire(
            Decimal(coefficient),
            DATE_ACTE,
            grille_2026,
            date_sortie_hospitalisation=sortie_hospitalisation,
        )
        is attendu
    )


@pytest.mark.parametrize(
    ("type_if", "attendu"),
    [(TypeIF.IFD, "2.50"), (TypeIF.IFN, "4.00"), (TypeIF.IFS, "4.00")],
)
def test_montant_indemnite_forfaitaire(grille_2026, type_if, attendu):
    assert montant_indemnite_forfaitaire(type_if, grille_2026) == Decimal(attendu)


def test_calculer_deplacement(grille_2026):
    deplacement = calculer_deplacement(Decimal("30"), TypeIF.IFD, grille_2026)
    assert deplacement == Deplacement(TypeIF.IFD, Decimal("2.50"), Decimal("9.88"))
    assert deplacement.total == Decimal("12.38")


# --- Acte porteur du déplacement ------------------------------------------------------


def _acte(identifiant, *, realise=True, mention=False, ordre=None):
    return ActeDeVisite(
        identifiant=identifiant,
        realise=realise,
        mention_a_domicile=mention,
        ordre=identifiant if ordre is None else ordre,
    )


@pytest.mark.parametrize(
    ("actes", "attendu"),
    [
        pytest.param([], ChoixPorteur(None, False), id="aucun-acte"),
        pytest.param(
            [_acte(1, realise=False, mention=True), _acte(2, realise=False)],
            ChoixPorteur(None, False),
            id="aucun-acte-realise",
        ),
        pytest.param(
            [_acte(1), _acte(2), _acte(3)],
            ChoixPorteur(1, True),
            id="sans-mention-premier-saisi-et-mention-a-demander",
        ),
        pytest.param(
            [_acte(1), _acte(2, mention=True), _acte(3, mention=True)],
            ChoixPorteur(2, False),
            id="premier-acte-avec-mention",
        ),
        pytest.param(
            [_acte(1, mention=True, realise=False), _acte(2), _acte(3)],
            ChoixPorteur(2, True),
            id="mention-sur-acte-non-realise-ne-compte-pas",
        ),
        pytest.param(
            [_acte("c", ordre=3), _acte("a", ordre=1), _acte("b", ordre=2)],
            ChoixPorteur("a", True),
            id="ordre-de-saisie-pas-ordre-de-liste",
        ),
        pytest.param(
            [_acte("c", ordre=3, mention=True), _acte("a", ordre=1), _acte("b", ordre=2, mention=True)],
            ChoixPorteur("b", False),
            id="mention-la-plus-tot-saisie",
        ),
    ],
)
def test_choisir_acte_porteur(actes, attendu):
    assert choisir_acte_porteur(actes) == attendu


def test_choisir_acte_porteur_accepte_un_generateur():
    assert choisir_acte_porteur(a for a in [_acte(1), _acte(2, mention=True)]) == ChoixPorteur(2, False)


# --- Critère d'acceptation du lot 2 : trois bilans, une visite, 30 km A/R -------------


def test_trois_bilans_meme_jour_meme_lieu(grille_2026, coefficient_bilan):
    """§12 lot 2 : trois bilans le même jour dans un lieu à 30 km A/R = 277,49 €."""
    actes = [_acte(1), _acte(2), _acte(3)]
    porteur = choisir_acte_porteur(actes)
    deplacement = calculer_deplacement(
        Decimal("30"),
        type_indemnite_forfaitaire(coefficient_bilan, DATE_ACTE, grille_2026),
        grille_2026,
    )

    total = Decimal("0")
    nombre_ifd = nombre_ik = 0
    for acte in actes:
        tarif = montant_acte(coefficient_bilan, grille_2026)
        porte = acte.identifiant == porteur.identifiant
        deplacement_acte = deplacement.total if porte else Decimal("0")
        if porte:
            nombre_ifd += deplacement.type_if is TypeIF.IFD
            nombre_ik += deplacement.indemnite_kilometrique > 0
        parts = parts_acte(tarif, grille_2026, ald_en_rapport=False)
        total += repartir(Circuit.F, parts, deplacement_acte, grille_2026).total

    assert total == Decimal("277.49")  # 3 × 88,37 + 2,50 + 9,88
    assert nombre_ifd == 1
    assert nombre_ik == 1
