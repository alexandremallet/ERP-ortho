"""Messages de facturation déclarés à l'écran « Messages »
(``apps.documents.modeles_messages``).

Les textes restent dans ``ParametresFacturation`` ; la validation est celle de ses champs
(``models.valider_modele_message`` et ``valider_modele_message_etablissement``).
L'aperçu passe par ``messages.message_envoi_facture`` et
``message_envoi_facture_etablissement``, les fonctions des vrais envois ; elles lisent
leurs paramètres en base : l'aperçu les y pose dans une TRANSACTION ANNULÉE
(``transaction_annulee``), avec une facture fictive non enregistrée. Rien n'est gardé.
"""
from __future__ import annotations

from apps.documents import exemples
from apps.documents.modeles_messages import (
    PUBLIC_ETABLISSEMENT,
    PUBLIC_FAMILLE,
    ApercuMessage,
    ModeleMessage,
    Variable,
    champ_parametre,
    declarer,
    transaction_annulee,
    validation_parametres,
)

from . import messages
from .models import VARIABLES_MESSAGE, VARIABLES_MESSAGE_ETABLISSEMENT, ParametresFacturation

EXPLICATIONS = {
    "reference": "la référence à recopier par le payeur : NOM Prénom du patient – numéro de "
                 "facture",
    "numero": "le numéro de la facture",
    "date_facture": "la date de la facture",
    "montant": "le montant à payer",
    "echeance": "la date limite de paiement",
    "iban": "votre IBAN (paramètres du cabinet)",
    "bic": "votre BIC (paramètres du cabinet)",
    "ordre_cheque": "le nom à inscrire sur les chèques",
    "signature": "votre prénom et votre nom",
    "etablissement": "le nom de l'établissement facturé",
    "periode": "la période des actes facturés (« du … au … »)",
}
ORDRE = ("reference", "numero", "date_facture", "montant", "echeance", "iban", "bic",
         "ordre_cheque", "signature", "etablissement", "periode")


def _variables(permises) -> tuple[Variable, ...]:
    return tuple(Variable(n, EXPLICATIONS[n]) for n in ORDRE if n in permises)


def facture_exemple():
    """Facture fictive de l'aperçu (remplacée dans un test par une vraie facture pour
    comparer l'aperçu et un vrai envoi)."""
    return exemples.facture()


def facture_etablissement_exemple():
    return exemples.facture_etablissement()


def _composer(fonction, facture, valeurs: dict):
    """Compose avec les textes saisis posés en base le temps du calcul, puis annulés."""
    resultat = None
    with transaction_annulee():
        ParametresFacturation.charger()
        ParametresFacturation.objects.filter(pk=ParametresFacturation.PK_UNIQUE).update(**valeurs)
        resultat = fonction(facture)
    return resultat


def _apercu_patient(valeurs: dict) -> ApercuMessage:
    facture = facture_exemple()
    message = _composer(messages.message_envoi_facture, facture, valeurs)
    return ApercuMessage(message.objet, message.corps,
                         pieces=(f"Facture {facture.numero} (PDF)",))


def _apercu_etablissement(valeurs: dict) -> ApercuMessage:
    facture = facture_etablissement_exemple()
    message = _composer(messages.message_envoi_facture_etablissement, facture, valeurs)
    return ApercuMessage(message.objet, message.corps,
                         pieces=(f"Facture {facture.numero} (PDF)",),
                         remarques=("Sur une facture par patient, {reference} vaut « NOM "
                                    "Prénom – numéro » ; sur une facture mensuelle, le "
                                    "numéro seul.",))


def declarer_messages() -> None:
    """Appelé par ``FacturationConfig.ready``."""
    valider = validation_parametres(ParametresFacturation)
    variables = _variables(VARIABLES_MESSAGE)
    declarer(ModeleMessage(
        code="facturation.envoi_patient", groupe="Factures",
        libelle="Envoi d'une facture à une famille",
        quand=("Préparé quand vous envoyez une facture émise : par e-mail, facture jointe ; "
               "rien ne part sans votre confirmation."),
        destinataire="la personne qui paie (patient, famille ou tuteur)",
        champs=(
            champ_parametre(ParametresFacturation, "modele_objet_facture", "Objet de l'e-mail",
                            variables=variables, obligatoires=("reference",), reference=True),
            champ_parametre(ParametresFacturation, "modele_corps_facture", "Texte",
                            variables=variables, obligatoires=("reference",), reference=True),
        ),
        apercu=_apercu_patient, valider=valider, public=PUBLIC_FAMILLE,
        exemple=exemples.DESCRIPTION_FACTURE,
    ))
    variables_etab = _variables(VARIABLES_MESSAGE_ETABLISSEMENT)
    aide = "Doit contenir {numero} ou {reference} : l'établissement le recopie avec son paiement."
    declarer(ModeleMessage(
        code="facturation.envoi_etablissement", groupe="Factures",
        libelle="Envoi d'une facture à un établissement",
        quand=("Préparé quand vous envoyez une facture d'établissement émise, à son adresse "
               "de facturation ; rien ne part sans votre confirmation."),
        destinataire="le service de facturation de l'établissement",
        champs=(
            champ_parametre(ParametresFacturation, "modele_objet_facture_etablissement",
                            "Objet de l'e-mail", variables=variables_etab, reference=True,
                            aide=aide),
            champ_parametre(ParametresFacturation, "modele_corps_facture_etablissement",
                            "Texte", variables=variables_etab, reference=True, aide=aide),
        ),
        apercu=_apercu_etablissement, valider=valider, public=PUBLIC_ETABLISSEMENT,
        variables_reference=("numero", "reference"),
        exemple=exemples.DESCRIPTION_ETABLISSEMENT,
    ))
