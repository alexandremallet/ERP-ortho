"""Filtres d'affichage du socle : montants et nombres à la française."""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django import template

register = template.Library()

ESPACE = " "     # espace fine insécable (milliers)
INSECABLE = "\xa0"    # avant le symbole €


def euros_fr(montant) -> str:
    """Decimal("1234.5") → « 1 234,50 € » (espaces insécables)."""
    montant = Decimal(montant).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    signe = "−" if montant < 0 else ""
    entier, _, decimales = f"{abs(montant):,.2f}".partition(".")
    return f"{signe}{entier.replace(',', ESPACE)},{decimales}{INSECABLE}€"


@register.filter
def euros(valeur):
    if valeur is None or valeur == "":
        return "—"
    try:
        return euros_fr(valeur)
    except (InvalidOperation, TypeError, ValueError):
        return "—"


@register.filter
def pluriel(nombre, formes="s"):
    """{{ n }} facture{{ n|pluriel }} ; {{ n }} {{ n|pluriel:"part,parts" }}."""
    try:
        n = int(nombre)
    except (TypeError, ValueError):
        n = 0
    if "," in formes:
        singulier, _, multiple = formes.partition(",")
        return singulier if n <= 1 else multiple
    return "" if n <= 1 else formes


@register.simple_tag
def problemes_a_voir():
    """``{% problemes_a_voir as probleme %}`` : avertissement « 2 problèmes à voir » (lien
    vers Plus → Journal) tant que des incidents ne sont pas marqués « Vu » ; None sinon
    (décision D112 du 22/11/2026). Posé en haut de l'accueil pour être vu tout de suite."""
    from ..journaux import problemes_a_voir as avertissement

    return avertissement()
