"""Balise ``{% ajout_rapide %}`` : bouton « + » qui crée une fiche sans quitter l'écran
(décision D101 ; vue ``referentiels.ajout_rapide.vue``, script ``js/ajout_rapide.js``).

Usage : ``{% load ajout_rapide %}`` puis, à côté d'une recherche ou d'une liste ::

    {% ajout_rapide "patient" mode="radios" cible="#choix-patients" champ="patient"
                    recherche="#recherche-patient" lieu=visite.lieu strict=True %}

Genres : ``patient``, ``medecin``, ``contact``.

Ce que fait la page une fois la fiche créée (``mode``) :

- ``select`` : ``cible`` est une liste déroulante ; la fiche y est ajoutée, choisie, et
  l'évènement « change » part (l'enregistrement habituel du champ se fait) ;
- ``radios`` : ``cible`` contient des boutons radio de nom ``champ`` ; un bouton est
  ajouté pour la fiche et coché ;
- ``bouton`` : un bouton d'envoi (nom ``champ``) du formulaire ``formulaire`` est ajouté
  dans ``cible``, puis le formulaire part (si ses champs obligatoires sont remplis ;
  sinon ``si_incomplet`` est affiché) ;
- ``aller`` : ouvre l'adresse ``aller`` (``__pk__`` y est remplacé par la fiche) ;
- ``rafraichir`` : la zone ``cible`` de la page est relue sur le serveur (la liaison au
  patient ou au lieu est déjà faite par la fenêtre).

``recherche`` : champ dont le texte pré-remplit le nom. Contexte : ``lieu`` (lieu de vie
proposé), ``strict`` (lieu imposé), ``patient`` + ``role`` (contact lié au patient ; sans
rôle, il se choisit dans la fenêtre), ``rattacher`` (contact rattaché à ce lieu), ``type`` et
``type_fixe`` (type de contact proposé ou imposé).
"""
from urllib.parse import urlencode

from django import template
from django.urls import reverse

from ..ajout_rapide import GENRES, LIBELLES_BOUTON

register = template.Library()


def _pk(valeur):
    return getattr(valeur, "pk", valeur)


@register.inclusion_tag("referentiels/_ajout_rapide_bouton.html")
def ajout_rapide(genre, mode="", cible="", champ="", formulaire="", aller="",
                 recherche="", lieu=None, strict=False, patient=None, role="",
                 rattacher=None, type="", type_fixe=False, libelle="", si_incomplet=""):
    if genre not in GENRES:
        raise template.TemplateSyntaxError(f"ajout_rapide : genre inconnu « {genre} ».")
    parametres = {}
    if lieu:
        parametres["ctx_lieu"] = _pk(lieu)
        if strict:
            parametres["ctx_strict"] = "1"
    if patient:
        parametres["ctx_patient"] = _pk(patient)
        if role:
            parametres["ctx_role"] = role
    if rattacher:
        parametres["ctx_rattacher"] = _pk(rattacher)
    if type:
        parametres["ctx_type"] = type
        if type_fixe:
            parametres["ctx_type_fixe"] = "1"
    url = reverse("referentiels:ajout_rapide", args=[genre])
    if parametres:
        url += "?" + urlencode(parametres)
    attributs = [(nom, valeur) for nom, valeur in (
        ("mode", mode), ("cible", cible), ("champ", champ), ("formulaire", formulaire),
        ("aller", aller), ("recherche", recherche), ("si-incomplet", si_incomplet)) if valeur]
    return {"url": url, "libelle": libelle or LIBELLES_BOUTON[genre], "attributs": attributs}
