"""Fichiers d'une version publiée (D140) : le logiciel doit savoir relire ce paquet."""
import importlib.util
import sys
import zipfile

import pytest

from apps.socle import mise_a_jour as maj

from .conftest import DEPLOIEMENT, RACINE


@pytest.fixture
def module(monkeypatch):
    monkeypatch.syspath_prepend(str(DEPLOIEMENT))
    spec = importlib.util.spec_from_file_location("preparer_publication",
                                                  DEPLOIEMENT / "preparer_publication.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("preparer_paquet", None)


def test_premier_chapitre(module):
    assert module.premier_chapitre("# T\nintro\n## 2\n- b\n\n## 1\n- a\n") == "- b"
    assert module.premier_chapitre("rien") == ""
    assert module.premier_chapitre((RACINE / "docs/NOUVEAUTES.md").read_text(encoding="utf-8"))


def test_paquet_publie_relu_par_le_logiciel(module, tmp_path, monkeypatch):
    monkeypatch.setattr(module.preparer_paquet, "infos_git", lambda source: ("abcdef0" * 5, False))
    version = module.preparer(RACINE, tmp_path / "sortie")
    archive = tmp_path / "sortie" / f"OrthoGestion-{version}.zip"
    assert maj.NOM_PAQUET.match(archive.name) and maj.VERSION_VALIDE.match(version)
    maj.extraire(archive, tmp_path / "recu")
    assert maj._version_du_paquet(tmp_path / "recu") == version
    assert (tmp_path / "recu/application/deploiement/mettre-a-jour.ps1").is_file()
    assert not [n for n in zipfile.ZipFile(archive).namelist() if "\\" in n]


def test_fichiers_modifies_non_publies(module, tmp_path, monkeypatch):
    monkeypatch.setattr(module.preparer_paquet, "infos_git", lambda source: ("abcdef0" * 5, True))
    with pytest.raises(SystemExit):
        module.preparer(RACINE, tmp_path / "sortie")
