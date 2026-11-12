"""Écrans de préparation de Soins 2000 (brief §6.10, annexe A).

- Liste du soir : tous les actes à passer dans Soins 2000, groupés par visite (date,
  lieu), avec leur statut, ce qui leur manque et le montant attendu.
- Fiche de saisie : les quatorze étapes de l'annexe A, chaque valeur avec un bouton
  « Copier » ; ouverture du dossier de l'ordonnance ; « Facturé dans Soins 2000 »,
  « Rejeté » (motif obligatoire), note libre (édition en ligne du socle).

Aucune vue de suppression, aucune télétransmission, aucun pilotage de Soins 2000, aucun
champ de code porteur CPS. Journaux techniques : identifiants seulement.
"""
from __future__ import annotations

import logging
from itertools import groupby

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.actes.models import Acte
from apps.documents.models import CheminHorsDocuments

from . import fiche as f
from . import services
from .forms import FiltreForm, RejetForm
from .models import STATUTS_A_PASSER, SaisieSoins2000, StatutSaisie

logger = logging.getLogger("ortho.soins2000")

FILTRE_A_PASSER = "a_passer"
FILTRE_TOUS = "tous"


def _choix_filtre():
    return [(FILTRE_A_PASSER, "À passer dans Soins 2000"), *StatutSaisie.choices,
            (FILTRE_TOUS, "Tous")]


def _ligne(saisie: SaisieSoins2000) -> dict:
    acte = saisie.acte
    return {
        "saisie": saisie,
        "acte": acte,
        "manques": f.ce_qui_manque(acte),
        "cotation": f.cotation(acte),
        "total": f.total_attendu(acte),
        "part_cpam_connue": acte.circuit in f.CIRCUITS_ASSURANCE_MALADIE,
    }


@require_GET
def liste(request):
    """La « liste du soir » (brief §6.10)."""
    services.actualiser_paiements()
    filtre = FiltreForm(request.GET or None, choix=_choix_filtre())
    choisi = FILTRE_A_PASSER
    if filtre.is_bound and filtre.is_valid() and filtre.cleaned_data["statut"]:
        choisi = filtre.cleaned_data["statut"]
    qs = (SaisieSoins2000.objects.filter(dans_la_liste=True)
          .select_related("acte__patient", "acte__nomenclature", "acte__visite__lieu",
                          "acte__prescripteur", "acte__grille")
          .order_by("-acte__date", "acte__visite__lieu__nom_affichage", "acte__visite_id",
                    "acte__ordre_saisie", "acte_id"))
    if choisi == FILTRE_A_PASSER:
        qs = qs.filter(statut__in=STATUTS_A_PASSER)
    elif choisi != FILTRE_TOUS:
        qs = qs.filter(statut=choisi)
    groupes = [
        {"visite": visite, "lignes": [_ligne(s) for s in saisies]}
        for visite, saisies in groupby(list(qs), key=lambda s: s.acte.visite)
    ]
    prets = SaisieSoins2000.objects.filter(
        dans_la_liste=True, statut=StatutSaisie.PRET_A_FACTURER).count()
    return render(request, "soins2000/liste.html", {
        "groupes": groupes, "filtre": filtre, "choisi": choisi, "prets": prets,
        "libelle_filtre": dict(_choix_filtre()).get(choisi, ""),
    })


def _saisie_ou_404(pk: int) -> SaisieSoins2000:
    acte = get_object_or_404(Acte, pk=pk)
    saisie = SaisieSoins2000.objects.filter(acte=acte).first() or services.synchroniser(acte)
    if saisie is None:
        raise Http404("Cet acte ne passe pas par Soins 2000.")
    return saisie


def _page_fiche(request, saisie: SaisieSoins2000, *, form_rejet=None, status=200):
    acte = (Acte.objects.select_related("patient", "nomenclature", "visite__lieu")
            .get(pk=saisie.acte_id))
    etapes = f.etapes(acte)
    image = f.image_ordonnance(acte) if f.sur_ordonnance(acte) else None
    return render(request, "soins2000/fiche.html", {
        "saisie": saisie,
        "acte": acte,
        "etapes": etapes,
        "complete": f.saisie_complete_possible(acte),
        "manques": f.ce_qui_manque(acte),
        "cotation": f.cotation(acte),
        "image": image,
        "form_rejet": form_rejet or RejetForm(),
        "peut_facturer": saisie.statut in (StatutSaisie.PRET_A_FACTURER, StatutSaisie.REJETE),
        "peut_rejeter": saisie.statut in (StatutSaisie.PRET_A_FACTURER, StatutSaisie.FACTURE,
                                          StatutSaisie.REJETE),
        "sans_carte": not acte.carte_vitale,
    }, status=status)


@require_GET
def fiche(request, pk: int):
    return _page_fiche(request, _saisie_ou_404(pk))


@require_POST
def marquer_facture(request, pk: int):
    saisie = _saisie_ou_404(pk)
    try:
        services.marquer_facture(saisie, request.user)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
        return redirect("soins2000:fiche", pk=pk)
    messages.success(request, "Acte noté facturé dans Soins 2000.")
    return redirect("soins2000:fiche", pk=pk)


@require_POST
def marquer_rejete(request, pk: int):
    saisie = _saisie_ou_404(pk)
    form = RejetForm(request.POST)
    if not form.is_valid():
        return _page_fiche(request, saisie, form_rejet=form, status=422)
    try:
        services.marquer_rejete(saisie, form.cleaned_data["motif"], request.user)
    except ValidationError as erreur:
        form.add_error(None, " ".join(erreur.messages))
        return _page_fiche(request, saisie, form_rejet=form, status=422)
    messages.success(request, "Rejet noté ; une tâche est ouverte pour le traiter.")
    return redirect("soins2000:fiche", pk=pk)


@require_POST
def ouvrir_dossier(request, pk: int):
    saisie = _saisie_ou_404(pk)
    try:
        ouvert = services.ouvrir_dossier(saisie.acte)
    except (services.DossierInaccessible, CheminHorsDocuments) as erreur:
        messages.error(request, str(erreur))
    else:
        if ouvert:
            messages.success(request, "Dossier de l'ordonnance ouvert dans l'Explorateur.")
        else:
            messages.info(request, "L'Explorateur ne s'ouvre pas sur ce poste : copiez le "
                                   "chemin de l'image à l'étape 8.")
    return redirect("soins2000:fiche", pk=pk)
