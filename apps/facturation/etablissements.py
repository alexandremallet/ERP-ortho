"""Factures d'établissement (brief §4 « Dotation globale », §6.1 « Facturation du lieu »,
§6.8, §7 circuits A et B, « Déplacement » règle 5, « Factures », « Référence de
paiement » règle 3 ; lot 6).

Un lieu en dotation globale finance lui-même les soins : chaque acte réalisé y crée une
créance « établissement » de ``acte.part_etablissement`` (acte + déplacement s'il le
porte, voir ``creances.synchroniser_creances``). Ce module regroupe ces créances en
factures :

    actes_a_facturer(lieu, debut, fin)                 lecture seule
    preparer_brouillons_etablissement(lieu, debut, fin) brouillons sans numéro, idempotent
    services.emettre / services.annuler_facture       numéro commun, figement ; annulation
    preparer_envoi_etablissement(facture)              Envoi « a_confirmer » ou tâche
    services.envoyer                                   seul départ, après confirmation

- circuit B (facture mensuelle) : UNE facture par entité de facturation (EHPAD, SMR),
  ou une seule au nom du lieu s'il n'en porte pas, pour tous les patients de la période ;
- circuit A (facture par patient) : une facture par patient (et par entité), N actes.

Lignes : une ligne « acte » par acte, puis ses lignes IF et IK s'il porte le
déplacement. Le PDF les regroupe en une rangée par acte (date, résident, type de
prestation, cotation NGAP, montant de l'acte, IF, IK, total). Le déplacement suit l'acte
qui le porte (§7 Déplacement, règles 1, 2 et 5) : il apparaît une fois par date de
visite, sur la facture de l'entité de cet acte, jamais deux fois.

Invariant vérifié à chaque préparation et à l'émission : total de la facture = somme
des lignes = somme des ``part_etablissement`` des actes facturés.

Aucune note de séance, aucune donnée clinique : seuls l'intitulé de l'acte, sa cotation
et ses montants sont repris.

# DÉCISION PROVISOIRE : les factures d'établissement prennent leur numéro dans la même
# série que les factures des patients (brief §7 Factures, règle 1 : séries éventuelles
# « à paramétrer », §14 « Numéro de facture »).
# DÉCISION PROVISOIRE : les colonnes « part Sécurité sociale », « part mutuelle » et
# « passage Vitale » du modèle actuel ne sont pas reprises (question ouverte du §14).
# DÉCISION PROVISOIRE : envoi par e-mail seulement ; sans adresse, une tâche (pas de
# courrier postal de repli : le brief ne le prévoit que pour les payeurs, §6.5).
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.urls import NoReverseMatch, reverse

from apps.actes.models import Acte, CircuitFacturation, Realisation, TypeActe
from apps.documents import envois as service_envois
from apps.documents.models import CanalEnvoi, Envoi
from apps.referentiels.models import EntiteFacturation, Lieu, ModeFacturation
from apps.socle import taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from regles.argent import ZERO
from regles.relances import reference_paiement

from .creances import abandonner_brouillon, creances_etablissement_a_facturer
from .messages import date_fr, euros, message_envoi_facture_etablissement, nombre_fr, periode_fr
from .models import (
    Creance,
    Debiteur,
    Facture,
    LigneFacture,
    NatureLigne,
    StatutCreance,
    StatutFacture,
    TypeFacture,
)

logger = logging.getLogger("ortho.facturation")

CIRCUITS_ETABLISSEMENT = (CircuitFacturation.A, CircuitFacturation.B)
MODES_DOTATION = (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, ModeFacturation.ETABLISSEMENT_MENSUEL)


# --- Erreurs (mêmes classes que les factures des patients) ----------------------------


def _erreurs():
    from . import services

    return services


# --- Clés des tâches -------------------------------------------------------------------


def cle_tache_rattachement(lieu_id: int, patient_id: int) -> str:
    return f"rattacher:entite:lieu:{lieu_id}:patient:{patient_id}"


def cle_coordonnees_facturation(lieu_id: int) -> str:
    return f"coordonnees:facturation:lieu:{lieu_id}"


def _url(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


# --- Lieux et entités ---------------------------------------------------------------------


def lieux_en_dotation():
    """Lieux actifs en dotation globale (facture par patient ou mensuelle)."""
    return Lieu.objects.actifs().filter(mode_facturation__in=MODES_DOTATION).order_by(
        "nom_affichage", "pk")


def entites_actives(lieu: Lieu) -> list[EntiteFacturation]:
    return list(EntiteFacturation.objects.actifs().filter(lieu=lieu).order_by("nom", "pk"))


def entite_de(acte: Acte, entites: list[EntiteFacturation] | None = None
              ) -> EntiteFacturation | None:
    """Entité de facturation de l'acte : celle du patient si elle appartient au lieu de la
    visite ; sinon l'entité unique du lieu s'il n'en porte qu'une ; sinon None.

    None sur un lieu qui porte plusieurs entités : l'acte est « à rattacher »
    (``est_a_rattacher``), il n'entre dans aucune facture et une tâche le signale.

    # DÉCISION PROVISOIRE : question ouverte du brief §14 « comment rattacher un patient
    # à l'EHPAD ou au SMR » ; rattachement par la fiche patient (``entite_facturation``).
    # Un lieu à une seule entité lui envoie tous ses actes ; un lieu sans entité est
    # facturé à son propre nom.
    """
    lieu_id = acte.visite.lieu_id
    if entites is None:
        entites = entites_actives(acte.visite.lieu)
    patient = acte.patient
    if patient.entite_facturation_id:
        entite = patient.entite_facturation
        if entite.lieu_id == lieu_id:
            return entite
    if len(entites) == 1:
        return entites[0]
    return None


def est_a_rattacher(acte: Acte, entites: list[EntiteFacturation] | None = None) -> bool:
    if entites is None:
        entites = entites_actives(acte.visite.lieu)
    return len(entites) >= 2 and entite_de(acte, entites) is None


def signaler_rattachement(acte: Acte) -> Tache | None:
    """Ouvre (ou clôt) la tâche « rattacher le patient à une entité de facturation »
    d'un acte facturable à un établissement. Aucun nom de patient dans le libellé : la
    liste « à faire » s'affiche à l'accueil.

    # DÉCISION PROVISOIRE : tâche de type « champ obligatoire vide » (§6.11), une par
    # patient et par lieu, qui ouvre la fiche patient.
    """
    acte = Acte.objects.select_related("visite__lieu", "patient__entite_facturation").get(
        pk=acte.pk)
    lieu = acte.visite.lieu
    cle = cle_tache_rattachement(lieu.pk, acte.patient_id)
    libre = Creance.objects.filter(
        acte=acte, debiteur=Debiteur.ETABLISSEMENT, statut=StatutCreance.OUVERTE,
    ).exclude(facture__statut__in=(StatutFacture.EMISE, StatutFacture.ENVOYEE,
                                   StatutFacture.PAYEE)).exists()
    if libre and acte.circuit in CIRCUITS_ETABLISSEMENT and est_a_rattacher(acte):
        return taches.ouvrir(
            Tache.Type.CHAMP_OBLIGATOIRE,
            f"Rattacher le patient n°{acte.patient_id} à une entité de facturation de "
            f"{lieu} (acte n°{acte.pk} du {acte.date:%d/%m/%Y})",
            cle=cle, objet=acte.patient, url_cible=_url("referentiels:patient", acte.patient_id),
            rouvrir=True,
        )
    taches.clore(cle)
    return None


# --- Actes à facturer ------------------------------------------------------------------------


def _creances_periode(lieu: Lieu, debut: date, fin: date):
    if debut > fin:
        raise ValueError("Le début de la période suit sa fin.")
    return (
        creances_etablissement_a_facturer(lieu)
        .filter(acte__date__gte=debut, acte__date__lte=fin,
                acte__circuit__in=CIRCUITS_ETABLISSEMENT,
                acte__realisation=Realisation.REALISE)
        .select_related("acte__patient__entite_facturation", "acte__visite__lieu",
                        "acte__nomenclature", "acte__grille", "facture")
        .order_by("acte__date", "acte__patient__nom", "acte__patient__prenom", "acte_id")
    )


def actes_a_facturer(lieu: Lieu, debut: date, fin: date):
    """Actes en circuit A ou B du lieu, réalisés dans la période (bornes comprises),
    dont la créance établissement n'est pas encore sur une facture émise."""
    ids = _creances_periode(lieu, debut, fin).values("acte_id")
    return (Acte.objects.filter(pk__in=ids)
            .select_related("patient", "nomenclature", "visite")
            .order_by("date", "patient__nom", "patient__prenom", "pk"))


@dataclass(frozen=True)
class Cle:
    """Une facture à préparer : circuit, entité (ou aucune), patient (circuit A)."""

    circuit: str
    entite_id: int | None
    patient_id: int | None


def _cle(acte: Acte, entite: EntiteFacturation | None) -> Cle:
    patient_id = acte.patient_id if acte.circuit == CircuitFacturation.A else None
    return Cle(acte.circuit, entite.pk if entite else None, patient_id)


def _repartir(lieu: Lieu, debut: date, fin: date):
    """(groupes par clé, créances à rattacher) des créances de la période."""
    entites = entites_actives(lieu)
    groupes: dict[Cle, list[Creance]] = defaultdict(list)
    a_rattacher: list[Creance] = []
    for creance in _creances_periode(lieu, debut, fin):
        acte = creance.acte
        entite = entite_de(acte, entites)
        if entite is None and len(entites) >= 2:
            a_rattacher.append(creance)
            continue
        groupes[_cle(acte, entite)].append(creance)
    return groupes, a_rattacher


@dataclass
class GroupeAFacturer:
    """Pour l'écran : les actes d'une future facture et leur total."""

    cle: Cle
    entite: EntiteFacturation | None
    libelle: str
    lignes: list[dict]
    total: Decimal


def resume_a_facturer(lieu: Lieu, debut: date, fin: date) -> tuple[list[GroupeAFacturer], list[dict]]:
    """Lecture seule : actes à facturer groupés comme les factures qui seront préparées,
    et actes « à rattacher »."""
    groupes, a_rattacher = _repartir(lieu, debut, fin)
    entites = {e.pk: e for e in EntiteFacturation.objects.filter(lieu=lieu)}
    resultat = []
    for cle in sorted(groupes, key=_ordre_cle):
        entite = entites.get(cle.entite_id)
        lignes = [_resume_acte(c) for c in groupes[cle]]
        libelle = entite.nom if entite else lieu.nom_affichage
        if cle.patient_id is not None:
            libelle = f"{libelle} — {groupes[cle][0].acte.patient.reference}"
        resultat.append(GroupeAFacturer(
            cle=cle, entite=entite, libelle=libelle, lignes=lignes,
            total=sum((l["total"] for l in lignes), ZERO),
        ))
    return resultat, [_resume_acte(c) for c in a_rattacher]


def _resume_acte(creance: Creance) -> dict:
    acte = creance.acte
    return {
        "acte": acte,
        "resident": acte.patient.reference,
        "url_patient": _url("referentiels:patient", acte.patient_id),
        "url_acte": _url("actes:acte", acte.pk),
        "montant_acte": Decimal(acte.montant_acte),
        "deplacement": Decimal(acte.indemnite_forfaitaire) + Decimal(acte.indemnite_kilometrique)
        if acte.porte_deplacement else ZERO,
        "total": Decimal(creance.montant),
        "brouillon_id": creance.facture_id,
    }


def _ordre_cle(cle: Cle):
    return (cle.circuit, cle.entite_id or 0, cle.patient_id or 0)


# --- Lignes -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class LigneEtablissement:
    acte_id: int
    nature: str
    date_acte: date
    libelle: str
    cotation: str
    resident: str
    tarif: Decimal
    montant_du: Decimal

    @classmethod
    def depuis(cls, ligne: LigneFacture) -> "LigneEtablissement":
        return cls(
            acte_id=ligne.acte_id, nature=ligne.nature, date_acte=ligne.date_acte,
            libelle=ligne.libelle, cotation=ligne.cotation, resident=ligne.resident,
            tarif=Decimal(ligne.tarif), montant_du=Decimal(ligne.montant_du),
        )


def _intitule(acte: Acte) -> str:
    """Type de prestation : intitulé de la nomenclature.

    # DÉCISION PROVISOIRE : « (renouvellement) » ajouté pour un bilan de renouvellement,
    # dont l'intitulé est le même que celui du bilan initial.
    """
    libelle = acte.nomenclature.libelle
    if acte.type == TypeActe.BILAN_RENOUVELLEMENT:
        libelle += " (renouvellement)"
    return libelle


def lignes_de_l_acte(acte: Acte) -> list[LigneEtablissement]:
    """Lignes d'un acte en circuit A ou B : l'acte, puis l'IF et l'IK s'il porte le
    déplacement. Invariant : somme des montants = ``acte.part_etablissement``."""
    services = _erreurs()
    if acte.circuit not in CIRCUITS_ETABLISSEMENT:
        raise services.IncoherenceMontants(
            f"L'acte n°{acte.pk} n'est pas facturable à un établissement.")
    resident = " ".join(p for p in (acte.patient.reference, acte.patient.service) if p)
    montant_acte = Decimal(acte.montant_acte)
    lignes = [LigneEtablissement(
        acte_id=acte.pk, nature=NatureLigne.ACTE, date_acte=acte.date,
        libelle=_intitule(acte),
        cotation=f"AMO {nombre_fr(acte.coefficient)}" if acte.coefficient is not None else "",
        resident=resident, tarif=montant_acte, montant_du=montant_acte,
    )]
    if acte.porte_deplacement:
        indemnite_f = Decimal(acte.indemnite_forfaitaire)
        indemnite_k = Decimal(acte.indemnite_kilometrique)
        if indemnite_f > 0:
            lignes.append(LigneEtablissement(
                acte_id=acte.pk, nature=NatureLigne.INDEMNITE_FORFAITAIRE, date_acte=acte.date,
                libelle=f"Indemnité forfaitaire de déplacement ({acte.type_if})",
                cotation=acte.type_if, resident=resident, tarif=indemnite_f,
                montant_du=indemnite_f,
            ))
        if indemnite_k > 0:
            libelle = "Indemnité kilométrique"
            if acte.km_aller_retour is not None and acte.grille is not None:
                km = max(Decimal(0), Decimal(acte.km_aller_retour)
                         - Decimal(acte.grille.abattement_km))
                libelle += f" ({nombre_fr(km)} km)"
            lignes.append(LigneEtablissement(
                acte_id=acte.pk, nature=NatureLigne.INDEMNITE_KILOMETRIQUE, date_acte=acte.date,
                libelle=libelle, cotation="IK", resident=resident, tarif=indemnite_k,
                montant_du=indemnite_k,
            ))
    if any(l.montant_du < 0 for l in lignes):
        raise services.IncoherenceMontants(f"Montant négatif sur l'acte n°{acte.pk}.")
    if sum((l.montant_du for l in lignes), ZERO) != Decimal(acte.part_etablissement):
        raise services.IncoherenceMontants(
            f"Les lignes de l'acte n°{acte.pk} ne font pas la part de l'établissement.")
    return lignes


def _actes(creances) -> list[Acte]:
    ids = [c.acte_id for c in creances]
    return list(
        Acte.objects.filter(pk__in=ids)
        .select_related("nomenclature", "grille", "patient")
        .order_by("date", "patient__nom", "patient__prenom", "pk")
    )


def lignes_prevues(creances) -> list[LigneEtablissement]:
    lignes = []
    for acte in _actes(creances):
        lignes.extend(lignes_de_l_acte(acte))
    return lignes


# --- Brouillons -------------------------------------------------------------------------------


def _brouillon_a_jour(facture: Facture, cle: Cle, lieu: Lieu, debut: date, fin: date,
                      groupe: list[Creance], lignes: list[LigneEtablissement]) -> bool:
    if facture.statut != StatutFacture.BROUILLON or facture.type != TypeFacture.ETABLISSEMENT:
        return False
    if (facture.lieu_id, facture.entite_id, facture.patient_id) != (
            lieu.pk, cle.entite_id, cle.patient_id):
        return False
    if (facture.periode_debut, facture.periode_fin) != (debut, fin):
        return False
    if set(facture.creances.values_list("pk", flat=True)) != {c.pk for c in groupe}:
        return False
    existantes = [LigneEtablissement.depuis(l) for l in facture.lignes.order_by("ordre")]
    return existantes == lignes and Decimal(facture.total) == sum(
        (l.montant_du for l in lignes), ZERO)


def _creer_brouillon(lieu: Lieu, debut: date, fin: date, cle: Cle,
                     groupe: list[Creance], lignes: list[LigneEtablissement]) -> Facture:
    total = sum((l.montant_du for l in lignes), ZERO)
    attendu = sum((Decimal(c.acte.part_etablissement) for c in groupe), ZERO)
    if total != attendu:
        raise _erreurs().IncoherenceMontants(
            "Le total des lignes ne fait pas la somme des parts de l'établissement.")
    facture = Facture.objects.create(
        type=TypeFacture.ETABLISSEMENT, lieu=lieu, entite_id=cle.entite_id,
        patient_id=cle.patient_id, periode_debut=debut, periode_fin=fin, total=total,
    )
    for ordre, ligne in enumerate(lignes, start=1):
        LigneFacture.objects.create(
            facture=facture, acte_id=ligne.acte_id, ordre=ordre, nature=ligne.nature,
            date_acte=ligne.date_acte, libelle=ligne.libelle, cotation=ligne.cotation,
            prescripteur="", resident=ligne.resident, tarif=ligne.tarif,
            part_cpam=ZERO, montant_du=ligne.montant_du,
        )
    for creance in groupe:
        creance.facture = facture
        creance.save(update_fields=["facture", "modifie_le"])
    tracer("brouillon_prepare", facture, type=facture.type, total=facture.total,
           lieu=lieu.pk, entite=cle.entite_id, actes=[c.acte_id for c in groupe])
    return facture


def preparer_brouillons_etablissement(lieu: Lieu, debut: date, fin: date) -> list[Facture]:
    """Brouillons (sans numéro) des factures d'établissement du lieu pour la période.

    Idempotente : un brouillon à jour est gardé tel quel ; un brouillon devenu faux
    (acte ajouté, annulé, montant ou rattachement changé) est abandonné et refait. Les
    actes « à rattacher » restent hors facture et leur tâche est ouverte. Rend les
    brouillons à jour de la période, dans l'ordre de leur création.
    """
    with transaction.atomic():
        groupes, a_rattacher = _repartir(lieu, debut, fin)
        gardes: list[Facture] = []
        garde_ids: set[int] = set()
        a_creer: list[tuple[Cle, list[Creance]]] = []
        for cle in sorted(groupes, key=_ordre_cle):
            groupe = groupes[cle]
            lignes = lignes_prevues(groupe)
            brouillons = {c.facture_id for c in groupe}
            if len(brouillons) == 1 and None not in brouillons:
                facture = Facture.objects.get(pk=brouillons.pop())
                if _brouillon_a_jour(facture, cle, lieu, debut, fin, groupe, lignes):
                    gardes.append(facture)
                    garde_ids.add(facture.pk)
                    continue
            a_creer.append((cle, groupe))

        perimes = set(
            Facture.objects.brouillons()
            .filter(type=TypeFacture.ETABLISSEMENT, lieu=lieu, periode_debut=debut,
                    periode_fin=fin)
            .exclude(pk__in=garde_ids).values_list("pk", flat=True)
        )
        for creance in [c for _, g in a_creer for c in g] + a_rattacher:
            if creance.facture_id is not None and creance.facture_id not in garde_ids:
                perimes.add(creance.facture_id)
        for pk in sorted(perimes):
            abandonner_brouillon(Facture.objects.get(pk=pk))

        crees = []
        for cle, groupe in a_creer:
            groupe = list(Creance.objects.select_related("acte").filter(
                pk__in=[c.pk for c in groupe]))
            crees.append(_creer_brouillon(lieu, debut, fin, cle, groupe, lignes_prevues(groupe)))

        for creance in a_rattacher:
            signaler_rattachement(creance.acte)
        for groupe in groupes.values():
            for creance in groupe:
                taches.clore(cle_tache_rattachement(lieu.pk, creance.acte.patient_id))
    logger.info("brouillons etablissement lieu=%s gardes=%s crees=%s a_rattacher=%s",
                lieu.pk, len(gardes), len(crees), len(a_rattacher))
    return sorted(gardes + crees, key=lambda f: f.pk)


def brouillons_de(lieu: Lieu, debut: date | None = None, fin: date | None = None):
    qs = Facture.objects.brouillons().filter(type=TypeFacture.ETABLISSEMENT, lieu=lieu)
    if debut is not None and fin is not None:
        qs = qs.filter(periode_debut=debut, periode_fin=fin)
    return qs.select_related("entite", "patient", "lieu").order_by("pk")


# --- Émission ---------------------------------------------------------------------------------


def verifier_brouillon(facture: Facture) -> list[Creance]:
    """Contrôles avant émission d'un brouillon d'établissement (appelé par
    ``services.emettre``). Rend ses créances ; lève ``BrouillonPerime`` sinon."""
    services = _erreurs()
    creances = list(facture.creances.select_related(
        "acte__visite", "acte__patient__entite_facturation"))
    if not creances:
        raise services.BrouillonPerime("Ce brouillon ne porte plus aucun acte.")
    if facture.lieu_id is None or facture.periode_debut is None or facture.periode_fin is None:
        raise services.BrouillonPerime("Ce brouillon n'a ni lieu ni période.")
    entites = entites_actives(facture.lieu)
    for creance in creances:
        acte = creance.acte
        if creance.statut != StatutCreance.OUVERTE or creance.debiteur != Debiteur.ETABLISSEMENT:
            raise services.BrouillonPerime("Une créance de ce brouillon n'est plus ouverte.")
        if acte.est_fige:
            raise services.BrouillonPerime("Un acte de ce brouillon est déjà facturé.")
        if acte.circuit not in CIRCUITS_ETABLISSEMENT:
            raise services.BrouillonPerime("Le circuit d'un acte a changé.")
        if Decimal(creance.montant) != Decimal(acte.part_etablissement):
            raise services.BrouillonPerime("Le montant d'un acte a changé.")
        if acte.visite.lieu_id != facture.lieu_id or not (
                facture.periode_debut <= acte.date <= facture.periode_fin):
            raise services.BrouillonPerime("Un acte n'appartient plus à ce lieu ou à cette période.")
        entite = entite_de(acte, entites)
        if entite is None and len(entites) >= 2:
            raise services.BrouillonPerime("Un patient n'est plus rattaché à une entité.")
        if _cle(acte, entite) != Cle(acte.circuit, facture.entite_id, facture.patient_id):
            raise services.BrouillonPerime("Le rattachement d'un acte a changé.")
    cle = Cle(creances[0].acte.circuit, facture.entite_id, facture.patient_id)
    if not _brouillon_a_jour(facture, cle, facture.lieu, facture.periode_debut,
                             facture.periode_fin, creances, lignes_prevues(creances)):
        raise services.BrouillonPerime("Les lignes ne correspondent plus aux actes.")
    return creances


def reference(facture: Facture, numero: str) -> str:
    """Référence de paiement : le numéro de facture (les établissements sont invités à
    l'indiquer, §7 Référence de paiement, règle 3) ; sur une facture par patient, la
    référence « NOM Prénom – n° » (règle 1), qui contient aussi le numéro."""
    if facture.patient_id:
        patient = facture.patient
        return reference_paiement(patient.nom, patient.prenom, numero)
    return numero


def _adresse_lieu(lieu: Lieu) -> list[str]:
    ville = " ".join(p for p in (lieu.code_postal, lieu.ville.upper() if lieu.ville else "") if p)
    return [l for l in (lieu.adresse_ligne1, lieu.adresse_ligne2, ville) if l]


def coordonnees_destinataire(facture: Facture) -> tuple[str, str, str]:
    """(nom, adresse sur plusieurs lignes, e-mail de facturation) actuels de
    l'établissement facturé : l'entité si la facture en porte une, sinon le lieu.

    L'adresse postale est celle de l'entité si elle est renseignée, sinon celle du lieu ;
    l'e-mail est l'e-mail de facturation de l'entité, à défaut celui du lieu."""
    lieu = facture.lieu
    entite = facture.entite
    if entite is not None:
        ville = " ".join(p for p in (entite.code_postal, entite.ville.upper()
                                     if entite.ville else "") if p)
        adresse = [l for l in (entite.adresse_ligne1, entite.adresse_ligne2, ville) if l]
        if not adresse:
            adresse = _adresse_lieu(lieu)
        if entite.nom != lieu.nom_affichage:
            adresse = [lieu.nom_affichage, *adresse]
        email = entite.email_facturation or lieu.email_facturation
        return entite.nom, "\n".join(adresse), email or ""
    return lieu.nom_affichage, "\n".join(_adresse_lieu(lieu)), lieu.email_facturation or ""


def adresse_facturation(facture: Facture) -> str:
    """E-mail où envoyer la facture : adresse de facturation actuelle de l'entité, à
    défaut du lieu ; à défaut, la copie figée à l'émission.

    # DÉCISION PROVISOIRE : l'adresse actuelle prime sur la copie figée, pour qu'une
    # adresse obtenue après l'émission (tâche « coordonnées manquantes ») débloque
    # l'envoi sans avoir à refaire la facture.
    """
    _nom, _adresse, email = coordonnees_destinataire(facture)
    return email or facture.destinataire_email


def destinataire_relance(facture: Facture) -> tuple[str, str]:
    """(nom, e-mail) de l'établissement à relancer : point de branchement pour les
    relances des factures d'établissement (brief §6.8 « Les relances suivent le
    calendrier de la section 7 »)."""
    if not facture.est_etablissement:
        raise ValueError("Cette facture n'est pas une facture d'établissement.")
    nom = facture.destinataire_nom or coordonnees_destinataire(facture)[0]
    return nom, adresse_facturation(facture)


# --- Aperçu et PDF -----------------------------------------------------------------------------


def _type_court(acte: Acte | None) -> str:
    """« Bilan » ou « Séance », comme sur les modèles de l'utilisatrice (décision D156)."""
    if acte is None:
        return ""
    if acte.type == TypeActe.SEANCE:
        return "Séance"
    return "Bilan (renouvellement)" if acte.type == TypeActe.BILAN_RENOUVELLEMENT else "Bilan"


def _morceau_cotation(ligne) -> str:
    """« 1 AMO 26 », « 1 IFD », « 1 IK 46 » (kilomètres facturés, abattement déduit)."""
    if ligne.nature != NatureLigne.INDEMNITE_KILOMETRIQUE:
        return f"1 {ligne.cotation}" if ligne.cotation else ""
    km = re.search(r"\(([\d,.]+) km\)", ligne.libelle)
    return f"1 IK {km.group(1)}" if km else "1 IK"


def rangees(facture: Facture) -> list[dict]:
    """Une rangée par acte : date, résident, type de prestation, cotation NGAP, montant de
    l'acte, IF, IK, total de la ligne (brief §6.8)."""
    resultat: list[dict] = []
    par_acte: dict[int, dict] = {}
    for ligne in facture.lignes.select_related("acte").order_by("ordre"):
        rangee = par_acte.get(ligne.acte_id)
        if rangee is None:
            rangee = par_acte[ligne.acte_id] = {
                "date": date_fr(ligne.date_acte), "resident": ligne.resident,
                "prestation": "", "cotation": "", "montant_acte": ZERO,
                "type_court": _type_court(ligne.acte), "morceaux": [],
                "if_type": "", "if": None, "ik": None, "ik_libelle": "", "total": ZERO,
            }
            resultat.append(rangee)
        montant = Decimal(ligne.montant_du)
        if ligne.nature == NatureLigne.ACTE:
            rangee.update(prestation=ligne.libelle, cotation=ligne.cotation,
                          montant_acte=montant)
        elif ligne.nature == NatureLigne.INDEMNITE_FORFAITAIRE:
            rangee.update({"if": montant, "if_type": ligne.cotation})
        else:
            rangee.update(ik=montant, ik_libelle=ligne.libelle)
        rangee["total"] += montant
        rangee["morceaux"].append(_morceau_cotation(ligne))
    for rangee in resultat:
        rangee["montant_acte_texte"] = euros(rangee["montant_acte"])
        rangee["if_texte"] = euros(rangee["if"]) if rangee["if"] is not None else ""
        rangee["ik_texte"] = euros(rangee["ik"]) if rangee["ik"] is not None else ""
        rangee["total_texte"] = euros(rangee["total"])
        rangee["cotation_complete"] = " + ".join(m for m in rangee.pop("morceaux") if m)
    return resultat


def _presentation(facture: Facture) -> dict:
    """Logo, signature et qualité, lus dans les paramètres (décision D156)."""
    from apps.bilans import signature
    from apps.bilans.models import ParametresBilans
    from apps.socle.models import ParametresCabinet

    from . import logo
    from .models import ParametresFacturation

    bilans = ParametresBilans.charger()
    facturation = ParametresFacturation.charger()
    cabinet = ParametresCabinet.charger()
    if facture.date_emission and facture.echeance:
        delai = (facture.echeance - facture.date_emission).days
    else:
        delai = facturation.echeance_jours
    return {
        "logo": logo.en_donnees(facturation),
        "signature_image": signature.image_en_donnees(bilans),
        "signataire": " ".join(p for p in (cabinet.prenom, cabinet.nom.upper()) if p),
        "qualite": bilans.qualite_professionnelle,
        "delai_jours": delai,
    }


def complement_contexte(facture: Facture) -> dict:
    """Ce que le gabarit ``facture_etablissement.html`` ajoute à ``services.apercu``."""
    lieu = facture.lieu
    return {
        "etablissement": {
            "lieu": lieu.nom_affichage if lieu else "",
            "entite": facture.entite.nom if facture.entite_id else "",
        },
        "par_patient": facture.patient_id is not None,
        "periode_texte": periode_fr(facture.periode_debut, facture.periode_fin),
        "rangees": rangees(facture),
        "numero_a_indiquer": facture.numero,
        **_presentation(facture),
    }


# --- Envoi --------------------------------------------------------------------------------------


def preparer_envoi_etablissement(facture: Facture) -> Envoi | None:
    """Prépare l'e-mail de la facture d'établissement émise (rien ne part : statut
    ``a_confirmer`` ; le départ passe par ``services.envoyer`` après confirmation).

    E-mail à l'adresse de facturation de l'entité, à défaut du lieu ; numéro de facture,
    montant, échéance et moyens de paiement dans le message, PDF joint. Sans adresse :
    tâche « coordonnées manquantes » sur le lieu et None. Un envoi déjà en cours est
    rendu tel quel.
    """
    services = _erreurs()
    facture = Facture.objects.select_related("lieu", "entite", "document").get(pk=facture.pk)
    if not facture.est_etablissement:
        raise ValueError("Cette facture n'est pas une facture d'établissement.")
    if facture.statut not in (StatutFacture.EMISE, StatutFacture.ENVOYEE):
        raise services.TransitionInterdite("Seule une facture émise s'envoie.")
    en_cours = (services.envois_de(facture).filter(statut__in=services._ENVOIS_EN_COURS)
                .order_by("pk").first())
    if en_cours is not None:
        return en_cours
    from . import justificatifs

    justificatifs.verifier_envoi(facture)
    lieu = facture.lieu
    email = adresse_facturation(facture)
    cle = cle_coordonnees_facturation(lieu.pk)
    if not email:
        taches.ouvrir(
            Tache.Type.COORDONNEES_MANQUANTES,
            f"Obtenir l'e-mail de facturation de {lieu} ({facture})",
            cle=cle, objet=lieu, url_cible=_url("referentiels:lieu", lieu.pk), rouvrir=True,
        )
        tracer("facture_envoi_impossible", facture, motif="coordonnees_manquantes")
        return None
    pieces = [facture.document]
    if lieu.joindre_ordonnances:
        pieces.append(justificatifs.document_ordonnances(facture))
    message = message_envoi_facture_etablissement(facture, lieu=lieu)
    envoi = service_envois.preparer(
        canal=CanalEnvoi.EMAIL, destinataire=None, adresse=email, objet=message.objet,
        corps=message.corps, pieces=pieces, objet_lie=facture,
        texte_personnalise=message.personnalise,
    )
    taches.clore(cle)
    return envoi
