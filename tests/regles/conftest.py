"""Valeurs d'exemple du brief (§4, §7, §12 lot 2) : elles ne vivent qu'ici.

Grille 2026 : tarifs FNO au 23 février 2026. Grille 2025 : grille fictive d'avant,
lettre-clé à 2,50 € (valeur de la feuille de calcul existante, brief §4), pour tester
qu'un acte passé garde son ancien tarif.
"""

from datetime import date
from decimal import Decimal

import pytest

from regles.tarifs import GrilleTarifaire, PartsActe

BILAN_INITIAL = Decimal("33.99")
BILAN_RENOUVELLEMENT = Decimal("23.79")


def _grille(date_effet: date, valeur_lettre_cle_amo: str) -> GrilleTarifaire:
    return GrilleTarifaire(
        date_effet=date_effet,
        valeur_lettre_cle_amo=Decimal(valeur_lettre_cle_amo),
        ifd=Decimal("2.50"),
        ifn=Decimal("4.00"),
        ifs=Decimal("4.00"),
        tarif_km=Decimal("0.38"),
        abattement_km=Decimal("4"),
        taux_part_obligatoire=Decimal("0.60"),
        taux_part_obligatoire_indemnites=Decimal("0.60"),
        coefficients_ifn=frozenset({Decimal("15.6"), Decimal("15.7")}),
        duree_ifs_jours=35,
    )


@pytest.fixture
def grille_2026() -> GrilleTarifaire:
    return _grille(date(2026, 2, 23), "2.60")


@pytest.fixture
def grille_2025() -> GrilleTarifaire:
    return _grille(date(2025, 1, 1), "2.50")


@pytest.fixture
def coefficient_bilan() -> Decimal:
    return BILAN_INITIAL


@pytest.fixture
def coefficient_renouvellement() -> Decimal:
    return BILAN_RENOUVELLEMENT


@pytest.fixture
def parts_fno_bilan() -> PartsActe:
    """Parts publiées par la grille FNO pour le bilan 33,99 : 88,37 = 53,02 + 35,35."""
    return PartsActe(
        tarif=Decimal("88.37"),
        part_obligatoire=Decimal("53.02"),
        ticket_moderateur=Decimal("35.35"),
    )
