"""Balise ``{% terme "ald" %}`` : petit bouton « ? » qui ouvre l'explication d'un terme.

    {% load glossaire %}
    <h2>Circuit de facturation {% terme "circuit" %}</h2>

Rendu : un bouton accessible (``aria-expanded``, libellé « Explication : ALD ») suivi de
sa bulle. Avec JavaScript (static/js/socle.js), la bulle s'ouvre au toucher, se place
sans sortir de l'écran et se ferme au toucher dehors ou sur Échap. Sans JavaScript, elle
s'affiche tant que le bouton a le focus (CSS ``:focus-within``) : l'explication reste
lisible. Un code inconnu ne rend rien (et un test signale les codes inconnus des gabarits).

Tout est fait d'éléments « en ligne » (span, button) : la balise se pose dans un titre,
un en-tête de tableau ou un paragraphe. Pas dans un ``<label>`` (un bouton n'y a pas sa
place) : la poser juste après.
"""
from itertools import count

from django import template
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

from .. import glossaire

register = template.Library()

_compteur = count(1)


@register.simple_tag
def terme(code):
    fiche = glossaire.terme(str(code))
    if fiche is None:
        return ""
    identifiant = f"bulle-{fiche.code}-{next(_compteur)}"
    return mark_safe(render_to_string("socle/_terme.html",
                                      {"terme": fiche, "identifiant": identifiant}))
