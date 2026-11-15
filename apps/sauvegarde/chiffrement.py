"""Chiffrement en flux des sauvegardes (brief §10 : sauvegarde chiffrée).

ANCIEN FORMAT, gardé pour relire les sauvegardes `.orthosav` faites avant le 15/11/2026 :
depuis la décision D96, les sauvegardes sont des ZIP chiffrés AES-256 (voir `zip_aes`).
Les exceptions ci-dessous servent aux deux formats.

Format « ORTHOSAV » version 1, tous les entiers en gros-boutiste :

    en-tête (39 octets)     magic b"ORTHOSAV" | version (1) | log2(N) scrypt (1) | r (1)
                            | p (1) | taille de bloc (4) | sel (16) | préfixe de nonce (7)
    empreinte (32 octets)   SHA-256 de l'en-tête : détecte un en-tête abîmé
    vérificateur (32)       HMAC-SHA256(clé de vérification, en-tête) : détecte une
                            phrase incorrecte avant de déchiffrer quoi que ce soit
    blocs                   AES-256-GCM, chacun = texte chiffré (≤ taille de bloc) + tag (16)

La clé est dérivée de la phrase secrète par scrypt (64 octets : 32 pour AES-256-GCM,
32 pour le vérificateur). Le nonce de chaque bloc vaut préfixe (7) | compteur (4) |
drapeau (1), le drapeau valant 1 pour le dernier bloc seulement (construction
« STREAM ») : un fichier tronqué, des blocs permutés ou ajoutés font échouer
l'authentification. L'en-tête entier sert de données associées à chaque bloc.

Le fichier n'est jamais chargé entier en mémoire : un bloc lu, un bloc d'avance.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import struct
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"ORTHOSAV"
VERSION_FORMAT = 1
_ENTETE = struct.Struct(">8sBBBBI16s7s")  # 39 octets
TAILLE_EMPREINTE = 32
TAILLE_VERIFICATEUR = 32
TAILLE_TAG = 16

TAILLE_BLOC_DEFAUT = 1 << 20  # 1 Mio
TAILLE_BLOC_MIN = 1 << 10
TAILLE_BLOC_MAX = 1 << 24

# Coût scrypt : N = 2**17, r = 8, p = 1, soit 128 Mio de mémoire et ~0,5 s sur le poste.
LOG2_N_DEFAUT = 17
R_DEFAUT = 8
P_DEFAUT = 1
# Bornes acceptées à la lecture : un en-tête ne doit pas pouvoir exiger des Go de mémoire.
_LOG2_N_BORNES = (10, 20)
_R_BORNES = (1, 16)
_P_BORNES = (1, 4)

_COMPTEUR_MAX = 2**32 - 1


class ErreurChiffrement(Exception):
    """Base des erreurs de ce module."""


class PhraseIncorrecte(ErreurChiffrement):
    """La phrase secrète ne correspond pas à ce fichier."""


class FichierCorrompu(ErreurChiffrement):
    """Le fichier n'est pas une sauvegarde valide : tronqué, modifié ou d'un autre format."""


@dataclass(frozen=True)
class ParametresScrypt:
    log2_n: int = LOG2_N_DEFAUT
    r: int = R_DEFAUT
    p: int = P_DEFAUT


def _normaliser(phrase: str) -> bytes:
    if not isinstance(phrase, str) or not phrase:
        raise ValueError("La phrase secrète est vide.")
    # NFC : une même phrase saisie sur deux claviers donne les mêmes octets.
    return unicodedata.normalize("NFC", phrase).encode("utf-8")


def _deriver(phrase: str, sel: bytes, params: ParametresScrypt) -> tuple[bytes, bytes]:
    kdf = Scrypt(salt=sel, length=64, n=2**params.log2_n, r=params.r, p=params.p)
    cles = kdf.derive(_normaliser(phrase))
    return cles[:32], cles[32:]


def _nonce(prefixe: bytes, compteur: int, dernier: bool) -> bytes:
    if compteur > _COMPTEUR_MAX:
        raise ErreurChiffrement("Fichier trop volumineux pour ce format.")
    return prefixe + compteur.to_bytes(4, "big") + (b"\x01" if dernier else b"\x00")


def chiffrer_flux(
    entree: BinaryIO,
    sortie: BinaryIO,
    phrase: str,
    *,
    parametres: ParametresScrypt | None = None,
    taille_bloc: int = TAILLE_BLOC_DEFAUT,
) -> None:
    """Chiffre `entree` vers `sortie`, bloc par bloc."""
    params = parametres or ParametresScrypt(log2_n=LOG2_N_DEFAUT)
    if not TAILLE_BLOC_MIN <= taille_bloc <= TAILLE_BLOC_MAX:
        raise ValueError("Taille de bloc hors bornes.")
    sel = secrets.token_bytes(16)
    prefixe = secrets.token_bytes(7)
    entete = _ENTETE.pack(
        MAGIC, VERSION_FORMAT, params.log2_n, params.r, params.p, taille_bloc, sel, prefixe
    )
    cle, cle_verif = _deriver(phrase, sel, params)
    sortie.write(entete)
    sortie.write(hashlib.sha256(entete).digest())
    sortie.write(hmac.new(cle_verif, entete, hashlib.sha256).digest())

    aes = AESGCM(cle)
    compteur = 0
    courant = entree.read(taille_bloc)
    while True:
        suivant = entree.read(taille_bloc) if len(courant) == taille_bloc else b""
        dernier = not suivant
        sortie.write(aes.encrypt(_nonce(prefixe, compteur, dernier), courant, entete))
        if dernier:
            return
        courant = suivant
        compteur += 1


def _lire_exactement(entree: BinaryIO, taille: int) -> bytes:
    donnees = entree.read(taille)
    if len(donnees) != taille:
        raise FichierCorrompu("Fichier tronqué : en-tête incomplet.")
    return donnees


def dechiffrer_flux(entree: BinaryIO, sortie: BinaryIO, phrase: str) -> None:
    """Déchiffre `entree` vers `sortie`.

    Lève `PhraseIncorrecte` avant d'écrire quoi que ce soit si la phrase est fausse ;
    `FichierCorrompu` si l'en-tête ou un bloc est altéré, ou si le fichier est tronqué.
    En cas de `FichierCorrompu`, `sortie` peut contenir un début de données : c'est
    à l'appelant de la jeter (voir `dechiffrer_fichier`).
    """
    entete = _lire_exactement(entree, _ENTETE.size)
    magic, version, log2_n, r, p, taille_bloc, sel, prefixe = _ENTETE.unpack(entete)
    if magic != MAGIC:
        raise FichierCorrompu("Ce fichier n'est pas une sauvegarde OrthoGestion.")
    empreinte = _lire_exactement(entree, TAILLE_EMPREINTE)
    if not hmac.compare_digest(empreinte, hashlib.sha256(entete).digest()):
        raise FichierCorrompu("En-tête de la sauvegarde altéré.")
    if version != VERSION_FORMAT:
        raise FichierCorrompu(f"Version de format {version} non prise en charge.")
    if not (
        _LOG2_N_BORNES[0] <= log2_n <= _LOG2_N_BORNES[1]
        and _R_BORNES[0] <= r <= _R_BORNES[1]
        and _P_BORNES[0] <= p <= _P_BORNES[1]
        and TAILLE_BLOC_MIN <= taille_bloc <= TAILLE_BLOC_MAX
    ):
        raise FichierCorrompu("Paramètres de l'en-tête hors bornes.")

    verificateur = _lire_exactement(entree, TAILLE_VERIFICATEUR)
    cle, cle_verif = _deriver(phrase, sel, ParametresScrypt(log2_n, r, p))
    if not hmac.compare_digest(verificateur, hmac.new(cle_verif, entete, hashlib.sha256).digest()):
        raise PhraseIncorrecte("Phrase secrète incorrecte pour cette sauvegarde.")

    aes = AESGCM(cle)
    taille_chiffree = taille_bloc + TAILLE_TAG
    compteur = 0
    courant = entree.read(taille_chiffree)
    while True:
        suivant = entree.read(taille_chiffree) if len(courant) == taille_chiffree else b""
        dernier = not suivant
        if len(courant) < TAILLE_TAG:
            raise FichierCorrompu("Fichier tronqué.")
        try:
            clair = aes.decrypt(_nonce(prefixe, compteur, dernier), courant, entete)
        except InvalidTag:
            raise FichierCorrompu(
                f"Bloc {compteur} altéré, ou fichier tronqué."
            ) from None
        sortie.write(clair)
        if dernier:
            return
        courant = suivant
        compteur += 1


def _ecrire_atomiquement(destination: Path, ecrire) -> None:
    """Écrit via un fichier temporaire du même dossier, puis `os.replace`."""
    destination = Path(destination)
    fd, temporaire = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".partiel"
    )
    try:
        with os.fdopen(fd, "wb") as sortie:
            ecrire(sortie)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        try:
            os.unlink(temporaire)
        except FileNotFoundError:
            pass
        raise


def chiffrer_fichier(
    source: Path,
    destination: Path,
    phrase: str,
    *,
    parametres: ParametresScrypt | None = None,
    taille_bloc: int = TAILLE_BLOC_DEFAUT,
) -> None:
    """Chiffre `source` dans `destination` (écriture atomique)."""
    with open(source, "rb") as entree:
        _ecrire_atomiquement(
            destination,
            lambda sortie: chiffrer_flux(
                entree, sortie, phrase, parametres=parametres, taille_bloc=taille_bloc
            ),
        )


def dechiffrer_fichier(source: Path, destination: Path, phrase: str) -> None:
    """Déchiffre `source` dans `destination` ; rien n'est laissé si le contrôle échoue."""
    with open(source, "rb") as entree:
        _ecrire_atomiquement(destination, lambda sortie: dechiffrer_flux(entree, sortie, phrase))
