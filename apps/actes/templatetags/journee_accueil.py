"""Bloc « Aujourd'hui » de l'accueil (décision D75) : ``{% load journee_accueil %}{% aujourdhui %}``.

Le jour J, en haut de l'accueil : chaque visite du jour (lieu, demi-journée, nombre de
bilans prévus) et un gros lien vers « Ma journée ». Rien s'il n'y a pas de visite ce jour.
"""
from django import template

register = template.Library()


@register.inclusion_tag("actes/_accueil_aujourdhui.html")
def aujourdhui():
    from apps.socle import horloge

    from ..journee import visites_du_jour

    jour = horloge.aujourdhui()
    return {"jour": jour, "visites": visites_du_jour(jour)}
