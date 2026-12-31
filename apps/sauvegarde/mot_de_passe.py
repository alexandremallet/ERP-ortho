"""Mot de passe de la sauvegarde fabriqué par le logiciel, sur le poste (décision D113).

Réponse de l'utilisateur du 22/11/2026 (question 34) : « génère un mot de passe le plus
long possible et le plus complexe possible, je le stockerai dans un KeePass ».

- Tirage par le module `secrets` de Python (générateur cryptographique du système) :
  rien ne sort du poste, rien n'est écrit dans un fichier ni journalisé ici.
- 64 caractères parmi les lettres sans accent (majuscules et minuscules), les chiffres et
  quelques signes ASCII choisis pour que 7-Zip, KeePass et l'invite de commandes de
  Windows les relisent sans surprise : ni espace, ni guillemet, ni apostrophe, ni barre
  oblique inverse, ni % ^ & | < > ! (sens particulier dans l'invite de commandes), ni
  parenthèses, accolades ou crochets (sens particulier dans la saisie automatique de
  KeePass). Environ 398 bits d'entropie : bien au-delà de ce qu'une attaque peut essayer.
- Au moins une minuscule, une majuscule, un chiffre et un signe : le tirage est refait
  tant qu'il en manque une (le résultat reste uniforme parmi les mots de passe valides).
"""
from __future__ import annotations

import secrets
import string

from .zip_aes import mot_de_passe_portable

LONGUEUR_GENERE = 64
SIGNES = "-_.,:;?@#*+=/"
ALPHABET = string.ascii_lowercase + string.ascii_uppercase + string.digits + SIGNES
_CLASSES = (string.ascii_lowercase, string.ascii_uppercase, string.digits, SIGNES)


def generer_mot_de_passe(longueur: int = LONGUEUR_GENERE) -> str:
    """Rend un nouveau mot de passe aléatoire ; jamais conservé ici."""
    if longueur < len(_CLASSES):
        raise ValueError("Longueur trop petite.")
    while True:
        mot = "".join(secrets.choice(ALPHABET) for _ in range(longueur))
        if all(any(c in classe for c in mot) for classe in _CLASSES):
            return mot


def est_mot_de_passe_genere(mot: str) -> bool:
    """Vrai si `mot` a exactement la forme d'un mot de passe fabriqué ici (longueur et
    caractères) : seul ce cas est accepté à l'étape « Je l'ai enregistré »."""
    return (isinstance(mot, str) and len(mot) == LONGUEUR_GENERE
            and all(c in ALPHABET for c in mot) and mot_de_passe_portable(mot))
