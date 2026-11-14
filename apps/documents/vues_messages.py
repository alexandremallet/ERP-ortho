"""Écran « Messages » : modifier les modèles de messages avec un aperçu en direct
(proposition G acceptée le 14/11/2026), et l'aide de l'assistant pour les reformuler.

- À gauche, la liste des messages par groupe ; au centre, les textes ; à droite, l'aperçu
  avec un exemple entièrement fictif, recalculé 400 ms après la dernière frappe SANS rien
  enregistrer.
- « Enregistrer » est explicite (pas de sauvegarde à la perte de focus : on essaie sans
  engager). « Annuler mes changements » recharge les textes enregistrés ; « Revenir au
  texte d'origine » remet les textes par défaut dans les champs, sans les enregistrer.
- Cet écran ne prépare ni n'envoie aucun message.

Protégé par la session (``apps.socle.middleware``).
"""
from __future__ import annotations

from django.contrib import messages as notes
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.assistant import services as assistant
from apps.assistant.models import Proposition, StatutProposition

from . import modeles_messages as registre
from . import reformulation

ENTETE_ASSISTANT = "HX-Trigger-After-Swap"


def _message(code: str) -> registre.ModeleMessage:
    try:
        return registre.modele(code)
    except registre.MessageInconnu:
        raise Http404("Message inconnu.") from None


def _id_champ(nom: str) -> str:
    return f"msg-{nom}"


def _propositions_du_champ(m, champ, valeurs: dict) -> dict:
    """Propositions ouvertes, demandes en cours et dernier échec d'un champ ; chaque
    proposition avec son propre aperçu (les autres textes tels que saisis)."""
    propositions = []
    for p in reformulation.propositions(m.code, champ.nom):
        texte = p.valeur if isinstance(p.valeur, str) else ""
        avec = dict(valeurs)
        avec[champ.nom] = texte
        apercu, explication = registre.composer_apercu(m, avec)
        propositions.append({"p": p, "texte": texte, "style": reformulation.style_de(p.demande),
                             "apercu": apercu, "explication": explication})
    en_cours = [reformulation.style_de(d)
                for d in reformulation.demandes_en_cours(m.code, champ.nom)]
    echec = reformulation.dernier_echec(m.code, champ.nom)
    return {
        "nom": champ.nom,
        "id": _id_champ(champ.nom),
        "propositions": propositions,
        "en_cours": en_cours,
        "echec": ({"style": reformulation.style_de(echec), "message": echec.message_erreur}
                  if echec is not None and not propositions else None),
    }


def _contexte(m, valeurs: dict, *, verification=None, note: str = "") -> dict:
    verification = verification or registre.verifier(m, valeurs)
    apercu, explication = registre.composer_apercu(m, valeurs, verification)
    enregistrees = registre.valeurs_enregistrees(m)
    champs = []
    attente = False
    for champ in m.champs:
        zone = _propositions_du_champ(m, champ, valeurs)
        attente = attente or bool(zone["en_cours"])
        champs.append({
            "champ": champ,
            "id": _id_champ(champ.nom),
            "valeur": valeurs[champ.nom],
            "erreurs": verification.erreurs.get(champ.nom, []),
            "avertissements": verification.avertissements.get(champ.nom, []),
            "modifie": valeurs[champ.nom] != enregistrees[champ.nom],
            "zone": zone,
            "obligatoires": set(champ.obligatoires),
        })
    return {
        "m": m,
        "groupes": registre.par_groupe(),
        "champs": champs,
        "erreurs_generales": verification.erreurs.get("", []),
        "avertissements_generaux": verification.avertissements.get("", []),
        "apercu": apercu,
        "explication_apercu": explication,
        "modifie": any(c["modifie"] for c in champs),
        "assistant_actif": assistant.actif(),
        "styles": reformulation.STYLES,
        "attente": attente,
        "note": note,
    }


def _page(request, m, valeurs, *, status=200, note="", verification=None):
    return render(request, "documents/messages.html",
                  _contexte(m, valeurs, note=note, verification=verification), status=status)


# --- Pages -------------------------------------------------------------------------------


@require_GET
def liste(request):
    """Premier message de la liste."""
    tous = registre.tous()
    if not tous:
        return render(request, "documents/messages.html", {"groupes": [], "m": None})
    m = tous[0]
    return _page(request, m, registre.valeurs_enregistrees(m))


@require_GET
def message(request, code):
    m = _message(code)
    return _page(request, m, registre.valeurs_enregistrees(m))


@require_POST
def enregistrer(request, code):
    m = _message(code)
    valeurs = registre.valeurs_depuis(m, request.POST)
    try:
        changes = registre.enregistrer(m, valeurs, request.user)
    except ValidationError:
        return _page(request, m, valeurs, status=422,
                     note="Rien n'est enregistré : corrigez d'abord ce qui est signalé en rouge.")
    if changes:
        notes.success(request, "Message enregistré. Il servira aux prochains envois ; ceux "
                               "déjà préparés ne changent pas.")
    else:
        notes.info(request, "Aucun changement à enregistrer.")
    return redirect("documents:message", code=m.code)


@require_POST
def origine(request, code):
    """Remet le texte d'origine dans les champs, SANS l'enregistrer."""
    m = _message(code)
    return _page(request, m, registre.valeurs_origine(m),
                 note="Texte d'origine remis dans les champs. Rien n'est encore enregistré : "
                      "relisez l'aperçu, puis touchez « Enregistrer » pour le garder.")


# --- Fragments (HTMX) ----------------------------------------------------------------------


@require_POST
def apercu(request, code):
    """Aperçu et contrôles du texte saisi, sans rien enregistrer."""
    m = _message(code)
    contexte = _contexte(m, registre.valeurs_depuis(m, request.POST))
    return HttpResponse(render_to_string("documents/_messages_reponse_apercu.html", contexte,
                                         request=request))


def _zone(request, m, champ, valeurs, *, note="", oob=False) -> str:
    zone = _propositions_du_champ(m, champ, valeurs)
    zone["note"] = note
    return render_to_string("documents/_messages_propositions.html",
                            {"zone": zone, "m": m, "oob": oob}, request=request)


@require_POST
def reformuler(request, code):
    """Demande à l'assistant une autre formulation du champ (mise en file seulement)."""
    m = _message(code)
    try:
        champ = m.champ(request.POST.get("champ", ""))
    except KeyError:
        raise Http404("Champ inconnu.") from None
    valeurs = registre.valeurs_depuis(m, request.POST)
    style = request.POST.get("style", "")
    try:
        demande = reformulation.demander(m.code, champ.nom, style, valeurs[champ.nom],
                                         request.user)
    except ValueError as exc:
        return HttpResponse(_zone(request, m, champ, valeurs, note=str(exc)), status=422)
    if demande is None:
        return HttpResponse(_zone(request, m, champ, valeurs,
                                  note="L'assistant est éteint : rien n'a été demandé "
                                       "(réglage dans l'écran Assistant)."))
    reponse = HttpResponse(_zone(request, m, champ, valeurs))
    reponse[ENTETE_ASSISTANT] = "assistant-change"
    return reponse


@require_POST
def propositions(request, code):
    """Veille de l'écran : zones de propositions de chaque champ (hors bande)."""
    m = _message(code)
    contexte = _contexte(m, registre.valeurs_depuis(m, request.POST))
    return HttpResponse(render_to_string("documents/_messages_reponse_veille.html", contexte,
                                         request=request))


def _proposition(m, pk) -> Proposition:
    objet = reformulation.repere(m.code)
    if objet is None:
        raise Http404("Proposition introuvable.")
    proposition = (Proposition.objects.select_related("demande")
                   .filter(pk=pk, objet_type=objet._meta.label_lower, objet_id=objet.pk,
                           demande__competence=reformulation.CODE).first())
    if proposition is None:
        raise Http404("Proposition introuvable.")
    return proposition


@require_POST
def utiliser(request, code, pk):
    """Place la proposition dans son champ SANS enregistrer ; l'utilisatrice relit puis
    touche « Enregistrer »."""
    m = _message(code)
    proposition = _proposition(m, pk)
    valeurs = registre.valeurs_depuis(m, request.POST)
    try:
        champ = m.champ(proposition.champ)
    except KeyError:
        raise Http404("Champ inconnu.") from None
    if proposition.statut != StatutProposition.PROPOSEE:
        note = "Cette proposition a déjà été traitée."
    else:
        try:
            assistant.accepter(proposition, request.user)
        except ValidationError as exc:
            note = " ".join(exc.messages)
        else:
            valeurs[champ.nom] = proposition.valeur
            note = (f"Texte de l'assistant placé dans « {champ.libelle} ». Rien n'est encore "
                    "enregistré : relisez, puis touchez « Enregistrer ».")
    contexte = _contexte(m, valeurs, note=note)
    reponse = HttpResponse(render_to_string("documents/_messages_editeur.html", contexte,
                                            request=request))
    reponse[ENTETE_ASSISTANT] = "assistant-change"
    return reponse


@require_POST
def ignorer(request, code, pk):
    m = _message(code)
    proposition = _proposition(m, pk)
    try:
        champ = m.champ(proposition.champ)
    except KeyError:
        raise Http404("Champ inconnu.") from None
    note = ""
    try:
        assistant.ignorer(proposition, request.user)
    except ValidationError as exc:
        note = " ".join(exc.messages)
    valeurs = registre.valeurs_depuis(m, request.POST)
    reponse = HttpResponse(_zone(request, m, champ, valeurs, note=note))
    reponse[ENTETE_ASSISTANT] = "assistant-change"
    return reponse


def url_message(code: str) -> str:
    return reverse("documents:message", args=[code])
