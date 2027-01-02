"""Écrans du lot 3 « Facturation des patients » (brief §1, §3, §6.5, §7 « Factures »,
§12 lot 3).

- Tableau : actes à facturer (créances payeur non facturées), brouillons, factures émises.
- Brouillon : aperçu fidèle (HTML de ``services.rendre_html``), numéro indicatif, puis
  émission après confirmation explicite (case à cocher, jamais un ``confirm()``).
- Facture émise : figée ; PDF archivé servi après contrôle d'empreinte ; envoi en deux
  temps (aperçu du message, puis « Confirmer et envoyer ») ; « Annuler la facture »
  avec motif et confirmation (décision D30 : jamais d'avoir, la facture garde son numéro
  et ses actes se refacturent) ; feuille de soins papier d'une facture totale payée.
- Attestations de droits : relance notée, obtenue, non obtenue ; la bascule vers
  l'Assurance Maladie est proposée, jamais automatique.
- Créances ouvertes (lecture seule) et paramètres de facturation (édition en ligne).
- Lot 6 : factures d'établissement (lieu en dotation globale, période, mois précédent par
  défaut) ; leur aperçu, émission, envoi et annulation passent par les mêmes écrans.

Toute la logique vient de ``services``, ``creances`` et ``numerotation`` : ces vues ne
calculent rien. Les actions sensibles sont tracées par les services eux-mêmes ; seules
celles qu'ils ne tracent pas le sont ici (abandon d'un brouillon, PDF altéré).

Aucune vue de suppression. Aucune note de séance, aucune donnée clinique affichée.
Journaux techniques : identifiants seulement.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils.http import content_disposition_header
from django.utils.module_loading import import_string
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.documents import envois as service_envois
from apps.documents.models import Envoi, StatutEnvoi
from apps.documents.pdf import ErreurPDF
from apps.documents.stockage import DocumentAltere, ouvrir
from apps.referentiels.coordonnees import cle_payeur
from apps.socle import horloge
from apps.socle.journal import tracer
from apps.socle.models import Tache
from connecteurs.base import ConnecteurReelIndisponible

from . import etablissements as service_etablissements
from . import justificatifs, services
from . import logo as logo_factures
from .creances import abandonner_brouillon, creances_payeur_a_facturer
from .forms import (
    AnnulationForm,
    ConfirmationForm,
    FiltreFacturesForm,
    PeriodeEtablissementForm,
)
from .models import (
    Avoir,
    Compteur,
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    ParametresFacturation,
    SerieNumero,
    StatutAttestation,
    StatutCreance,
    StatutFacture,
    StatutFeuilleSoins,
    TypeFacture,
)
from .messages import periode_fr
from .numerotation import apercu_suivant

logger = logging.getLogger("ortho.facturation")

FACTURES_PAR_PAGE = 30
ZERO = Decimal("0.00")

LIBELLE_EMISSION = (
    "Je confirme l'émission : la facture reçoit son numéro définitif et ne pourra plus "
    "être modifiée (pour la corriger, il faudra l'annuler puis la refaire)."
)
LIBELLE_ANNULATION = (
    "Je confirme l'annulation : la facture garde son numéro mais ne vaut plus rien, et "
    "ses actes reviennent dans « À facturer » pour être facturés de nouveau."
)
LIBELLE_BASCULE = (
    "Je confirme la bascule : la facture du montant total est annulée, puis l'acte est "
    "recalculé avec l'attestation de droits."
)
# Une facture émise ou envoyée, sans paiement reçu, peut être annulée (décision D30).
STATUTS_ANNULABLES = (StatutFacture.EMISE, StatutFacture.ENVOYEE)
ENVOIS_EN_COURS = (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU)


def generateur_pdf():
    """Générateur des PDF émis depuis les écrans.

    # DÉCISION PROVISOIRE : les services n'offrent qu'un argument ``generer_pdf`` ; le
    # réglage ci-dessous permet de l'injecter depuis les écrans (tests, démonstration).

    Réglage ``FACTURATION_GENERATEUR_PDF`` (appelable ou chemin pointé, utilisé par les
    tests et les démonstrations) ; à défaut, None : les services prennent Edge sans
    interface (``apps.documents.pdf.html_vers_pdf``).
    """
    valeur = getattr(settings, "FACTURATION_GENERATEUR_PDF", None)
    if isinstance(valeur, str):
        return import_string(valeur)
    return valeur


def _url_ou_vide(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _url_fiche(facture: Facture) -> str:
    return reverse("facturation:facture", args=[facture.pk])


ERREURS_PDF = (ErreurPDF, services.PDFInvalide, OSError)


def _message_erreur(erreur: Exception) -> str:
    """Texte clair d'une erreur métier, pour l'écran (jamais de donnée clinique)."""
    if isinstance(erreur, ERREURS_PDF):
        return (f"Le PDF n'a pas pu être produit ({erreur}). Rien n'a été numéroté : "
                "vérifiez le navigateur Edge du poste, puis réessayez.")
    if isinstance(erreur, services.BrouillonPerime):
        return (f"Brouillon périmé : {erreur} Rien n'a été numéroté ; préparez de nouveau "
                "les factures depuis le tableau.")
    if isinstance(erreur, ValidationError):
        return " ".join(erreur.messages)
    return str(erreur)


# --- Tableau ----------------------------------------------------------------------


def _a_facturer() -> list[dict]:
    """Créances payeur non facturées, regroupées par patient, avec le destinataire prévu."""
    creances = (
        creances_payeur_a_facturer()
        .select_related("patient", "acte", "facture")
        .order_by("patient__nom", "patient__prenom", "patient_id", "acte__date", "acte_id")
    )
    groupes: dict[int, dict] = {}
    for creance in creances:
        groupe = groupes.get(creance.patient_id)
        if groupe is None:
            patient = creance.patient
            groupe = groupes[patient.pk] = {
                "patient": patient,
                "destinataire": patient.destinataire_facture(),
                "url_patient": _url_ou_vide("referentiels:patient", patient.pk),
                "creances": [],
                "total": ZERO,
            }
        groupe["creances"].append(creance)
        groupe["total"] += Decimal(creance.montant)
    return list(groupes.values())


@require_GET
def tableau(request):
    filtre = FiltreFacturesForm(request.GET or None)
    emises = (
        Facture.objects.exclude(numero="")
        .select_related("patient", "destinataire", "lieu", "entite")
        .order_by("-date_emission", "-pk")
    )
    if filtre.is_bound and filtre.is_valid():
        if filtre.cleaned_data["statut"]:
            emises = emises.filter(statut=filtre.cleaned_data["statut"])
        for mot in filtre.cleaned_data["q"].split():
            emises = emises.filter(
                Q(numero__icontains=mot) | Q(patient__nom__icontains=mot)
                | Q(patient__prenom__icontains=mot) | Q(destinataire_nom__icontains=mot)
                | Q(lieu__nom_affichage__icontains=mot) | Q(entite__nom__icontains=mot)
            )
    brouillons = list(
        Facture.objects.brouillons().select_related("patient", "destinataire", "lieu", "entite")
        .order_by("pk")
    )
    for brouillon in brouillons:
        brouillon.periode_ouverte = not services.periode_close(brouillon)
    return render(request, "facturation/tableau.html", {
        "a_facturer": _a_facturer(),
        "brouillons": brouillons,
        "page": Paginator(emises, FACTURES_PAR_PAGE).get_page(request.GET.get("page")),
        "filtre": filtre,
        "onglet": "tableau",
    })


@require_POST
def preparer(request):
    """Regroupe les actes à facturer en brouillons (sans numéro). Idempotent."""
    try:
        brouillons = services.preparer_brouillons()
    except services.ErreurFacturation as erreur:
        messages.error(request, f"Préparation impossible : {_message_erreur(erreur)}")
    else:
        n = len(brouillons)
        if n:
            messages.success(request, f"{n} brouillon{'s' if n > 1 else ''} de facture "
                                      f"prêt{'s' if n > 1 else ''} : ouvrez l'aperçu pour émettre.")
        else:
            messages.info(request, "Aucun acte à facturer au payeur.")
    return redirect(reverse("facturation:tableau") + "#brouillons")


@require_POST
def abandonner(request, pk):
    """Abandonne un brouillon (sans numéro : aucun trou dans la série). Ses actes
    reviennent dans « À facturer » et seront regroupés à la prochaine préparation."""
    with transaction.atomic():
        facture = get_object_or_404(Facture, pk=pk)
        if not facture.est_brouillon:
            messages.error(request, "Seul un brouillon s'abandonne ; une facture émise "
                                    "s'annule puis se refait.")
            return redirect("facturation:facture", pk=facture.pk)
        abandonner_brouillon(facture)
        # DÉCISION PROVISOIRE : abandonner_brouillon ne trace pas ; le changement de
        # statut est journalisé ici (brief §7 « Données », règle 2).
        tracer("brouillon_abandonne", facture, utilisateur=request.user)
    messages.success(request, "Brouillon abandonné : ses actes restent à facturer.")
    return redirect(reverse("facturation:tableau") + "#a-facturer")


# --- Brouillon : aperçu et émission -------------------------------------------------


def _actes_de(facture: Facture) -> list:
    return [
        {"acte": c.acte, "url": _url_ou_vide("actes:acte", c.acte_id)}
        for c in facture.creances.select_related("acte").order_by("acte__date", "acte_id")
    ]


def _rendre_apercu(request, facture: Facture, form, *, erreur: str = "", status: int = 200):
    return render(request, "facturation/apercu.html", {
        "facture": facture,
        "html": services.rendre_html(facture),
        "numero_indicatif": apercu_suivant(SerieNumero.FACTURE),
        "periode_ouverte": not services.periode_close(facture),
        "actes": _actes_de(facture),
        "url_patient": _url_ou_vide("referentiels:patient", facture.patient_id),
        **_contexte_etablissement(facture),
        "form": form,
        "erreur": erreur,
        "onglet": "etablissements" if facture.est_etablissement else "tableau",
    }, status=status)


def _contexte_etablissement(facture: Facture) -> dict:
    """Ce que les écrans d'une facture d'établissement affichent en plus (lot 6)."""
    if not facture.est_etablissement:
        return {"etablissement": False}
    return {
        "etablissement": True,
        "url_lieu": _url_ou_vide("referentiels:lieu", facture.lieu_id),
        "email_facturation": service_etablissements.adresse_facturation(facture),
        "periode_texte": periode_fr(facture.periode_debut, facture.periode_fin),
        "rangees": service_etablissements.rangees(facture),
        "justificatifs": justificatifs.contexte(facture),
        "tache_coordonnees_facturation": Tache.objects.filter(
            cle=service_etablissements.cle_coordonnees_facturation(facture.lieu_id),
            statut=Tache.Statut.A_FAIRE).first(),
        "url_retour_etablissements": reverse("facturation:etablissements") + "?" + urlencode({
            "lieu": facture.lieu_id,
            "debut": facture.periode_debut.isoformat() if facture.periode_debut else "",
            "fin": facture.periode_fin.isoformat() if facture.periode_fin else "",
        }),
    }


@require_GET
def facture(request, pk):
    facture = get_object_or_404(
        Facture.objects.select_related("patient", "destinataire", "document"), pk=pk
    )
    if facture.est_brouillon:
        return _rendre_apercu(request, facture, ConfirmationForm(libelle=LIBELLE_EMISSION))
    if not facture.numero:
        return render(request, "facturation/brouillon_abandonne.html", {
            "facture": facture, "onglet": "tableau",
        })
    return _rendre_fiche(request, facture)


@require_POST
def emettre(request, pk):
    facture = get_object_or_404(Facture.objects.select_related("patient", "destinataire"), pk=pk)
    if not facture.est_brouillon:
        if facture.numero:
            messages.info(request, f"La {facture} est déjà émise.")
            return redirect("facturation:facture", pk=facture.pk)
        messages.error(request, "Ce brouillon a été abandonné : préparez de nouveau les factures.")
        return redirect("facturation:tableau")
    form = ConfirmationForm(request.POST, libelle=LIBELLE_EMISSION)
    if not form.is_valid():
        return _rendre_apercu(request, facture, form, status=422)
    try:
        facture = services.emettre(facture, request.user, generer_pdf=generateur_pdf())
    except (services.ErreurFacturation, ValidationError, *ERREURS_PDF) as erreur:
        logger.info("emission refusee facture=%s motif=%s", pk, type(erreur).__name__)
        facture = Facture.objects.select_related("patient", "destinataire").get(pk=pk)
        if not facture.est_brouillon:
            messages.error(request, _message_erreur(erreur))
            return redirect("facturation:facture", pk=facture.pk)
        return _rendre_apercu(request, facture, ConfirmationForm(libelle=LIBELLE_EMISSION),
                              erreur=_message_erreur(erreur), status=409)
    messages.success(request, f"Facture {facture.numero} émise. Vérifiez le PDF, puis "
                              "préparez l'envoi.")
    return redirect("facturation:facture", pk=facture.pk)


# --- Facture émise -------------------------------------------------------------------


def _tache_coordonnees(contact) -> Tache | None:
    if contact is None:
        return None
    return Tache.objects.filter(cle=cle_payeur(contact.pk), statut=Tache.Statut.A_FAIRE).first()


def _paiement_recu(facture: Facture) -> bool:
    """Un paiement non annulé est rattaché à la facture : elle ne s'annule pas."""
    return facture.statut == StatutFacture.PAYEE or Creance.objects.filter(
        facture_id=facture.pk, allocations__isnull=False,
        allocations__paiement__annule_le__isnull=True).exists()


def _rendre_fiche(request, facture: Facture, *, status: int = 200):
    envois = list(
        services.envois_de(facture).select_related("destinataire").order_by("-cree_le", "-pk")
    )
    destinataire = facture.destinataire
    paiement_recu = _paiement_recu(facture)
    feuille_soins = facture.type == TypeFacture.TOTAL and (
        facture.statut == StatutFacture.PAYEE or bool(facture.statut_feuille_soins)
    )
    return render(request, "facturation/fiche.html", {
        "facture": facture,
        "f": services.apercu(facture),
        "actes": _actes_de(facture),
        "envois": envois,
        "envoi_en_cours": next((e for e in envois if e.statut in ENVOIS_EN_COURS), None),
        "peut_envoyer": facture.statut in (StatutFacture.EMISE, StatutFacture.ENVOYEE),
        "peut_annuler": facture.statut in STATUTS_ANNULABLES and not paiement_recu,
        "paiement_recu": paiement_recu,
        "sans_coordonnees": destinataire is not None and not destinataire.joignable_comme_payeur,
        "tache_coordonnees": _tache_coordonnees(destinataire),
        "url_destinataire": _url_ou_vide("referentiels:contact", destinataire.pk)
        if destinataire else "",
        "url_patient": _url_ou_vide("referentiels:patient", facture.patient_id),
        **_contexte_etablissement(facture),
        # Pièces d'annulation de l'ancien système (avant D30), consultables seulement.
        "anciennes_pieces": list(facture.avoirs.select_related("document").order_by("pk")),
        "feuille_soins": feuille_soins,
        "choix_feuille_soins": [
            (StatutFeuilleSoins.A_FAIRE, "À faire"),
            (StatutFeuilleSoins.ENVOYEE, "Envoyée"),
            (StatutFeuilleSoins.PAS_BESOIN, "Pas besoin"),
        ],
        "onglet": "tableau",
    }, status=status)


def _servir_pdf(request, document, *, objet, retour: str):
    """Sert un PDF archivé après contrôle de sa présence et de son empreinte ; sinon une
    page d'erreur, sans rien télécharger."""
    try:
        contenu = ouvrir(document).read_bytes()
        if hashlib.sha256(contenu).hexdigest() != document.empreinte:
            raise DocumentAltere("Le fichier du document ne correspond plus à son empreinte.")
    except (DocumentAltere, OSError) as erreur:
        tracer("pdf_altere", objet, utilisateur=request.user, document=document.pk)
        return render(request, "facturation/pdf_altere.html", {
            "objet": objet, "erreur": str(erreur), "retour": retour, "onglet": "tableau",
        }, status=409)
    reponse = HttpResponse(contenu, content_type="application/pdf")
    reponse["Content-Disposition"] = content_disposition_header(False, document.nom_fichier)
    reponse["Cache-Control"] = "no-store, private"
    logger.info("pdf servi document=%s", document.pk)
    return reponse


@require_GET
def pdf_facture(request, pk):
    facture = get_object_or_404(Facture.objects.select_related("document"), pk=pk)
    if facture.document_id is None:
        raise Http404("Aucun PDF archivé pour cette facture.")
    return _servir_pdf(request, facture.document, objet=facture, retour=_url_fiche(facture))


@require_GET
def pdf_a_imprimer(request, pk):
    """Facture d'établissement suivie des ordonnances de ses patients, en un seul PDF
    téléchargé (décision D155)."""
    facture = get_object_or_404(Facture.objects.select_related("document", "lieu"), pk=pk)
    if facture.document_id is None or not facture.est_etablissement:
        raise Http404("Aucun PDF à imprimer pour cette facture.")
    try:
        contenu = justificatifs.pdf_a_imprimer(facture)
    except (services.ErreurFacturation, DocumentAltere, OSError) as erreur:
        messages.error(request, f"Le PDF n'a pas pu être préparé : {_message_erreur(erreur)}")
        return redirect(_url_fiche(facture))
    reponse = HttpResponse(contenu, content_type="application/pdf")
    reponse["Content-Disposition"] = content_disposition_header(
        True, f"Facture {facture.numero} et ordonnances.pdf")
    reponse["Cache-Control"] = "no-store, private"
    return reponse


@require_POST
def remise_papier(request, pk):
    """« Facture imprimée et remise »."""
    facture = get_object_or_404(Facture, pk=pk)
    try:
        services.noter_remise_papier(facture, request.user)
    except (services.ErreurFacturation, service_envois.ErreurEnvoi) as erreur:
        messages.error(request, _message_erreur(erreur))
    else:
        messages.success(request, f"Facture {facture.numero} notée remise sur papier.")
    bilan = request.POST.get("retour_bilan", "")
    if bilan.isdecimal():
        return redirect(reverse("bilans:bilan", args=[int(bilan)]) + "#facture")
    return redirect(_url_fiche(facture) + "#envoi")


@require_GET
def pdf_avoir(request, pk):
    avoir = get_object_or_404(Avoir.objects.select_related("document", "facture"), pk=pk)
    if avoir.document_id is None:
        raise Http404("Aucun PDF archivé pour cet avoir.")
    return _servir_pdf(request, avoir.document, objet=avoir, retour=_url_fiche(avoir.facture))


# --- Envoi ------------------------------------------------------------------------------


@require_POST
def preparer_envoi(request, pk):
    """Prépare l'envoi (rien ne part) puis ouvre son aperçu."""
    facture = get_object_or_404(Facture, pk=pk)
    retour = _url_fiche(facture) + "#envoi"
    try:
        envoi = services.preparer_envoi(facture)
    except (services.ErreurFacturation, service_envois.ErreurEnvoi, DocumentAltere,
            ValueError) as erreur:
        messages.error(request, f"Envoi impossible : {_message_erreur(erreur)}")
        return redirect(retour)
    if envoi is None and facture.est_etablissement:
        messages.warning(request, (
            "Ni l'entité ni le lieu n'ont d'e-mail de facturation : aucun envoi n'a été "
            "préparé. La tâche « coordonnées manquantes » est ouverte ; renseignez l'e-mail "
            "de facturation sur la fiche du lieu, puis préparez de nouveau l'envoi."))
        return redirect(retour)
    if envoi is None:
        messages.warning(request, (
            "Le payeur n'a ni e-mail ni adresse postale : aucun envoi n'a été préparé. "
            "La tâche « obtenir les coordonnées du payeur » est ouverte ; renseignez-les "
            "sur sa fiche, puis préparez de nouveau l'envoi."))
        return redirect(retour)
    return redirect("facturation:envoi", pk=facture.pk, envoi_pk=envoi.pk)


def _envoi_de(pk: int, envoi_pk: int) -> tuple[Facture, Envoi]:
    facture = get_object_or_404(Facture.objects.select_related("patient", "destinataire"), pk=pk)
    envoi = get_object_or_404(Envoi, pk=envoi_pk, objet_type=Facture._meta.label_lower,
                              objet_id=facture.pk)
    return facture, envoi


@require_GET
def envoi(request, pk, envoi_pk):
    facture, envoi = _envoi_de(pk, envoi_pk)
    # Décision du 14/11/2026 : pas d'envoi de facture le dimanche ; l'écran le dit.
    prochain = service_envois.prochain_jour_d_envoi(envoi)
    return render(request, "facturation/envoi.html", {
        "facture": facture,
        "envoi": envoi,
        "message_jour_sans_envoi": service_envois.message_jour_sans_envoi(
            horloge.aujourdhui(), prochain, automatique=envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU)
        if prochain else "",
        "a": service_envois.apercu(envoi),
        "a_confirmer": envoi.statut == StatutEnvoi.A_CONFIRMER,
        "relancable": envoi.statut in (StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU),
        "annulable": envoi.statut in ENVOIS_EN_COURS,
        "onglet": "tableau",
    })


@require_POST
def confirmer_envoi(request, pk, envoi_pk):
    """« Confirmer et envoyer » : seule action qui fait partir la facture."""
    facture, envoi = _envoi_de(pk, envoi_pk)
    try:
        services.envoyer(facture, envoi, request.user)
    except ConnecteurReelIndisponible:
        messages.error(request, "Le service d'envoi réel n'est pas configuré : rien n'est "
                                "parti. L'envoi reste confirmé et pourra être réessayé.")
        return redirect("facturation:envoi", pk=facture.pk, envoi_pk=envoi.pk)
    except service_envois.JourSansEnvoi as erreur:
        # Décision du 14/11/2026 : « Pas d'envoi le dimanche : rien n'est parti… ».
        messages.warning(request, str(erreur))
        return redirect("facturation:envoi", pk=facture.pk, envoi_pk=envoi.pk)
    except (service_envois.ErreurEnvoi, ValueError) as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
        return redirect("facturation:envoi", pk=facture.pk, envoi_pk=envoi.pk)
    envoi.refresh_from_db()
    if envoi.statut == StatutEnvoi.ENVOYE:
        suffixe = " (simulation : rien n'a quitté le poste)" if envoi.simule else ""
        messages.success(request, f"Facture {facture.numero} envoyée{suffixe}.")
    elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
        messages.info(request, "Pas de réseau : l'envoi est confirmé et partira au retour "
                               "de la connexion.")
    elif envoi.statut == StatutEnvoi.ECHEC:
        messages.error(request, f"L'envoi a échoué : {envoi.erreur or 'refus du service'}.")
    return redirect(_url_fiche(facture) + "#envois")


@require_POST
def annuler_envoi(request, pk, envoi_pk):
    """Annule un envoi préparé qui n'est pas encore parti (rien n'est supprimé).

    # DÉCISION PROVISOIRE : sans annulation, un envoi préparé vers une adresse devenue
    # fausse resterait « en cours » et bloquerait tout nouvel envoi de la facture.
    """
    facture, envoi = _envoi_de(pk, envoi_pk)
    try:
        service_envois.annuler(envoi, request.user)
    except service_envois.ErreurEnvoi as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, "Envoi annulé : rien n'est parti.")
    return redirect(_url_fiche(facture) + "#envois")


# --- Annulation et feuille de soins --------------------------------------------------------


def _raison_non_annulable(facture: Facture) -> str:
    if facture.statut == StatutFacture.ANNULEE:
        return "Cette facture est déjà annulée."
    if facture.statut == StatutFacture.PAYEE:
        return services.MESSAGE_FACTURE_PAYEE
    if _paiement_recu(facture):
        return services.MESSAGE_PAIEMENT_RECU
    return ""


@require_http_methods(["GET", "POST"])
def annuler(request, pk):
    """« Annuler la facture » (décision D30) : motif obligatoire et case de confirmation.
    La facture garde son numéro ; ses actes reviennent dans « À facturer »."""
    facture = get_object_or_404(Facture.objects.select_related("patient", "destinataire"), pk=pk)
    if not facture.numero:
        raise Http404("Seule une facture émise s'annule ; un brouillon s'abandonne.")
    form = AnnulationForm(request.POST or None, libelle=LIBELLE_ANNULATION)
    erreur, status = "", 200
    if request.method == "POST":
        if not form.is_valid():
            status = 422
        else:
            try:
                services.annuler_facture(facture, form.cleaned_data["motif"], request.user)
            except (services.ErreurFacturation, ValidationError, ValueError) as exc:
                logger.info("annulation refusee facture=%s motif=%s", facture.pk,
                            type(exc).__name__)
                erreur, status = _message_erreur(exc), 409
                facture.refresh_from_db()
            else:
                messages.success(request, (
                    f"Facture {facture.numero} annulée. Ce numéro ne resservira jamais. "
                    "Ses actes sont de nouveau dans « À facturer » : préparez la nouvelle "
                    "facture depuis le tableau."))
                return redirect("facturation:facture", pk=facture.pk)
    raison = _raison_non_annulable(facture)
    return render(request, "facturation/annuler.html", {
        "facture": facture,
        "form": form,
        "erreur": erreur,
        "possible": not raison,
        "raison": raison,
        "onglet": "tableau",
    }, status=status)


@require_POST
def feuille_soins(request, pk):
    facture = get_object_or_404(Facture, pk=pk)
    retour = _url_fiche(facture) + "#feuille-soins"
    if facture.type != TypeFacture.TOTAL:
        messages.error(request, "La feuille de soins papier concerne les factures du montant total.")
        return redirect(retour)
    try:
        services.marquer_feuille_soins(facture, request.POST.get("statut", ""), request.user)
    except (services.ErreurFacturation, ValueError) as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, "Feuille de soins papier : statut enregistré.")
    return redirect(retour)


# --- Attestations de droits ---------------------------------------------------------------

FILTRES_ATTESTATIONS = {
    "en_cours": ("En cours", (StatutAttestation.DEMANDEE, StatutAttestation.RELANCEE)),
    "obtenue": ("Obtenues", (StatutAttestation.OBTENUE,)),
    "non_obtenue": ("Non obtenues", (StatutAttestation.NON_OBTENUE,)),
    "toutes": ("Toutes", None),
}


def facture_a_basculer(demande: DemandeAttestation) -> Facture | None:
    """Facture du montant total, émise ou envoyée et non payée, de l'acte de la demande :
    celle qu'une bascule vers l'Assurance Maladie annulerait."""
    creance = (
        Creance.objects.filter(acte_id=demande.acte_id, debiteur=Debiteur.PAYEUR,
                               facture__type=TypeFacture.TOTAL,
                               facture__statut__in=STATUTS_ANNULABLES)
        .select_related("facture").order_by("-pk").first()
    )
    return creance.facture if creance else None


def _facture_numerotee(demande: DemandeAttestation) -> Facture | None:
    creance = (
        Creance.objects.filter(acte_id=demande.acte_id, debiteur=Debiteur.PAYEUR)
        .exclude(facture__numero="").exclude(facture__isnull=True)
        .select_related("facture").order_by("-pk").first()
    )
    return creance.facture if creance else None


@require_GET
def attestations(request):
    cle = request.GET.get("statut", "en_cours")
    if cle not in FILTRES_ATTESTATIONS:
        cle = "en_cours"
    statuts = FILTRES_ATTESTATIONS[cle][1]
    demandes = DemandeAttestation.objects.select_related("acte__patient", "payeur")
    if statuts:
        demandes = demandes.filter(statut__in=statuts)
    lignes = []
    for demande in demandes.order_by("-demandee_le", "-pk"):
        a_basculer = facture_a_basculer(demande)
        lignes.append({
            "demande": demande,
            "facture": _facture_numerotee(demande),
            "bascule_possible": demande.statut == StatutAttestation.OBTENUE
            and a_basculer is not None and demande.acte.attestation_droits,
            "url_patient": _url_ou_vide("referentiels:patient", demande.acte.patient_id),
            "url_acte": _url_ou_vide("actes:acte", demande.acte_id),
        })
    return render(request, "facturation/attestations.html", {
        "lignes": lignes,
        "filtre": cle,
        "filtres": [(k, v[0]) for k, v in FILTRES_ATTESTATIONS.items()],
        "onglet": "attestations",
    })


def _retour_attestations(request) -> str:
    statut = request.POST.get("filtre", "")
    base = reverse("facturation:attestations")
    return f"{base}?statut={statut}" if statut in FILTRES_ATTESTATIONS else base


@require_POST
def attestation_relancee(request, pk):
    demande = get_object_or_404(DemandeAttestation, pk=pk)
    try:
        demande = services.relancer_attestation(demande, request.user)
    except services.ErreurFacturation as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, f"Relance notée ({demande.nombre_relances}).")
    return redirect(_retour_attestations(request))


@require_POST
def attestation_non_obtenue(request, pk):
    demande = get_object_or_404(DemandeAttestation, pk=pk)
    try:
        services.attestation_non_obtenue(demande, request.user)
    except services.ErreurFacturation as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, "Attestation notée « non obtenue ».")
    return redirect(_retour_attestations(request))


@require_POST
def attestation_obtenue(request, pk):
    """Enregistre l'attestation ; si l'acte est sur une facture totale non payée, la
    bascule est seulement PROPOSÉE (page de confirmation), jamais faite ici."""
    demande = get_object_or_404(DemandeAttestation, pk=pk)
    try:
        resultat = services.attestation_obtenue(demande, request.user)
    except (services.ErreurFacturation, ValidationError) as erreur:
        messages.error(request, _message_erreur(erreur))
        return redirect(_retour_attestations(request))
    if resultat.bascule_possible:
        messages.info(request, "Attestation enregistrée. L'acte est déjà sur une facture du "
                               "montant total : la bascule vers l'Assurance Maladie vous est "
                               "proposée ci-dessous.")
        return redirect("facturation:bascule", pk=demande.pk)
    if resultat.acte_facture:
        messages.success(request, "Attestation enregistrée. La facture est déjà payée : "
                                  "aucune bascule n'est proposée.")
    else:
        messages.success(request, f"Attestation enregistrée : l'acte passe en circuit "
                                  f"{resultat.circuit or '?'}.")
    return redirect(_retour_attestations(request))


@require_http_methods(["GET", "POST"])
def bascule(request, pk):
    demande = get_object_or_404(DemandeAttestation.objects.select_related("acte__patient"), pk=pk)
    facture = facture_a_basculer(demande)
    if demande.statut != StatutAttestation.OBTENUE or facture is None \
            or not demande.acte.attestation_droits:
        messages.info(request, "Aucune bascule n'est possible pour cette demande.")
        return redirect("facturation:attestations")
    form = ConfirmationForm(request.POST or None, libelle=LIBELLE_BASCULE)
    erreur, status = "", 200
    if request.method == "POST":
        if not form.is_valid():
            status = 422
        else:
            try:
                services.basculer_apres_attestation(demande, request.user)
            except (services.ErreurFacturation, ValidationError, ValueError) as exc:
                logger.info("bascule refusee demande=%s motif=%s", demande.pk,
                            type(exc).__name__)
                erreur, status = _message_erreur(exc), 409
            else:
                messages.success(request, (
                    f"Bascule faite : la facture {facture.numero} est annulée (son numéro "
                    "ne resservira jamais). Les nouvelles sommes à facturer de l'acte "
                    "apparaissent ci-dessous."))
                return redirect(reverse("facturation:tableau") + "#a-facturer")
    return render(request, "facturation/bascule.html", {
        "demande": demande,
        "facture": facture,
        "form": form,
        "erreur": erreur,
        "onglet": "attestations",
    }, status=status)


# --- Créances (lecture seule) ---------------------------------------------------------------


def prochaine_action(creance: Creance, en_attente_reseau: set[int]) -> str:
    """Prochaine action d'une créance ouverte, en clair (brief §6.6)."""
    if creance.debiteur == Debiteur.CPAM:
        return "Paiement CPAM attendu"
    facture = creance.facture
    if facture is None or facture.statut == StatutFacture.BROUILLON:
        if creance.debiteur == Debiteur.ETABLISSEMENT:
            return "Facture d'établissement à préparer"
        return "À facturer"
    if facture.statut == StatutFacture.EMISE:
        if facture.pk in en_attente_reseau:
            return "Envoi en attente du réseau"
        return "Facture à envoyer"
    if facture.statut == StatutFacture.ENVOYEE:
        return "En attente de paiement"
    return facture.get_statut_display()


@require_GET
def creances(request):
    ouvertes = list(
        Creance.objects.filter(statut=StatutCreance.OUVERTE)
        .select_related("patient", "payeur", "acte", "facture")
    )
    en_attente = set(
        Envoi.objects.filter(objet_type=Facture._meta.label_lower,
                             statut=StatutEnvoi.EN_ATTENTE_RESEAU)
        .values_list("objet_id", flat=True)
    )
    groupes = []
    for debiteur, libelle in Debiteur.choices:
        membres = [c for c in ouvertes if c.debiteur == debiteur]
        lignes = [
            {
                "creance": c,
                "anciennete": c.anciennete(),
                "action": prochaine_action(c, en_attente),
                "url": _url_fiche(c.facture) if c.facture_id and c.facture.numero
                else _url_ou_vide("actes:acte", c.acte_id),
            }
            for c in membres
        ]
        lignes.sort(key=lambda l: (-l["anciennete"], l["creance"].pk))
        groupes.append({
            "debiteur": debiteur,
            "libelle": libelle,
            "lignes": lignes,
            "total": sum((Decimal(c.montant) for c in membres), ZERO),
        })
    return render(request, "facturation/creances.html", {
        "groupes": groupes,
        "onglet": "creances",
    })


# --- Paramètres -------------------------------------------------------------------------------


@require_GET
def parametres(request):
    compteurs = dict(Compteur.objects.values_list("serie", "dernier_numero"))
    return render(request, "facturation/parametres.html", {
        "parametres": ParametresFacturation.charger(),
        "serie_factures_commencee": bool(compteurs.get(SerieNumero.FACTURE)),
        "prochaine_facture": apercu_suivant(SerieNumero.FACTURE),
        "logo": logo_factures.en_donnees(ParametresFacturation.charger()),
        "onglet": "parametres",
    })


@require_POST
def logo(request):
    """Logo des factures d'établissement : image déposée, ou ``action=enlever``."""
    from apps.bilans.signature import TAILLE_MAX, ImageInvalide

    retour = redirect(reverse("facturation:parametres") + "#presentation")
    if request.POST.get("action") == "enlever":
        logo_factures.retirer(request.user)
        messages.info(request, "Le logo ne sera plus imprimé. L'image reste archivée.")
        return retour
    fichier = request.FILES.get("image")
    if fichier is None:
        messages.error(request, "Choisissez d'abord l'image du logo.")
    elif fichier.size > TAILLE_MAX:
        messages.error(request, "Image trop lourde : 2 Mo au plus.")
    else:
        try:
            logo_factures.deposer(fichier.read(), request.user)
        except ImageInvalide as erreur:
            messages.error(request, f"Image refusée : {erreur}")
        else:
            messages.success(request, "Logo enregistré : il s'imprimera sur les factures "
                                      "d'établissement.")
    return retour


# --- Factures d'établissement (lot 6) ----------------------------------------------------------


def mois_precedent(aujourd_hui: date) -> tuple[date, date]:
    """Premier et dernier jour du mois précédent : période proposée par défaut."""
    fin = aujourd_hui.replace(day=1) - timedelta(days=1)
    return fin.replace(day=1), fin


def mois_courant(aujourd_hui: date) -> tuple[date, date]:
    debut = aujourd_hui.replace(day=1)
    suivant = (debut + timedelta(days=32)).replace(day=1)
    return debut, suivant - timedelta(days=1)


def _formulaire_periode(source) -> PeriodeEtablissementForm:
    debut, fin = mois_precedent(horloge.aujourdhui())
    donnees = {"debut": debut.isoformat(), "fin": fin.isoformat()}
    donnees.update({k: v for k, v in source.items() if k in ("lieu", "debut", "fin") and v})
    return PeriodeEtablissementForm(donnees, lieux=service_etablissements.lieux_en_dotation())


def _url_etablissements(lieu_id, debut: date, fin: date, ancre: str = "") -> str:
    url = reverse("facturation:etablissements") + "?" + urlencode({
        "lieu": lieu_id or "", "debut": debut.isoformat(), "fin": fin.isoformat(),
    })
    return url + (f"#{ancre}" if ancre else "")


def _raccourcis_periode(lieu_id) -> list[tuple[str, str]]:
    aujourd_hui = horloge.aujourdhui()
    return [
        ("Mois précédent", _url_etablissements(lieu_id, *mois_precedent(aujourd_hui))),
        ("Mois en cours", _url_etablissements(lieu_id, *mois_courant(aujourd_hui))),
    ]


@require_GET
def etablissements(request):
    """Actes à facturer à un établissement en dotation globale, pour une période (mois
    précédent par défaut) ; brouillons de la période ; factures émises du lieu."""
    form = _formulaire_periode(request.GET)
    contexte = {"form": form, "onglet": "etablissements", "lieu": None, "lieux": None,
                "raccourcis": _raccourcis_periode(request.GET.get("lieu"))}
    if form.is_valid():
        lieu, debut, fin = (form.cleaned_data["lieu"], form.cleaned_data["debut"],
                            form.cleaned_data["fin"])
        contexte.update(debut=debut, fin=fin, periode_texte=periode_fr(debut, fin))
        if lieu is None:
            contexte["lieux"] = [
                {"lieu": l, "url": _url_etablissements(l.pk, debut, fin),
                 "nombre": service_etablissements.actes_a_facturer(l, debut, fin).count(),
                 "mode": l.get_mode_facturation_display()}
                for l in service_etablissements.lieux_en_dotation()
            ]
        else:
            groupes, a_rattacher = service_etablissements.resume_a_facturer(lieu, debut, fin)
            brouillons = list(service_etablissements.brouillons_de(lieu, debut, fin))
            for brouillon in brouillons:
                brouillon.periode_ouverte = not services.periode_close(brouillon)
            contexte.update(
                lieu=lieu,
                url_lieu=_url_ou_vide("referentiels:lieu", lieu.pk),
                groupes=groupes,
                a_rattacher=a_rattacher,
                total_general=sum((g.total for g in groupes), ZERO),
                brouillons=brouillons,
                periode_ouverte=fin >= horloge.aujourdhui(),
                emises=list(
                    Facture.objects.filter(type=TypeFacture.ETABLISSEMENT, lieu=lieu)
                    .exclude(numero="").select_related("entite", "patient")
                    .order_by("-date_emission", "-pk")[:FACTURES_PAR_PAGE]
                ),
            )
    return render(request, "facturation/etablissements.html", contexte,
                  status=200 if form.is_valid() else 422)


@require_POST
def preparer_etablissement(request):
    """Regroupe les actes du lieu et de la période en brouillons (sans numéro). Idempotent."""
    form = _formulaire_periode(request.POST)
    if not form.is_valid() or form.cleaned_data["lieu"] is None:
        messages.error(request, "Choisissez un établissement en dotation globale et une "
                                "période valide.")
        return redirect("facturation:etablissements")
    lieu, debut, fin = (form.cleaned_data["lieu"], form.cleaned_data["debut"],
                        form.cleaned_data["fin"])
    try:
        brouillons = service_etablissements.preparer_brouillons_etablissement(lieu, debut, fin)
    except (services.ErreurFacturation, ValueError) as erreur:
        messages.error(request, f"Préparation impossible : {_message_erreur(erreur)}")
    else:
        n = len(brouillons)
        if n:
            messages.success(request, f"{n} brouillon{'s' if n > 1 else ''} de facture "
                                      f"d'établissement prêt{'s' if n > 1 else ''} : ouvrez "
                                      "l'aperçu pour émettre.")
        else:
            messages.info(request, "Aucun acte à facturer pour ce lieu et cette période.")
    return redirect(_url_etablissements(lieu.pk, debut, fin, "brouillons"))
