"""Balises des écrans de facturation : `{% load facturation_ecrans %}`.

- `{{ montant|euros }}` : « 35,35 € », format des factures (``messages.euros``) ;
- `{% badge_facture facture %}` : statut de la facture en badge ;
- `{% badge_envoi envoi %}` : statut d'un envoi (envoyé, en attente du réseau, échec…).
"""
from decimal import Decimal, InvalidOperation

from django import template
from django.utils.html import format_html

from apps.documents.models import StatutEnvoi

from ..messages import euros as euros_fr
from ..models import StatutAttestation, StatutFacture

register = template.Library()

CLASSES_FACTURE = {
    StatutFacture.BROUILLON: "badge-attente",
    StatutFacture.EMISE: "badge-attention",
    StatutFacture.ENVOYEE: "badge-envoyee",
    StatutFacture.PAYEE: "badge-ok",
    StatutFacture.ANNULEE: "badge-annulee",
}
CLASSES_ENVOI = {
    StatutEnvoi.A_CONFIRMER: "badge-attente",
    StatutEnvoi.CONFIRME: "badge-attention",
    StatutEnvoi.EN_ATTENTE_RESEAU: "badge-attention",
    StatutEnvoi.ENVOYE: "badge-ok",
    StatutEnvoi.ECHEC: "badge-alerte",
    StatutEnvoi.ANNULE: "badge-annulee",
}
CLASSES_ATTESTATION = {
    StatutAttestation.DEMANDEE: "badge-attention",
    StatutAttestation.RELANCEE: "badge-attention",
    StatutAttestation.OBTENUE: "badge-ok",
    StatutAttestation.NON_OBTENUE: "badge-annulee",
}


@register.filter
def euros(valeur):
    if valeur is None or valeur == "":
        return "—"
    try:
        return euros_fr(Decimal(valeur))
    except (InvalidOperation, TypeError, ValueError):
        return "—"


def _badge(classe: str, texte: str):
    return format_html('<span class="badge {}">{}</span>', classe, texte)


@register.simple_tag
def badge_facture(facture):
    if facture.statut == StatutFacture.ANNULEE and not facture.numero:
        return _badge("badge-annulee", "Brouillon abandonné")
    return _badge(CLASSES_FACTURE.get(facture.statut, ""), facture.get_statut_display())


@register.simple_tag
def badge_envoi(envoi):
    texte = envoi.get_statut_display()
    if envoi.statut == StatutEnvoi.ENVOYE and envoi.simule:
        texte = f"{texte} (simulation)"
    return _badge(CLASSES_ENVOI.get(envoi.statut, ""), texte)


@register.simple_tag
def badge_attestation(demande):
    return _badge(CLASSES_ATTESTATION.get(demande.statut, ""), demande.get_statut_display())
