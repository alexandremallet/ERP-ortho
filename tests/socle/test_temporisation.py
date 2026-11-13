"""Temporisation après des mots de passe faux : connexion, déverrouillage, changement de
mot de passe (brief §10). Horloge simulée, aucun `sleep`."""
from datetime import datetime, timedelta, timezone as tz

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from apps.socle import temporisation
from apps.socle.models import CompteurEchecs, Journal, ParametresCabinet

from .conftest import MOT_DE_PASSE, Horloge

pytestmark = pytest.mark.django_db

FAUX = "pas-le-bon-mot-de-passe"


@pytest.fixture
def temps(monkeypatch):
    """Une seule horloge pour le verrouillage et la temporisation."""
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.middleware.maintenant", h)
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


def _essai(client, nom, mdp):
    return client.post("/connexion/", {"username": nom, "password": mdp})


# --- Règle pure ----------------------------------------------------------------------------

def test_delais_croissants_et_plafonnes():
    assert [temporisation.delai_pour(n, 5) for n in range(1, 5)] == [0, 0, 0, 0]
    assert [temporisation.delai_pour(n, 5) for n in range(5, 11)] == [30, 60, 120, 240, 480, 900]
    assert temporisation.delai_pour(11, 5) == 900
    assert temporisation.delai_pour(10_000, 5) == 900  # jamais au-delà de 15 min


def test_duree_lisible():
    assert temporisation.duree_lisible(30) == "30 s"
    assert temporisation.duree_lisible(60) == "1 min"
    assert temporisation.duree_lisible(90) == "1 min 30 s"
    assert temporisation.duree_lisible(900) == "15 min"


# --- Connexion -----------------------------------------------------------------------------

def test_sous_le_seuil_aucune_attente(client, utilisateur, temps):
    for _ in range(4):
        reponse = _essai(client, utilisateur.username, FAUX)
        assert reponse.status_code == 200
        assert "nouvel essai possible" not in reponse.content.decode()
    assert _essai(client, utilisateur.username, MOT_DE_PASSE).status_code == 302


def test_au_seuil_attente_affichee_et_bon_mot_de_passe_refuse(client, utilisateur, temps):
    for _ in range(4):
        _essai(client, utilisateur.username, FAUX)
    cinquieme = _essai(client, utilisateur.username, FAUX)
    assert "nouvel essai possible dans 30 s" in cinquieme.content.decode()
    # Pendant l'attente, même le bon mot de passe n'est pas vérifié.
    pendant = _essai(client, utilisateur.username, MOT_DE_PASSE)
    assert pendant.status_code == 429
    assert "_auth_user_id" not in client.session
    assert "nouvel essai possible dans 30 s" in pendant.content.decode()
    temps.avancer(seconds=10)
    assert "dans 20 s" in _essai(client, utilisateur.username, MOT_DE_PASSE).content.decode()
    temps.avancer(seconds=21)
    assert _essai(client, utilisateur.username, MOT_DE_PASSE).status_code == 302


def test_attente_double_a_chaque_echec_puis_plafond(client, utilisateur, temps):
    attendues = [30, 60, 120, 240, 480, 900, 900]
    for _ in range(4):
        _essai(client, utilisateur.username, FAUX)
    for attendue in attendues:
        _essai(client, utilisateur.username, FAUX)
        compteur = CompteurEchecs.objects.get(cle=f"compte:{utilisateur.pk}")
        assert compteur.attente_jusqu_a - temps.instant == timedelta(seconds=attendue)
        temps.avancer(seconds=attendue)  # l'attente écoulée, un nouvel essai est permis
    # Jamais de blocage définitif : après la plus longue attente, le bon mot de passe passe.
    assert _essai(client, utilisateur.username, MOT_DE_PASSE).status_code == 302


def test_connexion_reussie_remet_a_zero(client, utilisateur, temps):
    for _ in range(5):
        _essai(client, utilisateur.username, FAUX)
    temps.avancer(seconds=31)
    assert _essai(client, utilisateur.username, MOT_DE_PASSE).status_code == 302
    assert set(CompteurEchecs.objects.values_list("echecs", flat=True)) == {0}
    client.post("/deconnexion/")
    for _ in range(4):
        _essai(client, utilisateur.username, FAUX)
    assert temporisation.attente(utilisateur).secondes == 0


def test_essai_pendant_l_attente_n_aggrave_rien(client, utilisateur, temps):
    for _ in range(5):
        _essai(client, utilisateur.username, FAUX)
    for _ in range(10):
        _essai(client, utilisateur.username, FAUX)  # refusés sans être comptés
    assert CompteurEchecs.objects.get(cle=f"compte:{utilisateur.pk}").echecs == 5


def test_chaque_mise_en_attente_tracee_sans_le_nom_saisi(client, utilisateur, temps):
    for _ in range(5):
        _essai(client, utilisateur.username, FAUX)
    entree = Journal.objects.get(action="connexion_temporisee", detail__portee="compte")
    assert entree.utilisateur == utilisateur
    assert entree.detail["attente_s"] == 30 and entree.detail["ecran"] == "connexion"
    _essai(client, "nom-tape-au-hasard", FAUX)
    textes = [str(e.detail) for e in Journal.objects.all()]
    assert not any("nom-tape-au-hasard" in t or FAUX in t for t in textes)
    assert not CompteurEchecs.objects.filter(cle__contains="hasard").exists()


def test_compteur_global_au_poste(client, utilisateur, temps):
    """Changer de nom à chaque essai ne contourne pas la temporisation."""
    autre = get_user_model().objects.create_user(username="gestion-fictive", password=MOT_DE_PASSE)
    autre.groups.add(Group.objects.get(name="Gestionnaire"))
    for i in range(10):  # seuil du poste : 2 × 5
        _essai(client, f"inconnu-{i}" if i % 2 else autre.username, FAUX)
    reponse = _essai(client, utilisateur.username, MOT_DE_PASSE)
    assert reponse.status_code == 429  # le poste entier attend, y compris ce compte
    assert Journal.objects.filter(action="connexion_temporisee", detail__portee="poste").exists()
    temps.avancer(seconds=31)
    assert _essai(client, utilisateur.username, MOT_DE_PASSE).status_code == 302


def test_nom_sans_casse_meme_compteur(client, utilisateur, temps):
    for i in range(5):
        _essai(client, utilisateur.username.upper() if i % 2 else utilisateur.username, FAUX)
    assert temporisation.attente(utilisateur).secondes == 30


def test_seuil_parametrable(client, utilisateur, temps):
    parametres = ParametresCabinet.charger()
    parametres.seuil_echecs_connexion = 3
    parametres.save()
    for _ in range(3):
        _essai(client, utilisateur.username, FAUX)
    assert temporisation.attente(utilisateur).secondes == 30


def test_echecs_anciens_oublies(client, utilisateur, temps):
    for _ in range(4):
        _essai(client, utilisateur.username, FAUX)
    temps.avancer(hours=25)
    _essai(client, utilisateur.username, FAUX)
    assert temporisation.attente(utilisateur).secondes == 0


def test_connexion_de_l_administration_django_fermee(connecte, utilisateur, temps):
    """Elle authentifierait sans temporisation : la seule connexion est celle du socle."""
    get_user_model().objects.create_superuser(username="admin-fictive", email="",
                                              password=MOT_DE_PASSE)
    for _ in range(3):
        reponse = connecte.post("/admin/login/", {"username": "admin-fictive",
                                                  "password": MOT_DE_PASSE})
        assert reponse.status_code == 403
    assert int(connecte.session["_auth_user_id"]) == utilisateur.pk
    assert connecte.get("/admin/login/").status_code == 403


# --- Déverrouillage et changement de mot de passe ------------------------------------------

def test_deverrouillage_temporise_sans_deconnecter(connecte, utilisateur, temps):
    connecte.post("/verrouiller/")
    for _ in range(5):
        reponse = connecte.post("/verrouille/", {"mot_de_passe": FAUX})
    assert "nouvel essai possible dans 30 s" in reponse.content.decode()
    bloque = connecte.post("/verrouille/", {"mot_de_passe": MOT_DE_PASSE, "next": "/journal/"})
    assert bloque.status_code == 429
    assert connecte.get("/")["Location"].startswith("/verrouille/")
    assert "_auth_user_id" in connecte.session  # la session reste ouverte, verrouillée
    assert Journal.objects.filter(action="connexion_temporisee",
                                  detail__ecran="deverrouillage").exists()
    temps.avancer(seconds=30)
    bon = connecte.post("/verrouille/", {"mot_de_passe": MOT_DE_PASSE, "next": "/journal/"})
    assert bon["Location"] == "/journal/"
    assert set(CompteurEchecs.objects.values_list("echecs", flat=True)) == {0}


def test_ancien_mot_de_passe_faux_compte_comme_echec(connecte, utilisateur, temps):
    for _ in range(5):
        reponse = connecte.post("/mot-de-passe/", {"ancien": FAUX, "mot_de_passe": "Nouveau-fictif-2026x",
                                                   "confirmation": "Nouveau-fictif-2026x"})
    assert "nouvel essai possible" in reponse.content.decode()
    utilisateur.refresh_from_db()
    assert utilisateur.check_password(MOT_DE_PASSE)
