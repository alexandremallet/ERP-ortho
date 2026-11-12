"""Requêtes des vues de synthèse des paiements (brief §6.6 « Vues »).

- ``creances_par_payeur_et_anciennete`` : créances ouvertes par débiteur et par tranche
  d'ancienneté ;
- ``encaissements_par_mois`` : encaissements par mois et par payeur, CPAM ou
  établissement (remplace l'onglet COMPTES du classeur actuel) ;
- ``exporter_encaissements_csv`` : export pour la comptabilité, tracé au journal.

Aucun écran ici : des structures prêtes à afficher. Les écrans montrent les noms des
payeurs ; le journal, jamais.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apps.facturation.models import Debiteur, StatutFacture
from apps.socle import horloge
from apps.socle.journal import tracer

from . import soldes
from .models import ModePaiement, Paiement

ZERO = Decimal("0.00")

# Tranches d'ancienneté des créances ouvertes, en jours (bornes incluses ; None : sans fin).
# DÉCISION PROVISOIRE : tranches de présentation 0-30, 31-60, 61-90, > 90 jours.
TRANCHES = (("0-30", 0, 30), ("31-60", 31, 60), ("61-90", 61, 90), ("> 90", 91, None))
LIBELLE_CPAM = "CPAM"


def tranche_de(jours: int) -> str:
    for nom, debut, fin in TRANCHES:
        if jours >= debut and (fin is None or jours <= fin):
            return nom
    return TRANCHES[0][0]


def _vide_tranches() -> dict[str, Decimal]:
    return {nom: ZERO for nom, _, _ in TRANCHES}


@dataclass
class LigneAnciennete:
    """Un débiteur : ``cle`` (« cpam », « payeur:12 », « payeur:aucun », « etablissement:3 »)."""

    cle: str
    debiteur: str
    libelle: str
    tranches: dict[str, Decimal] = field(default_factory=_vide_tranches)
    total: Decimal = ZERO
    nombre: int = 0
    creances: list[int] = field(default_factory=list)
    plus_ancienne_jours: int = 0


@dataclass
class SyntheseAnciennete:
    aujourd_hui: date
    lignes: list[LigneAnciennete]
    totaux: dict[str, Decimal]
    total: Decimal


def _debiteur_de(creance) -> tuple[str, str]:
    if creance.debiteur == Debiteur.CPAM:
        return "cpam", LIBELLE_CPAM
    if creance.debiteur == Debiteur.PAYEUR:
        if creance.payeur_id is None:
            return "payeur:aucun", "Payeur non renseigné"
        return f"payeur:{creance.payeur_id}", str(creance.payeur)
    # DÉCISION PROVISOIRE : une créance d'établissement se range sous le lieu de vie du
    # patient (le lot 6 précisera l'entité facturée).
    lieu = creance.patient.lieu_de_vie
    return f"etablissement:{lieu.pk}", str(lieu)


def creances_par_payeur_et_anciennete(aujourd_hui: date | None = None) -> SyntheseAnciennete:
    """Soldes des créances ouvertes par débiteur et par tranche d'ancienneté
    (``Creance.anciennete``), le plus gros total d'abord."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    lignes: dict[str, LigneAnciennete] = {}
    totaux = _vide_tranches()
    for creance in soldes.creances_ouvertes().select_related("patient__lieu_de_vie"):
        solde = Decimal(creance.solde)
        if solde <= 0:
            continue
        cle, libelle = _debiteur_de(creance)
        ligne = lignes.setdefault(cle, LigneAnciennete(cle, creance.debiteur, libelle))
        jours = creance.anciennete(aujourd_hui)
        tranche = tranche_de(jours)
        ligne.tranches[tranche] += solde
        ligne.total += solde
        ligne.nombre += 1
        ligne.creances.append(creance.pk)
        ligne.plus_ancienne_jours = max(ligne.plus_ancienne_jours, jours)
        totaux[tranche] += solde
    ordonnees = sorted(lignes.values(), key=lambda l: (-l.total, l.libelle))
    return SyntheseAnciennete(aujourd_hui, ordonnees, totaux, sum(totaux.values(), ZERO))


# --- Encaissements -------------------------------------------------------------------


@dataclass
class LigneEncaissements:
    """Une source d'encaissement : ``categorie`` « cpam », « payeur », « etablissement »
    ou « autre » ; ``par_mois`` : mois (1 à 12) → montant."""

    cle: str
    categorie: str
    libelle: str
    par_mois: dict[int, Decimal] = field(default_factory=lambda: {m: ZERO for m in range(1, 13)})
    total: Decimal = ZERO


@dataclass
class EncaissementsAnnee:
    annee: int
    lignes: list[LigneEncaissements]
    totaux_par_mois: dict[int, Decimal]
    total: Decimal


def _paiements_de(annee: int):
    return (
        Paiement.objects.actifs()
        .filter(date__year=annee)
        .select_related("payeur")
        .prefetch_related(
            "allocations__creance__patient__lieu_de_vie", "allocations__creance__facture",
        )
        .order_by("date", "pk")
    )


def _source(paiement: Paiement) -> tuple[str, str, str]:
    """(clé, catégorie, libellé) de la source d'un paiement."""
    if paiement.mode == ModePaiement.CPAM:
        return "cpam", "cpam", LIBELLE_CPAM
    if paiement.payeur_id is not None:
        return f"payeur:{paiement.payeur_id}", "payeur", str(paiement.payeur)
    for allocation in paiement.allocations.all():
        creance = allocation.creance
        if creance.debiteur == Debiteur.ETABLISSEMENT:
            lieu = creance.patient.lieu_de_vie
            return f"etablissement:{lieu.pk}", "etablissement", str(lieu)
        if creance.debiteur == Debiteur.CPAM:
            return "cpam", "cpam", LIBELLE_CPAM
    return "autre", "autre", "Non attribué"


def encaissements_par_mois(annee: int) -> EncaissementsAnnee:
    """Encaissements de l'année (paiements non annulés, à leur date) par mois et par
    source ; trop-perçus compris : c'est l'argent reçu."""
    lignes: dict[str, LigneEncaissements] = {}
    totaux = {m: ZERO for m in range(1, 13)}
    for paiement in _paiements_de(annee):
        cle, categorie, libelle = _source(paiement)
        ligne = lignes.setdefault(cle, LigneEncaissements(cle, categorie, libelle))
        montant = Decimal(paiement.montant)
        ligne.par_mois[paiement.date.month] += montant
        ligne.total += montant
        totaux[paiement.date.month] += montant
    ordre = {"cpam": 0, "etablissement": 1, "payeur": 2, "autre": 3}
    ordonnees = sorted(lignes.values(), key=lambda l: (ordre[l.categorie], l.libelle.casefold()))
    return EncaissementsAnnee(annee, ordonnees, totaux, sum(totaux.values(), ZERO))


ENTETE_CSV = ("date", "mode", "payeur", "patient", "numero_facture", "montant")


def _cellule(texte: str) -> str:
    """Neutralise une cellule qu'un tableur prendrait pour une formule."""
    texte = str(texte or "")
    return "'" + texte if texte[:1] in ("=", "+", "-", "@", "\t", "\r") else texte


def _montant_fr(montant: Decimal) -> str:
    return f"{Decimal(montant).quantize(Decimal('0.01'))}".replace(".", ",")


def _numero(creance) -> str:
    facture = creance.facture
    if facture is None or facture.statut in (StatutFacture.BROUILLON, StatutFacture.ANNULEE):
        return ""
    return facture.numero


def exporter_encaissements_csv(annee: int, utilisateur=None) -> str:
    """CSV des encaissements de l'année pour la comptabilité : une ligne par allocation
    (un virement CPAM groupé donne une ligne par acte), plus une ligne pour un éventuel
    excédent non alloué. Séparateur « ; », virgule décimale, dates jj/mm/aaaa.
    L'export est tracé au journal (année, nombre de lignes, total ; aucun nom)."""
    sortie = io.StringIO()
    ecrivain = csv.writer(sortie, delimiter=";", lineterminator="\r\n")
    ecrivain.writerow(ENTETE_CSV)
    nombre, total = 0, ZERO
    for paiement in _paiements_de(annee):
        _, _, payeur = _source(paiement)
        if payeur == "Non attribué":
            payeur = ""
        jour = f"{paiement.date:%d/%m/%Y}"
        mode = paiement.get_mode_display()
        alloue = ZERO
        for allocation in paiement.allocations.all():
            creance = allocation.creance
            ecrivain.writerow([jour, mode, _cellule(payeur), _cellule(creance.patient.reference),
                               _cellule(_numero(creance)), _montant_fr(allocation.montant)])
            alloue += Decimal(allocation.montant)
            nombre += 1
        reste = Decimal(paiement.montant) - alloue
        if reste > 0:
            ecrivain.writerow([jour, mode, _cellule(payeur), "", "", _montant_fr(reste)])
            nombre += 1
        total += Decimal(paiement.montant)
    tracer("export_encaissements", None, utilisateur=utilisateur, annee=annee, lignes=nombre,
           total=total)
    return sortie.getvalue()
