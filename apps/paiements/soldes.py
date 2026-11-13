"""Soldes des créances et des factures : le contrat dont dépendent les relances.

    solde_creance(creance) -> Decimal
    solde_facture(facture) -> Decimal
    creances_ouvertes(debiteur=None) -> QuerySet[Creance] annoté de ``solde``
    date_dernier_paiement(facture) -> date | None
    actualiser(creance, utilisateur=None) -> Creance

Un paiement annulé ne compte plus. ``actualiser`` est le seul endroit qui solde ou
rouvre une créance après un paiement, appelle ``facturation.services.facture_payee``
et émet le signal ``signals.paiement_rapproche``.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce

from apps.facturation import services as services_facturation
from apps.facturation.models import (
    Creance,
    Debiteur,
    Facture,
    StatutCreance,
    StatutFacture,
)
from apps.socle import horloge, taches
from apps.socle.journal import tracer

from .models import Allocation
from .signals import paiement_rapproche

ZERO = Decimal("0.00")
_DECIMAL = DecimalField(max_digits=11, decimal_places=2)
# Créances qui composent le montant dû d'une facture (la part CPAM n'y figure jamais).
DEBITEURS_FACTURE = (Debiteur.PAYEUR, Debiteur.ETABLISSEMENT)
_STATUTS_SANS_RESTE = (StatutCreance.ANNULEE, StatutCreance.ABANDONNEE)


def cle_tache_cpam(creance_id: int) -> str:
    """Clé de la tâche « vérifier dans Soins 2000 » d'une créance CPAM."""
    return f"cpam:creance:{creance_id}"


def total_recu(creance: Creance) -> Decimal:
    """Somme des allocations des paiements non annulés sur la créance."""
    montants = Allocation.objects.filter(
        creance_id=creance.pk, paiement__annule_le__isnull=True,
    ).values_list("montant", flat=True)
    return sum((Decimal(m) for m in montants), ZERO)


def solde_creance(creance: Creance) -> Decimal:
    """Reste à encaisser : montant − allocations des paiements non annulés.

    Une créance annulée (facture annulée, circuit modifié) ou abandonnée n'a plus de reste
    dû : 0.
    """
    if creance.statut in _STATUTS_SANS_RESTE:
        return ZERO
    return Decimal(creance.montant) - total_recu(creance)


def solde_facture(facture: Facture) -> Decimal:
    """Somme des soldes des créances payeur ou établissement de la facture."""
    creances = Creance.objects.filter(facture_id=facture.pk, debiteur__in=DEBITEURS_FACTURE)
    return sum((solde_creance(c) for c in creances), ZERO)


def creances_ouvertes(debiteur: str | None = None):
    """Créances ouvertes, annotées de ``total_recu`` et ``solde`` (Decimal au centime),
    les plus anciennes d'abord."""
    recu = Coalesce(
        Sum("allocations__montant", filter=Q(allocations__paiement__annule_le__isnull=True)),
        Value(ZERO), output_field=_DECIMAL,
    )
    qs = Creance.objects.filter(statut=StatutCreance.OUVERTE)
    if debiteur is not None:
        if debiteur not in Debiteur.values:
            raise ValueError(f"Débiteur inconnu : {debiteur!r}")
        qs = qs.filter(debiteur=debiteur)
    return (
        qs.annotate(total_recu=recu)
        .annotate(solde=ExpressionWrapper(F("montant") - F("total_recu"), output_field=_DECIMAL))
        .select_related("patient", "payeur", "facture", "acte")
        .order_by("cree_le", "pk")
    )


def date_dernier_paiement(facture: Facture) -> date | None:
    """Date du dernier paiement non annulé alloué à une créance de la facture."""
    dates = Allocation.objects.filter(
        creance__facture_id=facture.pk, paiement__annule_le__isnull=True,
    ).values_list("paiement__date", flat=True)
    return max(dates, default=None)


def _facture_soldee(facture: Facture) -> bool:
    creances = list(Creance.objects.filter(facture_id=facture.pk, debiteur__in=DEBITEURS_FACTURE))
    if not any(c.statut == StatutCreance.SOLDEE for c in creances):
        return False
    return not any(c.statut == StatutCreance.OUVERTE for c in creances)


def actualiser(creance: Creance, utilisateur=None) -> Creance:
    """Met le statut de la créance en accord avec son solde, puis celui de sa facture.

    - ouverte et solde nul : « soldée » ; la tâche de vérification CPAM est close ;
    - soldée et solde redevenu positif (paiement annulé) : « ouverte » de nouveau ;
    - toutes les créances payeur/établissement de la facture soldées : la facture passe
      « payée » (``facture_payee``) et ``paiement_rapproche`` est émis, une seule fois.

    Une facture déjà « payée » dont une créance est rouverte redevient « envoyée »
    (``facture_non_payee``) : ``solde_facture`` dit le reste dû.
    """
    with transaction.atomic():
        creance = Creance.objects.select_for_update().select_related("facture").get(pk=creance.pk)
        solde = solde_creance(creance)
        if solde < 0:
            raise ValueError(f"La créance n°{creance.pk} a reçu plus que son montant.")
        if creance.statut == StatutCreance.OUVERTE and solde == 0:
            creance.statut = StatutCreance.SOLDEE
            creance.close_le = horloge.maintenant()
            creance.save(update_fields=["statut", "close_le", "modifie_le"])
            tracer("creance_soldee", creance, utilisateur=utilisateur,
                   debiteur=creance.debiteur, montant=creance.montant)
            if creance.debiteur == Debiteur.CPAM:
                taches.clore(cle_tache_cpam(creance.pk), utilisateur=utilisateur)
        elif creance.statut == StatutCreance.SOLDEE and solde > 0:
            creance.statut = StatutCreance.OUVERTE
            creance.close_le = None
            creance.save(update_fields=["statut", "close_le", "modifie_le"])
            tracer("creance_rouverte", creance, utilisateur=utilisateur,
                   debiteur=creance.debiteur, solde=solde)
            if creance.facture_id and creance.facture.statut == StatutFacture.PAYEE:
                # Le paiement est annulé : la facture n'est plus payée, ses relances
                # reprennent là où elles en étaient.
                services_facturation.facture_non_payee(creance.facture, utilisateur)
                creance.facture.refresh_from_db()

        facture = creance.facture
        if (facture is not None and creance.debiteur in DEBITEURS_FACTURE
                and facture.statut in (StatutFacture.EMISE, StatutFacture.ENVOYEE)
                and _facture_soldee(facture)):
            facture = services_facturation.facture_payee(facture, utilisateur)
            paiement_rapproche.send(sender=Facture, facture=facture, utilisateur=utilisateur)
    return creance
