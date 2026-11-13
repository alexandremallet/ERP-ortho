"""Mode sans mot de passe (décision de l'utilisatrice du 13/11/2026, Q10) : la session du
compte local « cabinet » s'ouvre d'office ; le mot de passe s'active dans les paramètres."""
import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.socle.models import Journal, ParametresCabinet, Tache

from .conftest import MOT_DE_PASSE

pytestmark = pytest.mark.django_db


@pytest.fixture
def direct(settings):
    settings.FORCER_MOT_DE_PASSE = False
    ParametresCabinet.charger()  # la ligne unique des paramètres, éditable en ligne
    return Client()


def _cabinet():
    return get_user_model().objects.get(username="cabinet")


def test_l_accueil_s_ouvre_directement(direct):
    reponse = direct.get("/")
    assert reponse.status_code == 200
    compte = _cabinet()
    assert not compte.has_usable_password() and compte.is_superuser
    assert int(direct.session["_auth_user_id"]) == compte.pk
    html = reponse.content.decode()
    assert "data-verrouillage-minutes" not in html  # aucun minuteur côté navigateur
    assert Journal.objects.filter(action="connexion", utilisateur=compte,
                                  detail__mode="sans_mot_de_passe").count() == 1
    direct.get("/taches/")
    assert Journal.objects.filter(action="connexion").count() == 1  # une fois par session


def test_aucune_redirection_vers_la_connexion(direct):
    for url in ("/", "/taches/", "/parametres/", "/journal/", "/connexion/",
                "/premier-compte/", "/verrouille/"):
        reponse = direct.get(url)
        assert reponse.status_code in (200, 302), url
        if reponse.status_code == 302:
            assert not reponse["Location"].startswith(("/connexion/", "/premier-compte/",
                                                       "/verrouille/")), url


def test_une_action_est_journalisee_avec_le_compte_local(direct):
    direct.post("/taches/ajouter/", {"libelle": "Tâche fictive"})
    tache = Tache.objects.get(libelle="Tâche fictive")
    entree = Journal.objects.get(action="tache_ouverte", objet_id=tache.pk)
    assert entree.utilisateur == _cabinet()


def test_htmx_et_telechargements_passent(direct):
    reponse = direct.post("/edition/socle/parametrescabinet/1/nom/", {"nom": "Fictive"},
                          HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert ParametresCabinet.charger().nom == "Fictive"
    from django.urls import reverse

    telechargement = direct.get(reverse("paiements:export_encaissements"))
    assert telechargement.status_code == 200
    assert telechargement["Content-Disposition"].startswith("attachment")


def test_pas_de_verrouillage_apres_inactivite(direct, monkeypatch):
    from datetime import timedelta

    from apps.socle import horloge

    debut = horloge.maintenant()
    monkeypatch.setattr("apps.socle.middleware.maintenant", lambda: debut)
    direct.get("/")
    monkeypatch.setattr("apps.socle.middleware.maintenant", lambda: debut + timedelta(hours=5))
    assert direct.get("/").status_code == 200


def test_verrouiller_et_comptes_expliquent_comment_activer_le_mot_de_passe(direct):
    direct.get("/")
    reponse = direct.post("/verrouiller/", follow=True)
    assert reponse.status_code == 200
    assert "Demander un mot de passe à l&#x27;ouverture" in reponse.content.decode() \
        or "Demander un mot de passe à l'ouverture" in reponse.content.decode()
    assert direct.get("/").status_code == 200  # rien n'est verrouillé
    page = direct.get("/comptes/").content.decode()
    assert "Windows + L" in page and "Créer un compte" not in page
    assert "Windows + L" in direct.get("/mot-de-passe/").content.decode()
    avant = get_user_model().objects.count()
    direct.post("/comptes/creer/", {"nom": "x", "role": "Orthophoniste",
                                    "mot_de_passe": MOT_DE_PASSE, "confirmation": MOT_DE_PASSE})
    assert get_user_model().objects.count() == avant


def test_parametre_editable_avec_aide(direct):
    html = direct.get("/parametres/").content.decode()
    assert "Demander un mot de passe à l&#x27;ouverture" in html
    assert "session Windows" in html


def _activer(client, valeur: bool):
    donnees = {"mot_de_passe_exige": "on"} if valeur else {}
    reponse = client.post("/edition/socle/parametrescabinet/1/mot_de_passe_exige/", donnees,
                          HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert ParametresCabinet.charger().mot_de_passe_exige is valeur


def test_activation_definition_du_mot_de_passe_puis_connexion_exigee(direct):
    direct.get("/")
    _activer(direct, True)
    # Aucun compte n'a de mot de passe : l'écran suivant le fait définir.
    reponse = direct.get("/taches/")
    assert reponse["Location"] == "/premier-compte/"
    page = direct.get("/premier-compte/")
    assert page.status_code == 200 and "Définir le mot de passe" in page.content.decode()
    reponse = direct.post("/premier-compte/", {"nom": "ortho-fictive", "role": "Orthophoniste",
                                               "mot_de_passe": MOT_DE_PASSE,
                                               "confirmation": MOT_DE_PASSE})
    assert reponse.status_code == 302 and reponse["Location"] == "/"
    compte = get_user_model().objects.get(username="ortho-fictive")
    assert compte.check_password(MOT_DE_PASSE) and compte.is_superuser
    assert get_user_model().objects.count() == 1  # le compte local a reçu ce nom
    assert direct.get("/").status_code == 200  # toujours connectée
    assert Journal.objects.filter(action="mot_de_passe_defini").exists()

    # Désormais, une autre session doit se connecter.
    autre = Client()
    assert autre.get("/")["Location"].startswith("/connexion/")
    assert autre.post("/connexion/", {"username": "ortho-fictive",
                                      "password": MOT_DE_PASSE}).status_code == 302
    # Et le verrouillage fonctionne.
    assert direct.post("/verrouiller/")["Location"].startswith("/verrouille/")


def test_activation_sans_session_ouverte_n_enferme_pas_dehors(direct):
    direct.get("/")
    _activer(direct, True)
    neuf = Client()  # navigateur fermé et rouvert : plus de session
    assert neuf.get("/")["Location"] == "/premier-compte/"
    reponse = neuf.post("/premier-compte/", {"nom": "cabinet", "role": "Gestionnaire",
                                             "mot_de_passe": MOT_DE_PASSE,
                                             "confirmation": MOT_DE_PASSE})
    assert reponse["Location"] == "/"
    assert _cabinet().check_password(MOT_DE_PASSE)


def test_desactivation_retour_au_mode_direct(direct, settings):
    direct.get("/")
    _activer(direct, True)
    direct.post("/premier-compte/", {"nom": "ortho-fictive", "role": "Orthophoniste",
                                     "mot_de_passe": MOT_DE_PASSE, "confirmation": MOT_DE_PASSE})
    _activer(direct, False)
    neuf = Client()
    assert neuf.get("/").status_code == 200  # ouverture directe, sans connexion
    assert get_user_model().objects.filter(username="cabinet").exists()


def test_session_sans_mot_de_passe_fermee_quand_il_devient_exige(direct, settings):
    """Un compte avec mot de passe existe déjà : la session du compte local se ferme."""
    direct.get("/")
    compte = get_user_model().objects.create_user(username="ortho-fictive",
                                                  password=MOT_DE_PASSE)
    assert compte.has_usable_password()
    settings.FORCER_MOT_DE_PASSE = True
    assert direct.get("/")["Location"].startswith("/connexion/")
    assert "_auth_user_id" not in direct.session
