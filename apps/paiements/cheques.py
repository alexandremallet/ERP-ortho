"""Chèques reçus et remises de chèques (brief §6.6 « Revue hebdomadaire » étape 3,
§7 Rapprochement, règle 3).

Un chèque saisi est alloué tout de suite aux créances choisies, dans l'ordre donné,
par ``regles.rapprochement.repartir_paiement`` ; l'excédent devient un trop-perçu. Les
chèques se groupent ensuite par remise ; la ligne du relevé se rapproche du total de la
remise (``rapprochement.rapprocher_remise``).
"""
from __future__ import annotations

from datetime import date as Date
from decimal import Decimal

from django.db import transaction

from apps.socle.journal import tracer
from regles import rapprochement as regles

from . import operations, soldes
from .models import ModePaiement, Paiement, RemiseCheques
from .operations import EtatInvalide


def saisir_cheque(*, date: Date, montant: Decimal, payeur, creances, numero_cheque: str = "",
                  utilisateur, note: str = "") -> Paiement:
    """Enregistre un chèque reçu et l'alloue aux ``creances`` dans l'ordre donné ; chaque
    créance reçoit au plus son solde, le reste devient un trop-perçu avec une tâche."""
    montant = operations.exiger_montant(montant, "montant du chèque")
    if not isinstance(date, Date):
        raise EtatInvalide("La date du chèque est obligatoire.")
    with transaction.atomic():
        choisies = operations.verrouiller_creances(list(creances))
        faits = [
            regles.CreanceOuverte(
                identifiant=c.pk, debiteur=regles.TypeDebiteur(c.debiteur),
                solde=soldes.solde_creance(c), date=c.date_origine,
            )
            for c in choisies
        ]
        repartition = regles.repartir_paiement(montant, faits)
        par_pk = {c.pk: c for c in choisies}
        paires = [(par_pk[pk], part) for pk, part in repartition.allocations]
        return operations.enregistrer_paiement(
            date=date, montant=montant, mode=ModePaiement.CHEQUE, repartition=paires,
            utilisateur=utilisateur, payeur_id=payeur.pk if payeur is not None else None,
            numero_cheque=numero_cheque, note=note, action="cheque_saisi",
        )


def cheques_hors_remise():
    """Chèques saisis, non annulés, pas encore groupés dans une remise."""
    return Paiement.objects.filter(
        mode=ModePaiement.CHEQUE, remise__isnull=True, annule_le__isnull=True,
    ).order_by("date", "pk")


def creer_remise(cheques, date: Date, utilisateur) -> RemiseCheques:
    """Groupe des chèques saisis (non annulés, hors remise) en une remise datée."""
    ids = [c.pk if isinstance(c, Paiement) else int(c) for c in cheques]
    if not ids:
        raise EtatInvalide("Une remise contient au moins un chèque.")
    if len(set(ids)) != len(ids):
        raise EtatInvalide("Un même chèque est cité deux fois.")
    with transaction.atomic():
        trouves = list(Paiement.objects.select_for_update().filter(pk__in=ids))
        if len(trouves) != len(ids):
            raise EtatInvalide("Un chèque de la remise est introuvable.")
        for cheque in trouves:
            if cheque.mode != ModePaiement.CHEQUE:
                raise EtatInvalide(f"Le paiement n°{cheque.pk} n'est pas un chèque.")
            if cheque.est_annule:
                raise EtatInvalide(f"Le chèque n°{cheque.pk} est annulé.")
            if cheque.remise_id is not None:
                raise EtatInvalide(f"Le chèque n°{cheque.pk} est déjà dans une remise.")
        remise = RemiseCheques.objects.create(
            date=date, creee_par=utilisateur if getattr(utilisateur, "is_authenticated", False)
            else None,
        )
        for cheque in trouves:
            cheque.remise = remise
            cheque.save(update_fields=["remise", "modifie_le"])
        tracer("remise_creee", remise, utilisateur=utilisateur, cheques=sorted(ids),
               total=remise.total)
    return remise


def annuler_cheque(cheque: Paiement, motif: str, utilisateur) -> Paiement:
    """Annule un chèque saisi par erreur (jamais supprimé) ; ses créances sont rouvertes.
    Refusé si sa remise est déjà rapprochée du relevé."""
    if Paiement.objects.get(pk=cheque.pk).mode != ModePaiement.CHEQUE:
        raise EtatInvalide("Ce paiement n'est pas un chèque.")
    return operations.annuler_paiement(cheque, motif, utilisateur)
