"""Écran Sauvegarde : session exigée, destination (dossiers Google Drive proposés), mot de
passe jamais réaffiché ni journalisé, « Sauvegarder maintenant ». CoffreMemoire partout ;
aucun vrai dossier Google Drive : la détection est remplacée par un dossier temporaire."""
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
def sans_google_drive(monkeypatch):
    drives = []
    monkeypatch.setattr(views, "_dossiers_google_drive", lambda: list(drives))
    return drives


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
    assert "non défini" in page
    assert "sans ce mot de passe, les sauvegardes sont illisibles : notez-le hors du poste" \
        in page.lower()
    assert "manage.py restaurer FICHIER --vers DOSSIER" in page
    assert "Sauvegarder maintenant" in page
    # Une seule ligne sur le chiffrement, et la façon d'ouvrir à la main sans le logiciel.
    assert page.count("Le fichier est chiffré avant d'être déposé : sans le mot de passe, "
                      "personne ne peut le lire.") == 1
    assert "7-Zip" in page and "sauvegarde.zip" in page
    assert 'id="google-drive"' not in page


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
    assert entree.detail == {"meme_disque": True, "google_drive": False}


def test_phrase_trop_courte_refusee(connecte, coffre):
    courte = "court-fictif"[:11]
    reponse = connecte.post(reverse("sauvegarde:phrase"), {"phrase": courte, "confirmation": courte})
    page = reponse.content.decode()
    assert "Mot de passe trop court" in page and courte not in page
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
    assert "Mot de passe : <strong>défini</strong>" in page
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
    assert fichier.suffix == ".zip"
    assert "Sauvegarde réussie" in page and fichier.name in page
    assert phrase not in page and phrase not in _journal_brut()
    assert service.lire_etat(service_dossier()).dernier_fichier == fichier.name


def test_sauvegarder_maintenant_sans_phrase(connecte, coffre, destination):
    connecte.post(reverse("sauvegarde:destination"), {"chemin": str(destination)})
    page = connecte.post(reverse("sauvegarde:maintenant"), follow=True).content.decode()
    assert "Sauvegarde non faite" in page and "pas défini dans le gestionnaire" in page
    assert list(destination.iterdir()) == []


def test_avertissement_de_l_accueil_pointe_vers_l_ecran():
    avertissement = controles.sauvegarde_en_retard()
    assert avertissement.niveau == "alerte" and avertissement.url == reverse("sauvegarde:ecran")


def test_mot_de_passe_accentue_refuse(connecte, coffre):
    accentue = "mot de passe fictif très long"
    page = connecte.post(reverse("sauvegarde:phrase"),
                         {"phrase": accentue, "confirmation": accentue}).content.decode()
    assert "lettres sans accent" in page and accentue not in page
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None


def test_ancien_mot_de_passe_accentue_signale_sans_etre_affiche(connecte, coffre):
    ancien = "ancienne phrase fictive accentuée"
    coffre.ecrire(NOM_PHRASE_SAUVEGARDE, ancien)
    page = connecte.get(reverse("sauvegarde:ecran")).content.decode()
    assert "lettres accentuées que certains logiciels lisent mal" in page
    assert ancien not in page


def test_dossier_google_drive_propose_puis_choisi(connecte, coffre, sans_google_drive, tmp_path):
    mon_drive = tmp_path / "lecteur-G" / "Mon Drive"
    mon_drive.mkdir(parents=True)
    sans_google_drive.append(mon_drive)
    cible = mon_drive / views.NOM_DOSSIER_DRIVE

    page = connecte.get(reverse("sauvegarde:ecran")).content.decode()
    assert 'id="google-drive"' in page and f"Utiliser {cible}" in page

    page = connecte.post(reverse("sauvegarde:google_drive"), {"racine": str(mon_drive)},
                         follow=True).content.decode()
    assert cible.is_dir()
    assert service.lire_etat(service_dossier()).destination == cible
    assert "Dossier de destination enregistré" in page and "(Google Drive)" in page
    assert "même disque que les données" not in page  # Google Drive : pas d'alerte
    assert f"Déjà choisi : {cible}" in page
    assert Journal.objects.get(action="sauvegarde_destination").detail == {
        "meme_disque": False, "google_drive": True}

    # Un second choix ne casse rien (dossier déjà là) ; une sauvegarde y part.
    connecte.post(reverse("sauvegarde:google_drive"), {"racine": str(mon_drive)})
    coffre.ecrire(NOM_PHRASE_SAUVEGARDE, "mot de passe fictif tres long !")
    connecte.post(reverse("sauvegarde:maintenant"))
    (fichier,) = cible.iterdir()
    assert fichier.name.startswith("ortho-sauvegarde-") and fichier.suffix == ".zip"


def test_google_drive_refuse_un_dossier_non_detecte(connecte, coffre, sans_google_drive, tmp_path):
    autre = tmp_path / "pas-un-drive"
    autre.mkdir()
    page = connecte.post(reverse("sauvegarde:google_drive"), {"racine": str(autre)},
                         follow=True).content.decode()
    assert "plus disponible" in page
    assert list(autre.iterdir()) == []
    assert service.lire_etat(service_dossier()).destination is None


def test_dossier_google_drive_saisi_a_la_main_accepte(connecte, coffre, tmp_path):
    r"""Un dossier de Google Drive pour ordinateur (« G:\Mon Drive\… », ou « Mon Drive » en
    miroir sur le disque du poste) est un choix normal : accepté, sans alerte."""
    dossier = tmp_path / "Mon Drive" / "Sauvegardes"
    dossier.mkdir(parents=True)
    page = connecte.post(reverse("sauvegarde:destination"), {"chemin": str(dossier)},
                         follow=True).content.decode()
    assert service.lire_etat(service_dossier()).destination == dossier
    assert "même disque que les données" not in page and "(Google Drive)" in page
