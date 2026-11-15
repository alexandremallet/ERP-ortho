"""Écran Sauvegarde (brief §10, décision D96) : état de la dernière sauvegarde, dossier de
destination (dossiers Google Drive du poste proposés), mot de passe, « Sauvegarder
maintenant » et rappel de la restauration, avec ou sans le logiciel.

Le mot de passe va directement dans le gestionnaire d'identifiants de Windows : il n'est
jamais réaffiché, jamais renvoyé dans le HTML, jamais journalisé. Les écrans sont protégés
par la session (apps.socle.middleware.VerrouillageMiddleware).
"""
from dataclasses import replace
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from apps.socle.journal import tracer

from . import automatique, disque, service
from .coffre import NOM_PHRASE_SAUVEGARDE, ErreurCoffre, coffre_par_defaut
from .forms import DestinationForm, PhraseForm
from .management.commands.sauvegarder import alerte_meme_disque
from .zip_aes import mot_de_passe_portable

# DÉCISION PROVISOIRE : nom du sous-dossier créé dans « Mon Drive » quand l'utilisateur
# choisit un dossier Google Drive proposé à l'écran.
NOM_DOSSIER_DRIVE = "Sauvegardes OrthoGestion"


def _coffre():
    """Point d'injection des tests (CoffreMemoire) : jamais le vrai coffre dans un test."""
    return coffre_par_defaut()


def _dossiers_google_drive() -> list[Path]:
    """Point d'injection des tests : dossiers « Mon Drive » détectés sur le poste."""
    return disque.dossiers_google_drive()


@sensitive_variables("phrase")
def _etat_phrase(coffre) -> str:
    """« definie », « a_changer », « absente » ou « indisponible » ; jamais le mot de passe.

    « a_changer » : mot de passe défini avant le format ZIP, avec des lettres accentuées
    que certains logiciels lisent mal.
    """
    try:
        phrase = coffre.lire(NOM_PHRASE_SAUVEGARDE)
    except ErreurCoffre:
        return "indisponible"
    if not phrase:
        return "absente"
    return "definie" if mot_de_passe_portable(phrase) else "a_changer"


def _suggestions(destination: Path | None) -> list[dict]:
    suggestions = []
    for racine in _dossiers_google_drive():
        cible = racine / NOM_DOSSIER_DRIVE
        suggestions.append({"racine": str(racine), "cible": str(cible),
                            "choisie": destination is not None and Path(destination) == cible})
    return suggestions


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
        "destination_drive": bool(destination and disque.est_dans_google_drive(destination)),
        "meme_disque": bool(presente and alerte_meme_disque(destination, settings.DATA_DIR)),
        "suggestions_drive": _suggestions(destination),
        "etat_phrase": _etat_phrase(_coffre()),
        "form_destination": form_destination or DestinationForm(
            initial={"chemin": str(destination) if destination else ""}),
        "form_phrase": form_phrase or PhraseForm(),
        "commande_restauration": "manage.py restaurer FICHIER --vers DOSSIER",
        "nom_interne": service.NOM_INTERNE,
    }


@require_GET
def ecran(request):
    return render(request, "sauvegarde/ecran.html", _contexte())


def _memoriser_destination(request, chemin: Path, *, google_drive: bool) -> None:
    etat = service.lire_etat(settings.DATA_DIR)
    service.ecrire_etat(settings.DATA_DIR, replace(etat, destination=chemin))
    meme_disque = alerte_meme_disque(chemin, settings.DATA_DIR)
    # Le chemin n'est pas une donnée de patient, mais le journal d'audit ne garde que des
    # codes : on note seulement le changement et les alertes.
    tracer("sauvegarde_destination", utilisateur=request.user, meme_disque=meme_disque,
           google_drive=google_drive)
    messages.success(request, "Dossier de destination enregistré.")
    if meme_disque:
        messages.warning(request, "Attention : ce dossier est sur le même disque que les "
                                  "données. Choisissez un dossier Google Drive ou un support "
                                  "externe : une panne ou un vol du poste emporterait aussi la "
                                  "sauvegarde.")


@require_POST
def choisir_destination(request):
    form = DestinationForm(request.POST)
    if not form.is_valid():
        return render(request, "sauvegarde/ecran.html", _contexte(form_destination=form))
    chemin = form.cleaned_data["chemin"]
    _memoriser_destination(request, chemin, google_drive=disque.est_dans_google_drive(chemin))
    return redirect("sauvegarde:ecran")


@require_POST
def utiliser_google_drive(request):
    """Choix d'un dossier Google Drive proposé : seule une racine détectée sur le poste est
    acceptée (jamais un chemin libre) ; le sous-dossier y est créé s'il manque."""
    demandee = request.POST.get("racine", "")
    racine = next((r for r in _dossiers_google_drive() if str(r) == demandee), None)
    if racine is None:
        messages.error(request, "Ce dossier Google Drive n'est plus disponible : Google Drive "
                                "est-il ouvert ?")
        return redirect("sauvegarde:ecran")
    cible = racine / NOM_DOSSIER_DRIVE
    try:
        cible.mkdir(exist_ok=True)
    except OSError:
        messages.error(request, "Impossible de créer le dossier dans Google Drive : rien n'a "
                                "été changé.")
        return redirect("sauvegarde:ecran")
    _memoriser_destination(request, cible, google_drive=True)
    return redirect("sauvegarde:ecran")


@sensitive_variables("phrase")
@sensitive_post_parameters("phrase", "confirmation")
@require_POST
def definir_phrase(request):
    form = PhraseForm(request.POST)
    if not form.is_valid():
        return render(request, "sauvegarde/ecran.html", _contexte(form_phrase=form))
    coffre = _coffre()
    remplace = _etat_phrase(coffre) in ("definie", "a_changer")
    phrase = form.cleaned_data["phrase"]
    try:
        coffre.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    except ErreurCoffre:
        messages.error(request, "Le gestionnaire d'identifiants de Windows a refusé "
                                "l'enregistrement : le mot de passe n'a pas été changé.")
        return redirect("sauvegarde:ecran")
    tracer("sauvegarde_phrase_definie", utilisateur=request.user, remplacement=remplace)
    messages.success(request, "Mot de passe enregistré dans le gestionnaire d'identifiants "
                              "de Windows.")
    if remplace:
        messages.warning(request, "Les sauvegardes déjà faites restent lisibles avec l'ancien "
                                  "mot de passe seulement : gardez-le avec elles.")
    return redirect("sauvegarde:ecran")


@require_POST
def sauvegarder_maintenant(request):
    resultat = automatique.sauvegarder_maintenant(coffre=_coffre(), utilisateur=request.user)
    if resultat.faite:
        messages.success(request, f"{resultat.message} Fichier : {resultat.fichier.name}")
    else:
        messages.error(request, f"Sauvegarde non faite. {resultat.message}")
    return redirect("sauvegarde:ecran")
