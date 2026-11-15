"""Écran « Relire une fiche » (décision D79 ; ``fiches_proposees.py``).

Une fiche lue par l'assistant (médecin, personne qui écrit, patient) n'est créée qu'ici :
formulaire pré-rempli, modifiable au doigt, à côté des homonymes déjà présents. Trois
gestes : « Créer la fiche », « C'est cette personne », « Ignorer ». Ces adresses passent
par le contrôle d'accès du socle (session exigée). Journaux : identifiants seulement.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from apps.assistant import services as assistant
from apps.assistant.models import Proposition

from . import fiches_proposees as fiches

logger = logging.getLogger("ortho.referentiels.fiches")


def _proposition(pk: int) -> Proposition:
    return get_object_or_404(Proposition.objects.select_related("demande"), pk=pk,
                             demande__competence=fiches.CODE)


def _suite(request, proposition: Proposition) -> str:
    """Adresse de retour : « suite » si c'est une adresse de l'application, sinon
    l'élément d'origine (ordonnance, demande de bilan…)."""
    suite = (request.POST.get("suite") or request.GET.get("suite") or "").strip()
    if suite.startswith("/") and not suite.startswith("//") and "\\" not in suite \
            and url_has_allowed_host_and_scheme(suite, allowed_hosts={request.get_host()}):
        return suite
    return fiches.url_retour(proposition)


def _lire(proposition: Proposition) -> fiches.FicheARelire:
    try:
        return fiches.lire(proposition)
    except LookupError:
        raise Http404("Fiche illisible.") from None


def _contexte(request, proposition: Proposition, *, form=None, erreurs=()) -> dict:
    fiche = _lire(proposition)
    if form is None:
        form = fiche.genre.formulaire(initial=fiches.initial(fiche))
    # Homonymes du nom relu (corrigé par l'utilisateur), sinon de ce que l'assistant a lu.
    valeurs = dict(fiche.valeurs)
    if form.is_bound:
        for nom in ("nom", "prenom", "rpps", "type", "date_naissance"):
            if nom in form.fields:
                valeurs[nom] = form.data.get(form.add_prefix(nom), valeurs.get(nom, ""))
    homonymes = fiche.genre.homonymes(valeurs)
    return {
        "fiche": fiche,
        "p": proposition,
        "form": form,
        "erreurs": list(erreurs),
        "homonymes": homonymes,
        "certains": [h for h in homonymes if h.certain],
        "annonces": fiche.genre.annonces(fiche.cibles, fiche.valeurs),
        "suite": _suite(request, proposition),
        "ouverte": proposition.ouverte,
    }


@require_GET
def liste(request):
    """Toutes les fiches lues par l'assistant qui attendent une relecture."""
    return render(request, "referentiels/fiches_a_relire.html",
                  {"propositions": list(fiches.ouvertes())})


@require_GET
def fiche_a_relire(request, pk: int):
    proposition = _proposition(pk)
    return render(request, "referentiels/fiche_a_relire.html",
                  _contexte(request, proposition))


def _deja_traitee(request, proposition: Proposition):
    messages.info(request, "Cette fiche a déjà été traitée.")
    return redirect(_suite(request, proposition))


def _succes(request, proposition: Proposition, texte: str):
    faits = getattr(proposition, "rattachements", []) or []
    if faits:
        texte += " Rattachements : " + " ; ".join(faits) + "."
    messages.success(request, texte)
    return redirect(_suite(request, proposition))


@require_POST
def creer(request, pk: int):
    """« Créer la fiche » avec les valeurs relues, puis la rattacher."""
    proposition = _proposition(pk)
    if not proposition.ouverte:
        return _deja_traitee(request, proposition)
    fiche = _lire(proposition)
    form = fiche.genre.formulaire(data=request.POST)
    if not form.is_valid():
        return render(request, "referentiels/fiche_a_relire.html",
                      _contexte(request, proposition, form=form), status=422)
    valeur = {"geste": fiches.GESTE_CREER, "valeurs": fiches.valeurs_postees(fiche, form)}
    try:
        assistant.accepter(proposition, request.user, valeur, relue=True)
    except ValidationError as erreur:
        return render(request, "referentiels/fiche_a_relire.html",
                      _contexte(request, proposition, form=form, erreurs=erreur.messages),
                      status=422)
    resume = fiche.genre.resume(fiches.valeurs_postees(fiche, form)) or str(proposition.fiche)
    return _succes(request, proposition, f"Fiche créée : {resume}.")


@require_POST
def reprendre(request, pk: int):
    """« C'est cette personne » : la fiche existante est réutilisée et rattachée."""
    proposition = _proposition(pk)
    if not proposition.ouverte:
        return _deja_traitee(request, proposition)
    _lire(proposition)
    valeur = {"geste": fiches.GESTE_REPRENDRE, "id": request.POST.get("existant", "")}
    try:
        assistant.accepter(proposition, request.user, valeur, relue=True)
    except ValidationError as erreur:
        return render(request, "referentiels/fiche_a_relire.html",
                      _contexte(request, proposition, erreurs=erreur.messages), status=422)
    return _succes(request, proposition,
                   f"Fiche existante reprise : {proposition.fiche}. Aucune fiche n'a été créée.")


@require_POST
def ignorer(request, pk: int):
    proposition = _proposition(pk)
    if not proposition.ouverte:
        return _deja_traitee(request, proposition)
    assistant.ignorer(proposition, request.user)
    messages.info(request, "Fiche ignorée : rien n'a été créé.")
    return redirect(_suite(request, proposition))
