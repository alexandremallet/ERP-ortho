"""Ordonnances d'un patient, affichées dans l'historique de sa fiche et l'arborescence.

Aucune donnée clinique : date, verdict du contrôle, mention « corrigée » seulement.
"""
from django.urls import reverse
from django.utils import timezone

from .models import Ordonnance


def _date(ordonnance: Ordonnance):
    if ordonnance.date_ordonnance is not None:
        return ordonnance.date_ordonnance
    instant = ordonnance.recue_le or ordonnance.cree_le
    return timezone.localdate(instant)


def ordonnances_du_patient(patient):
    """Fournisseur pour `apps.referentiels.views.enregistrer_historique`."""
    elements = []
    for ordonnance in Ordonnance.objects.filter(patient=patient).order_by("-pk"):
        libelle = "Ordonnance"
        if ordonnance.date_ordonnance is not None:
            libelle += f" du {ordonnance.date_ordonnance:%d/%m/%Y}"
        else:
            libelle += " non datée"
        if ordonnance.remplace_id is not None:
            libelle += " (corrigée)"
        libelle += f" — {ordonnance.get_verdict_display().lower()}"
        elements.append((_date(ordonnance), libelle,
                         reverse("ordonnances:fiche", args=[ordonnance.pk])))
    return elements
