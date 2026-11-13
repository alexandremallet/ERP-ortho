"""Fabrique, SANS RÉSEAU, des roues (fichiers .whl) à partir des bibliothèques déjà
installées dans l'environnement qui exécute les tests.

Sert à l'essai réel de l'installateur : on lui donne un dossier « roues » comme celui
que produit `preparer_paquet.py --avec-roues`, sans rien télécharger. Chaque roue est
reconstituée depuis le RECORD de la distribution installée (fichiers du site-packages et
dossier .dist-info) ; le RECORD est recalculé, les scripts d'entrée seront régénérés
par pip depuis entry_points.txt.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import re
import zipfile
from importlib import metadata
from pathlib import Path

IGNORES_DIST_INFO = {"RECORD", "INSTALLER", "REQUESTED", "direct_url.json"}


def noms_epingles(exigences: Path) -> list[tuple[str, str]]:
    noms = []
    for ligne in exigences.read_text(encoding="utf-8").splitlines():
        ligne = ligne.split("#", 1)[0].strip()
        if not ligne or ligne.startswith("-"):
            continue
        nom, _, version = ligne.partition("==")
        noms.append((nom.strip(), version.strip()))
    return noms


def _etiquette(dist: metadata.Distribution) -> str:
    etiquettes = [l.split(":", 1)[1].strip() for l in (dist.read_text("WHEEL") or "").splitlines()
                  if l.startswith("Tag:")]
    if not etiquettes:
        raise RuntimeError(f"{dist.metadata['Name']} : fichier WHEEL sans étiquette")
    parties = [e.split("-") for e in etiquettes]
    regroupe = []
    for rang in range(3):
        valeurs = []
        for p in parties:
            if p[rang] not in valeurs:
                valeurs.append(p[rang])
        regroupe.append(".".join(valeurs))
    return "-".join(regroupe)


def _empreinte(octets: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(octets).digest()).rstrip(b"=").decode()


def fabriquer_roue(nom: str, version_attendue: str, dossier: Path) -> Path:
    dist = metadata.distribution(nom)
    if dist.version != version_attendue:
        raise RuntimeError(f"{nom} : {dist.version} installé, {version_attendue} attendu")
    fichiers = dist.files
    if not fichiers:
        raise RuntimeError(f"{nom} : RECORD absent, roue impossible à reconstituer")
    nom_fichier = re.sub(r"[-_.]+", "_", dist.metadata["Name"])
    roue = dossier / f"{nom_fichier}-{dist.version}-{_etiquette(dist)}.whl"
    dist_info = None
    lignes_record = []
    with zipfile.ZipFile(roue, "w", compression=zipfile.ZIP_STORED) as archive:
        for fichier in fichiers:
            parties = fichier.parts
            if parties[0] == ".." or "__pycache__" in parties or fichier.suffix in (".pyc", ".pyo"):
                continue
            if parties[0].endswith(".dist-info"):
                dist_info = parties[0]
                if fichier.name in IGNORES_DIST_INFO:
                    continue
            chemin = Path(dist.locate_file(fichier))
            if not chemin.is_file():
                continue
            octets = chemin.read_bytes()
            nom_archive = "/".join(parties)
            archive.writestr(nom_archive, octets)
            lignes_record.append((nom_archive, _empreinte(octets), str(len(octets))))
        if dist_info is None:
            raise RuntimeError(f"{nom} : dossier .dist-info introuvable")
        tampon = io.StringIO()
        ecrivain = csv.writer(tampon, lineterminator="\n")
        ecrivain.writerows(lignes_record)
        ecrivain.writerow((f"{dist_info}/RECORD", "", ""))
        archive.writestr(f"{dist_info}/RECORD", tampon.getvalue())
    return roue


def fabriquer_roues(exigences: Path, dossier: Path) -> list[Path]:
    dossier.mkdir(parents=True, exist_ok=True)
    return [fabriquer_roue(nom, version, dossier) for nom, version in noms_epingles(exigences)]
