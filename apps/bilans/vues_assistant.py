"""Écran du bilan : l'assistant (décision D60).

Deux zones, rafraîchies séparément (fragments HTMX) :

- « Remplir avec l'assistant » (``#assistant-dictee``) : avancement bloc par bloc et cases
  proposées, chacune « Accepter » ou « Ignorer », plus « Tout accepter ». Se rafraîchit
  toutes les 3 s tant qu'un bloc est en file ou en cours.
- « Textes proposés » (``#assistant-redaction``) : commentaires, conclusion et projet
  thérapeutique, chacun dans une zone de texte modifiable avant acceptation. Ne se
  rafraîchit QUE pendant que sa propre demande est en cours : une correction en cours de
  frappe n'est jamais effacée par l'arrivée des cases.

Présentation propre aux bilans plutôt que la balise ``{% propositions %}`` du socle : les
cases proposées sont des valeurs composées (non corrigeables dans un champ d'une ligne), et
un texte long se corrige mieux dans une grande zone. Les gestes passent par les services
du socle (``accepter``, ``ignorer``) ; une case acceptée met à jour sa rubrique dans la
page (remplacement « hors bande » du fragment de la rubrique).

Les notes ne quittent jamais le poste par ces vues ; aucun texte au journal technique.
"""
from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST

from apps.assistant import services as assistant
from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.socle import edition

from . import ia, services
from . import schema as sch
from .models import Bilan

logger = logging.getLogger("ortho.bilans")

EVENEMENT = "assistant-change"
PATIENCE = ("L'assistant met une à deux minutes par partie du formulaire ; vous pouvez "
            "continuer à remplir le compte rendu à la main pendant ce temps.")


def _bilan(pk: int) -> Bilan:
    return get_object_or_404(Bilan.objects.select_related("deglutition", "acte"), pk=pk)


def _filtre(bilan: Bilan) -> dict:
    return {"objet_type": Bilan._meta.label_lower, "objet_id": bilan.pk}


def disponible(bilan: Bilan) -> bool:
    """L'assistant n'apparaît que sur un brouillon, seulement s'il est allumé et si la
    dictée des notes est proposée (décision D82 : réglage des comptes rendus, désactivé
    par défaut)."""
    from .models import ParametresBilans

    return (bilan.est_brouillon and ParametresBilans.charger().proposer_dictee
            and assistant.actif())


# --- Avancement de la dictée ---------------------------------------------------------------

ETATS = {
    StatutDemande.EN_ATTENTE: ("attente", "en file d'attente"),
    StatutDemande.EN_COURS: ("cours", "en cours…"),
    StatutDemande.ECHEC: ("echec", "échec"),
}


def _derniere(bilan: Bilan, cle: str) -> DemandeIA | None:
    return (DemandeIA.objects.filter(cle=cle, **_filtre(bilan))
            .exclude(statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id").first())


def _propositions(bilan: Bilan, prefixe: str) -> list[Proposition]:
    return list(Proposition.objects.filter(statut=StatutProposition.PROPOSEE,
                                           demande__competence__startswith=prefixe,
                                           **_filtre(bilan))
                .select_related("demande").order_by("id"))


def contexte_dictee(bilan: Bilan, *, message: str = "", erreurs: dict | None = None) -> dict:
    """Une ligne par bloc : état de sa dernière demande et ses cases proposées."""
    bilan = _bilan(bilan.pk)
    schema = bilan.deglutition.schema
    notes = bilan.notes_dictees or ""
    ouvertes = _propositions(bilan, ia.PREFIXE_DICTEE)
    erreurs = erreurs or {}
    for p in ouvertes:
        p.erreurs = erreurs.get(p.pk, [])
    blocs, lance, en_cours = [], False, False
    for code in ia.BLOCS_DICTEE:
        try:
            bloc = ia.bloc_de(schema, code)
        except KeyError:
            continue
        demande = _derniere(bilan, ia.cle_dictee(bilan.pk, code))
        propositions = [p for p in ouvertes if p.demande.competence == ia.code_dictee(code)]
        ligne = {"code": code, "libelle": bloc.libelle, "propositions": propositions,
                 "demande": demande, "relancer": False}
        if demande is not None:
            lance = True
        if demande is None:
            if ia.bloc_concerne(notes, bloc):
                ligne["etat"], ligne["texte"] = "neuf", "pas encore demandé"
            else:
                ligne["etat"], ligne["texte"] = "rien", "rien dans vos notes"
            ligne["relancer"] = bool(notes.strip())
        elif demande.statut in ETATS:
            ligne["etat"], ligne["texte"] = ETATS[demande.statut]
            if demande.statut == StatutDemande.EN_ATTENTE and demande.message_erreur:
                ligne["texte"] = demande.message_erreur  # injoignable : nouvel essai prévu
            if demande.statut == StatutDemande.ECHEC:
                ligne["texte"] = f"échec — {demande.message_erreur or 'réponse illisible'}"
                ligne["relancer"] = True
            en_cours = en_cours or demande.ouverte
        else:  # terminée
            n = len(propositions)
            ligne["etat"] = "prete"
            ligne["texte"] = (f"prêt : {n} case{'s' if n > 1 else ''} à vérifier" if n
                              else "prêt : rien de nouveau")
        blocs.append(ligne)
    return {
        "bilan": bilan,
        "disponible": disponible(bilan),
        "blocs": blocs,
        "lance": lance,
        "en_cours": en_cours,
        "nombre": len(ouvertes),
        "message": message,
        "patience": PATIENCE,
        "a_des_notes": bool(notes.strip()),
    }


def contexte_redaction(bilan: Bilan, *, message: str = "", erreurs: dict | None = None,
                       saisies: dict | None = None) -> dict:
    bilan = _bilan(bilan.pk)
    demande = _derniere(bilan, ia.cle_redaction(bilan.pk))
    propositions = _propositions(bilan, ia.CODE_REDACTION)
    erreurs, saisies = erreurs or {}, saisies or {}
    for p in propositions:
        p.erreurs = erreurs.get(p.pk, [])
        p.texte = saisies.get(p.pk, p.valeur if isinstance(p.valeur, str) else "")
    etat = ""
    if demande is not None and demande.statut in ETATS:
        etat = ETATS[demande.statut][1]
        if demande.statut == StatutDemande.EN_ATTENTE and demande.message_erreur:
            etat = demande.message_erreur
        if demande.statut == StatutDemande.ECHEC:
            etat = f"échec — {demande.message_erreur or 'réponse illisible'}"
    return {
        "bilan": bilan,
        "disponible": disponible(bilan),
        "demande": demande,
        "en_cours": demande is not None and demande.ouverte,
        "etat": etat,
        "propositions": propositions,
        "message": message,
    }


# --- Rendu -----------------------------------------------------------------------------------


def _avec_oob(html: str) -> str:
    """Le fragment est remplacé dans la page à sa place (même identifiant)."""
    return html.replace("<div ", '<div hx-swap-oob="true" ', 1)


def _rubrique_oob(request, bilan: Bilan, code: str) -> str:
    from .views import contexte_rubrique

    bilan = Bilan.objects.select_related("deglutition").get(pk=bilan.pk)
    try:
        rubrique = bilan.deglutition.schema.rubrique(code)
    except KeyError:
        return ""
    if rubrique.stockee:
        contexte = contexte_rubrique(bilan, rubrique, etat="ok")
        contexte["oob"] = True
        html = render_to_string("bilans/_rubrique.html", {"c": contexte}, request=request)
        if code == sch.NATURE_TROUBLE and bilan.deglutition.schema.trouble_exige:
            # Décision D134 : la sévérité suit le trouble accepté (degrés retirés pour une
            # presbyphagie).
            severite = contexte_rubrique(bilan, bilan.deglutition.schema.rubrique(sch.SEVERITE))
            severite["oob"] = True
            html += render_to_string("bilans/_rubrique.html", {"c": severite}, request=request)
        return html
    return ""


def _champ_oob(bilan: Bilan, champ: str) -> str:
    bilan = Bilan.objects.get(pk=bilan.pk)
    return _avec_oob(str(edition.rendre_champ(bilan, champ, etat="ok")))


def rendre_dictee(request, bilan: Bilan, **options) -> str:
    return render_to_string("bilans/_assistant_dictee.html",
                            {"a": contexte_dictee(bilan, **options)}, request=request)


def rendre_redaction(request, bilan: Bilan, **options) -> str:
    return render_to_string("bilans/_assistant_redaction.html",
                            {"a": contexte_redaction(bilan, **options)}, request=request)


def _reponse(html: str, *, status: int = 200, evenement: bool = False) -> HttpResponse:
    """Fragment rendu. Pas d'événement « assistant-change » par défaut : les deux zones de
    l'assistant se remplacent elles-mêmes (l'événement ferait recharger la zone des cases
    une seconde fois)."""
    reponse = HttpResponse(html, status=status)
    if evenement and status == 200:
        reponse["HX-Trigger-After-Swap"] = EVENEMENT
    return reponse


# --- Vues --------------------------------------------------------------------------------------


@require_GET
def dictee(request, pk):
    """Fragment de suivi (rafraîchi toutes les 3 s tant qu'un bloc est en cours)."""
    return HttpResponse(rendre_dictee(request, _bilan(pk)))


@require_GET
def redaction(request, pk):
    return HttpResponse(rendre_redaction(request, _bilan(pk)))


def _enregistrer_notes(request, bilan: Bilan) -> None:
    """Les notes de la zone de texte partent avec le bouton : pas de course entre la
    sauvegarde à la perte de focus et la mise en file."""
    if "notes_dictees" in request.POST:
        services.enregistrer_texte(bilan, "notes_dictees", request.POST["notes_dictees"],
                                   request.user)


@require_POST
def remplir(request, pk):
    """« Remplir le compte rendu avec l'assistant » : une demande par bloc concerné par
    les notes (``bloc=`` : ce bloc seul, même si les notes n'en disent rien)."""
    bilan = _bilan(pk)
    if not disponible(bilan):
        return _reponse(rendre_dictee(request, bilan), status=409, evenement=False)
    seul = request.POST.get("bloc") or None
    if seul is not None and seul not in ia.BLOCS_DICTEE:
        raise Http404("Partie du formulaire inconnue.")
    try:
        _enregistrer_notes(request, bilan)
        resultat = ia.demander_dictee(bilan, request.user, bloc=seul)
    except services.ErreurBilan as erreur:
        return _reponse(rendre_dictee(request, bilan, message=str(erreur)), status=422,
                        evenement=False)
    if resultat is None:
        return _reponse(rendre_dictee(request, bilan, message="L'assistant est éteint."),
                        status=409, evenement=False)
    demandes, ecartes = resultat
    message = ""
    if not demandes:
        message = ("Vos notes ne parlent d'aucune partie du formulaire : complétez-les, "
                   "ou touchez « Demander quand même » sur la partie voulue.")
    logger.info("bilans assistant remplir bilan=%s demandes=%d ecartes=%d", bilan.pk,
                len(demandes), len(ecartes))
    return _reponse(rendre_dictee(request, bilan, message=message))


@require_POST
def textes(request, pk):
    """« Proposer les textes » (commentaires, conclusion, projet thérapeutique)."""
    bilan = _bilan(pk)
    if not disponible(bilan):
        return _reponse(rendre_redaction(request, bilan), status=409, evenement=False)
    try:
        _enregistrer_notes(request, bilan)
        demande = ia.demander_redaction(bilan, request.user)
    except services.ErreurBilan as erreur:
        return _reponse(rendre_redaction(request, bilan, message=str(erreur)), status=422,
                        evenement=False)
    if demande is None:
        return _reponse(rendre_redaction(request, bilan, message="L'assistant est éteint."),
                        status=409, evenement=False)
    logger.info("bilans assistant textes bilan=%s demande=%s", bilan.pk, demande.pk)
    return _reponse(rendre_redaction(request, bilan), evenement=False)


def _proposition(bilan: Bilan, proposition_pk: int) -> Proposition:
    proposition = get_object_or_404(Proposition.objects.select_related("demande"),
                                    pk=proposition_pk, **_filtre(bilan))
    code = proposition.demande.competence
    if not (code.startswith(ia.PREFIXE_DICTEE) or code == ia.CODE_REDACTION):
        raise Http404("Proposition étrangère au compte rendu.")
    return proposition


def _est_redaction(proposition: Proposition) -> bool:
    return proposition.demande.competence == ia.CODE_REDACTION


def _apres_acceptation(request, bilan: Bilan, proposition: Proposition) -> str:
    if _est_redaction(proposition):
        champ = proposition.champ
        if champ in ia.RUBRIQUES_REDACTION:
            return _rubrique_oob(request, bilan, champ)
        return _champ_oob(bilan, champ)
    return _rubrique_oob(request, bilan, proposition.champ)


@require_POST
def accepter(request, pk, proposition_pk):
    """Accepte une proposition ; pour un texte, la valeur envoyée (éventuellement
    corrigée) est celle retenue."""
    bilan = _bilan(pk)
    proposition = _proposition(bilan, proposition_pk)
    redaction_ = _est_redaction(proposition)
    rendre = rendre_redaction if redaction_ else rendre_dictee
    valeur = None
    if redaction_:
        valeur = request.POST.get("valeur", "")
    try:
        if redaction_ and not valeur.strip():
            raise ValidationError("Texte vide : utilisez plutôt « Ignorer ».")
        assistant.accepter(proposition, request.user, valeur)
    except ValidationError as erreur:
        options = {"erreurs": {proposition.pk: list(erreur.messages)}}
        if redaction_:
            options["saisies"] = {proposition.pk: valeur}
        return _reponse(rendre(request, bilan, **options), status=422, evenement=False)
    html = rendre(request, bilan) + _apres_acceptation(request, bilan, proposition)
    return _reponse(html)


@require_POST
def ignorer(request, pk, proposition_pk):
    bilan = _bilan(pk)
    proposition = _proposition(bilan, proposition_pk)
    rendre = rendre_redaction if _est_redaction(proposition) else rendre_dictee
    try:
        assistant.ignorer(proposition, request.user)
    except ValidationError as erreur:
        return _reponse(rendre(request, bilan, message=" ".join(erreur.messages)),
                        status=422, evenement=False)
    return _reponse(rendre(request, bilan))


@require_POST
def tout_accepter(request, pk):
    """Accepte toutes les CASES proposées (les textes se relisent un par un).

    # DÉCISION PROVISOIRE : « Tout accepter » ne touche pas aux textes proposés
    # (commentaires, conclusion, projet), qui partent tels quels chez le médecin.
    """
    bilan = _bilan(pk)
    erreurs: dict = {}
    acceptees = []
    for proposition in _propositions(bilan, ia.PREFIXE_DICTEE):
        try:
            acceptees.append(assistant.accepter(proposition, request.user))
        except ValidationError as erreur:
            erreurs[proposition.pk] = list(erreur.messages)
    message = ("Certaines cases n'ont pas pu être enregistrées : voyez les messages "
               "ci-dessous." if erreurs else "")
    html = rendre_dictee(request, bilan, message=message, erreurs=erreurs)
    champs = list(dict.fromkeys(p.champ for p in acceptees))
    if sch.NATURE_TROUBLE in champs and Bilan.objects.select_related("deglutition").get(
            pk=bilan.pk).deglutition.schema.trouble_exige:
        champs = [c for c in champs if c != sch.SEVERITE]  # rendue avec le trouble (D134)
    html += "".join(_rubrique_oob(request, bilan, champ) for champ in champs)
    return _reponse(html)
