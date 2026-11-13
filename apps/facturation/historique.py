"""Factures d'un patient (et pièces d'annulation de l'ancien système, avant la décision
D30), dans l'historique de sa fiche et de l'arborescence.

Numéro, montant et statut seulement : ni intitulé d'acte, ni note de séance. Les
brouillons (sans numéro) n'y figurent pas. Une facture d'établissement mensuelle (lot 6)
y figure pour chacun des patients qu'elle porte, avec le nom de l'établissement.
"""
from django.db.models import Q
from django.urls import reverse

from .messages import euros
from .models import Avoir, Facture, TypeFacture


def _du_patient(patient) -> Q:
    return Q(patient=patient) | Q(type=TypeFacture.ETABLISSEMENT, creances__patient=patient)


def factures_du_patient(patient):
    """Fournisseur pour `apps.referentiels.views.enregistrer_historique`."""
    elements = []
    factures = (Facture.objects.filter(_du_patient(patient)).exclude(numero="")
                .select_related("lieu", "entite").distinct().order_by("-pk"))
    for facture in factures:
        url = reverse("facturation:facture", args=[facture.pk])
        if facture.est_etablissement:
            libelle = (f"Facture d'établissement {facture.numero} ({facture.nom_affiche}) — "
                       f"{euros(facture.total)} — {facture.get_statut_display().lower()}")
        else:
            libelle = (f"Facture {facture.numero} — {euros(facture.total)} — "
                       f"{facture.get_statut_display().lower()}")
        elements.append((facture.date_emission, libelle, url))
    avoirs = (Avoir.objects.filter(facture__in=Facture.objects.filter(_du_patient(patient)))
              .select_related("facture").distinct())
    for avoir in avoirs:
        url = reverse("facturation:facture", args=[avoir.facture_id])
        libelle = (f"Pièce d'annulation {avoir.numero} (ancien système) — "
                   f"{euros(avoir.montant)} — annule la facture {avoir.facture.numero}")
        elements.append((avoir.date_emission, libelle, url))
    return elements
