"""Demandes aux médecins : un seul courrier par médecin, son envoi, son suivi et la
réception des réponses (brief §6.3 « Un seul courrier par médecin », « Contenu du
courrier », « Envoi », « Numéro ADELI manquant », « Suivi », « Réception » ; §6.11
« Tâche d'appel », « Médecins à appeler » ; §7 contrôle des ordonnances, règle 5 ;
annexe G).

Aucun texte de courrier n'est construit ici : ``regles.demandes_medecin.composer_courrier``
reçoit les faits et le modèle de courrier des paramètres. C'est lui qui garantit
qu'aucun courrier ne demande de dater une ordonnance d'un autre jour que celui où le
médecin la rédige.

Rien ne part sans aperçu ni confirmation : ``apps.documents.envois.preparer`` rend un
envoi « à confirmer ». L'application PROPOSE la facture totale au payeur après le second
délai ; elle ne bascule jamais seule (``basculer_vers_payeur`` exige un utilisateur).
Un acte dont l'ordonnance de régularisation est reçue mais pas encore recevable (datée
après l'acte, la CPAM n'ayant pas répondu) garde la même issue : la facture totale lui
est proposée (``actions_dues``), et le changement du paramètre le débloque
(``services.recontroler_apres_changement_de_parametre``).
"""
from __future__ import annotations

import base64
import logging
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.module_loading import import_string

from apps.actes import services as services_actes
from apps.actes.models import Acte, BasePriseEnCharge, CircuitFacturation, Realisation
from apps.documents import envois, personnalisation
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi, TypeDocument
from apps.documents.pdf import ErreurPDF
from apps.documents.stockage import DocumentAltere, ouvrir, ranger
from apps.referentiels import annuaire
from apps.referentiels.models import ALD, Contact, Patient, TypeLieu
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import ParametresCabinet, Tache
from regles import demandes_medecin as regles_demandes
from regles.demandes_medecin import ActionDemande, CanalMedecin, Courrier, PointPatient
from regles.ordonnances import NonConformite

from . import services
from .models import (
    CANAUX_ORDRE_POSSIBLES,
    DemandeMedecin,
    Ordonnance,
    ParametresOrdonnances,
    PointDemande,
    Resolution,
    STATUTS_OUVERTS,
    STATUTS_PARTIS,
    StatutDemande,
    Verdict,
)

logger = logging.getLogger("ortho.ordonnances")

SIGNAL_DOMICILE = "etablissement_domicile"

# Moyen de contact d'un médecin → canal d'envoi (apps.documents). Le courrier postal part
# en courrier simple, le courrier composé étant imprimé en PDF.
CANAL_ENVOI = {
    CanalMedecin.EMAIL: CanalEnvoi.EMAIL,
    CanalMedecin.APICRYPT: CanalEnvoi.APICRYPT,
    CanalMedecin.MSSANTE: CanalEnvoi.MSSANTE,
    CanalMedecin.COURRIER: CanalEnvoi.COURRIER_SIMPLE,
}
# Aucune intégration Apicrypt ni MSSanté aujourd'hui (brief §9) : l'application prépare
# le message, l'utilisatrice l'envoie depuis sa messagerie puis le note d'un clic.
CANAUX_ENVOI_MANUEL = (CanalEnvoi.APICRYPT, CanalEnvoi.MSSANTE)
GABARIT_COURRIER_PDF = "ordonnances/pdf/courrier.html"

_ENVOI_EN_COURS = (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU,
                   StatutEnvoi.ENVOYE)


class ParametresIncomplets(ValueError):
    """Une donnée du cabinet manque pour composer le courrier (signature)."""


class DemandeInvalide(ValueError):
    """Opération impossible dans l'état de la demande ou du point."""


@dataclass(frozen=True)
class ActionDue:
    """Action proposée pour une demande par ``regles.demandes_medecin.suivi``, ou pour
    un acte en attente de la décision de la CPAM (``acte`` renseigné ; ``demande`` : la
    demande close à laquelle répondait l'ordonnance de régularisation, ou None)."""

    demande: DemandeMedecin | None
    action: ActionDemande
    date_due: date | None
    envoi: Envoi | None = None
    tache: Tache | None = None
    acte: Acte | None = None

    @property
    def attente_cpam(self) -> bool:
        return self.acte is not None


# --- Clés des tâches (libellés : nom du médecin, jamais de patient) -----------------------


def cle_appel(medecin_id: int) -> str:
    return f"appel:medecin:{medecin_id}"


def cle_valider(demande_id: int) -> str:
    return f"demande:{demande_id}:valider"


def cle_relance(demande_id: int) -> str:
    return f"demande:{demande_id}:relance"


def cle_decision(demande_id: int) -> str:
    return f"demande:{demande_id}:decision"


def cle_prescripteur(acte_id: int) -> str:
    return f"ordonnance:acte:{acte_id}:prescripteur"


def cle_acte_prevu(ordonnance_id: int) -> str:
    return f"ordonnance:{ordonnance_id}:acte_prevu"


# --- Outils ------------------------------------------------------------------------------


def _date_locale(instant) -> date | None:
    return timezone.localdate(instant) if instant is not None else None


def _recharger(demande: DemandeMedecin) -> DemandeMedecin:
    return DemandeMedecin.objects.select_related("medecin", "envoi", "envoi_relance",
                                                  "tache_appel").get(pk=demande.pk)


def _annuler_envoi_perime(envoi: Envoi | None, utilisateur=None, *, motif: str) -> None:
    """Annule un envoi encore « à confirmer » dont le courrier n'est plus à jour.

    Avec un utilisateur : ``apps.documents.envois.annuler``. Sans utilisateur (signal
    d'une fiche médecin modifiée) : # DÉCISION PROVISOIRE — passage direct au statut
    « annulé », tracé au journal ; ``envois.annuler`` exige un utilisateur identifié.
    Rien n'était parti : seul un envoi « à confirmer » est annulé ainsi.
    """
    if envoi is None:
        return
    envoi = Envoi.objects.get(pk=envoi.pk)
    if envoi.statut != StatutEnvoi.A_CONFIRMER:
        return
    if utilisateur is not None:
        envois.annuler(envoi, utilisateur)
        return
    envoi.statut = StatutEnvoi.ANNULE
    envoi.save(update_fields=["statut"])
    tracer("envoi_annule", envoi, canal=envoi.canal, motif=motif)


def _signature() -> str:
    cabinet = ParametresCabinet.charger()
    signature = (cabinet.signature_comptes_rendus or "").strip()
    if not signature:
        signature = " ".join(p for p in (cabinet.prenom.strip(), cabinet.nom.strip()) if p)
    if not signature:
        raise ParametresIncomplets(
            "Paramètres du cabinet incomplets : nom ou signature à renseigner."
        )
    return signature


def medecin_de(acte: Acte, ordonnance: Ordonnance | None = None) -> Contact | None:
    """Destinataire de la demande : prescripteur de l'acte, à défaut celui de
    l'ordonnance, à défaut le prescripteur habituel, à défaut le médecin traitant.

    # DÉCISION PROVISOIRE : le prescripteur de l'ordonnance passe avant les médecins de
    # la fiche patient (c'est lui qui corrige son ordonnance).
    """
    patient = acte.patient
    return (
        acte.prescripteur
        or (ordonnance.prescripteur if ordonnance is not None else None)
        or patient.prescripteur_habituel
        or patient.medecin_traitant
    )


def _medecin_sans_acte(ordonnance: Ordonnance) -> Contact | None:
    patient = ordonnance.patient
    return ordonnance.prescripteur or patient.prescripteur_habituel or patient.medecin_traitant


def ordre_par_defaut(parametres: ParametresOrdonnances | None = None) -> list[str]:
    """Ordre par défaut des moyens de contact (paramètres), complété des moyens qu'il ne
    cite pas, dans l'ordre de la décision D22 (e-mail, Apicrypt, MSSanté, courrier)."""
    parametres = parametres or ParametresOrdonnances.charger()
    ordre = [c for c in (parametres.ordre_canaux or []) if c in CANAUX_ORDRE_POSSIBLES]
    return ordre + [c for c in CANAUX_ORDRE_POSSIBLES if c not in ordre]


def adresses_disponibles(medecin: Contact) -> frozenset[CanalMedecin]:
    """Moyens de contact pour lesquels la fiche du médecin a une adresse : e-mail,
    Apicrypt, MSSanté, adresse postale complète (rue, code postal, ville)."""
    disponibles = set()
    if (medecin.email or "").strip():
        disponibles.add(CanalMedecin.EMAIL)
    if (medecin.adresse_apicrypt or "").strip():
        disponibles.add(CanalMedecin.APICRYPT)
    if (medecin.adresse_mssante or "").strip():
        disponibles.add(CanalMedecin.MSSANTE)
    if envois.adresse_postale_du_contact(medecin) is not None:
        disponibles.add(CanalMedecin.COURRIER)
    return frozenset(disponibles)


def ordre_du_medecin(medecin: Contact, parametres: ParametresOrdonnances | None = None
                     ) -> tuple[CanalMedecin, ...]:
    """Ordre de préférence propre à la fiche du médecin (décision D22), complété par
    l'ordre par défaut des paramètres. Le téléphone n'est pas un moyen d'envoi."""
    valeurs = {c.value for c in CanalMedecin}
    ordre = medecin.canaux_ordonnes(ordre_par_defaut(parametres))
    return tuple(CanalMedecin(c) for c in ordre if c in valeurs)


def canal_pour(medecin: Contact, parametres: ParametresOrdonnances | None = None) -> CanalMedecin | None:
    """Moyen d'envoi du courrier (§6.3 Envoi, décision D22) : le premier moyen de l'ordre
    du médecin pour lequel sa fiche a une adresse (``regles.demandes_medecin.choisir_canal``).
    None : aucune adresse ; une tâche d'appel au secrétariat est ouverte."""
    return regles_demandes.choisir_canal(
        canal_prefere=None,
        adresses_disponibles=adresses_disponibles(medecin),
        ordre_par_defaut=ordre_du_medecin(medecin, parametres),
    )


def joignable(medecin: Contact) -> bool:
    return canal_pour(medecin) is not None


def proposition_annuaire(medecin: Contact) -> annuaire.PropositionAnnuaire:
    """Proposition de l'Annuaire Santé local pour la fiche d'appel (homonymes compris).
    Annuaire absent ou illisible : proposition « absent », sans erreur."""
    try:
        return annuaire.proposer(medecin)
    except (annuaire.ErreurAnnuaire, sqlite3.Error, OSError) as erreur:
        logger.warning("annuaire medecin=%s erreur=%s", medecin.pk, type(erreur).__name__)
        return annuaire.PropositionAnnuaire(annuaire.ETAT_ABSENT)


def rechercher_adresse_annuaire(medecin: Contact) -> annuaire.FicheAnnuaire | None:
    """Recherche du médecin dans l'Annuaire Santé téléchargé, interrogé en local (brief
    §6.3 Envoi, §9) : par son RPPS s'il est connu, sinon par nom + prénom et seulement
    s'il n'y a qu'un résultat. Rend la fiche trouvée (RPPS, sites, téléphones, adresses
    MSSanté, drapeau Apicrypt), ou None (absent, homonymes, annuaire non importé).

    C'est une PROPOSITION : rien n'est écrit sur la fiche du médecin (seul le clic
    « Reprendre sur la fiche » écrit, ``apps.referentiels.annuaire.reprendre``). La tâche
    d'appel s'ouvre toujours : l'annuaire aide l'appel (numéro du site). Sans réseau."""
    return proposition_annuaire(medecin).fiche


# --- Actes en attente --------------------------------------------------------------------


def _points_actifs():
    return PointDemande.objects.filter(actif=True)


def actes_en_attente():
    """Actes réalisés sur ordonnance, en circuit E (ordonnance absente, non conforme ou
    ALD à préciser), non figés, sans point de demande ouvert.

    # DÉCISION PROVISOIRE : un acte en accès direct en E (« ALD à préciser ») n'entre pas
    # dans une demande : il n'y a pas d'ordonnance à demander ; question signalée.
    """
    point_ouvert = _points_actifs().filter(acte=OuterRef("pk"))
    return (
        Acte.objects.filter(
            realisation=Realisation.REALISE,
            circuit=CircuitFacturation.E,
            base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
            fige_le__isnull=True,
        )
        .exclude(Exists(point_ouvert))
        .select_related("patient__prescripteur_habituel", "patient__medecin_traitant",
                        "prescripteur", "visite__lieu", "nomenclature")
        .order_by("date", "pk")
    )


def _faits_du_point(acte: Acte):
    """(ordonnance, non-conformités, question ALD) d'un acte en attente, ou None si son
    ordonnance n'est pas encore contrôlée pour lui (rien à demander avant le contrôle)."""
    ordonnance = services.ordonnance_courante(acte)
    if ordonnance is None:
        # Ordonnance absente : la mention « à domicile » n'est demandée que pour l'acte qui
        # porte ou portera le déplacement d'une visite où aucun acte ne l'a (§7 règle 4),
        # et, à domicile, pour chaque acte dont l'ordonnance ne la porte pas (D115, D126).
        nc = ()
        if services.mention_a_domicile_exigee(acte):
            nc = (NonConformite.MENTION_A_DOMICILE_ABSENTE,)
        return None, nc, False
    if ordonnance.verdict == Verdict.A_CONTROLER:
        return False
    resultat = (ordonnance.controles or {}).get(str(acte.pk))
    if resultat is None:
        return False
    return (
        ordonnance,
        tuple(NonConformite(v) for v in resultat["non_conformites"]),
        # Décision D102 : aucune question ALD quand l'établissement paie lui-même.
        bool(resultat["question_ald"]) and services.ald_exigee(acte),
    )


def _point_patient(*, patient: Patient, acte: Acte | None, ordonnance: Ordonnance | None,
                   intitule: str, non_conformites, question_ald: bool) -> PointPatient:
    return PointPatient(
        reference_patient=patient.reference,
        date_naissance=patient.date_naissance,
        date_acte=acte.date if acte is not None else None,
        date_ordonnance_initiale=ordonnance.date_ordonnance if ordonnance is not None else None,
        intitule_acte=intitule,
        non_conformites=tuple(non_conformites),
        question_ald=bool(question_ald),
        ordonnance_absente=ordonnance is None,
    )


def _ordonnances_sans_acte_a_demander():
    """Ordonnances reçues avant la visite, contrôlées, avec quelque chose à demander."""
    point_ouvert = _points_actifs().filter(ordonnance=OuterRef("pk"), acte__isnull=True)
    remplacee = Ordonnance.objects.filter(remplace=OuterRef("pk"))
    return (
        Ordonnance.objects.filter(actes__isnull=True)
        .exclude(verdict=Verdict.A_CONTROLER)
        .filter(Q(verdict=Verdict.NON_CONFORME) | Q(question_ald=True))
        .exclude(Exists(point_ouvert))
        .exclude(Exists(remplacee))
        .select_related("patient__prescripteur_habituel", "patient__medecin_traitant",
                        "prescripteur", "nomenclature_prevue")
        .order_by("pk")
    )


# --- Préparation des demandes ------------------------------------------------------------


def _demande_a_completer(medecin: Contact, utilisateur=None):
    """La demande « à envoyer » du médecin, créée si besoin ; None si son courrier est
    déjà confirmé et en partance (les nouveaux patients attendront le suivant)."""
    demande = DemandeMedecin.objects.filter(medecin=medecin, statut=StatutDemande.A_ENVOYER).first()
    if demande is not None and demande.envoi is not None \
            and demande.envoi.statut == StatutEnvoi.ENVOYE:
        marquer_envoyee(demande)  # parti entre-temps : la suivante est une autre demande
        demande = None
    if demande is None:
        demande = DemandeMedecin.objects.create(medecin=medecin)
        tracer("demande_medecin_creee", demande, utilisateur=utilisateur, medecin=medecin.pk)
        return demande, False
    envoi = demande.envoi
    if envoi is not None and envoi.statut in (StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU):
        return None, False
    a_refaire = envoi is not None and envoi.statut == StatutEnvoi.A_CONFIRMER
    if a_refaire:
        _annuler_envoi_perime(envoi, utilisateur, motif="courrier_complete")
        demande.envoi = None
        demande.objet = demande.corps = demande.canal = ""
        demande.save(update_fields=["envoi", "objet", "corps", "canal", "modifie_le"])
    return demande, a_refaire


def preparer_demande_de_l_acte(acte: Acte, utilisateur=None, *, medecin_defaut=None
                               ) -> DemandeMedecin:
    """Décision D151 : demande au médecin préparée depuis le bilan, pour CET acte, quel que
    soit son circuit (même quand l'établissement paie, l'ordonnance peut manquer).

    Le courrier reste unique par médecin : ses autres patients en attente y figurent aussi.
    Les demandes des autres médecins ne sont pas touchées. ``medecin_defaut`` sert quand
    ni l'acte, ni l'ordonnance, ni la fiche du patient ne nomment de médecin."""
    acte = Acte.objects.select_related(
        "patient__prescripteur_habituel", "patient__medecin_traitant", "prescripteur",
        "visite__lieu", "nomenclature").get(pk=acte.pk)
    point = _points_actifs().filter(acte=acte).select_related("demande").first()
    if point is not None:
        return _recharger(point.demande)
    if acte.base_prise_en_charge != BasePriseEnCharge.ORDONNANCE:
        raise DemandeInvalide("Cet acte est en accès direct : aucune ordonnance à demander.")
    faits = _faits_du_point(acte)
    if faits is False:
        raise DemandeInvalide("Contrôlez d'abord l'ordonnance déjà enregistrée.")
    ordonnance, nc, question_ald = faits
    medecin = medecin_de(acte, ordonnance) or medecin_defaut
    if medecin is None:
        raise DemandeInvalide("Aucun médecin n'est connu pour ce patient : renseignez son "
                              "médecin traitant sur sa fiche.")
    if not regles_demandes.a_demander(_point_patient(
            patient=acte.patient, acte=acte, ordonnance=ordonnance,
            intitule=acte.nomenclature.libelle, non_conformites=nc,
            question_ald=question_ald)):
        raise DemandeInvalide("Rien à demander au médecin pour cet acte.")
    preparer_demandes(utilisateur, medecin_seul=medecin, acte_demande=acte)
    point = _points_actifs().filter(acte=acte).select_related("demande").first()
    if point is None:
        raise DemandeInvalide("Un courrier à ce médecin est déjà confirmé et va partir : "
                              "recommencez après son départ.")
    return _recharger(point.demande)


def preparer_demandes(utilisateur=None, *, medecin_seul: Contact | None = None,
                      acte_demande: Acte | None = None) -> list[DemandeMedecin]:
    """Une demande « à envoyer » par médecin, regroupant tous ses patients en attente et
    tous leurs points, plus la demande d'ADELI si sa fiche n'en a pas (§6.3, §7 règle 5).

    Une demande « à envoyer » existante est complétée, jamais dupliquée ; si son envoi
    était déjà préparé, il est annulé (rien n'était parti) et refait. Un acte sans
    médecin ouvre une tâche « prescripteur à renseigner » et est laissé de côté.
    Rend les demandes créées ou complétées.

    ``medecin_seul`` et ``acte_demande`` : voir ``preparer_demande_de_l_acte``.
    """
    elements: list[tuple[int, PointPatient]] = []
    donnees: dict[int, list[dict]] = {}
    medecins: dict[int, Contact] = {}

    actes = list(actes_en_attente())
    en_attente = {a.pk for a in actes}
    if acte_demande is not None and acte_demande.pk not in en_attente:
        actes.append(acte_demande)
    for acte in actes:
        faits = _faits_du_point(acte)
        if faits is False:
            continue
        ordonnance, nc, question_ald = faits
        medecin = medecin_de(acte, ordonnance)
        if medecin is None and acte_demande is not None and acte.pk == acte_demande.pk:
            medecin = medecin_seul
        if medecin_seul is not None and medecin != medecin_seul:
            continue
        if medecin is None:
            taches.ouvrir(
                Tache.Type.ORDONNANCE,
                f"Renseigner le prescripteur de l'{services._designation(acte)}",
                cle=cle_prescripteur(acte.pk), objet=acte,
            )
            continue
        taches.clore(cle_prescripteur(acte.pk))
        point = _point_patient(patient=acte.patient, acte=acte, ordonnance=ordonnance,
                               intitule=acte.nomenclature.libelle, non_conformites=nc,
                               question_ald=question_ald)
        if not regles_demandes.a_demander(point):
            # Seuls des défauts de date relative : rien à demander au médecin (§14).
            continue
        elements.append((medecin.pk, point))
        medecins[medecin.pk] = medecin
        donnees.setdefault(medecin.pk, []).append(
            {"patient": acte.patient, "acte": acte, "ordonnance": ordonnance,
             "nc": nc, "question_ald": question_ald, "point": point,
             "hors_attente": acte.pk not in en_attente}
        )

    for ordonnance in _ordonnances_sans_acte_a_demander():
        medecin = _medecin_sans_acte(ordonnance)
        if medecin_seul is not None and medecin != medecin_seul:
            continue
        if ordonnance.nomenclature_prevue_id is None or medecin is None:
            # DÉCISION PROVISOIRE : sans acte prévu, aucun intitulé à demander ; sans
            # médecin, aucun destinataire. Une tâche le signale.
            taches.ouvrir(
                Tache.Type.ORDONNANCE,
                f"Préciser l'acte prévu et le prescripteur de l'ordonnance n°{ordonnance.pk}",
                cle=cle_acte_prevu(ordonnance.pk), objet=ordonnance,
            )
            continue
        taches.clore(cle_acte_prevu(ordonnance.pk))
        resultat = (ordonnance.controles or {}).get(services.CLE_SANS_ACTE)
        if resultat is None:
            continue
        nc = tuple(NonConformite(v) for v in resultat["non_conformites"])
        # Décision D102 : patient vivant dans un établissement qui paie lui-même ses soins,
        # la question ALD ne change rien à la facture : elle n'est pas posée.
        question_ald = bool(resultat["question_ald"]) and services.ald_exigee(
            None, ordonnance.patient)
        point = _point_patient(patient=ordonnance.patient, acte=None, ordonnance=ordonnance,
                               intitule=ordonnance.nomenclature_prevue.libelle,
                               non_conformites=nc, question_ald=question_ald)
        if not regles_demandes.a_demander(point):
            continue
        elements.append((medecin.pk, point))
        medecins[medecin.pk] = medecin
        donnees.setdefault(medecin.pk, []).append(
            {"patient": ordonnance.patient, "acte": None, "ordonnance": ordonnance,
             "nc": nc, "question_ald": question_ald, "point": point}
        )

    touchees: list[DemandeMedecin] = []
    for medecin_id, points in regles_demandes.regrouper_par_medecin(elements).items():
        medecin = Contact.objects.get(pk=medecin_id)
        with transaction.atomic():
            demande, a_refaire = _demande_a_completer(medecin, utilisateur)
            if demande is None:
                continue
            for point, d in zip(points, donnees[medecin_id], strict=True):
                PointDemande.objects.create(
                    demande=demande,
                    patient=d["patient"],
                    acte=d["acte"],
                    ordonnance=d["ordonnance"],
                    non_conformites=[nc.value for nc in d["nc"]],
                    question_ald=d["question_ald"],
                    demande_ordonnance=regles_demandes.demande_nouvelle_ordonnance(point),
                    hors_attente=d.get("hors_attente", False),
                )
            if not medecin.adeli and not demande.demande_adeli:
                demande.demande_adeli = True
                demande.save(update_fields=["demande_adeli", "modifie_le"])
            tracer("demande_medecin_completee", demande, utilisateur=utilisateur,
                   points=len(points), adeli=demande.demande_adeli)
        if a_refaire:
            preparer_envoi(demande, utilisateur)
        touchees.append(_recharger(demande))
    return touchees


def preparer_demande_adeli(medecin: Contact, utilisateur=None) -> DemandeMedecin | None:
    """Demande du numéro ADELI d'une fiche médecin qui n'en a pas, hors de toute
    correction (§6.3 « Numéro ADELI manquant »), suivie comme une demande de correction.

    Rend None si la fiche a déjà un numéro ADELI ; la demande ouverte qui le demande
    déjà, s'il y en a une ; sinon la demande « à envoyer » (complétée ou créée).
    """
    medecin = Contact.objects.get(pk=medecin.pk)
    if medecin.adeli:
        return None
    deja = DemandeMedecin.objects.filter(
        medecin=medecin, statut__in=STATUTS_PARTIS, demande_adeli=True
    ).first()
    a_envoyer = DemandeMedecin.objects.filter(medecin=medecin, statut=StatutDemande.A_ENVOYER).first()
    if a_envoyer is None and deja is not None:
        return deja
    with transaction.atomic():
        demande, a_refaire = _demande_a_completer(medecin, utilisateur)
        if demande is None:
            return a_envoyer
        if not demande.demande_adeli:
            demande.demande_adeli = True
            demande.save(update_fields=["demande_adeli", "modifie_le"])
            tracer("demande_medecin_adeli", demande, utilisateur=utilisateur)
    if a_refaire:
        preparer_envoi(demande, utilisateur)
    return _recharger(demande)


# --- Composition --------------------------------------------------------------------------


def _point_patient_de(point: PointDemande) -> PointPatient:
    if point.acte_id is not None:
        intitule = point.acte.nomenclature.libelle
    else:
        intitule = point.ordonnance.nomenclature_prevue.libelle
    return _point_patient(patient=point.patient, acte=point.acte, ordonnance=point.ordonnance,
                          intitule=intitule, non_conformites=point.non_conformites_enum(),
                          question_ald=_question_ald_utile(point))


def _question_ald_utile(point: PointDemande) -> bool:
    """Décision D102 : une question ALD déjà notée sur un point n'est plus posée si l'acte
    (ou, sans acte, le lieu de vie du patient) est dans un établissement qui paie
    lui-même ses soins."""
    return bool(point.question_ald) and services.ald_exigee(point.acte, point.patient)


# Messages déclarés à l'écran « Messages » dont les formules composent le courrier.
CODES_COURRIER = ("ordonnances.courrier", "ordonnances.lignes_patient",
                  "ordonnances.courrier_domicile", "ordonnances.demande_adeli")


def textes_du_courrier(demande: DemandeMedecin) -> ParametresOrdonnances:
    """Formules du courrier, personnalisées pour le médecin et l'établissement (décision
    D100 : le texte le plus précis qui existe).
    # DÉCISION PROVISOIRE : l'établissement retenu est le lieu commun à tous les patients
    # du courrier (lieu de la visite, sinon lieu de vie) ; s'ils sont dans plusieurs
    # lieux, seuls le texte du médecin et le modèle par défaut s'appliquent."""
    lieux = set()
    for point in demande.points.filter(actif=True).select_related(
            "patient__lieu_de_vie", "acte__visite__lieu"):
        lieux.add(point.acte.visite.lieu if point.acte_id is not None
                  else point.patient.lieu_de_vie)
    lieu = lieux.pop() if len(lieux) == 1 else None
    return personnalisation.personnaliser(ParametresOrdonnances.charger(), CODES_COURRIER,
                                          contact=demande.medecin, lieu=lieu)


def composer_avec_signalements(demande: DemandeMedecin, canal: str | None = None
                               ) -> tuple[Courrier, tuple[str, ...]]:
    """Courrier de la demande et signalements (``SIGNAL_DOMICILE`` : au moins un patient
    vu chez lui).

    Patients vus chez eux (lieu « domicile ») : personne n'a demandé ces bilans « à la
    demande de » quelqu'un. Décision D89 : si TOUS les patients du courrier sont chez
    eux, l'introduction devient « J'ai réalisé à domicile les bilans… » (bilan fait) ou
    « Je vais réaliser à domicile dans les prochains jours les bilans… » (bilan pas encore
    fait) — paramètres ``introduction_domicile_*``. # DÉCISION PROVISOIRE : si le courrier
    mêle domiciles et établissements, seuls les établissements sont cités après « À la
    demande de… ».
    """
    demande = _recharger(demande)
    parametres = textes_du_courrier(demande)
    points = list(
        demande.points.filter(actif=True)
        .select_related("patient__lieu_de_vie", "acte__visite__lieu", "acte__nomenclature",
                        "ordonnance__nomenclature_prevue")
        .order_by("pk")
    )
    etablissements = []
    signalements = []
    for point in points:
        lieu = point.acte.visite.lieu if point.acte_id is not None else point.patient.lieu_de_vie
        if lieu.type == TypeLieu.DOMICILE:
            signalements.append(SIGNAL_DOMICILE)
        else:
            etablissements.append(lieu.nom_affichage)
    modele = parametres.vers_modele_courrier()
    if points and not etablissements:
        # Les règles pures exigent un « établissement » non vide dans l'introduction :
        # il reçoit « à domicile » (paramètre), dans des introductions sans « à la
        # demande de ».
        modele = parametres.vers_modele_courrier_domicile()
        etablissements = [parametres.designation_domicile]
    valeur = canal or demande.canal
    if valeur:
        canal_reponse = CanalMedecin(valeur)
    else:
        canal_reponse = canal_pour(demande.medecin, parametres) or ordre_du_medecin(
            demande.medecin, parametres)[0]
    courrier = regles_demandes.composer_courrier(
        etablissements=tuple(etablissements),
        points=tuple(_point_patient_de(p) for p in points),
        adeli_manquant=bool(demande.demande_adeli),
        canal_reponse=parametres.libelle_canal(canal_reponse),
        modele=modele,
        signature=_signature(),
    )
    return courrier, tuple(dict.fromkeys(signalements))


def composer(demande: DemandeMedecin, canal: str | None = None) -> Courrier:
    """Courrier unique de la demande (``regles.demandes_medecin.composer_courrier``)."""
    return composer_avec_signalements(demande, canal)[0]


def _pieces(demande: DemandeMedecin) -> list:
    """Photo de chaque ordonnance actuelle concernée (annexe G) : le scan d'origine."""
    pieces = []
    for point in demande.points.filter(actif=True, ordonnance__isnull=False).select_related(
        "ordonnance__document"
    ).order_by("pk"):
        if point.ordonnance.document not in pieces:
            pieces.append(point.ordonnance.document)
    return pieces


# --- Courrier postal : la lettre en PDF ---------------------------------------------------


def generateur_pdf():
    """Générateur des PDF : réglage ``ORDONNANCES_GENERATEUR_PDF`` (appelable ou chemin
    pointé, pour les tests), sinon le navigateur du poste sans interface."""
    valeur = getattr(settings, "ORDONNANCES_GENERATEUR_PDF", None)
    if isinstance(valeur, str):
        return import_string(valeur)
    if valeur is not None:
        return valeur
    from apps.documents.pdf import html_vers_pdf

    return html_vers_pdf


def _annexes(demande: DemandeMedecin) -> tuple[list[dict], list[str]]:
    """Scans des ordonnances actuelles à joindre à la lettre : les images (PNG, JPEG,
    WebP) s'impriment en annexe, une page chacune ; un scan en PDF ne peut pas être
    inséré dans la lettre par le navigateur : il est seulement cité (# DÉCISION
    PROVISOIRE : pas de bibliothèque d'assemblage de PDF installée)."""
    from .forms import type_de_fichier

    annexes, non_jointes = [], []
    vus = set()
    for point in (demande.points.filter(actif=True, ordonnance__isnull=False)
                  .select_related("ordonnance__document", "patient").order_by("pk")):
        document = point.ordonnance.document
        if document.pk in vus:
            continue
        vus.add(document.pk)
        contenu = ouvrir(document).read_bytes()  # DocumentAltere si le fichier a changé
        trouve = type_de_fichier(contenu[:16])
        if trouve is None or not trouve[1].startswith("image/"):
            non_jointes.append(point.patient.reference)
            continue
        annexes.append({
            "patient": point.patient.reference,
            "image": f"data:{trouve[1]};base64,{base64.b64encode(contenu).decode('ascii')}",
        })
    return annexes, non_jointes


def _contexte_lettre(demande: DemandeMedecin, courrier: Courrier) -> dict:
    cabinet = ParametresCabinet.charger()
    ville = " ".join(p for p in (cabinet.code_postal, cabinet.ville) if p)
    adresse = envois.adresse_postale_du_contact(demande.medecin)
    annexes, non_jointes = _annexes(demande)
    return {
        "expediteur": {
            "identite": " ".join(p for p in (cabinet.civilite, cabinet.prenom, cabinet.nom) if p),
            "lignes": [l for l in (cabinet.adresse_ligne1, cabinet.adresse_ligne2, ville) if l],
            "telephone": cabinet.telephone,
            "email": cabinet.email,
            "adeli": cabinet.numero_adeli,
        },
        "destinataire": {
            "nom": adresse.destinataire if adresse else str(demande.medecin),
            "lignes": [*adresse.lignes, f"{adresse.code_postal} {adresse.ville}"] if adresse else [],
        },
        "date": horloge.aujourdhui(),
        "ville": cabinet.ville,
        "objet": courrier.objet,
        "paragraphes": [p for p in courrier.corps.split("\n\n") if p.strip()],
        "annexes": annexes,
        "non_jointes": non_jointes,
    }


def html_lettre(demande: DemandeMedecin, courrier: Courrier) -> str:
    """Lettre A4 sobre : en-tête du cabinet, bloc destinataire, objet, texte composé par
    les règles (``composer_courrier``), puis les scans des ordonnances en annexe."""
    return render_to_string(GABARIT_COURRIER_PDF, _contexte_lettre(demande, courrier))


def produire_lettre_pdf(demande: DemandeMedecin, courrier: Courrier, *, generer_pdf=None):
    """Imprime la lettre en PDF et la range (type « courrier ») : c'est la pièce unique
    du courrier postal. Lève ErreurPDF si le navigateur échoue."""
    generer_pdf = generer_pdf or generateur_pdf()
    html = html_lettre(demande, courrier)
    with tempfile.TemporaryDirectory(prefix="ortho-courrier-") as dossier:
        chemin = Path(dossier) / "courrier.pdf"
        generer_pdf(html, chemin)
        if not chemin.is_file():
            raise ErreurPDF("Le générateur n'a produit aucun fichier.")
        with open(chemin, "rb") as fichier:
            if fichier.read(5) != b"%PDF-":
                raise ErreurPDF("Le fichier produit n'est pas un PDF.")
        # Aucun nom de patient dans le nom du fichier : numéro de la demande seulement.
        return ranger(chemin, type=TypeDocument.COURRIER,
                      nom=f"demande-medecin-{demande.pk}-{horloge.aujourdhui():%Y-%m-%d}.pdf")


# --- Envoi --------------------------------------------------------------------------------


def _ouvrir_tache_appel(demande: DemandeMedecin, utilisateur=None) -> Tache:
    medecin = demande.medecin
    n = demande.points.filter(actif=True).count()
    motif = "obtenir une adresse (e-mail, Apicrypt, MSSanté ou adresse postale)"
    tache = taches.ouvrir(
        Tache.Type.APPEL,
        f"Appeler le secrétariat du Dr {medecin} : {motif} ({n} acte(s) en attente)",
        cle=cle_appel(medecin.pk), objet=demande, echeance=horloge.aujourdhui(),
        rouvrir=demande.tache_appel_id is None, utilisateur=utilisateur,
    )
    if demande.tache_appel_id != tache.pk:
        demande.tache_appel = tache
        demande.save(update_fields=["tache_appel", "modifie_le"])
    tracer("demande_medecin_appel", demande, utilisateur=utilisateur, tache=tache.pk)
    return tache


def preparer_envoi(demande: DemandeMedecin, utilisateur=None) -> Envoi | None:
    """Prépare l'envoi « à confirmer » du courrier : rien ne part (brief §1).

    Moyen d'envoi : le premier de l'ordre du médecin pour lequel il a une adresse
    (``canal_pour``, décision D22) ; objet et corps figés sur la demande. Pièces : le
    scan de chaque ordonnance concernée ; par courrier postal, une seule pièce, la lettre
    en PDF (scans en annexe). Sans aucune adresse : aucun envoi, une tâche d'appel au
    secrétariat (§6.3 Envoi, §6.11) ; rend None.
    """
    demande = _recharger(demande)
    if demande.statut != StatutDemande.A_ENVOYER:
        raise DemandeInvalide("Seule une demande « à envoyer » se prépare.")
    if demande.envoi is not None and demande.envoi.statut in _ENVOI_EN_COURS:
        return demande.envoi
    parametres = ParametresOrdonnances.charger()
    medecin = demande.medecin
    canal = canal_pour(medecin, parametres)
    if canal is None:
        rechercher_adresse_annuaire(medecin)  # point d'extension, sans effet aujourd'hui
        _ouvrir_tache_appel(demande, utilisateur)
        return None
    courrier = composer(demande, canal.value)
    if canal is CanalMedecin.COURRIER:
        pieces = [produire_lettre_pdf(demande, courrier)]
    else:
        pieces = _pieces(demande)
    with transaction.atomic():
        envoi = envois.preparer(
            canal=CANAL_ENVOI[canal], destinataire=medecin, objet=courrier.objet,
            corps=courrier.corps, pieces=pieces, objet_lie=demande,
            texte_personnalise=personnalisation.mention(textes_du_courrier(demande)),
        )
        demande.canal = canal.value
        demande.objet = courrier.objet
        demande.corps = courrier.corps
        demande.envoi = envoi
        demande.save(update_fields=["canal", "objet", "corps", "envoi", "modifie_le"])
        if demande.tache_appel_id is not None and demande.tache_appel.ouverte:
            taches.changer_statut(demande.tache_appel, Tache.Statut.FAITE, utilisateur=utilisateur)
        tracer("demande_medecin_preparee", demande, utilisateur=utilisateur, envoi=envoi.pk,
               canal=canal.value, points=demande.points.filter(actif=True).count(),
               adeli=demande.demande_adeli)
    return envoi


def contact_modifie(contact: Contact) -> None:
    """Fiche médecin enregistrée (receveur ``post_save``, y compris l'édition en ligne).

    - Numéro ADELI saisi : il est retiré des demandes non envoyées (courrier refait s'il
      était préparé) ; une demande partie qui ne demandait plus que lui est répondue.
    - Médecin devenu joignable (e-mail, Apicrypt, MSSanté ou adresse postale) alors
      qu'une demande « à envoyer » l'attend avec une tâche d'appel ouverte : l'envoi est
      préparé (« à confirmer », rien ne part), la tâche d'appel est close, une tâche
      « envoi à valider » est ouverte.
    """
    if contact is None or contact.pk is None:
        return
    ouvertes = DemandeMedecin.objects.filter(medecin_id=contact.pk, statut__in=STATUTS_OUVERTS)
    if not ouvertes.exists():
        return
    contact = Contact.objects.get(pk=contact.pk)
    if contact.adeli:
        for demande in ouvertes.filter(demande_adeli=True):
            _traiter(_retirer_adeli, demande)
    if joignable(contact):
        for demande in ouvertes.filter(statut=StatutDemande.A_ENVOYER,
                                       tache_appel__statut=Tache.Statut.A_FAIRE):
            _traiter(_envoi_apres_appel, demande)


def _traiter(fonction, demande: DemandeMedecin) -> None:
    """Applique ``fonction`` dans un point de sauvegarde : un échec (paramètres
    incomplets, pièce altérée…) ne bloque pas l'enregistrement de la fiche médecin."""
    try:
        with transaction.atomic():
            fonction(_recharger(demande))
    except (envois.ErreurEnvoi, DocumentAltere, ParametresIncomplets, DemandeInvalide,
            regles_demandes.ModeleInvalide, regles_demandes.RienADemander, ErreurPDF,
            OSError) as erreur:
        logger.warning("demande_medecin id=%s traitement=%s echec=%s", demande.pk,
                       fonction.__name__, type(erreur).__name__)


def _retirer_adeli(demande: DemandeMedecin) -> None:
    if demande.statut == StatutDemande.A_ENVOYER:
        refaire = demande.envoi is not None and demande.envoi.statut == StatutEnvoi.A_CONFIRMER
        if refaire:
            _annuler_envoi_perime(demande.envoi, motif="adeli_obtenu")
            demande.envoi = None
            demande.objet = demande.corps = ""
        demande.demande_adeli = False
        demande.save(update_fields=["demande_adeli", "envoi", "objet", "corps", "modifie_le"])
        tracer("demande_medecin_adeli_retiree", demande)
        _actualiser_demande(demande)
        demande = _recharger(demande)
        if refaire and demande.statut == StatutDemande.A_ENVOYER:
            if preparer_envoi(demande) is not None:
                _ouvrir_tache_valider(demande)
    else:
        # Demande partie : l'ADELI obtenu répond à sa partie ADELI.
        _actualiser_demande(demande)


def _ouvrir_tache_valider(demande: DemandeMedecin) -> Tache:
    return taches.ouvrir(
        Tache.Type.DEMANDE_MEDECIN,
        f"Valider l'envoi de la demande au Dr {demande.medecin}",
        cle=cle_valider(demande.pk), objet=demande, rouvrir=True,
    )


def _envoi_apres_appel(demande: DemandeMedecin) -> None:
    envoi = preparer_envoi(demande)
    if envoi is not None:
        _ouvrir_tache_valider(demande)


# --- Suivi --------------------------------------------------------------------------------


def marquer_envoyee(demande: DemandeMedecin, utilisateur=None) -> DemandeMedecin:
    """La demande passe à « envoyée » quand son envoi est parti (expédié ou noté envoyé
    à la main depuis APImail). Idempotent."""
    demande = _recharger(demande)
    if demande.statut in STATUTS_PARTIS or demande.statut == StatutDemande.ORDONNANCE_RECUE:
        return demande
    if demande.statut != StatutDemande.A_ENVOYER:
        raise DemandeInvalide("Demande annulée.")
    if demande.envoi is None or demande.envoi.statut != StatutEnvoi.ENVOYE:
        raise DemandeInvalide("L'envoi de la demande n'est pas parti.")
    with transaction.atomic():
        demande.statut = StatutDemande.ENVOYEE
        demande.envoyee_le = demande.envoi.envoye_le or horloge.maintenant()
        demande.save(update_fields=["statut", "envoyee_le", "modifie_le"])
        taches.clore(cle_valider(demande.pk), utilisateur=utilisateur)
        tracer("demande_medecin_envoyee", demande, utilisateur=utilisateur,
               envoi=demande.envoi_id, canal=demande.canal)
    return demande


def _marquer_relancee(demande: DemandeMedecin) -> bool:
    envoi = demande.envoi_relance
    if envoi is None or envoi.statut != StatutEnvoi.ENVOYE or demande.relancee_le is not None:
        return False
    with transaction.atomic():
        demande.relancee_le = envoi.envoye_le or horloge.maintenant()
        if demande.statut == StatutDemande.ENVOYEE:
            demande.statut = StatutDemande.RELANCEE
        demande.save(update_fields=["statut", "relancee_le", "modifie_le"])
        taches.clore(cle_relance(demande.pk))
        tracer("demande_medecin_relancee", demande, envoi=envoi.pk)
    return True


def synchroniser_envois() -> int:
    """Reporte sur les demandes les envois partis (premier envoi et relance)."""
    n = 0
    for demande in DemandeMedecin.objects.filter(
        statut=StatutDemande.A_ENVOYER, envoi__statut=StatutEnvoi.ENVOYE
    ):
        marquer_envoyee(demande)
        n += 1
    for demande in DemandeMedecin.objects.filter(
        statut__in=STATUTS_PARTIS, envoi_relance__statut=StatutEnvoi.ENVOYE,
        relancee_le__isnull=True,
    ).select_related("envoi_relance"):
        n += _marquer_relancee(demande)
    return n


def _preparer_relance(demande: DemandeMedecin) -> tuple[Envoi | None, Tache | None]:
    """Nouvel envoi « à confirmer » reprenant le même courrier, et sa tâche de validation."""
    envoi = demande.envoi_relance
    if envoi is not None and envoi.statut == StatutEnvoi.ANNULE:
        return None, None  # relance écartée à la main : on ne la repropose pas
    if envoi is None or envoi.statut == StatutEnvoi.ECHEC:
        parametres = ParametresOrdonnances.charger()
        objet = f"{parametres.prefixe_objet_relance.strip()} {demande.objet}".strip()
        pieces = list(demande.envoi.pieces.order_by("pk")) if demande.envoi_id else []
        try:
            with transaction.atomic():
                envoi = envois.preparer(
                    canal=CANAL_ENVOI[CanalMedecin(demande.canal)],
                    destinataire=demande.medecin, objet=objet,
                    corps=demande.corps, pieces=pieces, objet_lie=demande,
                    texte_personnalise=(demande.envoi.texte_personnalise
                                        if demande.envoi_id else ""),
                )
                demande.envoi_relance = envoi
                demande.save(update_fields=["envoi_relance", "modifie_le"])
                tracer("demande_medecin_relance_preparee", demande, envoi=envoi.pk,
                       canal=demande.canal)
        except (envois.ErreurEnvoi, DocumentAltere) as erreur:
            logger.warning("demande_medecin id=%s relance=%s", demande.pk, type(erreur).__name__)
            return None, None
    tache = taches.ouvrir(
        Tache.Type.DEMANDE_MEDECIN,
        f"Valider la relance de la demande au Dr {demande.medecin}",
        cle=cle_relance(demande.pk), objet=demande,
    )
    return envoi, tache


def actions_dues(aujourd_hui: date | None = None) -> list[ActionDue]:
    """Actions de suivi dues à ``aujourd_hui`` (§6.3 Suivi, ``regles.demandes_medecin.suivi``).

    - premier délai : relance préparée (envoi « à confirmer », tâche de validation) ;
    - second délai : statut « sans réponse » et tâche de décision « proposer la facture
      totale au payeur ». L'application propose ; elle ne bascule jamais seule ;
    - actes en attente de la décision de la CPAM (ordonnance de régularisation reçue mais
      pas encore recevable) : proposition de facture totale (``ActionDue.acte``), en fin
      de liste, quel que soit le jour.
    """
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    synchroniser_envois()
    delais = ParametresOrdonnances.charger().vers_delais()
    dues: list[ActionDue] = []
    for demande in (DemandeMedecin.objects.filter(statut__in=STATUTS_PARTIS)
                    .select_related("medecin", "envoi", "envoi_relance").order_by("pk")):
        actifs = demande.points.filter(actif=True).count()
        adeli_attendu = demande.demande_adeli and not demande.medecin.adeli
        date_envoi = _date_locale(demande.envoyee_le)
        if date_envoi is None or (not actifs and not adeli_attendu) or aujourd_hui < date_envoi:
            continue
        resultat = regles_demandes.suivi(
            regles_demandes.FaitsDemande(
                date_envoi=date_envoi,
                date_relance=_date_locale(demande.relancee_le),
                reponse_recue=False,
            ),
            delais,
            aujourd_hui,
        )
        if resultat.action is ActionDemande.RELANCER:
            envoi, tache = _preparer_relance(demande)
            if envoi is not None:
                dues.append(ActionDue(demande, resultat.action, resultat.date_due, envoi, tache))
        elif resultat.action is ActionDemande.PROPOSER_FACTURE_TOTALE:
            with transaction.atomic():
                if demande.statut != StatutDemande.SANS_REPONSE:
                    demande.statut = StatutDemande.SANS_REPONSE
                    demande.save(update_fields=["statut", "modifie_le"])
                    tracer("demande_medecin_sans_reponse", demande)
                tache = None
                if actifs:
                    tache = taches.ouvrir(
                        Tache.Type.DEMANDE_MEDECIN,
                        f"Dr {demande.medecin} sans réponse : décider de facturer le payeur "
                        f"en totalité ({actifs} acte(s))",
                        cle=cle_decision(demande.pk), objet=demande,
                        echeance=resultat.date_due,
                    )
            dues.append(ActionDue(demande, resultat.action, resultat.date_due, None, tache))
    dues.extend(_dues_attente_cpam())
    return dues


def _dues_attente_cpam() -> list[ActionDue]:
    """Actes en attente de la décision de la CPAM (``services.motifs_attente_cpam``) :
    leur demande au médecin est close (il a répondu ; on ne lui demande jamais
    d'antidater), mais la facture totale au payeur leur reste PROPOSÉE — dès la réception
    de l'ordonnance, et donc aussi au-delà du second délai. Jamais exécutée ici :
    ``basculer_vers_payeur`` exige la confirmation d'un utilisateur, acte par acte.

    # DÉCISION PROVISOIRE : proposée dès la réception de l'ordonnance pas encore
    # recevable, sans attendre le second délai (le médecin a déjà répondu).
    """
    dues = []
    for acte in services.actes_en_attente_cpam():
        services.synchroniser_taches_acte(acte)  # tâche unique, idempotent
        ordonnance = services.ordonnance_courante(acte)
        point = (PointDemande.objects.filter(acte=acte).select_related("demande__medecin")
                 .order_by("-pk").first())
        tache = Tache.objects.filter(cle=services.cle_tache_regularisation(acte.pk),
                                     statut=Tache.Statut.A_FAIRE).first()
        dues.append(ActionDue(
            point.demande if point is not None else None,
            ActionDemande.PROPOSER_FACTURE_TOTALE,
            _date_locale(ordonnance.recue_le) if ordonnance is not None else None,
            None, tache, acte=acte,
        ))
    return dues


def basculer_vers_payeur(acte: Acte, utilisateur) -> Acte:
    """Décision de l'utilisatrice : l'acte en attente est facturé en totalité au payeur
    (circuit F). Pose ``bascule_payeur_decidee`` et recalcule ; tracé au journal.
    Seul un acte en attente (circuit E), non figé, se bascule."""
    if utilisateur is None:
        raise ValueError("La bascule vers le payeur est une décision d'un utilisateur identifié.")
    acte = Acte.objects.get(pk=acte.pk)
    if acte.circuit != CircuitFacturation.E or acte.est_fige:
        raise DemandeInvalide("Seul un acte en attente (circuit E), non facturé, se bascule "
                              "vers le payeur.")
    with transaction.atomic():
        acte.bascule_payeur_decidee = True
        acte = services_actes.enregistrer_acte(acte)
        tracer("acte_bascule_payeur", acte, utilisateur=utilisateur, circuit=acte.circuit)
        demandes_touchees = set()
        for point in _points_actifs().filter(acte=acte):
            _clore_point(point, Resolution.BASCULE_PAYEUR)
            demandes_touchees.add(point.demande_id)
        for demande in DemandeMedecin.objects.filter(pk__in=demandes_touchees):
            _actualiser_demande(demande)
    return acte


# --- Réception ----------------------------------------------------------------------------


def _clore_point(point: PointDemande, resolution: str) -> None:
    point.actif = False
    point.resolu_le = horloge.maintenant()
    point.resolution = resolution
    point.save(update_fields=["actif", "resolu_le", "resolution", "ordonnance_recue",
                              "ald_repondue_le", "modifie_le"])
    tracer("point_demande_resolu", point, demande=point.demande_id, resolution=resolution)


def _actualiser_point(point: PointDemande) -> bool:
    """Clôt le point si l'acte n'est plus en attente, ou si toutes ses parties ont reçu
    leur réponse (ordonnance reçue et contrôlée, question ALD répondue)."""
    if not point.actif:
        return False
    if point.acte_id is not None:
        acte = Acte.objects.get(pk=point.acte_id)
        if acte.circuit != CircuitFacturation.E and not point.hors_attente:
            repondu = point.ordonnance_recue_id is not None or point.ald_repondue_le is not None
            _clore_point(point, Resolution.REPONDU if repondu else Resolution.DEBLOQUE)
            return True
    ordonnance_ok = not point.demande_ordonnance or point.ordonnance_recue_id is not None
    ald_ok = not _question_ald_utile(point) or point.ald_repondue_le is not None
    if ordonnance_ok and ald_ok:
        _clore_point(point, Resolution.REPONDU)
        return True
    if point.ordonnance_recue_id is not None or point.ald_repondue_le is not None:
        point.save(update_fields=["ordonnance_recue", "ald_repondue_le", "modifie_le"])
    return False


def _actualiser_demande(demande: DemandeMedecin) -> None:
    """Statut de la demande quand plus rien n'y est attendu.

    Non envoyée : annulée (rien à demander). Partie : « ordonnance reçue » si au moins une
    réponse est venue (ordonnance, ALD ou ADELI) ; sinon (actes débloqués autrement ou
    basculés vers le payeur) le statut reste, sans plus d'action proposée.
    """
    demande = _recharger(demande)
    if demande.statut not in STATUTS_OUVERTS:
        return
    actifs = demande.points.filter(actif=True).exists()
    adeli_attendu = demande.demande_adeli and not demande.medecin.adeli
    if actifs or adeli_attendu:
        return
    if demande.statut == StatutDemande.A_ENVOYER:
        _annuler_envoi_perime(demande.envoi, motif="plus_rien_a_demander")
        if demande.tache_appel_id is not None:
            taches.clore(cle_appel(demande.medecin_id), statut=Tache.Statut.ANNULEE)
        taches.clore(cle_valider(demande.pk), statut=Tache.Statut.ANNULEE)
        demande.statut = StatutDemande.ANNULEE
        demande.save(update_fields=["statut", "modifie_le"])
        tracer("demande_medecin_annulee", demande, motif="plus_rien_a_demander")
        return
    repondu = demande.points.filter(resolution=Resolution.REPONDU).exists() or (
        demande.demande_adeli and bool(demande.medecin.adeli)
    )
    _annuler_envoi_perime(demande.envoi_relance, motif="reponse_recue")
    taches.clore(cle_relance(demande.pk), statut=Tache.Statut.ANNULEE)
    taches.clore(cle_decision(demande.pk))
    if repondu:
        demande.statut = StatutDemande.ORDONNANCE_RECUE
        demande.reponse_le = horloge.maintenant()
        demande.save(update_fields=["statut", "reponse_le", "modifie_le"])
        tracer("demande_medecin_repondue", demande)


def ordonnance_controlee(ordonnance: Ordonnance, actes) -> None:
    """Après un contrôle (appelé par ``services.controler``) : la nouvelle ordonnance
    répond aux points ouverts de ses actes, ou de l'ordonnance qu'elle remplace ; un acte
    sorti de l'attente clôt son point."""
    demandes_touchees = set()
    points = list(_points_actifs().filter(acte__in=[a.pk for a in actes]))
    if ordonnance.remplace_id is not None:
        points += list(_points_actifs().filter(acte__isnull=True,
                                               ordonnance_id=ordonnance.remplace_id))
    for point in points:
        # Seule une ordonnance arrivée après celle du point (ou après une absence) répond.
        nouvelle = ordonnance.pk > (point.ordonnance_id or 0)
        if nouvelle and point.ordonnance_recue_id is None \
                and ordonnance.verdict != Verdict.A_CONTROLER:
            point.ordonnance_recue = ordonnance
        _actualiser_point(point)
        demandes_touchees.add(point.demande_id)
    for demande in DemandeMedecin.objects.filter(pk__in=demandes_touchees):
        _actualiser_demande(demande)


def rattacher_points_sans_acte(ordonnance: Ordonnance, acte: Acte) -> None:
    """Un point ouvert pour une ordonnance reçue avant la visite suit l'acte rattaché."""
    if _points_actifs().filter(acte=acte).exists():
        return
    for point in _points_actifs().filter(ordonnance=ordonnance, acte__isnull=True):
        point.acte = acte
        point.save(update_fields=["acte", "modifie_le"])
        break


def recevoir_ordonnance_corrigee(point: PointDemande, contenu, *, nom: str,
                                 date_ordonnance=None, prescripteur=None,
                                 utilisateur=None) -> Ordonnance:
    """Importe l'ordonnance reçue en réponse : une NOUVELLE ordonnance, à contrôler, qui
    ``remplace`` l'ancienne (jamais modifiée). Le contrôle (``services.controler``)
    résout le point et débloque l'acte (§6.3 « Réception »)."""
    point = PointDemande.objects.select_related("demande", "ordonnance", "acte").get(pk=point.pk)
    if not point.actif:
        raise DemandeInvalide("Ce point de la demande est déjà résolu.")
    ordonnance = services.importer_ordonnance(
        contenu, nom=nom, patient=point.patient,
        prescripteur=prescripteur or point.demande.medecin,
        actes=[point.acte] if point.acte_id else [],
        remplace=point.ordonnance, date_ordonnance=date_ordonnance, utilisateur=utilisateur,
    )
    if point.ordonnance is not None and point.ordonnance.nomenclature_prevue_id:
        ordonnance.nomenclature_prevue_id = point.ordonnance.nomenclature_prevue_id
        ordonnance.save(update_fields=["nomenclature_prevue", "modifie_le"])
    tracer("ordonnance_corrigee_recue", ordonnance, utilisateur=utilisateur,
           demande=point.demande_id, point=point.pk)
    return ordonnance


def repondre_ald(point: PointDemande, ald: bool, utilisateur=None) -> PointDemande:
    """Réponse du médecin à la question ALD : met à jour la fiche patient (oui ou non),
    résout la question et recalcule les actes en attente de ce patient."""
    if not isinstance(ald, bool):
        raise TypeError("ald doit être un booléen")
    point = PointDemande.objects.get(pk=point.pk)
    if not point.actif or not point.question_ald:
        raise DemandeInvalide("Aucune question ALD ouverte sur ce point.")
    from . import ald_fiche

    with transaction.atomic():
        patient = Patient.objects.get(pk=point.patient_id)
        patient.ald = ALD.OUI if ald else ALD.NON
        with ald_fiche.recalcul_gere():  # recalculé ci-dessous, dans cet ordre
            patient.save(update_fields=["ald", "modifie_le"])
        # Journal : ni la valeur ni le nom du patient.
        tracer("patient_ald_renseignee", patient, utilisateur=utilisateur,
               source="demande_medecin", demande=point.demande_id)
        point.ald_repondue_le = horloge.maintenant()
        point.save(update_fields=["ald_repondue_le", "modifie_le"])
        # Décision D135 : une zone choisie faute de mention ALD (« Inconnu » compris) suit
        # la réponse du médecin ; sinon l'acte resterait « ALD à préciser ».
        ald_fiche.zones_suivent_fiche(patient, utilisateur)

        controlees = set()
        actes = list(Acte.objects.filter(
            patient=patient, realisation=Realisation.REALISE, circuit=CircuitFacturation.E,
            fige_le__isnull=True,
        ).select_related("visite"))
        for acte in actes:
            ordonnance = services.ordonnance_courante(acte)
            if ordonnance is not None and ordonnance.cases_renseignees:
                if ordonnance.pk not in controlees:
                    controlees.add(ordonnance.pk)
                    services.controler(ordonnance, utilisateur)
            else:
                services_actes.recalculer_visite(acte.visite)
        if point.acte_id is None and point.ordonnance_id is not None:
            ordonnance = Ordonnance.objects.get(pk=point.ordonnance_id)
            if ordonnance.cases_renseignees and ordonnance.pk not in controlees:
                controlees.add(ordonnance.pk)
                services.controler(ordonnance, utilisateur)
        # Les autres ordonnances du patient dont le verdict dépendait de la fiche (acte déjà
        # sorti de l'attente par le recalcul de sa visite, par exemple) sont remises à jour.
        ald_fiche.recontroler_perimees(patient, utilisateur, exclure=controlees)

        demandes_touchees = {point.demande_id}
        for p in _points_actifs().filter(patient=patient):
            if p.question_ald and p.ald_repondue_le is None:
                p.ald_repondue_le = point.ald_repondue_le
            _actualiser_point(p)
            demandes_touchees.add(p.demande_id)
        for demande in DemandeMedecin.objects.filter(pk__in=demandes_touchees):
            _actualiser_demande(demande)
    return PointDemande.objects.get(pk=point.pk)


# --- Décision D135 : la fiche du patient dit s'il est en ALD ----------------------------------


def points_en_preparation(patient: Patient) -> dict[int, dict[int, bool]]:
    """Points actifs du patient dans les courriers « à envoyer » : {demande : {point :
    question ALD}}. Pris avant un recalcul pour savoir quels courriers refaire."""
    instantane: dict[int, dict[int, bool]] = {}
    for pk, demande_id, question in (_points_actifs()
                                     .filter(patient_id=patient.pk,
                                             demande__statut=StatutDemande.A_ENVOYER)
                                     .values_list("pk", "demande_id", "question_ald")):
        instantane.setdefault(demande_id, {})[pk] = bool(question)
    return instantane


def _question_ald_toujours_posee(point: PointDemande) -> bool:
    """Le contrôle à jour pose-t-il encore la question ALD pour ce point ? (Pas encore
    recontrôlé : on le suppose.)"""
    if point.acte_id is not None:
        faits = _faits_du_point(Acte.objects.get(pk=point.acte_id))
        return True if faits is False else bool(faits[2])
    if point.ordonnance_id is None:
        return bool(point.question_ald)
    ordonnance = Ordonnance.objects.select_related("patient").get(pk=point.ordonnance_id)
    resultat = (ordonnance.controles or {}).get(services.CLE_SANS_ACTE)
    if resultat is None:
        return True
    return bool(resultat["question_ald"]) and services.ald_exigee(None, ordonnance.patient)


def _refaire_envoi(demande: DemandeMedecin, utilisateur=None) -> None:
    """Courrier « à envoyer » dont le contenu a changé : un envoi déjà préparé (« à
    confirmer », rien n'est parti) est annulé puis refait, à valider de nouveau."""
    envoi = demande.envoi
    if envoi is None or envoi.statut != StatutEnvoi.A_CONFIRMER:
        return  # rien de préparé : le courrier se compose à l'affichage, déjà à jour
    _annuler_envoi_perime(envoi, utilisateur, motif="question_ald_retiree")
    demande.envoi = None
    demande.objet = demande.corps = demande.canal = ""
    demande.save(update_fields=["envoi", "objet", "corps", "canal", "modifie_le"])
    tracer("demande_medecin_question_ald_retiree", demande, utilisateur=utilisateur,
           decision="D135")
    try:
        with transaction.atomic():
            if preparer_envoi(demande, utilisateur) is not None:
                _ouvrir_tache_valider(demande)
    except (envois.ErreurEnvoi, DocumentAltere, ParametresIncomplets, DemandeInvalide,
            regles_demandes.ModeleInvalide, regles_demandes.RienADemander, ErreurPDF,
            OSError) as erreur:
        # L'envoi se prépare de nouveau depuis l'écran de la demande.
        logger.warning("demande_medecin id=%s envoi_refait=echec (%s)", demande.pk,
                       type(erreur).__name__)


def questions_ald_reglees(patient: Patient, avant: dict[int, dict[int, bool]],
                          utilisateur=None) -> None:
    """Décision D135 : la fiche du patient dit maintenant s'il est en ALD (choix fait sur
    une ordonnance, ou fiche modifiée). Pour chaque point actif du patient dont la question
    ALD n'est plus posée par le contrôle à jour :

    - courrier « à envoyer » : la question est retirée du point ; si plus rien n'est à
      demander pour ce patient, le point est annulé ; un envoi déjà préparé est refait ;
    - courrier déjà parti : il ne change pas ; la question est notée réglée, comme une
      réponse, et le point se clôt quand plus rien n'y est attendu.
    Un acte sorti de l'attente clôt son point (débloqué), comme après un contrôle."""
    maintenant = horloge.maintenant()
    touchees = set(avant)
    points = (_points_actifs().filter(patient_id=patient.pk, question_ald=True,
                                      ald_repondue_le__isnull=True)
              .select_related("demande").order_by("pk"))
    for point in points:
        touchees.add(point.demande_id)
        if point.acte_id is not None and Acte.objects.filter(pk=point.acte_id).exclude(
                circuit=CircuitFacturation.E).exists():
            _actualiser_point(point)
            continue
        if _question_ald_toujours_posee(point):
            continue
        if point.demande.statut == StatutDemande.A_ENVOYER:
            point.question_ald = False
            point.save(update_fields=["question_ald", "modifie_le"])
            tracer("point_demande_question_ald_retiree", point, utilisateur=utilisateur,
                   demande=point.demande_id, decision="D135")
            if not point.demande_ordonnance:
                _clore_point(point, Resolution.ANNULE)
        else:
            point.ald_repondue_le = maintenant
            tracer("point_demande_ald_reglee", point, utilisateur=utilisateur,
                   demande=point.demande_id, decision="D135")
            _actualiser_point(point)
    for demande in DemandeMedecin.objects.filter(pk__in=touchees).order_by("pk"):
        _actualiser_demande(demande)
        demande = _recharger(demande)
        if demande.statut != StatutDemande.A_ENVOYER:
            continue
        maintenant_points = dict(demande.points.filter(actif=True, patient_id=patient.pk)
                                 .values_list("pk", "question_ald"))
        if maintenant_points != avant.get(demande.pk, {}):
            _refaire_envoi(demande, utilisateur)


def annuler_demande(demande: DemandeMedecin, utilisateur) -> DemandeMedecin:
    """Annule une demande ouverte : ses points sont libérés (les actes reviennent en
    attente), son envoi non parti est annulé, ses tâches sont closes."""
    if utilisateur is None:
        raise ValueError("Une annulation se fait par un utilisateur identifié.")
    demande = _recharger(demande)
    if demande.statut not in STATUTS_OUVERTS:
        return demande
    with transaction.atomic():
        for point in demande.points.filter(actif=True):
            _clore_point(point, Resolution.ANNULE)
        for envoi in (demande.envoi, demande.envoi_relance):
            if envoi is not None and envoi.statut in (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME,
                                                      StatutEnvoi.EN_ATTENTE_RESEAU):
                envois.annuler(envoi, utilisateur)
        for cle in (cle_valider(demande.pk), cle_relance(demande.pk), cle_decision(demande.pk)):
            taches.clore(cle, statut=Tache.Statut.ANNULEE, utilisateur=utilisateur)
        if demande.tache_appel_id is not None and demande.tache_appel.ouverte:
            taches.changer_statut(demande.tache_appel, Tache.Statut.ANNULEE, utilisateur=utilisateur)
        demande.statut = StatutDemande.ANNULEE
        demande.save(update_fields=["statut", "modifie_le"])
        tracer("demande_medecin_annulee", demande, utilisateur=utilisateur, motif="manuel")
    return demande


# --- Pour les écrans ----------------------------------------------------------------------


def fiche_appel(demande: DemandeMedecin) -> dict:
    """Ce qu'affiche la tâche d'appel (§6.11) : contact, numéro, motif, patients
    concernés, et les champs à remplir pendant l'appel (sur la fiche du médecin)."""
    demande = _recharger(demande)
    medecin = demande.medecin
    numero = medecin.telephone_secretariat or medecin.telephone_fixe or medecin.telephone_portable
    patients = list(dict.fromkeys(
        p.patient.reference for p in demande.points.filter(actif=True).select_related("patient")
    ))
    # Annuaire Santé local : aide à l'appel (numéro du site) et propositions à reprendre
    # sur la fiche ; aucune donnée de patient n'entre dans la recherche.
    proposition = proposition_annuaire(medecin)
    numeros_annuaire = []
    if proposition.fiche is not None:
        numeros_annuaire = [(site.libelle, numero) for site in proposition.fiche.sites
                            for numero in site.telephones]
    return {
        "demande": demande.pk,
        "medecin": medecin.pk,
        "medecin_nom": str(medecin),
        "numero": numero,
        "motif": ("obtenir une adresse du médecin (e-mail, Apicrypt, MSSanté ou adresse "
                  "postale) pour lui adresser la demande"),
        "patients": patients,
        "champs": ("email", "adresse_apicrypt", "adresse_mssante", "adeli", "notes"),
        "annuaire": proposition,
        "numeros_annuaire": numeros_annuaire,
    }


def medecins_a_appeler():
    """Médecins avec une tâche d'appel ouverte, triés par nombre d'actes en attente
    (§6.11 « Médecins à appeler »)."""
    return (
        Contact.objects.filter(
            demandes_medecin__statut=StatutDemande.A_ENVOYER,
            demandes_medecin__tache_appel__statut=Tache.Statut.A_FAIRE,
        )
        .annotate(nb_en_attente=Count("demandes_medecin__points",
                                      filter=Q(demandes_medecin__points__actif=True)))
        .order_by("-nb_en_attente", "nom", "prenom")
    )
