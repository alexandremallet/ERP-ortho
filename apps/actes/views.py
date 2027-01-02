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
from datetime import timedelta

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

from apps.documents import envois
from apps.documents.models import Envoi, StatutEnvoi
from apps.referentiels.forms import champs_a_reposter, entite_postee
from apps.referentiels.models import Lieu, Patient, TypeLieu
from apps.referentiels.views import fenetre_entite, fenetre_entite_du_patient, rattacher_entite
from apps.socle import horloge
from apps.socle.avertissements import Avertissement
from apps.socle.journal import tracer
from apps.socle.models import Journal, Tache
from connecteurs.base import ConnecteurReelIndisponible
from regles import circuits as regles_circuits
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

from . import demandes as dem
from . import forms as f
from .models import (
    Acte,
    CanalDemande,
    CircuitFacturation,
    Demande,
    GrilleTarifaire,
    Nomenclature,
    NoteSeance,
    ParametresDemandes,
    Realisation,
    StatutDemande,
    TarifActe,
    Visite,
)
from .services import (
    CODE_ACTE_FIGE,
    CODE_ENTITE_A_CHOISIR,
    MESSAGE_ACTE_FIGE,
    actes_mention_a_demander,
    deplacement_a_venir,
    enregistrer_acte,
    entites_a_choisir,
    total_visite,
    visite_pour,
)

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
    from .vues_assistant import contexte_import_agenda

    return render(
        request,
        "actes/visites.html",
        {"page": page, "filtre": filtre, "form_visite": form_visite,
         "agenda": contexte_import_agenda()},
        status=status,
    )


@require_GET
def visites(request):
    """``?jour=AAAA-MM-JJ`` (lien « Créer une visite » de « Ma journée ») pré-remplit la date."""
    from datetime import date as _date

    try:
        jour = _date.fromisoformat(request.GET.get("jour") or "")
    except ValueError:
        jour = horloge.aujourdhui()
    return _page_visites(request, f.NouvelleVisiteForm(initial={"date": jour}))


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
        if visite.lieu.en_dotation_globale:
            texte = ("Mention « à domicile » à demander : aucune ordonnance de la visite ne "
                     "la porte, elle est exigée pour l'acte qui porte le déplacement.")
        elif visite.lieu.type == TypeLieu.DOMICILE and (
                len(demandees := actes_mention_a_demander(visite)) > 1
                or visite.acte_porteur_prevu_id not in demandees):
            # Décisions D115 et D126 : à domicile, la mention doit figurer sur l'ordonnance
            # de chaque patient ; elle est demandée pour chaque ordonnance qui ne la porte
            # pas, et ces actes attendent. Le déplacement reste facturé une seule fois.
            texte = ("Mention « à domicile » à demander : comme la visite a lieu au "
                     "domicile, elle doit figurer sur l'ordonnance de chaque patient. Elle "
                     "est demandée au médecin de chaque patient dont l'ordonnance ne la "
                     "porte pas ; ces actes attendent l'ordonnance corrigée. Le déplacement "
                     "n'est facturé qu'une fois.")
        else:
            # Décision D90 : la mention est demandée au médecin de l'acte qui porte le
            # déplacement ; celui-ci sera facturé avec cet acte au retour de l'ordonnance.
            texte = ("Mention « à domicile » à demander : aucune ordonnance de la visite ne "
                     "la porte. Elle est demandée pour l'acte qui porte le déplacement ; le "
                     "déplacement sera facturé avec cet acte au retour de l'ordonnance.")
        alertes.append(Avertissement("attention", texte))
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
    # Décisions D115 et D126 : à domicile, la mention « à domicile » est demandée pour
    # chaque acte dont l'ordonnance ne la porte pas, même si une autre l'a déjà ; ceux qui
    # ne portent pas le déplacement sont listés à part.
    autres_mention = []
    porteur_mention_demandee = False
    if visite.mention_a_domicile_a_demander and visite.lieu.type == TypeLieu.DOMICILE:
        demandees = actes_mention_a_demander(visite)
        autres_mention = [a for a in actes if a.pk in demandees
                          and (porteur is None or a.pk != porteur.pk)]
        porteur_mention_demandee = porteur is not None and porteur.pk in demandees
    return {
        "visite": visite,
        "actes": actes,
        "porteur": porteur,
        "autres_mention_a_domicile": autres_mention,
        "porteur_mention_demandee": porteur_mention_demandee,
        # Décision D90 : aucune ordonnance de la visite ne porte « à domicile » (hors
        # dotation globale) ; le porteur attend son ordonnance et facturera le déplacement
        # à son retour.
        "porteur_attend_ordonnance": bool(
            porteur is not None and not porteur.est_fige
            and visite.mention_a_domicile_a_demander
            and porteur.circuit == CircuitFacturation.E),
        "total": total_visite(visite),
        "deplacement_a_venir": deplacement_a_venir(visite),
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


def _prescripteur_facultatif(visite: Visite) -> bool:
    """Décision D102 : établissement en facture par patient ou mensuelle."""
    return not regles_circuits.ald_et_prescripteur_exiges(
        regles_circuits.ModeFacturationLieu(visite.lieu.mode_facturation))


def _rendre_visite(request, visite: Visite, form_acte, status=200, fenetre=None):
    contexte = _contexte_visite(visite)
    patients, nb_patients = _patients_de(contexte["visite"])
    selection = form_acte["patient"].value() if form_acte.is_bound else None
    contexte.update({
        "form_acte": form_acte,
        "patients": patients,
        "nb_patients": nb_patients,
        "patient_choisi": str(selection or ""),
        "prescripteur_facultatif": _prescripteur_facultatif(contexte["visite"]),
        "url_creer_patient": _url_ou_vide("referentiels:creer_patient"),
        "page_actes": "visite",
        "fenetre": fenetre,
        **_contexte_demandes_visite(contexte["visite"]),
    })
    return render(request, "actes/visite.html", contexte, status=status)


def _fenetre_entite_acte(request, patient: Patient, entites, action: str, retour: str) -> dict:
    """Fenêtre de choix obligatoire avant d'ajouter un acte (décision D12) : la saisie est
    renvoyée telle quelle avec l'entité choisie ; « Annuler » abandonne l'ajout."""
    return fenetre_entite(
        patient_designation=patient.reference, lieu=patient.lieu_de_vie, entites=entites,
        action=action, champs=champs_a_reposter(request.POST), annuler_url=retour,
        annuler_libelle="Annuler l'ajout de l'acte")


def _entite_avant_acte(request, patient: Patient):
    """(entité choisie à enregistrer, entités à proposer) pour un nouvel acte (D12).

    Rien à demander : (None, []). Choix posté et valide : (entité, []). Sinon : (None,
    entités) et la fenêtre doit s'ouvrir.
    """
    entites = entites_a_choisir(patient)
    if not entites:
        return None, []
    entite = entite_postee(request.POST, patient.lieu_de_vie)
    if entite is not None:
        return entite, []
    return None, entites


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
        "prescripteur_facultatif": _prescripteur_facultatif(visite),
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
    retour = reverse("actes:visite", args=[visite.pk])
    entite, a_proposer = _entite_avant_acte(request, patient)
    if a_proposer:
        # L'acte n'est pas créé : la fenêtre demande d'abord l'entité (décision D12).
        return _rendre_visite(request, visite, form, fenetre=_fenetre_entite_acte(
            request, patient, a_proposer, reverse("actes:ajouter_acte", args=[visite.pk]),
            retour))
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
            if entite is not None:
                rattacher_entite(patient, entite, request.user)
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


def _page_actes(request, acte: Acte) -> str:
    """Écran d'où vient la saisie (en-tête HTMX ``HX-Current-URL``) : « acte » pour la fiche
    de l'acte, « visite » sinon. Les fragments hors bande s'affichent comme sur la page."""
    from urllib.parse import urlsplit

    courante = urlsplit(request.headers.get("HX-Current-URL", "")).path
    return "acte" if courante == reverse("actes:acte", args=[acte.pk]) else "visite"


def _fragments_hors_bande(acte: Acte, champ: str, page_actes: str = "visite") -> list[str]:
    """En-tête, alertes et résultats de toute la visite, plus le détail des calculs de
    l'acte modifié : le porteur du déplacement et les montants peuvent changer.

    Sur la fiche d'un acte (``page_actes == "acte"``), seuls les blocs de cet acte existent
    dans la page : on n'envoie qu'eux (ni en-tête de visite ni autres actes, sans cible)."""
    contexte = {**_contexte_visite(acte.visite), "oob": True}
    morceaux = []
    if page_actes != "acte":
        morceaux += [
            render_to_string("actes/_visite_entete.html", contexte),
            render_to_string("actes/_visite_alertes.html", contexte),
        ]
    for autre in contexte["actes"]:
        if page_actes == "acte" and autre.pk != acte.pk:
            continue
        commun = {"acte": autre, "porteur": contexte["porteur"], "oob": True,
                  "page_actes": page_actes}
        morceaux.append(render_to_string("actes/_acte_titre.html", {"acte": autre, "oob": True}))
        morceaux.append(render_to_string("actes/_acte_resultats.html", commun))
        morceaux.append(render_to_string("actes/_acte_deplacement.html", commun))
        if champ == "deplacement_choisi" and autre.pk != acte.pk:
            # Cocher un acte décoche les autres de la visite : leurs interrupteurs suivent.
            morceaux.append(f.rendre_champ_acte(autre, "deplacement_choisi", oob=True))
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
    porteur_avant = acte.visite.acte_porteur_id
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
            visite_apres = Visite.objects.get(pk=acte.visite_id)
            if acte.visite_id == visite_avant and visite_apres.acte_porteur_id != porteur_avant:
                tracer("deplacement_porteur", visite_apres, utilisateur=request.user,
                       de=porteur_avant, vers=visite_apres.acte_porteur_id,
                       en_attente=visite_apres.deplacement_en_attente)
    except ValidationError as erreur:
        status = 409 if getattr(erreur, "code", None) == CODE_ACTE_FIGE else 422
        return _refus(pk, champ, request.POST, erreur.messages, status)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        return _refus(pk, champ, request.POST, [str(erreur)], 422)
    logger.info("edition acte=%s champ=%s", acte.pk, champ)

    acte = _relire(acte.pk)
    morceaux = [f.rendre_champ_acte(acte, champ, etat="ok"),
                *_fragments_hors_bande(acte, champ, _page_actes(request, acte))]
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
    porteur = None
    if acte.visite.acte_porteur_id is not None:
        porteur = Acte.objects.select_related("patient").filter(
            pk=acte.visite.acte_porteur_id).first()
    return render(request, "actes/acte.html", {
        "acte": acte,
        "visite": acte.visite,
        "porteur": porteur,
        "journal": journal,
        "notes": list(acte.notes_seance.all()),
        "page_actes": "acte",
        "dossier_patient": acte.patient,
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


# =====================================================================================
# Demandes de bilan et annonce des visites (brief §5 étapes 1-2, §6.2)
# =====================================================================================
# Toute règle passe par ``apps.actes.demandes`` ; les champs d'une demande s'éditent en
# ligne par l'édition générique du socle (déclarés dans apps.py). Aucune suppression :
# une demande s'annule avec un motif. Aucun envoi sans aperçu ni confirmation.

ONGLETS_DEMANDES = (
    (StatutDemande.A_PLANIFIER, "À planifier"),
    (StatutDemande.PLANIFIEE, "Planifiées"),
    (StatutDemande.REALISEE, "Réalisées"),
    (StatutDemande.ANNULEE, "Annulées"),
)
DEMANDES_CLOSES_AFFICHEES = 100
CLASSES_ETAT_ORDONNANCE = {
    dem.EtatOrdonnanceDemande.ABSENTE: "badge-attention",
    dem.EtatOrdonnanceDemande.A_CONTROLER: "badge-attente",
    dem.EtatOrdonnanceDemande.CONFORME: "badge-ok",
    dem.EtatOrdonnanceDemande.NON_CONFORME: "badge-alerte",
}


def _entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _onglets_demandes() -> list[tuple[str, str, int]]:
    compteurs = {ligne["statut"]: ligne["n"] for ligne in
                 Demande.objects.order_by().values("statut").annotate(n=Count("pk"))}
    return [(v, l, compteurs.get(v, 0)) for v, l in ONGLETS_DEMANDES]


def _ligne_demande(demande: Demande) -> dict:
    ordonnance = dem.ordonnance_courante(demande)
    etat = dem.etat_ordonnance(demande, ordonnance)
    return {
        "demande": demande,
        "ordonnance": ordonnance,
        "etat": etat,
        "etat_libelle": dem.EtatOrdonnanceDemande.LIBELLES[etat],
        "etat_classe": CLASSES_ETAT_ORDONNANCE[etat],
        "url_ordonnance": (_url_ou_vide("ordonnances:fiche", ordonnance.pk)
                           if ordonnance is not None else ""),
    }


def _demandes_base():
    return Demande.objects.select_related(
        "patient", "lieu", "demandeur", "nomenclature_prevue", "visite", "acte")


@require_GET
def demandes(request):
    """Bilans en attente regroupés par lieu, les plus anciens d'abord (brief §6.2)."""
    dem.signaler_demandes_anciennes()
    onglet = request.GET.get("onglet") or StatutDemande.A_PLANIFIER
    if onglet not in StatutDemande.values:
        onglet = StatutDemande.A_PLANIFIER
    contexte = {
        "actif": "demandes", "onglet": onglet, "onglets": _onglets_demandes(),
        "aujourd_hui": horloge.aujourdhui(),
        "delai": dem.parametres().delai_attente_jours,
    }
    if onglet == StatutDemande.A_PLANIFIER:
        groupes: dict = {}
        for demande in _demandes_base().filter(statut=StatutDemande.A_PLANIFIER) \
                .order_by("date", "pk"):
            groupe = groupes.setdefault(demande.lieu_id, {"lieu": demande.lieu, "lignes": []})
            groupe["lignes"].append(_ligne_demande(demande))
        ordonnes = sorted(groupes.values(), key=lambda g: (
            g["lieu"] is None, g["lignes"][0]["demande"].date, g["lignes"][0]["demande"].pk))
        seuil = contexte["aujourd_hui"] - timedelta(days=contexte["delai"])
        for groupe in ordonnes:
            groupe["plus_ancienne"] = groupe["lignes"][0]["demande"].date
            groupe["en_retard"] = groupe["plus_ancienne"] <= seuil
            groupe["form_id"] = f"planifier-{groupe['lieu'].pk if groupe['lieu'] else 'sans-lieu'}"
        contexte["groupes"] = ordonnes
        contexte["seuil"] = seuil
        from .vues_assistant import contexte_email

        contexte["a"] = contexte_email()
    else:
        ordre = ("-visite__date", "-pk") if onglet != StatutDemande.ANNULEE else ("-annulee_le", "-pk")
        qs = _demandes_base().filter(statut=onglet).order_by(*ordre)
        contexte["lignes"] = [_ligne_demande(d) for d in qs[:DEMANDES_CLOSES_AFFICHEES]]
        contexte["nb_total"] = qs.count()
    return render(request, "actes/demandes.html", contexte)


def _lieu_demande(request) -> Lieu | None:
    source = request.POST if request.method == "POST" else request.GET
    pk = _entier(source.get("lieu"))
    return Lieu.objects.filter(pk=pk, archive_le__isnull=True).first() if pk else None


def _patients_du_lieu(lieu: Lieu, recherche: str = ""):
    qs = f.patients_possibles(lieu).select_related("prescripteur_habituel", "medecin_traitant")
    for mot in recherche.split():
        qs = qs.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
    return list(qs[:PATIENTS_AFFICHES]), qs.count()


def _patients_tous(recherche: str):
    mots = recherche.split()
    if not mots:
        return [], 0
    qs = Patient.objects.filter(archive_le__isnull=True).select_related("lieu_de_vie")
    for mot in mots:
        qs = qs.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
    qs = qs.order_by("nom", "prenom")
    return list(qs[:PATIENTS_AFFICHES]), qs.count()


def _lieux_recents():
    pks = []
    for pk in (Demande.objects.filter(lieu__isnull=False, lieu__archive_le__isnull=True)
               .order_by("-cree_le").values_list("lieu_id", flat=True)[:50]):
        if pk not in pks:
            pks.append(pk)
        if len(pks) == 6:
            break
    lieux = {l.pk: l for l in Lieu.objects.filter(pk__in=pks)}
    return [lieux[pk] for pk in pks if pk in lieux]


def _rendre_nouvelle_demande(request, lieu, form, status=200):
    contexte = {"actif": "demandes", "onglet": "nouvelle", "onglets": _onglets_demandes(),
                "lieu": lieu, "form": form}
    if lieu is None:
        recherche = request.GET.get("q", "")[:100]
        patients, total = _patients_tous(recherche)
        contexte.update({
            "lieux": f.lieux_actifs(), "lieux_recents": _lieux_recents(),
            "recherche": recherche, "patients": patients, "nb_patients": total,
        })
    else:
        patients, total = _patients_du_lieu(lieu)
        choisi = str(form["patient"].value() or "") if form is not None else ""
        if choisi.isdigit() and not any(str(p.pk) == choisi for p in patients):
            supplement = f.patients_possibles(lieu).filter(pk=int(choisi)).first()
            if supplement is not None:
                patients.insert(0, supplement)
        contexte.update({
            "patients": patients, "nb_patients": total, "patient_choisi": choisi,
            "demandeurs": list(f.demandeurs_possibles(lieu)[:60]),
            "demandeur_choisi": str(form["demandeur"].value() or ""),
            "choix_nouveau": f.CHOIX_NOUVEAU, "choix_inconnu": f.CHOIX_INCONNU,
            "choix_aucun": f.CHOIX_AUCUN,
        })
    return render(request, "actes/demande_nouvelle.html", contexte, status=status)


def nouvelle_demande(request):
    """Saisie rapide d'une demande de bilan (brief §6.2) ; l'ordonnance jointe à l'e-mail
    de l'EHPAD s'importe dès ce moment, par glisser-déposer ou choix de fichier."""
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    lieu = _lieu_demande(request)
    if lieu is None:
        status = 422 if request.method == "POST" else 200
        return _rendre_nouvelle_demande(request, None, None, status)
    if request.method == "GET":
        initial = {
            "date": horloge.aujourdhui(),
            "canal": CanalDemande.EMAIL,
            "motif": dem.parametres().motif_par_defaut,
            "nomenclature_prevue": f.nomenclature_habituelle(lieu),
        }
        patient = _entier(request.GET.get("patient"))
        if patient:
            initial["patient"] = str(patient)
        return _rendre_nouvelle_demande(request, lieu, f.NouvelleDemandeForm(lieu, initial=initial))

    form = f.NouvelleDemandeForm(lieu, request.POST, request.FILES)
    if not form.is_valid():
        return _rendre_nouvelle_demande(request, lieu, form, 422)
    d = form.cleaned_data
    choix_patient = (d["patient"] or "").strip()
    try:
        with transaction.atomic():
            patient = form.patient_choisi
            if choix_patient == f.CHOIX_NOUVEAU:
                patient = dem.creer_patient(nom=d["patient_nom"], prenom=d["patient_prenom"],
                                            date_naissance=d["patient_naissance"], lieu=lieu,
                                            service=d["patient_service"],
                                            utilisateur=request.user)
            demandeur = form.demandeur_choisi
            if (d["demandeur"] or "").strip() == f.CHOIX_NOUVEAU:
                demandeur = dem.creer_demandeur(
                    type=d["demandeur_type"], nom=d["demandeur_nom"],
                    prenom=d["demandeur_prenom"], email=d["demandeur_email"],
                    telephone=d["demandeur_telephone"], lieu=lieu, patient=patient,
                    utilisateur=request.user)
            demande = dem.creer_demande(
                date=d["date"], canal=d["canal"], motif=d["motif"], patient=patient,
                nom_patient_libre=d["nom_patient_libre"], lieu=lieu, demandeur=demandeur,
                nomenclature_prevue=d["nomenclature_prevue"], note=d["note"],
                utilisateur=request.user)
            ordonnance = None
            if form.contenu is not None:
                ordonnance = dem.importer_ordonnance(demande, form.contenu,
                                                     extension=form.extension,
                                                     utilisateur=request.user)
    except (ValidationError, dem.DemandeInvalide) as erreur:
        messages_erreur = erreur.messages if isinstance(erreur, ValidationError) else [str(erreur)]
        for message in messages_erreur:
            form.add_error(None, message)
        return _rendre_nouvelle_demande(request, lieu, form, 422)
    if ordonnance is not None:
        messages.success(request, "Demande enregistrée, ordonnance rangée telle quelle dans le "
                                  "dossier du patient. Contrôlez-la dès maintenant.")
    else:
        messages.success(request, "Demande enregistrée : elle attend un jour de visite.")
    return redirect("actes:demande", pk=demande.pk)


@require_GET
def demande_patients(request):
    """Fragment HTMX : patients du lieu (boutons radio) ou de tous les lieux (liens)."""
    recherche = request.GET.get("q", "")[:100]
    lieu = _lieu_demande(request)
    if lieu is None:
        patients, total = _patients_tous(recherche)
        return render(request, "actes/_demande_patients_liens.html", {
            "patients": patients, "nb_patients": total, "recherche": recherche,
        })
    patients, total = _patients_du_lieu(lieu, recherche)
    return render(request, "actes/_demande_patients.html", {
        "patients": patients, "nb_patients": total,
        "patient_choisi": request.GET.get("patient", ""),
    })


def _contexte_demande(demande: Demande, **extra) -> dict:
    ligne = _ligne_demande(demande)
    lieu = demande.lieu
    contexte = {
        "actif": "demandes", "onglet": demande.statut, "onglets": _onglets_demandes(),
        "demande": demande, **ligne,
        "url_patient": (_url_ou_vide("referentiels:patient", demande.patient_id)
                        if demande.patient_id else ""),
        "url_demandeur": (_url_ou_vide("referentiels:contact", demande.demandeur_id)
                          if demande.demandeur_id else ""),
        "url_controle": ligne["url_ordonnance"],
        "form_ordonnance": extra.pop("form_ordonnance", None) or f.OrdonnanceDemandeForm(),
        "form_annuler": extra.pop("form_annuler", None) or f.AnnulerDemandeForm(),
        "form_deplacer": extra.pop("form_deplacer", None) or f.DeplacerDemandeForm(),
        "taches": Tache.objects.filter(cle=dem.cle_tache(demande),
                                       statut=Tache.Statut.A_FAIRE),
        "rattachement_auto": (
            Journal.objects.filter(action=dem.ACTION_RATTACHEMENT_AUTO,
                                   objet_type=Demande._meta.label_lower, objet_id=demande.pk)
            .order_by("-horodatage", "-pk").first()
            if demande.ordonnance_id else None),
        # Patient sans entité dans un lieu qui en facture plusieurs : choix forcé (D12).
        "fenetre": (fenetre_entite_du_patient(demande.patient,
                                              reverse("actes:demande", args=[demande.pk]))
                    if demande.patient_id and demande.ouverte else None),
        **extra,
    }
    if demande.patient_id is None and lieu is not None:
        form_identifier = contexte.get("form_identifier") or f.IdentifierPatientForm(lieu)
        patients, total = _patients_du_lieu(lieu)
        contexte.update({
            "form_identifier": form_identifier, "patients": patients, "nb_patients": total,
            "patient_choisi": str(form_identifier["patient"].value() or ""),
            "choix_nouveau": f.CHOIX_NOUVEAU,
        })
    return contexte


def _relire_demande(pk: int) -> Demande:
    return get_object_or_404(_demandes_base(), pk=pk)


@require_GET
def demande(request, pk):
    return render(request, "actes/demande.html", _contexte_demande(_relire_demande(pk)))


@require_POST
def demande_ordonnance(request, pk):
    """Ordonnance reçue après la saisie de la demande (pièce jointe d'un second e-mail)."""
    objet = _relire_demande(pk)
    form = f.OrdonnanceDemandeForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            dem.importer_ordonnance(objet, form.contenu, extension=form.extension,
                                    utilisateur=request.user)
        except dem.DemandeInvalide as erreur:
            form.add_error(None, str(erreur))
        else:
            messages.success(request, "Ordonnance rangée telle quelle dans le dossier du patient. "
                                      "Contrôlez-la dès maintenant.")
            return redirect("actes:demande", pk=objet.pk)
    return render(request, "actes/demande.html",
                  _contexte_demande(_relire_demande(pk), form_ordonnance=form), status=422)


@require_POST
def demande_identifier(request, pk):
    """Patient enfin identifié : choisi dans le lieu, ou créé dans le lieu."""
    objet = _relire_demande(pk)
    if objet.lieu is None:
        raise Http404("Demande sans lieu.")
    form = f.IdentifierPatientForm(objet.lieu, request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                patient = form.patient_choisi
                if (form.cleaned_data["patient"] or "").strip() == f.CHOIX_NOUVEAU:
                    patient = dem.creer_patient(
                        nom=form.cleaned_data["patient_nom"],
                        prenom=form.cleaned_data["patient_prenom"],
                        date_naissance=form.cleaned_data["patient_naissance"],
                        service=form.cleaned_data["patient_service"],
                        lieu=objet.lieu, utilisateur=request.user)
                dem.identifier_patient(objet, patient, request.user)
        except (ValidationError, dem.DemandeInvalide) as erreur:
            textes = erreur.messages if isinstance(erreur, ValidationError) else [str(erreur)]
            for texte in textes:
                form.add_error(None, texte)
        else:
            messages.success(request, "Patient identifié.")
            return redirect("actes:demande", pk=objet.pk)
    return render(request, "actes/demande.html",
                  _contexte_demande(_relire_demande(pk), form_identifier=form), status=422)


@require_POST
def planifier(request):
    """Choisir un jour crée LA visite de ce lieu à cette date et y rattache les demandes ;
    aucune contrainte de planning (brief §3)."""
    form = f.PlanifierForm(request.POST)
    if not form.is_valid():
        for erreurs in form.errors.values():
            for erreur in erreurs:
                messages.error(request, erreur)
        return redirect(reverse("actes:demandes"))
    d = form.cleaned_data
    try:
        visite = dem.planifier(list(d["demandes"]), d["date"], d["lieu"], request.user,
                               demi_journee=d.get("demi_journee") or None)
    except dem.DemandeInvalide as erreur:
        messages.error(request, str(erreur))
        return redirect(reverse("actes:demandes"))
    moment = f" ({visite.get_demi_journee_display().lower()})" if visite.demi_journee else ""
    messages.success(request, f"Visite du {visite.date:%d/%m/%Y}{moment} à {visite.lieu} : "
                              f"{len(d['demandes'])} demande(s) rattachée(s).")
    if dem.destinataires_annonce(visite):
        messages.info(request, "Proposez maintenant ce passage à l'établissement : "
                               "vérifiez l'e-mail, puis confirmez. Rien n'est parti.")
        return redirect("actes:annonce_visite", pk=visite.pk)
    return redirect("actes:visite", pk=visite.pk)


@require_POST
def demi_journee_visite(request, pk):
    """Moment de la visite (matin, après-midi, sans précision) ; retour à l'annonce."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    form = f.DemiJourneeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choisissez le matin ou l'après-midi.")
    else:
        try:
            dem.fixer_demi_journee(visite, form.cleaned_data["demi_journee"], request.user)
        except dem.DemandeInvalide as erreur:
            messages.error(request, str(erreur))
        else:
            messages.success(request, "Moment de la visite enregistré.")
    suite = request.POST.get("suite") or ""
    if suite == "visite":
        return redirect("actes:visite", pk=visite.pk)
    return redirect("actes:annonce_visite", pk=visite.pk)


@require_POST
def deplacer_demande(request, pk):
    """Autre jour pour une demande planifiée, ou retour « à planifier » (date vide)."""
    objet = _relire_demande(pk)
    form = f.DeplacerDemandeForm(request.POST)
    if form.is_valid():
        try:
            dem.deplacer(objet, form.cleaned_data["date"], request.user)
        except dem.DemandeInvalide as erreur:
            form.add_error(None, str(erreur))
        else:
            messages.success(request, "Demande déplacée." if form.cleaned_data["date"]
                             else "Demande remise à planifier.")
            return redirect("actes:demande", pk=objet.pk)
    return render(request, "actes/demande.html",
                  _contexte_demande(_relire_demande(pk), form_deplacer=form), status=422)


@require_POST
def annuler_demande(request, pk):
    """Annulation avec motif ; la demande reste, avec son historique."""
    objet = _relire_demande(pk)
    form = f.AnnulerDemandeForm(request.POST)
    if form.is_valid():
        try:
            dem.annuler(objet, form.cleaned_data["note"], request.user)
        except dem.DemandeInvalide as erreur:
            form.add_error(None, str(erreur))
        else:
            messages.success(request, "Demande annulée. Elle reste consultable dans « Annulées ».")
            return redirect("actes:demande", pk=objet.pk)
    return render(request, "actes/demande.html",
                  _contexte_demande(_relire_demande(pk), form_annuler=form), status=422)


@require_POST
def creer_acte_demande(request, pk):
    """« Créer l'acte » : acte pré-rempli, ordonnance déjà reçue rattachée."""
    objet = _relire_demande(pk)
    retour = (reverse("actes:visite", args=[objet.visite_id]) if objet.visite_id
              else reverse("actes:demande", args=[objet.pk]))
    entite, a_proposer = (None, [])
    if objet.patient is not None and objet.statut == StatutDemande.PLANIFIEE and objet.visite_id:
        entite, a_proposer = _entite_avant_acte(request, objet.patient)
    if a_proposer:
        # L'acte n'est pas créé : la fenêtre demande d'abord l'entité (décision D12).
        visite = Visite.objects.select_related("lieu").get(pk=objet.visite_id)
        fenetre = _fenetre_entite_acte(request, objet.patient, a_proposer,
                                       reverse("actes:creer_acte_demande", args=[objet.pk]),
                                       retour)
        return _rendre_visite(request, visite, f.AjoutActeForm(visite), fenetre=fenetre)
    try:
        with transaction.atomic():
            if entite is not None:
                rattacher_entite(objet.patient, entite, request.user)
            acte = dem.creer_acte(objet, request.user)
    except dem.DemandeInvalide as erreur:
        messages.error(request, str(erreur))
        return redirect(retour)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
        return redirect(retour)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        messages.error(request, str(erreur))
        return redirect(retour)
    messages.success(request, "Acte créé depuis la demande : cochez les pièces présentes.")
    return redirect(f"{reverse('actes:visite', args=[acte.visite_id])}#acte-{acte.pk}")


# --- Annonce de la visite à l'établissement -------------------------------------------------


def _contexte_demandes_visite(visite: Visite) -> dict:
    lignes = [_ligne_demande(d) for d in dem.demandes_de_visite(visite)]
    derniere = dem.envois_annonce(visite).exclude(statut=StatutEnvoi.ANNULE).first()
    return {
        "demandes_visite": lignes,
        "annonce": derniere,
        "annonce_possible": bool(lignes),
    }


def _contexte_annonce(visite: Visite, envoi: Envoi | None, choisi: str = "", **extra) -> dict:
    destinataires = dem.destinataires_annonce(visite)
    objet, corps = dem.composer_annonce(visite) if dem.demandes_de_visite(visite).exists() \
        else ("", "")
    cles = [d.cle for d in destinataires]
    return {
        "actif": "visites", "visite": visite, "destinataires": destinataires,
        "choisi": choisi if choisi in cles else (cles[0] if cles else ""),
        "objet": objet, "corps": corps, "envoi": envoi,
        "apercu": envois.apercu(envoi) if envoi is not None else None,
        "domicile": visite.lieu.type == TypeLieu.DOMICILE,
        "nb_demandes": dem.demandes_de_visite(visite).count(),
        **extra,
    }


@require_GET
def annonce_visite(request, pk):
    """E-mail d'annonce : destinataire, texte, aperçu, puis confirmation (brief §1, §6.2)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    envoi = None
    envoi_pk = _entier(request.GET.get("envoi"))
    annonces = dem.envois_annonce(visite)
    if envoi_pk:
        envoi = annonces.filter(pk=envoi_pk).first()
    if envoi is None:
        envoi = annonces.filter(statut=StatutEnvoi.A_CONFIRMER).first()
    return render(request, "actes/annonce_visite.html", _contexte_annonce(
        visite, envoi, request.GET.get("destinataire", ""),
        historique=list(annonces.exclude(pk=envoi.pk if envoi else None)[:10])))


@require_POST
def preparer_annonce(request, pk):
    """Prépare l'envoi « à confirmer » : rien ne part."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    cle = request.POST.get("destinataire", "")
    try:
        envoi = dem.preparer_annonce(visite, cle, request.user)
    except (dem.DemandeInvalide, envois.ErreurEnvoi) as erreur:
        messages.error(request, f"Annonce non préparée : {erreur}")
        return redirect("actes:annonce_visite", pk=visite.pk)
    return redirect(f"{reverse('actes:annonce_visite', args=[visite.pk])}?envoi={envoi.pk}")


def _annonce_de(visite: Visite, envoi_pk: int) -> Envoi:
    return get_object_or_404(dem.envois_annonce(visite), pk=envoi_pk)


@require_POST
def confirmer_annonce(request, pk, envoi_pk):
    """« Confirmer et envoyer » : confirmation explicite, puis expédition (simulation)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    envoi = _annonce_de(visite, envoi_pk)
    try:
        with transaction.atomic():
            envoi = envois.confirmer(envoi, request.user)
        envoi = envois.expedier(envoi)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
    except ConnecteurReelIndisponible:
        messages.error(request, "Messagerie réelle non branchée : l'envoi reste confirmé, "
                                "rien n'est parti.")
    else:
        tracer("visite_annoncee", visite, utilisateur=request.user, envoi=envoi.pk,
               statut=envoi.statut)
        if envoi.statut == StatutEnvoi.ENVOYE:
            messages.success(request, "Annonce envoyée" + (" (simulation)." if envoi.simule else "."))
        elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
            # Décision D92 : confirmée un dimanche, l'annonce attend et part lundi.
            report = envois.message_report(envoi)
            messages.info(request, f"{report} Rien d'autre à faire : l'annonce partira toute "
                                   "seule." if report else
                          "Pas de réseau : l'annonce partira au retour de la connexion.")
        else:
            messages.error(request, "L'envoi a échoué.")
    return redirect(f"{reverse('actes:annonce_visite', args=[visite.pk])}?envoi={envoi.pk}")


@require_POST
def annuler_annonce(request, pk, envoi_pk):
    """Annule une annonce pas encore partie."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    envoi = _annonce_de(visite, envoi_pk)
    try:
        envois.annuler(envoi, request.user)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, str(erreur))
    else:
        messages.info(request, "Annonce annulée : rien n'est parti.")
    return redirect("actes:annonce_visite", pk=visite.pk)


# --- Paramètres des demandes ---------------------------------------------------------------

GROUPES_PARAMETRES_DEMANDES = (
    ("Demandes", ("delai_attente_jours", "motif_par_defaut")),
    # Décision du 14/11/2026 : « pas d'accès direct » ; désactivé par défaut.
    ("Actes", ("acces_direct_propose",)),
    ("E-mail de proposition de passage (annonce d'une visite)", (
        "objet_annonce", "introduction_annonce", "creneau_matin", "creneau_apres_midi",
        "ligne_patient", "ligne_autre_un", "ligne_autres", "piece_vitale",
        "piece_payeur", "piece_ordonnance", "piece_ordonnance_sans_intitule",
        "ordonnance_recue", "ordonnance_a_controler", "ordonnance_non_conforme",
        "invitation_ordonnances", "rappel_a_domicile", "formule_fin")),
)
CHAMPS_PARAMETRES_DEMANDES = tuple(c for _, champs in GROUPES_PARAMETRES_DEMANDES for c in champs)


@require_GET
def parametres_demandes(request):
    return render(request, "actes/demandes_parametres.html", {
        "actif": "demandes", "onglet": "parametres", "onglets": _onglets_demandes(),
        "parametres": ParametresDemandes.charger(), "groupes": GROUPES_PARAMETRES_DEMANDES,
    })
