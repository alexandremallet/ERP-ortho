"""Balise des fiches lues par l'assistant en attente de relecture (décision D79).

    {% load fiches_a_relire %}
    {% fiches_a_relire objet_type="actes.demande" suite="/actes/demandes/" %}

Rend la liste (« Relire la fiche ») des fiches ouvertes, filtrées par type d'élément ou par
élément (`objet=`) ; rien s'il n'y en a pas.
"""
from django import template
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag
def fiches_a_relire(objet=None, objet_type="", suite="", titre=""):
    from apps.referentiels import fiches_proposees

    propositions = list(fiches_proposees.ouvertes(objet_type=objet_type or None, objet=objet))
    if not propositions:
        return ""
    return mark_safe(render_to_string("referentiels/_fiches_a_relire.html", {
        "propositions": propositions, "suite": suite, "titre": titre}))
