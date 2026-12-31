"""Textes des factures et des e-mails d'envoi (brief §6.5 « Envoi », §7 « Référence de
paiement », annexe G « Envoi de facture »).

Les modèles viennent de ``ParametresFacturation`` ; seules les variables de
``models.VARIABLES_MESSAGE`` y sont permises. Aucun intitulé d'acte, aucune note de
séance ni donnée clinique dans un message (brief §7 Factures, règle 3).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from apps.socle.models import ParametresCabinet

from .models import ParametresFacturation


def euros(montant: Decimal) -> str:
    """Decimal("1234.5") → « 1 234,50 € » (espaces insécables)."""
    montant = Decimal(montant).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    entier, _, decimales = f"{montant:,.2f}".partition(".")
    return f"{entier.replace(',', ' ')},{decimales} €"


def nombre_fr(valeur: Decimal) -> str:
    """Decimal("33.99") → « 33,99 » ; Decimal("26.0") → « 26 »."""
    texte = format(Decimal(valeur).normalize(), "f")
    return texte.replace(".", ",")


def date_fr(valeur: date | None) -> str:
    return f"{valeur:%d/%m/%Y}" if valeur else ""


def iban_lisible(iban: str) -> str:
    iban = "".join((iban or "").split()).upper()
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))


def signature(cabinet: ParametresCabinet) -> str:
    """Nom du cabinet pour signer les messages (paramètres, jamais en dur)."""
    return " ".join(p for p in (cabinet.prenom, cabinet.nom) if p).strip()


@dataclass(frozen=True)
class Message:
    objet: str
    corps: str
    # Décision D100 : « Texte personnalisé pour … » (vide : modèle par défaut).
    personnalise: str = ""


def _parametres_pour(code: str, *, contact=None, lieu=None) -> ParametresFacturation:
    """Paramètres du message, personnalisés pour ce contact et cet établissement
    (décision D100 : le texte le plus précis qui existe)."""
    from apps.documents.personnalisation import personnaliser

    return personnaliser(ParametresFacturation.charger(), (code,), contact=contact, lieu=lieu)


def lieu_de_facture(facture):
    """Établissement concerné par le message d'une facture : le lieu facturé (facture
    d'établissement), sinon le lieu de vie du patient.
    # DÉCISION PROVISOIRE (D100) : pour une facture à une famille, l'établissement dont
    # le texte personnalisé s'applique est le lieu de vie du patient."""
    if facture.lieu_id is not None:
        return facture.lieu
    patient = facture.patient if facture.patient_id is not None else None
    return patient.lieu_de_vie if patient is not None else None


def variables_facture(facture, cabinet: ParametresCabinet | None = None) -> dict[str, str]:
    cabinet = cabinet or ParametresCabinet.charger()
    return {
        "reference": facture.reference_paiement,
        "montant": euros(facture.total),
        "echeance": date_fr(facture.echeance),
        "iban": iban_lisible(cabinet.iban),
        "bic": (cabinet.bic or "").upper(),
        "ordre_cheque": cabinet.ordre_cheques,
        "signature": signature(cabinet),
        "numero": facture.numero,
        "date_facture": date_fr(facture.date_emission),
    }


def message_envoi_facture(facture, *, contact=None, lieu=None) -> Message:
    """Objet et corps de l'e-mail d'envoi d'une facture émise ; ``contact`` et ``lieu`` :
    destinataire et établissement, pour le texte personnalisé (D100)."""
    if not facture.numero or not facture.reference_paiement:
        raise ValueError("Seule une facture émise s'envoie.")
    parametres = _parametres_pour("facturation.envoi_patient", contact=contact, lieu=lieu)
    variables = variables_facture(facture)
    objet = parametres.modele_objet_facture.format(**variables)
    corps = parametres.modele_corps_facture.format(**variables)
    # Garde-fou : la référence doit figurer dans l'objet et dans le corps (§7).
    if facture.reference_paiement not in objet or facture.reference_paiement not in corps:
        raise ValueError("La référence de paiement manque dans l'objet ou le corps.")
    return Message(objet=" ".join(objet.split()), corps=corps,
                   personnalise=_mention(parametres))


def _mention(parametres) -> str:
    from apps.documents.personnalisation import mention

    return mention(parametres)


def periode_fr(debut: date | None, fin: date | None) -> str:
    """« du 01/03/2026 au 31/03/2026 » ; « le 05/03/2026 » sur un seul jour."""
    if not debut or not fin:
        return ""
    if debut == fin:
        return f"le {date_fr(debut)}"
    return f"du {date_fr(debut)} au {date_fr(fin)}"


def message_envoi_facture_etablissement(facture, *, lieu=None) -> Message:
    """Objet et corps de l'e-mail d'envoi d'une facture d'établissement émise (lot 6) :
    numéro de facture, montant, échéance et moyens de paiement ; aucun intitulé d'acte ni
    donnée clinique (le détail figure sur le PDF joint). Sur une facture par patient, la
    référence « NOM Prénom – n° » est citée (§7 Référence de paiement, règle 1)."""
    if not facture.numero or not facture.reference_paiement:
        raise ValueError("Seule une facture émise s'envoie.")
    parametres = _parametres_pour("facturation.envoi_etablissement", lieu=lieu)
    variables = {
        **variables_facture(facture),
        "etablissement": facture.destinataire_nom,
        "periode": periode_fr(facture.periode_debut, facture.periode_fin),
    }
    objet = parametres.modele_objet_facture_etablissement.format(**variables)
    corps = parametres.modele_corps_facture_etablissement.format(**variables)
    # Garde-fou : le numéro de facture figure dans l'objet et dans le corps (§7 Référence
    # de paiement, règle 3 : les établissements sont invités à l'indiquer).
    if facture.numero not in objet or facture.numero not in corps:
        raise ValueError("Le numéro de facture manque dans l'objet ou le corps.")
    return Message(objet=" ".join(objet.split()), corps=corps,
                   personnalise=_mention(parametres))
