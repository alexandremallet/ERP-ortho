"""Écrans de l'assistant des demandes et des visites (décision D60 ; ``apps/actes/ia.py``).

- **Écran des demandes** : bloc « Coller un e-mail reçu » (zone de texte + bouton). Le suivi
  (``#assistant-email-suivi``) montre les e-mails en cours de lecture et, quand l'assistant
  a fini, une carte par demande préparée : « Créer la demande », « Corriger » (champs
  pré-remplis), « Ignorer », et « Tout créer ». Rien n'est créé sans ce geste ; une demande
  créée enchaîne sur son écran habituel (pour y déposer l'ordonnance). Le suivi se
  rafraîchit toutes les 3 s tant qu'un e-mail est en cours de lecture.
- **Page d'agenda** (``/actes/agenda/<document>/``) : l'image à côté d'un tableau de
  validation ligne par ligne (date et lieu modifiables, case « Créer cette visite »
  décochée quand la date ou le lieu est incertain), puis « Créer les visites cochées ».

L'assistant éteint : les blocs n'apparaissent pas et les actions répondent « éteint ».
Journaux techniques : identifiants seulement ; jamais le texte collé, un nom lu ou l'image.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.assistant import services as assistant
from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.referentiels.models import Contact, Lieu, Patient
from apps.socle import horloge
from apps.socle.journal import tracer

from . import ia
from .forms import TYPES_DEMANDEUR, demandeurs_possibles, patients_possibles
from .models import Demande, StatutDemande as StatutDemandeBilan, Visite

logger = logging.getLogger("ortho.actes")

PATIENCE = ("L'assistant met d'une à quatre minutes ; vous pouvez continuer à travailler, "
            "les propositions apparaîtront ici.")
# Message « aucune demande trouvée » montré pendant ce délai après la lecture.
DUREE_MESSAGE_VIDE = timedelta(hours=2)
PAGES_AGENDA_AFFICHEES = 10
MESSAGE_ETEINT = "L'assistant est éteint (écran Assistant)."

ETATS = {
    StatutDemande.EN_ATTENTE: "en file d'attente",
    StatutDemande.EN_COURS: "en cours de lecture…",
}


def _entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _date(valeur) -> date | None:
    try:
        return date.fromisoformat(str(valeur))
    except ValueError:
        return None


def _etat_texte(demande: DemandeIA) -> str:
    if demande.statut == StatutDemande.EN_ATTENTE and demande.message_erreur:
        return demande.message_erreur  # injoignable : nouvel essai prévu
    return ETATS.get(demande.statut, "")


# =============================================================================================
# E-mail collé → demandes de bilan
# =============================================================================================


def _propositions_email():
    return (Proposition.objects.filter(demande__competence=ia.CODE_EMAIL,
                                       statut=StatutProposition.PROPOSEE)
            .select_related("demande").order_by("demande__cree_le", "demande_id", "id"))


def _doublon(patient: Patient | None, nom_libre: str) -> Demande | None:
    ouvertes = Demande.objects.filter(statut__in=(StatutDemandeBilan.A_PLANIFIER,
                                                  StatutDemandeBilan.PLANIFIEE))
    if patient is not None:
        return ouvertes.filter(patient=patient).order_by("date", "pk").first()
    cle_nom = ia.cle(nom_libre)
    if not cle_nom:
        return None
    for demande in ouvertes.filter(patient__isnull=True).order_by("date", "pk"):
        if ia.cle(demande.nom_patient_libre) == cle_nom:
            return demande
    return None


def _carte(p: Proposition, lieux: list[Lieu], erreurs: dict, saisies: dict) -> dict:
    v = dict(p.valeur) if isinstance(p.valeur, dict) else {}
    saisie = saisies.get(p.pk) or {}
    actifs = {l.pk: l for l in lieux}
    lieu = actifs.get(_entier(v.get("lieu_id")))
    candidats = [actifs[pk] for pk in v.get("lieux_candidats") or [] if pk in actifs]
    patient = None
    pk_patient = ia._choix_id(v.get("patient_choix"))
    if pk_patient is not None:
        patient = Patient.objects.select_related("lieu_de_vie").filter(pk=pk_patient).first()
    demandeur = None
    pk_demandeur = ia._choix_id(v.get("demandeur_choix"))
    if pk_demandeur is not None:
        demandeur = Contact.objects.filter(pk=pk_demandeur).first()
    nom_libre = f"{str(v.get('patient_nom') or '').upper()} {v.get('patient_prenom') or ''}"
    doublon = _doublon(patient, nom_libre.strip())

    # Choix proposés dans « Corriger » : candidats d'abord.
    patients_options = list(Patient.objects.filter(
        pk__in=v.get("patients_candidats") or []).select_related("lieu_de_vie"))
    lieu_saisi = actifs.get(_entier(saisie.get("lieu_id"))) if saisie else None
    lieu_options = lieu_saisi or lieu or (candidats[0] if len(candidats) == 1 else None)
    if lieu_options is not None:
        for patient_lieu in patients_possibles(lieu_options)[:60]:
            if patient_lieu not in patients_options:
                patients_options.append(patient_lieu)
    demandeurs = list(demandeurs_possibles(lieu_options)[:60]) if lieu_options else []
    if demandeur is not None and demandeur not in demandeurs:
        demandeurs.insert(0, demandeur)
    f = {**v, **saisie}
    choix_patient = str(f.get("patient_choix") or "")
    choix_demandeur = str(f.get("demandeur_choix") or "")
    type_choisi = f.get("demandeur_type") or ""
    options_patient = [(f"id:{x.pk}", f"{x.reference} — {x.lieu_de_vie}",
                        choix_patient == f"id:{x.pk}") for x in patients_options]
    options_patient += [
        ("a_identifier", "À identifier plus tard (le nom ci-dessous est noté)",
         choix_patient == "a_identifier"),
        ("nouveau", "Créer la fiche du patient (nom, prénom ci-dessous)",
         choix_patient == "nouveau")]
    options_demandeur = [(f"id:{x.pk}", f"{x} — {x.get_type_display()}",
                          choix_demandeur == f"id:{x.pk}") for x in demandeurs]
    options_demandeur += [
        ("aucun", "Aucun (le nom lu est noté sur la demande)", choix_demandeur == "aucun"),
        ("nouveau", "Créer ce contact (nom, prénom, fonction ci-dessous)",
         choix_demandeur == "nouveau")]
    return {
        "p": p, "v": v, "f": f, "lieu": lieu, "candidats": candidats,
        "options_lieu": options_lieux(lieux, candidats, _entier(f.get("lieu_id"))),
        "lieu_vide_choisi": _entier(f.get("lieu_id")) is None,
        "patient": patient, "demandeur": demandeur,
        "patient_ailleurs": (patient is not None and lieu is not None
                             and patient.lieu_de_vie_id != lieu.pk),
        "doublon": doublon, "options_patient": options_patient,
        "options_demandeur": options_demandeur,
        "options_type": [(val, lib, val == type_choisi) for val, lib in TYPES_DEMANDEUR],
        "jour": _date(v.get("date")),
        "erreurs": erreurs.get(p.pk, []), "ouvert": bool(saisie) or bool(erreurs.get(p.pk)),
    }


def options_lieux(lieux: list[Lieu], candidats: list[Lieu], choisi: int | None) -> list:
    """[(titre du groupe, [(pk, libellé, choisi)])] : les lieux proposés d'abord."""
    groupes = []
    if candidats:
        groupes.append(("Proposés par l'assistant",
                        [(l.pk, str(l), l.pk == choisi) for l in candidats]))
    groupes.append(("Tous les lieux", [(l.pk, str(l), l.pk == choisi and l not in candidats)
                                       for l in lieux if l not in candidats]))
    return groupes


def contexte_email(*, erreurs: dict | None = None, saisies: dict | None = None,
                   message: str = "") -> dict:
    disponible = assistant.actif()
    erreurs, saisies = erreurs or {}, saisies or {}
    ouvertes = list(DemandeIA.objects.filter(
        competence=ia.CODE_EMAIL, statut__in=(StatutDemande.EN_ATTENTE, StatutDemande.EN_COURS))
        .order_by("cree_le", "id"))
    echecs = list(DemandeIA.objects.filter(competence=ia.CODE_EMAIL, statut=StatutDemande.ECHEC)
                  .order_by("-cree_le", "-id")[:5])
    propositions = list(_propositions_email())
    lieux = ia.lieux_actifs() if propositions else []
    cartes = [_carte(p, lieux, erreurs, saisies) for p in propositions]
    vide = None
    derniere = (DemandeIA.objects.filter(competence=ia.CODE_EMAIL)
                .exclude(statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id").first())
    if (derniere is not None and derniere.statut == StatutDemande.TERMINEE
            and not (derniere.resultat or {}).get("propositions")
            and derniere.fin_le and derniere.fin_le >= horloge.maintenant() - DUREE_MESSAGE_VIDE):
        vide = derniere
    for demande in ouvertes:
        demande.etat_texte = _etat_texte(demande)
    return {
        "disponible": disponible, "ouvertes": ouvertes, "echecs": echecs, "cartes": cartes,
        "vide": vide, "en_cours": bool(ouvertes), "message": message, "patience": PATIENCE,
        "longueur_max": ia.LONGUEUR_EMAIL_MAX,
    }


def rendre_email(request, **options) -> str:
    return render_to_string("actes/_assistant_email_suivi.html",
                            {"a": contexte_email(**options)}, request=request)


@require_GET
def assistant_email(request):
    """Fragment de suivi (rafraîchi toutes les 3 s tant qu'un e-mail est en lecture)."""
    return HttpResponse(rendre_email(request))


@require_POST
def assistant_email_lire(request):
    """« Préparer les demandes avec l'assistant » : l'e-mail collé part en file."""
    retour = reverse("actes:demandes") + "#assistant-email"
    try:
        demande = ia.demander_email(request.POST.get("texte", ""), request.user)
    except ValueError as erreur:
        messages.error(request, str(erreur))
        return redirect(retour)
    if demande is None:
        messages.error(request, MESSAGE_ETEINT)
        return redirect(retour)
    logger.info("assistant demande_email demande=%s en file", demande.pk)
    messages.success(request, "L'assistant lit l'e-mail : les demandes préparées apparaîtront "
                              "ici dans quelques minutes. Rien n'est créé sans vous.")
    return redirect(retour)


def _proposition_email(pk: int) -> Proposition:
    return get_object_or_404(Proposition.objects.select_related("demande"), pk=pk,
                             demande__competence=ia.CODE_EMAIL)


def _correction_email(request, proposition: Proposition) -> dict:
    """Valeur corrigée à partir des champs de « Corriger »."""
    post = request.POST
    v = dict(proposition.valeur) if isinstance(proposition.valeur, dict) else {}
    lieu_id = _entier(post.get("lieu"))
    patient = (post.get("patient") or "").strip()
    if not (patient.startswith("id:") or patient in ("a_identifier", "nouveau")):
        patient = "a_identifier"
    demandeur = (post.get("demandeur") or "").strip()
    if not (demandeur.startswith("id:") or demandeur in ("aucun", "nouveau")):
        demandeur = "aucun"
    naissance = _date(post.get("patient_naissance"))
    v.update({
        "lieu_id": lieu_id, "lieu_a_choisir": False,
        "patient_choix": patient,
        "patient_nom": (post.get("patient_nom") or "").strip()[:120],
        "patient_prenom": (post.get("patient_prenom") or "").strip()[:120],
        "patient_naissance": naissance.isoformat() if naissance else None,
        "demandeur_choix": demandeur,
        "demandeur_nom": (post.get("demandeur_nom") or "").strip()[:120],
        "demandeur_prenom": (post.get("demandeur_prenom") or "").strip()[:120],
        "demandeur_type": (post.get("demandeur_type") or "").strip()[:30],
        "motif": (post.get("motif") or "").strip()[:120],
        "date": (post.get("date") or "").strip()[:10],
    })
    return v


def _reponse(html: str, status: int = 200) -> HttpResponse:
    return HttpResponse(html, status=status)


def _redirection_htmx(url: str) -> HttpResponse:
    reponse = HttpResponse(status=204)
    reponse["HX-Redirect"] = url
    return reponse


@require_POST
def assistant_email_creer(request, pk):
    """« Créer la demande » (telle que proposée, ou corrigée si ``corriger`` est posté)."""
    proposition = _proposition_email(pk)
    if not assistant.actif():
        return _reponse(rendre_email(request, message=MESSAGE_ETEINT), 409)
    valeur = _correction_email(request, proposition) if request.POST.get("corriger") else None
    try:
        assistant.accepter(proposition, request.user, valeur)
    except ValidationError as erreur:
        saisies = {proposition.pk: valeur} if valeur is not None else {}
        return _reponse(rendre_email(request, erreurs={proposition.pk: list(erreur.messages)},
                                     saisies=saisies), 422)
    demande = getattr(proposition, "demande_creee", None)
    restantes = _propositions_email().count()
    texte = "Demande créée."
    if (proposition.valeur or {}).get("ordonnance_jointe") == "oui":
        texte += " L'e-mail annonçait une ordonnance jointe : déposez-la ci-dessous."
    if restantes:
        texte += (f" Il reste {restantes} demande{'s' if restantes > 1 else ''} préparée"
                  f"{'s' if restantes > 1 else ''} par l'assistant sur l'écran des demandes.")
    messages.success(request, texte)
    if demande is None:
        return _redirection_htmx(reverse("actes:demandes"))
    return _redirection_htmx(reverse("actes:demande", args=[demande.pk]))


@require_POST
def assistant_email_ignorer(request, pk):
    proposition = _proposition_email(pk)
    try:
        assistant.ignorer(proposition, request.user)
    except ValidationError as erreur:
        return _reponse(rendre_email(request, message=" ".join(erreur.messages)), 422)
    return _reponse(rendre_email(request))


@require_POST
def assistant_email_tout_creer(request):
    """« Tout créer » : chaque demande proposée, telle quelle, dans sa propre transaction ;
    celles que le métier refuse restent affichées avec leur message."""
    if not assistant.actif():
        return _reponse(rendre_email(request, message=MESSAGE_ETEINT), 409)
    erreurs: dict = {}
    creees = 0
    for proposition in list(_propositions_email()):
        try:
            assistant.accepter(proposition, request.user)
            creees += 1
        except ValidationError as erreur:
            erreurs[proposition.pk] = list(erreur.messages)
    if not creees:
        return _reponse(rendre_email(request, erreurs=erreurs,
                                     message="Aucune demande n'a pu être créée : voyez les "
                                             "messages ci-dessous."), 422)
    texte = f"{creees} demande{'s' if creees > 1 else ''} créée{'s' if creees > 1 else ''}."
    if erreurs:
        texte += (f" {len(erreurs)} restent à vérifier : touchez « Créer la demande » sur "
                  "chacune pour voir ce qui manque.")
    messages.success(request, texte)
    return _redirection_htmx(reverse("actes:demandes"))


# =============================================================================================
# Photo de l'agenda → visites
# =============================================================================================


def _demande_agenda(document_pk: int) -> DemandeIA:
    """Dernière lecture (non annulée) de ce document par l'assistant ; 404 si le document
    n'est pas une page d'agenda : aucune autre pièce ne se consulte par ces adresses."""
    from apps.documents.models import Document

    demande = (DemandeIA.objects.filter(competence=ia.CODE_AGENDA,
                                        objet_type=Document._meta.label_lower,
                                        objet_id=document_pk)
               .exclude(statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id").first())
    if demande is None:
        demande = (DemandeIA.objects.filter(competence=ia.CODE_AGENDA,
                                            objet_type=Document._meta.label_lower,
                                            objet_id=document_pk)
                   .order_by("-cree_le", "-id").first())
    if demande is None:
        raise Http404("Page d'agenda introuvable.")
    return demande


def pages_agenda(limite: int = PAGES_AGENDA_AFFICHEES) -> list[dict]:
    """Pages d'agenda lues récemment, avec le nombre de lignes encore à vérifier."""
    pages, vus = [], set()
    for demande in (DemandeIA.objects.filter(competence=ia.CODE_AGENDA)
                    .exclude(statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id")[:50]):
        if demande.objet_id in vus:
            continue
        vus.add(demande.objet_id)
        a_verifier = Proposition.objects.filter(demande=demande,
                                                statut=StatutProposition.PROPOSEE).count()
        demande.etat_texte = _etat_texte(demande)
        pages.append({"demande": demande, "document_id": demande.objet_id,
                      "a_verifier": a_verifier})
        if len(pages) >= limite:
            break
    return pages


def _ligne_agenda(p: Proposition, actifs: dict, lieux: list[Lieu], erreurs: dict,
                  saisies: dict) -> dict:
    v = dict(p.valeur) if isinstance(p.valeur, dict) else {}
    saisie = saisies.get(p.pk)
    candidats = [actifs[pk] for pk in v.get("lieux_candidats") or [] if pk in actifs]
    jour = _date((saisie or {}).get("date") if saisie else v.get("date"))
    lieu = actifs.get(_entier((saisie or {}).get("lieu_id") if saisie else v.get("lieu_id")))
    ligne = {"p": p, "v": v, "candidats": candidats,
             "options_lieu": options_lieux(lieux, candidats, lieu.pk if lieu else None),
             "date": jour, "lieu": lieu, "erreurs": erreurs.get(p.pk, []),
             "ouverte": p.statut == StatutProposition.PROPOSEE, "visite": None,
             "existante": None}
    retenue = p.valeur_retenue if isinstance(p.valeur_retenue, dict) else None
    if p.statut in (StatutProposition.ACCEPTEE, StatutProposition.CORRIGEE) and retenue:
        jour_retenu = _date(retenue.get("date"))
        ligne["visite"] = Visite.objects.filter(date=jour_retenu,
                                                lieu_id=_entier(retenue.get("lieu_id"))).first()
    if ligne["ouverte"] and jour and lieu:
        ligne["existante"] = Visite.objects.filter(date=jour, lieu=lieu).first()
    if saisie is not None:
        ligne["coche"] = bool(saisie.get("coche"))
    else:
        # Cochée d'office seulement si le lieu est un rapprochement exact et la date une
        # date complète à venir (``ia.projets_agenda``).
        ligne["coche"] = bool(v.get("cocher") and jour and lieu
                              and ligne["existante"] is None)
    doutes = []
    if v.get("date") is None:
        doutes.append(v.get("date_explication") or "date illisible")
    elif not v.get("date_sure"):
        doutes.append(v.get("date_explication") or "date incertaine")
    if v.get("lieu_id") is None:
        doutes.append("plusieurs lieux possibles" if len(candidats) > 1 else "lieu inconnu")
    ligne["doutes"] = doutes
    return ligne


def contexte_agenda(document_pk: int, *, erreurs: dict | None = None,
                    saisies: dict | None = None, message: str = "") -> dict:
    demande = _demande_agenda(document_pk)
    erreurs, saisies = erreurs or {}, saisies or {}
    propositions = list(Proposition.objects.filter(demande=demande).exclude(
        statut=StatutProposition.PERIMEE).order_by("id"))
    lieux = ia.lieux_actifs() if propositions else []
    actifs = {l.pk: l for l in lieux}
    lignes = [_ligne_agenda(p, actifs, lieux, erreurs, saisies) for p in propositions]
    demande.etat_texte = _etat_texte(demande)
    ouvertes = [l for l in lignes if l["ouverte"]]
    return {
        "demande": demande, "document_id": document_pk, "lignes": lignes,
        "a_verifier": len(ouvertes), "en_cours": demande.ouverte,
        "echec": demande.statut == StatutDemande.ECHEC,
        "disponible": assistant.actif(), "message": message, "patience": PATIENCE,
        "date_photo": ia.reference_agenda(demande),
    }


def rendre_tableau_agenda(request, document_pk: int, **options) -> str:
    return render_to_string("actes/_agenda_tableau.html",
                            {"a": contexte_agenda(document_pk, **options)}, request=request)


def contexte_import_agenda() -> dict:
    return {"disponible": assistant.actif(), "pages": pages_agenda()}


def _lire_image(fichier) -> tuple[bytes, str]:
    from apps.ordonnances.forms import TAILLE_MAX_OCTETS

    if fichier is None:
        raise ValueError("Choisissez ou prenez une photo de la page de l'agenda.")
    if fichier.size > TAILLE_MAX_OCTETS:
        raise ValueError(f"Photo trop lourde : {TAILLE_MAX_OCTETS // (1024 * 1024)} Mo au plus.")
    contenu = fichier.read()
    mime = ia.type_image(contenu) if contenu else None
    if mime is None:
        raise ValueError("Ce fichier n'est pas une photo lisible (PNG, JPEG ou WebP).")
    return contenu, mime


EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def agenda(request):
    """GET : photographier ou importer une page de l'agenda, et pages déjà lues.
    POST : range la photo (document de l'application) et la met en file pour l'assistant."""
    from apps.documents import stockage
    from apps.documents.models import TypeDocument

    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    if request.method == "GET":
        return render(request, "actes/agenda.html", {"actif": "visites",
                                                     "agenda": contexte_import_agenda()})
    retour = request.POST.get("retour") == "visites"
    adresse_retour = reverse("actes:visites") + "#agenda" if retour else reverse("actes:agenda")
    if not assistant.actif():
        messages.error(request, MESSAGE_ETEINT)
        return redirect(adresse_retour)
    try:
        contenu, mime = _lire_image(request.FILES.get("photo"))
    except ValueError as erreur:
        messages.error(request, str(erreur))
        return redirect(adresse_retour)
    jour = horloge.aujourdhui()
    # Nom sans aucune donnée : la date du jour seulement. Rangé sous _cabinet/autre/.
    document = stockage.ranger(contenu, type=TypeDocument.AUTRE,
                               nom=f"agenda-{jour.isoformat()}{EXTENSIONS[mime]}")
    tracer("agenda_importee", document, utilisateur=request.user)
    demande = assistant.demander(ia.CODE_AGENDA, objet=document,
                                 entree={"date_photo": jour.isoformat()},
                                 utilisateur=request.user, cle=f"{ia.CODE_AGENDA}:{document.pk}")
    if demande is None:
        messages.error(request, MESSAGE_ETEINT)
        return redirect(adresse_retour)
    logger.info("assistant agenda document=%s demande=%s en file", document.pk, demande.pk)
    messages.success(request, "Photo enregistrée : l'assistant la lit. Les visites proposées "
                              "apparaîtront ici ; rien n'est créé sans vous.")
    return redirect("actes:agenda_page", pk=document.pk)


@require_GET
def agenda_page(request, pk):
    return render(request, "actes/agenda_page.html",
                  {"actif": "visites", "a": contexte_agenda(pk)})


@require_GET
def agenda_tableau(request, pk):
    return HttpResponse(rendre_tableau_agenda(request, pk))


@require_GET
def agenda_image(request, pk):
    """L'image de la page d'agenda, pour vérifier à côté du tableau (jamais mise en cache)."""
    from apps.documents import stockage
    from apps.documents.stockage import DocumentAltere

    demande = _demande_agenda(pk)
    try:
        document = ia.document_agenda(demande)
        contenu = stockage.ouvrir(document).read_bytes()
    except (LookupError, DocumentAltere):
        raise Http404("Image introuvable.") from None
    mime = ia.type_image(contenu)
    if mime is None:
        raise Http404("Image illisible.")
    reponse = HttpResponse(contenu, content_type=mime)
    reponse["Cache-Control"] = "private, no-store"
    reponse["X-Content-Type-Options"] = "nosniff"
    return reponse


@require_POST
def agenda_creer(request, pk):
    """« Créer les visites cochées » : chaque ligne cochée, avec la date et le lieu
    affichés (éventuellement corrigés), crée sa visite si elle n'existe pas déjà. Les
    lignes « déjà dans le logiciel » sont closes ; les autres lignes non cochées restent à
    vérifier."""
    demande = _demande_agenda(pk)
    if not assistant.actif():
        return render(request, "actes/agenda_page.html",
                      {"actif": "visites", "a": contexte_agenda(pk, message=MESSAGE_ETEINT)},
                      status=409)
    cochees = {_entier(x) for x in request.POST.getlist("creer")}
    erreurs, saisies = {}, {}
    creees, deja = 0, 0
    for p in Proposition.objects.filter(demande=demande, statut=StatutProposition.PROPOSEE
                                        ).order_by("id"):
        v = dict(p.valeur) if isinstance(p.valeur, dict) else {}
        jour = (request.POST.get(f"date-{p.pk}") or "").strip()[:10]
        lieu_id = _entier(request.POST.get(f"lieu-{p.pk}"))
        saisies[p.pk] = {"date": jour, "lieu_id": lieu_id, "coche": p.pk in cochees}
        jour_d = _date(jour)
        existante = (Visite.objects.filter(date=jour_d, lieu_id=lieu_id).exists()
                     if jour_d and lieu_id else False)
        if p.pk not in cochees and not existante:
            continue
        valeur = {**v, "date": jour or None, "lieu_id": lieu_id}
        try:
            assistant.accepter(p, request.user, valeur)
        except ValidationError as erreur:
            erreurs[p.pk] = list(erreur.messages)
            continue
        if getattr(p, "visite_existait", False):
            deja += 1
        else:
            creees += 1
    if erreurs:
        return render(request, "actes/agenda_page.html", {
            "actif": "visites",
            "a": contexte_agenda(pk, erreurs=erreurs, saisies=saisies,
                                 message="Certaines lignes n'ont pas pu être créées : voyez "
                                         "les messages dans le tableau.")}, status=422)
    if creees:
        messages.success(request, f"{creees} visite{'s' if creees > 1 else ''} "
                                  f"créée{'s' if creees > 1 else ''}. Aucun acte ni patient "
                                  "n'a été ajouté.")
    elif not deja:
        messages.info(request, "Aucune ligne cochée : rien n'a été créé.")
    if deja:
        messages.info(request, f"{deja} ligne{'s' if deja > 1 else ''} déjà dans le logiciel.")
    return redirect("actes:agenda_page", pk=pk)


@require_POST
def agenda_fermer(request, pk):
    """« Ignorer les lignes restantes » : rien n'est créé pour elles."""
    demande = _demande_agenda(pk)
    n = 0
    for p in Proposition.objects.filter(demande=demande, statut=StatutProposition.PROPOSEE):
        try:
            assistant.ignorer(p, request.user)
            n += 1
        except ValidationError:
            continue
    messages.info(request, f"{n} ligne{'s' if n > 1 else ''} ignorée{'s' if n > 1 else ''}.")
    return redirect("actes:agenda_page", pk=pk)


# =============================================================================================
# Demande en échec : réessayer ou laisser tomber (les deux compétences)
# =============================================================================================


def _demande_ia(pk: int) -> DemandeIA:
    return get_object_or_404(DemandeIA, pk=pk, competence__in=ia.CODES)


def _retour(demande: DemandeIA) -> str:
    if demande.competence == ia.CODE_AGENDA:
        return reverse("actes:agenda_page", args=[demande.objet_id])
    return reverse("actes:demandes") + "#assistant-email"


@require_POST
def assistant_relancer(request, pk):
    demande = _demande_ia(pk)
    try:
        assistant.relancer(demande, request.user)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
    else:
        messages.success(request, "L'assistant réessaie.")
    return redirect(_retour(demande))


@require_POST
def assistant_abandonner(request, pk):
    demande = _demande_ia(pk)
    try:
        assistant.annuler(demande, request.user)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
    else:
        messages.info(request, "Demande à l'assistant abandonnée.")
    return redirect(_retour(demande))


def visites_agenda_ouvertes() -> int:
    """Nombre de lignes d'agenda encore à vérifier (bandeau de l'écran des visites)."""
    return Proposition.objects.filter(demande__competence=ia.CODE_AGENDA,
                                      statut=StatutProposition.PROPOSEE).count()
