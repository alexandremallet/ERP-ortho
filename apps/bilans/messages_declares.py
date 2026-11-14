"""Message d'envoi du compte rendu déclaré à l'écran « Messages »
(``apps.documents.modeles_messages``).

Le texte reste dans ``ParametresBilans`` (``objet_envoi``, ``corps_envoi`` : décision D23,
le même message pour tous les canaux). L'application ne contrôlait pas encore ses
variables (un texte faux partait tel quel) : l'écran n'accepte que celles que la
composition remplit (``VARIABLES``). L'aperçu passe par ``services._message``, la
composition des vrais envois ; elle lit ses paramètres en base : ils y sont posés dans
une TRANSACTION ANNULÉE (``transaction_annulee``), avec un bilan fictif non enregistré.
"""
from __future__ import annotations

from types import SimpleNamespace

from apps.documents import exemples
from apps.documents.modeles_messages import (
    PUBLIC_MEDECIN,
    ApercuMessage,
    ModeleMessage,
    Variable,
    champ_parametre,
    declarer,
    transaction_annulee,
)

from .models import ParametresBilans

# Variables remplies par ``services._message``.
VARIABLES = (
    Variable("patient", "NOM Prénom du patient"),
    Variable("naissance", "sa date de naissance"),
    Variable("date_bilan", "la date du bilan"),
    Variable("signature", "votre signature (paramètres du cabinet)"),
)


def bilan_exemple():
    """Bilan fictif : ce que lit la composition du message (acte, date, patient)."""
    patient = SimpleNamespace(reference=exemples.reference_patient(),
                              date_naissance=exemples.DATE_NAISSANCE)
    return SimpleNamespace(acte=SimpleNamespace(date=exemples.DATE_ACTE, patient=patient))


def _apercu(valeurs: dict) -> ApercuMessage:
    from .services import _message

    resultat = None
    with transaction_annulee():
        ParametresBilans.charger()
        ParametresBilans.objects.filter(pk=ParametresBilans.PK_UNIQUE).update(**valeurs)
        resultat = _message(bilan_exemple(), "email")
    objet, corps = resultat
    return ApercuMessage(objet, corps, pieces=("Compte rendu du bilan (PDF)",))


def declarer_messages() -> None:
    """Appelé par ``BilansConfig.ready``."""
    declarer(ModeleMessage(
        code="bilans.envoi_compte_rendu", groupe="Comptes rendus",
        libelle="Envoi du compte rendu au médecin",
        quand=("Quand vous envoyez un compte rendu finalisé, par le moyen de contact préféré "
               "du médecin (e-mail, Apicrypt, MSSanté ou courrier), après l'aperçu."),
        destinataire="le médecin (et l'équipe soignante, si vous la mettez en copie)",
        champs=(
            champ_parametre(ParametresBilans, "objet_envoi", "Objet", variables=VARIABLES),
            champ_parametre(ParametresBilans, "corps_envoi", "Texte", variables=VARIABLES),
        ),
        apercu=_apercu, valider=None, public=PUBLIC_MEDECIN, variables_reference=(),
        exemple="patient EXEMPLE Paul, né le 12/04/1938, bilan du 28/09/2026",
    ))
