import io
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE
from apps.sauvegarde.service import lire_etat

from .conftest import PATIENTS_FICTIFS, contenu_base

MODULE = "apps.sauvegarde.management.commands.sauvegarder"


@pytest.fixture
def environnement(donnees, monkeypatch):
    monkeypatch.setattr(
        f"{MODULE}.chemins", lambda: (donnees["base"], donnees["documents"], donnees["dossier"])
    )
    monkeypatch.setattr(f"{MODULE}.avertissement_disque", lambda chemin: None)
    return donnees


def _saisies(monkeypatch, module, reponses):
    reponses = list(reponses)
    invites = []

    def getpass(invite=""):
        invites.append(invite)
        if not reponses:
            raise AssertionError("saisie inattendue")
        return reponses.pop(0)

    monkeypatch.setattr(f"{module}.getpass.getpass", getpass)
    return invites


def _cliche(dossier: Path):
    return sorted(
        (p.relative_to(dossier).as_posix(), p.stat().st_size, p.stat().st_mtime_ns)
        for p in dossier.rglob("*")
    )


def _lancer(*args):
    sortie, erreurs = io.StringIO(), io.StringIO()
    call_command(*args, stdout=sortie, stderr=erreurs)
    return sortie.getvalue(), erreurs.getvalue()


def test_dry_run_n_ecrit_rien(environnement, destination, coffre_memoire, monkeypatch, tmp_path):
    invites = _saisies(monkeypatch, MODULE, [])
    avant = _cliche(tmp_path)
    sortie, _ = _lancer("sauvegarder", "--destination", str(destination), "--dry-run")
    assert _cliche(tmp_path) == avant
    assert invites == []
    assert coffre_memoire.lire(NOM_PHRASE_SAUVEGARDE) is None
    assert "Simulation (--dry-run)" in sortie
    assert "ortho-sauvegarde-" in sortie
    assert "serait mémorisée" in sortie
    assert "3 fichier(s)" in sortie


def test_dry_run_avec_definir_phrase_ne_demande_rien(environnement, destination, coffre_memoire, monkeypatch, tmp_path):
    invites = _saisies(monkeypatch, MODULE, [])
    avant = _cliche(tmp_path)
    _lancer("sauvegarder", "--destination", str(destination), "--definir-phrase", "--dry-run")
    assert _cliche(tmp_path) == avant and invites == []


def test_sauvegarde_puis_restauration_par_les_commandes(environnement, destination, coffre_memoire, phrase, monkeypatch, tmp_path):
    coffre_memoire.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    _saisies(monkeypatch, MODULE, [])
    sortie, _ = _lancer("sauvegarder", "--destination", str(destination))
    assert "Sauvegarde réussie" in sortie
    (fichier,) = destination.iterdir()

    etat = lire_etat(environnement["dossier"])
    assert etat.destination == destination
    assert etat.dernier_fichier == fichier.name
    assert etat.derniere_reussie is not None

    # Deuxième lancement sans --destination : la destination mémorisée est reprise.
    monkeypatch.setattr(f"{MODULE}.timezone.localtime",
                        lambda *a: etat.derniere_reussie.replace(
                            year=etat.derniere_reussie.year + 1))  # « 2027 » en dur échouait en 2027
    _lancer("sauvegarder")
    assert len(list(destination.iterdir())) == 2

    _saisies(monkeypatch, "apps.sauvegarde.management.commands.restaurer", [phrase])
    vers = tmp_path / "restauration"
    sortie, _ = _lancer("restaurer", str(fichier), "--vers", str(vers))
    assert "Restauration réussie" in sortie
    assert contenu_base(vers / "ortho.sqlite3") == PATIENTS_FICTIFS


def test_phrase_absente_demandee_deux_fois_et_enregistree(environnement, destination, coffre_memoire, monkeypatch):
    nouvelle = "nouvelle phrase fictive assez longue"
    invites = _saisies(monkeypatch, MODULE, [nouvelle, nouvelle])
    _lancer("sauvegarder", "--destination", str(destination))
    assert len(invites) == 2
    assert coffre_memoire.lire(NOM_PHRASE_SAUVEGARDE) == nouvelle
    assert len(list(destination.iterdir())) == 1


def test_definir_phrase_remplace_la_phrase(environnement, destination, coffre_memoire, phrase, monkeypatch):
    coffre_memoire.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    nouvelle = "autre phrase fictive assez longue"
    _saisies(monkeypatch, MODULE, [nouvelle, nouvelle])
    _lancer("sauvegarder", "--destination", str(destination), "--definir-phrase")
    assert coffre_memoire.lire(NOM_PHRASE_SAUVEGARDE) == nouvelle


@pytest.mark.parametrize(
    "reponses", [["courte", "courte"], ["phrase fictive assez longue", "phrase differente !!"],
                 ["mot de passe fictif accentué", "mot de passe fictif accentué"]]
)
def test_phrase_refusee(environnement, destination, coffre_memoire, monkeypatch, reponses):
    _saisies(monkeypatch, MODULE, reponses)
    with pytest.raises(CommandError) as erreur:
        _lancer("sauvegarder", "--destination", str(destination))
    assert erreur.value.returncode != 0
    assert coffre_memoire.lire(NOM_PHRASE_SAUVEGARDE) is None
    assert list(destination.iterdir()) == []


def test_sans_destination_echec(environnement, coffre_memoire):
    with pytest.raises(CommandError) as erreur:
        _lancer("sauvegarder")
    assert erreur.value.returncode != 0
    assert "--destination" in str(erreur.value)


def test_destination_introuvable_echec(environnement, coffre_memoire, tmp_path):
    with pytest.raises(CommandError) as erreur:
        _lancer("sauvegarder", "--destination", str(tmp_path / "cle-usb-absente"), "--dry-run")
    assert erreur.value.returncode != 0
    assert not (tmp_path / "cle-usb-absente").exists()


def test_restaurer_phrase_incorrecte_code_non_nul(environnement, destination, coffre_memoire, phrase, monkeypatch, tmp_path):
    coffre_memoire.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    _lancer("sauvegarder", "--destination", str(destination))
    (fichier,) = destination.iterdir()
    _saisies(monkeypatch, "apps.sauvegarde.management.commands.restaurer", ["mauvaise phrase"])
    with pytest.raises(CommandError) as erreur:
        _lancer("restaurer", str(fichier), "--vers", str(tmp_path / "r"))
    assert erreur.value.returncode != 0
    assert "incorrect" in str(erreur.value)
    assert not (tmp_path / "r").exists()


def test_restaurer_refuse_un_dossier_non_vide(environnement, destination, coffre_memoire, phrase, monkeypatch, tmp_path):
    coffre_memoire.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    _lancer("sauvegarder", "--destination", str(destination))
    (fichier,) = destination.iterdir()
    _saisies(monkeypatch, "apps.sauvegarde.management.commands.restaurer", [phrase])
    with pytest.raises(CommandError) as erreur:
        _lancer("restaurer", str(fichier), "--vers", str(environnement["dossier"]))
    assert erreur.value.returncode != 0
    assert contenu_base(environnement["base"]) == PATIENTS_FICTIFS
