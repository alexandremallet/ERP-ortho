"""« Démarrer l'acte » depuis la fiche d'un patient (refonte du 01/01/2027, décision D141).

Hiérarchie de l'interface : Établissement › Patient › Acte. Sur la fiche du patient, un
bouton ouvre cet écran : tout ce qui se décide avant de commencer tient sur une page
(carte Vitale, type de consultation, prescripteur, ALD, ordonnance, déplacement). « OK »
crée l'acte, dans la visite du jour à l'établissement du patient, par le même chemin que
les autres écrans (``services.enregistrer_acte`` : validation, circuit et montants), puis
ouvre la trame du compte rendu à remplir (un bilan) ou la fiche de l'acte (une séance).
"""
from __future__ import annotations

import logging

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.referentiels.models import ALD, Patient
from apps.referentiels.views import rattacher_entite
from apps.socle import horloge
from apps.socle.journal import tracer
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

from . import forms as f
from .models import Acte, BasePriseEnCharge, EtatOrdonnance, ZoneALDOrdonnance
from .reglages import acces_direct_propose
from .services import enregistrer_acte
from .views import _entite_avant_acte, _fenetre_entite_acte

logger = logging.getLogger("ortho.actes")

ETATS_ORDONNANCE = [
    (EtatOrdonnance.CONFORME.value, "Je l'ai, elle est conforme"),
    (EtatOrdonnance.NON_CONFORME.value, "Je l'ai, elle n'est pas conforme"),
    (EtatOrdonnance.ABSENTE.value, "Je ne l'ai pas encore"),
]
ZONES_ALD = [
    ("", "Non précisé"),
    (ZoneALDOrdonnance.ALD.value, "Partie ALD"),
    (ZoneALDOrdonnance.HORS_ALD.value, "Hors ALD"),
]
BASES = [
    (BasePriseEnCharge.ORDONNANCE.value, "Sur ordonnance"),
    (BasePriseEnCharge.ACCES_DIRECT.value, "Sans ordonnance (accès direct)"),
]


class DemarrerActeForm(forms.Form):
    date = forms.DateField(label="Date de l'acte",
                           widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    type = forms.ChoiceField(
        label="Type de consultation", choices=f.TYPES_ACTE_A_L_AJOUT, widget=forms.RadioSelect,
        error_messages={"required": f.MESSAGE_TYPE_A_L_AJOUT,
                        "invalid_choice": f.MESSAGE_TYPE_A_L_AJOUT})
    nomenclature = f._ChoixNomenclature(queryset=None, label="Acte réalisé",
                                        empty_label="— choisir l'acte —")
    carte_vitale = forms.BooleanField(label="Carte Vitale présente", required=False)
    attestation_droits = forms.BooleanField(label="Attestation de droits présente",
                                            required=False)
    prescripteur = forms.ModelChoiceField(queryset=None, required=False, label="Prescripteur",
                                          empty_label=f.PRESCRIPTEUR_DU_PATIENT)
    ald = forms.ChoiceField(label="Patient en ALD", choices=ALD.choices,
                            widget=forms.RadioSelect)
    base_prise_en_charge = forms.ChoiceField(label="Prise en charge", choices=BASES,
                                             widget=forms.RadioSelect)
    etat_ordonnance = forms.ChoiceField(label="Ordonnance", choices=ETATS_ORDONNANCE,
                                        widget=forms.RadioSelect)
    zone_ald_ordonnance = forms.ChoiceField(
        label="Sur l'ordonnance, l'acte est écrit en", choices=ZONES_ALD,
        widget=forms.RadioSelect, required=False)
    mention_a_domicile = forms.BooleanField(
        label="L'ordonnance porte la mention « à domicile »", required=False)
    deplacement_choisi = forms.BooleanField(
        label="Facturer le déplacement sur ce patient", required=False,
        help_text="Un seul patient par visite porte le déplacement. Sans case cochée, le "
                  "logiciel le choisit seul.")

    GROUPES = (
        ("Consultation", ("date", "type", "nomenclature")),
        ("Carte Vitale", ("carte_vitale", "attestation_droits")),
        ("Prescripteur et ALD", ("prescripteur", "ald")),
        ("Ordonnance", ("base_prise_en_charge", "etat_ordonnance", "zone_ald_ordonnance",
                        "mention_a_domicile")),
        ("Déplacement", ("deplacement_choisi",)),
    )

    def __init__(self, patient: Patient, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.patient = patient
        self.fields["nomenclature"].queryset = f.nomenclatures_possibles()
        self.fields["prescripteur"].queryset = f.medecins_possibles()
        if not acces_direct_propose():
            del self.fields["base_prise_en_charge"]
        if not patient.ald_et_prescripteur_exiges:
            # D102 : l'établissement paie lui-même ; l'ALD ne change rien à la facture.
            del self.fields["ald"]
            del self.fields["zone_ald_ordonnance"]
        if not self.is_bound:
            self.initial.setdefault("date", horloge.aujourdhui())
            self.initial.setdefault("etat_ordonnance", EtatOrdonnance.ABSENTE.value)
            self.initial.setdefault("base_prise_en_charge", BasePriseEnCharge.ORDONNANCE.value)
            self.initial.setdefault("ald", patient.ald)
            dernier = (Acte.objects.filter(visite__lieu=patient.lieu_de_vie)
                       .select_related("nomenclature").order_by("-date", "-pk").first())
            if dernier is not None and dernier.nomenclature.archive_le is None:
                self.initial.setdefault("nomenclature", dernier.nomenclature_id)
            defaut = f.prescripteur_par_defaut(patient)
            if defaut is not None and defaut.archive_le is None:
                self.initial.setdefault("prescripteur", defaut.pk)

    def groupes(self):
        """Champs présents, regroupés pour l'écran."""
        return [(titre, [self[nom] for nom in noms if nom in self.fields])
                for titre, noms in self.GROUPES
                if any(nom in self.fields for nom in noms)]


def _acte_du_formulaire(patient: Patient, donnees: dict) -> Acte:
    base = donnees.get("base_prise_en_charge") or BasePriseEnCharge.ORDONNANCE.value
    sur_ordonnance = base == BasePriseEnCharge.ORDONNANCE.value
    etat = donnees["etat_ordonnance"] if sur_ordonnance else EtatOrdonnance.ABSENTE.value
    return Acte(
        patient=patient, date=donnees["date"], type=donnees["type"],
        nomenclature=donnees["nomenclature"],
        prescripteur=donnees["prescripteur"] or f.prescripteur_par_defaut(patient),
        base_prise_en_charge=base, etat_ordonnance=etat,
        zone_ald_ordonnance=(donnees.get("zone_ald_ordonnance") or "")
        if etat != EtatOrdonnance.ABSENTE.value else "",
        mention_a_domicile=bool(donnees["mention_a_domicile"])
        and etat != EtatOrdonnance.ABSENTE.value,
        carte_vitale=donnees["carte_vitale"], attestation_droits=donnees["attestation_droits"],
        deplacement_choisi=donnees["deplacement_choisi"],
    )


def _suite(acte: Acte, utilisateur) -> str:
    """Adresse de l'écran suivant : la trame du compte rendu (bilan) ou la fiche de l'acte."""
    from apps.bilans import services as bilans

    if bilans.est_acte_de_bilan(acte):
        try:
            bilan = bilans.creer_pour_acte(acte, utilisateur)
        except bilans.ErreurBilan:
            return reverse("actes:acte", args=[acte.pk])
        return reverse("bilans:bilan", args=[bilan.pk])
    return reverse("actes:acte", args=[acte.pk])


def _rendre(request, patient: Patient, form, *, status: int = 200, fenetre=None):
    return render(request, "actes/demarrer.html", {
        "patient": patient, "lieu": patient.lieu_de_vie, "form": form, "fenetre": fenetre,
        "dossier_patient": patient,
    }, status=status)


@require_http_methods(["GET", "POST"])
def demarrer(request, pk: int):
    patient = get_object_or_404(Patient.objects.select_related(
        "lieu_de_vie", "prescripteur_habituel", "medecin_traitant"), pk=pk)
    fiche = reverse("referentiels:patient", args=[patient.pk])
    if patient.est_archive or patient.est_decede or patient.lieu_de_vie.est_archive:
        from django.contrib import messages

        messages.error(request, "Impossible de démarrer un acte : ce patient (ou son "
                                "établissement) est archivé, ou le patient est décédé.")
        return redirect(fiche)
    if request.method == "GET":
        return _rendre(request, patient, DemarrerActeForm(patient))
    form = DemarrerActeForm(patient, request.POST)
    if not form.is_valid():
        return _rendre(request, patient, form, status=422)
    donnees = form.cleaned_data
    entite, a_proposer = _entite_avant_acte(request, patient)
    if a_proposer:
        # L'acte n'est pas créé : la fenêtre demande d'abord l'entité (décision D12).
        return _rendre(request, patient, form, fenetre=_fenetre_entite_acte(
            request, patient, a_proposer, reverse("actes:demarrer", args=[patient.pk]), fiche))
    try:
        with transaction.atomic():
            if entite is not None:
                rattacher_entite(patient, entite, request.user)
            ald = donnees.get("ald")
            if ald and ald != patient.ald:
                # « Une information saisie une fois n'est jamais ressaisie » : l'ALD dite ici
                # va sur la fiche du patient, avant le calcul du circuit de l'acte.
                patient.ald = ald
                patient.save(update_fields=["ald", "modifie_le"])
                tracer("modification", patient, utilisateur=request.user, champ="ald")
            acte = enregistrer_acte(_acte_du_formulaire(patient, donnees))
            tracer("acte_saisi", acte, utilisateur=request.user, visite=acte.visite_id,
                   circuit=acte.circuit, origine="fiche_patient")
    except ValidationError as erreur:
        if hasattr(erreur, "error_dict"):
            for champ, erreurs in erreur.message_dict.items():
                form.add_error(champ if champ in form.fields else None, erreurs)
        else:
            form.add_error(None, erreur.messages)
        return _rendre(request, patient, form, status=422)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        form.add_error(None, str(erreur))
        return _rendre(request, patient, form, status=422)
    logger.info("acte_demarre acte=%s visite=%s", acte.pk, acte.visite_id)
    return redirect(_suite(acte, request.user))
