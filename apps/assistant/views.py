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
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from apps.sauvegarde.coffre import ErreurCoffre
from apps.socle import edition
from apps.socle.journal import tracer
from connecteurs.ia import AdresseIARefusee, ErreurIA, verifier_adresse

from . import a_verifier, plage, registre, rendu, services
from . import cle as cle_payant
from .models import (
    CORRECTION_CHOIX,
    CORRECTION_COMPOSEE,
    CORRECTION_DATE,
    CORRECTION_OUI_NON,
    STATUTS_OUVERTS,
    DemandeIA,
    Fournisseur,
    ParametresIA,
    Proposition,
    objet_depuis,
)

logger = logging.getLogger("ortho.assistant")

NOMBRE_DEMANDES_AFFICHEES = 30
# Réglages du modèle payant (décision D108), éditables en ligne comme les autres.
CHAMPS_PAYANT = ("fournisseur", "modele_payant", "delai_payant_secondes",
                 "prix_entree_million", "prix_sortie_million")
AVERTISSEMENT_PAYANT = ("Ce que l'assistant lit (photos d'ordonnances, e-mails, notes "
                        "dictées) est envoyé à Anthropic, hors de ce poste. Le modèle de la "
                        "maison, lui, ne fait rien sortir.")
COMMANDE_ESSAI_PAYANT = "manage.py assistant_essai_payant --reel"
# Décision D132 (modèle payant pour tout) : phrase claire et permanente de l'écran Plus →
# Assistant tant que le modèle payant est choisi.
TRANSPARENCE_PAYANT = ("Ce que l'assistant lit (ordonnances, e-mails, relevés bancaires, "
                       "messages vocaux, notes dictées…) est envoyé à Anthropic, hors de ce "
                       "poste, pour être lu. L'assistant ne fait que proposer : vous vérifiez "
                       "et validez toujours.")


def _contexte_payant(parametres: ParametresIA) -> dict:
    """Modèle payant en mots simples : installé ou non, clé enregistrée ou non (jamais la
    clé, ni en entier ni en partie), total du mois."""
    enregistree = parametres.cle_enregistree_le
    payant = services.etat_payant(parametres)
    mode_payant = parametres.fournisseur == Fournisseur.PAYANT
    return {
        "cle_enregistree_texte": (f"le {timezone.localtime(enregistree):%d/%m/%Y} à "
                                  f"{plage.heure(enregistree)}" if enregistree else ""),
        "fournisseur": parametres.fournisseur,
        "mode_payant": mode_payant,
        "mode_repli": parametres.fournisseur == Fournisseur.REPLI,
        "payant": payant,
        # D132 : modèle payant choisi sans clé utilisable : le champ de la clé est mis en
        # évidence (même en mode simulé : c'est un réglage à faire).
        "cle_a_coller": mode_payant and payant.cle != cle_payant.PRESENTE,
        "avertissement_payant": AVERTISSEMENT_PAYANT,
        "transparence_payant": TRANSPARENCE_PAYANT,
        "commande_essai_payant": COMMANDE_ESSAI_PAYANT,
    }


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
        "reglage_active": rendu.rendre_reglage(parametres, "active"),
        # Adresse et modèle de l'ordinateur de la maison (inutiles au modèle payant, D132).
        "reglages_maison": [rendu.rendre_reglage(parametres, c) for c in ("url", "modele")],
        "reglages_avances": [rendu.rendre_reglage(parametres, c) for c in
                             ("modele_images", "delai_secondes", "raisonnement", "essais_max")],
        "reglage_conservation": rendu.rendre_reglage(parametres, "conservation_jours"),
        "reglages_boite": [rendu.rendre_reglage(parametres, c)
                           for c in ("releve_active", "releve_intervalle_minutes")],
        # Décision D121 : deux plages, la seconde facultative (une ligne chacune).
        "plage_1": [rendu.rendre_reglage(parametres, c) for c in ("heure_debut", "heure_fin")],
        "plage_2": [rendu.rendre_reglage(parametres, c)
                    for c in ("heure_debut_2", "heure_fin_2")],
        "reglage_toute_heure": rendu.rendre_reglage(parametres, "a_toute_heure"),
        "reglage_aides": rendu.rendre_reglage(parametres, "aides_a_la_demande"),
        "reglage_fournisseur": rendu.rendre_reglage(parametres, "fournisseur"),
        "reglages_payant": [rendu.rendre_reglage(parametres, c)
                            for c in ("modele_payant", "delai_payant_secondes")],
        "reglages_prix": [rendu.rendre_reglage(parametres, c)
                          for c in ("prix_entree_million", "prix_sortie_million")],
        "consommation": services.consommation_du_mois(parametres),
        **_contexte_payant(parametres),
        "competences": [c for c in registre.toutes() if not c.hors_interrupteur],
        "demandes": demandes,
        "en_attente": DemandeIA.objects.filter(statut__in=STATUTS_OUVERTS).count(),
        "ouvertes": any(d.ouverte for d in demandes),
        **_contexte_etat(parametres),
    }


def _contexte_etat(parametres: ParametresIA) -> dict:
    """État de l'assistant en mots simples (décisions D74, D76) : heures de travail,
    prochaine reprise, ordinateur qui ne répond pas, dernière relève de la boîte."""
    # Décision D108 : les heures ne valent que pour l'ordinateur de la maison ; le modèle
    # payant répond à toute heure.
    dans_la_plage = plage.file_ouverte(parametres)
    injoignable = ""
    if dans_la_plage and parametres.injoignable_depuis is not None:
        injoignable = plage.heure(parametres.injoignable_depuis)
    releve = plage.quand(parametres.derniere_releve_le) if parametres.derniere_releve_le else ""
    if releve.startswith("à "):
        releve = "aujourd'hui " + releve
    texte_plage = plage.texte_plage(parametres)
    a_toute_heure = plage.toujours(parametres)
    if parametres.fournisseur == Fournisseur.PAYANT:
        texte_plage, a_toute_heure = "à toute heure (modèle payant)", True
    elif parametres.fournisseur == Fournisseur.REPLI and not a_toute_heure:
        # D121 : hors des plages de la maison, le modèle payant prend le relais s'il est prêt.
        texte_plage = (f"{texte_plage} pour le modèle de la maison ; en dehors, le modèle "
                       "payant prend le relais")
        a_toute_heure = True
    return {
        "texte_plage": texte_plage,
        "a_toute_heure": a_toute_heure,
        "dans_la_plage": dans_la_plage,
        "texte_reprise": plage.texte_reprise(parametres),
        "injoignable_depuis": injoignable,
        "derniere_releve": releve,
    }


@never_cache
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
    if champ not in rendu.CHAMPS_REGLAGES and champ not in CHAMPS_PAYANT:
        raise Http404("Réglage inconnu.")
    parametres = ParametresIA.charger()
    ancien_fournisseur = parametres.fournisseur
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
            if champ == "fournisseur" and parametres.fournisseur != ancien_fournisseur:
                # Décision D108 : le changement de fournisseur est tracé (codes seulement).
                tracer("ia_fournisseur", parametres, utilisateur=request.user,
                       ancien=ancien_fournisseur, nouveau=parametres.fournisseur)
    parametres = ParametresIA.charger()
    reponse = HttpResponse(rendu.rendre_reglage(parametres, champ, etat="ok"))
    return _avec_evenement(reponse, rendu.EVENEMENT_REGLAGES)


@require_POST
def tester(request):
    """Interroge la liste des modèles du serveur (délai court), puis met en file une
    demande d'essai dont le résultat s'affiche quand il arrive.

    Modèle payant (D108) : AUCUN appel, il serait payant ; le bouton dit seulement si la
    bibliothèque et la clé sont là (l'essai réel se fait par la commande
    `assistant_essai_payant --reel`). « Maison d'abord » : l'ordinateur de la maison est
    testé comme avant, et l'état du modèle payant est ajouté."""
    parametres = ParametresIA.charger()
    contexte = {"modeles": [], "erreur": "", "demande": None, "parametres": parametres,
                "modele_absent": False, **_contexte_payant(parametres)}
    if parametres.fournisseur == Fournisseur.PAYANT:
        tracer("ia_test_connexion", utilisateur=request.user, fournisseur="payant",
               resultat="payant_pret" if contexte["payant"].pret else "payant_incomplet")
        return render(request, "assistant/_test.html", contexte)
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


# --- Clé du modèle payant (décision D120) ------------------------------------------------------
# La clé collée part dans le coffre de Windows ; elle n'est jamais renvoyée dans une page,
# jamais gardée dans la session (réponse : redirection, messages sans la clé), jamais
# journalisée. Les rapports d'erreur de Django la masquent (sensitive_*).

ANCRE_CLE = "#assistant-cle"


def _retour_cle():
    return redirect(reverse("assistant:ecran") + ANCRE_CLE)


@sensitive_variables("texte")
@sensitive_post_parameters("cle")
@never_cache
@require_POST
def cle_enregistrer(request):
    texte = request.POST.get("cle", "")
    try:
        remplacement = cle_payant.enregistrer(texte, utilisateur=request.user)
    except ValueError as exc:
        messages.error(request, f"Clé non enregistrée : {exc}")
        return _retour_cle()
    except ErreurCoffre:
        messages.error(request, cle_payant.MESSAGE_COFFRE_REFUSE)
        return _retour_cle()
    messages.success(request, ("Nouvelle clé enregistrée" if remplacement else "Clé enregistrée")
                     + " dans le coffre de Windows. Elle ne sera plus jamais affichée.")
    return _retour_cle()


@never_cache
@require_POST
def cle_retirer(request):
    try:
        efface = cle_payant.retirer(utilisateur=request.user)
    except ErreurCoffre:
        messages.error(request, cle_payant.MESSAGE_COFFRE_MUET)
        return _retour_cle()
    if efface:
        messages.success(request, "Clé retirée du coffre de Windows : le modèle payant ne "
                                  "peut plus être utilisé avant d'en enregistrer une.")
    else:
        messages.info(request, "Aucune clé n'était enregistrée dans le coffre.")
    return _retour_cle()


@never_cache
@require_POST
def cle_ranger(request):
    """Geste explicite : le fichier de clé du dossier « secrets » va dans le coffre, puis il
    est effacé (jamais automatique)."""
    try:
        resultat = cle_payant.ranger_fichier(utilisateur=request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return _retour_cle()
    except ErreurCoffre:
        messages.error(request, cle_payant.MESSAGE_COFFRE_REFUSE + " Le fichier n'a pas été "
                                                                   "effacé.")
        return _retour_cle()
    if resultat == "rangee":
        messages.success(request, "Clé rangée dans le coffre de Windows ; le fichier en clair a "
                                  "été effacé.")
    else:
        messages.success(request, "Le fichier en clair a été effacé ; la clé déjà enregistrée "
                                  "dans le coffre est gardée.")
    return _retour_cle()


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
        # Modèle payant seul (D108) : il attend Internet, pas le réseau de la maison.
        "modele_payant_seul": ParametresIA.charger().fournisseur == Fournisseur.PAYANT,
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
