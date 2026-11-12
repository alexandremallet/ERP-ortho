"""Écran Sauvegarde : session exigée, destination, phrase secrète jamais réaffichée ni
journalisée, « Sauvegarder maintenant ». CoffreMemoire partout."""
import json

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.sauvegarde import automatique, controles, service, views
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, CoffreMemoire
from apps.socle.models import Journal

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"
NOUVELLE = "phrase fictive toute neuve, assez longue"

pytestmark = pytest.mark.django_db


@pytest.fixture
def utilisateur():
    compte = get_user_model().objects.create_user(username="gestion-fictive", password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Gestionnaire"))
    return compte


@pytest.fixture
def connecte(client, utilisateur):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    return client


@pytest.fixture
def coffre(monkeypatch):
    c = CoffreMemoire()
    monkeypatch.setattr(views, "_coffre", lambda: c)
    return c


@pytest.fixture(autouse=True)
def environnement(donnees, monkeypatch, settings):
    settings.DATA_DIR = donnees["dossier"]
    monkeypatch.setattr(automatique, "chemins",
                        lambda: (donnees["base"], donnees["documents"], donnees["dossier"]))
    return donnees


def _journal_brut() -> str:
    return json.dumps(list(Journal.objects.values("action", "detail")), ensure_ascii=False)


def test_session_exigee(client, utilisateur, coffre, destination):
    for methode, nom, donnees in (("get", "ecran", None),
                                  ("post", "destination", {"chemin": str(destination)}),
                                  ("post", "phrase", {"phrase": NOUVELLE, "confirmation": NOUVELLE}),
                                  ("post", "maintenant", {})):
        reponse = getattr(client, methode)(reverse(f"sauvegarde:{nom}"), donnees)
        assert reponse.status_code == 302 and reverse("socle:connexion") in reponse["Location"]
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None
    assert service.lire_etat(service_dossier()).destination is None


def service_dossier():
    from django.conf import settings
    return settings.DATA_DIR


def test_ecran_initial(connecte, coffre):
    page = connecte.get(reverse("sauvegarde:ecran")).content.decode()
    assert "Aucune sauvegarde n'a encore réussi" in page
    assert "non définie" in page
    assert "sans cette phrase, les sauvegardes sont illisibles : notez-la hors du poste".lower() \
        in page.lower()
    assert "manage.py restaurer FICHIER --vers DOSSIER" in page
    assert "Sauvegarder maintenant" in page


def test_dossier_absent_refuse(connecte, coffre, tmp_path):
    absent = tmp_path / "support-absent"
    reponse = connecte.post(reverse("sauvegarde:destination"), {"chemin": str(absent)})
    assert reponse.status_code == 200
    assert "Dossier introuvable" in reponse.content.decode()
    assert not absent.exists()
    assert service.lire_etat(service_dossier()).destination is None


def test_chemin_relatif_refuse(connecte, coffre):
    reponse = connecte.post(reverse("sauvegarde:destination"), {"chemin": "Sauvegardes"})
    assert "chemin complet" in reponse.content.decode()


def test_dossier_memorise_avec_avertissement_meme_disque(connecte, coffre, destination):
    reponse = connecte.post(reverse("sauvegarde:destination"), {"chemin": str(destination)},
                            follow=True)
    page = reponse.content.decode()
    assert service.lire_etat(service_dossier()).destination == destination
    assert "Dossier de destination enregistré" in page
    # tmp_path : même disque que le dossier des données fictif.
    assert "même disque que les données" in page
    entree = Journal.objects.get(action="sauvegarde_destination")
    assert entree.detail == {"meme_disque": True}


def test_phrase_trop_courte_refusee(connecte, coffre):
    courte = "court-fictif"[:11]
    reponse = connecte.post(reverse("sauvegarde:phrase"), {"phrase": courte, "confirmation": courte})
    page = reponse.content.decode()
    assert "Phrase trop courte" in page and courte not in page
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None


def test_saisies_differentes_refusees(connecte, coffre):
    reponse = connecte.post(reverse("sauvegarde:phrase"),
                            {"phrase": NOUVELLE, "confirmation": NOUVELLE + "x"})
    page = reponse.content.decode()
    assert "Les deux saisies diffèrent" in page and NOUVELLE not in page
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None


def test_phrase_rangee_jamais_reaffichee_ni_journalisee(connecte, coffre, caplog):
    reponse = connecte.post(reverse("sauvegarde:phrase"),
                            {"phrase": NOUVELLE, "confirmation": NOUVELLE}, follow=True)
    page = reponse.content.decode()
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) == NOUVELLE
    assert NOUVELLE not in page
    assert "Phrase secrète : <strong>définie</strong>" in page
    assert NOUVELLE not in _journal_brut() and NOUVELLE not in caplog.text
    assert Journal.objects.get(action="sauvegarde_phrase_definie").detail == {"remplacement": False}
    # Une seconde définition prévient que les anciennes sauvegardes gardent l'ancienne phrase.
    autre = NOUVELLE + " bis"
    page = connecte.post(reverse("sauvegarde:phrase"), {"phrase": autre, "confirmation": autre},
                         follow=True).content.decode()
    assert "ancienne" in page and autre not in page


def test_sauvegarder_maintenant(connecte, coffre, destination, phrase):
    coffre.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
    connecte.post(reverse("sauvegarde:destination"), {"chemin": str(destination)})
    page = connecte.post(reverse("sauvegarde:maintenant"), follow=True).content.decode()
    (fichier,) = destination.iterdir()
    assert fichier.suffix == ".orthosav"
    assert "Sauvegarde réussie" in page and fichier.name in page
    assert phrase not in page and phrase not in _journal_brut()
    assert service.lire_etat(service_dossier()).dernier_fichier == fichier.name


def test_sauvegarder_maintenant_sans_phrase(connecte, coffre, destination):
    connecte.post(reverse("sauvegarde:destination"), {"chemin": str(destination)})
    page = connecte.post(reverse("sauvegarde:maintenant"), follow=True).content.decode()
    assert "Sauvegarde non faite" in page and "pas définie dans le gestionnaire" in page
    assert list(destination.iterdir()) == []


def test_avertissement_de_l_accueil_pointe_vers_l_ecran():
    avertissement = controles.sauvegarde_en_retard()
    assert avertissement.niveau == "alerte" and avertissement.url == reverse("sauvegarde:ecran")
