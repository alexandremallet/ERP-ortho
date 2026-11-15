"""Tableau de bord du mois, en tête de l'accueil (proposition D acceptée le 14/11/2026).

Une seule fonction publique, ``calculer(mois)``, qui rend une structure de données prête
à afficher, sans écran, par des requêtes en LECTURE SEULE sur les modèles existants. Le
reste dû vient de ``apps.paiements.soldes`` (aucun calcul de solde recopié ici).

Définitions (reprises telles quelles dans l'aide de l'écran, ``DEFINITIONS``) :

- **Facturé ce mois** : total des factures émises dans le mois (date d'émission dans le
  mois), hors brouillons et hors factures annulées. Une facture émise puis annulée ne
  compte plus, même dans le mois de son émission.
- **Encaissé ce mois** : paiements datés du mois, hors paiements annulés ; toutes les
  sources (familles, établissements, Assurance Maladie).
- **En attente de paiement** (à la date du jour, quel que soit le mois choisi) : reste dû
  des factures faites et non soldées, envoyées ou pas encore (statuts « émise » et
  « envoyée » ; décision D95 du 15/11/2026), plus la part de l'Assurance Maladie encore
  attendue (créances CPAM ouvertes), montrée à part (« dont Assurance Maladie »).
- **Ancienneté** (décision D95) : jours écoulés depuis l'ENVOI de la facture ; une
  facture pas encore envoyée a un âge de 0 et se range à part (« Pas encore
  envoyées ») ; une facture notée envoyée sans date d'envoi (reprise du classeur) compte
  depuis sa date d'émission. Pour une part de l'Assurance Maladie sans facture : depuis
  la date de l'acte (règle de ``Creance.date_origine``).

Aucun nom de patient n'est journalisé ici : ce module ne journalise rien.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from . import horloge

ZERO = Decimal("0.00")

DEFINITIONS = {
    "facture": "Total des factures émises dans le mois, sans les brouillons ni les "
               "factures annulées.",
    "encaisse": "Total des paiements reçus dans le mois (familles, établissements et "
                "Assurance Maladie), sans les paiements annulés.",
    "en_attente": "Ce qui reste à recevoir aujourd'hui : le reste dû des factures faites et "
                  "pas encore payées, qu'elles soient déjà envoyées ou pas encore, plus la "
                  "part de l'Assurance Maladie encore attendue (comptée à part).",
    "anciennete": "Nombre de jours depuis l'envoi de la facture ; une facture pas encore "
                  "envoyée est comptée à part, avec 0 jour (pour l'Assurance Maladie sans "
                  "facture : depuis la date de l'acte).",
}

# Décision D95 : tranche des factures faites mais pas encore envoyées (âge 0), affichée
# en tête de la ventilation par ancienneté.
NON_ENVOYEE = ("non_envoyee", "Pas encore envoyées")

# Tranches d'ancienneté du tableau de bord : (code, libellé, premier jour, dernier jour).
# DÉCISION PROVISOIRE : lecture littérale du texte accepté — « moins de 30 jours » = 0 à
# 29 jours, « 30 à 60 jours » = 30 à 60 inclus, « plus de 60 jours » = 61 et au-delà.
# Ce sont des tranches de présentation, pas des délais de relance (ceux-ci sont des
# paramètres des relances).
TRANCHES = (
    ("moins_30", "Moins de 30 jours", 0, 29),
    ("30_60", "30 à 60 jours", 30, 60),
    ("plus_60", "Plus de 60 jours", 61, None),
)

NOMBRE_IMPAYES = 5


@dataclass(frozen=True)
class Tranche:
    code: str
    libelle: str
    montant: Decimal
    nombre_factures: int
    nombre_cpam: int
    # Part du total en attente, en pour cent entier (0 à 100), pour la barre.
    pourcentage: int


@dataclass(frozen=True)
class Impaye:
    facture_id: int
    reference: str
    reste: Decimal
    anciennete_jours: int           # depuis l'envoi ; 0 si pas encore envoyée
    date_emission: date | None
    envoyee: bool = True


@dataclass(frozen=True)
class TableauDeBord:
    mois: date                      # premier jour du mois affiché
    mois_precedent: date
    mois_suivant: date
    est_mois_courant: bool
    aujourd_hui: date
    facture: Decimal
    nombre_factures_emises: int
    encaisse: Decimal
    nombre_paiements: int
    en_attente: Decimal             # factures + Assurance Maladie
    en_attente_factures: Decimal
    en_attente_cpam: Decimal        # « dont Assurance Maladie »
    nombre_factures_en_attente: int
    nombre_cpam_en_attente: int
    taches_ouvertes: int
    tranches: tuple[Tranche, ...]
    plus_gros_impayes: tuple[Impaye, ...]


# --- Mois ------------------------------------------------------------------------------


def premier_jour(jour: date) -> date:
    return jour.replace(day=1)


def mois_decale(mois: date, decalage: int) -> date:
    """Premier jour du mois ``mois`` décalé de ``decalage`` mois (±)."""
    index = mois.year * 12 + (mois.month - 1) + decalage
    return date(index // 12, index % 12 + 1, 1)


def lire_mois(texte: str | None, aujourd_hui: date | None = None) -> date:
    """« 2026-11 » → 1er novembre 2026 ; vide ou invalide → mois en cours."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    try:
        annee, _, mois = (texte or "").strip().partition("-")
        resultat = date(int(annee), int(mois), 1)
    except (TypeError, ValueError):
        return premier_jour(aujourd_hui)
    if not 2000 <= resultat.year <= 2100:
        return premier_jour(aujourd_hui)
    return resultat


def tranche_de(jours: int) -> str:
    for code, _, debut, fin in TRANCHES:
        if jours >= debut and (fin is None or jours <= fin):
            return code
    return TRANCHES[0][0]


# --- Calcul ------------------------------------------------------------------------------


def _reference(facture) -> str:
    """« NOM Prénom – n° de facture » (brief §7 Référence de paiement) ; pour une facture
    mensuelle d'établissement, dont la référence est le seul numéro : « Établissement – n° »."""
    if facture.reference_paiement and facture.reference_paiement != facture.numero:
        return facture.reference_paiement
    nom = facture.nom_affiche
    return f"{nom} – {facture.numero}" if nom else facture.numero


def _jour_d_envoi(facture) -> date | None:
    """Jour de l'envoi de la facture (décision D95) ; None si elle n'est pas encore
    envoyée. Facture notée envoyée sans date d'envoi (reprise) : sa date d'émission."""
    from apps.facturation.models import StatutFacture

    if facture.statut != StatutFacture.ENVOYEE:
        return None
    if facture.envoyee_le is not None:
        return timezone.localdate(facture.envoyee_le)
    return facture.date_emission


def _pourcentage(montant: Decimal, total: Decimal) -> int:
    if total <= 0:
        return 0
    return int((montant * 100 / total).to_integral_value())


def calculer(mois: date | None = None, aujourd_hui: date | None = None) -> TableauDeBord:
    """Chiffres du tableau de bord pour ``mois`` (premier jour ; mois courant par défaut).

    Lecture seule. ``aujourd_hui`` : horloge du socle par défaut (simulée dans les tests).
    """
    from apps.facturation.models import Debiteur, Facture, StatutFacture
    from apps.paiements import soldes
    from apps.paiements.models import Paiement

    from .models import Tache

    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    mois = premier_jour(mois or aujourd_hui)
    suivant = mois_decale(mois, 1)

    emises = Facture.objects.emises().filter(date_emission__gte=mois,
                                             date_emission__lt=suivant)
    agregat = emises.aggregate(total=Sum("total"), nombre=Count("pk"))
    paiements = Paiement.objects.actifs().filter(date__gte=mois, date__lt=suivant)
    encaissements = paiements.aggregate(total=Sum("montant"), nombre=Count("pk"))

    # Reste dû : créances ouvertes annotées de leur solde par apps.paiements.soldes.
    par_facture: dict[int, Decimal] = defaultdict(lambda: ZERO)
    factures: dict[int, object] = {}
    anciennete_facture: dict[int, int] = {}
    envoi_facture: dict[int, date | None] = {}
    codes = [NON_ENVOYEE[0]] + [code for code, *_ in TRANCHES]
    montants = {code: ZERO for code in codes}
    nb_factures = {code: 0 for code in codes}
    nb_cpam = {code: 0 for code in codes}
    en_attente_cpam = ZERO
    nombre_cpam = 0
    for creance in soldes.creances_ouvertes():
        solde = Decimal(creance.solde)
        if solde <= 0:
            continue
        if creance.debiteur == Debiteur.CPAM:
            en_attente_cpam += solde
            nombre_cpam += 1
            tranche = tranche_de(creance.anciennete(aujourd_hui))
            montants[tranche] += solde
            nb_cpam[tranche] += 1
            continue
        facture = creance.facture
        # Décision D95 : une facture faite (émise) compte, même pas encore envoyée.
        if facture is None or facture.statut not in (StatutFacture.EMISE,
                                                     StatutFacture.ENVOYEE):
            continue  # pas encore facturée (brouillon), payée ou annulée
        par_facture[facture.pk] += solde
        if facture.pk not in factures:
            factures[facture.pk] = facture
            envoi_facture[facture.pk] = envoi = _jour_d_envoi(facture)
            anciennete_facture[facture.pk] = (
                0 if envoi is None else max(0, (aujourd_hui - envoi).days))

    for pk, reste in par_facture.items():
        tranche = (NON_ENVOYEE[0] if envoi_facture[pk] is None
                   else tranche_de(anciennete_facture[pk]))
        montants[tranche] += reste
        nb_factures[tranche] += 1

    en_attente_factures = sum(par_facture.values(), ZERO)
    en_attente = en_attente_factures + en_attente_cpam
    libelles = [NON_ENVOYEE] + [(code, libelle) for code, libelle, _, _ in TRANCHES]
    tranches = tuple(
        Tranche(code, libelle, montants[code], nb_factures[code], nb_cpam[code],
                _pourcentage(montants[code], en_attente))
        for code, libelle in libelles
    )
    classement = sorted(par_facture.items(),
                        key=lambda item: (-item[1], -anciennete_facture[item[0]], item[0]))
    impayes = tuple(
        Impaye(pk, _reference(factures[pk]), reste, anciennete_facture[pk],
               factures[pk].date_emission, envoyee=envoi_facture[pk] is not None)
        for pk, reste in classement[:NOMBRE_IMPAYES]
    )

    return TableauDeBord(
        mois=mois,
        mois_precedent=mois_decale(mois, -1),
        mois_suivant=suivant,
        est_mois_courant=mois == premier_jour(aujourd_hui),
        aujourd_hui=aujourd_hui,
        facture=Decimal(agregat["total"] or ZERO).quantize(ZERO),
        nombre_factures_emises=agregat["nombre"] or 0,
        encaisse=Decimal(encaissements["total"] or ZERO).quantize(ZERO),
        nombre_paiements=encaissements["nombre"] or 0,
        en_attente=en_attente,
        en_attente_factures=en_attente_factures,
        en_attente_cpam=en_attente_cpam,
        nombre_factures_en_attente=len(par_facture),
        nombre_cpam_en_attente=nombre_cpam,
        taches_ouvertes=Tache.objects.filter(statut=Tache.Statut.A_FAIRE).count(),
        tranches=tranches,
        plus_gros_impayes=impayes,
    )
