"""Balise `{% champ objet "nom_du_champ" %}` : un champ éditable en ligne (voir apps/socle/edition.py)."""
from django import template

from ..edition import rendre_champ

register = template.Library()


@register.simple_tag
def champ(objet, nom_champ, libelle=None, aide=""):
    return rendre_champ(objet, nom_champ, libelle=libelle, aide=aide)
