"""Balises de l'assistant.

    {% load assistant %}
    {% propositions objet %}                       bloc « L'assistant propose »
    {% propositions objet titre="Lecture de l'ordonnance" %}
    {% propositions objet competences="bilans.dictee." %}   filtre (codes, ou préfixes
                                                            terminés par un point)
    {% propositions objet actions="app/_actions_assistant.html" %}  gabarit de l'application
                                     inclus à côté de « Tout accepter » (`objet` dans son contexte)
    {% bouton_assistant objet "ordonnances.lecture" libelle="Lire l'ordonnance" %}
    {% pastille_assistant %}       lien « À vérifier » du menu, avec le nombre en attente
    {% resume_assistant %}         bloc compact de la page d'accueil

`propositions` et `bouton_assistant` ne rendent rien du tout quand l'assistant est éteint ;
`pastille_assistant` ne rend rien quand il est éteint ET que rien n'attend ;
`resume_assistant` ne rend rien quand rien n'attend.
Quand un résultat arrive ou qu'une proposition est acceptée, la réponse déclenche
l'événement `assistant-change` sur la page (en-tête `HX-Trigger-After-Swap`) : une zone
de la page hôte se recharge avec `hx-trigger="assistant-change from:body"`.
"""
from django import template

from .. import rendu

register = template.Library()


@register.simple_tag
def propositions(objet, titre=rendu.TITRE_DEFAUT, competences=None, actions=""):
    if objet is None or getattr(objet, "pk", None) is None:
        return ""
    return rendu.rendre_bloc(objet._meta.label_lower, objet.pk, titre, competences=competences,
                             actions=actions or "")


@register.simple_tag
def bouton_assistant(objet, code, libelle=rendu.LIBELLE_BOUTON, cle=""):
    if objet is None or getattr(objet, "pk", None) is None:
        return ""
    return rendu.rendre_bouton(objet._meta.label_lower, objet.pk, code, libelle, cle)


@register.simple_tag(takes_context=True)
def pastille_assistant(context):
    request = context.get("request")
    return rendu.rendre_pastille(getattr(request, "path", "") or "")


@register.simple_tag
def resume_assistant():
    return rendu.rendre_resume()
