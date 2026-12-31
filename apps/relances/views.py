"""Écrans du lot 4 « Relances » et revue hebdomadaire (brief §1, §3, §6.6 « Revue
hebdomadaire », §6.7, §7 « Calendrier de relance », « Règles de relance », §12 lot 4).

- Revue hebdomadaire (``revue``) : les cinq étapes dans l'ordre, chacune avec son état et
  ses compteurs ; la première étape non faite est mise en avant. Les étapes 1 à 3 postent
  vers les vues de ``apps.paiements`` ; l'étape 4 (relances) reste verrouillée tant que le
  relevé de la semaine n'est pas importé (règle 1 : un virement de la semaine annule la
  relance), sauf « Continuer sans relevé » confirmé.
- Relances 1 à 3 : destinataires cochés (payeur ou représentant légal par défaut) et
  canaux choisis → « Préparer » (rien ne part) → aperçu de chaque message → « Valider le
  lot » avec une case de confirmation (``services.valider_lot``).
- Mise en demeure : hors lot, aperçu de la lettre (refaite à la date du jour, D46), case
  de confirmation dédiée (``valider_mise_en_demeure(confirmation=True)``), avis de
  réception rattaché.
- Rien ne part un jour sans envoi (D41) : la revue affiche la prochaine date possible.
- Payeur sans e-mail (D44) : saisir ses coordonnées, ou cocher exprès un courrier payant.
- Après un décès (décision du 14/11/2026) : déclaration de créance à la succession,
  une par patient, préparée depuis la revue, relue puis envoyée avec sa propre case de
  confirmation (e-mail et courrier au-dessus du montant minimal ; dessous, courrier
  seulement coché exprès).
- « Arrêter les relances de cette facture » / « Reprendre les relances » (D43) ;
  contestation, décès (notaire, D45) ; export du dossier (zip).
- Tâches d'appel ; paramètres des relances (chaque réglage expliqué avec un exemple).

Toute la logique vient de ``services``, ``revue`` et ``dossier`` : ces vues ne calculent
rien de métier. Aucune vue de suppression. Aucune donnée clinique affichée. Journaux
techniques : identifiants seulement.
"""
from __future__ import annotations

import hashlib
import logging
import mimetypes
import re
import tempfile
from pathlib import Path

from django.apps import apps as registre_apps
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.utils.module_loading import import_string
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.documents import envois as service_envois
from apps.documents.models import Document
from apps.documents.pdf import ErreurPDF
from apps.documents.stockage import DocumentAltere, ouvrir
from apps.facturation.forms import ConfirmationForm
from apps.facturation.models import Facture, StatutFacture
from apps.paiements import cheques, rapprochement
from apps.paiements import views as ecrans_paiements
from apps.paiements.forms import ImportReleveForm, NoteLigneForm, RemiseForm
from apps.paiements.models import LigneReleve, ReleveBancaire, StatutLigne
from apps.paiements.soldes import solde_facture
from apps.referentiels import telephones as numeros_telephone
from apps.referentiels.models import Contact
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from connecteurs.base import ConnecteurReelIndisponible
from regles.relances import Canal, CodeEtape

from . import revue, services
from .dossier import exporter_dossier
from .forms import (
    LIBELLE_ARRET,
    LIBELLE_COURRIER_DECLARATION,
    LIBELLE_DECISION,
    LIBELLE_DECLARATION,
    LIBELLE_FORCAGE,
    LIBELLE_LOT,
    LIBELLE_MISE_EN_DEMEURE,
    ArretForm,
    AvisReceptionForm,
    DecisionForm,
    MotifForm,
    NoteAppelForm,
)
from .models import (
    NOMS_JOURS,
    DeclarationCreance,
    ParametresRelances,
    Relance,
    StatutRelance,
    SuiviRecouvrement,
)

logger = logging.getLogger("ortho.relances")

CLE_FORCAGE = "relances_revue_forcee"
ERREURS_PDF = (ErreurPDF, services.PDFInvalide, OSError)
ERREURS_SERVICE = (services.ErreurRelance, service_envois.ErreurEnvoi, ConnecteurReelIndisponible,
                   ValidationError, ValueError)
_CLE_TACHE_SUIVI = re.compile(r"^relance:(\d+):(decision|abandon|deces|contestation)$")
MOTIFS_TACHES = {"decision": "decision_a_prendre", "abandon": "abandon_a_proposer",
                 "deces": "suspendue_deces", "contestation": "contestation"}
MED = CodeEtape.MISE_EN_DEMEURE.value


def generateur_pdf():
    """Générateur des courriers de relance et des mises en demeure produits depuis les écrans.

    # DÉCISION PROVISOIRE : comme la facturation, les services n'offrent qu'un argument
    # ``generer_pdf`` ; le réglage ``RELANCES_GENERATEUR_PDF`` (appelable ou chemin pointé),
    # à défaut ``FACTURATION_GENERATEUR_PDF``, permet de l'injecter (tests, démonstration).
    # Sinon None : les services prennent Edge sans interface.
    """
    for nom in ("RELANCES_GENERATEUR_PDF", "FACTURATION_GENERATEUR_PDF"):
        valeur = getattr(settings, nom, None)
        if isinstance(valeur, str):
            return import_string(valeur)
        if valeur is not None:
            return valeur
    return None


def url_revue(etape: int, ancre: str = "") -> str:
    url = f"{reverse('relances:revue')}?etape={etape}"
    return url + (f"#{ancre}" if ancre else "")


def _url_ou_vide(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _texte_erreur(erreur: Exception) -> str:
    if isinstance(erreur, ERREURS_PDF):
        return (f"le courrier PDF n'a pas pu être produit ({erreur}) ; vérifiez le navigateur "
                "Edge du poste, puis réessayez")
    if isinstance(erreur, ConnecteurReelIndisponible):
        return "le service d'envoi réel n'est pas configuré : rien n'est parti"
    if isinstance(erreur, ValidationError):
        return " ".join(erreur.messages)
    return str(erreur).rstrip(".")  # les écrans ajoutent leur propre ponctuation


def _signalements_lisibles(signalements) -> list[str]:
    from .templatetags.relances_ecrans import libelle_canal, libelle_signalement

    ids = {int(s["contact"]) for s in signalements if str(s.get("contact") or "").isdigit()}
    noms = {str(c.pk): str(c) for c in Contact.objects.filter(pk__in=ids)}
    noms[services.ETABLISSEMENT] = "établissement"
    textes = []
    for s in signalements:
        qui = noms.get(str(s.get("contact") or ""), "destinataire")
        canal = f" ({libelle_canal(s['canal'])})" if s.get("canal") else ""
        textes.append(f"{qui}{canal} : {libelle_signalement(s.get('motif', ''))}")
    return textes


# --- Revue hebdomadaire ----------------------------------------------------------------------


def _forcee(request, aujourd_hui) -> bool:
    return request.session.get(CLE_FORCAGE) == revue.cle_semaine(aujourd_hui)


def _etat(request):
    """État de la revue ; tient à jour (idempotent) les envois partis, les tâches de
    décision et la tâche de la semaine, comme les autres écrans le font à l'ouverture."""
    aujourd_hui = horloge.aujourdhui()
    forcer = _forcee(request, aujourd_hui)
    services.synchroniser_envois()
    services.ouvrir_taches_coordonnees(aujourd_hui)
    etat = revue.etat_revue(aujourd_hui, forcer=forcer)
    if any(d.motif in ("fin_procedure", "suspendue_deces", "abandon_a_proposer")
           for d in etat.decisions):
        services.ouvrir_taches_decision(aujourd_hui, request.user)
    tache = revue.ouvrir_tache_revue(aujourd_hui, request.user)
    return revue.etat_revue(aujourd_hui, forcer=forcer), tache


def _etape_demandee(request, etat) -> int:
    valeur = request.GET.get("etape", "")
    if valeur.isdigit() and 1 <= int(valeur) <= 5:
        return int(valeur)
    return next((e.numero for e in etat.etapes if not e.faite), 1)


def _contexte_etape_1(etat) -> dict:
    lundi = etat.debut_semaine
    return {
        "form_import": ImportReleveForm(),
        "releves_semaine": [r for r in ReleveBancaire.objects.all()[:10]
                            if timezone.localdate(r.importe_le) >= lundi],
        "dernier_releve": ReleveBancaire.objects.first(),
    }


def _contexte_etape_2() -> dict:
    en_attente = rapprochement.propositions_en_attente()
    avec = [{"ligne": l, "propositions": p} for l, p in en_attente.items() if p]
    sans = [l for l, p in en_attente.items() if not p]
    classees = list(LigneReleve.objects.filter(statut=StatutLigne.A_EXPLIQUER))
    return {
        "avec_proposition": avec,
        "file_a_expliquer": sorted(sans + classees, key=lambda l: (l.date, l.pk)),
        "ignorees": LigneReleve.objects.filter(statut=StatutLigne.IGNOREE, montant__gt=0)
        .order_by("-date", "-pk")[:30],
        "form_note": NoteLigneForm(),
    }


def _contexte_etape_3() -> dict:
    return {
        "cheques_hors_remise": list(cheques.cheques_hors_remise().select_related("payeur")
                                    .prefetch_related("allocations__creance__patient",
                                                      "allocations__creance__facture")),
        "remises": ecrans_paiements.remises_et_candidates(),
        "form_remise": RemiseForm(initial={"date": horloge.aujourdhui()}),
    }


def _options_destinataires(due) -> list[dict]:
    resultat = []
    for d in due.destinataires:
        canaux = [(c, True) for c in d.canaux_possibles] + [(c, False) for c in d.autres_canaux]
        resultat.append({"d": d, "canaux": canaux})
    return resultat


def _relance_affichable(relance: Relance) -> dict:
    return {
        "relance": relance,
        "apercu": services.apercu(relance),
        "destinataires": list(relance.destinataires.all()),
        "signalements": _signalements_lisibles(relance.signalements or []),
    }


def _decisions(etat) -> list[dict]:
    """Factures qui appellent une décision : celles de la règle, et celles dont une tâche de
    suivi (décision, abandon, décès, contestation) reste ouverte."""
    par_facture: dict[int, dict] = {}
    for d in etat.decisions:
        entree = par_facture.setdefault(d.facture.pk, {"facture": d.facture, "motifs": [],
                                                       "montant": d.montant})
        entree["motifs"].append(d.motif)
    for tache in Tache.objects.filter(cle__startswith="relance:", statut=Tache.Statut.A_FAIRE):
        trouve = _CLE_TACHE_SUIVI.match(tache.cle or "")
        if not trouve:
            continue
        pk, genre = int(trouve.group(1)), trouve.group(2)
        entree = par_facture.get(pk)
        if entree is None:
            facture = Facture.objects.filter(pk=pk).select_related("patient").first()
            if facture is None:
                continue
            entree = par_facture[pk] = {"facture": facture, "motifs": [],
                                        "montant": solde_facture(facture)}
        motif = MOTIFS_TACHES[genre]
        if motif not in entree["motifs"]:
            entree["motifs"].append(motif)
    resultat = []
    for entree in par_facture.values():
        facture = entree["facture"]
        suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()
        entree.update(
            suivi=suivi,
            contestee=bool(suivi and suivi.contestee),
            decidable=(facture.statut == StatutFacture.ENVOYEE and not (suivi and suivi.decision_finale)
                       and solde_facture(facture) > 0),
            fin_procedure=bool({"fin_procedure", "decision_a_prendre"} & set(entree["motifs"])),
            url_facture=_url_ou_vide("facturation:facture", facture.pk),
            url_patient=(_url_ou_vide("referentiels:patient", facture.patient_id) + "#contacts")
            if "suspendue_deces" in entree["motifs"] and facture.patient_id else "",
        )
        resultat.append(entree)
    return sorted(resultat, key=lambda e: (e["facture"].envoyee_le or e["facture"].cree_le,
                                           e["facture"].pk))


def _contexte_etape_4(etat, *, coches=None) -> dict:
    deverrouillee = etat.releve_importe or etat.force
    envoi_possible, prochain = services.jour_d_envoi(etat.aujourd_hui)
    contexte = {
        "deverrouillee": deverrouillee,
        "jour_sans_envoi": not envoi_possible,
        "prochain_envoi": prochain,
        "prochain_envoi_jour": NOMS_JOURS[prochain.weekday()],
        "message_jour_sans_envoi": "" if envoi_possible else
        services.message_jour_sans_envoi(etat.aujourd_hui, prochain),
        "url_retour_revue": url_revue(4, "a-preparer"),
    }
    if not deverrouillee:
        return contexte
    dues = etat.relances_proposables
    preparees, en_attente = [], []
    for relance in (Relance.objects.filter(statut=StatutRelance.A_CONFIRMER).exclude(etape=MED)
                    .select_related("facture__patient").order_by("facture__envoyee_le", "pk")):
        (en_attente if relance.validee_le else preparees).append(_relance_affichable(relance))
    contexte.update(
        a_preparer=[{"due": d, "jeton": f"{d.facture.pk}:{d.code}",
                     "destinataires": _options_destinataires(d)}
                    for d in dues if not d.mise_en_demeure and d.relance_en_cours is None],
        med_a_preparer=[{"due": d, "destinataires": d.destinataires}
                        for d in dues if d.mise_en_demeure and d.relance_en_cours is None],
        declarations=list(etat.declarations),
        courriers_declaration=list(etat.courriers_declaration),
        delai_courrier_declaration=ParametresRelances.charger().delai_courrier_declaration_jours,
        preparees=preparees,
        en_attente_reseau=en_attente,
        coches=None if coches is None else {str(c) for c in coches},
        med_preparees=list(Relance.objects.filter(statut=StatutRelance.A_CONFIRMER, etape=MED)
                           .select_related("facture__patient")),
        med_envoyees=list(Relance.objects.filter(statut=StatutRelance.ENVOYEE, etape=MED,
                                                 facture__statut=StatutFacture.ENVOYEE)
                          .select_related("facture__patient", "avis_reception")
                          .order_by("-envoyee_le")[:20]),
        decisions=_decisions(etat),
        form_lot=ConfirmationForm(libelle=LIBELLE_LOT),
    )
    return contexte


def _telephones(*valeurs) -> list[str]:
    """Numéros dans l'ordre, sans doublon (deux écritures du même numéro comptent pour un)."""
    from apps.referentiels.normalisation import telephone_comparable

    resultat, vus = [], set()
    for valeur in valeurs:
        cle = telephone_comparable(valeur) if valeur else ""
        if cle and cle not in vus:
            vus.add(cle)
            resultat.append(valeur)
    return resultat


def appels_ouverts() -> list[dict]:
    """Tâches d'appel ouvertes, avec le numéro, le contact, le motif et les patients."""
    DemandeMedecin = registre_apps.get_model("ordonnances", "DemandeMedecin")
    resultat = []
    for tache in Tache.objects.filter(type=Tache.Type.APPEL, statut=Tache.Statut.A_FAIRE):
        champs = tache.champs_saisis or {}
        info = {"tache": tache, "contact": None, "telephones": [], "patients": [],
                "lien": tache.url_cible, "lien_libelle": "Ouvrir", "note": champs.get("note", "")}
        if tache.objet_type == Facture._meta.label_lower:
            facture = Facture.objects.filter(pk=tache.objet_id).select_related("patient").first()
            identifiant = str(champs.get("contact") or "")
            contact = Contact.objects.filter(pk=int(identifiant)).first() \
                if identifiant.isdigit() else None
            info["contact"] = contact
            # Numéro de la tâche d'abord, puis tous ceux de la fiche (D124).
            info["telephones"] = _telephones(
                champs.get("telephone"), *(champs.get("telephones") or []),
                *(numeros_telephone.textes(contact) if contact else []))
            if facture is not None:
                if facture.est_etablissement:
                    # Facture d'établissement : on appelle l'établissement (numéros du lieu).
                    info["contact"] = facture.nom_affiche
                    if facture.lieu_id:
                        info["telephones"] = _telephones(
                            *info["telephones"], *numeros_telephone.textes(facture.lieu))
                elif facture.patient_id:
                    info["patients"] = [facture.patient.reference]
                info["lien"] = _url_ou_vide("facturation:facture", facture.pk)
                info["lien_libelle"] = f"Facture {facture.numero}"
        elif tache.objet_type == DemandeMedecin._meta.label_lower:
            demande = DemandeMedecin.objects.filter(pk=tache.objet_id).select_related(
                "medecin").first()
            if demande is not None:
                medecin = demande.medecin
                info["contact"] = medecin
                # Secrétariat, fixe, portable, puis les « Autres numéros » (D124).
                info["telephones"] = _telephones(*numeros_telephone.textes(medecin))
                info["patients"] = list(dict.fromkeys(
                    p.patient.reference for p in demande.points.filter(actif=True)
                    .select_related("patient")))
                info["lien"] = _url_ou_vide("ordonnances:demande", demande.pk)
                info["lien_libelle"] = "Fiche d'appel (e-mail, Apicrypt, ADELI)"
        else:
            info["telephones"] = _telephones(champs.get("telephone"),
                                             *(champs.get("telephones") or []))
        resultat.append(info)
    return resultat


def _rendre_revue(request, *, etape: int | None = None, status: int = 200, **extra):
    etat, tache = _etat(request)
    courante = etape or _etape_demandee(request, etat)
    suivante = next((e.numero for e in etat.etapes if not e.faite), None)
    contexte = {
        "etat": etat,
        "tache": tache,
        "courante": courante,
        "suivante": suivante,
        "rapport": ecrans_paiements.rapport_import(request),
        "onglet": "revue",
    }
    if courante == 1:
        contexte.update(_contexte_etape_1(etat))
    elif courante == 2:
        contexte.update(_contexte_etape_2())
    elif courante == 3:
        contexte.update(_contexte_etape_3())
    elif courante == 4:
        contexte.update(_contexte_etape_4(etat, coches=extra.pop("coches", None)))
    else:
        contexte["appels"] = appels_ouverts()
        contexte["form_note_appel"] = NoteAppelForm()
    contexte.update(extra)
    return render(request, "relances/revue.html", contexte, status=status)


@require_GET
def revue_hebdomadaire(request):
    return _rendre_revue(request)


@require_http_methods(["GET", "POST"])
def forcer(request):
    """« Continuer sans relevé » : choix explicite, confirmé, valable pour la semaine."""
    form = ConfirmationForm(request.POST or None, libelle=LIBELLE_FORCAGE)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            aujourd_hui = horloge.aujourdhui()
            request.session[CLE_FORCAGE] = revue.cle_semaine(aujourd_hui)
            tracer("revue_sans_releve", None, utilisateur=request.user,
                   semaine=revue.cle_semaine(aujourd_hui))
            messages.warning(request, "Relances proposées sans relevé de la semaine : "
                                      "vérifiez qu'aucun paiement récent n'est attendu.")
            return redirect(url_revue(4))
        status = 422
    return render(request, "relances/forcer.html", {"form": form, "onglet": "revue"},
                  status=status)


# --- Relances 1 à 3 : préparation, validation par lot -----------------------------------------


def _etat_deverrouille(request):
    aujourd_hui = horloge.aujourdhui()
    etat = revue.etat_revue(aujourd_hui, forcer=_forcee(request, aujourd_hui))
    return etat, (etat.releve_importe or etat.force)


MESSAGE_VERROU = ("Les relances se proposent après l'import du relevé de la semaine : un "
                  "virement de la semaine annule la relance. Importez le relevé, ou choisissez "
                  "« Continuer sans relevé ».")


@require_POST
def preparer(request):
    """Prépare les relances cochées, destinataires et canaux choisis : rien ne part."""
    etat, deverrouillee = _etat_deverrouille(request)
    if not deverrouillee:
        messages.error(request, MESSAGE_VERROU)
        return redirect(url_revue(4))
    dues = {f"{d.facture.pk}:{d.code}": d for d in etat.relances_proposables
            if not d.mise_en_demeure}
    choisies = request.POST.getlist("relances_a_preparer")
    if not choisies:
        messages.error(request, "Cochez au moins une relance à préparer.")
        return redirect(url_revue(4, "a-preparer"))
    preparees, erreurs = 0, []
    for jeton in choisies:
        due = dues.get(jeton)
        if due is None:
            erreurs.append("Une relance cochée n'est plus due (payée, contestée ou déjà faite) : "
                           "elle a été écartée.")
            continue
        if due.relance_en_cours is not None:
            continue
        facture = due.facture
        # Identifiant d'un contact (texte du nombre) ou ``services.ETABLISSEMENT``.
        permis = {d.identifiant for d in due.destinataires}
        choisis = list(dict.fromkeys(x for x in request.POST.getlist(f"dest_{facture.pk}")
                                     if x in permis))
        if not choisis:
            erreurs.append(f"Facture {facture.numero} : aucun destinataire coché, rien n'a été "
                           "préparé.")
            continue
        canaux = {ident: request.POST.getlist(f"canal_{facture.pk}_{ident}") for ident in choisis}
        destinataires = [ident if ident == services.ETABLISSEMENT else int(ident)
                         for ident in choisis]
        sans_email = [d for d in due.destinataires if d.identifiant in choisis and d.sans_email]
        try:
            services.preparer_relance(facture, due.etape.code, destinataires, canaux=canaux,
                                      utilisateur=request.user, generer_pdf=generateur_pdf())
        except services.AucunEnvoiPossible as erreur:
            if sans_email:
                # D44 : jamais de courrier choisi d'office.
                erreurs.append(
                    f"Facture {facture.numero} : rien n'a été préparé, "
                    f"{sans_email[0].libelle} n'a pas d'adresse e-mail. Saisissez son e-mail "
                    "ou son numéro de portable sur sa fiche, ou cochez « Envoyer "
                    "exceptionnellement par courrier (payant) ».")
            else:
                detail = "; ".join(_signalements_lisibles(erreur.signalements))
                erreurs.append(f"Facture {facture.numero} : aucun envoi possible ({detail}). "
                               "Complétez les coordonnées ou cochez un autre moyen.")
        except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
            logger.info("preparation refusee facture=%s motif=%s", facture.pk,
                        type(erreur).__name__)
            erreurs.append(f"Facture {facture.numero} : {_texte_erreur(erreur)}.")
        else:
            preparees += 1
    for texte in erreurs:
        messages.error(request, texte)
    if preparees:
        messages.success(request, f"{preparees} relance(s) préparée(s) : rien n'est parti. "
                                  "Vérifiez chaque message ci-dessous, puis validez le lot.")
    return redirect(url_revue(4, "a-valider"))


@require_POST
def valider_lot(request):
    """« Valider le lot » : seule action qui fait partir les relances 1 à 3 cochées."""
    _, deverrouillee = _etat_deverrouille(request)
    if not deverrouillee:
        messages.error(request, MESSAGE_VERROU)
        return redirect(url_revue(4))
    ids = [i for i in request.POST.getlist("relances") if i.isdigit()]
    form = ConfirmationForm(request.POST, libelle=LIBELLE_LOT)
    if not ids:
        messages.error(request, "Cochez au moins une relance à envoyer : rien n'est parti.")
        return redirect(url_revue(4, "a-valider"))
    if not form.is_valid():
        return _rendre_revue(request, etape=4, status=422, coches=ids, form_lot=form,
                             erreur_lot="Cochez la case de confirmation : rien n'est parti.")
    relances = list(Relance.objects.filter(pk__in=ids))
    try:
        rapport = services.valider_lot(relances, request.user)
    except services.MiseEnDemeureHorsLot as erreur:
        messages.error(request, f"{erreur} Rien n'est parti.")
        return redirect(url_revue(4, "a-valider"))
    except ERREURS_SERVICE as erreur:
        logger.info("lot refuse motif=%s", type(erreur).__name__)
        messages.error(request, f"Lot non envoyé : {_texte_erreur(erreur)}.")
        return redirect(url_revue(4, "a-valider"))
    simule = any(e.simule for r in relances for e in r.envois.all())
    if rapport.envoyees:
        suffixe = " (simulation : rien n'a quitté le poste)" if simule else ""
        messages.success(request, f"{len(rapport.envoyees)} relance(s) envoyée(s){suffixe}.")
    if rapport.en_attente:
        messages.info(request, f"{len(rapport.en_attente)} relance(s) validée(s), en attente du "
                               "réseau : elles partiront au retour de la connexion.")
    if rapport.ecartees:
        messages.warning(request, f"{len(rapport.ecartees)} relance(s) écartée(s), devenue(s) "
                                  "sans objet (paiement, contestation, solde modifié) : rien "
                                  "n'est parti pour elles.")
    if rapport.envois.echecs:
        messages.error(request, f"{len(rapport.envois.echecs)} envoi(s) en échec : voir le "
                                "détail de chaque relance.")
    return redirect(url_revue(4))


@require_POST
def annuler(request, pk):
    relance = get_object_or_404(Relance, pk=pk)
    try:
        services.annuler_relance(relance, request.user)
    except ERREURS_SERVICE as erreur:
        messages.error(request, _texte_erreur(erreur))
    else:
        messages.success(request, "Relance annulée : rien n'est parti ; l'étape peut être "
                                  "préparée de nouveau.")
    if relance.est_mise_en_demeure:
        return redirect(url_revue(4, "mises-en-demeure"))
    return redirect(url_revue(4, "a-valider"))


# --- Mise en demeure -------------------------------------------------------------------------


@require_POST
def preparer_mise_en_demeure(request, pk):
    facture = get_object_or_404(Facture, pk=pk)
    etat, deverrouillee = _etat_deverrouille(request)
    if not deverrouillee:
        messages.error(request, MESSAGE_VERROU)
        return redirect(url_revue(4))
    due = next((d for d in etat.relances_proposables
                if d.facture.pk == facture.pk and d.mise_en_demeure), None)
    if due is None:
        messages.error(request, "La mise en demeure de cette facture n'est pas due.")
        return redirect(url_revue(4, "mises-en-demeure"))
    # Contact (payeur, représentant légal) ou ``services.ETABLISSEMENT``.
    permis = {d.identifiant: (d.contact if d.contact is not None else services.ETABLISSEMENT)
              for d in due.destinataires}
    contact = permis.get(request.POST.get("destinataire", ""))
    if contact is None:
        messages.error(request, "Choisissez le destinataire de la mise en demeure (payeur ou "
                                "représentant légal).")
        return redirect(url_revue(4, "mises-en-demeure"))
    try:
        relance = services.preparer_mise_en_demeure(facture, contact, request.user,
                                                    generer_pdf=generateur_pdf())
    except services.AucunEnvoiPossible as erreur:
        detail = "; ".join(_signalements_lisibles(erreur.signalements))
        messages.error(request, f"Mise en demeure impossible : {detail}. Une lettre "
                                "recommandée exige l'adresse postale du destinataire.")
        return redirect(url_revue(4, "mises-en-demeure"))
    except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
        logger.info("mise en demeure refusee facture=%s motif=%s", facture.pk,
                    type(erreur).__name__)
        messages.error(request, f"Mise en demeure non préparée : {_texte_erreur(erreur)}.")
        return redirect(url_revue(4, "mises-en-demeure"))
    messages.info(request, "Mise en demeure préparée : rien n'est parti. Relisez la lettre, "
                           "puis confirmez l'envoi.")
    return redirect("relances:mise_en_demeure", pk=relance.pk)


def _mise_en_demeure(pk) -> Relance:
    return get_object_or_404(Relance.objects.select_related("facture__patient", "document",
                                                             "avis_reception"),
                             pk=pk, etape=MED)


def _rendre_mise_en_demeure(request, relance, *, form=None, form_avis=None, erreur="",
                            status=200):
    envoi_possible, prochain = services.jour_d_envoi()
    return render(request, "relances/mise_en_demeure.html", {
        "jour_sans_envoi": not envoi_possible,
        "message_jour_sans_envoi": "" if envoi_possible else
        services.message_jour_sans_envoi(horloge.aujourdhui(), prochain),
        "prochain_envoi": prochain,
        "relance": relance,
        "r": _relance_affichable(relance),
        "facture": relance.facture,
        "form": form or ConfirmationForm(libelle=LIBELLE_MISE_EN_DEMEURE),
        "form_avis": form_avis or AvisReceptionForm(),
        "a_confirmer": relance.statut == StatutRelance.A_CONFIRMER and not relance.validee_le,
        "lettre_du_jour": relance.date_lettre == horloge.aujourdhui(),
        "erreur": erreur,
        "onglet": "revue",
    }, status=status)


@require_GET
def mise_en_demeure(request, pk):
    """Aperçu de la mise en demeure. Décision D46 : une lettre préparée un autre jour est
    refaite à la date du jour avant d'être montrée (rien ne part)."""
    relance = _mise_en_demeure(pk)
    erreur = ""
    if (relance.statut == StatutRelance.A_CONFIRMER and not relance.validee_le
            and relance.date_lettre != horloge.aujourdhui() and services.jour_d_envoi()[0]):
        try:
            relance = services.redater_mise_en_demeure(relance, request.user,
                                                       generer_pdf=generateur_pdf())
        except (*ERREURS_SERVICE, *ERREURS_PDF) as exc:
            logger.info("mise en demeure non redatee relance=%s motif=%s", relance.pk,
                        type(exc).__name__)
            erreur = f"La lettre n'a pas pu être refaite à la date du jour : {_texte_erreur(exc)}."
        relance = _mise_en_demeure(pk)
    return _rendre_mise_en_demeure(request, relance, erreur=erreur)


@require_POST
def valider_mise_en_demeure(request, pk):
    """Validation explicite d'une mise en demeure, hors lot : la case dédiée est exigée."""
    relance = _mise_en_demeure(pk)
    form = ConfirmationForm(request.POST, libelle=LIBELLE_MISE_EN_DEMEURE)
    if not form.is_valid():
        return _rendre_mise_en_demeure(request, relance, form=form, status=422,
                                       erreur="Cochez la case de confirmation : rien n'est parti.")
    try:
        relance = services.valider_mise_en_demeure(relance, request.user, confirmation=True,
                                                   generer_pdf=generateur_pdf())
    except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
        logger.info("mise en demeure non validee relance=%s motif=%s", relance.pk,
                    type(erreur).__name__)
        return _rendre_mise_en_demeure(request, _mise_en_demeure(pk), status=409,
                                       erreur=f"Mise en demeure non envoyée : {_texte_erreur(erreur)}.")
    if relance.statut == StatutRelance.ENVOYEE:
        simule = any(e.simule for e in relance.envois.all())
        suffixe = " (simulation : rien n'a quitté le poste)" if simule else ""
        messages.success(request, f"Mise en demeure datée du {relance.date_lettre:%d/%m/%Y} "
                                  f"envoyée en recommandé{suffixe}. Numéro de suivi : "
                                  f"{relance.numero_suivi or 'à venir'}.")
    else:
        messages.info(request, "Mise en demeure validée : elle partira au retour du réseau.")
    return redirect("relances:mise_en_demeure", pk=relance.pk)


@require_POST
def avis_reception(request, pk):
    relance = _mise_en_demeure(pk)
    form = AvisReceptionForm(request.POST, request.FILES)
    if not form.is_valid():
        return _rendre_mise_en_demeure(request, relance, form_avis=form, status=422)
    fichier = form.cleaned_data["fichier"]
    try:
        services.enregistrer_avis_reception(relance, fichier.read(),
                                            fichier.name or "Avis de reception.pdf", request.user)
    except ERREURS_SERVICE as erreur:
        return _rendre_mise_en_demeure(request, relance, status=409,
                                       erreur=_texte_erreur(erreur))
    messages.success(request, "Avis de réception rattaché au dossier.")
    return redirect("relances:mise_en_demeure", pk=relance.pk)


@require_GET
def document(request, pk, document_pk):
    """Sert un document d'une relance (lettre, courrier, facture jointe, avis de réception)
    après contrôle de son empreinte ; rien d'autre."""
    relance = get_object_or_404(Relance, pk=pk)
    permis = {relance.document_id, relance.avis_reception_id}
    for envoi in relance.envois.all():
        permis.update(envoi.pieces.values_list("pk", flat=True))
    if document_pk not in permis:
        raise Http404("Ce document n'appartient pas à cette relance.")
    return _servir_document(request, relance, document_pk)


def _servir_document(request, objet, document_pk):
    piece = get_object_or_404(Document, pk=document_pk)
    relance = objet
    try:
        contenu = ouvrir(piece).read_bytes()
        if hashlib.sha256(contenu).hexdigest() != piece.empreinte:
            raise DocumentAltere("Le fichier ne correspond plus à son empreinte.")
    except (DocumentAltere, OSError) as erreur:
        tracer("document_altere", relance, utilisateur=request.user, document=piece.pk)
        return render(request, "relances/document_altere.html", {
            "erreur": str(erreur), "retour": url_revue(4), "onglet": "revue"}, status=409)
    type_contenu = mimetypes.guess_type(piece.nom_fichier)[0] or "application/octet-stream"
    reponse = HttpResponse(contenu, content_type=type_contenu)
    reponse["Content-Disposition"] = content_disposition_header(False, piece.nom_fichier)
    reponse["Cache-Control"] = "no-store, private"
    logger.info("document servi relance=%s document=%s", relance.pk, piece.pk)
    return reponse


# --- Déclaration de créance à la succession (décision du 14/11/2026) ------------------------


@require_POST
def preparer_declaration(request, patient_pk):
    """Prépare la déclaration de créance d'une succession : rien ne part. Décision D91 :
    par e-mail seul ; notaire sans e-mail, par courrier seulement si l'utilisateur coche
    exprès « Envoyer exceptionnellement par courrier (payant) »."""
    etat, deverrouillee = _etat_deverrouille(request)
    if not deverrouillee:
        messages.error(request, MESSAGE_VERROU)
        return redirect(url_revue(4))
    due = next((d for d in etat.declarations if d.patient.pk == patient_pk), None)
    if due is None:
        messages.error(request, "Aucune déclaration de créance n'est à faire pour cette "
                                "succession (factures payées, ou déjà déclarées).")
        return redirect(url_revue(4, "declarations"))
    try:
        declaration = services.preparer_declaration(
            due.patient, courrier=request.POST.get("courrier") == "on",
            utilisateur=request.user, generer_pdf=generateur_pdf())
    except services.AucunEnvoiPossible:
        if due.courrier_possible and not due.email:
            messages.error(request, (
                f"Rien n'a été préparé : {services.regles_coordonnees.appellation(due.notaire)} "
                "n'a pas d'adresse e-mail. Saisissez son e-mail ou son téléphone sur sa "
                "fiche, ou cochez « Envoyer exceptionnellement par courrier (payant) »."))
        else:
            messages.error(request, (
                f"Rien n'a été préparé : ni e-mail ni adresse postale pour "
                f"{services.regles_coordonnees.appellation(due.notaire)}. Une tâche « Trouver "
                "le téléphone ou l'e-mail » est dans la liste à faire."))
        return redirect(url_revue(4, "declarations"))
    except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
        logger.info("declaration refusee patient=%s motif=%s", patient_pk, type(erreur).__name__)
        messages.error(request, f"Déclaration non préparée : {_texte_erreur(erreur)}.")
        return redirect(url_revue(4, "declarations"))
    messages.info(request, "Déclaration de créance préparée : rien n'est parti. Relisez la "
                           "lettre, puis confirmez l'envoi.")
    return redirect("relances:declaration", pk=declaration.pk)


def _declaration(pk) -> DeclarationCreance:
    return get_object_or_404(DeclarationCreance.objects.select_related(
        "patient", "notaire", "document"), pk=pk)


def _rendre_declaration(request, declaration, *, form=None, form_courrier=None, erreur="",
                        status=200):
    envoi_possible, prochain = services.jour_d_envoi()
    courrier_en_cours = services.courrier_en_cours(declaration)
    return render(request, "relances/declaration.html", {
        "declaration": declaration,
        "apercu": services.apercu_declaration(declaration),
        "signalements": _signalements_lisibles(declaration.signalements or []),
        "factures": list(declaration.factures.order_by("date_emission", "pk")),
        "jour_sans_envoi": not envoi_possible,
        "message_jour_sans_envoi": "" if envoi_possible else
        services.message_jour_sans_envoi(horloge.aujourdhui(), prochain),
        "a_confirmer": (declaration.statut == StatutRelance.A_CONFIRMER
                        and not declaration.validee_le),
        "form": form or ConfirmationForm(libelle=LIBELLE_DECLARATION),
        # Décision D91 : réponse du notaire, puis courrier faute de réponse.
        "date_courrier": services.date_courrier_declaration(declaration),
        "courrier_en_cours": courrier_en_cours,
        "apercu_courrier": service_envois.apercu(courrier_en_cours) if courrier_en_cours
        else None,
        "courrier_du": next((c for c in services.courriers_declaration_dus()
                             if c.declaration.pk == declaration.pk), None),
        "form_courrier": form_courrier or ConfirmationForm(libelle=LIBELLE_COURRIER_DECLARATION),
        "aujourd_hui": horloge.aujourdhui(),
        "erreur": erreur,
        "onglet": "revue",
    }, status=status)


@require_GET
def declaration(request, pk):
    return _rendre_declaration(request, _declaration(pk))


@require_POST
def valider_declaration(request, pk):
    """Envoi de la déclaration, avec sa propre case de confirmation (hors lot)."""
    declaration = _declaration(pk)
    form = ConfirmationForm(request.POST, libelle=LIBELLE_DECLARATION)
    if not form.is_valid():
        return _rendre_declaration(request, declaration, form=form, status=422,
                                   erreur="Cochez la case de confirmation : rien n'est parti.")
    try:
        declaration = services.valider_declaration(declaration, request.user,
                                                   confirmation=True,
                                                   generer_pdf=generateur_pdf())
    except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
        logger.info("declaration non validee declaration=%s motif=%s", declaration.pk,
                    type(erreur).__name__)
        return _rendre_declaration(request, _declaration(pk), status=409,
                                   erreur=f"Déclaration non envoyée : {_texte_erreur(erreur)}.")
    if declaration.statut == StatutRelance.ENVOYEE:
        simule = any(e.simule for e in declaration.envois.all())
        suffixe = " (simulation : rien n'a quitté le poste)" if simule else ""
        messages.success(request, f"Déclaration de créance envoyée au notaire{suffixe}. Si "
                                  "le notaire ne répond pas, le courrier vous sera proposé ; "
                                  "les relances au notaire suivront ensuite son calendrier.")
    else:
        messages.info(request, "Déclaration validée : elle partira au retour du réseau.")
    return redirect("relances:declaration", pk=declaration.pk)


@require_POST
def annuler_declaration(request, pk):
    declaration = _declaration(pk)
    try:
        services.annuler_declaration(declaration, request.user)
    except ERREURS_SERVICE as erreur:
        messages.error(request, _texte_erreur(erreur))
    else:
        messages.success(request, "Déclaration annulée : rien n'est parti ; elle peut être "
                                  "préparée de nouveau.")
    return redirect(url_revue(4, "declarations"))


@require_POST
def noter_reponse_notaire(request, pk):
    """Bouton « Le notaire a répondu » (D91) : le courrier n'est plus proposé."""
    declaration = _declaration(pk)
    try:
        services.noter_reponse_du_notaire(declaration, utilisateur=request.user)
    except ERREURS_SERVICE as erreur:
        messages.error(request, f"{_texte_erreur(erreur)}.")
    else:
        messages.success(request, "Réponse du notaire notée : le courrier ne vous sera pas "
                                  "proposé. Les relances au notaire continuent tant que les "
                                  "factures ne sont pas payées.")
    return redirect("relances:declaration", pk=declaration.pk)


@require_POST
def preparer_courrier_declaration(request, pk):
    """Prépare le courrier de la déclaration restée sans réponse (D91) : rien ne part.
    Petite somme : seulement si la case « Envoyer quand même par courrier (payant) » est
    cochée exprès."""
    declaration = _declaration(pk)
    try:
        services.preparer_courrier_declaration(
            declaration, expres=request.POST.get("courrier_expres") == "on",
            utilisateur=request.user, generer_pdf=generateur_pdf())
    except services.AucunEnvoiPossible as erreur:
        motifs = {s.get("motif") for s in erreur.signalements}
        if "payant_petite_somme" in motifs:
            messages.error(request, "Rien n'a été préparé : la somme est petite et le courrier "
                                    "est payant. Cochez « Envoyer quand même par courrier "
                                    "(payant) » si vous le voulez vraiment.")
        else:
            messages.error(request, "Rien n'a été préparé : pas d'adresse postale pour le "
                                    "notaire. Saisissez-la sur sa fiche.")
        return redirect(url_revue(4, "courriers-notaire"))
    except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
        logger.info("courrier declaration refuse declaration=%s motif=%s", declaration.pk,
                    type(erreur).__name__)
        messages.error(request, f"Courrier non préparé : {_texte_erreur(erreur)}.")
        return redirect(url_revue(4, "courriers-notaire"))
    messages.info(request, "Courrier préparé : rien n'est parti. Relisez la lettre, puis "
                           "confirmez l'envoi.")
    return redirect(reverse("relances:declaration", args=[declaration.pk]) + "#courrier")


@require_POST
def valider_courrier_declaration(request, pk):
    """Envoi du courrier de la déclaration, avec sa propre case de confirmation (D91)."""
    declaration = _declaration(pk)
    form = ConfirmationForm(request.POST, libelle=LIBELLE_COURRIER_DECLARATION)
    if not form.is_valid():
        return _rendre_declaration(request, declaration, form_courrier=form, status=422,
                                   erreur="Cochez la case de confirmation du courrier : rien "
                                          "n'est parti.")
    try:
        declaration = services.valider_courrier_declaration(
            declaration, request.user, confirmation=True, generer_pdf=generateur_pdf())
    except (*ERREURS_SERVICE, *ERREURS_PDF) as erreur:
        logger.info("courrier declaration non valide declaration=%s motif=%s", declaration.pk,
                    type(erreur).__name__)
        return _rendre_declaration(request, _declaration(pk), status=409,
                                   erreur=f"Courrier non envoyé : {_texte_erreur(erreur)}.")
    if declaration.courrier_envoye_le:
        simule = any(e.simule for e in declaration.envois.filter(canal="courrier_simple"))
        suffixe = " (simulation : rien n'a quitté le poste)" if simule else ""
        messages.success(request, f"Courrier envoyé au notaire{suffixe}.")
    else:
        messages.info(request, "Courrier validé : il partira au retour du réseau.")
    return redirect(reverse("relances:declaration", args=[declaration.pk]) + "#courrier")


@require_POST
def annuler_courrier_declaration(request, pk):
    declaration = _declaration(pk)
    envoi = services.courrier_en_cours(declaration)
    if envoi is not None:
        try:
            service_envois.annuler(envoi, request.user)
        except service_envois.ErreurEnvoi as erreur:
            messages.error(request, str(erreur))
            return redirect("relances:declaration", pk=declaration.pk)
    messages.success(request, "Courrier annulé : rien n'est parti ; il reste proposé dans la "
                              "revue tant que le notaire n'a pas répondu.")
    return redirect(url_revue(4, "courriers-notaire"))


@require_GET
def document_declaration(request, pk, document_pk):
    declaration = _declaration(pk)
    permis = {declaration.document_id, declaration.courrier_document_id}
    for envoi in declaration.envois.all():
        permis.update(envoi.pieces.values_list("pk", flat=True))
    if document_pk not in permis:
        raise Http404("Ce document n'appartient pas à cette déclaration.")
    return _servir_document(request, declaration, document_pk)


# --- Contestation, décisions, dossier --------------------------------------------------------


def _facture_emise(pk) -> Facture:
    """Facture émise (d'un patient ou d'un établissement) : contestation, décision, dossier."""
    return get_object_or_404(Facture.objects.select_related("patient", "destinataire", "lieu",
                                                            "entite").exclude(numero=""), pk=pk)


@require_http_methods(["GET", "POST"])
def contester(request, pk):
    facture = _facture_emise(pk)
    form = MotifForm(request.POST or None)
    status, erreur = 200, ""
    if request.method == "POST":
        if not form.is_valid():
            status = 422
        else:
            try:
                services.contester(facture, form.cleaned_data["motif"], request.user)
            except ERREURS_SERVICE as exc:
                erreur, status = _texte_erreur(exc), 409
            else:
                messages.success(request, f"Facture {facture.numero} contestée : ses relances "
                                          "sont suspendues et une tâche est ouverte.")
                return redirect(url_revue(4, "decisions"))
    return render(request, "relances/contester.html", {
        "facture": facture, "form": form, "erreur": erreur, "onglet": "revue",
    }, status=status)


@require_POST
def lever_contestation(request, pk):
    facture = _facture_emise(pk)
    try:
        services.lever_contestation(facture, request.user)
    except ERREURS_SERVICE as erreur:
        messages.error(request, _texte_erreur(erreur))
    else:
        messages.success(request, f"Contestation de la facture {facture.numero} levée : les "
                                  "relances reprennent selon le calendrier.")
    return redirect(url_revue(4, "decisions"))


@require_http_methods(["GET", "POST"])
def decider(request, pk):
    facture = _facture_emise(pk)
    form = DecisionForm(request.POST or None, libelle=LIBELLE_DECISION)
    status, erreur = 200, ""
    if request.method == "POST":
        if not form.is_valid():
            status = 422
        else:
            try:
                services.decider(facture, form.cleaned_data["decision"],
                                 form.cleaned_data["motif"], request.user)
            except ERREURS_SERVICE as exc:
                erreur, status = _texte_erreur(exc), 409
            else:
                messages.success(request, f"Décision enregistrée pour la facture "
                                          f"{facture.numero} : les relances sont arrêtées.")
                return redirect(url_revue(4, "decisions"))
    return render(request, "relances/decider.html", {
        "facture": facture, "form": form, "erreur": erreur,
        "solde": solde_facture(facture), "onglet": "revue",
    }, status=status)


def _retour_sur(request, facture: Facture) -> str:
    """Retour après un arrêt ou une reprise : la revue si l'on en vient, sinon la facture."""
    if request.POST.get("retour") == "revue":
        return url_revue(4, "a-preparer")
    return _url_ou_vide("facturation:facture", facture.pk) + "#relances"


@require_http_methods(["GET", "POST"])
def arreter(request, pk):
    """« Arrêter les relances de cette facture » (D43) : motif facultatif, case de
    confirmation. Réversible par « Reprendre les relances »."""
    facture = _facture_emise(pk)
    form = ArretForm(request.POST or None, libelle=LIBELLE_ARRET)
    status, erreur = 200, ""
    if request.method == "POST":
        if not form.is_valid():
            status = 422
        else:
            try:
                services.arreter_relances(facture, form.cleaned_data["motif"], request.user)
            except ERREURS_SERVICE as exc:
                erreur, status = _texte_erreur(exc), 409
            else:
                messages.success(request, f"Relances de la facture {facture.numero} arrêtées : "
                                          "plus rien ne lui sera proposé. Vous pouvez les "
                                          "reprendre depuis la facture.")
                return redirect(_retour_sur(request, facture))
    suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()
    return render(request, "relances/arreter.html", {
        "facture": facture, "form": form, "erreur": erreur, "solde": solde_facture(facture),
        "deja_arretees": bool(suivi and suivi.decision_finale),
        "possible": facture.statut == StatutFacture.ENVOYEE and solde_facture(facture) > 0
        and not (suivi and suivi.decision_finale),
        "retour": request.GET.get("retour") or request.POST.get("retour", ""),
        "onglet": "revue",
    }, status=status)


@require_POST
def reprendre(request, pk):
    """« Reprendre les relances » : revient sur un arrêt."""
    facture = _facture_emise(pk)
    try:
        services.reprendre_relances(facture, request.user)
    except ERREURS_SERVICE as erreur:
        messages.error(request, _texte_erreur(erreur))
    else:
        messages.success(request, f"Relances de la facture {facture.numero} reprises : elles "
                                  "seront proposées dans la revue hebdomadaire, à leur date.")
    return redirect(_retour_sur(request, facture))


@require_POST
def exporter(request, pk):
    """Télécharge le dossier de recouvrement (zip) : facture, relances, preuves, avis."""
    facture = _facture_emise(pk)
    try:
        with tempfile.TemporaryDirectory(prefix="ortho-dossier-") as dossier:
            chemin = exporter_dossier(facture, Path(dossier), request.user)
            contenu = chemin.read_bytes()
            nom = chemin.name
    except (ValueError, OSError, DocumentAltere) as erreur:
        logger.info("export dossier refuse facture=%s motif=%s", facture.pk, type(erreur).__name__)
        messages.error(request, f"Export impossible : {erreur}")
        return redirect(url_revue(4, "decisions"))
    reponse = HttpResponse(contenu, content_type="application/zip")
    reponse["Content-Disposition"] = content_disposition_header(True, nom)
    reponse["Cache-Control"] = "no-store, private"
    logger.info("export dossier facture=%s", facture.pk)
    return reponse


# --- Tâches d'appel ------------------------------------------------------------------------------


@require_POST
def appel_fait(request, pk):
    tache = get_object_or_404(Tache, pk=pk, type=Tache.Type.APPEL)
    if not tache.ouverte:
        messages.info(request, "Cette tâche d'appel est déjà close.")
        return redirect(url_revue(5))
    form = NoteAppelForm(request.POST)
    note = form.cleaned_data["note"].strip() if form.is_valid() else ""
    with transaction.atomic():
        if note:
            tache.champs_saisis = {**(tache.champs_saisis or {}), "note": note}
            tache.save(update_fields=["champs_saisis"])
        taches.changer_statut(tache, Tache.Statut.FAITE, utilisateur=request.user)
    messages.success(request, "Appel noté comme fait.")
    return redirect(url_revue(5))


# --- Paramètres ---------------------------------------------------------------------------------


CANAUX_CALENDRIER = [c.value for c in Canal]


def lignes_calendrier(calendrier: list) -> list[dict]:
    """Une ligne par étape possible, dans l'ordre du brief ; les étapes absentes du
    calendrier apparaissent désactivées."""
    par_code = {e.get("code"): e for e in calendrier if isinstance(e, dict)}
    lignes = []
    for code in CodeEtape:
        etape = par_code.get(code.value)
        lignes.append({
            "code": code.value,
            "libelle": services.LIBELLES_ETAPES[code],
            "actif": etape is not None,
            "jour": etape.get("jour", "") if etape else "",
            "canaux": list(etape.get("canaux", [])) if etape else [],
            "ton": etape.get("ton", "") if etape else "",
        })
    return lignes


# Moyens qu'on peut cocher dans « gratuits » et « rappels » : les envois et l'appel.
CANAUX_REGLAGES = [c.value for c in Canal if c is not Canal.TACHE_DECISION]


def _rendre_parametres(request, *, lignes=None, erreurs=(), erreurs_reglages=(),
                       lignes_notaire=None, erreurs_notaire=(), status=200):
    params = ParametresRelances.charger()
    return render(request, "relances/parametres.html", {
        "parametres": params,
        "lignes": lignes if lignes is not None else lignes_calendrier(params.calendrier),
        "lignes_notaire": lignes_notaire if lignes_notaire is not None
        else lignes_calendrier(params.calendrier_notaire),
        "canaux": CANAUX_CALENDRIER,
        "canaux_reglages": CANAUX_REGLAGES,
        "jours": list(enumerate(NOMS_JOURS)),
        "erreurs_calendrier": list(erreurs),
        "erreurs_notaire": list(erreurs_notaire),
        "erreurs_reglages": list(erreurs_reglages),
        "onglet": "parametres",
    }, status=status)


@require_POST
def reglages(request):
    """Jours sans envoi, moyens gratuits et moyens des rappels (cases à cocher)."""
    params = ParametresRelances.charger()
    jours = sorted({int(j) for j in request.POST.getlist("jours_sans_envoi")
                    if j.isdigit() and int(j) <= 6})
    params.jours_sans_envoi = jours
    params.canaux_gratuits = [c for c in CANAUX_REGLAGES
                              if c in request.POST.getlist("canaux_gratuits")]
    params.rappel_canaux = [c for c in CANAUX_REGLAGES
                            if c in request.POST.getlist("rappel_canaux")]
    try:
        with transaction.atomic():
            params.save()
            tracer("modification", params, utilisateur=request.user,
                   champ="jours_sans_envoi,canaux_gratuits,rappel_canaux")
    except ValidationError as erreur:
        return _rendre_parametres(request, erreurs_reglages=erreur.messages, status=422)
    messages.success(request, "Réglages des envois enregistrés.")
    return redirect(reverse("relances:parametres") + "#envois")


@require_GET
def parametres(request):
    return _rendre_parametres(request)


def _enregistrer_calendrier(request, champ: str, depuis: str):
    """Lit le tableau du calendrier saisi en clair et l'enregistre dans ``champ`` ; rend
    (lignes saisies, erreurs). Refusé par les règles : rien d'enregistré."""
    lignes, nouveau, erreurs = [], [], []
    for code in CodeEtape:
        actif = request.POST.get(f"actif_{code.value}") == "on"
        jour_brut = (request.POST.get(f"jour_{code.value}") or "").strip()
        canaux = [c for c in request.POST.getlist(f"canaux_{code.value}")]
        ton = (request.POST.get(f"ton_{code.value}") or "").strip()[:40]
        lignes.append({"code": code.value, "libelle": services.LIBELLES_ETAPES[code],
                       "actif": actif, "jour": jour_brut, "canaux": canaux, "ton": ton})
        if not actif:
            continue
        if not jour_brut.isdigit():
            erreurs.append(f"{services.LIBELLES_ETAPES[code]} : indiquez le jour (nombre de "
                           f"jours après {depuis}).")
            continue
        nouveau.append({"code": code.value, "jour": int(jour_brut), "canaux": canaux, "ton": ton})
    if not erreurs:
        params = ParametresRelances.charger()
        setattr(params, champ, nouveau)
        try:
            with transaction.atomic():
                params.save()
                tracer("modification", params, utilisateur=request.user, champ=champ)
        except ValidationError as erreur:
            erreurs = list(erreur.messages)
    return lignes, erreurs


@require_POST
def calendrier(request):
    """Calendrier de relance saisi en clair ; refusé par les règles → 422, rien d'enregistré."""
    lignes, erreurs = _enregistrer_calendrier(request, "calendrier", "l'envoi de la facture")
    if erreurs:
        return _rendre_parametres(request, lignes=lignes, erreurs=erreurs, status=422)
    messages.success(request, "Calendrier de relance enregistré.")
    return redirect(reverse("relances:parametres") + "#calendrier")


@require_POST
def calendrier_notaire(request):
    """Calendrier propre au notaire (décision D91), compté depuis la déclaration de créance."""
    lignes, erreurs = _enregistrer_calendrier(request, "calendrier_notaire",
                                              "la déclaration de créance")
    if erreurs:
        return _rendre_parametres(request, lignes_notaire=lignes, erreurs_notaire=erreurs,
                                  status=422)
    messages.success(request, "Calendrier du notaire enregistré.")
    return redirect(reverse("relances:parametres") + "#calendrier-notaire")
