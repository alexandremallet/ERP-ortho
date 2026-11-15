"""Sauvegarde quotidienne automatique (brief §10), appelée par l'entretien périodique.

Base et documents FICTIFS dans tmp_path ; CoffreMemoire partout, jamais le vrai coffre.
"""
import json
from datetime import timedelta

import pytest

from apps.sauvegarde import automatique, controles, service
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, CoffreMemoire, ErreurCoffre
from apps.socle.models import Journal

from .conftest import contenu_base, PATIENTS_FICTIFS

pytestmark = pytest.mark.django_db


@pytest.fixture
def environnement(donnees, monkeypatch, settings):
    monkeypatch.setattr(automatique, "chemins",
                        lambda: (donnees["base"], donnees["documents"], donnees["dossier"]))
    settings.DATA_DIR = donnees["dossier"]
    return donnees


@pytest.fixture
def coffre(phrase):
    return CoffreMemoire({NOM_PHRASE_SAUVEGARDE: phrase})


def _configurer(dossier, destination, derniere=None):
    service.ecrire_etat(dossier, service.EtatSauvegarde(derniere_reussie=derniere,
                                                        destination=destination))


def test_cas_nominal(environnement, destination, coffre, phrase, maintenant, tmp_path):
    _configurer(environnement["dossier"], destination)
    journaux = environnement["dossier"] / "journaux"
    journaux.mkdir()
    (journaux / "technique.log").write_bytes(b"journal fictif\n")
    resultat = automatique.sauvegarder_si_due(maintenant, coffre=coffre)
    assert resultat.faite and resultat.motif == "faite"
    (fichier,) = destination.iterdir()
    assert fichier.suffix == ".zip" and fichier == resultat.fichier

    etat = service.lire_etat(environnement["dossier"])
    assert etat.derniere_reussie == maintenant
    assert etat.dernier_fichier == fichier.name and etat.destination == destination

    rapport = service.restaurer(fichier=fichier, phrase=phrase, vers=tmp_path / "restauree")
    assert contenu_base(rapport.base) == PATIENTS_FICTIFS
    assert rapport.nombre_journaux == 1  # journaux du dossier des données compris (D78)
    assert (rapport.dossier / "journaux" / "technique.log").read_bytes() == b"journal fictif\n"

    entree = Journal.objects.get(action="sauvegarde")
    assert entree.detail["fichier"] == fichier.name and entree.detail["automatique"] is True
    assert phrase not in json.dumps(entree.detail) and str(destination) not in json.dumps(entree.detail)

    # Une fois faite, elle n'est plus due aujourd'hui.
    assert automatique.sauvegarder_si_due(maintenant + timedelta(hours=1), coffre=coffre).motif == "pas_due"
    assert len(list(destination.iterdir())) == 1


def test_pas_due(environnement, destination, coffre, maintenant):
    _configurer(environnement["dossier"], destination, derniere=maintenant - timedelta(hours=2))
    assert automatique.sauvegarder_si_due(maintenant, coffre=coffre).motif == "pas_due"
    assert list(destination.iterdir()) == []


def test_sans_destination(environnement, coffre, maintenant):
    resultat = automatique.sauvegarder_si_due(maintenant, coffre=coffre)
    assert resultat.motif == "sans_destination" and not resultat.faite and resultat.message


def test_destination_absente_rien_n_est_cree(environnement, coffre, maintenant, tmp_path):
    absente = tmp_path / "support-debranche" / "Sauvegardes"
    _configurer(environnement["dossier"], absente)
    avant = sorted(p for p in tmp_path.rglob("*"))
    assert automatique.sauvegarder_si_due(maintenant, coffre=coffre).motif == "destination_absente"
    assert not absente.exists() and not absente.parent.exists()
    assert sorted(p for p in tmp_path.rglob("*")) == avant


def test_sans_phrase(environnement, destination, maintenant):
    _configurer(environnement["dossier"], destination)
    assert automatique.sauvegarder_si_due(maintenant, coffre=CoffreMemoire()).motif == "sans_phrase"
    assert list(destination.iterdir()) == []


def test_coffre_indisponible_vaut_sans_phrase(environnement, destination, maintenant):
    class CoffreEnPanne:
        def lire(self, nom):
            raise ErreurCoffre("indisponible")

    _configurer(environnement["dossier"], destination)
    assert automatique.sauvegarder_si_due(maintenant, coffre=CoffreEnPanne()).motif == "sans_phrase"


def test_echec_trace_sans_exception_et_avertissement_maintenu(environnement, destination, coffre,
                                                               maintenant, monkeypatch, caplog):
    _configurer(environnement["dossier"], destination)

    def panne(**kwargs):
        raise service.ErreurSauvegarde(f"chemin révélateur {kwargs['destination']}")

    monkeypatch.setattr(service, "sauvegarder", panne)
    resultat = automatique.sauvegarder_si_due(maintenant, coffre=coffre)
    assert resultat.motif == "echec"
    entree = Journal.objects.get(action="sauvegarde_echec")
    assert entree.detail == {"erreur": "ErreurSauvegarde", "automatique": True}
    assert "révélateur" not in caplog.text
    assert service.lire_etat(environnement["dossier"]).derniere_reussie is None
    monkeypatch.setattr(controles.horloge, "maintenant", lambda: maintenant)
    avertissement = controles.sauvegarde_en_retard()
    assert avertissement is not None and avertissement.url == "/sauvegarde/"


def test_erreur_inattendue_jamais_remontee(environnement, coffre, maintenant, monkeypatch):
    def casse(dossier):
        raise RuntimeError("inattendu")

    monkeypatch.setattr(service, "lire_etat", casse)
    assert automatique.sauvegarder_si_due(maintenant, coffre=coffre).motif == "echec"


def test_sauvegarder_maintenant_meme_si_deja_faite(environnement, destination, coffre, maintenant):
    _configurer(environnement["dossier"], destination, derniere=maintenant - timedelta(hours=1))
    resultat = automatique.sauvegarder_maintenant(coffre=coffre, maintenant=maintenant)
    assert resultat.faite and resultat.fichier.parent == destination
    assert Journal.objects.get(action="sauvegarde").detail["automatique"] is False


def test_hors_transaction_dans_l_entretien():
    assert automatique.sauvegarder_si_due.entretien_sans_transaction is True


def test_branchee_sur_l_entretien(settings):
    assert "apps.sauvegarde.automatique.sauvegarder_si_due" in settings.ENTRETIEN_FONCTIONS
