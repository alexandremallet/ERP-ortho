"""Petites opérations Python utilisées par les scripts d'installation (deploiement/*.ps1).

Bibliothèque standard seulement (sauf « sauvegarde-prete », qui charge l'application) :
ce fichier tourne avec n'importe quel Python 3.12 ou plus, même avant que les
bibliothèques du logiciel soient installées.

    python -I aide_installation.py copier-base --base B --dossier D
    python -I aide_installation.py remettre-base --copie C --base B --mise-de-cote D
    python -I aide_installation.py compter-lignes --base B --table T
    python -I aide_installation.py sauvegarde-prete --application A --donnees D
    python -I aide_installation.py creer-icone --chemin FICHIER.ico

Chaque commande écrit une seule ligne JSON sur la sortie (lue par PowerShell) et rend
0 si tout va bien. Aucune donnée de patient n'est lue ni affichée : seulement des chemins
et des nombres de lignes.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import struct
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path


def _repondre(**valeurs) -> None:
    print(json.dumps(valeurs))


def copie_coherente(source: Path, cible: Path) -> str:
    """Copie par l'API de sauvegarde de SQLite (jamais une copie brute d'une base WAL),
    puis contrôle d'intégrité de la copie. Rend le résultat du contrôle."""
    cible.parent.mkdir(parents=True, exist_ok=True)
    partiel = cible.with_name(cible.name + ".partiel")
    partiel.unlink(missing_ok=True)
    # L'API de sauvegarde ne modifie pas la source (ouverte normalement : une ouverture en
    # lecture seule échoue sur une base WAL sans son fichier -shm).
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(partiel)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        controle = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if controle != "ok":
        partiel.unlink(missing_ok=True)
        raise RuntimeError(f"contrôle d'intégrité de la copie : {controle}")
    os.replace(partiel, cible)
    return controle


def commande_copier_base(args) -> int:
    base = Path(args.base)
    if not base.is_file():
        _repondre(copie=None, message="pas encore de base")
        return 0
    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    cible = Path(args.dossier) / f"{base.stem}-avant-mise-a-jour-{horodatage}{base.suffix}"
    copie_coherente(base, cible)
    _repondre(copie=str(cible), taille=cible.stat().st_size)
    return 0


def commande_remettre_base(args) -> int:
    """Remet la copie de sécurité à la place de la base. La base actuelle et ses fichiers
    annexes (-wal, -shm) sont mis de côté, jamais supprimés."""
    copie, base = Path(args.copie), Path(args.base)
    if not copie.is_file():
        raise RuntimeError(f"copie de sécurité introuvable : {copie}")
    de_cote = Path(args.mise_de_cote)
    de_cote.mkdir(parents=True, exist_ok=True)
    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    mis_de_cote = []
    for suffixe in ("", "-wal", "-shm"):
        fichier = base.with_name(base.name + suffixe)
        if fichier.exists():
            destination = de_cote / f"{base.stem}-apres-echec-{horodatage}{base.suffix}{suffixe}"
            shutil.move(str(fichier), str(destination))
            mis_de_cote.append(str(destination))
    copie_coherente(copie, base)
    _repondre(remise=str(base), mis_de_cote=mis_de_cote)
    return 0


def commande_compter_lignes(args) -> int:
    base = Path(args.base)
    if not base.is_file():
        _repondre(lignes=-2)
        return 0
    with closing(sqlite3.connect(base)) as connexion:
        existe = connexion.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?", (args.table,)
        ).fetchone()[0]
        if not existe:
            _repondre(lignes=-1)
            return 0
        # Nom de table vérifié ci-dessus dans sqlite_master : pas d'injection possible.
        lignes = connexion.execute(f'SELECT count(*) FROM "{args.table}"').fetchone()[0]
    _repondre(lignes=lignes)
    return 0


def commande_sauvegarde_prete(args) -> int:
    """0 si la sauvegarde chiffrée de l'application est configurée (dossier mémorisé et
    présent, phrase secrète dans le coffre de Windows) ; 1 sinon. Ne demande rien."""
    try:
        sys.path.insert(0, str(Path(args.application)))
        os.environ["ORTHO_DATA_DIR"] = str(Path(args.donnees))
        os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
        import django

        django.setup()
        from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, coffre_par_defaut
        from apps.sauvegarde.service import lire_etat

        etat = lire_etat(Path(args.donnees))
        dossier = etat.destination
        pret = bool(dossier and Path(dossier).is_dir()
                    and coffre_par_defaut().lire(NOM_PHRASE_SAUVEGARDE) is not None)
    except Exception as erreur:  # noqa: BLE001 - réponse « non » en cas de doute
        _repondre(prete=False, raison=type(erreur).__name__)
        return 1
    _repondre(prete=pret)
    return 0 if pret else 1


# --- Icône du bureau, dessinée ici (aucun fichier image dans le dépôt) ---------------

_FOND = (0x1F, 0x6F, 0x78)   # bleu-vert
_TRAIT = (0xFF, 0xFF, 0xFF)


def _pixel(x: float, y: float, taille: int):
    """Carré arrondi bleu-vert portant une bulle de parole blanche (la voix)."""
    rayon_coin = taille * 0.2
    dx = max(rayon_coin - x, 0, x - (taille - rayon_coin))
    dy = max(rayon_coin - y, 0, y - (taille - rayon_coin))
    if dx * dx + dy * dy > rayon_coin * rayon_coin:
        return None
    cx, cy = taille * 0.5, taille * 0.45
    d2 = ((x - cx) / (taille * 0.30)) ** 2 + ((y - cy) / (taille * 0.24)) ** 2
    queue = (taille * 0.30 <= x <= taille * 0.45 and cy <= y <= taille * 0.82
             and (y - cy) <= (taille * 0.45 - x) * 2.4)
    if d2 <= 1.0 or queue:
        return _TRAIT
    return _FOND


def _image_bmp(taille: int) -> bytes:
    lignes = []
    for rangee in range(taille - 1, -1, -1):  # BMP : de bas en haut
        ligne = bytearray()
        for colonne in range(taille):
            couleur = _pixel(colonne + 0.5, rangee + 0.5, taille)
            if couleur is None:
                ligne += b"\x00\x00\x00\x00"
            else:
                r, g, b = couleur
                ligne += bytes((b, g, r, 0xFF))
        lignes.append(bytes(ligne))
    masque_ligne = ((taille + 31) // 32) * 4
    entete = struct.pack("<IiiHHIIiiII", 40, taille, taille * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    return entete + b"".join(lignes) + b"\x00" * (masque_ligne * taille)


def icone(tailles=(16, 24, 32, 48, 64, 128)) -> bytes:
    images = [_image_bmp(t) for t in tailles]
    sortie = struct.pack("<HHH", 0, 1, len(images))
    decalage = 6 + 16 * len(images)
    for taille, image in zip(tailles, images):
        cote = 0 if taille >= 256 else taille
        sortie += struct.pack("<BBBBHHII", cote, cote, 0, 0, 1, 32, len(image), decalage)
        decalage += len(image)
    return sortie + b"".join(images)


def commande_creer_icone(args) -> int:
    chemin = Path(args.chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(icone())
    _repondre(icone=str(chemin))
    return 0


def main(argv=None) -> int:
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = parseur.add_subparsers(dest="commande", required=True)

    p = sous.add_parser("copier-base")
    p.add_argument("--base", required=True)
    p.add_argument("--dossier", required=True)
    p.set_defaults(fonction=commande_copier_base)

    p = sous.add_parser("remettre-base")
    p.add_argument("--copie", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--mise-de-cote", required=True)
    p.set_defaults(fonction=commande_remettre_base)

    p = sous.add_parser("compter-lignes")
    p.add_argument("--base", required=True)
    p.add_argument("--table", required=True)
    p.set_defaults(fonction=commande_compter_lignes)

    p = sous.add_parser("sauvegarde-prete")
    p.add_argument("--application", required=True)
    p.add_argument("--donnees", required=True)
    p.set_defaults(fonction=commande_sauvegarde_prete)

    p = sous.add_parser("creer-icone")
    p.add_argument("--chemin", required=True)
    p.set_defaults(fonction=commande_creer_icone)

    args = parseur.parse_args(argv)
    try:
        return args.fonction(args)
    except Exception as erreur:  # noqa: BLE001 - message lisible pour le script appelant
        _repondre(erreur=f"{type(erreur).__name__}: {erreur}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
