"""Prépare le paquet d'installation de Gestion orthophonique pour la Surface.

À lancer sur le poste de développement, depuis la racine du dépôt :

    .venv\\Scripts\\python.exe deploiement\\preparer_paquet.py [--avec-roues] [--dry-run]

Produit sorties/paquet-installation/OrthoGestion-AAAAMMJJ/ :

    Installer.cmd, Mettre-a-jour.cmd, Desinstaller.cmd   les fichiers à double-cliquer
    LISEZ-MOI.txt, MODE-D-EMPLOI.txt, VERSION.txt
    application/   le code strictement nécessaire (apps, config, connecteurs, regles,
                   templates, static, manage.py, requirements.txt, scripts d'installation)
    roues/         avec --avec-roues seulement : les bibliothèques Python pour Windows
                   64 bits, téléchargées à l'avance pour installer la Surface sans Internet

Jamais embarqués : .git, .venv, tests, sorties, docs/archives, .claude, bases SQLite,
documents Word ou tableurs fournis par l'utilisateur, ni rien qui ressemble à des données
ou à un secret (liste de motifs ci-dessous). Ce qui est écarté est affiché.

Le seul accès réseau est `pip download` vers le dépôt public de paquets Python, et
seulement avec --avec-roues.
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

RACINE_DEPOT = Path(__file__).resolve().parent.parent

# Ce qui part dans application/.
DOSSIERS_APPLICATION = ("apps", "config", "connecteurs", "regles", "templates", "static")
FICHIERS_APPLICATION = ("manage.py", "requirements.txt")
SCRIPTS_DEPLOIEMENT = (
    "commun.ps1", "installer.ps1", "mettre-a-jour.ps1", "desinstaller.ps1",
    "aide_installation.py", "Installer.cmd", "Mettre-a-jour.cmd", "Desinstaller.cmd",
)
# Copiés aussi à la racine du paquet : ce sont eux que l'on double-clique.
CMD_A_LA_RACINE = ("Installer.cmd", "Mettre-a-jour.cmd", "Desinstaller.cmd")

# Versions de Python visées par les roues (la Surface peut avoir l'une ou l'autre).
VERSIONS_PYTHON = ("3.12", "3.13", "3.14")

# --- Ce qui ne doit jamais partir ---------------------------------------------------

DOSSIERS_INTERDITS = {
    ".git": "historique git",
    ".venv": "environnement Python du poste de développement",
    "venv": "environnement Python",
    "env": "environnement Python",
    "__pycache__": None,  # fichiers compilés : ignorés sans bruit
    "tests": "tests",
    "test": "tests",
    "sorties": "sorties de vérification",
    "archives": "archives",
    ".claude": "réglages de Claude",
    ".idea": "réglages d'éditeur",
    ".vscode": "réglages d'éditeur",
    ".pytest_cache": "cache de tests",
    ".mypy_cache": "cache",
    ".ruff_cache": "cache",
    "node_modules": "modules JavaScript",
    "modeles-fournis": "modèles fournis par l'utilisateur",
    "secrets": "clés et secrets (modèle payant de l'assistant, D108)",
}

# (motifs sur le nom du fichier en minuscules, raison affichée)
MOTIFS_INTERDITS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("*.sqlite3", "*.sqlite3-*", "*.sqlite", "*.db", "*.db-*", "*-wal", "*-shm", "*-journal"),
     "base de données"),
    (("*.orthosav",), "sauvegarde chiffrée"),
    (("*.docx", "*.doc", "*.odt", "*.rtf"),
     "document fourni par l'utilisateur (peut porter des coordonnées réelles)"),
    (("*.xlsx", "*.xlsm", "*.xls", "*.ods", "*.csv", "*.ofx", "*.qif", "*.gdoc", "*.gsheet"),
     "tableur ou export de données"),
    (("*.pdf", "*.eml", "*.msg", "*.zip", "*.7z", "*.rar"), "document ou archive"),
    ((".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.crt", "*.cer", "*.kdbx",
      "id_rsa*", "id_ed25519*", ".netrc", ".pypirc", "cle_session.txt", "*secret*",
      "*password*", "*credential*", "*token*"), "secret ou clé"),
    (("sauvegarde_etat.json",), "état de sauvegarde du poste"),
    (("*.log", "*.bak", "*.tmp", "*.partiel", "*.swp", "*~", "*.pyc", "*.pyo", "thumbs.db",
      "desktop.ini", ".ds_store"), "fichier temporaire, journal ou fichier compilé"),
)
IMAGES = ("*.png", "*.jpg", "*.jpeg", "*.gif", "*.webp", "*.heic", "*.tif", "*.tiff", "*.bmp")
MARQUEURS_SECRETS = (b"PRIVATE KEY-----",)
TAILLE_MAX_LECTURE = 5 * 1024 * 1024
BOM = b"\xef\xbb\xbf"


def motif_interdit(relatif: PurePosixPath, chemin: Path) -> str | None:
    """Raison d'écarter ce fichier, ou None s'il peut partir."""
    nom = relatif.name.lower()
    for motifs, raison in MOTIFS_INTERDITS:
        if any(fnmatch.fnmatchcase(nom, m) for m in motifs):
            return raison
    if any(fnmatch.fnmatchcase(nom, m) for m in IMAGES) and relatif.parts[0] != "static":
        return "image hors du dossier static (photo d'ordonnance ?)"
    try:
        if chemin.stat().st_size <= TAILLE_MAX_LECTURE:
            contenu = chemin.read_bytes()
            if any(m in contenu for m in MARQUEURS_SECRETS):
                return "contient une clé privée"
    except OSError as erreur:
        return f"illisible ({erreur.strerror})"
    return None


@dataclass
class Inventaire:
    retenus: list[PurePosixPath] = field(default_factory=list)
    ecartes: list[tuple[str, str]] = field(default_factory=list)
    caches_ignores: int = 0


def inventorier(source: Path) -> Inventaire:
    """Liste ce qui part dans application/ (chemins relatifs à la source)."""
    inv = Inventaire()
    for nom in DOSSIERS_APPLICATION:
        if not (source / nom).is_dir():
            raise SystemExit(f"Dossier attendu introuvable dans la source : {nom}")
    for nom in FICHIERS_APPLICATION:
        if not (source / nom).is_file():
            raise SystemExit(f"Fichier attendu introuvable dans la source : {nom}")

    def examiner(relatif: PurePosixPath) -> None:
        raison = motif_interdit(relatif, source / Path(*relatif.parts))
        if raison:
            inv.ecartes.append((relatif.as_posix(), raison))
        else:
            inv.retenus.append(relatif)

    for nom in DOSSIERS_APPLICATION:
        for racine, dossiers, fichiers in os.walk(source / nom):
            racine_rel = PurePosixPath(Path(racine).relative_to(source).as_posix())
            gardes = []
            for d in sorted(dossiers):
                if d.lower() in DOSSIERS_INTERDITS:
                    raison = DOSSIERS_INTERDITS[d.lower()]
                    if raison is None:
                        inv.caches_ignores += 1
                    else:
                        inv.ecartes.append(((racine_rel / d).as_posix() + "/", f"dossier : {raison}"))
                elif Path(racine, d).is_symlink():
                    inv.ecartes.append(((racine_rel / d).as_posix() + "/", "lien symbolique"))
                else:
                    gardes.append(d)
            dossiers[:] = gardes
            for f in sorted(fichiers):
                if Path(racine, f).is_symlink():
                    inv.ecartes.append(((racine_rel / f).as_posix(), "lien symbolique"))
                    continue
                examiner(racine_rel / f)
    for nom in FICHIERS_APPLICATION:
        examiner(PurePosixPath(nom))
    for nom in SCRIPTS_DEPLOIEMENT:
        chemin = source / "deploiement" / nom
        if not chemin.is_file():
            raise SystemExit(f"Script d'installation introuvable : deploiement/{nom}")
        examiner(PurePosixPath("deploiement") / nom)
    return inv


# --- Construction ---------------------------------------------------------------------

def _git(source: Path, *args: str) -> str | None:
    try:
        sortie = subprocess.run(["git", "-C", str(source), *args], capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return sortie.stdout.strip() if sortie.returncode == 0 else None


def infos_git(source: Path) -> tuple[str | None, bool]:
    """(identifiant du commit, modifications locales non enregistrées dans les fichiers
    embarqués)."""
    commit = _git(source, "rev-parse", "HEAD")
    if commit is None:
        return None, False
    etat = _git(source, "status", "--porcelain", "--", *DOSSIERS_APPLICATION,
                *FICHIERS_APPLICATION, "deploiement")
    return commit, bool(etat)


def nom_libre(sortie: Path, base: str) -> str:
    nom, rang = base, 2
    while (sortie / nom).exists():
        nom = f"{base}-{rang}"
        rang += 1
    return nom


def _copier(source: Path, cible: Path) -> None:
    cible.parent.mkdir(parents=True, exist_ok=True)
    if cible.suffix.lower() == ".cmd":
        # cmd.exe lit mal les fins de ligne Unix : toujours CRLF (git les range en LF).
        texte = source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        cible.write_bytes(texte)
    elif cible.suffix.lower() == ".ps1":
        # PowerShell 5.1 lit les accents de travers sans la marque BOM.
        octets = source.read_bytes()
        cible.write_bytes(octets if octets.startswith(BOM) else BOM + octets)
    else:
        shutil.copy2(source, cible)


def _texte_windows(chemin: Path, lignes: list[str]) -> None:
    chemin.write_bytes(BOM + ("\r\n".join(lignes) + "\r\n").encode("utf-8"))


def telecharger_roues(exigences: Path, dossier: Path, versions: tuple[str, ...]) -> None:
    """`pip download` des roues Windows 64 bits pour chaque version de Python visée.
    Seul accès réseau de ce script, à la demande explicite (--avec-roues)."""
    dossier.mkdir(parents=True, exist_ok=True)
    for version in versions:
        print(f"  Téléchargement des roues pour Python {version} (Windows 64 bits)...")
        commande = [sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
                    "--no-input", "--only-binary=:all:", "--platform", "win_amd64",
                    "--implementation", "cp", "--python-version", version,
                    "-r", str(exigences), "--dest", str(dossier)]
        resultat = subprocess.run(commande, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
        if resultat.returncode != 0:
            print(resultat.stdout[-3000:], resultat.stderr[-3000:], sep="\n")
            raise SystemExit(f"Le téléchargement des roues pour Python {version} a échoué "
                             "(connexion Internet ?). Rien n'a été produit.")


@dataclass
class Rapport:
    dossier: Path | None
    nom: str
    version: str
    inventaire: Inventaire
    nb_roues: int = 0
    taille: int = 0


def lisez_moi(version: str, avec_roues: bool) -> list[str]:
    return [
        f"Gestion orthophonique - paquet d'installation (version {version})",
        "1. Copiez tout ce dossier sur la Surface (par Google Drive ou par une clé USB).",
        "2. Il faut Python 3.12 ou plus (python.org) et Google Chrome sur la Surface.",
        "3. Première installation : double-cliquez sur Installer.cmd et suivez l'écran.",
        "4. Mise à jour d'un logiciel déjà installé : double-cliquez sur Mettre-a-jour.cmd.",
        "5. Pour retirer le logiciel : Desinstaller.cmd (vos données sont toujours gardées).",
        "6. Vos données restent dans %LOCALAPPDATA%\\OrthoGestion, jamais dans ce dossier.",
        ("7. Ce paquet contient les bibliothèques : pas besoin d'Internet pour installer."
         if avec_roues else
         "7. Ce paquet ne contient pas les bibliothèques : la Surface doit avoir Internet."),
        "8. Si Windows affiche un avertissement bleu : « Informations complémentaires », « Exécuter quand même ».",
        "9. Mode d'emploi complet : MODE-D-EMPLOI.txt. En cas de souci : envoyez le journal indiqué à l'écran.",
    ]


def construire(source: Path, sortie: Path, *, avec_roues: bool = False, dry_run: bool = False,
               versions_python: tuple[str, ...] = VERSIONS_PYTHON,
               maintenant: datetime | None = None, telecharger=telecharger_roues) -> Rapport:
    source = Path(source).resolve()
    sortie = Path(sortie)
    maintenant = maintenant or datetime.now()
    inv = inventorier(source)
    commit, modifie = infos_git(source)
    version = f"{maintenant:%Y%m%d}-{commit[:7] if commit else 'sans-git'}" + ("-modifie" if modifie else "")
    nom = nom_libre(sortie, f"OrthoGestion-{maintenant:%Y%m%d}")
    rapport = Rapport(dossier=None if dry_run else sortie / nom, nom=nom, version=version,
                      inventaire=inv)
    if dry_run:
        return rapport

    sortie.mkdir(parents=True, exist_ok=True)
    chantier = Path(tempfile.mkdtemp(prefix=f".{nom}.", suffix=".partiel", dir=sortie))
    try:
        application = chantier / "application"
        for relatif in inv.retenus:
            _copier(source / Path(*relatif.parts), application / Path(*relatif.parts))
        for nom_cmd in CMD_A_LA_RACINE:
            _copier(source / "deploiement" / nom_cmd, chantier / nom_cmd)
        nb_roues = 0
        if avec_roues:
            telecharger(application / "requirements.txt", chantier / "roues", versions_python)
            nb_roues = len(list((chantier / "roues").glob("*.whl")))
        mode_emploi = source / "docs" / "INSTALLATION.md"
        if mode_emploi.is_file():
            texte = mode_emploi.read_text(encoding="utf-8").splitlines()
            _texte_windows(chantier / "MODE-D-EMPLOI.txt", texte)
        _texte_windows(chantier / "LISEZ-MOI.txt", lisez_moi(version, avec_roues))
        _texte_windows(chantier / "VERSION.txt", [
            "Gestion orthophonique - paquet d'installation",
            f"Version : {version}",
            f"Préparé le : {maintenant:%d/%m/%Y à %H:%M}",
            f"Commit git : {commit or 'inconnu'}"
            + (" (avec des modifications non enregistrées dans git)" if modifie else ""),
            f"Fichiers de l'application : {len(inv.retenus)}",
            "Bibliothèques incluses : " + (
                f"oui, {nb_roues} fichiers pour Python {', '.join(versions_python)} (Windows 64 bits)"
                if avec_roues else "non (l'installateur les téléchargera)"),
        ])
        os.replace(chantier, sortie / nom)
    except BaseException:
        shutil.rmtree(chantier, ignore_errors=True)
        raise
    rapport.nb_roues = nb_roues
    rapport.taille = sum(f.stat().st_size for f in (sortie / nom).rglob("*") if f.is_file())
    return rapport


def _taille_lisible(octets: int) -> str:
    return f"{octets / (1024 * 1024):.1f} Mo"


def main(argv=None) -> int:
    parseur = argparse.ArgumentParser(
        description="Prépare le paquet d'installation de Gestion orthophonique pour la Surface.")
    parseur.add_argument("--avec-roues", action="store_true",
                         help="Télécharge à l'avance les bibliothèques (Internet requis ici, "
                              "plus sur la Surface).")
    parseur.add_argument("--dry-run", action="store_true",
                         help="Dit ce qui serait embarqué ou écarté, sans rien écrire.")
    parseur.add_argument("--sortie", default=str(RACINE_DEPOT / "sorties" / "paquet-installation"),
                         help="Dossier où créer le paquet (défaut : sorties/paquet-installation).")
    parseur.add_argument("--source", default=str(RACINE_DEPOT),
                         help="Racine du code à empaqueter (défaut : ce dépôt).")
    parseur.add_argument("--versions-python", default=",".join(VERSIONS_PYTHON),
                         help="Versions de Python visées par les roues (défaut : %(default)s).")
    args = parseur.parse_args(argv)
    versions = tuple(v.strip() for v in args.versions_python.split(",") if v.strip())

    rapport = construire(Path(args.source), Path(args.sortie), avec_roues=args.avec_roues,
                         dry_run=args.dry_run, versions_python=versions)
    inv = rapport.inventaire
    if args.dry_run:
        print("Simulation (--dry-run) : rien n'a été écrit.")
    print(f"Paquet : {rapport.nom} (version {rapport.version})")
    print(f"Fichiers de l'application retenus : {len(inv.retenus)}")
    if inv.ecartes:
        print(f"Écartés ({len(inv.ecartes)}) :")
        for chemin, raison in inv.ecartes:
            print(f"  - {chemin} : {raison}")
    if inv.caches_ignores:
        print(f"Dossiers __pycache__ ignorés : {inv.caches_ignores}")
    if args.dry_run:
        print("Roues : " + ("seraient téléchargées" if args.avec_roues else
                            "non (l'installateur les téléchargera sur la Surface)"))
        return 0
    print(f"Roues : {rapport.nb_roues if args.avec_roues else 'aucune (sans --avec-roues)'}")
    print(f"Taille du paquet : {_taille_lisible(rapport.taille)}")
    print(f"Paquet prêt : {rapport.dossier}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
