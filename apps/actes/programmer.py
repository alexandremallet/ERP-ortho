"""« Programmer la visite » d'un patient (demande du 01/01/2027, décision D147).

Quand une demande arrive, l'utilisatrice crée le patient dans son établissement puis
choisit tout de suite le jour de la visite. Cet écran tient en une page : le jour, le
moment (matin, après-midi) et par où la demande est arrivée. Il enregistre la demande de
bilan et la rattache à LA visite de ce jour dans l'établissement, par les mêmes services
que l'écran des demandes (``demandes.creer_demande`` puis ``demandes.planifier``).
"""
from __future__ import annotations

import logging

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.referentiels.models import Patient
from apps.socle import horloge

from . import demandes as dem
from . import forms as f
from .models import CanalDemande, Demande, DemiJournee, Nomenclature, StatutDemande

logger = logging.getLogger("ortho.actes")


class ProgrammerVisiteForm(forms.Form):
    date = forms.DateField(
        label="Jour de la visite",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        error_messages={"required": "Choisissez le jour de la visite."})
    demi_journee = forms.ChoiceField(label="Moment", choices=DemiJournee.choices,
                                     required=False, widget=forms.RadioSelect)
    canal = forms.ChoiceField(label="Demande reçue par", choices=CanalDemande.choices,
                              widget=forms.RadioSelect, initial=CanalDemande.EMAIL)
    note = forms.CharField(label="Note (facultatif)", required=False, max_length=500,
                           widget=forms.Textarea(attrs={"rows": 2}))


def _demandes_ouvertes(patient: Patient) -> tuple[Demande | None, Demande | None]:
    """(demande qui attend un jour, demande déjà rattachée à une visite)."""
    ouvertes = list(Demande.objects.filter(patient=patient, statut__in=(
        StatutDemande.A_PLANIFIER, StatutDemande.PLANIFIEE)).select_related("visite__lieu")
        .order_by("date", "pk"))
    en_attente = next((d for d in ouvertes if d.statut == StatutDemande.A_PLANIFIER), None)
    planifiee = next((d for d in ouvertes if d.statut == StatutDemande.PLANIFIEE), None)
    return en_attente, planifiee


def _acte_envisage(lieu) -> Nomenclature | None:
    """Acte habituel du lieu. ``nomenclature_habituelle`` rend un identifiant (valeur
    initiale d'un formulaire) : ici il faut l'acte lui-même."""
    pk = f.nomenclature_habituelle(lieu)
    return Nomenclature.objects.filter(pk=pk).first() if pk else None


def _rendre(request, patient, form, en_attente, planifiee, status=200):
    return render(request, "actes/programmer.html", {
        "patient": patient, "lieu": patient.lieu_de_vie, "form": form,
        "en_attente": en_attente, "planifiee": planifiee, "dossier_patient": patient,
    }, status=status)


@require_http_methods(["GET", "POST"])
def programmer(request, pk: int):
    patient = get_object_or_404(Patient.objects.select_related("lieu_de_vie"), pk=pk)
    lieu = patient.lieu_de_vie
    retour = reverse("referentiels:lieu", args=[lieu.pk])
    if patient.est_archive or patient.est_decede or lieu.est_archive:
        messages.error(request, "Impossible de programmer une visite : ce patient (ou son "
                                "établissement) est archivé, ou le patient est décédé.")
        return redirect("referentiels:patient", pk=patient.pk)
    en_attente, planifiee = _demandes_ouvertes(patient)
    if request.method == "GET" or planifiee is not None:
        # Déjà programmé : l'écran le dit et renvoie vers la visite (on y déplace la demande).
        return _rendre(request, patient, ProgrammerVisiteForm(), en_attente, planifiee)
    form = ProgrammerVisiteForm(request.POST)
    if not form.is_valid():
        return _rendre(request, patient, form, en_attente, planifiee, status=422)
    d = form.cleaned_data
    try:
        with transaction.atomic():
            demande = en_attente or dem.creer_demande(
                date=horloge.aujourdhui(), canal=d["canal"],
                motif=dem.parametres().motif_par_defaut, patient=patient,
                nomenclature_prevue=_acte_envisage(lieu), note=d["note"],
                utilisateur=request.user)
            visite = dem.planifier([demande], d["date"], lieu, request.user,
                                   demi_journee=d["demi_journee"] or None)
    except (ValidationError, dem.DemandeInvalide) as erreur:
        for message in (erreur.messages if isinstance(erreur, ValidationError)
                        else [str(erreur)]):
            form.add_error(None, message)
        return _rendre(request, patient, form, en_attente, planifiee, status=422)
    moment = f" ({visite.get_demi_journee_display().lower()})" if visite.demi_journee else ""
    messages.success(request, f"{patient.reference} : visite programmée le "
                              f"{visite.date:%d/%m/%Y}{moment}.")
    logger.info("visite_programmee visite=%s demande=%s", visite.pk, demande.pk)
    # Retour à l'établissement : on y crée le patient suivant ; la visite y est listée.
    return redirect(retour)
