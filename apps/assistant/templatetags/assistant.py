"""Balises de l'assistant.

    {% load assistant %}
    {% propositions objet %}                       bloc « L'assistant propose »
    {% propositions objet titre="Lecture de l'ordonnance" %}
    {% bouton_assistant objet "ordonnances.lecture" libelle="Lire l'ordonnance" %}

Les deux balises ne rendent rien du tout quand l'assistant est éteint.
Quand un résultat arrive ou qu'une proposition est acceptée, la réponse déclenche
l'événement `assistant-change` sur la page (en-tête `HX-Trigger-After-Swap`) : une zone
de la page hôte se recharge avec `hx-trigger="assistant-change from:body"`.
"""
from django import template

from .. import rendu

register = template.Library()


@register.simple_tag
def propositions(objet, titre=rendu.TITRE_DEFAUT):
    if objet is None or getattr(objet, "pk", None) is None:
        return ""
    return rendu.rendre_bloc(objet._meta.label_lower, objet.pk, titre)


@register.simple_tag
def bouton_assistant(objet, code, libelle=rendu.LIBELLE_BOUTON, cle=""):
    if objet is None or getattr(objet, "pk", None) is None:
        return ""
    return rendu.rendre_bouton(objet._meta.label_lower, objet.pk, code, libelle, cle)
