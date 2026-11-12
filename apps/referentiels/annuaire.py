"""Annuaire Santé interrogé EN LOCAL (brief §9, ligne « Annuaire Santé » ; §6.3 « Envoi » ;
§6.11 « Tâche d'appel » et « Médecins à appeler »).

Retrouver le RPPS, les sites d'exercice (téléphone, adresse) et les adresses MSSanté d'un
médecin à partir des fichiers publics de l'Agence du numérique en santé, téléchargés puis
interrogés sur le poste : aucune requête ne sort, aucune donnée de patient n'intervient.

Stockage : un fichier SQLite séparé, ``DATA_DIR/annuaire/annuaire.sqlite3`` (bibliothèque
standard ``sqlite3``), hors de la base de l'application et hors des sauvegardes (la
sauvegarde ne prend que ``ortho.sqlite3`` et ``documents/``) : ce sont des données
publiques, retéléchargeables.

- ``importer`` lit les fichiers EN FLUX (ligne à ligne, insertion par lots), construit
  l'annuaire dans un fichier temporaire puis le substitue atomiquement à l'ancien : un
  import raté laisse l'annuaire en place intact.
- ``rechercher`` : par RPPS exact, sinon par nom (+ prénom, + code postal ou département),
  sans accent ni casse.
- ``proposer`` : PROPOSITION pour une fiche médecin. Rien n'est jamais écrit d'office :
  seul ``reprendre`` (clic « Reprendre sur la fiche ») écrit un champ VIDE de la fiche,
  avec la valeur relue dans l'annuaire, tracé au journal sans la valeur.
"""
from __future__ import annotations

import csv
import functools
import hashlib
import io
import itertools
import logging
import os
import sqlite3
import tempfile
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.socle import horloge
from apps.socle.journal import tracer

from .normalisation import chiffres, cle

logger = logging.getLogger("ortho.annuaire")

VERSION_SCHEMA = "1"
NOM_FICHIER = "annuaire.sqlite3"
SEPARATEUR = "|"
TAILLE_LOT = 5000
TAILLE_TAMPON = 1 << 20
LIMITE_PROPOSITION = 10
DOMAINE_APICRYPT_INTEROP = "@interop-mssante.apicrypt.org"
PROFESSIONS_PAR_DEFAUT = ("10",)  # 10 = médecin

# Colonnes lues par leur NOM (jamais par leur rang). Une colonne indispensable absente
# arrête l'import ; une colonne facultative absente est signalée et laissée vide.
# DÉCISION PROVISOIRE : indispensables = de quoi identifier et rattacher un médecin.
PERSONNES_INDISPENSABLES = {
    "rpps": "Identifiant PP",
    "nom": "Nom d'exercice",
    "prenom": "Prénom d'exercice",
    "profession": "Code profession",
}
PERSONNES_FACULTATIVES = {
    "civilite": "Libellé civilité d'exercice",
    "libelle_profession": "Libellé profession",
    "savoir_faire": "Libellé savoir-faire",
    "mode_exercice": "Libellé mode exercice",
    "raison_sociale": "Raison sociale site",
    "numero_voie": "Numéro Voie (coord. structure)",
    "type_voie": "Libellé type de voie (coord. structure)",
    "voie": "Libellé Voie (coord. structure)",
    "code_postal": "Code postal (coord. structure)",
    "commune": "Libellé commune (coord. structure)",
    "telephone": "Téléphone (coord. structure)",
    "telephone2": "Téléphone 2 (coord. structure)",
    "email": "Adresse e-mail (coord. structure)",
}
MSSANTE_INDISPENSABLES = {
    "adresse": "Adresse BAL",
    "rpps": "Identifiant PP",
}
MSSANTE_FACULTATIVES = {
    "type_bal": "Type de BAL",
    "nom": "Nom d'exercice",
    "prenom": "Prénom d'exercice",
    "profession": "Code Profession",
    "raison_sociale": "Raison Sociale structure BAL",
    "code_postal": "Code postal structure BAL",
}

_SCHEMA = """
CREATE TABLE medecins (
    id INTEGER PRIMARY KEY,
    rpps TEXT NOT NULL,
    civilite TEXT NOT NULL DEFAULT '',
    nom TEXT NOT NULL DEFAULT '',
    prenom TEXT NOT NULL DEFAULT '',
    cle_nom TEXT NOT NULL DEFAULT '',
    cle_nom_compact TEXT NOT NULL DEFAULT '',
    cle_prenom TEXT NOT NULL DEFAULT '',
    cle_prenom_compact TEXT NOT NULL DEFAULT '',
    profession TEXT NOT NULL DEFAULT '',
    savoir_faire TEXT NOT NULL DEFAULT '',
    mode_exercice TEXT NOT NULL DEFAULT '',
    cle_site TEXT NOT NULL,
    raison_sociale TEXT NOT NULL DEFAULT '',
    numero_voie TEXT NOT NULL DEFAULT '',
    type_voie TEXT NOT NULL DEFAULT '',
    voie TEXT NOT NULL DEFAULT '',
    code_postal TEXT NOT NULL DEFAULT '',
    commune TEXT NOT NULL DEFAULT '',
    telephone TEXT NOT NULL DEFAULT '',
    telephone2 TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    UNIQUE (rpps, cle_site)
);
CREATE TABLE boites_mssante (
    id INTEGER PRIMARY KEY,
    rpps TEXT NOT NULL,
    adresse TEXT NOT NULL,
    type_bal TEXT NOT NULL DEFAULT '',
    raison_sociale TEXT NOT NULL DEFAULT '',
    code_postal TEXT NOT NULL DEFAULT '',
    UNIQUE (rpps, adresse)
);
CREATE TABLE metadonnees (cle TEXT PRIMARY KEY, valeur TEXT NOT NULL);
"""

# Index créés APRÈS le chargement (plus rapide qu'un index tenu à jour ligne à ligne).
_INDEX = """
CREATE INDEX medecins_nom ON medecins (cle_nom_compact, cle_prenom_compact);
CREATE INDEX medecins_code_postal ON medecins (code_postal);
"""

_COLONNES_MEDECINS = (
    "rpps", "civilite", "nom", "prenom", "cle_nom", "cle_nom_compact", "cle_prenom",
    "cle_prenom_compact", "profession", "savoir_faire", "mode_exercice", "cle_site",
    "raison_sociale", "numero_voie", "type_voie", "voie", "code_postal", "commune",
    "telephone", "telephone2", "email",
)
# Une ligne par couple RPPS + site ; un même site vu plusieurs fois (une ligne par
# activité ou par savoir-faire) cumule ses savoir-faire.
_SQL_MEDECIN = (
    f"INSERT INTO medecins ({', '.join(_COLONNES_MEDECINS)}) "
    f"VALUES ({', '.join('?' for _ in _COLONNES_MEDECINS)}) "
    "ON CONFLICT (rpps, cle_site) DO UPDATE SET savoir_faire = CASE "
    "WHEN excluded.savoir_faire = '' "
    "  OR instr(' ; ' || medecins.savoir_faire || ' ; ', ' ; ' || excluded.savoir_faire || ' ; ') > 0 "
    "  THEN medecins.savoir_faire "
    "WHEN medecins.savoir_faire = '' THEN excluded.savoir_faire "
    "ELSE medecins.savoir_faire || ' ; ' || excluded.savoir_faire END"
)
_COLONNES_BOITES = ("rpps", "adresse", "type_bal", "raison_sociale", "code_postal")
_SQL_BOITE = (
    f"INSERT OR IGNORE INTO boites_mssante ({', '.join(_COLONNES_BOITES)}) "
    f"VALUES ({', '.join('?' for _ in _COLONNES_BOITES)})"
)


# =====================================================================================
# Erreurs et objets rendus
# =====================================================================================


class ErreurAnnuaire(Exception):
    """Import ou consultation impossible (message destiné à l'utilisatrice)."""


class FormatAnnuaireInvalide(ErreurAnnuaire, ValueError):
    """Fichier source vide, mal séparé, ou privé d'une colonne indispensable."""


class RepriseImpossible(ErreurAnnuaire, ValueError):
    """La reprise demandée ne s'applique pas (champ déjà rempli, fiche archivée…)."""


@dataclass(frozen=True)
class SiteAnnuaire:
    """Un site d'exercice du médecin (coordonnées de la structure)."""

    cle: str
    raison_sociale: str = ""
    mode_exercice: str = ""
    numero_voie: str = ""
    type_voie: str = ""
    voie: str = ""
    code_postal: str = ""
    commune: str = ""
    telephone: str = ""
    telephone2: str = ""
    email: str = ""

    @property
    def voie_complete(self) -> str:
        return " ".join(p for p in (self.type_voie, self.voie) if p)

    @property
    def ligne_voie(self) -> str:
        return " ".join(p for p in (self.numero_voie, self.voie_complete) if p)

    @property
    def adresse(self) -> str:
        ville = " ".join(p for p in (self.code_postal, self.commune) if p)
        return ", ".join(p for p in (self.ligne_voie, ville) if p)

    @property
    def adresse_complete(self) -> bool:
        return bool(self.voie_complete and self.code_postal and self.commune)

    @property
    def telephones(self) -> tuple[str, ...]:
        return tuple(t for t in (self.telephone, self.telephone2) if t)

    @property
    def libelle(self) -> str:
        return self.raison_sociale or self.adresse or "Site sans nom"


@dataclass(frozen=True)
class BoiteMssante:
    adresse: str
    type_bal: str = ""
    raison_sociale: str = ""
    code_postal: str = ""

    @property
    def apicrypt_interop(self) -> bool:
        """Médecin Apicrypt ouvert à MSSanté (brief §9, FAQ Apicrypt 2018)."""
        return self.adresse.strip().lower().endswith(DOMAINE_APICRYPT_INTEROP)


@dataclass(frozen=True)
class FicheAnnuaire:
    """Un médecin de l'annuaire : ses sites d'exercice et ses boîtes MSSanté."""

    rpps: str
    civilite: str
    nom: str
    prenom: str
    savoir_faire: tuple[str, ...] = ()
    sites: tuple[SiteAnnuaire, ...] = ()
    boites: tuple[BoiteMssante, ...] = ()

    @property
    def apicrypt_interop(self) -> bool:
        return any(b.apicrypt_interop for b in self.boites)

    @property
    def adresses_mssante(self) -> tuple[str, ...]:
        return tuple(b.adresse for b in self.boites)

    @property
    def telephones(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(t for s in self.sites for t in s.telephones))

    @property
    def nom_complet(self) -> str:
        return " ".join(p for p in (self.nom.upper(), self.prenom) if p)

    def site(self, cle_site: str) -> SiteAnnuaire | None:
        return next((s for s in self.sites if s.cle == cle_site), None)


@dataclass
class RapportAnnuaire:
    """Compteurs d'un import (aucune valeur de ligne, seulement des nombres)."""

    dry_run: bool = False
    professions: tuple[str, ...] = PROFESSIONS_PAR_DEFAUT
    lignes_personnes_lues: int = 0
    lignes_gardees: int = 0
    lignes_hors_profession: int = 0
    lignes_personnes_ignorees: int = 0
    medecins: int = 0
    sites: int = 0
    lignes_mssante_lues: int = 0
    boites_gardees: int = 0
    boites: int = 0
    lignes_mssante_hors_champ: int = 0
    lignes_mssante_ignorees: int = 0
    colonnes_absentes: list[str] = field(default_factory=list)
    reprises: list[str] = field(default_factory=list)
    fichiers: list[tuple[str, str, str, int]] = field(default_factory=list)
    duree: float = 0.0

    @property
    def lignes_ignorees(self) -> int:
        return self.lignes_personnes_ignorees + self.lignes_mssante_ignorees

    def en_texte(self) -> str:
        n = _nombre
        titre = ("Annuaire Santé — simulation (--dry-run) : rien n'a été écrit."
                 if self.dry_run else "Annuaire Santé importé.")
        lignes = [titre]
        for role, nom, empreinte, taille in self.fichiers:
            lignes.append(f"  Fichier {role} : {nom} ({n(taille)} octets, sha256 {empreinte[:16]}…)")
        lignes += [
            f"  Professions retenues : {', '.join(self.professions)}",
            f"  Lignes « personnes » lues : {n(self.lignes_personnes_lues)} "
            f"(gardées {n(self.lignes_gardees)}, autres professions {n(self.lignes_hors_profession)}, "
            f"ignorées {n(self.lignes_personnes_ignorees)})",
            f"  Médecins : {n(self.medecins)}"
            + ("" if self.dry_run else f" ; sites d'exercice : {n(self.sites)}"),
            f"  Lignes « MSSanté » lues : {n(self.lignes_mssante_lues)} "
            f"(boîtes gardées {n(self.boites_gardees)}, hors champ {n(self.lignes_mssante_hors_champ)}, "
            f"ignorées {n(self.lignes_mssante_ignorees)})",
        ]
        lignes.append(f"  Boîtes MSSanté dans l'annuaire : {n(self.boites)}")
        for reprise in self.reprises:
            lignes.append(f"  Repris de l'annuaire en place : {reprise}")
        if self.colonnes_absentes:
            lignes.append("  Colonnes facultatives absentes (laissées vides) : "
                          + " ; ".join(self.colonnes_absentes))
        lignes.append(f"  Durée : {self.duree:.1f} s")
        return "\n".join(lignes) + "\n"


@dataclass(frozen=True)
class EtatAnnuaire:
    present: bool
    chemin: Path
    date_import: datetime | None = None
    nb_medecins: int = 0
    nb_sites: int = 0
    nb_boites: int = 0
    fichiers: tuple[tuple[str, str], ...] = ()
    erreur: str = ""

    def en_texte(self) -> str:
        if not self.present:
            cause = f" ({self.erreur})" if self.erreur else ""
            return (f"Annuaire Santé non importé{cause} : voir "
                    "« manage.py importer_annuaire --help ».")
        date = self.date_import.strftime("%d/%m/%Y") if self.date_import else "?"
        return (f"Annuaire Santé importé le {date} : {_nombre(self.nb_medecins)} médecins, "
                f"{_nombre(self.nb_boites)} boîtes MSSanté.")


def _nombre(n: int) -> str:
    return f"{n:,}".replace(",", " ")


# =====================================================================================
# Emplacement et connexions
# =====================================================================================


def dossier() -> Path:
    return Path(settings.DATA_DIR) / "annuaire"


def chemin() -> Path:
    return dossier() / NOM_FICHIER


def _uri(p: Path, *, lecture_seule: bool = False) -> str:
    uri = Path(p).resolve().as_uri()
    return uri + "?mode=ro" if lecture_seule else uri


def _ouvrir_lecture(p: Path | None = None) -> sqlite3.Connection | None:
    """Connexion en lecture seule, ou None si l'annuaire est absent ou illisible."""
    p = p or chemin()
    if not p.is_file():
        return None
    cnx = None
    try:
        cnx = sqlite3.connect(_uri(p, lecture_seule=True), uri=True)
        cnx.execute("SELECT 1 FROM metadonnees LIMIT 1").fetchall()
    except sqlite3.Error as erreur:
        logger.warning("annuaire illisible erreur=%s", type(erreur).__name__)
        if cnx is not None:
            cnx.close()
        return None
    return cnx


def _metadonnees(cnx: sqlite3.Connection, schema: str = "main") -> dict[str, str]:
    return dict(cnx.execute(f"SELECT cle, valeur FROM {schema}.metadonnees"))


def etat() -> EtatAnnuaire:
    """Présent ou non, date d'import et effectifs (lus dans les métadonnées)."""
    p = chemin()
    if not p.is_file():
        return EtatAnnuaire(present=False, chemin=p)
    cnx = _ouvrir_lecture(p)
    if cnx is None:
        return EtatAnnuaire(present=False, chemin=p, erreur="fichier illisible, à réimporter")
    with closing(cnx):
        meta = _metadonnees(cnx)
    if meta.get("version_schema") != VERSION_SCHEMA:
        return EtatAnnuaire(present=False, chemin=p, erreur="version à réimporter")
    try:
        date_import = datetime.fromisoformat(meta["date_import"])
    except (KeyError, ValueError):
        date_import = None
    fichiers = tuple(
        (meta[f"fichier_{role}_nom"], meta.get(f"fichier_{role}_empreinte", ""))
        for role in ("personnes", "mssante") if f"fichier_{role}_nom" in meta
    )
    return EtatAnnuaire(
        present=True, chemin=p, date_import=date_import,
        nb_medecins=int(meta.get("nb_medecins", 0)), nb_sites=int(meta.get("nb_sites", 0)),
        nb_boites=int(meta.get("nb_boites", 0)), fichiers=fichiers,
    )


def disponible() -> bool:
    return etat().present


# =====================================================================================
# Lecture en flux des fichiers sources
# =====================================================================================


class _LecteurEmpreinte(io.RawIOBase):
    """Lecture binaire qui calcule l'empreinte SHA-256 au passage (un seul parcours)."""

    def __init__(self, p: Path):
        super().__init__()
        self._fichier = open(p, "rb", buffering=0)
        self.empreinte = hashlib.sha256()
        self.octets_lus = 0

    def readable(self) -> bool:
        return True

    def readinto(self, tampon) -> int:
        n = self._fichier.readinto(tampon)
        if n:
            self.empreinte.update(memoryview(tampon)[:n])
            self.octets_lus += n
        return n

    def close(self) -> None:
        try:
            self._fichier.close()
        finally:
            super().close()


class _Source:
    """Fichier « | » UTF-8 lu ligne à ligne : jamais chargé en entier en mémoire."""

    def __init__(self, p: Path):
        self.chemin = Path(p)
        self.brut = _LecteurEmpreinte(self.chemin)
        self.texte = io.TextIOWrapper(io.BufferedReader(self.brut, buffer_size=TAILLE_TAMPON),
                                      encoding="utf-8-sig", errors="replace", newline="")
        self.lignes = csv.reader(self.texte, delimiter=SEPARATEUR, quoting=csv.QUOTE_NONE)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.texte.close()

    def fiche(self, role: str) -> tuple[str, str, str, int]:
        return (role, self.chemin.name, self.brut.empreinte.hexdigest(), self.brut.octets_lus)


def _index_entete(entete: list[str] | None, p: Path, indispensables: Mapping[str, str],
                  facultatives: Mapping[str, str], rapport: RapportAnnuaire) -> dict[str, int | None]:
    if not entete:
        raise FormatAnnuaireInvalide(f"Fichier « {p.name} » vide : aucune ligne d'en-tête.")
    noms = [n.strip() for n in entete]
    if len(noms) < 2:
        raise FormatAnnuaireInvalide(
            f"Fichier « {p.name} » : une seule colonne lue ; le séparateur attendu est « | ».")
    positions: dict[str, int] = {}
    for i, nom in enumerate(noms):
        positions.setdefault(nom, i)
    manquantes = [nom for nom in indispensables.values() if nom not in positions]
    if manquantes:
        raise FormatAnnuaireInvalide(
            f"Fichier « {p.name} » : colonne indispensable absente : "
            + ", ".join(f"« {m} »" for m in manquantes) + ". Rien n'a été importé.")
    index: dict[str, int | None] = {cle_: positions[nom] for cle_, nom in indispensables.items()}
    for cle_, nom in facultatives.items():
        index[cle_] = positions.get(nom)
        if nom not in positions:
            rapport.colonnes_absentes.append(f"{p.name} : {nom}")
    return index


def _normaliser_rpps(valeur: str) -> str:
    """RPPS à 11 chiffres ; l'identification nationale « 8 » + RPPS est ramenée au RPPS."""
    v = (valeur or "").strip()
    if len(v) == 12 and v.startswith("8") and v.isdigit():
        v = v[1:]
    return v if len(v) == 11 and v.isdigit() else ""


@functools.lru_cache(maxsize=8192)
def _cles(texte: str) -> tuple[str, str]:
    c = cle(texte)
    return c, c.replace(" ", "")


def _cle_site(*morceaux: str) -> str:
    return hashlib.blake2b("\x1f".join(morceaux).encode("utf-8"), digest_size=8).hexdigest()


def _lire_personnes(p: Path, professions: frozenset[str], rapport: RapportAnnuaire,
                    rpps_gardes: set[str]) -> Iterator[tuple]:
    """Lignes à insérer dans ``medecins``, produites une à une."""
    with _Source(p) as source:
        index = _index_entete(next(source.lignes, None), p, PERSONNES_INDISPENSABLES,
                              PERSONNES_FACULTATIVES, rapport)
        largeur = max(index[c] for c in PERSONNES_INDISPENSABLES) + 1
        i_rpps, i_prof = index["rpps"], index["profession"]
        facultatives = [(c, index[c]) for c in PERSONNES_FACULTATIVES]
        for ligne in source.lignes:
            rapport.lignes_personnes_lues += 1
            if len(ligne) < largeur:
                rapport.lignes_personnes_ignorees += 1
                continue
            if ligne[i_prof].strip() not in professions:
                rapport.lignes_hors_profession += 1
                continue
            rpps = _normaliser_rpps(ligne[i_rpps])
            if not rpps:
                rapport.lignes_personnes_ignorees += 1
                continue
            v = {c: (ligne[i].strip() if i is not None and i < len(ligne) else "")
                 for c, i in facultatives}
            nom = ligne[index["nom"]].strip()
            prenom = ligne[index["prenom"]].strip()
            cle_nom, cle_nom_compact = _cles(nom)
            cle_prenom, cle_prenom_compact = _cles(prenom)
            cle_site = _cle_site(v["raison_sociale"], v["numero_voie"], v["type_voie"], v["voie"],
                                 v["code_postal"], v["commune"])
            rapport.lignes_gardees += 1
            rpps_gardes.add(rpps)
            yield (
                rpps, v["civilite"], nom, prenom, cle_nom, cle_nom_compact, cle_prenom,
                cle_prenom_compact, ligne[i_prof].strip(), v["savoir_faire"], v["mode_exercice"],
                cle_site, v["raison_sociale"], v["numero_voie"], v["type_voie"], v["voie"],
                v["code_postal"], v["commune"], v["telephone"], v["telephone2"], v["email"],
            )
        rapport.fichiers.append(source.fiche("personnes"))


def _lire_mssante(p: Path, professions: frozenset[str], rapport: RapportAnnuaire,
                  rpps_gardes: set[str]) -> Iterator[tuple]:
    """Boîtes des seuls professionnels retenus, rattachées par RPPS."""
    with _Source(p) as source:
        index = _index_entete(next(source.lignes, None), p, MSSANTE_INDISPENSABLES,
                              MSSANTE_FACULTATIVES, rapport)
        largeur = max(index[c] for c in MSSANTE_INDISPENSABLES) + 1
        facultatives = [(c, index[c]) for c in MSSANTE_FACULTATIVES]
        for ligne in source.lignes:
            rapport.lignes_mssante_lues += 1
            if len(ligne) < largeur:
                rapport.lignes_mssante_ignorees += 1
                continue
            adresse = ligne[index["adresse"]].strip()
            rpps = _normaliser_rpps(ligne[index["rpps"]])
            v = {c: (ligne[i].strip() if i is not None and i < len(ligne) else "")
                 for c, i in facultatives}
            if v["profession"] and v["profession"] not in professions:
                rapport.lignes_mssante_hors_champ += 1
                continue
            if not rpps or rpps not in rpps_gardes:
                rapport.lignes_mssante_hors_champ += 1
                continue
            if "@" not in adresse:
                rapport.lignes_mssante_ignorees += 1
                continue
            rapport.boites_gardees += 1
            yield (rpps, adresse, v["type_bal"], v["raison_sociale"], v["code_postal"])
        rapport.fichiers.append(source.fiche("mssante"))


def _par_lots(lignes: Iterable[tuple], taille: int) -> Iterator[list[tuple]]:
    it = iter(lignes)
    while lot := list(itertools.islice(it, taille)):
        yield lot


def _inserer_lot(cnx: sqlite3.Connection, sql: str, lot: list[tuple]) -> None:
    cnx.executemany(sql, lot)


# =====================================================================================
# Import
# =====================================================================================


def _annuaire_en_place() -> Path | None:
    p = chemin()
    cnx = _ouvrir_lecture(p)
    if cnx is None:
        return None
    with closing(cnx):
        if _metadonnees(cnx).get("version_schema") != VERSION_SCHEMA:
            return None
    return p


def importer(*, personnes: Path | None = None, mssante: Path | None = None,
             professions: Iterable[str] = PROFESSIONS_PAR_DEFAUT,
             dry_run: bool = False) -> RapportAnnuaire:
    """Importe les fichiers de l'Annuaire Santé ; rend le rapport.

    - Lecture en flux, insertion par lots de ``TAILLE_LOT`` lignes ; seules les
      professions demandées sont gardées (médecins par défaut), et les boîtes MSSanté de
      ces seuls professionnels.
    - Construction dans un fichier temporaire du dossier de l'annuaire, puis remplacement
      atomique : un import raté (colonne absente, fichier illisible…) laisse l'annuaire
      en place intact. Un réimport remplace tout.
    - ``dry_run`` : lit et compte, n'écrit rien (aucun fichier créé).

    # DÉCISION PROVISOIRE : un fichier omis (``personnes`` ou ``mssante``) est repris de
    # l'annuaire en place, s'il y en a un ; le fichier fourni, lui, remplace sa partie.
    """
    if personnes is None and mssante is None:
        raise ValueError("Indiquez au moins un fichier : personnes ou mssante.")
    professions = frozenset(str(p).strip() for p in professions if str(p).strip())
    if not professions:
        raise ValueError("Indiquez au moins un code de profession.")
    for p in (personnes, mssante):
        if p is not None and not Path(p).is_file():
            raise ErreurAnnuaire(f"Fichier introuvable : {Path(p).name}")
    ancien = _annuaire_en_place()
    if personnes is None and ancien is None:
        raise ErreurAnnuaire("Aucun annuaire en place : importez d'abord le fichier des "
                             "personnes (--personnes).")
    debut = time.perf_counter()
    rapport = RapportAnnuaire(dry_run=dry_run, professions=tuple(sorted(professions)))
    if dry_run:
        _compter(personnes, mssante, professions, ancien, rapport)
    else:
        _construire(personnes, mssante, professions, ancien, rapport)
    rapport.duree = time.perf_counter() - debut
    logger.info("annuaire import dry_run=%s medecins=%s boites=%s ignorees=%s duree=%.1fs",
                dry_run, rapport.medecins, rapport.boites_gardees, rapport.lignes_ignorees,
                rapport.duree)
    return rapport


def _rpps_de(ancien: Path) -> set[str]:
    cnx = _ouvrir_lecture(ancien)
    with closing(cnx):
        return {r for (r,) in cnx.execute("SELECT DISTINCT rpps FROM medecins")}


def _compter(personnes, mssante, professions, ancien, rapport) -> None:
    rpps_gardes: set[str] = set()
    if personnes is not None:
        for _ in _lire_personnes(Path(personnes), professions, rapport, rpps_gardes):
            pass
    else:
        rpps_gardes = _rpps_de(ancien)
        rapport.reprises.append("médecins")
    rapport.medecins = len(rpps_gardes)
    if mssante is not None:
        for _ in _lire_mssante(Path(mssante), professions, rapport, rpps_gardes):
            pass
        rapport.boites = rapport.boites_gardees
    elif ancien is not None:
        rapport.reprises.append("boîtes MSSanté")
        with closing(_ouvrir_lecture(ancien)) as cnx:
            rapport.boites = sum(1 for (r,) in cnx.execute("SELECT rpps FROM boites_mssante")
                                 if r in rpps_gardes)


def _construire(personnes, mssante, professions, ancien, rapport) -> None:
    final = chemin()
    final.parent.mkdir(parents=True, exist_ok=True)
    fd, nom_temporaire = tempfile.mkstemp(dir=final.parent, prefix=".annuaire-",
                                          suffix=".sqlite3.partiel")
    os.close(fd)
    temporaire = Path(nom_temporaire)
    try:
        cnx = sqlite3.connect(_uri(temporaire), uri=True, isolation_level=None)
        with closing(cnx):
            # Fichier temporaire jeté en cas d'échec : ni journal ni synchronisation.
            cnx.execute("PRAGMA journal_mode=OFF")
            cnx.execute("PRAGMA synchronous=OFF")
            cnx.execute("PRAGMA temp_store=MEMORY")
            cnx.executescript(_SCHEMA)
            if ancien is not None:
                cnx.execute("ATTACH DATABASE ? AS ancien", (_uri(ancien, lecture_seule=True),))
            meta_ancien = _metadonnees(cnx, "ancien") if ancien is not None else {}
            cnx.execute("BEGIN")
            rpps_gardes: set[str] = set()
            if personnes is not None:
                for lot in _par_lots(_lire_personnes(Path(personnes), professions, rapport,
                                                     rpps_gardes), TAILLE_LOT):
                    _inserer_lot(cnx, _SQL_MEDECIN, lot)
            else:
                colonnes = ", ".join(_COLONNES_MEDECINS)
                cnx.execute(f"INSERT INTO main.medecins ({colonnes}) "
                            f"SELECT {colonnes} FROM ancien.medecins")
                rpps_gardes = {r for (r,) in cnx.execute("SELECT DISTINCT rpps FROM main.medecins")}
                rapport.reprises.append("médecins")
            if mssante is not None:
                for lot in _par_lots(_lire_mssante(Path(mssante), professions, rapport,
                                                   rpps_gardes), TAILLE_LOT):
                    _inserer_lot(cnx, _SQL_BOITE, lot)
            elif ancien is not None:
                colonnes = ", ".join(_COLONNES_BOITES)
                cnx.execute(f"INSERT OR IGNORE INTO main.boites_mssante ({colonnes}) "
                            f"SELECT {colonnes} FROM ancien.boites_mssante "
                            "WHERE rpps IN (SELECT rpps FROM main.medecins)")
                rapport.reprises.append("boîtes MSSanté")
            cnx.execute("COMMIT")
            cnx.executescript(_INDEX)
            cnx.execute("BEGIN")
            rapport.medecins = cnx.execute("SELECT COUNT(DISTINCT rpps) FROM medecins").fetchone()[0]
            rapport.sites = cnx.execute("SELECT COUNT(*) FROM medecins").fetchone()[0]
            rapport.boites = nb_boites = cnx.execute("SELECT COUNT(*) FROM boites_mssante").fetchone()[0]
            meta = {
                "version_schema": VERSION_SCHEMA,
                "date_import": horloge.maintenant().isoformat(),
                "professions": ",".join(rapport.professions),
                "nb_medecins": str(rapport.medecins),
                "nb_sites": str(rapport.sites),
                "nb_boites": str(nb_boites),
                "lignes_personnes_lues": str(rapport.lignes_personnes_lues),
                "lignes_mssante_lues": str(rapport.lignes_mssante_lues),
            }
            for role in ("personnes", "mssante"):
                for suffixe in ("nom", "empreinte", "taille"):
                    cle_meta = f"fichier_{role}_{suffixe}"
                    if cle_meta in meta_ancien:
                        meta[cle_meta] = meta_ancien[cle_meta]
            for role, nom, empreinte, taille in rapport.fichiers:
                meta[f"fichier_{role}_nom"] = nom
                meta[f"fichier_{role}_empreinte"] = empreinte
                meta[f"fichier_{role}_taille"] = str(taille)
            cnx.executemany("INSERT INTO metadonnees (cle, valeur) VALUES (?, ?)", meta.items())
            cnx.execute("COMMIT")
            if ancien is not None:
                cnx.execute("DETACH DATABASE ancien")
        _remplacer(temporaire, final)
    except BaseException:
        temporaire.unlink(missing_ok=True)
        raise


def _remplacer(temporaire: Path, final: Path, essais: int = 5) -> None:
    """Substitution atomique ; sous Windows, une lecture en cours peut retarder de peu."""
    for essai in range(essais):
        try:
            os.replace(temporaire, final)
            return
        except PermissionError:
            if essai == essais - 1:
                raise ErreurAnnuaire("L'annuaire est en cours de lecture : réessayez dans un "
                                     "instant. L'annuaire en place est intact.") from None
            time.sleep(0.2 * (essai + 1))


# =====================================================================================
# Recherche
# =====================================================================================


def _filtre_code_postal(valeur: str) -> str:
    """Code postal (5 chiffres) ou début de code postal (département : 2 ou 3 chiffres)."""
    v = (valeur or "").strip().upper()
    if v in ("2A", "2B"):
        return "20"
    v = chiffres(v)
    return v[:5] if len(v) >= 2 else ""


def rechercher(*, rpps: str = "", nom: str = "", prenom: str = "", code_postal: str = "",
               limite: int = 20) -> list[FicheAnnuaire]:
    """Médecins de l'annuaire local : par RPPS exact, sinon par nom (+ prénom, + code
    postal ou département), sans accent ni casse. Annuaire absent : liste vide.

    Le nom se compare en entier (« Le Gall » = « LEGALL » = « le-gall ») ; le prénom
    aussi, ou comme premier prénom d'un prénom composé (« Jean » trouve « Jean-Noël »).
    """
    limite = max(1, min(int(limite), 500))
    conditions: list[str] = []
    parametres: list[str] = []
    if (rpps or "").strip():
        valeur = _normaliser_rpps(rpps)
        if not valeur:
            return []
        conditions.append("rpps = ?")
        parametres.append(valeur)
    else:
        _, nom_compact = _cles((nom or "").strip())
        if not nom_compact:
            return []
        conditions.append("cle_nom_compact = ?")
        parametres.append(nom_compact)
        cle_prenom, prenom_compact = _cles((prenom or "").strip())
        if prenom_compact:
            conditions.append("(cle_prenom_compact = ? OR cle_prenom LIKE ?)")
            parametres += [prenom_compact, cle_prenom + " %"]
        filtre_cp = _filtre_code_postal(code_postal)
        if filtre_cp:
            conditions.append("code_postal LIKE ?")
            parametres.append(filtre_cp + "%")
    cnx = _ouvrir_lecture()
    if cnx is None:
        return []
    with closing(cnx):
        try:
            trouves = [r for (r,) in cnx.execute(
                f"SELECT rpps FROM medecins WHERE {' AND '.join(conditions)} GROUP BY rpps "
                "ORDER BY MIN(cle_nom), MIN(cle_prenom), rpps LIMIT ?", (*parametres, limite))]
            return _fiches(cnx, trouves)
        except sqlite3.Error as erreur:
            logger.warning("annuaire recherche erreur=%s", type(erreur).__name__)
            return []


def _fiches(cnx: sqlite3.Connection, rpps_trouves: list[str]) -> list[FicheAnnuaire]:
    if not rpps_trouves:
        return []
    marques = ", ".join("?" for _ in rpps_trouves)
    cnx.row_factory = sqlite3.Row
    lignes: dict[str, list[sqlite3.Row]] = {r: [] for r in rpps_trouves}
    for ligne in cnx.execute(f"SELECT * FROM medecins WHERE rpps IN ({marques}) "
                             "ORDER BY id", rpps_trouves):
        lignes[ligne["rpps"]].append(ligne)
    boites: dict[str, list[BoiteMssante]] = {r: [] for r in rpps_trouves}
    for b in cnx.execute(f"SELECT * FROM boites_mssante WHERE rpps IN ({marques}) "
                         "ORDER BY CASE type_bal WHEN 'PER' THEN 0 ELSE 1 END, id", rpps_trouves):
        boites[b["rpps"]].append(BoiteMssante(adresse=b["adresse"], type_bal=b["type_bal"],
                                              raison_sociale=b["raison_sociale"],
                                              code_postal=b["code_postal"]))
    fiches = []
    for rpps in rpps_trouves:
        siennes = lignes[rpps]
        if not siennes:
            continue
        premiere = siennes[0]
        savoir_faire = tuple(dict.fromkeys(
            s for l in siennes for s in l["savoir_faire"].split(" ; ") if s))
        sites = tuple(SiteAnnuaire(
            cle=l["cle_site"], raison_sociale=l["raison_sociale"], mode_exercice=l["mode_exercice"],
            numero_voie=l["numero_voie"], type_voie=l["type_voie"], voie=l["voie"],
            code_postal=l["code_postal"], commune=l["commune"], telephone=l["telephone"],
            telephone2=l["telephone2"], email=l["email"],
        ) for l in siennes)
        fiches.append(FicheAnnuaire(rpps=rpps, civilite=premiere["civilite"], nom=premiere["nom"],
                                    prenom=premiere["prenom"], savoir_faire=savoir_faire,
                                    sites=sites, boites=tuple(boites[rpps])))
    return fiches


# =====================================================================================
# Proposition pour une fiche médecin, et reprise sur clic
# =====================================================================================

ETAT_ABSENT = "absent"          # annuaire non importé
ETAT_INCOMPLET = "incomplet"    # fiche sans nom ni RPPS : rien à chercher
ETAT_AUCUN = "aucun"            # aucun médecin trouvé
ETAT_TROUVE = "trouve"          # un seul médecin : proposition
ETAT_HOMONYMES = "homonymes"    # plusieurs : l'utilisatrice choisit

CHAMP_RPPS = "rpps"
CHAMP_TELEPHONE = "telephone_secretariat"
CHAMP_MSSANTE = "adresse_mssante"
CHAMP_ADRESSE = "adresse_postale"
CHAMPS_ADRESSE_POSTALE = ("adresse_numero", "adresse_rue", "adresse_complement", "code_postal",
                          "ville")


@dataclass(frozen=True)
class Reprise:
    """Une information de l'annuaire absente de la fiche : bouton « Reprendre sur la
    fiche ». ``choix`` identifie la valeur dans la fiche de l'annuaire ; la valeur écrite
    est TOUJOURS relue dans l'annuaire au moment du clic, jamais prise du formulaire."""

    champ: str
    libelle: str
    valeur: str
    choix: str


@dataclass(frozen=True)
class FicheProposee:
    fiche: FicheAnnuaire
    reprises: tuple[Reprise, ...] = ()
    autre_rpps: bool = False


@dataclass(frozen=True)
class PropositionAnnuaire:
    etat: str
    par: str = ""
    candidats: tuple[FicheProposee, ...] = ()
    tronquee: bool = False

    @property
    def fiche(self) -> FicheAnnuaire | None:
        """La fiche proposée : seulement s'il n'y a qu'un médecin trouvé."""
        return self.candidats[0].fiche if self.etat == ETAT_TROUVE else None

    @property
    def trouve(self) -> bool:
        return self.etat == ETAT_TROUVE

    @property
    def homonymes(self) -> bool:
        return self.etat == ETAT_HOMONYMES

    @property
    def absent(self) -> bool:
        return self.etat == ETAT_ABSENT


def _vide(valeur) -> bool:
    return not str(valeur or "").strip()


def reprises_possibles(contact, fiche: FicheAnnuaire) -> tuple[Reprise, ...]:
    """Informations de l'annuaire absentes de la fiche du contact (jamais d'écrasement).

    # DÉCISION PROVISOIRE : le téléphone d'un site va dans « téléphone du secrétariat »
    # (le numéro du cabinet) ; l'adresse postale du site n'est proposée que si la fiche
    # n'a aucun élément d'adresse, et sa raison sociale va en complément d'adresse.
    """
    if contact.est_archive:
        return ()
    if not _vide(contact.rpps) and contact.rpps != fiche.rpps:
        return ()
    reprises: list[Reprise] = []
    if _vide(contact.rpps):
        reprises.append(Reprise(CHAMP_RPPS, "RPPS", fiche.rpps, fiche.rpps))
    if _vide(contact.telephone_secretariat):
        vus: set[str] = set()
        for site in fiche.sites:
            for numero in site.telephones:
                d = chiffres(numero)
                if d and d not in vus:
                    vus.add(d)
                    reprises.append(Reprise(CHAMP_TELEPHONE,
                                            f"Téléphone du site « {site.libelle} » → téléphone du secrétariat",
                                            numero, d))
    if _vide(contact.adresse_mssante):
        for boite in fiche.boites:
            reprises.append(Reprise(CHAMP_MSSANTE, "Adresse MSSanté", boite.adresse,
                                    boite.adresse.strip().lower()))
    if all(_vide(getattr(contact, c)) for c in CHAMPS_ADRESSE_POSTALE):
        for site in fiche.sites:
            if site.adresse_complete:
                libelle = "Adresse postale du site" + (f" « {site.raison_sociale} »"
                                                       if site.raison_sociale else "")
                reprises.append(Reprise(CHAMP_ADRESSE, libelle, site.adresse, site.cle))
    return tuple(reprises)


def _proposee(contact, fiche: FicheAnnuaire) -> FicheProposee:
    autre = not _vide(contact.rpps) and contact.rpps != fiche.rpps
    return FicheProposee(fiche=fiche, reprises=reprises_possibles(contact, fiche),
                         autre_rpps=autre)


def _proposition(contact, fiches: list[FicheAnnuaire], *, par: str, limite: int,
                 un_seul_suffit: bool = True) -> PropositionAnnuaire:
    tronquee = len(fiches) > limite
    fiches = fiches[:limite]
    candidats = tuple(_proposee(contact, f) for f in fiches)
    if not candidats:
        return PropositionAnnuaire(ETAT_AUCUN, par=par)
    if len(candidats) == 1 and un_seul_suffit:
        return PropositionAnnuaire(ETAT_TROUVE, par=par, candidats=candidats)
    return PropositionAnnuaire(ETAT_HOMONYMES, par=par, candidats=candidats, tronquee=tronquee)


def proposer(contact, *, limite: int = LIMITE_PROPOSITION) -> PropositionAnnuaire:
    """Proposition automatique pour une fiche médecin (aucune écriture).

    Par son RPPS s'il est connu ; sinon par nom + prénom, et la fiche n'est proposée que
    s'il n'y a qu'UN résultat ; plusieurs : liste des homonymes, au choix.

    # DÉCISION PROVISOIRE : une fiche sans prénom n'a jamais de proposition automatique :
    # les médecins trouvés par le seul nom sont listés au choix, même s'il n'y en a qu'un.
    """
    if not disponible():
        return PropositionAnnuaire(ETAT_ABSENT)
    if not _vide(contact.rpps):
        return _proposition(contact, rechercher(rpps=contact.rpps, limite=1), par="rpps",
                            limite=1)
    if _vide(contact.nom):
        return PropositionAnnuaire(ETAT_INCOMPLET)
    fiches = rechercher(nom=contact.nom, prenom=contact.prenom, limite=limite + 1)
    return _proposition(contact, fiches, par="nom", limite=limite,
                        un_seul_suffit=not _vide(contact.prenom))


def proposer_recherche(contact, *, rpps: str = "", nom: str = "", prenom: str = "",
                       code_postal: str = "", limite: int = 20) -> PropositionAnnuaire:
    """Recherche saisie à la main depuis la fiche du contact (aucune écriture)."""
    if not disponible():
        return PropositionAnnuaire(ETAT_ABSENT)
    if _vide(rpps) and _vide(nom):
        return PropositionAnnuaire(ETAT_INCOMPLET)
    fiches = rechercher(rpps=rpps, nom=nom, prenom=prenom, code_postal=code_postal,
                        limite=limite + 1)
    return _proposition(contact, fiches, par="recherche", limite=limite)


def _valeurs_a_ecrire(reprise: Reprise, fiche: FicheAnnuaire) -> dict[str, str]:
    if reprise.champ == CHAMP_RPPS:
        return {"rpps": fiche.rpps}
    if reprise.champ == CHAMP_TELEPHONE:
        return {"telephone_secretariat": reprise.valeur}
    if reprise.champ == CHAMP_MSSANTE:
        return {"adresse_mssante": reprise.valeur}
    if reprise.champ == CHAMP_ADRESSE:
        site = fiche.site(reprise.choix)
        return {
            "adresse_numero": site.numero_voie,
            "adresse_rue": site.voie_complete,
            "adresse_complement": site.raison_sociale,
            "code_postal": site.code_postal,
            "ville": site.commune,
        }
    raise RepriseImpossible("Information inconnue.")


def reprendre(contact, *, rpps: str, champ: str, choix: str, utilisateur=None) -> tuple[str, ...]:
    """Clic « Reprendre sur la fiche » : écrit sur la fiche du médecin UNE information de
    l'annuaire absente de la fiche, relue dans l'annuaire à cet instant. Tracé au journal
    (``annuaire_reprise``) avec le nom du champ, jamais la valeur. Rend les champs écrits.

    Une adresse MSSanté reprise ne rend pas le médecin « joignable » : elle ne déclenche
    aucun envoi (# DÉCISION PROVISOIRE : l'envoi MSSanté est une étude du lot 9).
    """
    from .models import Contact, TypeContact

    contact = Contact.objects.get(pk=contact.pk)
    if contact.est_archive:
        raise RepriseImpossible("Contact archivé : désarchivez-le pour le modifier.")
    if contact.type != TypeContact.MEDECIN:
        raise RepriseImpossible("L'Annuaire Santé ne complète que les fiches de médecins.")
    fiches = rechercher(rpps=rpps, limite=1)
    if not fiches:
        raise RepriseImpossible("Médecin introuvable dans l'Annuaire Santé (annuaire "
                                "réimporté entre-temps ?) : rien n'a été repris.")
    fiche = fiches[0]
    if not _vide(contact.rpps) and contact.rpps != fiche.rpps:
        raise RepriseImpossible("La fiche porte un autre RPPS que ce médecin de l'annuaire : "
                                "rien n'a été repris.")
    reprise = next((r for r in reprises_possibles(contact, fiche)
                    if r.champ == champ and r.choix == choix), None)
    if reprise is None:
        raise RepriseImpossible("Information déjà renseignée sur la fiche, ou absente de "
                                "l'annuaire : rien n'a été repris.")
    valeurs: dict[str, str] = {}
    for nom_champ, valeur in _valeurs_a_ecrire(reprise, fiche).items():
        if _vide(valeur):
            continue
        modele = Contact._meta.get_field(nom_champ)
        try:
            valeurs[nom_champ] = modele.clean(valeur.strip(), contact)
        except ValidationError as erreur:
            raise RepriseImpossible(f"Valeur de l'annuaire refusée pour « {modele.verbose_name} » : "
                                    + " ".join(erreur.messages)) from None
    with transaction.atomic():
        for nom_champ, valeur in valeurs.items():
            setattr(contact, nom_champ, valeur)
        contact.save(update_fields=[*valeurs, "modifie_le"])
        tracer("annuaire_reprise", contact, utilisateur=utilisateur, champ=champ,
               champs=sorted(valeurs), source="annuaire_sante")
    logger.info("annuaire_reprise contact=%s champ=%s", contact.pk, champ)
    return tuple(valeurs)
