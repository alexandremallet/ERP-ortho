"""Écran Sauvegarde (brief §10) : état de la dernière sauvegarde, dossier de destination,
phrase secrète, « Sauvegarder maintenant » et rappel de la procédure de restauration.

La phrase secrète va directement dans le gestionnaire d'identifiants de Windows : elle
n'est jamais réaffichée, jamais renvoyée dans le HTML, jamais journalisée. Les écrans
sont protégés par la session (apps.socle.middleware.VerrouillageMiddleware).
"""
from dataclasses import replace

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from apps.socle.journal import tracer

from . import automatique, service
from .coffre import NOM_PHRASE_SAUVEGARDE, ErreurCoffre, coffre_par_defaut
from .forms import DestinationForm, PhraseForm
from .management.commands.sauvegarder import _meme_lecteur


def _coffre():
    """Point d'injection des tests (CoffreMemoire) : jamais le vrai coffre dans un test."""
    return coffre_par_defaut()


def _etat_phrase(coffre) -> str:
    """« definie », « absente » ou « indisponible » ; jamais la phrase elle-même."""
    try:
        return "definie" if coffre.lire(NOM_PHRASE_SAUVEGARDE) else "absente"
    except ErreurCoffre:
        return "indisponible"


def _contexte(*, form_destination=None, form_phrase=None) -> dict:
    etat = service.lire_etat(settings.DATA_DIR)
    derniere = etat.derniere_reussie
    if derniere is not None and timezone.is_aware(derniere):
        derniere = timezone.localtime(derniere)
    destination = etat.destination
    presente = bool(destination and destination.is_dir())
    return {
        "derniere": derniere,
        "dernier_fichier": etat.dernier_fichier,
        "due": service.sauvegarde_due(etat.derniere_reussie, timezone.localtime()),
        "destination": destination,
        "destination_presente": presente,
        "meme_disque": bool(presente and _meme_lecteur(destination, settings.DATA_DIR)),
        "etat_phrase": _etat_phrase(_coffre()),
        "form_destination": form_destination or DestinationForm(
            initial={"chemin": str(destination) if destination else ""}),
        "form_phrase": form_phrase or PhraseForm(),
        "commande_restauration": "manage.py restaurer FICHIER --vers DOSSIER",
    }


@require_GET
def ecran(request):
    return render(request, "sauvegarde/ecran.html", _contexte())


@require_POST
def choisir_destination(request):
    form = DestinationForm(request.POST)
    if not form.is_valid():
        return render(request, "sauvegarde/ecran.html", _contexte(form_destination=form))
    chemin = form.cleaned_data["chemin"]
    etat = service.lire_etat(settings.DATA_DIR)
    service.ecrire_etat(settings.DATA_DIR, replace(etat, destination=chemin))
    meme_disque = _meme_lecteur(chemin, settings.DATA_DIR)
    # Le chemin du support n'est pas une donnée de patient, mais le journal d'audit ne
    # garde que des codes : on note seulement le changement et l'alerte « même disque ».
    tracer("sauvegarde_destination", utilisateur=request.user, meme_disque=meme_disque)
    messages.success(request, "Dossier de destination enregistré.")
    if meme_disque:
        messages.warning(request, "Attention : ce dossier est sur le même disque que les "
                                  "données. Choisissez un support externe : une panne ou un vol "
                                  "du poste emporterait aussi la sauvegarde.")
    return redirect("sauvegarde:ecran")


@sensitive_variables("phrase")
@sensitive_post_parameters("phrase", "confirmation")
@require_POST
def definir_phrase(request):
    form = PhraseForm(request.POST)
    if not form.is_valid():
        return render(request, "sauvegarde/ecran.html", _contexte(form_phrase=form))
    coffre = _coffre()
    remplace = _etat_phrase(coffre) == "definie"
    phrase = form.cleaned_data["phrase"]
    try:
        coffre.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    except ErreurCoffre:
        messages.error(request, "Le gestionnaire d'identifiants de Windows a refusé "
                                "l'enregistrement : la phrase n'a pas été changée.")
        return redirect("sauvegarde:ecran")
    tracer("sauvegarde_phrase_definie", utilisateur=request.user, remplacement=remplace)
    messages.success(request, "Phrase secrète enregistrée dans le gestionnaire d'identifiants "
                              "de Windows.")
    if remplace:
        messages.warning(request, "Les sauvegardes déjà faites restent lisibles avec l'ancienne "
                                  "phrase seulement : gardez-la avec elles.")
    return redirect("sauvegarde:ecran")


@require_POST
def sauvegarder_maintenant(request):
    resultat = automatique.sauvegarder_maintenant(coffre=_coffre(), utilisateur=request.user)
    if resultat.faite:
        messages.success(request, f"{resultat.message} Fichier : {resultat.fichier.name}")
    else:
        messages.error(request, f"Sauvegarde non faite. {resultat.message}")
    return redirect("sauvegarde:ecran")
