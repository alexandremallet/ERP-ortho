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


@register.simple_tag
def bilan_de_l_acte(acte):
    """Décision D103 : le compte rendu de l'acte s'il existe, sinon None. Rien si l'acte
    n'est pas un bilan (une séance n'a pas de compte rendu) : renvoie ``False``.

    Lecture seule de ``apps.bilans`` : la création reste à ``bilans:acte`` (POST)."""
    try:
        from apps.bilans.models import Bilan
        from apps.bilans.services import est_acte_de_bilan
    except ImportError:  # module des comptes rendus absent : pas de bouton
        return False
    if acte is None or acte.pk is None or not est_acte_de_bilan(acte):
        return False
    return Bilan.objects.filter(acte_id=acte.pk).only("pk").first()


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
