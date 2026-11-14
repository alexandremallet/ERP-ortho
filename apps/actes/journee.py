"""Écran « Ma journée » (proposition acceptée par l'utilisateur le 14/11/2026).

« Un écran unique pour la journée de visite : la liste des patients à voir, et pour
chacun trois gros boutons — "carte Vitale lue", "ordonnance photographiée", "bilan fait".
Pensé pour être utilisé debout, au doigt. »

- Pour chaque visite du jour (un lieu) : les patients qui ont déjà un acte ce jour-là dans
  ce lieu, et ceux des demandes de bilan planifiées sur cette visite qui n'ont pas encore
  d'acte.
- Chaque geste s'enregistre tout de suite (HTMX) par les services existants :
  ``services.enregistrer_acte`` pour les pièces et la réalisation, ``demandes.creer_acte``
  pour le premier « Bilan fait » d'une demande, avec la fenêtre de choix de l'entité de
  facturation sur un site qui en porte plusieurs (décision D12).
- Un acte facturé (figé) est en lecture seule.
- Aucune donnée clinique : ni motif, ni note, ni note de séance, ni intitulé d'acte.
- Aucun planning imposé : l'écran montre les visites déjà ouvertes (l'agenda papier reste
  la référence).
Journaux techniques : identifiants seulement.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_POST

from apps.referentiels.forms import champs_a_reposter
from apps.referentiels.models import Patient
from apps.referentiels.views import fenetre_entite, rattacher_entite
from apps.socle import horloge
from apps.socle.journal import tracer
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

from . import demandes as dem
from . import forms as f
from .models import (
    Acte,
    BasePriseEnCharge,
    CanalDemande,
    Demande,
    Nomenclature,
    Realisation,
    StatutDemande,
    Visite,
)
from .services import CODE_ACTE_FIGE, MESSAGE_ACTE_FIGE, enregistrer_acte

logger = logging.getLogger("ortho.actes")

# Geste de l'écran → champ de l'acte.
GESTES = {
    "carte-vitale": "carte_vitale",
    "attestation": "attestation_droits",
    "bilan-fait": "realisation",
}
PATIENTS_PROPOSES = 40

# DÉCISION PROVISOIRE : sur un patient dont le bilan n'est pas encore noté, les pièces
# (carte Vitale, attestation) ne se cochent qu'après « Bilan fait » : l'acte n'existe pas
# encore et le créer d'avance le noterait « réalisé ».
MESSAGE_PIECE_APRES_BILAN = "Se coche après « Bilan fait »."
MESSAGE_A_IDENTIFIER = "Patient à identifier : ouvrez la demande pour le choisir."
MESSAGE_ENTITE = ("Choisissez d'abord à quelle partie de l'établissement rattacher ce "
                  "patient.")


def _url_ou_vide(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def url_journee(jour: date, cle: str = "") -> str:
    url = reverse("actes:journee", args=[jour])
    return f"{url}#carte-{cle}" if cle else url


# --- Cartes des patients ------------------------------------------------------------------


@dataclass
class Carte:
    """Un patient à voir pendant une visite : un acte, ou une demande planifiée sans acte."""

    visite: Visite
    acte: Acte | None = None
    demande: Demande | None = None
    ordonnance_id: int | None = None
    etat: str = ""       # « ok » : enregistré ; « erreur » : refusé
    message: str = ""

    @property
    def cle(self) -> str:
        return f"acte-{self.acte.pk}" if self.acte is not None else f"demande-{self.demande.pk}"

    @property
    def patient(self) -> Patient | None:
        return self.acte.patient if self.acte is not None else self.demande.patient

    @property
    def nom(self) -> str:
        if self.acte is not None:
            return self.acte.patient.reference
        return self.demande.designation_patient

    @property
    def a_identifier(self) -> bool:
        return self.acte is None and self.demande.patient_id is None

    @property
    def vitale(self) -> bool:
        return bool(self.acte is not None and self.acte.carte_vitale)

    @property
    def attestation(self) -> bool:
        return bool(self.acte is not None and self.acte.attestation_droits)

    @property
    def bilan_fait(self) -> bool:
        return bool(self.acte is not None and self.acte.realisation == Realisation.REALISE)

    @property
    def non_realise(self) -> str:
        """« annulé » ou « manqué » pour un acte non réalisé, sinon vide."""
        if self.acte is None or self.acte.realisation == Realisation.REALISE:
            return ""
        return self.acte.get_realisation_display().lower()

    @property
    def aide_pieces(self) -> str:
        """Explication sous « Carte Vitale lue » quand le bilan n'est pas encore noté."""
        if self.acte is None and not self.a_identifier:
            return MESSAGE_PIECE_APRES_BILAN
        return ""

    @property
    def fige(self) -> bool:
        return bool(self.acte is not None and self.acte.est_fige)

    @property
    def sans_ordonnance(self) -> bool:
        """Acte déjà enregistré en accès direct (historique) : pas d'ordonnance attendue."""
        return bool(self.acte is not None
                    and self.acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT)

    @property
    def ordonnance(self) -> bool:
        return self.ordonnance_id is not None

    @property
    def ordonnance_a_photographier(self) -> bool:
        if self.ordonnance or self.sans_ordonnance:
            return False
        return not (self.acte is not None and not self.bilan_fait)

    @property
    def url_ordonnance(self) -> str:
        """Ordonnance déjà là : sa fiche. Sinon la capture existante, pour ce patient et cet
        acte (``apps.ordonnances``) ; une ordonnance photographiée avant l'acte va d'office à
        la demande (D24) puis à l'acte quand « Bilan fait » le crée."""
        if self.ordonnance_id is not None:
            return _url_ou_vide("ordonnances:fiche", self.ordonnance_id)
        if self.a_identifier or self.fige or self.sans_ordonnance:
            return ""
        capture = _url_ou_vide("ordonnances:nouvelle")
        if not capture:
            return ""
        parametres = {"patient": self.patient.pk}
        if self.acte is not None:
            parametres["acte"] = self.acte.pk
        return f"{capture}?{urlencode(parametres)}"

    @property
    def url_compte_rendu(self) -> str:
        return _url_ou_vide("bilans:acte", self.acte.pk) if self.acte is not None else ""

    @property
    def url_acte(self) -> str:
        return reverse("actes:acte", args=[self.acte.pk]) if self.acte is not None else ""

    @property
    def url_demande(self) -> str:
        return reverse("actes:demande", args=[self.demande.pk]) if self.demande else ""


def _ordonnances_des_actes(actes) -> dict[int, int]:
    """Acte → dernière ordonnance rattachée (lecture seule de ``apps.ordonnances``)."""
    from apps.ordonnances.models import Ordonnance

    resultat: dict[int, int] = {}
    lien = Ordonnance.actes.through
    for acte_id, ordonnance_id in lien.objects.filter(
            acte_id__in=[a.pk for a in actes]).values_list("acte_id", "ordonnance_id"):
        resultat[acte_id] = max(ordonnance_id, resultat.get(acte_id, 0))
    return resultat


def _relire_acte(pk: int) -> Acte:
    return Acte.objects.select_related("patient", "visite__lieu").get(pk=pk)


def carte_acte(acte: Acte, **extra) -> Carte:
    return Carte(acte.visite, acte=acte,
                 ordonnance_id=_ordonnances_des_actes([acte]).get(acte.pk), **extra)


def carte_demande(demande: Demande, **extra) -> Carte:
    courante = dem.ordonnance_courante(demande)
    return Carte(demande.visite, demande=demande,
                 ordonnance_id=courante.pk if courante is not None else None, **extra)


def cartes_de(visite: Visite) -> list[Carte]:
    """Patients à voir : actes de la visite, puis demandes planifiées sans acte (sauf si le
    patient a déjà un acte dans cette visite). Triés par nom, pour les retrouver vite."""
    actes = list(Acte.objects.filter(visite=visite).select_related("patient", "visite__lieu"))
    ordonnances = _ordonnances_des_actes(actes)
    cartes = [Carte(visite, acte=a, ordonnance_id=ordonnances.get(a.pk)) for a in actes]
    avec_acte = {a.patient_id for a in actes}
    for demande in (Demande.objects.filter(visite=visite, statut=StatutDemande.PLANIFIEE,
                                           acte__isnull=True)
                    .select_related("patient", "visite__lieu").order_by("pk")):
        # DÉCISION PROVISOIRE : un patient qui a déjà un acte dans la visite n'apparaît
        # qu'une fois (sa demande restée planifiée se règle depuis la fiche visite).
        if demande.patient_id is not None and demande.patient_id in avec_acte:
            continue
        cartes.append(carte_demande(demande))
    cartes.sort(key=lambda c: (c.nom.casefold(), c.cle))
    return cartes


def _nombre(n: int, singulier: str, pluriel: str) -> str:
    return f"{n} {singulier if n < 2 else pluriel}"


def resume(cartes: list[Carte]) -> str:
    """« 3 patients · 2 bilans faits · 1 ordonnance à photographier »."""
    return " · ".join((
        _nombre(len(cartes), "patient", "patients"),
        _nombre(sum(c.bilan_fait for c in cartes), "bilan fait", "bilans faits"),
        _nombre(sum(c.ordonnance_a_photographier for c in cartes),
                "ordonnance à photographier", "ordonnances à photographier"),
    ))


def _patients_a_ajouter(visite: Visite, cartes: list[Carte], recherche: str = "") -> dict:
    """Patients du lieu d'abord ; les autres seulement sur recherche. Ceux déjà sur la
    liste de la visite sont écartés."""
    deja = [c.patient.pk for c in cartes if c.patient is not None]
    mots = recherche.split()
    du_lieu = f.patients_possibles(visite.lieu).exclude(pk__in=deja)
    for mot in mots:
        du_lieu = du_lieu.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
    autres = []
    if mots:
        qs = (Patient.objects.filter(archive_le__isnull=True).exclude(pk__in=deja)
              .exclude(lieu_de_vie=visite.lieu).select_related("lieu_de_vie"))
        for mot in mots:
            qs = qs.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
        autres = list(qs.order_by("nom", "prenom")[:PATIENTS_PROPOSES])
    return {"du_lieu": list(du_lieu[:PATIENTS_PROPOSES]), "autres": autres,
            "recherche": recherche}


# --- Page -----------------------------------------------------------------------------------


def _contexte_page(jour: date, fenetre=None) -> dict:
    aujourd_hui = horloge.aujourdhui()
    blocs = []
    for visite in (Visite.objects.filter(date=jour).select_related("lieu")
                   .order_by("lieu__nom_affichage", "pk")):
        cartes = cartes_de(visite)
        blocs.append({"visite": visite, "cartes": cartes, "resume": resume(cartes),
                      **_patients_a_ajouter(visite, cartes)})
    return {
        "jour": jour,
        "aujourd_hui": aujourd_hui,
        "est_aujourdhui": jour == aujourd_hui,
        "url_veille": url_journee(jour - timedelta(days=1)),
        "url_lendemain": url_journee(jour + timedelta(days=1)),
        "url_aujourdhui": reverse("actes:journee"),
        "url_creer_visite": f"{reverse('actes:visites')}?{urlencode({'jour': jour.isoformat()})}",
        "blocs": blocs,
        "fenetre": fenetre,
        # Bouton « Lire une page de l'agenda » : seulement si l'assistant est allumé (D60).
        "assistant_agenda": _assistant_actif(),
    }


def _assistant_actif() -> bool:
    from apps.assistant import services as assistant

    return assistant.actif()


@require_GET
def journee(request, jour: date | None = None):
    jour = jour or horloge.aujourdhui()
    return render(request, "actes/journee.html", _contexte_page(jour))


# --- Réponses des gestes ----------------------------------------------------------------------


def _est_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _repondre(request, carte: Carte, status: int = 200, *, fenetre=None) -> HttpResponse:
    """HTMX : la carte, le résumé de la visite et la zone de la fenêtre (hors bande).
    Sans HTMX (fenêtre de choix, navigateur sans script) : retour à la page du jour."""
    if not _est_htmx(request):
        if carte.etat == "erreur" and carte.message:
            messages.error(request, carte.message)
        return redirect(url_journee(carte.visite.date, carte.cle))
    morceaux = [render_to_string("actes/_journee_carte.html", {"carte": carte}, request=request),
                render_to_string("actes/_journee_resume.html", {
                    "visite": carte.visite, "resume": resume(cartes_de(carte.visite)),
                    "oob": True}, request=request),
                render_to_string("referentiels/_zone_fenetre.html",
                                 {"fenetre": fenetre, "oob": True}, request=request)]
    return HttpResponse("".join(morceaux), status=status)


@require_POST
def geste_acte(request, pk: int, geste: str):
    """« Carte Vitale lue », « Attestation de droits », « Bilan fait » sur un acte : la
    valeur voulue est envoyée (« 1 » ou « 0 »), ce qui rend le geste sans effet s'il est
    répété. Toujours par ``services.enregistrer_acte`` (validation et recalcul)."""
    champ = GESTES.get(geste)
    if champ is None:
        raise Http404("Geste inconnu.")
    acte = get_object_or_404(Acte.objects.select_related("patient", "visite__lieu"), pk=pk)
    if acte.est_fige:
        return _repondre(request, carte_acte(acte, etat="erreur", message=MESSAGE_ACTE_FIGE), 409)
    voulu = request.POST.get("valeur") == "1"
    if champ == "realisation":
        if voulu:
            nouvelle = Realisation.REALISE
        elif acte.realisation == Realisation.REALISE:
            # DÉCISION PROVISOIRE : décocher « Bilan fait » note l'acte « annulé » (rien
            # n'est facturé) ; on ne supprime jamais un acte.
            nouvelle = Realisation.ANNULE
        else:
            nouvelle = acte.realisation
    else:
        nouvelle = voulu
    if getattr(acte, champ) == nouvelle:
        return _repondre(request, carte_acte(acte, etat="ok"))

    circuit_avant = acte.circuit
    setattr(acte, champ, nouvelle)
    try:
        with transaction.atomic():
            acte = enregistrer_acte(acte)
            tracer("modification", acte, utilisateur=request.user, champ=champ,
                   ecran="journee")
            if acte.circuit != circuit_avant:
                tracer("circuit_acte", acte, utilisateur=request.user, de=circuit_avant,
                       vers=acte.circuit)
    except ValidationError as erreur:
        status = 409 if getattr(erreur, "code", None) == CODE_ACTE_FIGE else 422
        return _repondre(request, carte_acte(_relire_acte(pk), etat="erreur",
                                             message=" ".join(erreur.messages)), status)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        return _repondre(request, carte_acte(_relire_acte(pk), etat="erreur",
                                             message=str(erreur)), 422)
    logger.info("journee_geste acte=%s champ=%s", acte.pk, champ)
    return _repondre(request, carte_acte(_relire_acte(acte.pk), etat="ok"))


def _entite_avant_acte(request, patient):
    from .views import _entite_avant_acte as choix

    return choix(request, patient)


@require_POST
def bilan_demande(request, pk: int):
    """Premier « Bilan fait » d'une demande planifiée : l'acte est créé par
    ``demandes.creer_acte`` (pré-rempli, ordonnance déjà reçue rattachée). Sur un site à
    plusieurs entités, la fenêtre de choix s'ouvre d'abord (D12) ; son choix revient ici
    par un envoi classique, puis retour à la page du jour."""
    demande = get_object_or_404(
        Demande.objects.select_related("patient", "visite__lieu", "acte"), pk=pk)
    if demande.acte_id is not None:
        # Deux touchers rapides : l'acte existe déjà, on rend sa carte.
        return _repondre(request, carte_acte(_relire_acte(demande.acte_id), etat="ok"))
    if demande.visite is None or demande.statut != StatutDemande.PLANIFIEE:
        messages.error(request, "Cette demande n'est plus planifiée : ouvrez-la pour voir où "
                                "elle en est.")
        cible = reverse("actes:demande", args=[demande.pk])
        if _est_htmx(request):
            reponse = HttpResponse(status=200)
            reponse["HX-Redirect"] = cible
            return reponse
        return redirect(cible)
    if demande.patient is None:
        return _repondre(request, carte_demande(demande, etat="erreur",
                                                message=MESSAGE_A_IDENTIFIER), 422)
    if request.POST.get("valeur") != "1":
        return _repondre(request, carte_demande(demande))

    patient = demande.patient
    entite, a_proposer = _entite_avant_acte(request, patient)
    if a_proposer:
        retour = url_journee(demande.visite.date)
        fenetre = fenetre_entite(
            patient_designation=patient.reference, lieu=patient.lieu_de_vie,
            entites=a_proposer, action=reverse("actes:journee_bilan_demande", args=[pk]),
            champs=champs_a_reposter(request.POST), annuler_url=retour,
            annuler_libelle="Annuler : le bilan n'est pas noté")
        if _est_htmx(request):
            return _repondre(request, carte_demande(demande, message=MESSAGE_ENTITE),
                             fenetre=fenetre)
        return render(request, "actes/journee.html",
                      _contexte_page(demande.visite.date, fenetre=fenetre))
    try:
        with transaction.atomic():
            if entite is not None:
                rattacher_entite(patient, entite, request.user)
            acte = dem.creer_acte(demande, request.user)
    except dem.DemandeInvalide as erreur:
        texte = str(erreur)
    except ValidationError as erreur:
        texte = " ".join(erreur.messages)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        texte = str(erreur)
    else:
        logger.info("journee_bilan demande=%s acte=%s", demande.pk, acte.pk)
        if not _est_htmx(request):
            messages.success(request, "Bilan noté : l'acte est créé.")
        return _repondre(request, carte_acte(_relire_acte(acte.pk), etat="ok"))
    demande.refresh_from_db()
    return _repondre(request, carte_demande(demande, etat="erreur", message=texte), 422)


# --- Ajouter un patient à la visite ------------------------------------------------------------


@require_GET
def patients(request, pk: int):
    """Fragment HTMX : patients à ajouter (du lieu d'abord, puis les autres)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    recherche = request.GET.get("q", "")[:100]
    return render(request, "actes/_journee_patients.html", {
        "visite": visite, **_patients_a_ajouter(visite, cartes_de(visite), recherche)})


@require_POST
def ajouter_patient(request, pk: int):
    """Ajoute un patient à la visite : une demande de bilan « sur place », planifiée sur
    cette visite. Le patient apparaît avec ses trois interrupteurs ; « Bilan fait » créera
    l'acte comme pour toute demande.

    # DÉCISION PROVISOIRE : passer par une demande (plutôt que créer l'acte tout de suite)
    # évite de noter « réalisé » un bilan pas encore fait ; l'acte envisagé est celui de la
    # dernière demande ou du dernier acte du lieu, modifiable sur la demande.
    """
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    retour = url_journee(visite.date)
    patient = Patient.objects.filter(pk=_entier(request.POST.get("patient")),
                                     archive_le__isnull=True).first()
    if patient is None:
        messages.error(request, "Choisissez un patient dans la liste.")
        return redirect(retour)
    for carte in cartes_de(visite):
        if carte.patient is not None and carte.patient.pk == patient.pk:
            messages.info(request, f"{patient.reference} est déjà sur la liste de cette visite.")
            return redirect(url_journee(visite.date, carte.cle))
    nomenclature = None
    habituelle = f.nomenclature_habituelle(visite.lieu)
    if habituelle is not None:
        nomenclature = Nomenclature.objects.filter(pk=habituelle).first()
    try:
        with transaction.atomic():
            demande = dem.creer_demande(
                date=visite.date, canal=CanalDemande.SUR_PLACE,
                motif=dem.parametres().motif_par_defaut, patient=patient, lieu=visite.lieu,
                nomenclature_prevue=nomenclature, utilisateur=request.user)
            dem.planifier([demande], visite.date, visite.lieu, request.user)
    except (ValidationError, dem.DemandeInvalide) as erreur:
        textes = erreur.messages if isinstance(erreur, ValidationError) else [str(erreur)]
        messages.error(request, " ".join(textes))
        return redirect(retour)
    logger.info("journee_patient_ajoute visite=%s demande=%s", visite.pk, demande.pk)
    messages.success(request, f"{patient.reference} ajouté(e) à la visite. Touchez « Bilan "
                              "fait » une fois le bilan réalisé.")
    return redirect(url_journee(visite.date, f"demande-{demande.pk}"))
