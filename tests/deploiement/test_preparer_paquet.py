"""deploiement/preparer_paquet.py : contenu du paquet, rien d'interdit, VERSION.txt, --dry-run."""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

import pytest

from .conftest import DEPLOIEMENT, RACINE, charger_preparer_paquet, fichiers

pp = charger_preparer_paquet()
MAINTENANT = datetime(2026, 11, 13, 21, 30)

AUTORISES = {
    "apps/__init__.py": "",
    "apps/exemple/__init__.py": "",
    "apps/exemple/models.py": "# modèle\n",
    "apps/exemple/donnees/grille.json": '{"actes": []}\n',
    "apps/exemple/migrations/0004_mot_de_passe_facultatif.py": "# migration légitime\n",
    "apps/socle/__init__.py": "",
    "config/__init__.py": "",
    "config/settings.py": "DEBUG = False\n",
    "connecteurs/__init__.py": "",
    "regles/__init__.py": "",
    "templates/base.html": "<html></html>\n",
    "templates/socle/mot_de_passe.html": "<form></form>\n",
    "static/css/theme.css": "body {}\n",
    "static/bilans/pictos/eau.svg": "<svg/>\n",
    "static/bilans/pictos/pain.png": "PNG",
    "manage.py": "print('manage')\n",
    "requirements.txt": "Django==5.2.19\n",
}

# fichier créé dans la source -> (entrée attendue dans la liste des écartés, mot de la raison)
INTERDITS = {
    # Dans les dossiers de l'application : écartés et signalés.
    "apps/exemple/tests/test_modele.py": ("apps/exemple/tests/", "tests"),
    "apps/exemple/__pycache__/models.cpython-314.pyc": None,  # ignoré sans bruit
    "apps/exemple/donnees.sqlite3": ("apps/exemple/donnees.sqlite3", "base"),
    "apps/exemple/ortho.sqlite3-wal": ("apps/exemple/ortho.sqlite3-wal", "base"),
    "apps/exemple/export-patients.csv": ("apps/exemple/export-patients.csv", "tableur"),
    "apps/exemple/photo-ordonnance.jpg": ("apps/exemple/photo-ordonnance.jpg", "image"),
    "templates/bilans/crbo.docx": ("templates/bilans/crbo.docx", "document"),
    "templates/factures/classeur.xlsx": ("templates/factures/classeur.xlsx", "tableur"),
    "config/.env": ("config/.env", "secret"),
    "config/cle_session.txt": ("config/cle_session.txt", "secret"),
    "regles/client_secret.json": ("regles/client_secret.json", "secret"),
    "connecteurs/cle.pem": ("connecteurs/cle.pem", "secret"),
    "connecteurs/notes.txt": ("connecteurs/notes.txt", "clé privée"),
    # Clé du modèle payant (D108) : un dossier « secrets » et un fichier *.key.
    "config/secrets/cle-fictive.txt": ("config/secrets/", "clés"),
    "connecteurs/anthropic.key": ("connecteurs/anthropic.key", "secret"),
    "static/sauvegarde_etat.json": ("static/sauvegarde_etat.json", "sauvegarde"),
    "static/essai.pdf": ("static/essai.pdf", "document"),
    "static/.git/config": ("static/.git/", "git"),
    # Hors des dossiers de l'application : jamais regardés.
    ".git/config": None,
    ".venv/pyvenv.cfg": None,
    "tests/test_x.py": None,
    "sorties/essai.pdf": None,
    "docs/archives/notes.md": None,
    ".claude/settings.local.json": None,
    "ortho.sqlite3": None,
    "Cahier.docx": None,
}

MOTIFS_JAMAIS_DANS_LE_PAQUET = (".git", ".venv", "tests", "sorties", "archives", ".claude",
                                "__pycache__", "secrets")
SUFFIXES_JAMAIS = (".sqlite3", ".sqlite3-wal", ".docx", ".xlsx", ".csv", ".pdf", ".pem", ".pyc",
                   ".jpg", ".env", ".key")


@pytest.fixture
def source(tmp_path):
    racine = tmp_path / "source"
    for relatif, contenu in {**AUTORISES, **{k: "x" for k in INTERDITS}}.items():
        chemin = racine / relatif
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(contenu, encoding="utf-8")
    (racine / "connecteurs/notes.txt").write_text(
        "-----BEGIN PRIVATE KEY-----\nfaux\n-----END PRIVATE KEY-----\n", encoding="utf-8")
    (racine / "deploiement").mkdir()
    for nom in pp.SCRIPTS_DEPLOIEMENT + ("preparer_paquet.py",):
        shutil.copy2(DEPLOIEMENT / nom, racine / "deploiement" / nom)
    (racine / "docs").mkdir(exist_ok=True)
    (racine / "docs/INSTALLATION.md").write_text("# Installer\n\nMode d'emploi.\n", encoding="utf-8")
    return racine


def _verifier_rien_d_interdit(paquet: Path):
    for chemin in paquet.rglob("*"):
        parties = chemin.relative_to(paquet).parts
        assert not set(parties) & set(MOTIFS_JAMAIS_DANS_LE_PAQUET), chemin
        assert not chemin.name.lower().endswith(SUFFIXES_JAMAIS), chemin
        assert chemin.name not in (".env", "cle_session.txt", "client_secret.json",
                                   "sauvegarde_etat.json", "notes.txt", "preparer_paquet.py")


def test_contenu_attendu_et_rien_d_interdit(source, tmp_path):
    sortie = tmp_path / "sortie"
    rapport = pp.construire(source, sortie, maintenant=MAINTENANT)
    paquet = sortie / "OrthoGestion-20261113"
    assert rapport.dossier == paquet and paquet.is_dir()

    attendus = {f"application/{k}" for k in AUTORISES}
    attendus |= {f"application/deploiement/{n}" for n in pp.SCRIPTS_DEPLOIEMENT}
    attendus |= {"Installer.cmd", "Mettre-a-jour.cmd", "Desinstaller.cmd", "LISEZ-MOI.txt",
                 "VERSION.txt", "MODE-D-EMPLOI.txt"}
    presents = {p for p in fichiers(paquet) if (paquet / p).is_file()}
    assert presents == attendus
    _verifier_rien_d_interdit(paquet)
    assert not list(sortie.glob(".*partiel*")), "chantier temporaire laissé derrière"

    ecartes = dict(rapport.inventaire.ecartes)
    for relatif, attendu in INTERDITS.items():
        if attendu is None:
            continue
        cle, mot = attendu
        assert cle in ecartes, f"{relatif} devrait être signalé comme écarté"
        assert mot in ecartes[cle], (relatif, ecartes[cle])
    assert len(ecartes) == sum(1 for v in INTERDITS.values() if v)
    assert rapport.inventaire.caches_ignores == 1


def test_version_lisez_moi_et_formats_windows(source, tmp_path):
    sortie = tmp_path / "sortie"
    pp.construire(source, sortie, maintenant=MAINTENANT)
    paquet = sortie / "OrthoGestion-20261113"
    version = (paquet / "VERSION.txt").read_text(encoding="utf-8-sig")
    assert "Version : 20261113-sans-git" in version
    assert "Commit git : inconnu" in version
    nb = sum(1 for p in (paquet / "application").rglob("*") if p.is_file())
    assert f"Fichiers de l'application : {nb}" in version
    assert "Bibliothèques incluses : non" in version

    lisez_moi = (paquet / "LISEZ-MOI.txt").read_text(encoding="utf-8-sig").splitlines()
    assert len(lisez_moi) == 10
    assert any("Installer.cmd" in ligne for ligne in lisez_moi)

    for cmd in [*paquet.glob("*.cmd"), *(paquet / "application/deploiement").glob("*.cmd")]:
        octets = cmd.read_bytes()
        octets.decode("ascii")
        assert b"\n" not in octets.replace(b"\r\n", b""), f"{cmd.name} : fins de ligne CRLF attendues"
    for ps1 in (paquet / "application/deploiement").glob("*.ps1"):
        assert ps1.read_bytes().startswith(b"\xef\xbb\xbf"), f"{ps1.name} : BOM UTF-8 attendue"


def test_dry_run_n_ecrit_rien(source, tmp_path, capsys):
    sortie = tmp_path / "sortie"
    rapport = pp.construire(source, sortie, dry_run=True, maintenant=MAINTENANT)
    assert rapport.dossier is None
    assert not sortie.exists()
    assert pp.main(["--source", str(source), "--sortie", str(sortie), "--dry-run"]) == 0
    assert not sortie.exists()
    texte = capsys.readouterr().out
    assert "rien n'a été écrit" in texte
    assert "templates/bilans/crbo.docx" in texte


def test_roues_et_nom_libre_le_meme_jour(source, tmp_path):
    sortie = tmp_path / "sortie"
    appels = []

    def faux_telechargement(exigences, dossier, versions):  # aucun réseau dans les tests
        appels.append((exigences.name, versions))
        dossier.mkdir(parents=True, exist_ok=True)
        (dossier / "Django-5.2.19-py3-none-any.whl").write_bytes(b"roue factice")

    pp.construire(source, sortie, maintenant=MAINTENANT)
    rapport = pp.construire(source, sortie, avec_roues=True, maintenant=MAINTENANT,
                            telecharger=faux_telechargement)
    assert rapport.dossier.name == "OrthoGestion-20261113-2"
    assert appels == [("requirements.txt", pp.VERSIONS_PYTHON)]
    assert (rapport.dossier / "roues/Django-5.2.19-py3-none-any.whl").is_file()
    version = (rapport.dossier / "VERSION.txt").read_text(encoding="utf-8-sig")
    assert "Bibliothèques incluses : oui, 1 fichiers" in version
    _verifier_rien_d_interdit(rapport.dossier)


def test_echec_du_telechargement_ne_laisse_rien(source, tmp_path):
    sortie = tmp_path / "sortie"

    def echec(exigences, dossier, versions):
        raise SystemExit("pas d'Internet")

    with pytest.raises(SystemExit):
        pp.construire(source, sortie, avec_roues=True, maintenant=MAINTENANT, telecharger=echec)
    assert list(sortie.iterdir()) == []


def test_depot_reel_en_simulation():
    """Sur le vrai dépôt : rien d'interdit n'est retenu (simulation, aucune écriture)."""
    rapport = pp.construire(RACINE, RACINE / "sorties" / "jamais-cree", dry_run=True)
    assert not (RACINE / "sorties" / "jamais-cree").exists()
    retenus = [r.as_posix() for r in rapport.inventaire.retenus]
    assert "manage.py" in retenus and "requirements.txt" in retenus
    assert any(r.startswith("apps/actes/donnees/") for r in retenus), "grille des tarifs attendue"
    for r in retenus:
        parties = r.split("/")
        assert not set(parties) & set(MOTIFS_JAMAIS_DANS_LE_PAQUET), r
        assert not r.lower().endswith(SUFFIXES_JAMAIS), r
        assert parties[0] in pp.DOSSIERS_APPLICATION + ("deploiement",) or r in pp.FICHIERS_APPLICATION
    assert "deploiement/preparer_paquet.py" not in retenus
