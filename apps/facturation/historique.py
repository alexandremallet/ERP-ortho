"""Factures et avoirs d'un patient, dans l'historique de sa fiche et de l'arborescence.

Numéro, montant et statut seulement : ni intitulé d'acte, ni note de séance. Les
brouillons (sans numéro) n'y figurent pas.
"""
from django.urls import reverse

from .messages import euros
from .models import Avoir, Facture


def factures_du_patient(patient):
    """Fournisseur pour `apps.referentiels.views.enregistrer_historique`."""
    elements = []
    for facture in Facture.objects.filter(patient=patient).exclude(numero="").order_by("-pk"):
        url = reverse("facturation:facture", args=[facture.pk])
        libelle = (f"Facture {facture.numero} — {euros(facture.total)} — "
                   f"{facture.get_statut_display().lower()}")
        elements.append((facture.date_emission, libelle, url))
    for avoir in Avoir.objects.filter(facture__patient=patient).select_related("facture"):
        url = reverse("facturation:facture", args=[avoir.facture_id])
        libelle = (f"Avoir {avoir.numero} — {euros(avoir.montant)} — "
                   f"annule la facture {avoir.facture.numero}")
        elements.append((avoir.date_emission, libelle, url))
    return elements
