"""Vérification indépendante (décision D96) : une sauvegarde fictive est listée, testée et
extraite par le vrai 7-Zip du poste ; à l'inverse, une archive faite par 7-Zip se relit
par le logiciel. Sauté proprement si 7-Zip n'est pas installé (la Surface ne l'a peut-être
pas). Mots de passe et données fictifs ; rien ne sort du dossier temporaire du test."""
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from apps.sauvegarde import service, zip_aes

from .conftest import DOCUMENTS_FICTIFS, PATIENTS_FICTIFS, contenu_base


def _trouver_7zip() -> Path | None:
    for candidat in (
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "7-Zip" / "7z.exe",
    ):
        if candidat.is_file():
            return candidat
    trouve = shutil.which("7z")
    return Path(trouve) if trouve else None


SEPT_ZIP = _trouver_7zip()
pytestmark = pytest.mark.skipif(SEPT_ZIP is None, reason="7-Zip n'est pas installé sur ce poste")

# ASCII seulement : c'est ce que l'écran Sauvegarde accepte (voir zip_aes.mot_de_passe_portable).
MDP = "Mot-de-passe fictif d'essai #2026 !"
JOURNAL = b"ligne de journal fictive\r\n" * 40


def _7z(*arguments, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SEPT_ZIP), *arguments, "-y", "-bd"], cwd=cwd, capture_output=True,
        stdin=subprocess.DEVNULL, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _empreintes(dossier: Path) -> dict[str, str]:
    return {p.relative_to(dossier).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in dossier.rglob("*") if p.is_file()}


@pytest.fixture
def sauvegarde_fictive(request, donnees, destination, maintenant):
    journaux = donnees["dossier"] / "journaux"
    journaux.mkdir()
    (journaux / "technique.log").write_bytes(JOURNAL)
    return service.sauvegarder(base=donnees["base"], documents=donnees["documents"],
                               destination=destination, phrase=MDP, maintenant=maintenant,
                               journaux=journaux, _forcer_zip64=request.param)


@pytest.mark.parametrize("sauvegarde_fictive", [False, True], ids=["zip", "zip64-force"],
                         indirect=True)
def test_7zip_liste_teste_et_extrait_a_l_identique(request, sauvegarde_fictive, donnees, tmp_path):
    fichier = sauvegarde_fictive
    zip64 = request.node.callspec.params["sauvegarde_fictive"]

    # Liste : deux entrées, la sauvegarde chiffrée en AES-256.
    liste = _7z("l", "-slt", "-p" + MDP, str(fichier), cwd=tmp_path)
    assert liste.returncode == 0, liste.stdout.decode("utf-8", "replace")
    texte = liste.stdout.decode("utf-8", "replace")
    assert "Path = LISEZ-MOI.txt" in texte and "Path = sauvegarde.zip" in texte
    assert "Method = AES-256 Store" in texte and "Encrypted = +" in texte
    assert ("Zip64" in texte) is zip64

    # Test d'intégrité par 7-Zip lui-même (HMAC compris).
    assert _7z("t", "-p" + MDP, str(fichier), cwd=tmp_path).returncode == 0

    # Extraction de l'enveloppe chiffrée, puis du zip interne, par 7-Zip seul.
    externe = tmp_path / "externe"
    assert _7z("x", "-p" + MDP, f"-o{externe}", str(fichier), cwd=tmp_path).returncode == 0
    assert sorted(p.name for p in externe.iterdir()) == ["LISEZ-MOI.txt", "sauvegarde.zip"]
    assert "7-Zip" in (externe / "LISEZ-MOI.txt").read_text(encoding="utf-8-sig")
    interne = tmp_path / "interne"
    sortie = _7z("x", f"-o{interne}", str(externe / "sauvegarde.zip"), cwd=tmp_path)
    assert sortie.returncode == 0, sortie.stdout.decode("utf-8", "replace")

    # Contenu identique octet pour octet : documents (ordonnances comprises) et journaux.
    assert _empreintes(interne / "documents") == _empreintes(donnees["documents"])
    for relatif, octets in DOCUMENTS_FICTIFS.items():
        assert (interne / "documents" / relatif).read_bytes() == octets
    assert (interne / "journaux" / "technique.log").read_bytes() == JOURNAL
    assert contenu_base(interne / "ortho.sqlite3") == PATIENTS_FICTIFS
    assert (interne / "manifeste.json").is_file()

    # Et le logiciel restaure le même fichier.
    rapport = service.restaurer(fichier=fichier, phrase=MDP, vers=tmp_path / "restauree")
    assert rapport.integrite_base == "ok" and rapport.nombre_journaux == 1


@pytest.mark.parametrize("sauvegarde_fictive", [False, True], ids=["zip", "zip64-force"],
                         indirect=True)
def test_7zip_refuse_un_mauvais_mot_de_passe(sauvegarde_fictive, tmp_path):
    cible = tmp_path / "extrait"
    resultat = _7z("x", "-pAutre-mot-de-passe-fictif", f"-o{cible}", str(sauvegarde_fictive),
                   cwd=tmp_path)
    assert resultat.returncode != 0
    assert "Wrong password" in resultat.stdout.decode("utf-8", "replace") + \
        resultat.stderr.decode("utf-8", "replace")
    assert not (cible / "sauvegarde.zip").exists() or \
        (cible / "sauvegarde.zip").stat().st_size == 0
    assert _7z("t", "-pAutre-mot-de-passe-fictif", str(sauvegarde_fictive),
               cwd=tmp_path).returncode != 0


@pytest.mark.parametrize("sauvegarde_fictive", [False], ids=["zip"], indirect=True)
def test_aucun_nom_interne_lisible_dans_le_fichier_brut(sauvegarde_fictive, maintenant, tmp_path):
    # Hors du mode d'emploi en clair (qui cite les noms génériques), rien n'est lisible.
    lisez_moi = service.texte_lisez_moi(maintenant)
    brut = sauvegarde_fictive.read_bytes()
    assert brut.count(lisez_moi) == 1
    brut = brut.replace(lisez_moi, b"")
    interdits = [b"manifeste", b"ortho.sqlite3", b"SQLite format", b"journaux", b"technique.log",
                 b"documents/", b"FICTIF-ALPHA", b"Lieu-Essai", b"zebre", b"girafe", b"okapi"]
    for motif in interdits:
        assert motif not in brut, motif
    # Ce que 7-Zip montre sans mot de passe : deux noms seulement.
    liste = _7z("l", "-slt", "-pinutile", str(sauvegarde_fictive), cwd=tmp_path)
    chemins = [ligne[7:] for ligne in liste.stdout.decode("utf-8", "replace").splitlines()
               if ligne.startswith("Path = ")][1:]
    assert chemins == ["LISEZ-MOI.txt", "sauvegarde.zip"]


@pytest.mark.parametrize("mot_de_passe", [MDP, "x" * 12])
def test_archive_faite_par_7zip_relue_par_le_logiciel(mot_de_passe, tmp_path):
    """Sens inverse : le lecteur suit la norme telle que 7-Zip l'écrit (compression
    « deflate », AE-1 ou AE-2). 7-Zip refuse lui-même de créer un ZIP chiffré avec un mot
    de passe accentué : d'où la règle « ASCII seulement » de l'écran Sauvegarde."""
    source = tmp_path / "source"
    source.mkdir()
    contenu = b"contenu fictif compressible " * 2000
    (source / "sauvegarde.zip").write_bytes(contenu)
    archive = tmp_path / "par-7zip.zip"
    creation = _7z("a", "-tzip", "-mem=AES256", "-p" + mot_de_passe, str(archive),
                   "sauvegarde.zip", cwd=source)
    assert creation.returncode == 0, creation.stdout.decode("utf-8", "replace")
    sortie = tmp_path / "relu.bin"
    with open(archive, "rb") as entree, open(sortie, "wb") as ecrit:
        zip_aes.extraire(entree, "sauvegarde.zip", ecrit, mot_de_passe)
    assert sortie.read_bytes() == contenu
