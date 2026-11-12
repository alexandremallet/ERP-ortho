"""Historique des actes d'un patient, affiché sur sa fiche et dans l'arborescence.

Aucune donnée clinique : type d'acte, intitulé de nomenclature et circuit seulement.
Les notes de séance n'y figurent jamais.
"""
from django.urls import reverse

from .models import Acte


def actes_du_patient(patient):
    """Fournisseur pour `apps.referentiels.views.enregistrer_historique`."""
    elements = []
    actes = (
        Acte.objects.filter(patient=patient)
        .select_related("nomenclature")
        .order_by("-date", "-pk")
    )
    for acte in actes:
        libelle = f"{acte.get_type_display()} — {acte.nomenclature.libelle}"
        if not acte.est_realise:
            libelle += f" ({acte.get_realisation_display().lower()})"
        elif acte.circuit:
            libelle += f" · circuit {acte.circuit}"
        elements.append((acte.date, libelle, reverse("actes:acte", args=[acte.pk])))
    return elements
