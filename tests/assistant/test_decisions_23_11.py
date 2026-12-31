"""Décision D132 du 23/11/2026 (question 40, réponse « b ») : « Modèle payant pour tout ».

- Le modèle payant est le réglage par défaut ; l'installation existante y passe (migration
  0008), sans toucher à l'interrupteur de l'assistant ; retour possible à la maison.
- Les heures de travail ne concernent que le modèle de la maison : le modèle payant travaille
  à toute heure dès qu'il a Internet et une clé.
- Clé absente : rien ne plante, rien ne part, les demandes attendent ; l'accueil, « À
  vérifier » et Plus → Assistant le disent simplement.
- Pas d'Internet : les demandes attendent sans alarme et reprennent seules.
- Transparence : ce que l'assistant lit part chez Anthropic ; le compteur reste visible.

Coffre EN MÉMOIRE, faux module `anthropic`, clé FICTIVE, heure simulée : aucun appel réseau
ni payant (ASSISTANT_CLIENT_REEL_INTERDIT reste vrai)."""
import html as html_module
import importlib
import sys
from datetime import datetime

import pytest
from django.apps import apps as registre_django
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.urls import reverse
from django.utils import timezone

from apps.assistant import cle as cle_payant
from apps.assistant import essais, plage, rendu, services
from apps.assistant.models import DemandeIA, Fournisseur, ParametresIA
from apps.sauvegarde.coffre import CoffreMemoire
from connecteurs.ia import ClientIASimule
from tests.connecteurs import faux_anthropic
from tests.connecteurs.faux_anthropic import message_json

from .conftest import CODE

pytestmark = pytest.mark.django_db

CLE = "sk-ant-cle-fictive-de-test-0123456789abcdef"
PHRASE_CLE = "Pour que l'assistant travaille, collez la clé dans Plus → Assistant."
TRANSPARENCE = ("Ce que l'assistant lit (ordonnances, e-mails, relevés bancaires, messages "
                "vocaux, notes dictées…) est envoyé à Anthropic, hors de ce poste, pour être lu. "
                "L'assistant ne fait que proposer : vous vérifiez et validez toujours.")
MIGRATION = "0008_modele_payant_pour_tout"


@pytest.fixture(autouse=True)
def coffre(monkeypatch, settings, tmp_path):
    """Dossier des données temporaire, aucune clé désignée, coffre en mémoire, faux module
    `anthropic` « installé », mode réel (non simulé) MAIS client réel toujours interdit."""
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DATA_DIR.mkdir()
    settings.ASSISTANT_SIMULE = False
    assert settings.ASSISTANT_CLIENT_REEL_INTERDIT is True
    monkeypatch.delenv(cle_payant.VARIABLE_FICHIER_CLE, raising=False)
    monkeypatch.setattr(services, "_maison_muette_jusqu_a", None)
    memoire = CoffreMemoire()
    monkeypatch.setattr(cle_payant, "_coffre", lambda: memoire)
    return memoire


@pytest.fixture
def faux(monkeypatch):
    module = faux_anthropic.fabriquer()
    monkeypatch.setitem(sys.modules, "anthropic", module)
    return module


def local(heure, minute=0, jour=23):
    return timezone.make_aware(datetime(2026, 11, jour, heure, minute))


def _page(client, url):
    return html_module.unescape(client.get(url).content.decode())


# --- Réglage par défaut et migration ------------------------------------------------------------


def test_le_modele_payant_est_le_reglage_par_defaut():
    assert ParametresIA().fournisseur == Fournisseur.PAYANT
    p = ParametresIA.charger()
    assert p.fournisseur == Fournisseur.PAYANT and p.active is False  # toujours éteint d'office


@pytest.mark.parametrize("allume", [True, False])
def test_migration_passe_au_payant_sans_toucher_l_interrupteur(allume):
    """Avant : la tablette est réglée sur « Modèle de la maison » (état de la migration 0007).
    Après 0008 : modèle payant, interrupteur inchangé. Retour arrière : la maison."""
    module = importlib.import_module(f"apps.assistant.migrations.{MIGRATION}")
    avant = MigrationLoader(connection).project_state(("assistant", "0007_cle_plages_aides")).apps
    Ancien = avant.get_model("assistant", "ParametresIA")
    assert Ancien._meta.get_field("fournisseur").default == "maison"
    Ancien.objects.update_or_create(pk=1, defaults={"fournisseur": "maison", "active": allume,
                                                    "url": "http://192.168.1.134:1234"})
    module.passer_au_payant(avant, None)
    p = ParametresIA.charger()
    assert p.fournisseur == Fournisseur.PAYANT
    assert p.active is allume and p.url == "http://192.168.1.134:1234"
    module.revenir_a_la_maison(registre_django, None)
    p = ParametresIA.charger()
    assert p.fournisseur == Fournisseur.MAISON and p.active is allume


def test_migration_declare_le_nouveau_defaut_et_un_retour_arriere():
    module = importlib.import_module(f"apps.assistant.migrations.{MIGRATION}")
    operations = module.Migration.operations
    assert operations[0].field.default == "payant"
    assert operations[1].reversible
    apres = MigrationLoader(connection).project_state(("assistant", MIGRATION)).apps
    assert apres.get_model("assistant", "ParametresIA")._meta.get_field(
        "fournisseur").default == "payant"


def test_on_peut_revenir_a_la_maison(connecte):
    reponse = connecte.post(reverse("assistant:parametre", args=["fournisseur"]),
                            {"fournisseur": "maison"})
    assert reponse.status_code == 200
    assert ParametresIA.charger().fournisseur == Fournisseur.MAISON


# --- Clé absente : rien ne plante, rien ne part, les demandes attendent ---------------------------


def test_cle_absente_les_demandes_attendent(faux, tache, horloge):
    essais.allumer()  # réglage par défaut : modèle payant ; aucune clé
    courant = services.etat()
    assert courant.actif and courant.attente == f"L'assistant attend sa clé. {PHRASE_CLE}"
    assert not plage.file_ouverte()
    # Ce qu'on attend : la clé, pas une heure (texte repris par les autres écrans).
    assert plage.texte_reprise() == f"L'assistant attend sa clé. {PHRASE_CLE}".rstrip(".")
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    assert demande is not None  # acceptée : elle attend
    simule = ClientIASimule()
    assert services.traiter_file(client=simule) == 0
    demande.refresh_from_db()
    assert demande.statut == "en_attente" and demande.essais == 0
    assert demande.essais_injoignable == 0 and demande.message_erreur == ""
    assert simule.requetes == [] and faux.clients == [] and faux.appels == []
    assert ParametresIA.charger().injoignable_depuis is None  # aucune alerte
    assert rendu.phrase_etat(demande) == (f"« Lire la tâche (test) » : en attente. "
                                          f"L'assistant attend sa clé. {PHRASE_CLE}")
    # La clé est collée : la demande part, sans autre geste.
    cle_payant.enregistrer(CLE)
    assert services.etat().attente == "" and plage.file_ouverte()
    faux.reponses.append(message_json({"libelle": "Lu par le payant"}))
    assert services.traiter_file(client=services.client_payant(bibliotheque=faux)) == 1
    demande.refresh_from_db()
    assert demande.statut == "terminee" and faux.clients[0]["api_key"] == CLE


def test_cle_absente_reessayer_ne_fait_rien_partir(faux, tache, utilisateur):
    essais.allumer()
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    services.relancer(demande, utilisateur)  # geste volontaire
    simule = ClientIASimule()
    assert services.traiter_file(client=simule) == 0
    demande.refresh_from_db()
    assert demande.statut == "en_attente" and demande.essais == 0
    assert simule.requetes == [] and faux.clients == [] and faux.appels == []


def test_cle_absente_l_accueil_le_dit(connecte, faux):
    essais.allumer()
    page = _page(connecte, reverse("socle:accueil"))
    assert PHRASE_CLE in page
    assert reverse("assistant:ecran") + "#assistant-cle" in page
    # Assistant éteint : rien à dire sur l'accueil.
    essais.allumer(active=False)
    assert PHRASE_CLE not in _page(connecte, reverse("socle:accueil"))


def test_cle_absente_a_verifier_le_dit(connecte, faux, tache):
    essais.allumer()
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    page = _page(connecte, reverse("assistant:a_verifier"))
    assert PHRASE_CLE in page and "1 demande attend : rien n'est perdu." in page
    assert 'id="a-verifier-attente-cle"' in page
    assert "hx-trigger=\"every 10s\"" not in page  # pas de rafraîchissement inutile
    assert "ordinateur de la maison" not in page and "18 h" not in page


def test_cle_absente_le_champ_de_la_cle_est_en_evidence(connecte, faux):
    essais.allumer()
    page = _page(connecte, reverse("assistant:ecran"))
    assert 'id="assistant-cle-manquante"' in page and "L'assistant attend sa clé." in page
    assert "assistant-cle-a-coller" in page and 'id="assistant-cle-appel"' in page
    assert "Allumé, mais en attente." in page
    assert "les demandes attendent la clé ; rien n'est envoyé." in page
    cle_payant.enregistrer(CLE)
    page = _page(connecte, reverse("assistant:ecran"))
    assert "assistant-cle-a-coller" not in page and 'id="assistant-cle-manquante"' not in page
    assert CLE not in page


def test_mode_simule_pas_d_attente_de_cle(settings, faux):
    """Démonstration (ORTHO_IA_SIMULEE=1) : aucun appel, la clé n'y sert pas."""
    settings.ASSISTANT_SIMULE = True
    essais.allumer()
    assert services.etat().attente == "" and plage.file_ouverte()


# --- À toute heure, sans rapport avec les heures de la maison ----------------------------------------


@pytest.mark.parametrize("heure", [3, 10, 14, 19, 21])
def test_le_payant_travaille_a_toute_heure(faux, coffre, horloge, tache, heure):
    coffre.ecrire(cle_payant.NOM_COFFRE, CLE)
    essais.allumer(a_toute_heure=False)  # heures de la maison : 18 h – 20 h et 23 h – 6 h
    horloge.instant = local(heure)
    assert plage.file_ouverte() and plage.texte_reprise() == ""
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    faux.reponses.append(message_json({"libelle": "Lu"}))
    assert services.traiter_file(client=services.client_payant(bibliotheque=faux)) == 1


def test_ecran_payant_ne_parle_pas_des_heures_de_la_maison(connecte, faux, coffre, horloge):
    coffre.ecrire(cle_payant.NOM_COFFRE, CLE)
    horloge.instant = local(10)
    essais.allumer(a_toute_heure=False)
    etat = _page(connecte, reverse("assistant:ecran") + "?fragment=etat")
    assert "à toute heure (modèle payant)" in etat
    for interdit in ("18 h", "20 h", "ordinateur de la maison", "en pause"):
        assert interdit not in etat
    assert "l'assistant traite les demandes une par une, dès qu'elles arrivent." in etat
    page = _page(connecte, reverse("assistant:ecran"))
    # Les réglages des heures restent visibles, marqués comme réservés à la maison.
    assert "Heures de travail du modèle de la maison" in page
    assert "Ces heures ne servent qu'au modèle de la maison." in page
    assert 'name="heure_debut"' in page and 'name="heure_debut_2"' in page
    assert "de 18 h à 20 h et de 23 h à 6 h" not in page
    assert "Ordinateur de la maison (ne sert pas au modèle payant)" in page


# --- Pas d'Internet : on attend sans alarme, on reprend seul --------------------------------------


def test_pas_d_internet_attend_puis_reprend_seul(connecte, faux, coffre, horloge, tache):
    coffre.ecrire(cle_payant.NOM_COFFRE, CLE)
    essais.allumer()
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    client = services.client_payant(bibliotheque=faux)
    faux.reponses.append(faux.APIConnectionError("réseau coupé (essai)"))
    assert services.traiter_file(client=client) == 1
    demande.refresh_from_db()
    assert demande.statut == "en_attente" and demande.essais == 0
    assert demande.message_erreur == ("Pas d'Internet pour l'instant : l'assistant réessaiera "
                                      "tout seul, rien n'est perdu.")
    assert ParametresIA.charger().injoignable_depuis is not None
    page = _page(connecte, reverse("assistant:a_verifier"))
    assert ("Pas d'Internet pour l'instant : l'assistant reprendra tout seul dès que la "
            "tablette aura de nouveau Internet. 1 demande attend.") in page
    assert "Demandes en échec" not in page and "réseau de la maison" not in page
    etat = _page(connecte, reverse("assistant:ecran") + "?fragment=etat")
    assert "pas d'Internet depuis" in etat and "ne répond pas" not in etat
    # Rien ne repart avant le nouvel essai discret…
    assert services.traiter_file(client=client) == 0
    # … puis tout seul, sans geste, quand Internet revient.
    horloge.avancer(minutes=2)
    faux.reponses.append(message_json({"libelle": "Lu au retour d'Internet"}))
    assert services.traiter_file(client=client) == 1
    demande.refresh_from_db()
    assert demande.statut == "terminee"
    assert ParametresIA.charger().injoignable_depuis is None


# --- Transparence -----------------------------------------------------------------------------------


def test_transparence_et_compteur_en_mode_payant(connecte, faux):
    page = _page(connecte, reverse("assistant:ecran"))
    assert f"Modèle payant : {TRANSPARENCE}" in page
    assert 'id="assistant-cout-mois"' in page and "Aucune lecture par le modèle payant." in page
    ParametresIA.objects.update_or_create(pk=1, defaults={"fournisseur": Fournisseur.MAISON})
    page = _page(connecte, reverse("assistant:ecran"))
    assert 'id="assistant-transparence"' not in page
    assert 'id="assistant-cle-manquante"' not in page
