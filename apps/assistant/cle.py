"""Clé du modèle payant, rangée dans le coffre de Windows (décision D120 du 22/11/2026 :
« trouve un moyen pour que je rentre la clé dans le logiciel puis qu'elle soit stockée
chiffrée »).

- La clé se colle sur l'écran Plus → Assistant ; elle part dans le gestionnaire
  d'identifiants de Windows (le « coffre »), par le même mécanisme que la phrase de la
  sauvegarde et le mot de passe de la messagerie (``apps.sauvegarde.coffre``, bibliothèque
  ``keyring``). Windows la chiffre pour la session de l'utilisateur.
- Elle n'est plus jamais affichée, ni en entier ni en partie. Elle n'est jamais écrite dans
  la base (seule la DATE de l'enregistrement y est : ``ParametresIA.cle_enregistree_le``),
  ni dans la session, une adresse, un journal, le journal d'audit (qui note seulement le
  geste), une sauvegarde ou le paquet d'installation.
- Ordre de lecture à l'usage : le coffre d'abord ; sinon le fichier (``<données>/secrets/
  anthropic.key``, ou le fichier désigné par ORTHO_FICHIER_CLE_ANTHROPIC), gardé pour
  l'essai sur ce poste et pour ne rien casser.
- Un fichier de clé trouvé dans le dossier « secrets » peut être rangé dans le coffre puis
  effacé, d'un geste explicite (jamais automatique) : ``ranger_fichier``. Le fichier désigné
  par la variable d'environnement, lui, n'est jamais touché.
- Pas de vérification de la clé par un appel (il serait payant) : seulement un contrôle de
  forme (``connecteurs.ia_claude.controler_forme_cle``).

Tests : le vrai coffre n'est jamais utilisé quand ``settings.ASSISTANT_CLIENT_REEL_INTERDIT``
est vrai (réglages des tests) ; ``_coffre`` est aussi le point d'injection d'un
``CoffreMemoire``.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.views.decorators.debug import sensitive_variables

from apps.sauvegarde.coffre import CoffreMemoire, ErreurCoffre, coffre_par_defaut
from apps.socle import horloge
from apps.socle.journal import tracer
from connecteurs import ia_claude

logger = logging.getLogger("ortho.assistant")

NOM_COFFRE = "assistant-anthropic"
VARIABLE_FICHIER_CLE = "ORTHO_FICHIER_CLE_ANTHROPIC"

PRESENTE = "presente"
ABSENTE = "absente"
ILLISIBLE = "illisible"
INDISPONIBLE = "indisponible"

MESSAGE_COFFRE_REFUSE = ("Le coffre de Windows a refusé d'enregistrer la clé : rien n'a été "
                         "changé. Réessayez, ou redémarrez la tablette.")
MESSAGE_COFFRE_MUET = ("Le coffre de Windows ne répond pas : rien n'a été changé. Réessayez, "
                       "ou redémarrez la tablette.")
MESSAGE_COFFRE_INDISPONIBLE = ("Le coffre de Windows ne répond pas : la clé du modèle payant ne "
                               "peut pas être lue pour l'instant.")
MESSAGE_PAS_DE_FICHIER = "Aucun fichier de clé à ranger dans le dossier « secrets »."

# Coffre des tests (jamais le vrai) : voir `_coffre`.
_COFFRE_ESSAIS = CoffreMemoire()


def _coffre():
    """Coffre de Windows ; un coffre en mémoire sous les réglages des tests."""
    if getattr(settings, "ASSISTANT_CLIENT_REEL_INTERDIT", False):
        return _COFFRE_ESSAIS
    return coffre_par_defaut()


# --- Fichier (ancienne façon, gardée en second recours) --------------------------------------


def dossier_secrets() -> Path:
    """Dossier « secrets » du dossier des données : hors du dépôt, jamais sauvegardé
    (apps.sauvegarde n'emporte que la base, les documents et les journaux)."""
    return Path(settings.DATA_DIR) / ia_claude.NOM_DOSSIER_SECRETS


def fichier_designe() -> bool:
    return bool(os.environ.get(VARIABLE_FICHIER_CLE, "").strip())


def chemin_fichier() -> Path:
    autre = os.environ.get(VARIABLE_FICHIER_CLE, "").strip()
    if autre:
        return Path(autre).expanduser()
    return dossier_secrets() / ia_claude.NOM_FICHIER_CLE


# --- Coffre --------------------------------------------------------------------------------


@sensitive_variables("valeur")
def etat_coffre(coffre=None) -> str:
    """« presente », « absente » ou « indisponible » ; jamais la clé elle-même."""
    try:
        valeur = (coffre or _coffre()).lire(NOM_COFFRE)
    except ErreurCoffre:
        return INDISPONIBLE
    except Exception as exc:  # bibliothèque absente ou cassée : comme un coffre muet
        logger.warning("assistant coffre illisible (%s)", type(exc).__name__)
        return INDISPONIBLE
    return PRESENTE if valeur else ABSENTE


@sensitive_variables("valeur")
def _lire_coffre(coffre=None) -> str | None:
    try:
        valeur = (coffre or _coffre()).lire(NOM_COFFRE)
    except Exception:
        return None
    return valeur.strip() if isinstance(valeur, str) and valeur.strip() else None


@dataclass(frozen=True)
class EtatCle:
    """Où est la clé, sans jamais la lire pour l'afficher."""

    coffre: str          # presente, absente, indisponible
    fichier: str         # presente, absente, illisible (sans lire le contenu)
    fichier_designe: bool
    enregistree_le: object = None

    @property
    def source(self) -> str:
        """« coffre », « fichier » ou « » : celle qui servira à l'usage."""
        if self.coffre == PRESENTE:
            return "coffre"
        if self.fichier == PRESENTE:
            return "fichier"
        return ""

    @property
    def resume(self) -> str:
        """presente, absente, illisible ou indisponible (état utile au modèle payant)."""
        if self.source:
            return PRESENTE
        if self.fichier == ILLISIBLE:
            return ILLISIBLE
        if self.coffre == INDISPONIBLE:
            return INDISPONIBLE
        return ABSENTE

    @property
    def fichier_a_ranger(self) -> bool:
        """Un fichier de clé est dans le dossier « secrets » : l'écran propose de le ranger
        dans le coffre et de l'effacer (jamais pour un fichier désigné par la variable)."""
        return not self.fichier_designe and self.fichier in (PRESENTE, ILLISIBLE)


def etat(parametres=None, coffre=None) -> EtatCle:
    return EtatCle(coffre=etat_coffre(coffre), fichier=ia_claude.etat_cle(chemin_fichier()),
                   fichier_designe=fichier_designe(),
                   enregistree_le=getattr(parametres, "cle_enregistree_le", None))


@sensitive_variables("valeur")
def lire(coffre=None) -> str:
    """La clé à utiliser : le coffre d'abord, sinon le fichier. Lève ``CleAbsente`` (message
    simple, jamais la clé)."""
    valeur = _lire_coffre(coffre)
    if valeur:
        return valeur
    try:
        return ia_claude.lire_cle(chemin_fichier())
    except ia_claude.CleAbsente:
        if etat_coffre(coffre) == INDISPONIBLE:
            raise ia_claude.CleAbsente(MESSAGE_COFFRE_INDISPONIBLE) from None
        raise


# --- Gestes de l'utilisateur -------------------------------------------------------------------


def _parametres():
    from .models import ParametresIA

    return ParametresIA.charger()


@sensitive_variables("texte", "valeur")
def enregistrer(texte: str, *, utilisateur=None, coffre=None) -> bool:
    """Contrôle la forme de la clé collée et la range dans le coffre. Rend True si elle en
    remplace une autre. Lève ValueError (forme refusée, message simple sans la clé) ou
    ErreurCoffre (coffre muet ou refus)."""
    valeur = ia_claude.controler_forme_cle(texte)
    coffre = coffre or _coffre()
    remplacement = etat_coffre(coffre) == PRESENTE
    try:
        coffre.ecrire(NOM_COFFRE, valeur)
    except ErreurCoffre:
        raise
    except Exception as exc:
        logger.warning("assistant clé non enregistrée (%s)", type(exc).__name__)
        raise ErreurCoffre(MESSAGE_COFFRE_REFUSE) from None
    p = _parametres()
    p.cle_enregistree_le = horloge.maintenant()
    p.save(update_fields=["cle_enregistree_le"])
    tracer("ia_cle_enregistree", p, utilisateur=utilisateur, remplacement=remplacement)
    logger.info("assistant clé du modèle payant rangée dans le coffre")
    return remplacement


def retirer(*, utilisateur=None, coffre=None) -> bool:
    """Retire la clé du coffre. Rend False si elle n'y était pas. Lève ErreurCoffre."""
    coffre = coffre or _coffre()
    try:
        efface = bool(coffre.effacer(NOM_COFFRE))
    except ErreurCoffre:
        raise
    except Exception as exc:
        logger.warning("assistant clé non retirée (%s)", type(exc).__name__)
        raise ErreurCoffre(MESSAGE_COFFRE_MUET) from None
    p = _parametres()
    p.cle_enregistree_le = None
    p.save(update_fields=["cle_enregistree_le"])
    tracer("ia_cle_retiree", p, utilisateur=utilisateur, efface=efface)
    logger.info("assistant clé du modèle payant retirée du coffre")
    return efface


@sensitive_variables("valeur", "relue")
def ranger_fichier(*, utilisateur=None, coffre=None) -> str:
    """Geste explicite : le fichier de clé du dossier « secrets » est rangé dans le coffre
    (s'il n'y a pas déjà une clé), relu pour contrôle, puis effacé.

    Rend « rangee » (la clé du fichier est maintenant dans le coffre) ou « effacee » (le
    coffre avait déjà une clé : elle est gardée, le fichier est seulement effacé). Lève
    ValueError (pas de fichier, fichier illisible : rien n'est effacé) ou ErreurCoffre."""
    if fichier_designe():
        raise ValueError(MESSAGE_PAS_DE_FICHIER)
    chemin = dossier_secrets() / ia_claude.NOM_FICHIER_CLE
    if ia_claude.etat_cle(chemin) == ABSENTE and not chemin.exists():
        raise ValueError(MESSAGE_PAS_DE_FICHIER)
    coffre = coffre or _coffre()
    etat_avant = etat_coffre(coffre)
    if etat_avant == INDISPONIBLE:
        raise ErreurCoffre(MESSAGE_COFFRE_MUET)
    resultat = "effacee"
    if etat_avant != PRESENTE:
        try:
            valeur = ia_claude.controler_forme_cle(ia_claude.lire_cle(chemin))
        except (ia_claude.CleAbsente, ValueError):
            raise ValueError("Le fichier de la clé est vide ou illisible : rien n'a été "
                             "rangé ni effacé. Collez plutôt la clé dans le champ "
                             "ci-dessus.") from None
        try:
            coffre.ecrire(NOM_COFFRE, valeur)
        except ErreurCoffre:
            raise
        except Exception as exc:
            logger.warning("assistant clé non rangée (%s)", type(exc).__name__)
            raise ErreurCoffre(MESSAGE_COFFRE_REFUSE) from None
        relue = _lire_coffre(coffre)
        if relue != valeur:  # jamais effacer le fichier sans copie sûre dans le coffre
            raise ErreurCoffre(MESSAGE_COFFRE_REFUSE)
        resultat = "rangee"
    try:
        chemin.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("assistant fichier de clé non effacé (%s)", type(exc).__name__)
        raise ValueError("La clé est dans le coffre, mais le fichier n'a pas pu être "
                         "effacé : fermez les fenêtres qui l'utilisent, puis réessayez.") \
            from None
    p = _parametres()
    if resultat == "rangee":
        p.cle_enregistree_le = horloge.maintenant()
        p.save(update_fields=["cle_enregistree_le"])
    tracer("ia_cle_fichier_range", p, utilisateur=utilisateur, resultat=resultat)
    logger.info("assistant fichier de clé %s", resultat)
    return resultat
