"""Prépare les fichiers d'une version publiée sur GitHub (décision D140).

Lancé par .github/workflows/publier.yml après la réussite des tests :

    python deploiement/preparer_publication.py --sortie DOSSIER

Produit dans DOSSIER : OrthoGestion-<version>.zip (le paquet d'installation, sans les
bibliothèques), nouveautes.md (premier chapitre de docs/NOUVEAUTES.md) et version.txt.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import preparer_paquet

VERSION_PUBLIABLE = re.compile(r"^\d{8}-[0-9a-f]{7}$")


def premier_chapitre(texte: str) -> str:
    """Contenu sous le premier titre « ## » (le plus récent), sans le titre."""
    morceaux = re.split(r"^## .*$", texte, flags=re.MULTILINE)
    return morceaux[1].strip() if len(morceaux) > 1 else ""


def preparer(source: Path, sortie: Path) -> str:
    sortie.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as chantier:
        rapport = preparer_paquet.construire(source, Path(chantier))
        if not VERSION_PUBLIABLE.match(rapport.version):
            raise SystemExit(f"Version non publiable : {rapport.version} (fichiers modifiés "
                             "ou dépôt git illisible).")
        shutil.make_archive(str(sortie / f"OrthoGestion-{rapport.version}"), "zip",
                            root_dir=rapport.dossier)
    fichier = source / "docs" / "NOUVEAUTES.md"
    nouveautes = premier_chapitre(fichier.read_text(encoding="utf-8")) if fichier.is_file() else ""
    (sortie / "nouveautes.md").write_text((nouveautes or "Améliorations et corrections.") + "\n",
                                          encoding="utf-8")
    (sortie / "version.txt").write_text(rapport.version, encoding="utf-8")
    return rapport.version


def main(argv=None) -> int:
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--sortie", required=True)
    parseur.add_argument("--source", default=str(preparer_paquet.RACINE_DEPOT))
    args = parseur.parse_args(argv)
    print(f"Version prête à publier : {preparer(Path(args.source), Path(args.sortie))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
