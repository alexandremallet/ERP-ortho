"""Balises des écrans d'actes : `{% load actes_ecrans %}`.

- `{% champ_acte acte "carte_vitale" %}` : champ d'acte éditable en ligne, enregistré par
  `services.enregistrer_acte` (voir apps/actes/forms.py) ;
- `{{ montant|euros }}` : « 88,37 € » ;
- `{% pastille_circuit acte.circuit %}` : pastille A à F et libellé du brief (§7).
"""
from decimal import Decimal

from django import template
from django.utils.formats import number_format
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from ..forms import base_a_choisir as _base_a_choisir
from ..forms import rendre_champ_acte, rendre_note, rendre_nouvelle_note
from ..models import CircuitFacturation

register = template.Library()


@register.simple_tag
def champ_acte(acte, nom):
    return rendre_champ_acte(acte, nom)


@register.simple_tag
def champ_note(note, etat=""):
    """Note de séance éditable : à n'utiliser que dans la section confidentielle."""
    return rendre_note(note, etat=etat)


@register.simple_tag
def champ_nouvelle_note(acte):
    return rendre_nouvelle_note(acte)


@register.filter
def base_a_choisir(acte):
    """Le choix « Ordonnance / Accès direct » s'affiche-t-il pour cet acte ? (réglage
    « Proposer l'accès direct », ou acte déjà enregistré en accès direct)."""
    return _base_a_choisir(acte)


@register.filter
def euros(valeur):
    if valeur is None or valeur == "":
        return "—"
    return f"{number_format(Decimal(valeur), 2)} €"


@register.simple_tag
def pastille_circuit(circuit):
    if not circuit:
        return mark_safe('<span class="pastille pastille-vide">?</span> '
                         '<span class="circuit-libelle">Circuit non calculé</span>')
    libelle = CircuitFacturation(circuit).label
    return format_html(
        '<span class="pastille pastille-{0}" aria-hidden="true">{0}</span> '
        '<span class="circuit-libelle">{1}</span>',
        circuit,
        libelle,
    )
