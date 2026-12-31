"""Écrans de la boîte de réception relevée par l'assistant (décisions D74 et D75).

- « Boîte de réception » : messages relevés, leur état, ce qui en a été fait, pièces à
  classer ; bouton « Relever maintenant ».
- Page d'un message : relire le texte, écouter le message vocal (et taper ce qui est dit
  s'il n'a pas pu être transcrit), demandes créées (annulables d'un toucher), fiches à
  relire, pièces reçues à classer (« C'est l'ordonnance de… »).

Toutes ces adresses passent par le contrôle d'accès du socle (session exigée). Seul
paramètre d'URL : ``pk``. Rien n'est jamais envoyé d'ici. Journaux : identifiants seulement.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from . import boite, rendu, services
from .models import (
    EtatMessage,
    EtatPiece,
    GenrePiece,
    MessageRecu,
    ParametresIA,
    PieceRecue,
)

logger = logging.getLogger("ortho.boite")

MESSAGES_PAR_PAGE = 30
TYPES_AFFICHABLES = {"audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a",
                     "audio/wav", "audio/x-wav", "audio/wave", "audio/ogg", "audio/opus",
                     "audio/amr", "audio/aac", "audio/3gpp"}


def _message(pk: int) -> MessageRecu:
    return get_object_or_404(MessageRecu.objects.select_related("lieu", "demande_ia"), pk=pk)


def _retour_message(message: MessageRecu):
    return redirect("assistant:message", pk=message.pk)


@require_GET
def boite_reception(request):
    """Liste des messages relevés (les plus récents d'abord). ``?a_trier=1`` : seulement les
    messages encore à trier (lien « Voir les N autres » de l'accueil, décision D110)."""
    parametres = ParametresIA.charger()
    seulement_a_trier = request.GET.get("a_trier") == "1"
    messages_releves = MessageRecu.objects.select_related("lieu").order_by("-recu_le", "-pk")
    if seulement_a_trier:
        messages_releves = messages_releves.filter(etat=EtatMessage.A_TRIER,
                                                   vu_le__isnull=True)
    page = Paginator(messages_releves, MESSAGES_PAR_PAGE).get_page(request.GET.get("page"))
    a_classer = (MessageRecu.objects.filter(pieces__etat=EtatPiece.A_CLASSER).distinct()
                 .order_by("-recu_le", "-pk")[:20])
    return render(request, "assistant/boite.html", {
        "parametres": parametres,
        "page": page,
        "seulement_a_trier": seulement_a_trier,
        "a_classer": list(a_classer),
        "releve_due": boite.releve_due(parametres),
        "etat_assistant": services.etat(),
    })


@require_POST
def relever(request):
    """« Relever maintenant » : la boîte est relevée tout de suite (même si la relève
    automatique est coupée). La lecture par l'assistant, elle, se fait en arrière-plan."""
    # DÉCISION PROVISOIRE : relève dans la requête (boîte simulée : instantanée). Avec une
    # vraie boîte et un vrai moteur de transcription, la lancer dans un fil à part.
    rapport = boite.relever(utilisateur=request.user)
    if rapport.motif == "ok":
        messages.success(request, rapport.message)
    else:
        messages.error(request, rapport.message)
    return redirect("assistant:boite")


def _contexte_message(message: MessageRecu, *, erreur: str = "") -> dict:
    pieces = list(message.pieces.select_related("document").order_by("pk"))
    demandes = boite.demandes_du_message(message)
    a_classer = [p for p in pieces if p.etat == EtatPiece.A_CLASSER]
    phrase_lecture = ""
    if message.etat == EtatMessage.EN_LECTURE:
        phrase_lecture = (rendu.phrase_etat(message.demande_ia) if message.demande_ia_id
                          else "L'assistant est éteint : le message attend sa lecture. Vous "
                               "pouvez aussi saisir la demande à la main.")
    planifier = ""
    if message.lieu_id and any(d.statut == "a_planifier" for d in demandes):
        planifier = reverse("actes:demandes") + f"#planifier-{message.lieu_id}"
    from apps.referentiels import fiches_proposees

    fiches = list(fiches_proposees.ouvertes(objet=message))
    for demande in demandes:
        fiches += list(fiches_proposees.ouvertes(objet=demande))
    return {
        "fiches": fiches,
        "suite": reverse("assistant:message", args=[message.pk]),
        "m": message,
        "pieces": pieces,
        "audios": [p for p in pieces if p.genre == GenrePiece.AUDIO],
        "a_classer": a_classer,
        "choix_demandes": boite.demandes_pour_piece(message) if a_classer else [],
        "demandes": demandes,
        "annulables": [d for d in demandes if d.ouverte and not d.lien_message.existante],
        "phrase_lecture": phrase_lecture,
        "echec_lecture": bool(message.demande_ia_id
                              and message.demande_ia.statut == "echec"),
        "peut_taper": message.est_vocal and message.etat in (
            EtatMessage.A_ECOUTER, EtatMessage.A_REPRENDRE, EtatMessage.EN_LECTURE),
        "peut_reprendre": message.etat in (EtatMessage.A_REPRENDRE, EtatMessage.A_TRIER),
        "planifier_url": planifier,
        "renseignements": boite._texte_renseignements(message.renseignements or {}),
        "erreur": erreur,
    }


@require_GET
def message(request, pk: int):
    return render(request, "assistant/message.html", _contexte_message(_message(pk)))


@require_GET
def piece(request, pk: int):
    """Contenu d'une pièce reçue (écoute du message vocal, image, PDF), affiché dans la page,
    jamais mis en cache."""
    from apps.documents import stockage
    from apps.ordonnances.forms import type_de_fichier

    objet = get_object_or_404(PieceRecue.objects.select_related("document"), pk=pk)
    if not objet.lisible_dans_la_page:
        raise Http404("Pièce non affichable.")
    try:
        contenu = stockage.ouvrir(objet.document).read_bytes()
    except stockage.DocumentAltere:
        raise Http404("Pièce introuvable.") from None
    if objet.genre == GenrePiece.AUDIO:
        type_ = objet.type_mime if objet.type_mime in TYPES_AFFICHABLES else "audio/mpeg"
    else:
        trouve = type_de_fichier(contenu[:16])
        if trouve is None:
            raise Http404("Pièce illisible.")
        type_ = trouve[1]
    reponse = HttpResponse(contenu, content_type=type_)
    reponse["Content-Disposition"] = "inline"
    reponse["Cache-Control"] = "private, no-store"
    reponse["X-Content-Type-Options"] = "nosniff"
    return reponse


def _geste(request, message: MessageRecu, action, succes: str):
    try:
        resultat = action()
    except (boite.GesteRefuse, ValidationError) as erreur:
        texte = " ".join(getattr(erreur, "messages", None) or [str(erreur)])
        return render(request, "assistant/message.html",
                      _contexte_message(_message(message.pk), erreur=texte), status=422)
    if succes:
        messages.success(request, succes.format(resultat=resultat))
    return _retour_message(message)


@require_POST
def transcrire(request, pk: int):
    """Texte tapé en écoutant le message vocal : il suit la même voie qu'une transcription."""
    objet = _message(pk)
    return _geste(request, objet,
                  lambda: boite.saisir_transcription(objet, request.POST.get("texte", ""),
                                                     request.user),
                  "Texte enregistré : l'assistant va le lire et créer les demandes.")


@require_POST
def annuler_demandes(request, pk: int):
    """Annule les demandes créées d'après le message (ou l'une d'elles : ``demande``)."""
    objet = _message(pk)
    choisie = request.POST.get("demande", "")
    demande_pk = int(choisie) if choisie.isdigit() else None

    def action():
        n = boite.annuler_demandes(objet, request.user, demande_pk=demande_pk)
        if not n:
            raise boite.GesteRefuse("Aucune demande à annuler.")
        return n

    return _geste(request, objet, action,
                  "{resultat} demande(s) annulée(s). Elles restent visibles dans l'onglet "
                  "« Annulées » des demandes.")


@require_POST
def marquer_traite(request, pk: int):
    objet = _message(pk)
    boite.marquer_traite(objet, request.user)
    messages.success(request, "Message retiré de l'accueil.")
    if request.POST.get("suite") == "accueil":
        return redirect("socle:accueil")
    return redirect("assistant:boite")


@require_POST
def reprendre(request, pk: int):
    objet = _message(pk)
    return _geste(request, objet, lambda: boite.reprendre(objet, request.user),
                  "Le message est repris.")


@require_POST
def recopier(request, pk: int):
    objet = _message(pk)
    return _geste(request, objet, lambda: boite.recopier_renseignements(objet, request.user),
                  "Renseignements recopiés dans la fiche de l'établissement (champs vides "
                  "seulement).")


@require_POST
def classer_piece(request, pk: int):
    objet = get_object_or_404(PieceRecue.objects.select_related("message"), pk=pk)
    return _geste(request, objet.message,
                  lambda: boite.classer_piece(objet, request.POST.get("demande"), request.user),
                  "Ordonnance rangée et rattachée à la demande de bilan (à contrôler).")


@require_POST
def ignorer_piece(request, pk: int):
    objet = get_object_or_404(PieceRecue.objects.select_related("message"), pk=pk)
    return _geste(request, objet.message, lambda: boite.ignorer_piece(objet, request.user),
                  "Pièce gardée avec le message ; ce n'est pas une ordonnance.")


__all__ = ["boite_reception", "relever", "message", "piece", "transcrire",
           "annuler_demandes", "marquer_traite", "reprendre", "recopier", "classer_piece",
           "ignorer_piece"]
