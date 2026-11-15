"""Archive ZIP chiffrée AES-256 au format WinZip « AE-2 » (décision D96).

C'est le format que 7-Zip, WinZip, PeaZip, Keka… ouvrent en demandant le mot de passe :
la sauvegarde se relit sans le logiciel. Ce module écrit et relit ce format avec la
seule bibliothèque `cryptography` et la bibliothèque standard.

Rappel de la norme (https://www.winzip.com/en/support/aes-encryption/) :

- méthode de compression 99, bit 0 des drapeaux à 1, champ supplémentaire 0x9901
  (version 2 = « AE-2 », éditeur « AE », force 3 = AES-256, méthode réelle) ;
- clés tirées du mot de passe par PBKDF2-HMAC-SHA1, 1000 itérations (imposé par la
  norme), sel de 16 octets : 32 octets de clé AES, 32 de clé HMAC, 2 de vérificateur ;
- données : sel | vérificateur (2) | AES-256 en mode compteur (compteur de 128 bits
  petit-boutiste, à partir de 1) | HMAC-SHA1 du texte chiffré tronqué à 10 octets ;
- en AE-2, le CRC vaut 0 : l'intégrité repose sur le HMAC.

Le mode CTR de `cryptography` incrémente un compteur gros-boutiste : le flux de clé est
donc fabriqué ici en chiffrant (AES en mode ECB) des blocs de compteurs petit-boutistes,
par morceaux d'un Mio, puis combiné par XOR. Lecture et écriture se font par morceaux :
la mémoire reste bornée quelle que soit la taille de la sauvegarde.

Encodage du mot de passe : la norme ne le fixe pas. Un mot de passe en ASCII (lettres
sans accent, chiffres, signes) donne les mêmes octets partout ; c'est pourquoi l'écran
Sauvegarde n'accepte que ces caractères (`mot_de_passe_portable`). Au-delà, l'écriture
utilise UTF-8 (forme NFC) et la lecture essaie UTF-8 puis Windows-1252 (ce que fait
7-Zip 22 sur un Windows français). Le mot de passe n'est jamais écrit, ni journalisé,
ni conservé ici.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import struct
import sys
import unicodedata
import zlib
from array import array
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO, Iterable

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .chiffrement import ErreurChiffrement, FichierCorrompu, PhraseIncorrecte

# --- Constantes du format ------------------------------------------------------------

SIGNATURE_LOCALE = 0x04034B50
SIGNATURE_CENTRALE = 0x02014B50
SIGNATURE_FIN = 0x06054B50
SIGNATURE_FIN_ZIP64 = 0x06064B50
SIGNATURE_LOCALISATEUR_ZIP64 = 0x07064B50
DEBUT_ZIP = b"PK\x03\x04"

_LOCALE = struct.Struct("<IHHHHHIIIHH")  # 30 octets
_CENTRALE = struct.Struct("<IHHHHHHIIIHHHHHII")  # 46 octets
_FIN = struct.Struct("<IHHHHIIH")  # 22 octets
_FIN_ZIP64 = struct.Struct("<IQHHIIQQQQ")  # 56 octets
_LOCALISATEUR_ZIP64 = struct.Struct("<IIQI")  # 20 octets
_EN_TETE_EXTRA = struct.Struct("<HH")

METHODE_STOCKEE = 0
METHODE_DEFLATE = 8
METHODE_AES = 99
ID_EXTRA_ZIP64 = 0x0001
ID_EXTRA_AES = 0x9901
VERSION_AE1, VERSION_AE2 = 1, 2
FORCE_AES256 = 3
# force → (longueur de clé, longueur de sel)
_FORCES = {1: (16, 8), 2: (24, 12), 3: (32, 16)}
ITERATIONS_PBKDF2 = 1000  # imposé par la norme WinZip AE
TAILLE_VERIFICATEUR = 2
TAILLE_MAC = 10

VERSION_CREATION = 63  # « 6.3 », MS-DOS
VERSION_AES = 51  # version minimale exigée par la norme pour une entrée AE
VERSION_ZIP64 = 45
VERSION_SIMPLE = 20
ATTRIBUT_ARCHIVE = 0x20

MAX_16 = 0xFFFF
MAX_32 = 0xFFFFFFFF

TAILLE_MORCEAU = 1 << 20  # 1 Mio, multiple de 16
_TAILLE_BLOC_AES = 16


# --- Flux de clé AES-CTR petit-boutiste ----------------------------------------------


def _xor(a: bytes, b: bytes) -> bytes:
    """XOR de deux suites d'octets de même longueur (entiers de Python : rapide en C)."""
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little")


class _CompteurAES:
    """AES en mode compteur à la manière de WinZip : compteur 128 bits petit-boutiste,
    premier bloc = 1. Chiffrer et déchiffrer sont la même opération."""

    def __init__(self, cle: bytes):
        self._ecb = Cipher(algorithms.AES(cle), modes.ECB()).encryptor()
        self._compteur = 1
        self._reste = b""

    def _blocs(self, nombre: int) -> bytes:
        debut = self._compteur
        if debut + nombre > 1 << 64:
            raise ErreurChiffrement("Fichier trop volumineux pour ce format.")
        # Blocs de 16 octets : compteur sur les 8 premiers (petit-boutiste), zéros ensuite.
        compteurs = array("Q", bytes(_TAILLE_BLOC_AES * nombre))
        compteurs[0::2] = array("Q", range(debut, debut + nombre))
        if sys.byteorder != "little":
            compteurs.byteswap()
        self._compteur += nombre
        return self._ecb.update(compteurs.tobytes())

    def appliquer(self, donnees: bytes) -> bytes:
        n = len(donnees)
        if not n:
            return b""
        flux = self._reste
        manque = n - len(flux)
        if manque > 0:
            flux += self._blocs(-(-manque // _TAILLE_BLOC_AES))
        self._reste = flux[n:]
        return _xor(donnees, flux[:n])


@dataclass(frozen=True)
class _Cles:
    aes: bytes
    hmac: bytes
    verificateur: bytes


def mot_de_passe_portable(mot_de_passe: str) -> bool:
    """Vrai si le mot de passe n'a que des caractères ASCII imprimables (espace compris) :
    tout logiciel qui ouvre les ZIP chiffrés le relira à l'identique."""
    return all(" " <= c <= "~" for c in mot_de_passe)


def _octets(mot_de_passe: str) -> bytes:
    if not isinstance(mot_de_passe, str) or not mot_de_passe:
        raise ValueError("Le mot de passe est vide.")
    return unicodedata.normalize("NFC", mot_de_passe).encode("utf-8")


def _encodages_possibles(mot_de_passe: str) -> list[bytes]:
    """UTF-8 d'abord (écriture de ce module), puis Windows-1252 (7-Zip sur Windows)."""
    candidats = [_octets(mot_de_passe)]
    try:
        autre = unicodedata.normalize("NFC", mot_de_passe).encode("cp1252")
    except UnicodeEncodeError:
        autre = None
    if autre is not None and autre not in candidats:
        candidats.append(autre)
    return candidats


def _deriver(mot_de_passe: bytes, sel: bytes, force: int = FORCE_AES256) -> _Cles:
    longueur, _ = _FORCES[force]
    brut = hashlib.pbkdf2_hmac(
        "sha1", mot_de_passe, sel, ITERATIONS_PBKDF2, 2 * longueur + TAILLE_VERIFICATEUR
    )
    return _Cles(brut[:longueur], brut[longueur:2 * longueur], brut[2 * longueur:])


# --- Écriture ----------------------------------------------------------------------


@dataclass(frozen=True)
class EntreeClaire:
    """Petit fichier lisible sans mot de passe (le mode d'emploi)."""

    nom: str
    contenu: bytes


@dataclass(frozen=True)
class EntreeChiffree:
    """Fichier chiffré, lu par morceaux dans `source` ; `taille` est vérifiée."""

    nom: str
    source: BinaryIO
    taille: int


def _date_dos(moment: datetime) -> tuple[int, int]:
    if moment.year < 1980:
        moment = datetime(1980, 1, 1)
    heure = (moment.hour << 11) | (moment.minute << 5) | (moment.second // 2)
    jour = ((moment.year - 1980) << 9) | (moment.month << 5) | moment.day
    return heure, jour


def _nom_octets(nom: str) -> tuple[bytes, int]:
    """Nom encodé et drapeau UTF-8 (bit 11) s'il n'est pas en ASCII."""
    try:
        return nom.encode("ascii"), 0
    except UnicodeEncodeError:
        return nom.encode("utf-8"), 1 << 11


def _extra(identifiant: int, donnees: bytes) -> bytes:
    return _EN_TETE_EXTRA.pack(identifiant, len(donnees)) + donnees


def _extra_aes(methode_reelle: int) -> bytes:
    return _extra(ID_EXTRA_AES, struct.pack("<H2sBH", VERSION_AE2, b"AE", FORCE_AES256, methode_reelle))


class _Ecrivain:
    def __init__(self, sortie: BinaryIO):
        self.sortie = sortie
        self.position = 0

    def ecrire(self, donnees: bytes) -> None:
        self.sortie.write(donnees)
        self.position += len(donnees)


@dataclass
class _Centrale:
    nom: bytes
    drapeaux: int
    methode: int
    version: int
    crc: int
    taille_compressee: int
    taille: int
    position: int
    extra_aes: bytes
    zip64: bool


def ecrire_archive(
    sortie: BinaryIO,
    *,
    claires: Iterable[EntreeClaire],
    chiffrees: Iterable[EntreeChiffree],
    mot_de_passe: str,
    date: datetime,
    forcer_zip64: bool = False,
    taille_morceau: int = TAILLE_MORCEAU,
) -> None:
    """Écrit une archive ZIP : entrées en clair (stockées), puis entrées chiffrées AE-2.

    `sortie` n'a pas besoin d'être repositionnable : les tailles sont connues d'avance.
    `forcer_zip64` sert aux tests : extensions Zip64 même pour un petit fichier (elles
    s'activent d'elles-mêmes au-delà de 4 Gio).
    """
    if taille_morceau <= 0 or taille_morceau % _TAILLE_BLOC_AES:
        raise ValueError("La taille des morceaux doit être un multiple de 16.")
    octets_mdp = _octets(mot_de_passe)  # refuse un mot de passe vide avant toute écriture
    ecrivain = _Ecrivain(sortie)
    heure, jour = _date_dos(date)
    centrales: list[_Centrale] = []

    for entree in claires:
        nom, utf8 = _nom_octets(entree.nom)
        crc = zlib.crc32(entree.contenu)
        taille = len(entree.contenu)
        if taille >= MAX_32:
            raise ValueError("Entrée en clair trop grande.")
        position = ecrivain.position
        ecrivain.ecrire(_LOCALE.pack(SIGNATURE_LOCALE, VERSION_SIMPLE, utf8, METHODE_STOCKEE,
                                     heure, jour, crc, taille, taille, len(nom), 0) + nom)
        ecrivain.ecrire(entree.contenu)
        centrales.append(_Centrale(nom, utf8, METHODE_STOCKEE, VERSION_SIMPLE, crc, taille,
                                   taille, position, b"", False))

    for entree in chiffrees:
        nom, utf8 = _nom_octets(entree.nom)
        drapeaux = utf8 | 0x1  # bit 0 : entrée chiffrée
        sel = secrets.token_bytes(_FORCES[FORCE_AES256][1])
        cles = _deriver(octets_mdp, sel)
        taille = entree.taille
        taille_compressee = len(sel) + TAILLE_VERIFICATEUR + taille + TAILLE_MAC
        position = ecrivain.position
        zip64 = forcer_zip64 or taille_compressee >= MAX_32 or position >= MAX_32
        extra_aes = _extra_aes(METHODE_STOCKEE)
        if zip64:
            extra_local = _extra(ID_EXTRA_ZIP64, struct.pack("<QQ", taille, taille_compressee))
            tailles_locales = (MAX_32, MAX_32)
        else:
            extra_local = b""
            tailles_locales = (taille_compressee, taille)
        extra_local += extra_aes
        ecrivain.ecrire(_LOCALE.pack(SIGNATURE_LOCALE, VERSION_AES, drapeaux, METHODE_AES,
                                     heure, jour, 0, *tailles_locales, len(nom),
                                     len(extra_local)) + nom + extra_local)
        ecrivain.ecrire(sel + cles.verificateur)

        aes = _CompteurAES(cles.aes)
        mac = hmac.new(cles.hmac, digestmod=hashlib.sha1)
        lus = 0
        while lus < taille:
            morceau = entree.source.read(min(taille_morceau, taille - lus))
            if not morceau:
                break
            lus += len(morceau)
            chiffre = aes.appliquer(morceau)
            mac.update(chiffre)
            ecrivain.ecrire(chiffre)
        if lus != taille or entree.source.read(1):
            raise ErreurChiffrement("La taille du fichier a changé pendant la sauvegarde.")
        ecrivain.ecrire(mac.digest()[:TAILLE_MAC])
        centrales.append(_Centrale(nom, drapeaux, METHODE_AES, VERSION_AES, 0, taille_compressee,
                                   taille, position, extra_aes, zip64))

    debut_centrale = ecrivain.position
    for c in centrales:
        if c.zip64:
            extra = _extra(ID_EXTRA_ZIP64, struct.pack("<QQQ", c.taille, c.taille_compressee,
                                                       c.position)) + c.extra_aes
            tailles, position = (MAX_32, MAX_32), MAX_32
        else:
            extra = c.extra_aes
            tailles, position = (c.taille_compressee, c.taille), c.position
        ecrivain.ecrire(_CENTRALE.pack(
            SIGNATURE_CENTRALE, VERSION_CREATION, c.version, c.drapeaux, c.methode, heure, jour,
            c.crc, *tailles, len(c.nom), len(extra), 0, 0, 0, ATTRIBUT_ARCHIVE, position,
        ) + c.nom + extra)
    taille_centrale = ecrivain.position - debut_centrale
    nombre = len(centrales)

    fin_zip64 = (forcer_zip64 or debut_centrale >= MAX_32 or taille_centrale >= MAX_32
                 or nombre >= MAX_16)
    if fin_zip64:
        position_fin64 = ecrivain.position
        ecrivain.ecrire(_FIN_ZIP64.pack(
            SIGNATURE_FIN_ZIP64, _FIN_ZIP64.size - 12, VERSION_CREATION, VERSION_ZIP64, 0, 0,
            nombre, nombre, taille_centrale, debut_centrale))
        ecrivain.ecrire(_LOCALISATEUR_ZIP64.pack(SIGNATURE_LOCALISATEUR_ZIP64, 0, position_fin64, 1))
        ecrivain.ecrire(_FIN.pack(SIGNATURE_FIN, 0, 0, MAX_16, MAX_16, MAX_32, MAX_32, 0))
    else:
        ecrivain.ecrire(_FIN.pack(SIGNATURE_FIN, 0, 0, nombre, nombre, taille_centrale,
                                  debut_centrale, 0))


# --- Lecture -----------------------------------------------------------------------


@dataclass(frozen=True)
class InfoEntree:
    nom: str
    drapeaux: int
    methode: int
    crc: int
    taille_compressee: int
    taille: int
    position: int
    aes: tuple[int, int, int] | None  # (version AE, force, méthode réelle)
    debut_donnees: int = 0

    @property
    def chiffree(self) -> bool:
        return bool(self.drapeaux & 0x1)


def _corrompu(message: str = "Fichier de sauvegarde abîmé ou incomplet.") -> FichierCorrompu:
    return FichierCorrompu(message)


def _lire_exactement(entree: BinaryIO, taille: int) -> bytes:
    donnees = entree.read(taille)
    if len(donnees) != taille:
        raise _corrompu()
    return donnees


def _extras(brut: bytes) -> dict[int, bytes]:
    extras, i = {}, 0
    while i < len(brut):
        if i + 4 > len(brut):
            raise _corrompu()
        identifiant, taille = _EN_TETE_EXTRA.unpack_from(brut, i)
        if i + 4 + taille > len(brut) or identifiant in extras:
            raise _corrompu()
        extras[identifiant] = brut[i + 4:i + 4 + taille]
        i += 4 + taille
    return extras


def _zip64(extras: dict[int, bytes], valeurs: list[int], maxima: list[int]) -> list[int]:
    """Remplace, dans l'ordre de la norme, les valeurs saturées par celles du champ Zip64."""
    besoin = [i for i, (v, m) in enumerate(zip(valeurs, maxima)) if v == m]
    if not besoin:
        return valeurs
    donnees = extras.get(ID_EXTRA_ZIP64)
    if donnees is None or len(donnees) < 8 * len(besoin):
        raise _corrompu()
    resultat = list(valeurs)
    for rang, i in enumerate(besoin):
        (resultat[i],) = struct.unpack_from("<Q", donnees, 8 * rang)
    return resultat


def _aes(extras: dict[int, bytes]) -> tuple[int, int, int] | None:
    donnees = extras.get(ID_EXTRA_AES)
    if donnees is None:
        return None
    if len(donnees) != 7:
        raise _corrompu()
    version, editeur, force, methode = struct.unpack("<H2sBH", donnees)
    if editeur != b"AE" or version not in (VERSION_AE1, VERSION_AE2) or force not in _FORCES:
        raise _corrompu("Chiffrement de la sauvegarde non pris en charge.")
    return version, force, methode


def _taille_fichier(entree: BinaryIO) -> int:
    entree.seek(0, 2)
    return entree.tell()


def lister(entree: BinaryIO) -> list[InfoEntree]:
    """Lit et contrôle la structure de l'archive (répertoire central et en-têtes locaux).

    Lève `FichierCorrompu` au moindre écart : fin de fichier absente ou déplacée, en-tête
    local différent du répertoire central, données qui se chevauchent.
    """
    taille = _taille_fichier(entree)
    if taille < _FIN.size:
        raise _corrompu()
    queue_taille = min(taille, _FIN.size + MAX_16 + _LOCALISATEUR_ZIP64.size)
    entree.seek(taille - queue_taille)
    queue = _lire_exactement(entree, queue_taille)
    rang = queue.rfind(struct.pack("<I", SIGNATURE_FIN))
    # La fin du répertoire doit se terminer pile à la fin du fichier (commentaire compris) :
    # un fichier tronqué ou rallongé est refusé.
    while rang >= 0 and not (
        rang + _FIN.size <= len(queue)
        and rang + _FIN.size + struct.unpack_from("<H", queue, rang + 20)[0] == len(queue)
    ):
        rang = queue.rfind(struct.pack("<I", SIGNATURE_FIN), 0, rang)
    if rang < 0:
        raise _corrompu()
    position_fin = taille - queue_taille + rang
    (_, disque, disque_central, nombre_disque, nombre, taille_centrale, debut_centrale,
     _) = _FIN.unpack_from(queue, rang)
    fin_reelle = position_fin

    loc = rang - _LOCALISATEUR_ZIP64.size
    if loc >= 0 and struct.unpack_from("<I", queue, loc)[0] == SIGNATURE_LOCALISATEUR_ZIP64:
        _, disque64, position_fin64, disques = _LOCALISATEUR_ZIP64.unpack_from(queue, loc)
        if disque64 != 0 or disques != 1:
            raise _corrompu("Archive en plusieurs morceaux : non prise en charge.")
        if position_fin64 + _FIN_ZIP64.size != position_fin - _LOCALISATEUR_ZIP64.size:
            raise _corrompu()
        entree.seek(position_fin64)
        (signature, _, _, _, disque, disque_central, nombre_disque, nombre, taille_centrale,
         debut_centrale) = _FIN_ZIP64.unpack(_lire_exactement(entree, _FIN_ZIP64.size))
        if signature != SIGNATURE_FIN_ZIP64:
            raise _corrompu()
        fin_reelle = position_fin64
    if disque != 0 or disque_central != 0 or nombre_disque != nombre:
        raise _corrompu("Archive en plusieurs morceaux : non prise en charge.")
    if debut_centrale + taille_centrale != fin_reelle:
        raise _corrompu()

    entree.seek(debut_centrale)
    repertoire = _lire_exactement(entree, taille_centrale)
    infos: list[InfoEntree] = []
    i = 0
    for _ in range(nombre):
        if i + _CENTRALE.size > len(repertoire):
            raise _corrompu()
        (signature, _, _, drapeaux, methode, _, _, crc, taille_c, taille_d, l_nom, l_extra,
         l_comm, disque_debut, _, _, position) = _CENTRALE.unpack_from(repertoire, i)
        if signature != SIGNATURE_CENTRALE:
            raise _corrompu()
        i += _CENTRALE.size
        if i + l_nom + l_extra + l_comm > len(repertoire):
            raise _corrompu()
        nom_brut = repertoire[i:i + l_nom]
        extras = _extras(repertoire[i + l_nom:i + l_nom + l_extra])
        i += l_nom + l_extra + l_comm
        taille_d, taille_c, position = _zip64(extras, [taille_d, taille_c, position],
                                              [MAX_32, MAX_32, MAX_32])
        if disque_debut not in (0, MAX_16):
            raise _corrompu("Archive en plusieurs morceaux : non prise en charge.")
        try:
            nom = nom_brut.decode("utf-8" if drapeaux & (1 << 11) else "cp437")
        except UnicodeDecodeError:
            raise _corrompu() from None
        infos.append(InfoEntree(nom, drapeaux, methode, crc, taille_c, taille_d, position,
                                _aes(extras)))
    if i != len(repertoire):
        raise _corrompu()
    if len({info.nom for info in infos}) != len(infos):
        raise _corrompu("Archive : nom en double.")

    # En-têtes locaux : identiques au répertoire central, données sans chevauchement.
    controlees = []
    for info in infos:
        entree.seek(info.position)
        (signature, _, drapeaux, methode, _, _, crc, taille_c, taille_d, l_nom,
         l_extra) = _LOCALE.unpack(_lire_exactement(entree, _LOCALE.size))
        nom_brut = _lire_exactement(entree, l_nom)
        extras = _extras(_lire_exactement(entree, l_extra))
        if drapeaux & 0x8:  # tailles dans un descripteur après les données
            raise _corrompu("Archive d'un type non pris en charge.")
        taille_d, taille_c = _zip64(extras, [taille_d, taille_c], [MAX_32, MAX_32])
        if (signature != SIGNATURE_LOCALE or drapeaux != info.drapeaux or methode != info.methode
                or crc != info.crc or taille_c != info.taille_compressee
                or taille_d != info.taille or _aes(extras) != info.aes
                or nom_brut.decode("utf-8" if drapeaux & (1 << 11) else "cp437",
                                   errors="replace") != info.nom):
            raise _corrompu()
        debut = info.position + _LOCALE.size + l_nom + l_extra
        controlees.append(InfoEntree(**{**info.__dict__, "debut_donnees": debut}))
    limite = debut_centrale
    for info in sorted(controlees, key=lambda x: x.position, reverse=True):
        if info.debut_donnees + info.taille_compressee > limite:
            raise _corrompu()
        limite = info.position
    return controlees


def _decompresser(methode: int):
    if methode == METHODE_STOCKEE:
        return None
    if methode == METHODE_DEFLATE:
        return zlib.decompressobj(-15)
    raise _corrompu("Méthode de compression non prise en charge.")


def _lire_donnees(entree: BinaryIO, info: InfoEntree, sortie: BinaryIO, mot_de_passe: str | None,
                  taille_morceau: int) -> None:
    entree.seek(info.debut_donnees)
    reste = info.taille_compressee
    crc_attendu = True
    aes = mac = None
    methode = info.methode
    if info.chiffree:
        if info.methode != METHODE_AES or info.aes is None:
            raise _corrompu("Chiffrement de la sauvegarde non pris en charge.")
        version, force, methode = info.aes
        longueur_sel = _FORCES[force][1]
        if reste < longueur_sel + TAILLE_VERIFICATEUR + TAILLE_MAC:
            raise _corrompu()
        sel = _lire_exactement(entree, longueur_sel)
        verificateur = _lire_exactement(entree, TAILLE_VERIFICATEUR)
        cles = None
        for octets_mdp in (_encodages_possibles(mot_de_passe) if mot_de_passe else []):
            essai = _deriver(octets_mdp, sel, force)
            if hmac.compare_digest(verificateur, essai.verificateur):
                cles = essai
                break
        if cles is None:
            raise PhraseIncorrecte("Mot de passe incorrect pour cette sauvegarde.")
        aes = _CompteurAES(cles.aes)
        mac = hmac.new(cles.hmac, digestmod=hashlib.sha1)
        reste -= longueur_sel + TAILLE_VERIFICATEUR + TAILLE_MAC
        crc_attendu = version == VERSION_AE1
    elif info.methode == METHODE_AES:
        raise _corrompu()

    decompresseur = _decompresser(methode)
    crc = 0
    taille = 0
    while reste:
        morceau = _lire_exactement(entree, min(taille_morceau, reste))
        reste -= len(morceau)
        if aes is not None:
            mac.update(morceau)
            morceau = aes.appliquer(morceau)
        if decompresseur is not None:
            try:
                morceau = decompresseur.decompress(morceau)
            except zlib.error:
                raise _corrompu() from None
        crc = zlib.crc32(morceau, crc)
        taille += len(morceau)
        sortie.write(morceau)
    if decompresseur is not None:
        try:
            fin = decompresseur.flush()
        except zlib.error:
            raise _corrompu() from None
        if not decompresseur.eof:
            raise _corrompu()
        crc = zlib.crc32(fin, crc)
        taille += len(fin)
        sortie.write(fin)
    if mac is not None:
        if not hmac.compare_digest(_lire_exactement(entree, TAILLE_MAC), mac.digest()[:TAILLE_MAC]):
            raise _corrompu("Sauvegarde abîmée : le contrôle d'intégrité a échoué.")
    if taille != info.taille or (crc_attendu and crc != info.crc):
        raise _corrompu()


class _Neant:
    def write(self, _donnees):
        pass


def extraire(entree: BinaryIO, nom: str, sortie: BinaryIO, mot_de_passe: str | None, *,
             taille_morceau: int = TAILLE_MORCEAU) -> None:
    """Contrôle toute l'archive puis écrit dans `sortie` le contenu de l'entrée `nom`.

    Les entrées en clair sont vérifiées par leur CRC ; l'entrée chiffrée par son
    vérificateur (`PhraseIncorrecte` avant d'écrire quoi que ce soit) puis par son HMAC
    (`FichierCorrompu` à la fin : `sortie` peut alors contenir un début de données, que
    l'appelant doit jeter).
    """
    infos = lister(entree)
    cible = next((info for info in infos if info.nom == nom), None)
    if cible is None:
        raise _corrompu("Ce fichier n'est pas une sauvegarde du logiciel.")
    for info in infos:
        if info is not cible and not info.chiffree:
            _lire_donnees(entree, info, _Neant(), None, taille_morceau)
    _lire_donnees(entree, cible, sortie, mot_de_passe, taille_morceau)
