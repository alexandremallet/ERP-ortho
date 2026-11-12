"""Bilans d'un patient, affichés dans l'historique de sa fiche et l'arborescence.

Aucune donnée clinique : date, type de bilan et statut seulement.
"""
from django.urls import reverse

from .models import Bilan


def bilans_du_patient(patient):
    """Fournisseur pour `apps.referentiels.views.enregistrer_historique`."""
    elements = []
    bilans = (Bilan.objects.filter(acte__patient=patient).select_related("acte")
              .order_by("-acte__date", "-pk"))
    for bilan in bilans:
        libelle = f"Bilan de {bilan.get_type_bilan_display().lower()} — " \
                  f"{bilan.get_statut_display().lower()}"
        elements.append((bilan.acte.date, libelle, reverse("bilans:bilan", args=[bilan.pk])))
    return elements
