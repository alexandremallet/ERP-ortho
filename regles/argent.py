"""Montants : Decimal partout, arrondi au centime (brief §7 Tarifs, règle 1)."""

from decimal import ROUND_HALF_UP, Decimal

CENTIME = Decimal("0.01")
ZERO = Decimal("0.00")


def exiger_decimal(valeur: Decimal | int, nom: str = "valeur") -> Decimal:
    """Rend ``valeur`` en Decimal ; refuse float, bool et texte (jamais de float)."""
    if isinstance(valeur, bool) or not isinstance(valeur, (Decimal, int)):
        raise TypeError(f"{nom} doit être un Decimal (reçu : {type(valeur).__name__})")
    return Decimal(valeur)


def arrondir(montant: Decimal | int) -> Decimal:
    """Arrondit au centime, demi supérieur (ROUND_HALF_UP). Seule fonction d'arrondi."""
    return exiger_decimal(montant, "montant").quantize(CENTIME, rounding=ROUND_HALF_UP)
