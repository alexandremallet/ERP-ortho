"""Écran Sauvegarde (brief §10, décision D96) : état de la dernière sauvegarde, dossier de
destination (dossiers Google Drive du poste proposés), mot de passe, « Sauvegarder
maintenant » et rappel de la restauration, avec ou sans le logiciel.

Le mot de passe va directement dans le gestionnaire d'identifiants de Windows : il n'est
jamais réaffiché, jamais renvoyé dans le HTML, jamais journalisé. Les écrans sont protégés
par la session (apps.socle.middleware.VerrouillageMiddleware).

Exception voulue (décision D113) : « Générer un mot de passe fort » fabrique sur le poste un
mot de passe de 64 caractères et l'affiche UNE fois, pour qu'il soit copié dans le
gestionnaire de mots de passe de l'utilisateur (KeePass). Il n'est rangé dans le coffre
qu'après la case « Je l'ai enregistré… » cochée et confirmée. Entre les deux étapes, il
n'est gardé nulle part côté serveur (ni session, ni fichier, ni URL) : il revient dans le
formulaire de confirmation. Pages en `Cache-Control: no-store`.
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
from .forms import DestinationForm, PhraseForm, PhraseGenereeForm
from .management.commands.sauvegarder import LONGUEUR_MIN_PHRASE, alerte_meme_disque
from .mot_de_passe import LONGUEUR_GENERE, est_mot_de_passe_genere, generer_mot_de_passe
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
def _lire_etat_phrase(coffre) -> tuple[str, bool]:
    """(état, plus court que la longueur exigée aujourd'hui) ; jamais le mot de passe."""
    try:
        phrase = coffre.lire(NOM_PHRASE_SAUVEGARDE)
    except ErreurCoffre:
        return "indisponible", False
    if not phrase:
        return "absente", False
    etat = "definie" if mot_de_passe_portable(phrase) else "a_changer"
    return etat, len(phrase) < LONGUEUR_MIN_PHRASE


def _etat_phrase(coffre) -> str:
    """« definie », « a_changer », « absente » ou « indisponible » ; jamais le mot de passe.

    « a_changer » : mot de passe défini avant le format ZIP, avec des lettres accentuées
    que certains logiciels lisent mal.
    """
    return _lire_etat_phrase(coffre)[0]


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
    etat_phrase, phrase_courte = _lire_etat_phrase(_coffre())
    return {
        "derniere": derniere,
        "dernier_fichier": etat.dernier_fichier,
        "due": service.sauvegarde_due(etat.derniere_reussie, timezone.localtime()),
        "destination": destination,
        "destination_presente": presente,
        "destination_drive": bool(destination and disque.est_dans_google_drive(destination)),
        "meme_disque": bool(presente and alerte_meme_disque(destination, settings.DATA_DIR)),
        "suggestions_drive": _suggestions(destination),
        "etat_phrase": etat_phrase,
        # Ancien mot de passe plus court que la règle d'aujourd'hui (D113) : il continue
        # de fonctionner ; l'écran propose seulement d'en générer un plus fort.
        "phrase_courte": phrase_courte,
        "longueur_min": LONGUEUR_MIN_PHRASE,
        "longueur_generee": LONGUEUR_GENERE,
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
def _enregistrer_phrase(request, phrase: str, *, genere: bool = False):
    """Range `phrase` dans le coffre de Windows, trace l'action (sans le mot de passe) et
    renvoie vers l'écran."""
    coffre = _coffre()
    remplace = _etat_phrase(coffre) in ("definie", "a_changer")
    try:
        coffre.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    except ErreurCoffre:
        messages.error(request, "Le gestionnaire d'identifiants de Windows a refusé "
                                "l'enregistrement : le mot de passe n'a pas été changé.")
        return redirect("sauvegarde:ecran")
    details = {"remplacement": remplace}
    if genere:
        details["genere"] = True
    tracer("sauvegarde_phrase_definie", utilisateur=request.user, **details)
    messages.success(request, "Mot de passe enregistré dans le gestionnaire d'identifiants "
                              "de Windows.")
    if remplace:
        messages.warning(request, "Les sauvegardes déjà faites restent lisibles avec l'ancien "
                                  "mot de passe seulement : gardez-le avec elles.")
    return redirect("sauvegarde:ecran")


@sensitive_variables("phrase")
@sensitive_post_parameters("phrase", "confirmation")
@require_POST
def definir_phrase(request):
    form = PhraseForm(request.POST)
    if not form.is_valid():
        return render(request, "sauvegarde/ecran.html", _contexte(form_phrase=form))
    return _enregistrer_phrase(request, form.cleaned_data["phrase"])


@sensitive_variables("phrase")
def _page_mot_de_passe_genere(request, phrase: str, form: PhraseGenereeForm | None = None):
    """Page qui montre le mot de passe fabriqué, avec « Copier » et la case « Je l'ai
    enregistré ». Réponse en `Cache-Control: no-store` (apps.socle.securite), jamais
    redirigée : le mot de passe ne passe ni par une URL ni par la session."""
    return render(request, "sauvegarde/mot_de_passe_genere.html", {
        "mot_de_passe": phrase,
        "longueur": len(phrase),
        "form": form or PhraseGenereeForm(),
        "remplacement": _etat_phrase(_coffre()) in ("definie", "a_changer"),
    })


@sensitive_variables("phrase")
@require_POST
def generer_phrase(request):
    """« Générer un mot de passe fort » (décision D113) : fabriqué sur le poste, affiché
    une fois, rien n'est enregistré à ce stade."""
    phrase = generer_mot_de_passe()
    return _page_mot_de_passe_genere(request, phrase)


@sensitive_variables("phrase")
@sensitive_post_parameters("phrase")
@require_POST
def confirmer_phrase_generee(request):
    """Enregistre le mot de passe fabriqué, seulement une fois la case cochée."""
    form = PhraseGenereeForm(request.POST)
    if form.is_valid():
        return _enregistrer_phrase(request, form.cleaned_data["phrase"], genere=True)
    phrase = request.POST.get("phrase", "")
    if "phrase" in form.errors or not est_mot_de_passe_genere(phrase):
        messages.error(request, "Ce mot de passe n'est pas celui fabriqué par le logiciel : "
                                "rien n'a été enregistré. Générez-en un nouveau.")
        return redirect("sauvegarde:ecran")
    # Case non cochée : même étape, même mot de passe, rien d'enregistré.
    return _page_mot_de_passe_genere(request, phrase, form)


@require_POST
def sauvegarder_maintenant(request):
    resultat = automatique.sauvegarder_maintenant(coffre=_coffre(), utilisateur=request.user)
    if resultat.faite:
        messages.success(request, f"{resultat.message} Fichier : {resultat.fichier.name}")
    else:
        messages.error(request, f"Sauvegarde non faite. {resultat.message}")
    return redirect("sauvegarde:ecran")
