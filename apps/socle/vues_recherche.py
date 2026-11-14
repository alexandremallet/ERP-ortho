"""Écrans de la recherche unique et de « Demander à l'assistant ».

- `recherche` (GET, `/recherche/?q=…`) : page complète, utilisable sans JavaScript ; elle
  montre aussi les réponses de l'assistant qui attendent un geste.
- `panneau` (POST) : panneau des résultats au fil de la frappe. POST pour que le texte
  tapé ne figure jamais dans une adresse (seule la page complète le porte en `?q=`).
- `question` (POST) : met la question en file (assistant allumé, phrase d'au moins quatre
  mots ou avec « ? ») ; `question_etat` (POST) : où en est l'assistant ;
  `question_ouvrir` (POST) : le geste de l'utilisateur qui ouvre l'écran proposé ;
  `question_vu` (POST) : « Ce n'est pas ça ».

Aucun de ces écrans n'écrit le texte cherché ni la question dans un journal.
"""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from . import ia, recherche
from .middleware import est_htmx

EVENEMENT_ASSISTANT = "assistant-change"
REPONSES_AFFICHEES = 20


def _texte(source) -> str:
    return (source.get("q") or "").strip()[:recherche.LONGUEUR_MAX]


def _assistant_actif() -> bool:
    from apps.assistant import services

    return services.actif()


def _proposer_question(texte: str) -> bool:
    """L'option « Demander à l'assistant » n'apparaît que pour une phrase, assistant
    allumé (une requête de plus, seulement dans ce cas)."""
    return recherche.ressemble_a_une_question(texte) and _assistant_actif()


def _reponses_assistant():
    """Questions encore en cours, et réponses qui attendent un geste (les plus récentes
    d'abord)."""
    from apps.assistant.models import (STATUTS_OUVERTS, DemandeIA, Proposition,
                                       StatutProposition)

    en_cours = list(DemandeIA.objects.filter(competence=ia.CODE, statut__in=STATUTS_OUVERTS)
                    .order_by("-cree_le", "-pk")[:REPONSES_AFFICHEES])
    propositions = list(Proposition.objects.filter(demande__competence=ia.CODE,
                                                   statut=StatutProposition.PROPOSEE)
                        .select_related("demande").order_by("-cree_le", "-pk")
                        [:REPONSES_AFFICHEES])
    return [{"demande": d, "question": ia.question_de(d)} for d in en_cours], \
        [{"proposition": p, "question": ia.question_de(p.demande),
          "lien": _mene_quelque_part(p)} for p in propositions]


def _mene_quelque_part(proposition) -> bool:
    valeur = proposition.valeur if isinstance(proposition.valeur, dict) else {}
    return valeur.get("destination") in ia.PAR_CODE


@require_GET
def recherche_page(request):
    texte = _texte(request.GET)
    groupe = request.GET.get("groupe", "")
    codes = {recherche.code_groupe(f.groupe) for f in recherche.fournisseurs()}
    if groupe not in codes:
        groupe = ""
    limite = recherche.LIMITE_GROUPE_SEUL if groupe else recherche.LIMITE_PAGE
    groupes = recherche.chercher(texte, limite, groupe=groupe or None)
    en_cours, reponses = _reponses_assistant()
    return render(request, "socle/recherche.html", {
        "q": texte,
        "groupe": groupe,
        "groupes": groupes,
        "suffisante": recherche.requete_suffisante(texte),
        "question_possible": _proposer_question(texte),
        "en_cours": en_cours,
        "reponses": reponses,
    })


@require_POST
def panneau(request):
    texte = _texte(request.POST)
    if not recherche.requete_suffisante(texte):
        return HttpResponse("")
    return render(request, "socle/_recherche_panneau.html", {
        "q": texte,
        "groupes": recherche.chercher(texte, recherche.LIMITE_PANNEAU),
        "question_possible": _proposer_question(texte),
    })


def _rendre_etat(request, demande, *, nouvelle: bool = False) -> HttpResponse:
    from apps.assistant.models import StatutProposition

    proposition = None
    if not demande.ouverte:
        proposition = (demande.propositions.filter(statut=StatutProposition.PROPOSEE)
                       .order_by("pk").first())
    reponse = render(request, "socle/_recherche_question.html", {
        "demande": demande, "proposition": proposition,
        "lien": proposition is not None and _mene_quelque_part(proposition),
        "deja_vue": not demande.ouverte and proposition is None
                    and demande.statut == "terminee",
    })
    if nouvelle or not demande.ouverte:
        reponse["HX-Trigger-After-Swap"] = EVENEMENT_ASSISTANT
    return reponse


@require_POST
def question(request):
    texte = _texte(request.POST)
    if not recherche.ressemble_a_une_question(texte):
        message = ("Écrivez une phrase d'au moins quatre mots, ou terminez par un point "
                   "d'interrogation.")
        if est_htmx(request):
            return HttpResponse(f'<p class="recherche-assistant-message">{message}</p>',
                                status=422)
        messages.error(request, message)
        return redirect("socle:recherche")
    demande = ia.demander(texte, request.user)
    if demande is None:
        message = "L'assistant est éteint ou pas encore réglé : utilisez la recherche par mots."
        if est_htmx(request):
            return HttpResponse(f'<p class="recherche-assistant-message">{message}</p>')
        messages.info(request, message)
        return redirect("socle:recherche")
    if est_htmx(request):
        return _rendre_etat(request, demande, nouvelle=True)
    messages.success(request, "Question transmise à l'assistant. Sa réponse s'affichera "
                              "ci-dessous (cela peut prendre une minute).")
    return redirect("socle:recherche")


def _demande_postee(request):
    from apps.assistant.models import DemandeIA

    ident = request.POST.get("demande", "")
    if not ident.isdigit():
        return None
    return DemandeIA.objects.filter(pk=int(ident), competence=ia.CODE).first()


def _proposition_postee(request):
    from apps.assistant.models import Proposition

    ident = request.POST.get("proposition", "")
    if not ident.isdigit():
        return None
    return (Proposition.objects.filter(pk=int(ident), demande__competence=ia.CODE)
            .select_related("demande").first())


@require_POST
def question_etat(request):
    demande = _demande_postee(request)
    if demande is None:
        return HttpResponseBadRequest("Demande inconnue.")
    return _rendre_etat(request, demande)


def _marquer_vu(proposition, utilisateur) -> None:
    from apps.assistant import services
    from apps.assistant.models import StatutProposition

    if proposition.statut == StatutProposition.PROPOSEE:
        try:
            services.marquer_vu(proposition, utilisateur)
        except ValidationError:
            pass  # déjà traitée entre-temps : rien à faire


@require_POST
def question_ouvrir(request):
    """Le geste de l'utilisateur : la proposition est marquée « vue », puis l'écran
    s'ouvre (fiche unique, page de résultats ou écran fixe)."""
    proposition = _proposition_postee(request)
    if proposition is None:
        return HttpResponseBadRequest("Proposition inconnue.")
    url = ia.adresse(proposition.valeur)
    _marquer_vu(proposition, request.user)
    if url is None:
        messages.info(request, ia.MESSAGE_AUCUNE)
        return redirect("socle:recherche")
    return redirect(url)


@require_POST
def question_vu(request):
    proposition = _proposition_postee(request)
    if proposition is None:
        return HttpResponseBadRequest("Proposition inconnue.")
    _marquer_vu(proposition, request.user)
    if est_htmx(request):
        reponse = HttpResponse("")
        reponse["HX-Trigger-After-Swap"] = EVENEMENT_ASSISTANT
        return reponse
    return redirect("socle:recherche")
