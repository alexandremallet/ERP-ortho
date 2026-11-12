"""Écrans du lot 2 « Actes et tarifs » (brief §3, §6.4, §6.11, §7 « Déplacement », « Tarifs »).

- Visites : liste, nouvelle visite (une seule par date et par lieu, aucun planning imposé),
  fiche visite = écran de travail sur le terrain, au doigt.
- Actes : chaque champ s'enregistre seul au changement, TOUJOURS par
  ``services.enregistrer_acte`` (validation + recalcul de toute la visite). La réponse
  rend le champ (200 « Enregistré ✓ », 422 saisie refusée et rien n'est enregistré,
  409 acte figé) et, hors bande (``hx-swap-oob``), l'en-tête de la visite, ses alertes
  et le résultat de chaque acte : le porteur du déplacement peut changer.
- Note de séance : section confidentielle de la fiche acte, jamais affichée ailleurs ;
  le journal trace l'action, jamais le texte.
- Tarifs : consultation des grilles datées et validation manuelle ; aucun montant ne se
  modifie à l'écran.

Aucune vue de suppression. Journaux techniques : identifiants seulement.
"""
import logging

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_GET, require_POST

from apps.socle import horloge
from apps.socle.avertissements import Avertissement
from apps.socle.journal import tracer
from apps.socle.models import Journal
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

from . import forms as f
from .models import (
    Acte,
    CircuitFacturation,
    GrilleTarifaire,
    Nomenclature,
    NoteSeance,
    Realisation,
    TarifActe,
    Visite,
)
from .services import CODE_ACTE_FIGE, MESSAGE_ACTE_FIGE, enregistrer_acte, total_visite, visite_pour

logger = logging.getLogger("ortho.actes")

VISITES_PAR_PAGE = 30
PATIENTS_AFFICHES = 60


def _url_ou_vide(nom: str, *args) -> str:
    """URL d'un autre module s'il existe déjà, sinon chaîne vide (écrans livrés en parallèle)."""
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


# --- Visites -------------------------------------------------------------------


def _visites_annotees():
    montant_ligne = ExpressionWrapper(
        F("actes__montant_acte") + F("actes__indemnite_forfaitaire")
        + F("actes__indemnite_kilometrique"),
        output_field=DecimalField(max_digits=11, decimal_places=2),
    )
    return (
        Visite.objects.select_related("lieu")
        .annotate(
            nb_actes=Count("actes", distinct=True),
            nb_attente=Count(
                "actes", filter=Q(actes__circuit=CircuitFacturation.E), distinct=True
            ),
            total=Sum(montant_ligne, filter=Q(actes__realisation=Realisation.REALISE)),
        )
        .order_by("-date", "-pk")
    )


def _page_visites(request, form_visite, status=200):
    filtre = f.FiltreVisitesForm(request.GET or None)
    qs = _visites_annotees()
    if filtre.is_bound and filtre.is_valid():
        if filtre.cleaned_data["lieu"]:
            qs = qs.filter(lieu=filtre.cleaned_data["lieu"])
        if filtre.cleaned_data["mois"]:
            annee, mois = filtre.cleaned_data["mois"]
            qs = qs.filter(date__year=annee, date__month=mois)
    page = Paginator(qs, VISITES_PAR_PAGE).get_page(request.GET.get("page"))
    return render(
        request,
        "actes/visites.html",
        {"page": page, "filtre": filtre, "form_visite": form_visite},
        status=status,
    )


@require_GET
def visites(request):
    return _page_visites(request, f.NouvelleVisiteForm(initial={"date": horloge.aujourdhui()}))


@require_POST
def nouvelle_visite(request):
    """Ouvre la visite de ce jour dans ce lieu, créée si besoin (jamais deux)."""
    form = f.NouvelleVisiteForm(request.POST)
    if not form.is_valid():
        return _page_visites(request, form, status=422)
    date, lieu = form.cleaned_data["date"], form.cleaned_data["lieu"]
    with transaction.atomic():
        existait = Visite.objects.filter(date=date, lieu=lieu).exists()
        visite = visite_pour(date, lieu)
        if not existait:
            tracer("visite_creee", visite, utilisateur=request.user, lieu=lieu.pk)
    return redirect("actes:visite", pk=visite.pk)


def _alertes_visite(visite: Visite) -> list[Avertissement]:
    alertes = []
    if visite.lieu.km_aller_retour is None:
        alertes.append(Avertissement(
            "attention",
            "Distance aller-retour du lieu inconnue : l'indemnité kilométrique est comptée "
            "à 0 €. Renseignez-la sur la fiche du lieu.",
            _url_ou_vide("referentiels:lieu", visite.lieu.pk),
        ))
    if visite.mention_a_domicile_a_demander:
        alertes.append(Avertissement(
            "attention",
            "Mention « à domicile » à demander : aucune ordonnance de la visite ne la porte, "
            "elle est exigée pour l'acte qui porte le déplacement.",
        ))
    try:
        grille = GrilleTarifaire.objects.en_vigueur(visite.date)
    except AucuneGrilleEnVigueur:
        alertes.append(Avertissement(
            "alerte",
            f"Aucune grille tarifaire en vigueur le {visite.date:%d/%m/%Y} : "
            "les actes de cette visite ne peuvent pas être chiffrés.",
            reverse("actes:tarifs"),
        ))
    else:
        if grille.validee_le is None:
            alertes.append(Avertissement(
                "attention",
                f"Grille tarifaire non validée : la grille du {grille.date_effet:%d/%m/%Y} "
                "appliquée à cette visite reste à vérifier et valider.",
                reverse("actes:grille", args=[grille.pk]),
            ))
    return alertes


def _contexte_visite(visite: Visite) -> dict:
    visite = Visite.objects.select_related("lieu").get(pk=visite.pk)
    actes = list(
        Acte.objects.filter(visite=visite)
        .select_related("patient", "nomenclature", "prescripteur", "grille", "visite__lieu")
        .order_by("ordre_saisie", "pk")
    )
    porteur = next((a for a in actes if a.pk == visite.acte_porteur_id), None)
    return {
        "visite": visite,
        "actes": actes,
        "porteur": porteur,
        "total": total_visite(visite),
        "alertes": _alertes_visite(visite),
        "url_lieu": _url_ou_vide("referentiels:lieu", visite.lieu.pk),
    }


def _patients_de(visite: Visite, recherche: str = ""):
    qs = f.patients_possibles(visite.lieu).select_related(
        "prescripteur_habituel", "medecin_traitant"
    )
    for mot in recherche.split():
        qs = qs.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
    total = qs.count()
    return list(qs[:PATIENTS_AFFICHES]), total


def _rendre_visite(request, visite: Visite, form_acte, status=200):
    contexte = _contexte_visite(visite)
    patients, nb_patients = _patients_de(contexte["visite"])
    selection = form_acte["patient"].value() if form_acte.is_bound else None
    contexte.update({
        "form_acte": form_acte,
        "patients": patients,
        "nb_patients": nb_patients,
        "patient_choisi": str(selection or ""),
        "url_creer_patient": _url_ou_vide("referentiels:creer_patient"),
        "page_actes": "visite",
    })
    return render(request, "actes/visite.html", contexte, status=status)


@require_GET
def visite(request, pk):
    visite = get_object_or_404(Visite, pk=pk)
    return _rendre_visite(request, visite, f.AjoutActeForm(visite))


@require_GET
def patients_visite(request, pk):
    """Fragment : patients actifs du lieu correspondant à la recherche (HTMX)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    patients, nb_patients = _patients_de(visite, request.GET.get("q", "")[:100])
    return render(request, "actes/_choix_patients.html", {
        "patients": patients,
        "nb_patients": nb_patients,
        "patient_choisi": request.GET.get("patient", ""),
    })


@require_POST
def ajouter_acte(request, pk):
    """Ajout rapide d'un acte : passe par enregistrer_acte (validation et recalcul)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    form = f.AjoutActeForm(visite, request.POST)
    if not form.is_valid():
        return _rendre_visite(request, visite, form, status=422)
    donnees = form.cleaned_data
    patient = donnees["patient"]
    acte = Acte(
        patient=patient,
        date=visite.date,
        visite=visite,
        type=donnees["type"],
        nomenclature=donnees["nomenclature"],
        prescripteur=donnees["prescripteur"] or f.prescripteur_par_defaut(patient),
    )
    try:
        with transaction.atomic():
            acte = enregistrer_acte(acte)
            tracer("acte_saisi", acte, utilisateur=request.user, visite=visite.pk,
                   circuit=acte.circuit)
    except ValidationError as erreur:
        form.add_error(None, erreur.messages)
        return _rendre_visite(request, visite, form, status=422)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        form.add_error(None, str(erreur))
        return _rendre_visite(request, visite, form, status=422)
    logger.info("acte_saisi acte=%s visite=%s", acte.pk, visite.pk)
    return redirect(f"{reverse('actes:visite', args=[visite.pk])}#acte-{acte.pk}")


# --- Édition en ligne d'un acte ------------------------------------------------------


def _relire(pk: int) -> Acte:
    return Acte.objects.select_related("visite__lieu", "patient").get(pk=pk)


def _fragments_hors_bande(acte: Acte, champ: str) -> list[str]:
    """En-tête, alertes et résultats de toute la visite, plus le détail des calculs de
    l'acte modifié : le porteur du déplacement et les montants peuvent changer."""
    contexte = {**_contexte_visite(acte.visite), "oob": True}
    morceaux = [
        render_to_string("actes/_visite_entete.html", contexte),
        render_to_string("actes/_visite_alertes.html", contexte),
    ]
    for autre in contexte["actes"]:
        morceaux.append(render_to_string("actes/_acte_titre.html", {"acte": autre, "oob": True}))
        morceaux.append(
            render_to_string("actes/_acte_resultats.html", {"acte": autre, "oob": True})
        )
        if autre.pk == acte.pk:
            morceaux.append(
                render_to_string("actes/_acte_calculs.html", {"acte": autre, "oob": True})
            )
            if champ == "base_prise_en_charge":
                for gabarit in ("actes/_groupe_ordonnance.html", "actes/_groupe_acces_direct.html"):
                    morceaux.append(render_to_string(gabarit, {"acte": autre, "oob": True}))
    return morceaux


def _refus(pk: int, champ: str, data, erreurs, status: int) -> HttpResponse:
    """Champ refusé : la saisie reste affichée, l'état (gris, verrou) vient de la base."""
    copie = _relire(pk)
    form = f.formulaire_champ(copie, champ, data=data)
    html = f.rendre_champ_acte(copie, champ, form=form, etat="erreur", erreurs=erreurs,
                               persistant=_relire(pk))
    return HttpResponse(html, status=status)


@require_POST
def champ_acte(request, pk, champ):
    if champ not in f.CHAMPS_ACTE:
        raise Http404("Champ non éditable.")
    acte = get_object_or_404(Acte.objects.select_related("visite__lieu", "patient"), pk=pk)
    if acte.est_fige:
        html = f.rendre_champ_acte(acte, champ, etat="erreur", erreurs=[MESSAGE_ACTE_FIGE])
        return HttpResponse(html, status=409)

    circuit_avant, visite_avant = acte.circuit, acte.visite_id
    form = f.formulaire_champ(acte, champ, data=request.POST)
    if not form.is_valid():
        html = f.rendre_champ_acte(acte, champ, form=form, etat="erreur", persistant=_relire(pk))
        return HttpResponse(html, status=422)
    if not form.has_changed():
        return HttpResponse(f.rendre_champ_acte(_relire(pk), champ, etat="ok"))

    try:
        with transaction.atomic():
            acte = enregistrer_acte(form.instance)
            tracer("modification", acte, utilisateur=request.user, champ=champ)
            if acte.circuit != circuit_avant:
                tracer("circuit_acte", acte, utilisateur=request.user,
                       de=circuit_avant, vers=acte.circuit)
    except ValidationError as erreur:
        status = 409 if getattr(erreur, "code", None) == CODE_ACTE_FIGE else 422
        return _refus(pk, champ, request.POST, erreur.messages, status)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        return _refus(pk, champ, request.POST, [str(erreur)], 422)
    logger.info("edition acte=%s champ=%s", acte.pk, champ)

    acte = _relire(acte.pk)
    morceaux = [f.rendre_champ_acte(acte, champ, etat="ok"), *_fragments_hors_bande(acte, champ)]
    reponse = HttpResponse("".join(morceaux))
    if acte.visite_id != visite_avant:
        reponse["HX-Refresh"] = "true"  # l'acte a changé de visite : tout l'écran change
    return reponse


# --- Fiche acte et note de séance ----------------------------------------------------


@require_GET
def acte(request, pk):
    acte = get_object_or_404(
        Acte.objects.select_related(
            "patient", "nomenclature", "prescripteur", "grille", "visite__lieu"
        ),
        pk=pk,
    )
    journal = Journal.objects.filter(objet_type="actes.acte", objet_id=acte.pk).select_related(
        "utilisateur"
    )[:50]
    return render(request, "actes/acte.html", {
        "acte": acte,
        "visite": acte.visite,
        "journal": journal,
        "notes": list(acte.notes_seance.all()),
        "page_actes": "acte",
        "url_patient": _url_ou_vide("referentiels:patient", acte.patient_id),
    })


def _rendre_notes(acte: Acte, nouvelle: NoteSeance | None = None) -> str:
    return render_to_string("actes/_notes.html", {
        "acte": acte,
        "notes": list(acte.notes_seance.all()),
        "nouvelle": nouvelle.pk if nouvelle else None,
    })


@require_POST
def nouvelle_note(request, pk):
    """Crée une note de séance (le texte n'est jamais journalisé)."""
    acte = get_object_or_404(Acte, pk=pk)
    texte = (request.POST.get("texte") or "").strip()
    note = None
    if texte:
        with transaction.atomic():
            note = NoteSeance(acte=acte, texte=texte)
            note.full_clean()
            note.save()
            tracer("note_seance_creee", note, utilisateur=request.user, acte=acte.pk)
        logger.info("note_seance_creee note=%s acte=%s", note.pk, acte.pk)
    return HttpResponse(_rendre_notes(acte, note))


@require_POST
def note(request, pk):
    """Modifie une note de séance ; une note ne se vide pas (on ne supprime pas)."""
    note = get_object_or_404(NoteSeance, pk=pk)
    texte = (request.POST.get("texte") or "").strip()
    if not texte:
        html = f.rendre_note(
            note, etat="erreur", valeur="",
            erreurs=["Une note ne se vide pas : on ne supprime pas, on corrige."],
        )
        return HttpResponse(html, status=422)
    if texte != note.texte:
        with transaction.atomic():
            note.texte = texte
            note.save(update_fields=["texte", "modifie_le"])
            tracer("note_seance_modifiee", note, utilisateur=request.user, acte=note.acte_id)
        logger.info("note_seance_modifiee note=%s acte=%s", note.pk, note.acte_id)
    return HttpResponse(f.rendre_note(note, etat="ok"))


# --- Tarifs et nomenclature ----------------------------------------------------------


@require_GET
def tarifs(request):
    aujourd_hui = horloge.aujourdhui()
    try:
        en_vigueur = GrilleTarifaire.objects.en_vigueur(aujourd_hui)
    except AucuneGrilleEnVigueur:
        en_vigueur = None
    return render(request, "actes/tarifs.html", {
        "grilles": GrilleTarifaire.objects.annotate(nb_tarifs=Count("tarifs"))
        .order_by("-date_effet"),
        "en_vigueur": en_vigueur,
        "aujourd_hui": aujourd_hui,
        "nomenclature": Nomenclature.objects.order_by("type", "code"),
    })


@require_GET
def grille(request, pk):
    grille = get_object_or_404(GrilleTarifaire, pk=pk)
    lignes: dict[int, dict] = {}
    for tarif in (
        TarifActe.objects.filter(grille=grille)
        .select_related("nomenclature")
        .order_by("nomenclature__type", "nomenclature__code", "renouvellement")
    ):
        ligne = lignes.setdefault(
            tarif.nomenclature_id,
            {"nomenclature": tarif.nomenclature, "initial": None, "renouvellement": None},
        )
        ligne["renouvellement" if tarif.renouvellement else "initial"] = tarif
    validation = (
        Journal.objects.filter(action="grille_validee", objet_type="actes.grilletarifaire",
                               objet_id=grille.pk)
        .select_related("utilisateur")
        .first()
    )
    return render(request, "actes/grille.html", {
        "grille": grille,
        "lignes": list(lignes.values()),
        "validation": validation,
        "nb_actes": grille.actes.count(),
    })


@require_POST
def valider_grille(request, pk):
    """Validation manuelle d'une grille (brief §7 Tarifs, règle 6), tracée au journal."""
    with transaction.atomic():
        grille = get_object_or_404(GrilleTarifaire, pk=pk)
        if grille.validee_le is not None:
            messages.info(request, f"La {grille} est déjà validée.")
        else:
            grille.validee_le = horloge.maintenant()
            grille.save(update_fields=["validee_le", "modifie_le"])
            tracer("grille_validee", grille, utilisateur=request.user,
                   date_effet=grille.date_effet.isoformat())
            messages.success(request, f"{grille} validée.")
    return redirect("actes:grille", pk=grille.pk)
