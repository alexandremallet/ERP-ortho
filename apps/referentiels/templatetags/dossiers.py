"""Balises des référentiels.

- `{% arbre_dossiers %}` : arborescence Établissement › Patient › Historique (colonne
  gauche de base.html) ; lit `dossier_lieu` / `dossier_patient` dans le contexte.
- `{% champ_ref objet "nom" %}` : champ éditable en ligne, importance selon l'objet.
- `{{ objet|fiche }}` : URL de la fiche ; `{{ numero|tel }}` : cible d'un lien `tel:`.
"""
import re

from django import template

from .. import views

register = template.Library()


@register.inclusion_tag("referentiels/_arbre.html", takes_context=True)
def arbre_dossiers(context):
    request = context.get("request")
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"connecte": False}
    return {
        "connecte": True,
        **views.contexte_arbre(lieu=context.get("dossier_lieu"),
                               patient=context.get("dossier_patient")),
    }


@register.simple_tag
def champ_ref(objet, nom_champ, libelle=None, aide=""):
    return views.rendre_champ(objet, nom_champ, libelle=libelle, aide=aide)


@register.filter
def fiche(objet):
    return views.url_fiche(objet)


@register.filter
def tel(numero):
    """« 01 23 45 67 89 » → « 0123456789 » (le « + » international est conservé)."""
    return re.sub(r"[^\d+]", "", str(numero or ""))
