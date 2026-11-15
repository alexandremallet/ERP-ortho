"""Écran « Assistant » et fragments HTMX des propositions.

Toutes ces adresses passent par le contrôle d'accès du socle
(apps.socle.middleware.VerrouillageMiddleware) : session exigée, comme partout.

Seule la vue `tester` parle directement au serveur de l'assistant (liste des modèles,
délai court) ; tout le reste passe par la file traitée en arrière-plan.
"""
from __future__ import annotations

import logging
from datetime import date

from django.contrib import messages
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.socle import edition
from apps.socle.journal import tracer
from connecteurs.ia import AdresseIARefusee, ErreurIA, verifier_adresse

from . import a_verifier, plage, registre, rendu, services
from .models import (
    CORRECTION_CHOIX,
    CORRECTION_COMPOSEE,
    CORRECTION_DATE,
    CORRECTION_OUI_NON,
    STATUTS_OUVERTS,
    DemandeIA,
    ParametresIA,
    Proposition,
    objet_depuis,
)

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
        "reglage_conservation": rendu.rendre_reglage(parametres, "conservation_jours"),
        "reglages_boite": [rendu.rendre_reglage(parametres, c)
                           for c in ("releve_active", "releve_intervalle_minutes")],
        "reglages_plage": [rendu.rendre_reglage(parametres, c)
                           for c in ("heure_debut", "heure_fin", "a_toute_heure")],
        "reglage_aides": rendu.rendre_reglage(parametres, "aides_a_la_demande"),
        "competences": [c for c in registre.toutes() if not c.hors_interrupteur],
        "demandes": demandes,
        "en_attente": DemandeIA.objects.filter(statut__in=STATUTS_OUVERTS).count(),
        "ouvertes": any(d.ouverte for d in demandes),
        **_contexte_etat(parametres),
    }


def _contexte_etat(parametres: ParametresIA) -> dict:
    """État de l'assistant en mots simples (décisions D74, D76) : heures de travail,
    prochaine reprise, ordinateur qui ne répond pas, dernière relève de la boîte."""
    dans_la_plage = plage.dans_la_plage(parametres)
    injoignable = ""
    if dans_la_plage and parametres.injoignable_depuis is not None:
        injoignable = plage.heure(parametres.injoignable_depuis)
    releve = plage.quand(parametres.derniere_releve_le) if parametres.derniere_releve_le else ""
    if releve.startswith("à "):
        releve = "aujourd'hui " + releve
    return {
        "texte_plage": plage.texte_plage(parametres),
        "a_toute_heure": plage.toujours(parametres),
        "dans_la_plage": dans_la_plage,
        "texte_reprise": plage.texte_reprise(parametres),
        "injoignable_depuis": injoignable,
        "derniere_releve": releve,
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
    if donnees.get("g"):  # groupe de l'écran « À vérifier »
        return rendu.rendre_groupe(donnees["t"], donnees["i"], **options)
    return rendu.rendre_bloc(donnees["t"], donnees["i"], donnees.get("ti") or rendu.TITRE_DEFAUT,
                             competences=donnees.get("c"), actions=donnees.get("a", ""),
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


MESSAGE_COMPOSEE = ("Pour changer ce choix, ignorez la proposition et saisissez "
                    "directement.")


def _valeur_postee(proposition: Proposition, brut: str | None):
    """Valeur corrigée envoyée par le formulaire, ramenée au type de la valeur proposée
    (oui/non → booléen ; date contrôlée). Vide → None (la valeur proposée est gardée).
    Lève ValidationError si la correction n'a pas la bonne forme."""
    if brut is None:
        return None
    brut = brut.replace("\r\n", "\n")
    if not brut.strip():
        return None
    sorte = proposition.type_correction
    if sorte == CORRECTION_CHOIX:
        return brut.strip()  # contrôlé par services.accepter (un des codes proposés)
    if sorte == CORRECTION_COMPOSEE:
        raise ValidationError(MESSAGE_COMPOSEE)
    if sorte == CORRECTION_OUI_NON:
        choix = {"oui": True, "non": False}.get(brut.strip().lower())
        if choix is None:
            raise ValidationError("Choisissez « Oui » ou « Non ».")
        return choix
    if sorte == CORRECTION_DATE:
        try:
            return date.fromisoformat(brut.strip()).isoformat()
        except ValueError:
            raise ValidationError("Date attendue (jour, mois, année).") from None
    return brut


@require_POST
def accepter(request, pk: int):
    proposition = get_object_or_404(Proposition.objects.select_related("demande"), pk=pk)
    try:
        valeur = _valeur_postee(proposition, request.POST.get("valeur"))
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
    competences = donnees.get("c")
    if donnees.get("g"):  # écran « À vérifier » : seulement la présentation standard
        competences = a_verifier.codes_standard(donnees["t"], donnees["i"])
    services.tout_accepter(objet, request.user, erreurs=erreurs, competences=competences)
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
    if request.POST.get("suite") == "a_verifier":
        if edition_htmx(request):
            reponse = render(request, "assistant/_a_verifier_etat.html",
                             _contexte_a_verifier(request, message=erreur))
            return _avec_evenement(reponse) if not erreur else reponse
        if erreur:
            messages.error(request, erreur)
        return redirect("assistant:a_verifier")
    if erreur:
        messages.error(request, erreur)
    return redirect("assistant:ecran")


@require_POST
def relancer(request, pk: int):
    return _geste_demande(request, pk, services.relancer)


@require_POST
def annuler(request, pk: int):
    return _geste_demande(request, pk, services.annuler)


# --- Écran « À vérifier » ---------------------------------------------------------------------


def edition_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _entier(valeur) -> int | None:
    return int(valeur) if isinstance(valeur, str) and valeur.isdigit() else None


def _contexte_a_verifier(request, *, message: str = "", avec_groupes: bool = False) -> dict:
    """Contexte de l'écran (et de son fragment d'état). `depuis` : plus grand identifiant
    de proposition affiché à l'ouverture, pour signaler les nouvelles."""
    etat = services.etat()
    depuis = _entier(request.POST.get("depuis") or request.GET.get("depuis"))
    file = a_verifier.etat_file()
    contexte = {
        "etat": etat,
        "file": file,
        # Hors des heures de travail (D76) : « L'assistant reprendra à 18 h », sans alerte.
        "reprise": plage.texte_reprise(),
        "attente": rendu.depuis(file.plus_ancienne.cree_le) if file.plus_ancienne else "",
        "message": message,
        "nombre_groupes": 0,
        "nouvelles": 0,
        "depuis": depuis if depuis is not None else 0,
    }
    if not etat.actif:
        contexte["nombre_groupes"] = a_verifier.nombre_groupes()
        return contexte
    if avec_groupes:
        contexte["depuis"] = a_verifier.dernier_identifiant()
        groupes, total = a_verifier.groupes()
        contexte["groupes_html"] = [rendu.rendre_groupe(g.objet_type, g.objet_id, groupe=g,
                                                        verifier_actif=False)
                                    for g in groupes]
        contexte["reste"] = total - len(groupes)
    elif depuis is not None:
        contexte["nouvelles"] = a_verifier.nouvelles_depuis(depuis)
    return contexte


@require_GET
def a_verifier_ecran(request):
    """Tout ce que l'assistant a préparé et qui attend un geste, regroupé par objet."""
    fragment = request.GET.get("fragment")
    if fragment == "resume":
        return HttpResponse(rendu.rendre_resume())
    if fragment == "etat":
        return render(request, "assistant/_a_verifier_etat.html", _contexte_a_verifier(request))
    return render(request, "assistant/a_verifier.html",
                  _contexte_a_verifier(request, avec_groupes=True))


@require_GET
def compte(request):
    """Pastille du menu : ne fait que compter (requête légère, rafraîchie toutes les 30 s)."""
    return HttpResponse(rendu.rendre_pastille(reverse("assistant:a_verifier")
                                              if request.GET.get("actuel") else ""))


@require_POST
def relancer_tout(request):
    """« Réessayer maintenant » : toutes les demandes en file repartent tout de suite."""
    n = services.relancer_tout(request.user)
    message = (f"Nouvel essai demandé pour {n} demande{'s' if n > 1 else ''}." if n
               else "Aucune demande n'attend.")
    if edition_htmx(request):
        reponse = render(request, "assistant/_a_verifier_etat.html",
                         _contexte_a_verifier(request, message=message))
        return _avec_evenement(reponse)
    messages.info(request, message)
    return redirect("assistant:a_verifier")


@require_POST
def ecarter(request):
    """« Ne plus afficher » : propositions d'un élément devenu introuvable, passées
    « périmées » (gardées, jamais supprimées)."""
    donnees = _jeton_objet(request, request.POST)
    if donnees is None or not donnees.get("g"):
        return HttpResponseBadRequest("Jeton invalide.")
    if objet_depuis(donnees["t"], donnees["i"]) is not None:
        return _reponse_bloc(request, donnees["t"], donnees["i"], succes=False,
                             message="Cet élément existe : ouvrez-le pour vérifier.")
    services._perimer_reference(donnees["t"], donnees["i"], utilisateur=request.user)
    return _reponse_bloc(request, donnees["t"], donnees["i"])
