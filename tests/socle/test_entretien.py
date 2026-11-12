"""Entretien périodique (brief §11 « Tâches planifiées ») : passage, planificateur, commandes.

Aucun `sleep` réel : l'attente du planificateur est simulée, ou interrompue par `arreter`.
"""
import io
import logging
import threading
from dataclasses import dataclass

import pytest
from django.core.management import call_command

from apps.sauvegarde.coffre import CoffreMemoire
from apps.socle import entretien
from apps.socle.management.commands import lancer
from apps.socle.models import Tache

ICI = "tests.socle.test_entretien"
APPELS: list[str] = []


# --- Fonctions d'entretien simulées (importées par leur chemin) -------------------------

def fonction_ok():
    APPELS.append("ok")
    return 3


def fonction_liste():
    APPELS.append("liste")
    return ["a", "b"]


def fonction_erreur():
    APPELS.append("erreur")
    Tache.objects.create(type=Tache.Type.LIBRE, libelle="écrite puis annulée")
    raise ValueError("message qui contiendrait une donnée : FICTIF-SECRET")


@dataclass(frozen=True)
class _Resultat:
    motif: str


def fonction_motif():
    APPELS.append("motif")
    return _Resultat("pas_due")


def fonction_sans_transaction():
    APPELS.append("sans_transaction")


fonction_sans_transaction.entretien_sans_transaction = True


@pytest.fixture(autouse=True)
def _propre():
    APPELS.clear()
    yield
    entretien.arreter()
    entretien._planificateur = None


@pytest.fixture
def fonctions(settings):
    settings.ENTRETIEN_FONCTIONS = [
        f"{ICI}.fonction_ok",
        f"{ICI}.fonction_erreur",
        f"{ICI}.fonction_absente",
        "module.inexistant.fonction",
        f"{ICI}.fonction_liste",
        f"{ICI}.fonction_motif",
        f"{ICI}.fonction_sans_transaction",
    ]
    return settings.ENTRETIEN_FONCTIONS


# --- Un passage -------------------------------------------------------------------------

def test_toutes_appelees_et_rapport_exact(db, fonctions, caplog):
    caplog.set_level(logging.INFO, logger="ortho.entretien")
    rapport = entretien.executer_tout()
    assert APPELS == ["ok", "erreur", "liste", "motif", "sans_transaction"]
    statuts = [(r.chemin.rsplit(".", 1)[-1], r.statut) for r in rapport.resultats]
    assert statuts == [("fonction_ok", "ok"), ("fonction_erreur", "erreur"),
                       ("fonction_absente", "introuvable"), ("fonction", "introuvable"),
                       ("fonction_liste", "ok"), ("fonction_motif", "ok"),
                       ("fonction_sans_transaction", "ok")]
    par_nom = {r.chemin.rsplit(".", 1)[-1]: r for r in rapport.resultats}
    assert par_nom["fonction_ok"].resultat == 3
    assert par_nom["fonction_liste"].resultat == 2
    assert par_nom["fonction_motif"].detail == "pas_due"
    assert par_nom["fonction_erreur"].erreur == "ValueError"
    assert par_nom["fonction_absente"].erreur in ("ImportError", "ModuleNotFoundError")
    assert all(r.duree_s >= 0 for r in rapport.resultats)
    assert len(rapport.en_echec) == 3 and not rapport.reussi
    assert entretien.dernier_rapport() is rapport
    # Journal technique : chemin et type d'erreur, jamais le message.
    assert "ValueError" in caplog.text and "FICTIF-SECRET" not in caplog.text


def test_chaque_fonction_dans_sa_propre_transaction(db, fonctions):
    entretien.executer_tout()
    assert not Tache.objects.filter(libelle="écrite puis annulée").exists()


def test_rapport_lisible(db, fonctions):
    lignes = entretien.executer_tout().lignes()
    assert "7 fonction(s)" in lignes[0]
    assert any("fonction_erreur" in l and "erreur ValueError" in l for l in lignes)
    assert any("fonction_ok" in l and "résultat 3" in l for l in lignes)


def test_les_vraies_fonctions_s_importent_et_tournent_sur_une_base_vide(db, settings, tmp_path,
                                                                        monkeypatch):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.DATA_DIR.mkdir()
    monkeypatch.setattr("apps.sauvegarde.automatique.coffre_par_defaut", CoffreMemoire)
    rapport = entretien.executer_tout()
    assert [r.chemin for r in rapport.resultats] == list(settings.ENTRETIEN_FONCTIONS)
    assert rapport.reussi, [(r.chemin, r.statut, r.erreur) for r in rapport.en_echec]
    sauvegarde = rapport.resultats[-1]
    assert sauvegarde.chemin.endswith("sauvegarder_si_due")
    assert sauvegarde.detail == "sans_destination"


# --- Planificateur ------------------------------------------------------------------------

class AttenteSimulee:
    """Rend False (pas d'arrêt) `n` fois, puis True ; garde les durées demandées."""

    def __init__(self, n: int):
        self.n, self.durees = n, []

    def __call__(self, secondes: float) -> bool:
        self.durees.append(secondes)
        return len(self.durees) > self.n


def test_passage_au_demarrage_puis_a_l_intervalle(settings):
    settings.ENTRETIEN_INTERVALLE_MINUTES = 15
    passages, fermetures = [], []
    attente = AttenteSimulee(2)
    p = entretien.Planificateur(executer=lambda: passages.append(1), attendre=attente,
                                fermer_connexions=lambda: fermetures.append(1))
    assert p.demarrer() is True
    p._fil.join(5)
    assert not p.actif
    assert len(passages) == 3  # démarrage + deux intervalles
    assert attente.durees == [900.0, 900.0, 900.0]
    assert len(fermetures) == 3  # connexions fermées après chaque passage


def test_un_passage_rate_ne_tue_pas_le_fil(caplog):
    appels = []

    def executer():
        appels.append(1)
        if len(appels) == 1:
            raise RuntimeError("FICTIF-SECRET")

    p = entretien.Planificateur(executer=executer, attendre=AttenteSimulee(1),
                                fermer_connexions=lambda: None)
    p.demarrer()
    p._fil.join(5)
    assert len(appels) == 2
    assert "RuntimeError" in caplog.text and "FICTIF-SECRET" not in caplog.text


def test_arret_propre_pendant_l_attente():
    premier = threading.Event()
    p = entretien.Planificateur(executer=premier.set, intervalle_s=3600,
                                fermer_connexions=lambda: None)
    p.demarrer()
    assert premier.wait(5)
    p.arreter(delai_s=5)
    assert not p.actif and p.passages == 1


def test_jamais_deux_fils():
    p = entretien.Planificateur(executer=lambda: None, intervalle_s=3600,
                                fermer_connexions=lambda: None)
    assert p.demarrer() is True
    assert p.demarrer() is False
    fils = [f for f in threading.enumerate() if f.name == "ortho-entretien" and f.is_alive()]
    assert len(fils) == 1
    p.arreter(delai_s=5)


def test_un_seul_planificateur_par_processus():
    options = dict(executer=lambda: None, intervalle_s=3600, fermer_connexions=lambda: None)
    premier = entretien.demarrer(**options)
    second = entretien.demarrer(**options)
    assert premier is second and premier.actif
    assert entretien.planificateur() is premier
    entretien.arreter()
    assert not premier.actif


# --- Commandes ----------------------------------------------------------------------------

def test_commande_entretien_un_passage(db, fonctions):
    sortie, erreurs = io.StringIO(), io.StringIO()
    call_command("entretien", stdout=sortie, stderr=erreurs)
    texte = sortie.getvalue()
    assert APPELS == ["ok", "erreur", "liste", "motif", "sans_transaction"]
    assert f"{ICI}.fonction_ok" in texte and "erreur ValueError" in texte
    assert "3 fonction(s) en échec" in erreurs.getvalue()


def test_commande_entretien_dry_run_n_execute_rien(fonctions):
    sortie = io.StringIO()
    call_command("entretien", "--dry-run", stdout=sortie)
    assert APPELS == []
    assert f"{ICI}.fonction_ok : importable" in sortie.getvalue()
    assert "module.inexistant.fonction : introuvable" in sortie.getvalue()


def _lancer(monkeypatch, *options):
    appels = []
    monkeypatch.setattr(lancer, "deja_en_service", lambda a: False)
    monkeypatch.setattr(lancer, "appliquer_migrations", lambda: appels.append("migrate"))
    monkeypatch.setattr(lancer, "servir", lambda a: appels.append("servir"))
    monkeypatch.setattr(lancer, "demarrer_entretien", lambda: appels.append("entretien"))
    monkeypatch.setattr(lancer, "arreter_entretien", lambda: appels.append("arret"))
    call_command("lancer", "--sans-navigateur", "--port", "8798", *options,
                 stdout=io.StringIO())
    return appels


def test_lancer_demarre_l_entretien_apres_les_migrations_avant_de_servir(monkeypatch, settings):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    assert _lancer(monkeypatch) == ["migrate", "entretien", "servir", "arret"]


def test_lancer_sans_entretien(monkeypatch, settings):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    assert _lancer(monkeypatch, "--sans-entretien") == ["migrate", "servir"]


def test_demarrer_entretien_de_lancer_utilise_le_planificateur(monkeypatch):
    demarres = []
    monkeypatch.setattr(entretien, "demarrer", lambda: demarres.append(1))
    lancer.demarrer_entretien()
    assert demarres == [1]
