"""Bloc « Envoyer le compte rendu » sous le bilan (décision D83).

- Une ligne par destinataire possible, une case par moyen d'envoi ; une case grisée (pas
  de coordonnée) a un petit « + Ajouter » qui ouvre SUR PLACE les champs manquants : la
  coordonnée est écrite sur la fiche du contact et la case devient disponible.
- « Autre destinataire » (envoi exceptionnel) : le contact est créé, lié au patient, et
  coché.
- Chaque geste répond par le bloc entier (fragment HTMX ``#envoi``) ; les formulaires
  « + Ajouter » et « Autre destinataire » se soumettent aussi sans HTMX (retour au bilan).
- Les cases ne font que CHOISIR. Une fois le compte rendu finalisé : « Aperçu avant
  envoi » prépare les envois cochés (rien ne part), l'écran d'aperçu les montre tous
  (destinataire, moyen, objet, texte, PDF joint) et un seul bouton les confirme ; on peut
  en décocher un au dernier moment.

Journaux techniques : identifiants seulement.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.documents import envois as service_envois
from apps.documents.models import StatutEnvoi
from apps.socle import edition

from . import services
from .models import Bilan

logger = logging.getLogger("ortho.bilans")

AIDE_BLOC = ("Cochez à qui envoyer le compte rendu et comment. Rien ne part tout de suite : "
             "une fois le compte rendu finalisé, vous verrez un aperçu de chaque envoi avant "
             "de confirmer.")


def _bilan(pk: int) -> Bilan:
    return get_object_or_404(Bilan.objects.select_related("acte__patient", "document"), pk=pk)


def _url(bilan: Bilan) -> str:
    return reverse("bilans:bilan", args=[bilan.pk]) + "#envoi"


def contexte_envoi(bilan: Bilan, *, ouvert: tuple | None = None, form=None, form_autre=None,
                   message: str = "", erreur: str = "") -> dict:
    """Contexte du bloc. ``ouvert`` : (contact, canal) dont les champs « + Ajouter » sont
    ouverts, avec ``form`` (saisie refusée) ; ``form_autre`` : saisie refusée de « Autre
    destinataire » (le volet reste ouvert)."""
    bilan = Bilan.objects.select_related("acte__patient").get(pk=bilan.pk)
    lignes = services.lignes_envoi(bilan)
    a_envoyer = sum(1 for l in lignes for m in l.moyens if m.coche and not m.parti)
    for ligne in lignes:
        for moyen in ligne.moyens:
            moyen.ouvert = ouvert == (ligne.contact.pk, moyen.canal)
            moyen.form = None
            if moyen.ouvert:
                moyen.form = form or services.formulaire_coordonnee(ligne.contact, moyen.canal)
    return {
        "bilan": bilan,
        "lignes": lignes,
        "a_envoyer": a_envoyer,
        "finalise": not bilan.est_brouillon and bilan.document_id is not None,
        "form_autre": form_autre or services.AutreDestinataireForm(),
        "autre_ouvert": form_autre is not None,
        "message": message,
        "erreur": erreur,
        "aide": AIDE_BLOC,
        "envois_en_attente": StatutEnvoi.EN_ATTENTE_RESEAU,
    }


def rendre_bloc(request, bilan: Bilan, **options) -> str:
    return render_to_string("bilans/_envoi.html", {"e": contexte_envoi(bilan, **options)},
                            request=request)


def _reponse(request, bilan: Bilan, *, status: int = 200, supplement: str = "", **options):
    """Le bloc (requête HTMX) ; sans HTMX, retour au bilan avec le message."""
    if not request.headers.get("HX-Request"):
        if options.get("erreur"):
            messages.error(request, options["erreur"])
        elif options.get("message"):
            messages.success(request, options["message"])
        return redirect(_url(bilan))
    return HttpResponse(rendre_bloc(request, bilan, **options) + supplement, status=status)


def _copie_oob(bilan: Bilan) -> str:
    """La case « copie remise à l'équipe soignante », remplacée dans la page."""
    html = str(edition.rendre_champ(Bilan.objects.get(pk=bilan.pk), "copie_equipe_soignante",
                                    etat="ok"))
    return html.replace("<div ", '<div hx-swap-oob="true" ', 1)


@require_POST
def choix(request, pk):
    """Coche ou décoche une case (destinataire, moyen). Rien ne part."""
    bilan = _bilan(pk)
    contact, canal = request.POST.get("contact", ""), request.POST.get("canal", "")
    coche = request.POST.get("coche") == "1"
    try:
        copie = services.choisir_envoi(bilan, contact, canal, coche, request.user)
    except services.ErreurBilan as erreur:
        return _reponse(request, bilan, status=422, erreur=str(erreur))
    logger.info("bilans choix_envoi bilan=%s", bilan.pk)
    if copie:
        return _reponse(request, bilan, supplement=_copie_oob(bilan),
                        message="« Copie remise à l'équipe soignante » est cochée aussi sur "
                                "le compte rendu.")
    return _reponse(request, bilan)


@require_http_methods(["GET", "POST"])
def coordonnee(request, pk):
    """« + Ajouter » : GET ouvre les champs manquants sur place (sans paramètre : referme) ;
    POST les écrit sur la fiche du contact."""
    bilan = _bilan(pk)
    donnees = request.POST if request.method == "POST" else request.GET
    contact, canal = donnees.get("contact", ""), donnees.get("canal", "")
    if request.method == "GET":
        if not contact:
            return HttpResponse(rendre_bloc(request, bilan))
        try:
            ligne = services._ligne_de(bilan, contact)
            if canal not in services.canaux_pertinents(ligne[0]):
                raise services.EnvoiImpossible("Moyen d'envoi inconnu.")
        except services.ErreurBilan as erreur:
            return HttpResponse(rendre_bloc(request, bilan, erreur=str(erreur)), status=422)
        return HttpResponse(rendre_bloc(request, bilan, ouvert=(ligne[0].pk, canal)))
    try:
        enregistre = services.ajouter_coordonnee(bilan, contact, canal, request.POST,
                                                 request.user)
    except services.CoordonneeInvalide as erreur:
        if not request.headers.get("HX-Request"):
            messages.error(request, "Coordonnée non enregistrée : vérifiez la saisie.")
            return redirect(_url(bilan))
        ligne = services._ligne_de(bilan, contact)
        return HttpResponse(rendre_bloc(request, bilan, ouvert=(ligne[0].pk, canal),
                                        form=erreur.form, erreur=str(erreur)), status=422)
    except services.ErreurBilan as erreur:
        return _reponse(request, bilan, status=422, erreur=str(erreur))
    logger.info("bilans coordonnee_ajoutee bilan=%s contact=%s", bilan.pk, enregistre.pk)
    return _reponse(request, bilan, message=f"Coordonnée enregistrée sur la fiche de "
                                            f"{enregistre} : la case est disponible.")


@require_POST
def autre(request, pk):
    """« Autre destinataire » : contact créé, lié au patient, et coché."""
    bilan = _bilan(pk)
    try:
        contact = services.ajouter_destinataire(bilan, request.POST, request.user)
    except services.CoordonneeInvalide as erreur:
        if not request.headers.get("HX-Request"):
            messages.error(request, "Destinataire non ajouté : " + (" ".join(
                erreur.form.non_field_errors()) or "vérifiez la saisie."))
            return redirect(_url(bilan))
        return HttpResponse(rendre_bloc(request, bilan, form_autre=erreur.form,
                                        erreur=str(erreur)), status=422)
    logger.info("bilans destinataire_ajoute bilan=%s contact=%s", bilan.pk, contact.pk)
    return _reponse(request, bilan, message=f"{contact} est ajouté(e) aux contacts du patient "
                                            "et coché(e) pour l'envoi.")


@require_POST
def preparer(request, pk):
    """« Aperçu avant envoi » : prépare les envois cochés (rien ne part), puis l'aperçu."""
    bilan = _bilan(pk)
    try:
        envois, erreurs = services.preparer_envois_choisis(bilan, request.user)
    except services.ErreurBilan as erreur:
        messages.error(request, str(erreur))
        return redirect(_url(bilan))
    for erreur in erreurs:
        messages.error(request, f"Envoi impossible : {erreur}")
    if not envois:
        if not erreurs:
            messages.info(request, "Aucun envoi coché qui ne soit déjà parti.")
        return redirect(_url(bilan))
    return redirect("bilans:apercu_envois", pk=bilan.pk)


@require_GET
def apercu(request, pk):
    """Un seul écran : chaque envoi coché, tel qu'il partira."""
    bilan = _bilan(pk)
    envois = services.envois_a_confirmer(bilan)
    return render(request, "bilans/envois_apercu.html", {
        "bilan": bilan,
        "apercus": [{"envoi": e, "a": service_envois.apercu(e),
                     "manuel": e.canal in services.CANAUX_ENVOI_MANUEL} for e in envois],
        "simulation": any(service_envois.apercu(e)["simulation"] for e in envois),
        "onglet": "liste",
    })


@require_POST
def confirmer(request, pk):
    """« Confirmer et envoyer » : seule action qui fait partir les envois de l'aperçu ;
    ceux décochés sont annulés."""
    bilan = _bilan(pk)
    rapport = services.confirmer_envois_choisis(bilan, request.POST.getlist("envoi"),
                                                request.user)
    if rapport.envoyes:
        simule = all(e.simule for e in rapport.envoyes)
        n = len(rapport.envoyes)
        messages.success(request, f"{n} envoi{'s' if n > 1 else ''} parti{'s' if n > 1 else ''}"
                                  + (" (simulation : rien n'a quitté le poste)" if simule else "")
                                  + ".")
    if rapport.en_attente:
        messages.info(request, "Pas de réseau : les envois confirmés partiront au retour de "
                               "la connexion.")
    if rapport.annules:
        messages.info(request, f"{len(rapport.annules)} envoi(s) décoché(s) : rien n'est parti "
                               "pour eux.")
    for erreur in rapport.erreurs:
        messages.error(request, f"Envoi impossible : {erreur}")
    return redirect(_url(bilan))
