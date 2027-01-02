"""Demandes de bilan et visites (brief §5 étapes 1 et 2, §6.2, §8 « Demande »).

Parcours : une IDEC ou un aidant demande un bilan → la demande est saisie (l'ordonnance
jointe à l'e-mail de l'EHPAD est rangée tout de suite) → les demandes d'un lieu sont
regroupées et l'orthophoniste choisit un jour, qui crée LA visite de ce lieu à cette
date → l'établissement reçoit, après aperçu et confirmation, un e-mail d'annonce qui
liste les patients et les pièces à préparer → sur place, chaque demande devient un acte.

Règles tenues ici :
- l'agenda papier reste la référence : aucun planning, aucun contrôle de chevauchement ;
  une seule visite par date et par lieu (``services.visite_pour``) ;
- rien ne part sans aperçu ni confirmation (``apps.documents.envois``, simulation) ;
- l'annonce ne contient aucune donnée clinique (ni motif, ni note) et ne demande AUCUNE
  date pour l'ordonnance : la seule date citée est celle de la visite (brief §1) ;
- rien ne se supprime : une demande s'annule, avec un motif ;
- journal d'audit : identifiants et codes seulement, jamais un nom ni un texte saisi.
"""
from __future__ import annotations

import logging
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, timedelta

from django.db import transaction
from django.urls import reverse

from apps.referentiels.models import (
    Contact,
    ContactLieu,
    ContactPatient,
    Lieu,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache

from . import services
from .models import (
    NOM_A_IDENTIFIER,
    Acte,
    Demande,
    DemiJournee,
    Nomenclature,
    ParametresDemandes,
    StatutDemande,
    TypeActe,
    TypeNomenclature,
    Visite,
)

logger = logging.getLogger("ortho.actes")

FORMAT_DATE = "%d/%m/%Y"
SEPARATEUR_PIECES = " ; "


class DemandeInvalide(ValueError):
    """Opération refusée sur une demande (statut, lieu, patient manquant…)."""


# --- Lecture -----------------------------------------------------------------------------


def parametres() -> ParametresDemandes:
    return ParametresDemandes.charger()


def lieu_de(patient: Patient | None, lieu: Lieu | None) -> Lieu | None:
    """Lieu de la demande : celui saisi, sinon le lieu de vie du patient."""
    if lieu is not None:
        return lieu
    return patient.lieu_de_vie if patient is not None else None


def ordonnance_courante(demande: Demande):
    """Ordonnance de la demande, ou la dernière ordonnance corrigée qui la remplace."""
    from apps.ordonnances.models import Ordonnance

    if demande.ordonnance_id is None:
        return None
    courante = Ordonnance.objects.get(pk=demande.ordonnance_id)
    vues = {courante.pk}
    while True:
        suivante = Ordonnance.objects.filter(remplace=courante).order_by("-pk").first()
        if suivante is None or suivante.pk in vues:
            return courante
        vues.add(suivante.pk)
        courante = suivante


class EtatOrdonnanceDemande:
    """État de l'ordonnance d'une demande, pour la liste et l'annonce."""

    ABSENTE = "absente"
    A_CONTROLER = "a_controler"
    CONFORME = "conforme"
    NON_CONFORME = "non_conforme"

    LIBELLES = {
        ABSENTE: "Absente",
        A_CONTROLER: "Reçue, à contrôler",
        CONFORME: "Conforme",
        NON_CONFORME: "Non conforme",
    }


def etat_ordonnance(demande: Demande, ordonnance=None) -> str:
    from apps.ordonnances.models import Verdict

    ordonnance = ordonnance if ordonnance is not None else ordonnance_courante(demande)
    if ordonnance is None:
        return EtatOrdonnanceDemande.ABSENTE
    if ordonnance.verdict == Verdict.A_CONTROLER:
        return EtatOrdonnanceDemande.A_CONTROLER
    if ordonnance.verdict == Verdict.NON_CONFORME or ordonnance.question_ald:
        return EtatOrdonnanceDemande.NON_CONFORME
    return EtatOrdonnanceDemande.CONFORME


def demandes_de_visite(visite: Visite):
    return (Demande.objects.filter(visite=visite)
            .exclude(statut=StatutDemande.ANNULEE)
            .select_related("patient", "demandeur", "nomenclature_prevue", "acte")
            .order_by("statut", "pk"))


# --- Tâche « demande de bilan en attente » (brief §6.11) -----------------------------------


def cle_tache(demande: Demande) -> str:
    return f"demande:{demande.pk}:attente"


def _libelle_tache(demande: Demande, delai: int) -> str:
    # Aucun nom de patient dans un libellé de tâche.
    return (f"Demande de bilan en attente de planification depuis plus de {delai} jours "
            f"(demande n°{demande.pk} du {demande.date:%d/%m/%Y})")


def synchroniser_tache(demande: Demande, *, aujourd_hui: date | None = None,
                       delai: int | None = None, rouvrir: bool = False,
                       utilisateur=None) -> Tache | None:
    """Ouvre la tâche d'une demande à planifier depuis plus du délai, la clôt sinon.

    Idempotente. Une tâche close n'est rouverte que sur demande explicite (``rouvrir``),
    par exemple quand une visite planifiée est remise « à planifier ».
    """
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    delai = parametres().delai_attente_jours if delai is None else delai
    cle = cle_tache(demande)
    if demande.statut == StatutDemande.A_PLANIFIER:
        if demande.date <= aujourd_hui - timedelta(days=delai):
            return taches.ouvrir(
                Tache.Type.LIBRE, _libelle_tache(demande, delai), cle=cle, objet=demande,
                url_cible=reverse("actes:demande", args=[demande.pk]), rouvrir=rouvrir,
                utilisateur=utilisateur,
            )
        return taches.clore(cle, statut=Tache.Statut.ANNULEE, utilisateur=utilisateur)
    statut = Tache.Statut.ANNULEE if demande.statut == StatutDemande.ANNULEE else Tache.Statut.FAITE
    return taches.clore(cle, statut=statut, utilisateur=utilisateur)


def signaler_demandes_anciennes(aujourd_hui: date | None = None) -> int:
    """Ouvre une tâche pour chaque demande à planifier depuis plus du délai paramétré, et
    clôt celles devenues sans objet. Idempotente ; rend le nombre de tâches ouvertes."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    delai = parametres().delai_attente_jours
    ouvertes = 0
    with transaction.atomic():
        for demande in Demande.objects.filter(statut=StatutDemande.A_PLANIFIER):
            tache = synchroniser_tache(demande, aujourd_hui=aujourd_hui, delai=delai)
            if tache is not None and tache.ouverte:
                ouvertes += 1
        cles_ouvertes = Tache.objects.filter(
            statut=Tache.Statut.A_FAIRE, cle__startswith="demande:", cle__endswith=":attente",
            objet_type=Demande._meta.label_lower,
        ).values_list("objet_id", flat=True)
        for demande in Demande.objects.filter(pk__in=list(cles_ouvertes)).exclude(
                statut=StatutDemande.A_PLANIFIER):
            synchroniser_tache(demande, aujourd_hui=aujourd_hui, delai=delai)
    return ouvertes


# --- Saisie -----------------------------------------------------------------------------------


def creer_patient(*, nom: str, prenom: str, lieu: Lieu, date_naissance: date | None = None,
                  service: str = "", utilisateur=None) -> Patient:
    """Création rapide d'un patient dans le lieu de la demande (brief §3 : le minimum)."""
    patient = Patient(nom=nom.strip(), prenom=prenom.strip(), lieu_de_vie=lieu,
                      date_naissance=date_naissance, service=service.strip())
    patient.full_clean()
    patient.save()
    tracer("creation", patient, utilisateur=utilisateur, origine="demande")
    return patient


def creer_demandeur(*, type: str, nom: str, prenom: str = "", email: str = "",
                    telephone: str = "", lieu: Lieu | None = None, patient: Patient | None = None,
                    utilisateur=None) -> Contact:
    """Création rapide du demandeur, rattaché à son lieu (IDEC, secrétariat…) ou lié au
    patient (aidant, tuteur), pour ne jamais le ressaisir (brief §2)."""
    contact = Contact(type=type, nom=nom.strip(), prenom=prenom.strip(), email=email.strip(),
                      telephone_portable=telephone.strip())
    contact.full_clean()
    contact.save()
    tracer("creation", contact, utilisateur=utilisateur, origine="demande")
    famille = type in (TypeContact.AIDANT, TypeContact.TUTEUR_CURATEUR)
    # DÉCISION PROVISOIRE : un aidant ou un tuteur est lié au patient (rôle aidant ou
    # représentant légal) et rattaché au lieu seulement s'il s'agit d'un domicile ; les
    # autres demandeurs (IDEC, secrétariat…) sont rattachés au lieu.
    if lieu is not None and (not famille or lieu.type == TypeLieu.DOMICILE):
        lien, cree = ContactLieu.objects.get_or_create(contact=contact, lieu=lieu)
        if cree:
            tracer("rattachement", lieu, utilisateur=utilisateur, contact_id=contact.pk)
    if famille and patient is not None:
        role = (RoleContact.REPRESENTANT_LEGAL if type == TypeContact.TUTEUR_CURATEUR
                else RoleContact.AIDANT)
        lien, cree = ContactPatient.objects.get_or_create(patient=patient, contact=contact,
                                                          role=role)
        if cree:
            tracer("lien_contact", patient, utilisateur=utilisateur, lien_id=lien.pk, role=role)
    return contact


def creer_demande(*, date: date, canal: str, motif: str = "", patient: Patient | None = None,
                  nom_patient_libre: str = "", lieu: Lieu | None = None,
                  demandeur: Contact | None = None, nomenclature_prevue: Nomenclature | None = None,
                  note: str = "", type_bilan_prevu: str = TypeActe.BILAN_INITIAL,
                  utilisateur=None) -> Demande:
    """Enregistre une demande « à planifier ». Le lieu se déduit du patient s'il manque.
    ``type_bilan_prevu`` : « premier bilan » d'office, sauf choix fait à l'écran (D136)."""
    demande = Demande(
        date=date, canal=canal, motif=(motif or "").strip(), patient=patient,
        nom_patient_libre="" if patient is not None else (nom_patient_libre or "").strip(),
        lieu=lieu_de(patient, lieu), demandeur=demandeur,
        nomenclature_prevue=nomenclature_prevue, note=(note or "").strip(),
        type_bilan_prevu=type_bilan_prevu,
    )
    with transaction.atomic():
        demande.full_clean()
        demande.save()
        tracer("demande_creee", demande, utilisateur=utilisateur,
               lieu=demande.lieu_id, patient_identifie=patient is not None, canal=canal)
        synchroniser_tache(demande, utilisateur=utilisateur)
    logger.info("demande_creee demande=%s", demande.pk)
    return demande


def importer_ordonnance(demande: Demande, contenu: bytes, *, extension: str,
                        utilisateur=None):
    """Range l'ordonnance jointe à la demande (pièce jointe de l'e-mail de l'EHPAD) par
    ``apps.ordonnances.services.importer_ordonnance`` : fichier d'origine intact, verdict
    « à contrôler », acte prévu = acte envisagé de la demande (brief §6.2, §6.3)."""
    from apps.ordonnances import services as services_ordonnances

    from .forms import prescripteur_par_defaut

    demande = Demande.objects.select_related("patient").get(pk=demande.pk)
    if demande.patient is None:
        raise DemandeInvalide("Identifiez le patient pour ranger l'ordonnance dans son dossier.")
    if demande.ordonnance_id is not None:
        raise DemandeInvalide("Cette demande a déjà une ordonnance : une ordonnance corrigée "
                              "s'importe depuis la fiche de l'ordonnance.")
    if not demande.ouverte:
        raise DemandeInvalide("Demande close : l'ordonnance s'importe depuis l'écran des "
                              "ordonnances.")
    nom = f"ordonnance-{horloge.aujourdhui():%Y-%m-%d}{extension}"
    with transaction.atomic():
        # Rattachement d'office suspendu : cette ordonnance va à CETTE demande.
        jeton = _RATTACHEMENT_SUSPENDU.set(True)
        try:
            ordonnance = services_ordonnances.importer_ordonnance(
                contenu, nom=nom, patient=demande.patient,
                prescripteur=prescripteur_par_defaut(demande.patient), utilisateur=utilisateur,
            )
        finally:
            _RATTACHEMENT_SUSPENDU.reset(jeton)
        if demande.nomenclature_prevue_id is not None:
            ordonnance.nomenclature_prevue_id = demande.nomenclature_prevue_id
            ordonnance.save(update_fields=["nomenclature_prevue", "modifie_le"])
        demande.ordonnance = ordonnance
        demande.save(update_fields=["ordonnance", "modifie_le"])
        tracer("demande_ordonnance", demande, utilisateur=utilisateur, ordonnance=ordonnance.pk)
    return ordonnance


# --- Rattachement d'office d'une ordonnance importée (décision D24) ----------------------

ACTION_RATTACHEMENT_AUTO = "demande_ordonnance_auto"
_RATTACHEMENT_SUSPENDU: ContextVar[bool] = ContextVar("rattachement_suspendu", default=False)


def rattacher_ordonnance_d_office(ordonnance) -> Demande | None:
    """Une ordonnance importée pour un patient va d'office à sa demande de bilan ouverte
    (à planifier ou planifiée) qui n'a pas encore d'ordonnance, la plus ancienne d'abord.
    Une ordonnance qui en remplace une autre prend sa place sur les demandes ouvertes qui
    portaient l'ancienne. Jamais une demande réalisée ou annulée. Idempotente : une
    ordonnance déjà portée par une demande ne bouge plus. Rend la demande modifiée.

    Appelée par le receveur ``post_save`` d'``Ordonnance`` (``apps.actes.signals``), à la
    création ; journal : identifiants seulement.
    """
    if _RATTACHEMENT_SUSPENDU.get() or ordonnance.patient_id is None:
        return None
    ouvertes = (StatutDemande.A_PLANIFIER, StatutDemande.PLANIFIEE)
    with transaction.atomic():
        if Demande.objects.filter(ordonnance_id=ordonnance.pk).exists():
            return None
        if ordonnance.remplace_id is not None:
            remplacees = list(Demande.objects.select_for_update().filter(
                ordonnance_id=ordonnance.remplace_id, statut__in=ouvertes,
                patient_id=ordonnance.patient_id).order_by("date", "pk"))
            for demande in remplacees:
                demande.ordonnance_id = ordonnance.pk
                demande.save(update_fields=["ordonnance", "modifie_le"])
                tracer(ACTION_RATTACHEMENT_AUTO, demande, ordonnance=ordonnance.pk,
                       remplace=ordonnance.remplace_id)
            if remplacees:
                logger.info("demande_ordonnance_auto demande=%s ordonnance=%s",
                            remplacees[0].pk, ordonnance.pk)
                return remplacees[0]
        demande = (Demande.objects.select_for_update()
                   .filter(patient_id=ordonnance.patient_id, statut__in=ouvertes,
                           ordonnance__isnull=True)
                   .order_by("date", "pk").first())
        if demande is None:
            return None
        demande.ordonnance_id = ordonnance.pk
        demande.save(update_fields=["ordonnance", "modifie_le"])
        tracer(ACTION_RATTACHEMENT_AUTO, demande, ordonnance=ordonnance.pk, remplace=None)
        if demande.nomenclature_prevue_id is not None and ordonnance.nomenclature_prevue_id is None:
            # Même pré-remplissage qu'à l'import depuis la demande : l'acte prévu.
            type(ordonnance).objects.filter(pk=ordonnance.pk).update(
                nomenclature_prevue_id=demande.nomenclature_prevue_id)
    logger.info("demande_ordonnance_auto demande=%s ordonnance=%s", demande.pk, ordonnance.pk)
    return demande


def identifier_patient(demande: Demande, patient: Patient, utilisateur=None) -> Demande:
    """Rattache le patient enfin identifié ; le lieu vide se déduit de son lieu de vie.

    Suite (décision D75, ``jour_j.apres_identification``) : fiches « patient » de la
    demande retirées ; pour un bilan vide dont l'ordonnance a été scannée, la photo devient
    l'ordonnance du patient, et l'acte et le compte rendu sont préparés."""
    from . import jour_j

    with transaction.atomic():
        demande = Demande.objects.select_for_update().get(pk=demande.pk)
        if not demande.ouverte:
            raise DemandeInvalide("Demande close : le patient ne se change plus.")
        if demande.patient_id is not None:
            raise DemandeInvalide("Le patient de cette demande est déjà identifié.")
        demande.patient = patient
        demande.lieu = lieu_de(patient, demande.lieu)
        demande.full_clean()
        demande.save(update_fields=["patient", "lieu", "modifie_le"])
        tracer("demande_patient", demande, utilisateur=utilisateur, patient=patient.pk)
        jour_j.apres_identification(demande, utilisateur)
    return Demande.objects.get(pk=demande.pk)


# --- Planification : choisir un jour crée la visite ------------------------------------------


def planifier(demandes, date_visite: date, lieu: Lieu, utilisateur=None, *,
              demi_journee: str | None = None) -> Visite:
    """Rattache les demandes à LA visite de ce lieu à cette date, créée si besoin.

    Aucune contrainte de planning ni contrôle de chevauchement (brief §3) : l'agenda
    papier reste la référence. ``demi_journee`` (« matin », « apres_midi ») : moment
    proposé à l'établissement (décision D75) ; vide ou None : celui de la visite ne
    change pas.
    """
    ids = sorted({d.pk for d in demandes})
    if not ids:
        raise DemandeInvalide("Cochez au moins une demande.")
    if date_visite is None:
        raise DemandeInvalide("Choisissez le jour de la visite.")
    with transaction.atomic():
        choisies = list(Demande.objects.select_for_update().filter(pk__in=ids))
        if len(choisies) != len(ids):
            raise DemandeInvalide("Demande introuvable.")
        for demande in choisies:
            if demande.statut != StatutDemande.A_PLANIFIER:
                raise DemandeInvalide(f"La demande n°{demande.pk} n'est plus à planifier.")
            if demande.lieu_id != lieu.pk:
                raise DemandeInvalide(f"La demande n°{demande.pk} est d'un autre lieu.")
        existait = Visite.objects.filter(date=date_visite, lieu=lieu).exists()
        visite = services.visite_pour(date_visite, lieu)
        if not existait:
            tracer("visite_creee", visite, utilisateur=utilisateur, lieu=lieu.pk)
        if demi_journee:
            visite = fixer_demi_journee(visite, demi_journee, utilisateur)
        for demande in choisies:
            demande.statut = StatutDemande.PLANIFIEE
            demande.visite = visite
            demande.save(update_fields=["statut", "visite", "modifie_le"])
            tracer("demande_statut", demande, utilisateur=utilisateur,
                   de=StatutDemande.A_PLANIFIER, vers=StatutDemande.PLANIFIEE, visite=visite.pk)
            synchroniser_tache(demande, utilisateur=utilisateur)
    logger.info("demandes_planifiees visite=%s nombre=%s", visite.pk, len(ids))
    return visite


def fixer_demi_journee(visite: Visite, valeur: str, utilisateur=None) -> Visite:
    """Moment de la visite (matin, après-midi, ou sans précision). Information
    d'organisation : deux passages le même jour au même lieu restent UNE visite.
    # DÉCISION PROVISOIRE : le dernier moment choisi pour une visite l'emporte."""
    valeur = valeur or DemiJournee.SANS
    if valeur not in DemiJournee.values:
        raise DemandeInvalide("Choisissez le matin ou l'après-midi.")
    with transaction.atomic():
        visite = Visite.objects.select_for_update().get(pk=visite.pk)
        if visite.demi_journee != valeur:
            avant = visite.demi_journee
            visite.demi_journee = valeur
            visite.save(update_fields=["demi_journee", "modifie_le"])
            tracer("visite_demi_journee", visite, utilisateur=utilisateur, de=avant,
                   vers=valeur)
    return visite


def deplacer(demande: Demande, date_visite: date | None, utilisateur=None) -> Demande:
    """Change le jour d'une demande planifiée (autre visite du même lieu), ou la remet
    « à planifier » (``date_visite`` vide). La visite quittée reste : rien ne se supprime."""
    with transaction.atomic():
        demande = Demande.objects.select_for_update().select_related("lieu").get(pk=demande.pk)
        if demande.statut != StatutDemande.PLANIFIEE:
            raise DemandeInvalide("Seule une demande planifiée change de jour.")
        ancienne = demande.visite_id
        if date_visite is None:
            demande.statut = StatutDemande.A_PLANIFIER
            demande.visite = None
        else:
            existait = Visite.objects.filter(date=date_visite, lieu=demande.lieu).exists()
            demande.visite = services.visite_pour(date_visite, demande.lieu)
            if not existait:
                tracer("visite_creee", demande.visite, utilisateur=utilisateur,
                       lieu=demande.lieu_id)
        demande.save(update_fields=["statut", "visite", "modifie_le"])
        tracer("demande_statut", demande, utilisateur=utilisateur, de=StatutDemande.PLANIFIEE,
               vers=demande.statut, visite_quittee=ancienne, visite=demande.visite_id)
        synchroniser_tache(demande, rouvrir=date_visite is None, utilisateur=utilisateur)
    return demande


# --- De la demande à l'acte ---------------------------------------------------------------------


def creer_acte(demande: Demande, utilisateur=None) -> Acte:
    """Crée l'acte pré-rempli de la demande planifiée, à la date de sa visite, par
    ``services.enregistrer_acte`` ; reporte la carte Vitale notée avant le bilan (D88) ;
    rattache l'ordonnance déjà reçue (``apps.ordonnances.services.lier_acte``) ; la
    demande passe à « réalisée »."""
    from apps.ordonnances import services as services_ordonnances

    from .forms import prescripteur_par_defaut

    with transaction.atomic():
        demande = (Demande.objects.select_for_update()
                   .select_related("patient", "visite", "nomenclature_prevue").get(pk=demande.pk))
        if demande.statut != StatutDemande.PLANIFIEE or demande.visite is None:
            raise DemandeInvalide("Seule une demande planifiée devient un acte.")
        if demande.patient is None:
            raise DemandeInvalide("Identifiez d'abord le patient de cette demande.")
        if demande.nomenclature_prevue is None:
            raise DemandeInvalide("Choisissez d'abord l'acte envisagé de cette demande.")
        ordonnance = ordonnance_courante(demande)
        nomenclature = demande.nomenclature_prevue
        # Décision D136 : « premier bilan » ou « renouvellement » choisi à l'ajout du bilan
        # (« premier bilan » d'office pour une demande créée sans personne pour choisir) ;
        # il reste modifiable ensuite sur l'acte.
        type_acte = (TypeActe.SEANCE if nomenclature.type == TypeNomenclature.SEANCE
                     else demande.type_bilan_prevu or TypeActe.BILAN_INITIAL)
        prescripteur = None
        if ordonnance is not None and ordonnance.prescripteur_id is not None:
            prescripteur = ordonnance.prescripteur
        acte = services.enregistrer_acte(Acte(
            patient=demande.patient,
            date=demande.visite.date,
            visite=demande.visite,
            type=type_acte,
            nomenclature=nomenclature,
            prescripteur=prescripteur or prescripteur_par_defaut(demande.patient),
            # Décisions D88 et D137 : la carte Vitale et l'attestation de droits notées
            # avant le bilan sont reportées sur l'acte.
            carte_vitale=demande.carte_vitale_lue,
            attestation_droits=demande.attestation_droits_lue,
        ))
        tracer("acte_saisi", acte, utilisateur=utilisateur, visite=demande.visite_id,
               circuit=acte.circuit, demande=demande.pk)
        if ordonnance is not None:
            services_ordonnances.lier_acte(ordonnance, acte, utilisateur)
        demande.statut = StatutDemande.REALISEE
        demande.acte = acte
        demande.save(update_fields=["statut", "acte", "modifie_le"])
        tracer("demande_statut", demande, utilisateur=utilisateur, de=StatutDemande.PLANIFIEE,
               vers=StatutDemande.REALISEE, acte=acte.pk)
        synchroniser_tache(demande, utilisateur=utilisateur)
    logger.info("demande_realisee demande=%s acte=%s", demande.pk, acte.pk)
    return Acte.objects.get(pk=acte.pk)


def annuler(demande: Demande, note: str, utilisateur=None) -> Demande:
    """Annule une demande ouverte, avec son motif (jamais de suppression)."""
    note = (note or "").strip()
    if not note:
        raise DemandeInvalide("Indiquez pourquoi la demande est annulée.")
    with transaction.atomic():
        demande = Demande.objects.select_for_update().get(pk=demande.pk)
        if not demande.ouverte:
            raise DemandeInvalide("Seule une demande à planifier ou planifiée s'annule.")
        avant = demande.statut
        demande.statut = StatutDemande.ANNULEE
        demande.note_annulation = note
        demande.annulee_le = horloge.maintenant()
        demande.save(update_fields=["statut", "note_annulation", "annulee_le", "modifie_le"])
        # Le motif saisi n'entre pas au journal (texte libre).
        tracer("demande_statut", demande, utilisateur=utilisateur, de=avant,
               vers=StatutDemande.ANNULEE)
        synchroniser_tache(demande, utilisateur=utilisateur)
    return demande


# --- E-mail d'annonce à l'établissement (brief §6.2) -------------------------------------------


@dataclass(frozen=True)
class Destinataire:
    cle: str             # « lieu » ou « contact:<pk> »
    libelle: str
    adresse: str
    contact: Contact | None = None


# Contacts d'un établissement à qui proposer un passage, dans l'ordre proposé (D149). Le mail
# nomme les patients : ni famille, ni tuteur, ni notaire, ni médecin prescripteur.
TYPES_ANNONCE = (
    TypeContact.IDEC, TypeContact.INFIRMIERE, TypeContact.SECRETARIAT,
    TypeContact.MEDECIN_COORD, TypeContact.DIRECTEUR, TypeContact.DIRECTEUR_ADJOINT,
    TypeContact.DIETETICIENNE, TypeContact.HOTESSE_REPAS, TypeContact.AUTRE,
)


def destinataires_annonce(visite: Visite) -> list[Destinataire]:
    """Adresses possibles de l'annonce, la première étant proposée par défaut.

    Établissement : son e-mail, puis ses contacts (``TYPES_ANNONCE``), puis les demandeurs.
    Domicile : pas d'annonce à un établissement ; seulement les demandeurs (l'aidant).
    # DÉCISION PROVISOIRE : un médecin demandeur ne reçoit pas l'annonce.
    """
    lieu = visite.lieu
    resultat: list[Destinataire] = []
    vus: set[str] = set()

    def ajouter(cle, libelle, adresse, contact=None):
        adresse = (adresse or "").strip()
        if adresse and adresse.lower() not in vus:
            vus.add(adresse.lower())
            resultat.append(Destinataire(cle, libelle, adresse, contact))

    domicile = lieu.type == TypeLieu.DOMICILE
    if not domicile:
        ajouter("lieu", f"{lieu} — e-mail de l'établissement", lieu.email)
        rattaches = (ContactLieu.objects.filter(
            lieu=lieu, archive_le__isnull=True, contact__archive_le__isnull=True,
            contact__type__in=TYPES_ANNONCE,
        ).select_related("contact").order_by("contact__nom", "contact__pk"))
        for lien in sorted(rattaches, key=lambda r: TYPES_ANNONCE.index(r.contact.type)):
            c = lien.contact
            ajouter(f"contact:{c.pk}", f"{c} — {c.get_type_display()}", c.email, c)
    for demande in demandes_de_visite(visite):
        c = demande.demandeur
        if c is None or c.archive_le is not None or c.type == TypeContact.MEDECIN:
            continue
        ajouter(f"contact:{c.pk}", f"{c} — {c.get_type_display()}, demandeur", c.email, c)
    return resultat


def _payeur_joignable(patient: Patient | None) -> bool:
    if patient is None:
        return False
    payeur = patient.destinataire_facture()
    return payeur is not None and payeur.archive_le is None and payeur.joignable_comme_payeur


def _signature() -> str:
    from apps.socle.models import ParametresCabinet

    cabinet = ParametresCabinet.charger()
    lignes = [" ".join(p for p in (cabinet.prenom, cabinet.nom) if p).strip(),
              (cabinet.telephone or "").strip()]
    return "\n".join(l for l in lignes if l)


def _libelle_ordonnance(intitule: str) -> str:
    """Libellé exact à recopier, réglé comme dans les courriers aux médecins (§6.3)."""
    from apps.ordonnances.models import ParametresOrdonnances
    from regles.demandes_medecin import libelle_demande

    return libelle_demande(intitule, ParametresOrdonnances.charger().vers_modele_courrier())


MOIS_EN_LETTRES = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                   "septembre", "octobre", "novembre", "décembre")
JOURS_EN_LETTRES = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def jour_en_lettres(jour: date) -> str:
    """« mardi 17 novembre 2026 », « mardi 1er décembre 2026 »."""
    numero = "1er" if jour.day == 1 else str(jour.day)
    return (f"{JOURS_EN_LETTRES[jour.weekday()]} {numero} "
            f"{MOIS_EN_LETTRES[jour.month - 1]} {jour.year}")


def texte_creneau(visite: Visite, p: ParametresDemandes | None = None) -> str:
    """« , dans la matinée », « , dans l'après-midi », ou rien (moment non précisé)."""
    p = p or parametres()
    texte = {DemiJournee.MATIN: p.creneau_matin,
             DemiJournee.APRES_MIDI: p.creneau_apres_midi}.get(visite.demi_journee, "")
    texte = (texte or "").strip()
    return f", {texte}" if texte else ""


# Messages déclarés à l'écran « Messages » dont les textes composent l'annonce.
CODES_ANNONCE = ("actes.annonce_visite", "actes.annonce_pieces")


def textes_annonce(visite: Visite, contact=None) -> ParametresDemandes:
    """Textes de l'annonce, personnalisés pour le destinataire et l'établissement visité
    (décision D100 : contact, sinon établissement, sinon modèle par défaut)."""
    from apps.documents.personnalisation import personnaliser

    return personnaliser(parametres(), CODES_ANNONCE, contact=contact, lieu=visite.lieu)


def composer_annonce(visite: Visite, contact=None) -> tuple[str, str]:
    """Objet et corps de l'e-mail de proposition de passage (décision D75) : le jour et la
    demi-journée proposés, à confirmer ; un bloc par patient nommé et ses pièces ; les
    bilans demandés sans nom sont comptés (« Et 2 autres patients… ») ; l'invitation à
    envoyer dès maintenant les ordonnances EN RÉPONSE au message, quand il en manque.

    Ni motif, ni note, ni date de naissance : nom du patient et intitulé de l'acte
    seulement. Aucune date n'est demandée pour l'ordonnance.
    # DÉCISION PROVISOIRE : dans un lieu en dotation globale (l'établissement paie,
    # circuits A et B), ni carte Vitale ni coordonnées du payeur ne sont demandées.
    # DÉCISION PROVISOIRE : le rappel « à domicile » et l'invitation à envoyer les
    # ordonnances n'apparaissent que si au moins une ordonnance reste à faire établir.
    # DÉCISION PROVISOIRE : l'envoi des ordonnances se fait en réponse à l'e-mail (la
    # boîte mail est relevée par le logiciel) ; un vrai lien de dépôt demanderait un
    # service en ligne (question posée à l'utilisateur).
    """
    visite = Visite.objects.select_related("lieu").get(pk=visite.pk)
    p = textes_annonce(visite, contact)
    lieu = visite.lieu
    dotation = lieu.en_dotation_globale
    date_visite = visite.date.strftime(FORMAT_DATE)
    jour_visite = jour_en_lettres(visite.date)
    creneau = texte_creneau(visite, p)

    blocs: dict[tuple, dict] = {}
    sans_nom = {"nombre": 0, "objet": None, "ordonnances": [], "a_etablir": False}
    for demande in demandes_de_visite(visite):
        if demande.sans_nom:
            bloc = sans_nom
            bloc["nombre"] += 1
        else:
            cle = (("p", demande.patient_id) if demande.patient_id is not None
                   else ("l", (demande.nom_patient_libre or "").strip().lower(), demande.pk))
            bloc = blocs.setdefault(cle, {"patient": demande.designation_patient,
                                          "objet": demande.patient, "ordonnances": [],
                                          "a_etablir": False})
        etat = etat_ordonnance(demande)
        if etat == EtatOrdonnanceDemande.ABSENTE:
            if demande.nomenclature_prevue is not None:
                texte = p.piece_ordonnance.format(
                    libelle=_libelle_ordonnance(demande.nomenclature_prevue.libelle))
            else:
                texte = p.piece_ordonnance_sans_intitule
        else:
            texte = {
                EtatOrdonnanceDemande.A_CONTROLER: p.ordonnance_a_controler,
                EtatOrdonnanceDemande.CONFORME: p.ordonnance_recue,
                EtatOrdonnanceDemande.NON_CONFORME: p.ordonnance_non_conforme,
            }[etat]
        if texte not in bloc["ordonnances"]:
            bloc["ordonnances"].append(texte)
        bloc["a_etablir"] = bloc["a_etablir"] or etat == EtatOrdonnanceDemande.ABSENTE

    def pieces_de(bloc) -> str:
        pieces = []
        if not dotation:
            pieces.append(p.piece_vitale)
            if not _payeur_joignable(bloc["objet"]):
                pieces.append(p.piece_payeur)
        pieces.extend(bloc["ordonnances"])
        return SEPARATEUR_PIECES.join(pieces)

    lignes = [p.ligne_patient.format(patient=bloc["patient"], pieces=pieces_de(bloc))
              for bloc in blocs.values()]
    if sans_nom["nombre"] == 1:
        lignes.append(p.ligne_autre_un.format(pieces=pieces_de(sans_nom)))
    elif sans_nom["nombre"] > 1:
        lignes.append(p.ligne_autres.format(nombre=sans_nom["nombre"],
                                            pieces=pieces_de(sans_nom)))

    variables = {"date_visite": date_visite, "jour_visite": jour_visite, "creneau": creneau,
                 "lieu": lieu.nom_affichage}
    objet = p.objet_annonce.format(**variables)
    parties = [p.introduction_annonce.format(**variables), "\n".join(lignes)]
    a_etablir = sans_nom["a_etablir"] or any(b["a_etablir"] for b in blocs.values())
    if a_etablir:
        parties.append(p.invitation_ordonnances)
        parties.append(p.rappel_a_domicile)
    parties.append(p.formule_fin.format(signature=_signature()).rstrip())
    return objet, "\n\n".join(x.strip("\n") for x in parties if x.strip())


def envois_annonce(visite: Visite):
    from apps.documents.models import Envoi

    return Envoi.objects.filter(objet_type=Visite._meta.label_lower,
                                objet_id=visite.pk).order_by("-pk")


def preparer_annonce(visite: Visite, cle_destinataire: str, utilisateur=None):
    """Prépare l'envoi « à confirmer » de l'annonce au destinataire choisi. Rien ne part.

    Une annonce encore à confirmer de la même visite est annulée : seul le dernier
    aperçu peut être confirmé.
    """
    from apps.documents import envois
    from apps.documents.models import CanalEnvoi, StatutEnvoi

    if not demandes_de_visite(visite).exists():
        raise DemandeInvalide("Aucune demande planifiée pour cette visite : rien à annoncer.")
    choix = {d.cle: d for d in destinataires_annonce(visite)}
    destinataire = choix.get(cle_destinataire)
    if destinataire is None:
        raise DemandeInvalide("Choisissez un destinataire de l'annonce.")
    from apps.documents.personnalisation import mention

    objet, corps = composer_annonce(visite, destinataire.contact)
    with transaction.atomic():
        for ancien in envois_annonce(visite).filter(statut=StatutEnvoi.A_CONFIRMER):
            envois.annuler_automatiquement(ancien, "nouvel_apercu")
        envoi = envois.preparer(
            canal=CanalEnvoi.EMAIL, destinataire=destinataire.contact,
            adresse=destinataire.adresse, objet=objet, corps=corps, objet_lie=visite,
            texte_personnalise=mention(textes_annonce(visite, destinataire.contact)),
        )
        tracer("annonce_preparee", visite, utilisateur=utilisateur, envoi=envoi.pk)
    return envoi


# --- Historique du patient -------------------------------------------------------------------


def demandes_du_patient(patient):
    """Fournisseur pour ``apps.referentiels.views.enregistrer_historique``.

    Ni motif, ni note : « Demande de bilan — à planifier ».
    """
    elements = []
    for demande in Demande.objects.filter(patient=patient).order_by("-date", "-pk"):
        libelle = f"Demande de bilan — {demande.get_statut_display().lower()}"
        elements.append((demande.date, libelle, reverse("actes:demande", args=[demande.pk])))
    return elements
