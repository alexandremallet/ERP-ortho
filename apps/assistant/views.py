"""Écran « Assistant » et fragments HTMX des propositions.

Toutes ces adresses passent par le contrôle d'accès du socle
(apps.socle.middleware.VerrouillageMiddleware) : session exigée, comme partout.

Seule la vue `tester` parle directement au serveur de l'assistant (liste des modèles,
délai court) ; tout le reste passe par la file traitée en arrière-plan.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.socle import edition
from apps.socle.journal import tracer
from connecteurs.ia import AdresseIARefusee, ErreurIA, verifier_adresse

from . import rendu, services
from .models import STATUTS_OUVERTS, DemandeIA, ParametresIA, Proposition, objet_depuis

logger = logging.getLogger("ortho.assistant")

NOMBRE_DEMANDES_AFFICHEES = 30


def _avec_evenement(reponse: HttpResponse, evenement: str = rendu.EVENEMENT) -> HttpResponse:
    """Prévient la page hôte qu'il y a du nouveau (voir docs/ARCHITECTURE.md).

    `HX-Trigger-After-Swap` : l'événement part APRÈS le remplacement du fragment, sur le
    corps de la page si l'élément d'origine a disparu ; un bloc qui l'écoute ne se
    redemande donc pas lui-même en boucle.
    """
    reponse["HX-Trigger-After-Swap"] = evenement
    return reponse


# --- Écran ------------------------------------------------------------------------------


def _contexte_ecran() -> dict:
    parametres = ParametresIA.charger()
    demandes = list(DemandeIA.objects.order_by("-cree_le", "-id")[:NOMBRE_DEMANDES_AFFICHEES])
    for demande in demandes:
        demande.phrase = rendu.phrase_etat(demande)
        demande.duree_texte = rendu.duree(demande.duree_ms)
    # Durée moyenne des 20 dernières demandes abouties (essais compris).
    durees = list(DemandeIA.objects.filter(statut="terminee", duree_ms__isnull=False)
                  .order_by("-fin_le", "-id").values_list("duree_ms", flat=True)[:20])
    return {
        "duree_moyenne": rendu.duree(sum(durees) / len(durees)) if durees else "",
        "nombre_moyenne": len(durees),
        "parametres": parametres,
        "etat": services.etat(),
        "reglages": [rendu.rendre_reglage(parametres, c) for c in ("active", "url", "modele")],
        "reglages_avances": [rendu.rendre_reglage(parametres, c) for c in
                             ("modele_images", "delai_secondes", "raisonnement", "essais_max")],
        "demandes": demandes,
        "en_attente": DemandeIA.objects.filter(statut__in=STATUTS_OUVERTS).count(),
        "ouvertes": any(d.ouverte for d in demandes),
    }


@require_GET
def ecran(request):
    contexte = _contexte_ecran()
    fragment = request.GET.get("fragment")
    if fragment == "demandes":
        return render(request, "assistant/_liste_demandes.html", contexte)
    if fragment == "etat":
        return render(request, "assistant/_etat.html", contexte)
    return render(request, "assistant/ecran.html", contexte)


@require_POST
def parametre(request, champ: str):
    """Édition en ligne d'un réglage de l'assistant (même comportement que le socle :
    200 « Enregistré ✓ », 422 avec le message)."""
    if champ not in rendu.CHAMPS_REGLAGES:
        raise Http404("Réglage inconnu.")
    parametres = ParametresIA.charger()
    form = edition.formulaire(parametres, champ, data=request.POST)
    if not form.is_valid():
        persistant = ParametresIA.charger()
        html = rendu.rendre_reglage(parametres, champ, form=form, etat="erreur",
                                    persistant=persistant)
        return HttpResponse(html, status=422)
    if form.has_changed():
        with transaction.atomic():
            form.save()
            tracer("modification", parametres, utilisateur=request.user, champ=champ)
    parametres = ParametresIA.charger()
    reponse = HttpResponse(rendu.rendre_reglage(parametres, champ, etat="ok"))
    return _avec_evenement(reponse, rendu.EVENEMENT_REGLAGES)


@require_POST
def tester(request):
    """Interroge la liste des modèles du serveur (délai court), puis met en file une
    demande d'essai dont le résultat s'affiche quand il arrive."""
    parametres = ParametresIA.charger()
    contexte = {"modeles": [], "erreur": "", "demande": None, "parametres": parametres,
                "modele_absent": False}
    etat = services.etat()
    if not etat.simule:
        try:
            verifier_adresse(parametres.url)
        except AdresseIARefusee as exc:
            contexte["erreur"] = str(exc)
            tracer("ia_test_connexion", utilisateur=request.user, resultat="adresse_refusee")
            return render(request, "assistant/_test.html", contexte)
    try:
        contexte["modeles"] = services.client_connexion(parametres).modeles()
    except ErreurIA as exc:
        contexte["erreur"] = str(exc)
        tracer("ia_test_connexion", utilisateur=request.user, resultat="injoignable")
        return render(request, "assistant/_test.html", contexte)
    tracer("ia_test_connexion", utilisateur=request.user, resultat="ok",
           modeles=len(contexte["modeles"]))
    if etat.simule or (parametres.modele and parametres.modele in contexte["modeles"]):
        contexte["demande"] = services.demander_essai(request.user)
    else:
        contexte["modele_absent"] = bool(parametres.modele)
    if contexte["demande"] is not None:
        contexte["demande_html"] = rendu.rendre_demande(contexte["demande"])
    return render(request, "assistant/_test.html", contexte)


# --- Fragments ----------------------------------------------------------------------------


def _jeton_objet(request, source) -> dict | None:
    jeton = source.get("jeton")
    if not jeton:
        return None
    try:
        return rendu.lire_jeton_objet(jeton)
    except signing.BadSignature:
        return None


def _bloc(donnees: dict, **options) -> str:
    return rendu.rendre_bloc(donnees["t"], donnees["i"], donnees.get("ti") or rendu.TITRE_DEFAUT,
                             **options)


@require_GET
def etat(request):
    """Fragment d'état : `?jeton=` (bloc des propositions d'un objet, `suivi=` : demande
    suivie), ou `?demande=` (une demande ; `bouton=` : à la place du bouton)."""
    if request.GET.get("jeton"):
        donnees = _jeton_objet(request, request.GET)
        if donnees is None:
            return HttpResponseBadRequest("Jeton invalide.")
        reponse = HttpResponse(_bloc(donnees))
        suivi = request.GET.get("suivi", "")
        if suivi.isdigit():
            demande = DemandeIA.objects.filter(pk=int(suivi)).first()
            if demande is None or not demande.ouverte:
                _avec_evenement(reponse)
        return reponse
    if request.GET.get("demande", "").isdigit():
        demande = get_object_or_404(DemandeIA, pk=int(request.GET["demande"]))
        if request.GET.get("bouton"):
            try:
                b = rendu.lire_jeton_bouton(request.GET["bouton"])
            except signing.BadSignature:
                return HttpResponseBadRequest("Jeton invalide.")
            html = rendu.rendre_bouton(b["t"], b["i"], b["c"], b["l"], b["k"], demande=demande)
        else:
            html = rendu.rendre_demande(demande)
        reponse = HttpResponse(html)
        if not demande.ouverte:
            _avec_evenement(reponse)
        return reponse
    return HttpResponse("")  # rien à afficher


@require_POST
def demander(request):
    try:
        b = rendu.lire_jeton_bouton(request.POST.get("jeton", ""))
    except signing.BadSignature:
        return HttpResponseBadRequest("Jeton invalide.")
    objet = objet_depuis(b["t"], b["i"])
    if objet is None:
        raise Http404("Objet introuvable.")
    demande = services.demander(b["c"], objet=objet, utilisateur=request.user, cle=b["k"])
    if demande is None:
        return HttpResponse('<p class="assistant-message">L\'assistant est éteint ou pas '
                            "encore réglé (écran Assistant).</p>")
    html = rendu.rendre_bouton(b["t"], b["i"], b["c"], b["l"], b["k"], demande=demande)
    return _avec_evenement(HttpResponse(html))


def _reponse_bloc(request, objet_type, objet_id, *, erreurs=None, message="",
                  succes=True) -> HttpResponse:
    donnees = _jeton_objet(request, request.POST)
    if donnees is None or (donnees["t"], donnees["i"]) != (objet_type, objet_id):
        donnees = {"t": objet_type, "i": objet_id, "ti": rendu.TITRE_DEFAUT}
    reponse = HttpResponse(_bloc(donnees, erreurs=erreurs, message=message),
                           status=200 if succes else 422)
    return _avec_evenement(reponse) if succes else reponse


@require_POST
def accepter(request, pk: int):
    proposition = get_object_or_404(Proposition, pk=pk)
    valeur = request.POST.get("valeur")
    if valeur is not None and not valeur.strip():
        valeur = None
    try:
        services.accepter(proposition, request.user, valeur)
    except ValidationError as exc:
        return _reponse_bloc(request, proposition.objet_type, proposition.objet_id,
                             erreurs={proposition.pk: list(exc.messages)}, succes=False)
    return _reponse_bloc(request, proposition.objet_type, proposition.objet_id)


@require_POST
def ignorer(request, pk: int):
    proposition = get_object_or_404(Proposition, pk=pk)
    try:
        services.ignorer(proposition, request.user)
    except ValidationError as exc:
        return _reponse_bloc(request, proposition.objet_type, proposition.objet_id,
                             message=" ".join(exc.messages), succes=False)
    return _reponse_bloc(request, proposition.objet_type, proposition.objet_id)


@require_POST
def tout_accepter(request):
    donnees = _jeton_objet(request, request.POST)
    if donnees is None:
        return HttpResponseBadRequest("Jeton invalide.")
    objet = objet_depuis(donnees["t"], donnees["i"])
    if objet is None:
        raise Http404("Objet introuvable.")
    erreurs: dict = {}
    services.tout_accepter(objet, request.user, erreurs=erreurs)
    message = ("Certaines valeurs n'ont pas pu être enregistrées : voyez les messages "
               "ci-dessous." if erreurs else "")
    return _reponse_bloc(request, donnees["t"], donnees["i"], erreurs=erreurs, message=message,
                         succes=True)


def _geste_demande(request, pk: int, geste):
    demande = get_object_or_404(DemandeIA, pk=pk)
    erreur = ""
    try:
        geste(demande, request.user)
    except ValidationError as exc:
        erreur = " ".join(exc.messages)
    if request.POST.get("jeton"):
        return _reponse_bloc(request, demande.objet_type, demande.objet_id, message=erreur,
                             succes=not erreur)
    if erreur:
        messages.error(request, erreur)
    return redirect("assistant:ecran")


@require_POST
def relancer(request, pk: int):
    return _geste_demande(request, pk, services.relancer)


@require_POST
def annuler(request, pk: int):
    return _geste_demande(request, pk, services.annuler)
