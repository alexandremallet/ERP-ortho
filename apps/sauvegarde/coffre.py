"""Secrets dans le gestionnaire d'identifiants de Windows (brief §10).

Les secrets (phrase de sauvegarde, plus tard clés d'API et mot de passe de
messagerie) ne sont jamais écrits dans un fichier, jamais journalisés, jamais
passés en argument de ligne de commande.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

SERVICE = "OrthoGestion"
NOM_PHRASE_SAUVEGARDE = "phrase_sauvegarde"


class ErreurCoffre(Exception):
    """Le gestionnaire d'identifiants est indisponible ou a refusé l'opération."""


@runtime_checkable
class Coffre(Protocol):
    def lire(self, nom: str) -> str | None: ...

    def ecrire(self, nom: str, valeur: str) -> None: ...


class CoffreWindows:
    """Gestionnaire d'identifiants de Windows, via la bibliothèque keyring."""

    def __init__(self, service: str = SERVICE):
        self.service = service

    def lire(self, nom: str) -> str | None:
        import keyring
        from keyring.errors import KeyringError

        try:
            return keyring.get_password(self.service, nom)
        except KeyringError as erreur:
            raise ErreurCoffre(f"Gestionnaire d'identifiants indisponible ({erreur.__class__.__name__}).") from None

    def ecrire(self, nom: str, valeur: str) -> None:
        import keyring
        from keyring.errors import KeyringError

        if not valeur:
            raise ValueError("Valeur vide refusée.")
        try:
            keyring.set_password(self.service, nom, valeur)
        except KeyringError as erreur:
            raise ErreurCoffre(f"Écriture refusée par le gestionnaire d'identifiants ({erreur.__class__.__name__}).") from None

    def __repr__(self) -> str:
        return f"CoffreWindows(service={self.service!r})"


class CoffreMemoire:
    """Coffre en mémoire, pour les tests."""

    def __init__(self, valeurs: dict[str, str] | None = None):
        self._valeurs = dict(valeurs or {})

    def lire(self, nom: str) -> str | None:
        return self._valeurs.get(nom)

    def ecrire(self, nom: str, valeur: str) -> None:
        if not valeur:
            raise ValueError("Valeur vide refusée.")
        self._valeurs[nom] = valeur

    def __repr__(self) -> str:  # ne montre jamais les valeurs
        return f"CoffreMemoire(noms={sorted(self._valeurs)!r})"


def coffre_par_defaut() -> Coffre:
    return CoffreWindows()
