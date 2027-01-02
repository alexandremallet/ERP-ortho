"""Suite du bilan, en bas de sa page : la facture (décision D150) et la demande
d'ordonnance au médecin (décision D151), sans changer d'écran.

Ces blocs n'ont aucune règle propre : ils appellent les services de la facturation et des
ordonnances. Afficher la page n'écrit rien. Rien ne part sans un clic fait devant le
document et le message affichés.
"""
import calendar
import logging

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    CircuitFacturation,
    EtatOrdonnance,
    Realisation,
)
from apps.documents import envois as service_envois
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.documents.pdf import ErreurPDF
from apps.documents.stockage import DocumentAltere
from apps.socle import horloge
from connecteurs import registre
from connecteurs.base import ConnecteurReelIndisponible

from . import services
from .models import Bilan

logger = logging.getLogger("ortho.bilans")


def _retour(bilan: Bilan, ancre: str):
    return redirect(reverse("bilans:bilan", args=[bilan.pk]) + f"#{ancre}")


def _acte(bilan: Bilan) -> Acte:
    return Acte.objects.select_related(
        "patient__prescripteur_habituel", "patient__medecin_traitant", "prescripteur",
        "visite__lieu", "nomenclature").get(pk=bilan.acte_id)


@require_POST
def fait_hors_logiciel(request, pk):
    """Bilan rédigé et envoyé avant ou sans le logiciel (décision D153)."""
    bilan = get_object_or_404(Bilan, pk=pk)
    try:
        services.noter_fait_hors_logiciel(bilan, request.user)
    except services.ErreurBilan as erreur:
        messages.error(request, str(erreur))
        return _retour(bilan, "envois")
    messages.success(request, "Noté : ce bilan est déjà fait et envoyé. Vous pouvez "
                              "préparer sa facture ci-dessous.")
    return _retour(bilan, "facture")


# --- Facture --------------------------------------------------------------------------------


def _creance(acte: Acte):
    from apps.facturation.models import Creance, Debiteur, StatutCreance

    return (Creance.objects.filter(acte=acte, debiteur__in=(Debiteur.PAYEUR,
                                                             Debiteur.ETABLISSEMENT))
            .exclude(statut=StatutCreance.ANNULEE).select_related("facture").order_by("-pk")
            .first())


def _facture_de(acte: Acte):
    """La facture de l'acte (brouillon compris), ou None."""
    from apps.facturation.models import Facture

    creance = _creance(acte)
    if creance is None or creance.facture_id is None:
        return None
    return Facture.objects.select_related("patient", "destinataire", "document", "lieu",
                                          "entite").get(pk=creance.facture_id)


def _adresse_facture(facture) -> str:
    """Où la facture partira : la règle de ``facturation.services.preparer_envoi``."""
    from apps.facturation import etablissements

    if facture.est_etablissement:
        return etablissements.adresse_facturation(facture) or ""
    contact = facture.destinataire
    if contact is None:
        return ""
    if contact.email:
        return contact.email
    if contact.a_adresse_postale:
        return service_envois.adresse_postale_du_contact(contact).en_texte()
    return ""


def _jour_sans_envoi() -> str:
    from apps.facturation.models import Facture

    prochain = service_envois.prochain_jour_d_envoi(Envoi(objet_type=Facture._meta.label_lower))
    if prochain is None:
        return ""
    return service_envois.message_jour_sans_envoi(horloge.aujourdhui(), prochain,
                                                  automatique=False)


def _raison_sans_facture(acte: Acte) -> str:
    if acte.realisation != Realisation.REALISE:
        return "La facture se prépare une fois l'acte réalisé."
    if acte.circuit == CircuitFacturation.E:
        return ("Facture en attente : l'ordonnance ou l'ALD reste à préciser. Demandez "
                "l'ordonnance au médecin ci-dessous.")
    if acte.circuit == CircuitFacturation.B:
        return ("L'établissement reçoit une seule facture par mois, pour tous ses patients : "
                "elle se prépare dans Facturation, écran Établissements.")
    if acte.circuit == CircuitFacturation.C:
        return ("Pris en charge en entier par l'Assurance Maladie (ALD) : aucune facture à "
                "envoyer au patient.")
    return "Rien à facturer pour cet acte pour l'instant."


def contexte_facture(bilan: Bilan) -> dict:
    from apps.facturation import services as facturation
    from apps.facturation.models import StatutFacture

    acte = _acte(bilan)
    creance = _creance(acte)
    facture = _facture_de(acte)
    contexte = {"bilan": bilan, "acte": acte, "facture": facture,
                "jour_sans_envoi": _jour_sans_envoi(),
                "url_patient": reverse("referentiels:patient", args=[acte.patient_id])}
    if facture is None:
        contexte["preparable"] = (creance is not None
                                  and acte.circuit != CircuitFacturation.B)
        contexte["raison"] = "" if contexte["preparable"] else _raison_sans_facture(acte)
        return contexte
    contexte["adresse"] = _adresse_facture(facture)
    contexte["simulation"] = registre.simulation_active(
        CanalEnvoi.EMAIL if "@" in contexte["adresse"] else CanalEnvoi.COURRIER_SIMPLE)
    contexte["sans_payeur"] = facture.destinataire_id is None and not facture.est_etablissement
    contexte["autres_actes"] = facture.creances.exclude(acte=acte).count()
    if facture.est_etablissement:
        from apps.facturation import justificatifs

        contexte["justificatifs"] = justificatifs.contexte(facture)
        contexte["papier"] = facture.lieu.facture_papier
    if facture.est_brouillon:
        contexte["html"] = facturation.rendre_html(facture)
        if contexte["adresse"]:
            try:
                contexte["message"] = facturation.message_previsionnel(facture)
            except ValueError as erreur:
                contexte["message_impossible"] = str(erreur)
        return contexte
    envoi = (facturation.envois_de(facture)
             .filter(statut__in=(StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME,
                                 StatutEnvoi.EN_ATTENTE_RESEAU)).order_by("pk").first())
    contexte["envoi"] = envoi
    contexte["apercu"] = service_envois.apercu(envoi) if envoi is not None else None
    contexte["a_envoyer"] = facture.statut == StatutFacture.EMISE
    return contexte


def _preparer_facture(acte: Acte) -> None:
    """Brouillon de la facture de l'acte (idempotent). Établissement : facture par patient
    du mois de l'acte, la même que celle de l'écran « Établissements »."""
    from apps.facturation import etablissements
    from apps.facturation import services as facturation

    if acte.circuit == CircuitFacturation.A:
        fin = calendar.monthrange(acte.date.year, acte.date.month)[1]
        etablissements.preparer_brouillons_etablissement(
            acte.visite.lieu, acte.date.replace(day=1), acte.date.replace(day=fin))
    else:
        facturation.preparer_brouillons(acte.patient)


def _expedier_facture(request, facture) -> None:
    from apps.facturation import services as facturation

    envoi = facturation.preparer_envoi(facture)
    if envoi is None:
        messages.warning(request, f"Facture {facture.numero} enregistrée, mais pas envoyée : "
                                  "aucune adresse connue.")
        return
    facturation.envoyer(facture, envoi, request.user)
    envoi.refresh_from_db()
    if envoi.statut == StatutEnvoi.ENVOYE:
        suffixe = " (simulation : rien n'a quitté le poste)" if envoi.simule else ""
        messages.success(request, f"Facture {facture.numero} envoyée{suffixe}.")
    elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
        messages.info(request, f"Facture {facture.numero} : pas de réseau, elle partira au "
                               "retour de la connexion.")
    else:
        messages.error(request, f"Facture {facture.numero} : l'envoi a échoué "
                                f"({envoi.erreur or 'refus du service'}).")


@require_POST
def facture(request, pk):
    """``preparer`` : le brouillon s'affiche, rien ne part. ``envoyer`` : la facture relue
    reçoit son numéro et part. ``imprimer`` (établissement) : elle reçoit son numéro et se
    télécharge avec les ordonnances, rien ne part."""
    from apps.facturation import justificatifs
    from apps.facturation import services as facturation
    from apps.facturation.views import generateur_pdf

    bilan = get_object_or_404(Bilan, pk=pk)
    acte = _acte(bilan)
    retour = _retour(bilan, "facture")
    actuelle = _facture_de(acte)
    try:
        action = request.POST.get("action")
        if action not in ("envoyer", "imprimer"):
            if actuelle is None or actuelle.est_brouillon:
                if _creance(acte) is None or acte.circuit == CircuitFacturation.B:
                    messages.info(request, _raison_sans_facture(acte))
                else:
                    _preparer_facture(acte)
            return retour
        if actuelle is None or str(actuelle.pk) != request.POST.get("facture"):
            messages.error(request, "La facture a changé depuis l'affichage : relisez-la. "
                                    "Rien n'est parti.")
            return retour
        if not actuelle.est_brouillon:
            # Double clic ou page restée ouverte : jamais deux envois de la même facture.
            messages.info(request, f"La facture {actuelle.numero} est déjà enregistrée : "
                                   "voyez son état ci-dessous.")
            return retour
        if action == "envoyer":
            if request.POST.get("adresse", "").split() != _adresse_facture(actuelle).split():
                messages.error(request, "L'adresse du destinataire a changé : vérifiez-la. "
                                        "Rien n'est parti.")
                return retour
            if not _adresse_facture(actuelle):
                messages.error(request, "Aucune adresse connue pour le destinataire : rien n'est "
                                        "parti.")
                return retour
            jour = _jour_sans_envoi()
            if jour:
                messages.warning(request, jour)
                return retour
            if actuelle.est_etablissement:
                justificatifs.verifier_envoi(actuelle)  # avant de prendre un numéro
        elif not actuelle.est_etablissement:
            return retour
        if request.POST.get("confirmation") != "oui":
            messages.error(request, "Cochez « J'ai relu la facture » d'abord.")
            return retour
        try:
            actuelle = facturation.emettre(actuelle, request.user,
                                           generer_pdf=generateur_pdf())
        except facturation.BrouillonPerime:
            _preparer_facture(acte)
            messages.warning(request, "L'acte a changé depuis la préparation : la facture "
                                      "a été refaite, relisez-la. Rien n'est parti.")
            return retour
        if action == "imprimer":
            messages.success(request, f"Facture {actuelle.numero} prête : téléchargez-la pour "
                                      "l'imprimer.")
        else:
            _expedier_facture(request, actuelle)
    except ConnecteurReelIndisponible:
        messages.error(request, "Le service d'envoi n'est pas configuré : rien n'est parti. "
                                "La facture est prête, vous pourrez réessayer.")
    except (facturation.ErreurFacturation, service_envois.ErreurEnvoi, ErreurPDF,
            DocumentAltere, ValidationError, OSError, ValueError) as erreur:
        logger.info("suite facture bilan=%s motif=%s", bilan.pk, type(erreur).__name__)
        texte = " ".join(erreur.messages) if isinstance(erreur, ValidationError) else str(erreur)
        messages.error(request, f"Facture non envoyée : {texte}")
    return retour


# --- Ordonnance -----------------------------------------------------------------------------


def contexte_ordonnance(bilan: Bilan) -> dict:
    from apps.ordonnances import demandes
    from apps.ordonnances.models import PointDemande, StatutDemande, Verdict
    from apps.ordonnances.services import ordonnance_courante

    acte = _acte(bilan)
    ordonnance = ordonnance_courante(acte)
    point = (PointDemande.objects.filter(acte=acte, actif=True)
             .select_related("demande__medecin", "demande__envoi").first())
    contexte = {"bilan": bilan, "acte": acte, "ordonnance": ordonnance, "point": point,
                "url_patient": reverse("referentiels:patient", args=[acte.patient_id])}
    if point is not None:
        demande = point.demande
        envoi = demande.envoi
        contexte.update({
            "demande": demande, "medecin": demande.medecin, "envoi": envoi,
            "autres_patients": demande.points.filter(actif=True)
            .filter(~Q(patient=acte.patient)).count(),
            "partie": demande.statut != StatutDemande.A_ENVOYER,
            "a_refaire": envoi is None or envoi.statut in (StatutEnvoi.ANNULE,
                                                           StatutEnvoi.ECHEC),
            "sans_canal": demandes.canal_pour(demande.medecin) is None,
            "apercu": service_envois.apercu(envoi) if envoi is not None else None,
        })
        return contexte
    if acte.base_prise_en_charge != BasePriseEnCharge.ORDONNANCE:
        contexte["raison"] = ("Acte noté en accès direct : pas d'ordonnance à demander. S'il "
                              "en faut une, changez-le sur la page de l'acte.")
        contexte["url_acte"] = reverse("actes:acte", args=[acte.pk])
    elif ordonnance is not None and ordonnance.verdict == Verdict.A_CONTROLER:
        contexte["raison"] = "Une ordonnance est enregistrée : contrôlez-la d'abord."
        contexte["url_ordonnance"] = reverse("ordonnances:fiche", args=[ordonnance.pk])
    elif acte.etat_ordonnance == EtatOrdonnance.CONFORME:
        contexte["raison"] = "Ordonnance conforme : rien à demander au médecin."
    else:
        contexte["medecin"] = demandes.medecin_de(acte, ordonnance) or bilan.destinataire
        contexte["correction"] = ordonnance is not None
        contexte["demandable"] = contexte["medecin"] is not None
    return contexte


@require_POST
def ordonnance(request, pk):
    """Prépare le courrier au médecin et son envoi, puis l'affiche : rien ne part. La
    confirmation est celle de l'écran des demandes (``ordonnances:confirmer_envoi``)."""
    from apps.ordonnances import demandes

    bilan = get_object_or_404(Bilan.objects.select_related("destinataire"), pk=pk)
    try:
        demande = demandes.preparer_demande_de_l_acte(
            _acte(bilan), request.user, medecin_defaut=bilan.destinataire)
        if demande.statut == "a_envoyer" and demandes.preparer_envoi(demande,
                                                                     request.user) is None:
            messages.warning(request, "Aucune adresse connue pour ce médecin : rien n'est "
                                      "parti. Ajoutez son e-mail ou son adresse.")
    except (ErreurPDF, DocumentAltere, service_envois.ErreurEnvoi, OSError,
            ValueError) as erreur:
        logger.info("suite ordonnance bilan=%s motif=%s", bilan.pk, type(erreur).__name__)
        messages.error(request, f"Demande non préparée : {erreur}")
    return _retour(bilan, "ordonnance")
