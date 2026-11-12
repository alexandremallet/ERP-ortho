"""Enregistrement et annulation d'un paiement, trop-perçus (brief §6.6, §7 Rapprochement).

Fonctions communes au rapprochement bancaire et à la saisie des chèques. Chaque
enregistrement est tracé au journal avec des identifiants et des montants, jamais un
nom ; chaque créance touchée passe par ``soldes.actualiser``.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.facturation.messages import euros
from apps.facturation.models import Creance, Debiteur, StatutCreance
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from regles.argent import CENTIME

from . import soldes
from .models import Allocation, ModePaiement, Paiement, StatutTropPercu, TropPercu

ZERO = Decimal("0.00")


class ErreurPaiement(Exception):
    """Base des refus des services de paiement (message affichable, sans nom)."""


class MontantInvalide(ErreurPaiement):
    pass


class EtatInvalide(ErreurPaiement):
    pass


def exiger_montant(valeur, nom: str = "montant", *, positif: bool = True) -> Decimal:
    """Decimal au centime ; refuse float, bool, texte et plus de deux décimales."""
    if isinstance(valeur, bool) or not isinstance(valeur, (Decimal, int)):
        raise MontantInvalide(f"Le {nom} doit être un montant décimal.")
    valeur = Decimal(valeur)
    if not valeur.is_finite() or valeur != valeur.quantize(CENTIME):
        raise MontantInvalide(f"Le {nom} doit être exprimé au centime.")
    if positif and valeur <= 0:
        raise MontantInvalide(f"Le {nom} doit être positif.")
    return valeur.quantize(CENTIME)


def cle_tache_trop_percu(trop_percu_id: int) -> str:
    return f"trop_percu:{trop_percu_id}"


def _ouvrir_tache_trop_percu(trop_percu: TropPercu, utilisateur=None) -> Tache:
    paiement = trop_percu.paiement
    # DÉCISION PROVISOIRE : le socle n'a pas de type de tâche « trop-perçu » ; type
    # « libre » avec une clé, comme la feuille de soins de la facturation.
    return taches.ouvrir(
        Tache.Type.LIBRE,
        f"Traiter un trop-perçu de {euros(trop_percu.montant)} "
        f"(paiement n°{paiement.pk} du {paiement.date:%d/%m/%Y})",
        cle=cle_tache_trop_percu(trop_percu.pk), objet=trop_percu, utilisateur=utilisateur,
    )


def verrouiller_creances(creances: Iterable[Creance]) -> list[Creance]:
    """Relit les créances (ordre conservé) ; refuse une créance absente ou non ouverte."""
    ids = [c.pk if isinstance(c, Creance) else int(c) for c in creances]
    if len(set(ids)) != len(ids):
        raise EtatInvalide("Une même créance est citée deux fois.")
    trouvees = {c.pk: c for c in Creance.objects.select_for_update().filter(pk__in=ids)}
    resultat = []
    for pk in ids:
        creance = trouvees.get(pk)
        if creance is None:
            raise EtatInvalide(f"Créance n°{pk} introuvable.")
        if creance.statut != StatutCreance.OUVERTE:
            raise EtatInvalide(f"La créance n°{pk} n'est plus ouverte.")
        resultat.append(creance)
    return resultat


def mode_selon_creances(creances: list[Creance], defaut: str = ModePaiement.VIREMENT) -> str:
    """Virement de l'Assurance Maladie si toutes les créances payées sont des créances CPAM."""
    if creances and all(c.debiteur == Debiteur.CPAM for c in creances):
        return ModePaiement.CPAM
    return defaut


def payeur_commun(creances: list[Creance]):
    """Le payeur des créances non CPAM s'il est unique, sinon None."""
    ids = {c.payeur_id for c in creances if c.debiteur != Debiteur.CPAM}
    if len(ids) == 1:
        (pk,) = ids
        return pk
    return None


def enregistrer_paiement(*, date: date, montant: Decimal, mode: str, repartition,
                         utilisateur, payeur_id=None, ligne_releve=None, numero_cheque="",
                         note="", action="paiement_enregistre") -> Paiement:
    """Crée le paiement et ses allocations, actualise les créances, crée le trop-perçu.

    ``repartition`` : liste ``(creance, montant)`` déjà contrôlée par l'appelant (créances
    verrouillées, ouvertes, montant ≤ solde, total ≤ montant). À appeler dans une
    transaction. L'excédent du paiement devient un ``TropPercu`` avec sa tâche.
    """
    total = sum((m for _, m in repartition), ZERO)
    if total > montant:
        raise MontantInvalide("La répartition dépasse le montant du paiement.")
    paiement = Paiement.objects.create(
        date=date, montant=montant, mode=mode, payeur_id=payeur_id, ligne_releve=ligne_releve,
        numero_cheque=numero_cheque or "", note=note or "", saisi_par=_utilisateur(utilisateur),
    )
    for creance, part in repartition:
        Allocation.objects.create(paiement=paiement, creance=creance, montant=part)
    trop_percu = None
    if total < montant:
        trop_percu = TropPercu.objects.create(paiement=paiement, montant=montant - total)
    tracer(action, paiement, utilisateur=utilisateur, mode=mode, montant=montant,
           ligne=ligne_releve.pk if ligne_releve is not None else None,
           allocations=[[c.pk, m] for c, m in repartition],
           trop_percu=trop_percu.montant if trop_percu else None)
    for creance, _ in repartition:
        soldes.actualiser(creance, utilisateur)
    if trop_percu is not None:
        tracer("trop_percu_constate", trop_percu, utilisateur=utilisateur,
               paiement=paiement.pk, montant=trop_percu.montant)
        _ouvrir_tache_trop_percu(trop_percu, utilisateur)
    return paiement


def _utilisateur(utilisateur):
    if utilisateur is None or not getattr(utilisateur, "is_authenticated", False):
        return None
    return utilisateur


def controler_repartition(repartition, montant_disponible: Decimal) -> list[tuple[Creance, Decimal]]:
    """Contrôles d'une répartition manuelle : créances ouvertes, chaque part > 0 et
    ≤ solde de la créance, total ≤ ``montant_disponible``. Rend ``(creance, part)``."""
    paires = [(c, exiger_montant(m, "montant alloué")) for c, m in repartition]
    creances = verrouiller_creances([c for c, _ in paires])
    resultat = []
    for creance, (_, part) in zip(creances, paires):
        solde = soldes.solde_creance(creance)
        if part > solde:
            raise MontantInvalide(
                f"La part allouée à la créance n°{creance.pk} ({euros(part)}) dépasse son "
                f"solde ({euros(solde)})."
            )
        resultat.append((creance, part))
    if sum((p for _, p in resultat), ZERO) > montant_disponible:
        raise MontantInvalide("Le total alloué dépasse le montant du paiement.")
    return resultat


def annuler_paiement(paiement: Paiement, motif: str, utilisateur) -> Paiement:
    """Annule un paiement (jamais supprimé) et rouvre les créances qu'il soldait.

    Refusé si un trop-perçu du paiement a déjà été remboursé, ou si le chèque appartient
    à une remise déjà rapprochée du relevé (annuler d'abord ce rapprochement).
    """
    motif = (motif or "").strip()
    if not motif:
        raise EtatInvalide("Une annulation porte un motif.")
    with transaction.atomic():
        paiement = Paiement.objects.select_for_update().get(pk=paiement.pk)
        if paiement.est_annule:
            raise EtatInvalide("Ce paiement est déjà annulé.")
        if paiement.remise_id and paiement.remise.ligne_releve_id:
            raise EtatInvalide(
                "Ce chèque fait partie d'une remise rapprochée du relevé : annulez d'abord ce "
                "rapprochement."
            )
        if paiement.trop_percus.filter(statut=StatutTropPercu.REMBOURSE).exists():
            raise EtatInvalide("Un trop-perçu de ce paiement a déjà été remboursé.")
        paiement.annule_le = horloge.maintenant()
        paiement.motif_annulation = motif[:300]
        paiement.save(update_fields=["annule_le", "motif_annulation", "modifie_le"])
        for trop_percu in paiement.trop_percus.filter(statut=StatutTropPercu.A_TRAITER):
            taches.clore(cle_tache_trop_percu(trop_percu.pk), statut=Tache.Statut.ANNULEE,
                         utilisateur=utilisateur)
        tracer("paiement_annule", paiement, utilisateur=utilisateur, montant=paiement.montant,
               mode=paiement.mode)
        for creance_id in sorted(set(paiement.allocations.values_list("creance_id", flat=True))):
            soldes.actualiser(Creance(pk=creance_id), utilisateur)
    return paiement


def traiter_trop_percu(trop_percu: TropPercu, statut: str, utilisateur, *, note: str = "",
                       creance: Creance | None = None) -> TropPercu:
    """Clôt un trop-perçu : « remboursé », ou « imputé » sur une autre créance ouverte
    du même paiement (allocation du montant entier, qui doit tenir dans son solde)."""
    if statut not in (StatutTropPercu.REMBOURSE, StatutTropPercu.IMPUTE):
        raise EtatInvalide("Un trop-perçu se traite par remboursement ou imputation.")
    with transaction.atomic():
        trop_percu = TropPercu.objects.select_for_update().select_related("paiement").get(
            pk=trop_percu.pk)
        if trop_percu.statut != StatutTropPercu.A_TRAITER:
            raise EtatInvalide("Ce trop-perçu est déjà traité.")
        if trop_percu.paiement.est_annule:
            raise EtatInvalide("Le paiement de ce trop-perçu est annulé.")
        if statut == StatutTropPercu.IMPUTE:
            if creance is None:
                raise EtatInvalide("Indiquez la créance sur laquelle imputer le trop-perçu.")
            (creance,) = verrouiller_creances([creance])
            if Decimal(trop_percu.montant) > soldes.solde_creance(creance):
                raise MontantInvalide("Le trop-perçu dépasse le solde de cette créance.")
            Allocation.objects.create(paiement=trop_percu.paiement, creance=creance,
                                      montant=trop_percu.montant)
        trop_percu.statut = statut
        trop_percu.note = note or trop_percu.note
        trop_percu.traite_le = horloge.maintenant()
        trop_percu.save(update_fields=["statut", "note", "traite_le", "modifie_le"])
        tracer("trop_percu_traite", trop_percu, utilisateur=utilisateur, statut=statut,
               montant=trop_percu.montant, creance=creance.pk if creance else None)
        taches.clore(cle_tache_trop_percu(trop_percu.pk), utilisateur=utilisateur)
        if creance is not None:
            soldes.actualiser(creance, utilisateur)
    return trop_percu
