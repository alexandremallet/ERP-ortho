"""Sauvegarde quotidienne chiffrée et restauration (brief §10, §12 lot 0).

Ce module ne dépend pas de Django : il reçoit des chemins et une horloge.

Archive (zip, avant chiffrement) :
    <nom de la base>        copie cohérente obtenue par l'API backup de SQLite
    documents/...           arborescence des documents
    manifeste.json          version, date, empreinte SHA-256 et taille de chaque fichier
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

from .chiffrement import (
    FichierCorrompu,
    ParametresScrypt,
    chiffrer_flux,
    dechiffrer_fichier,
    dechiffrer_flux,
)

journal = logging.getLogger(__name__)

EXTENSION = ".orthosav"
PREFIXE_NOM = "ortho-sauvegarde-"
NOM_MANIFESTE = "manifeste.json"
DOSSIER_DOCUMENTS = "documents"
VERSION_MANIFESTE = 1
NOM_ETAT = "sauvegarde_etat.json"
_TAILLE_LECTURE = 1 << 20


class ErreurSauvegarde(Exception):
    """Échec d'une sauvegarde ou d'une restauration (message en français)."""


class RestaurationRefusee(ErreurSauvegarde):
    """La restauration écraserait des données en place."""


class SauvegardeInvalide(ErreurSauvegarde):
    """Archive déchiffrée mais incohérente : manifeste, empreinte ou chemin suspect."""


@dataclass(frozen=True)
class RapportRestauration:
    dossier: Path
    base: Path
    date_sauvegarde: str
    nombre_documents: int
    taille_totale: int
    integrite_base: str


# --- Sauvegarde ------------------------------------------------------------


def _copier_base(base: Path, copie: Path) -> None:
    """Copie cohérente par l'API backup : jamais de copie brute d'une base WAL."""
    with closing(sqlite3.connect(base)) as source, closing(sqlite3.connect(copie)) as cible:
        source.backup(cible)
        # La copie est autonome : un seul fichier, sans -wal ni -shm à côté.
        cible.execute("PRAGMA journal_mode=DELETE")


def _fichiers_documents(documents: Path) -> list[tuple[str, Path]]:
    if not documents.is_dir():
        return []
    entrees = []
    for racine, dossiers, fichiers in os.walk(documents):
        dossiers.sort()
        for nom in sorted(fichiers):
            chemin = Path(racine) / nom
            if chemin.is_file() and not chemin.is_symlink():
                relatif = chemin.relative_to(documents).as_posix()
                entrees.append((f"{DOSSIER_DOCUMENTS}/{relatif}", chemin))
    return entrees


def _ajouter(archive: zipfile.ZipFile, nom: str, chemin: Path) -> dict:
    info = zipfile.ZipInfo.from_file(chemin, nom)
    info.compress_type = zipfile.ZIP_DEFLATED
    taille = chemin.stat().st_size
    empreinte = hashlib.sha256()
    with open(chemin, "rb") as entree, archive.open(info, "w", force_zip64=taille > 1 << 30) as sortie:
        while bloc := entree.read(_TAILLE_LECTURE):
            empreinte.update(bloc)
            sortie.write(bloc)
    return {"chemin": nom, "taille": taille, "sha256": empreinte.hexdigest()}


def _construire_archive(copie_base: Path, nom_base: str, documents: Path, zip_chemin: Path,
                        maintenant: datetime) -> dict:
    with zipfile.ZipFile(zip_chemin, "w", allowZip64=True) as archive:
        fichiers = [_ajouter(archive, nom_base, copie_base)]
        for nom, chemin in _fichiers_documents(documents):
            fichiers.append(_ajouter(archive, nom, chemin))
        manifeste = {
            "format": VERSION_MANIFESTE,
            "application": "OrthoGestion",
            "date": maintenant.isoformat(timespec="seconds"),
            "base": nom_base,
            "fichiers": fichiers,
        }
        archive.writestr(NOM_MANIFESTE, json.dumps(manifeste, ensure_ascii=False, indent=1))
    return manifeste


def nom_sauvegarde(maintenant: datetime) -> str:
    return f"{PREFIXE_NOM}{maintenant:%Y%m%d-%H%M%S}{EXTENSION}"


def sauvegarder(
    *,
    base: Path,
    documents: Path,
    destination: Path,
    phrase: str,
    maintenant: datetime,
    parametres: ParametresScrypt | None = None,
) -> Path:
    """Produit `destination/ortho-sauvegarde-AAAAMMJJ-HHMMSS.orthosav` et la relit.

    Le fichier n'apparaît sous son nom définitif qu'après une relecture de contrôle
    réussie (déchiffrement complet et vérification de chaque empreinte). Aucune
    ancienne sauvegarde n'est supprimée.
    """
    base, documents, destination = Path(base), Path(documents), Path(destination)
    if not base.is_file():
        raise ErreurSauvegarde(f"Base introuvable : {base}")
    if not destination.is_dir():
        raise ErreurSauvegarde(f"Dossier de destination introuvable : {destination}")
    final = destination / nom_sauvegarde(maintenant)
    if final.exists():
        raise ErreurSauvegarde(f"Une sauvegarde porte déjà ce nom : {final.name}")

    # DÉCISION PROVISOIRE : la copie de la base et le zip en clair passent par le dossier
    # temporaire de la session Windows (même disque que les données, supposé chiffré),
    # supprimé dans le finally. Seuls la base et les documents sont sauvegardés : la clé
    # de session et l'état de sauvegarde se recréent après restauration.
    dossier_clair = Path(tempfile.mkdtemp(prefix="ortho-sauvegarde-"))
    temporaire: Path | None = None
    try:
        copie_base = dossier_clair / base.name
        _copier_base(base, copie_base)
        zip_chemin = dossier_clair / "archive.zip"
        _construire_archive(copie_base, base.name, documents, zip_chemin, maintenant)

        fd, nom_temporaire = tempfile.mkstemp(
            dir=destination, prefix=f".{final.name}.", suffix=".partiel"
        )
        temporaire = Path(nom_temporaire)
        with os.fdopen(fd, "wb") as sortie, open(zip_chemin, "rb") as entree:
            chiffrer_flux(entree, sortie, phrase, parametres=parametres)
            sortie.flush()
            os.fsync(sortie.fileno())
        zip_chemin.unlink()

        # Relecture de contrôle du fichier réellement écrit sur le support.
        # DÉCISION PROVISOIRE : relue AVANT le renommage, pour qu'une sauvegarde ratée
        # n'apparaisse jamais sous un nom définitif (os.replace ne change pas les octets).
        controle = dossier_clair / "controle.zip"
        with open(temporaire, "rb") as entree, open(controle, "wb") as sortie:
            dechiffrer_flux(entree, sortie, phrase)
        try:
            with zipfile.ZipFile(controle) as archive:
                _parcourir_archive(archive, extraire_vers=None)
        except zipfile.BadZipFile:
            raise SauvegardeInvalide("Relecture de contrôle : archive illisible.") from None

        if final.exists():
            raise ErreurSauvegarde(f"Une sauvegarde porte déjà ce nom : {final.name}")
        os.replace(temporaire, final)
        temporaire = None
    finally:
        if temporaire is not None:
            temporaire.unlink(missing_ok=True)
        shutil.rmtree(dossier_clair, ignore_errors=True)

    journal.info("Sauvegarde réussie (%d octets).", final.stat().st_size)
    return final


# --- Lecture et vérification d'une archive ---------------------------------


def _chemin_sur(nom: str) -> PurePosixPath:
    """Refuse tout chemin d'archive qui pourrait sortir du dossier cible."""
    if not isinstance(nom, str) or not nom or "\\" in nom or "\x00" in nom:
        raise SauvegardeInvalide("Chemin d'archive invalide.")
    chemin = PurePosixPath(nom)
    if chemin.is_absolute() or any(
        partie in ("", ".", "..") or ":" in partie for partie in chemin.parts
    ):
        raise SauvegardeInvalide(f"Chemin d'archive refusé : {nom!r}")
    return chemin


def _lire_manifeste(archive: zipfile.ZipFile) -> dict:
    try:
        manifeste = json.loads(archive.read(NOM_MANIFESTE).decode("utf-8"))
    except KeyError:
        raise SauvegardeInvalide("Manifeste absent de l'archive.") from None
    except (ValueError, UnicodeDecodeError):
        raise SauvegardeInvalide("Manifeste illisible.") from None
    if not isinstance(manifeste, dict) or manifeste.get("format") != VERSION_MANIFESTE:
        raise SauvegardeInvalide("Version de manifeste non prise en charge.")
    fichiers = manifeste.get("fichiers")
    if not isinstance(fichiers, list) or not all(
        isinstance(f, dict)
        and isinstance(f.get("chemin"), str)
        and isinstance(f.get("taille"), int)
        and isinstance(f.get("sha256"), str)
        for f in fichiers
    ):
        raise SauvegardeInvalide("Manifeste mal formé.")
    noms = [f["chemin"] for f in fichiers]
    if len(set(noms)) != len(noms):
        raise SauvegardeInvalide("Manifeste : chemin en double.")
    base = manifeste.get("base")
    if not isinstance(base, str) or base not in noms or len(_chemin_sur(base).parts) != 1:
        raise SauvegardeInvalide("Manifeste : base absente.")
    return manifeste


def _parcourir_archive(archive: zipfile.ZipFile, *, extraire_vers: Path | None) -> dict:
    """Vérifie taille et empreinte de chaque fichier ; extrait si demandé."""
    manifeste = _lire_manifeste(archive)
    attendus = {f["chemin"]: f for f in manifeste["fichiers"]}
    presents = [n for n in archive.namelist() if n != NOM_MANIFESTE]
    if len(presents) != len(set(presents)) or set(presents) != set(attendus):
        raise SauvegardeInvalide("L'archive ne correspond pas à son manifeste.")
    racine = extraire_vers.resolve() if extraire_vers is not None else None

    for nom, attendu in attendus.items():
        relatif = _chemin_sur(nom)
        cible = None
        if racine is not None:
            cible = racine.joinpath(*relatif.parts)
            if not cible.resolve().is_relative_to(racine):
                raise SauvegardeInvalide(f"Chemin d'archive refusé : {nom!r}")
            cible.parent.mkdir(parents=True, exist_ok=True)
        empreinte, taille = hashlib.sha256(), 0
        with archive.open(nom) as entree, (open(cible, "xb") if cible else _Neant()) as sortie:
            while bloc := entree.read(_TAILLE_LECTURE):
                empreinte.update(bloc)
                taille += len(bloc)
                sortie.write(bloc)
        if taille != attendu["taille"] or empreinte.hexdigest() != attendu["sha256"]:
            raise SauvegardeInvalide(f"Empreinte incorrecte pour {nom!r}.")
    return manifeste


class _Neant:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def write(self, _donnees):
        pass


def _integrite(base: Path) -> str:
    try:
        with closing(sqlite3.connect(base)) as connexion:
            lignes = connexion.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as erreur:
        return f"base illisible ({erreur.__class__.__name__})"
    return "; ".join(str(ligne[0]) for ligne in lignes)


# --- Restauration ----------------------------------------------------------


def _dossier_vide_ou_absent(vers: Path) -> bool:
    if not vers.exists():
        return True
    return vers.is_dir() and not any(vers.iterdir())


def restaurer(*, fichier: Path, phrase: str, vers: Path) -> RapportRestauration:
    """Restaure une sauvegarde dans `vers`, qui doit être vide ou inexistant.

    L'extraction se fait dans un dossier voisin, renommé en `vers` seulement si
    toutes les empreintes et l'intégrité de la base sont vérifiées.
    """
    fichier, vers = Path(fichier), Path(vers)
    if not _dossier_vide_ou_absent(vers):
        raise RestaurationRefusee(
            f"Le dossier {vers} n'est pas vide : la restauration n'écrase jamais des données."
        )
    if not fichier.is_file():
        raise ErreurSauvegarde(f"Sauvegarde introuvable : {fichier}")
    vers.parent.mkdir(parents=True, exist_ok=True)

    dossier_clair = Path(tempfile.mkdtemp(prefix="ortho-restauration-"))
    preparation: Path | None = Path(tempfile.mkdtemp(dir=vers.parent, prefix=".ortho-restauration-"))
    try:
        zip_chemin = dossier_clair / "archive.zip"
        dechiffrer_fichier(fichier, zip_chemin, phrase)
        try:
            with zipfile.ZipFile(zip_chemin) as archive:
                manifeste = _parcourir_archive(archive, extraire_vers=preparation)
        except zipfile.BadZipFile:
            raise FichierCorrompu("Archive illisible après déchiffrement.") from None
        zip_chemin.unlink()

        integrite = _integrite(preparation / manifeste["base"])
        if integrite != "ok":
            raise SauvegardeInvalide(f"Base restaurée non intègre : {integrite}")

        if not _dossier_vide_ou_absent(vers):
            raise RestaurationRefusee(f"Le dossier {vers} n'est plus vide.")
        if vers.exists():
            vers.rmdir()  # vide : échoue de lui-même si quelque chose y est apparu
        os.replace(preparation, vers)
        preparation = None
    finally:
        shutil.rmtree(dossier_clair, ignore_errors=True)
        if preparation is not None:
            shutil.rmtree(preparation, ignore_errors=True)

    documents = [f for f in manifeste["fichiers"] if f["chemin"] != manifeste["base"]]
    return RapportRestauration(
        dossier=vers,
        base=vers / manifeste["base"],
        date_sauvegarde=str(manifeste.get("date", "")),
        nombre_documents=len(documents),
        taille_totale=sum(f["taille"] for f in manifeste["fichiers"]),
        integrite_base=integrite,
    )


# --- Calendrier et état local ----------------------------------------------


def sauvegarde_due(derniere: datetime | None, maintenant: datetime) -> bool:
    """Vrai si aucune sauvegarde réussie depuis le début du jour civil de `maintenant`.

    Les dates conscientes de leur fuseau sont ramenées au fuseau de `maintenant`.
    # DÉCISION PROVISOIRE : une dernière sauvegarde datée d'un autre jour, même dans
    # le futur (horloge reculée), rend la sauvegarde due : mieux vaut une de trop.
    """
    if derniere is None:
        return True
    if derniere.tzinfo is not None and maintenant.tzinfo is not None:
        derniere = derniere.astimezone(maintenant.tzinfo)
    return derniere.date() != maintenant.date()


@dataclass(frozen=True)
class EtatSauvegarde:
    derniere_reussie: datetime | None = None
    destination: Path | None = None
    dernier_fichier: str | None = None


def lire_etat(dossier_donnees: Path) -> EtatSauvegarde:
    chemin = Path(dossier_donnees) / NOM_ETAT
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return EtatSauvegarde()
    except (ValueError, OSError):
        journal.warning("État de sauvegarde illisible : ignoré.")
        return EtatSauvegarde()
    if not isinstance(brut, dict):
        return EtatSauvegarde()
    derniere = brut.get("derniere_reussie")
    destination = brut.get("destination")
    try:
        derniere = datetime.fromisoformat(derniere) if isinstance(derniere, str) else None
    except ValueError:
        derniere = None
    return EtatSauvegarde(
        derniere_reussie=derniere,
        destination=Path(destination) if isinstance(destination, str) and destination else None,
        dernier_fichier=brut.get("dernier_fichier") if isinstance(brut.get("dernier_fichier"), str) else None,
    )


def ecrire_etat(dossier_donnees: Path, etat: EtatSauvegarde) -> None:
    dossier = Path(dossier_donnees)
    dossier.mkdir(parents=True, exist_ok=True)
    contenu = json.dumps(
        {
            "derniere_reussie": etat.derniere_reussie.isoformat(timespec="seconds")
            if etat.derniere_reussie
            else None,
            "destination": str(etat.destination) if etat.destination else None,
            "dernier_fichier": etat.dernier_fichier,
        },
        ensure_ascii=False,
        indent=1,
    )
    fd, temporaire = tempfile.mkstemp(dir=dossier, prefix=f".{NOM_ETAT}.", suffix=".partiel")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sortie:
            sortie.write(contenu)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, dossier / NOM_ETAT)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise
