"""Compétence fournie par le socle de l'assistant : l'essai de connexion."""
from connecteurs.ia import RequeteIA

from .registre import Competence

CODE_ESSAI = "assistant.essai"


def _preparer(demande):
    # Consignes les plus courtes possible : chaque jeton d'entrée coûte ~0,15 s.
    return RequeteIA(systeme="Réponds OK.", utilisateur="OK ?", max_jetons=10)


def _interpreter(demande, reponse):
    return []  # un essai ne propose rien : seuls la réponse et la durée comptent


def _exemple(demande):
    return "OK"


ESSAI = Competence(
    code=CODE_ESSAI,
    libelle="Essai de connexion",
    preparer=_preparer,
    interpreter=_interpreter,
    exemple=_exemple,
    hors_interrupteur=True,
)
