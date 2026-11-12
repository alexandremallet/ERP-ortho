"""Génération de PDF par un navigateur Chromium sans interface (brief §11).

Le HTML est écrit dans un dossier temporaire et imprimé par Edge (ou Chrome) lancé
avec un profil jetable. Aucun accès réseau : la résolution de noms est neutralisée
et tout trafic HTTP passe par un mandataire inexistant ; le HTML ne doit référencer
que des ressources locales ou intégrées au document.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from .navigateur import VARIABLE, trouver_navigateur

Lanceur = Callable[[list[str], float], None]


class ErreurPDF(Exception):
    """Base des erreurs de génération de PDF."""


class NavigateurIntrouvable(ErreurPDF):
    pass


class EchecGenerationPDF(ErreurPDF):
    pass


def _lancer(arguments: list[str], delai_s: float) -> None:
    resultat = subprocess.run(
        arguments,
        capture_output=True,
        timeout=delai_s,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if resultat.returncode != 0:
        raise EchecGenerationPDF(
            f"Le navigateur s'est arrêté avec le code {resultat.returncode}."
        )


def arguments_navigateur(navigateur: Path, page: Path, sortie: Path, profil: Path) -> list[str]:
    return [
        str(navigateur),
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        "--print-to-pdf-no-header",
        f"--print-to-pdf={sortie}",
        f"--user-data-dir={profil}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        # Aucun flux sortant : ni résolution de noms, ni connexion directe.
        "--host-resolver-rules=MAP * ~NOTFOUND",
        "--proxy-server=127.0.0.1:9",
        "--proxy-bypass-list=<-loopback>",
        page.as_uri(),
    ]


def _supprimer_dossier(dossier: Path) -> None:
    # Le navigateur peut garder quelques instants des fichiers du profil ouverts.
    for _ in range(10):
        shutil.rmtree(dossier, ignore_errors=True)
        if not dossier.exists():
            return
        time.sleep(0.2)


def _deposer_atomiquement(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".partiel"
    )
    try:
        with os.fdopen(fd, "wb") as sortie, open(source, "rb") as entree:
            shutil.copyfileobj(entree, sortie)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def html_vers_pdf(
    html: str,
    destination: Path,
    *,
    delai_s: int = 60,
    navigateur: Path | None = None,
    lanceur: Lanceur = _lancer,
) -> Path:
    """Imprime `html` en PDF dans `destination` (écriture atomique) et la renvoie."""
    destination = Path(destination)
    navigateur = navigateur or trouver_navigateur()
    if navigateur is None:
        raise NavigateurIntrouvable(
            "Aucun navigateur Edge ou Chrome trouvé ; indiquez son chemin dans la "
            f"variable d'environnement {VARIABLE}."
        )
    dossier = Path(tempfile.mkdtemp(prefix="ortho-pdf-"))
    try:
        page = dossier / "document.html"
        page.write_text(html, encoding="utf-8")
        sortie = dossier / "document.pdf"
        profil = dossier / "profil"
        try:
            lanceur(arguments_navigateur(navigateur, page, sortie, profil), delai_s)
        except subprocess.TimeoutExpired:
            raise EchecGenerationPDF(
                f"Le navigateur n'a pas produit le PDF en {delai_s} s."
            ) from None
        except OSError as erreur:
            raise EchecGenerationPDF(f"Lancement du navigateur impossible : {erreur}") from None
        if not sortie.is_file():
            raise EchecGenerationPDF("Le navigateur n'a produit aucun fichier.")
        with open(sortie, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise EchecGenerationPDF("Le fichier produit n'est pas un PDF.")
        _deposer_atomiquement(sortie, destination)
    finally:
        _supprimer_dossier(dossier)
    return destination


def gabarit_vers_pdf(nom_gabarit: str, contexte: dict, destination: Path, **options) -> Path:
    """Rend un gabarit Django puis l'imprime en PDF."""
    from django.template.loader import render_to_string

    return html_vers_pdf(render_to_string(nom_gabarit, contexte), destination, **options)


def empreinte_fichier(chemin: Path) -> str:
    """Empreinte SHA-256 (hexadécimale) d'un fichier, lu par blocs."""
    with open(chemin, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
