"""Exemple ENTIÈREMENT FICTIF des aperçus de l'écran « Messages ».

Rien ici ne lit la base : un patient « EXEMPLE Paul », une facture « 2026-0000 » de
35,35 €, un établissement « EHPAD Exemple Les Tilleuls ». Les objets rendus ne sont pas
des enregistrements : ils portent seulement ce que lit le code de composition des
messages (référence, numéro, dates, montant…).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from regles.relances import reference_paiement

NOM = "Exemple"
PRENOM = "Paul"
NUMERO = "2026-0000"
NUMERO_SUIVANT = "2026-0001"
DATE_FACTURE = date(2026, 10, 1)
ECHEANCE = date(2026, 10, 31)
MONTANT = Decimal("35.35")
MONTANT_SUIVANT = Decimal("88.37")
MONTANT_ETABLISSEMENT = Decimal("277.49")
DATE_NAISSANCE = date(1938, 4, 12)
DATE_ACTE = date(2026, 9, 28)
DATE_ORDONNANCE = date(2026, 9, 15)
DATE_DECES = date(2026, 10, 20)
DATE_LETTRE = date(2026, 12, 14)
DATE_VISITE = date(2026, 12, 3)
ETABLISSEMENT = "EHPAD Exemple Les Tilleuls"
INTITULE_ACTE = "Bilan des fonctions oro-myo-faciales et de l'oralité"

DESCRIPTION_FACTURE = "patient EXEMPLE Paul, facture 2026-0000 du 01/10/2026, 35,35 €"
DESCRIPTION_ETABLISSEMENT = ("EHPAD Exemple Les Tilleuls, facture 2026-0000 du 01/10/2026, "
                             "277,49 €")


def reference_patient(nom: str = NOM, prenom: str = PRENOM) -> str:
    """« NOM Prénom », comme ``Patient.reference``."""
    return f"{nom.upper()} {prenom}"


def patient(nom: str = NOM, prenom: str = PRENOM) -> SimpleNamespace:
    return SimpleNamespace(nom=nom, prenom=prenom, reference=reference_patient(nom, prenom),
                           date_naissance=DATE_NAISSANCE, date_deces=DATE_DECES)


def facture(numero: str = NUMERO, total: Decimal = MONTANT) -> SimpleNamespace:
    """Facture d'un patient, émise : ce que lisent les messages de facture et de relance."""
    return SimpleNamespace(
        numero=numero, reference_paiement=reference_paiement(NOM, PRENOM, numero),
        date_emission=DATE_FACTURE, echeance=ECHEANCE, total=total,
        destinataire_nom="", periode_debut=None, periode_fin=None, patient_id=None,
    )


def facture_etablissement() -> SimpleNamespace:
    """Facture mensuelle d'établissement : la référence est le numéro de facture."""
    return SimpleNamespace(
        numero=NUMERO, reference_paiement=NUMERO, date_emission=DATE_FACTURE,
        echeance=ECHEANCE, total=MONTANT_ETABLISSEMENT, destinataire_nom=ETABLISSEMENT,
        periode_debut=date(2026, 9, 1), periode_fin=date(2026, 9, 30), patient_id=None,
    )


def destinataire_lettre() -> dict:
    """Bloc destinataire d'une lettre (forme acceptée par les lettres des relances)."""
    return {"nom": "Mme EXEMPLE Claire", "adresse": ["1 rue de l'Exemple", "00000 VILLE-EXEMPLE"]}


def notaire_lettre() -> dict:
    return {"nom": "Maître EXEMPLE Jeanne, notaire",
            "adresse": ["2 place de l'Exemple", "00000 VILLE-EXEMPLE"]}
