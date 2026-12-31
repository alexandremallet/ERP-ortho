"""Écran « Messages » : modifier les modèles de messages avec un aperçu en direct
(proposition G acceptée le 14/11/2026), et l'aide de l'assistant pour les reformuler.

- À gauche, la liste des messages par groupe ; au centre, les textes ; à droite, l'aperçu
  avec un exemple entièrement fictif, recalculé 400 ms après la dernière frappe SANS rien
  enregistrer.
- « Enregistrer » est explicite (pas de sauvegarde à la perte de focus : on essaie sans
  engager). « Annuler mes changements » recharge les textes enregistrés ; « Revenir au
  texte d'origine » remet les textes par défaut dans les champs, sans les enregistrer.
- Cet écran ne prépare ni n'envoie aucun message.
- Décision D100 (22/11/2026) : un message se personnalise pour un établissement ou pour
  un contact (paramètre ``pour`` : « lieu-12 », « contact-5 »), champ par champ ; voir
  ``personnalisation``. À ce niveau, l'aide de l'assistant n'est pas proposée, et
  « Revenir au modèle par défaut » archive la personnalisation.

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
from . import personnalisation, reformulation

ENTETE_ASSISTANT = "HX-Trigger-After-Swap"


def _message(code: str) -> registre.ModeleMessage:
    try:
        return registre.modele(code)
    except registre.MessageInconnu:
        raise Http404("Message inconnu.") from None


def _cible(request) -> personnalisation.Cible | None:
    """Niveau édité : paramètre ``pour`` (formulaire, sinon adresse) ; vide = défaut."""
    try:
        return personnalisation.cible_depuis(request.POST.get("pour")
                                             or request.GET.get("pour"))
    except personnalisation.CibleInconnue:
        raise Http404("Établissement ou contact introuvable.") from None


def _url(code: str, cible=None) -> str:
    url = reverse("documents:message", args=[code])
    return f"{url}?pour={cible.cle}" if cible is not None else url


def _valeurs_enregistrees(m, cible) -> dict:
    return personnalisation.valeurs_du_niveau(m, cible)


def _valeurs_saisies(m, cible, donnees) -> dict:
    return personnalisation.valeurs_depuis(m, cible, donnees)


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


def _zone_vide(champ) -> dict:
    return {"nom": champ.nom, "id": _id_champ(champ.nom), "propositions": [],
            "en_cours": [], "echec": None}


def _contexte(m, valeurs: dict, *, verification=None, note: str = "", cible=None) -> dict:
    verification = verification or registre.verifier(m, valeurs)
    apercu, explication = registre.composer_apercu(m, valeurs, verification)
    enregistrees = _valeurs_enregistrees(m, cible)
    heritees = personnalisation.valeurs_heritees(m, cible) if cible is not None else {}
    persos = personnalisation.textes(m, cible) if cible is not None else {}
    champs = []
    attente = False
    for champ in m.champs:
        # Aide de l'assistant : au niveau du modèle par défaut seulement.
        zone = (_propositions_du_champ(m, champ, valeurs) if cible is None
                else _zone_vide(champ))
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
            # Niveau personnalisé : texte enregistré pour ce niveau, ou suivi du défaut.
            "personnalise": champ.nom in persos,
            "differe_du_defaut": cible is not None and valeurs[champ.nom] != heritees[champ.nom],
        })
    codes_persos = (set(personnalisation.TextePersonnalise.objects.actifs()
                        .filter(**cible.filtre()).values_list("code", flat=True))
                    if cible is not None else set())
    return {
        "m": m,
        "cible": cible,
        "pour": cible.cle if cible is not None else "",
        "url_message": _url(m.code, cible),
        "codes_personnalises": codes_persos,
        "personnalisees": personnalisation.cibles_personnalisees(),
        "nb_personnalises": sum(1 for c in champs if c["personnalise"]),
        "groupes": registre.par_groupe(),
        "champs": champs,
        "erreurs_generales": verification.erreurs.get("", []),
        "avertissements_generaux": verification.avertissements.get("", []),
        "apercu": apercu,
        "explication_apercu": explication,
        "modifie": any(c["modifie"] for c in champs),
        "assistant_actif": assistant.actif() and cible is None,
        "styles": reformulation.STYLES,
        "attente": attente,
        "note": note,
    }


def _page(request, m, valeurs, *, status=200, note="", verification=None, cible=None):
    return render(request, "documents/messages.html",
                  _contexte(m, valeurs, note=note, verification=verification, cible=cible),
                  status=status)


# --- Pages -------------------------------------------------------------------------------


@require_GET
def liste(request):
    """Premier message de la liste."""
    tous = registre.tous()
    if not tous:
        return render(request, "documents/messages.html", {"groupes": [], "m": None})
    m = tous[0]
    cible = _cible(request)
    return _page(request, m, _valeurs_enregistrees(m, cible), cible=cible)


@require_GET
def message(request, code):
    m = _message(code)
    cible = _cible(request)
    return _page(request, m, _valeurs_enregistrees(m, cible), cible=cible)


@require_POST
def enregistrer(request, code):
    m = _message(code)
    cible = _cible(request)
    valeurs = _valeurs_saisies(m, cible, request.POST)
    try:
        if cible is None:
            changes = registre.enregistrer(m, valeurs, request.user)
        else:
            changes = personnalisation.enregistrer(m, cible, valeurs, request.user)
    except ValidationError:
        return _page(request, m, valeurs, status=422, cible=cible,
                     note="Rien n'est enregistré : corrigez d'abord ce qui est signalé en rouge.")
    if changes and cible is not None:
        notes.success(request, f"Texte enregistré pour {cible.libelle}. Il servira aux "
                               "prochains envois ; ceux déjà préparés ne changent pas.")
    elif changes:
        notes.success(request, "Message enregistré. Il servira aux prochains envois ; ceux "
                               "déjà préparés ne changent pas.")
    else:
        notes.info(request, "Aucun changement à enregistrer.")
    return redirect(_url(m.code, cible))


@require_POST
def origine(request, code):
    """Remet le texte d'origine dans les champs, SANS l'enregistrer."""
    m = _message(code)
    return _page(request, m, registre.valeurs_origine(m),
                 note="Texte d'origine remis dans les champs. Rien n'est encore enregistré : "
                      "relisez l'aperçu, puis touchez « Enregistrer » pour le garder.")


@require_POST
def revenir(request, code):
    """« Revenir au modèle par défaut » pour un établissement ou un contact : la
    personnalisation du champ ``champ`` (de tout le message sans ``champ``) est archivée ;
    le texte suit de nouveau le niveau au-dessus. Rien n'est supprimé."""
    m = _message(code)
    cible = _cible(request)
    if cible is None:
        raise Http404("Choisissez un établissement ou un contact.")
    nom = request.POST.get("champ", "")
    if nom:
        try:
            m.champ(nom)
        except KeyError:
            raise Http404("Champ inconnu.") from None
    revenus = personnalisation.revenir(m, cible, [nom] if nom else None, request.user)
    if revenus:
        notes.success(request, f"Pour {cible.libelle}, ce texte suit de nouveau le modèle par "
                               "défaut. L'ancien texte personnalisé reste dans l'historique.")
    else:
        notes.info(request, "Ce texte suivait déjà le modèle par défaut.")
    return redirect(_url(m.code, cible))


@require_GET
def chercher(request, code):
    """Recherche au fil de la frappe d'un établissement ou d'un contact (fragment)."""
    m = _message(code)
    type_ = request.GET.get("type", "")
    if type_ not in personnalisation.TYPES:
        raise Http404("Type inconnu.")
    texte = request.GET.get("q", "").strip()
    return render(request, "documents/_messages_resultats.html",
                  {"m": m, "type": type_, "texte": texte,
                   "trouves": personnalisation.chercher(type_, texte)})


# --- Fragments (HTMX) ----------------------------------------------------------------------


@require_POST
def apercu(request, code):
    """Aperçu et contrôles du texte saisi, sans rien enregistrer."""
    m = _message(code)
    cible = _cible(request)
    contexte = _contexte(m, _valeurs_saisies(m, cible, request.POST), cible=cible)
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
