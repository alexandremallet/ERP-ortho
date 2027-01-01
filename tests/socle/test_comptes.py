"""Premier compte, connexion, verrouillage après inactivité (brief §10)."""
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from apps.socle.models import Journal, ParametresCabinet

from .conftest import MOT_DE_PASSE

pytestmark = pytest.mark.django_db


def test_groupes_crees_par_migration():
    assert set(Group.objects.values_list("name", flat=True)) >= {"Orthophoniste", "Gestionnaire"}


# --- Premier compte ------------------------------------------------------------

def test_sans_utilisateur_toute_url_mene_au_premier_compte(client):
    for url in ("/", "/parametres/", "/connexion/", "/admin/"):
        reponse = client.get(url)
        assert reponse.status_code == 302, url
        assert reponse["Location"] == "/premier-compte/"
    assert client.get("/premier-compte/").status_code == 200


def test_sans_utilisateur_requete_htmx_recoit_401(client):
    reponse = client.post("/edition/socle/parametrescabinet/1/nom/", HTTP_HX_REQUEST="true")
    assert reponse.status_code == 401
    assert reponse["HX-Redirect"] == "/premier-compte/"


def test_premier_compte_cree_puis_ecran_ferme(client):
    reponse = client.post("/premier-compte/", {
        "nom": "gestion-fictive", "role": "Gestionnaire",
        "mot_de_passe": MOT_DE_PASSE, "confirmation": MOT_DE_PASSE,
    })
    assert reponse.status_code == 302 and reponse["Location"] == "/"
    compte = get_user_model().objects.get()
    assert compte.groups.filter(name="Gestionnaire").exists()
    assert client.get("/").status_code == 200  # connecté d'emblée
    assert Journal.objects.filter(action="premier_compte").exists()

    autre = client.__class__()
    assert autre.get("/premier-compte/")["Location"] == "/connexion/"
    autre.post("/premier-compte/", {
        "nom": "intrus", "role": "Gestionnaire",
        "mot_de_passe": MOT_DE_PASSE, "confirmation": MOT_DE_PASSE,
    })
    assert get_user_model().objects.count() == 1


def test_premier_compte_refuse_un_mot_de_passe_faible(client):
    reponse = client.post("/premier-compte/", {
        "nom": "gestion-fictive", "role": "Gestionnaire",
        "mot_de_passe": "court", "confirmation": "court",
    })
    assert reponse.status_code == 200
    assert not get_user_model().objects.exists()


def test_premier_compte_refuse_deux_mots_de_passe_differents(client):
    client.post("/premier-compte/", {
        "nom": "gestion-fictive", "role": "Orthophoniste",
        "mot_de_passe": MOT_DE_PASSE, "confirmation": MOT_DE_PASSE + "x",
    })
    assert not get_user_model().objects.exists()


# --- Connexion -------------------------------------------------------------------

def test_page_protegee_sans_session_mene_a_la_connexion(client, utilisateur):
    reponse = client.get("/parametres/")
    assert reponse.status_code == 302
    assert reponse["Location"] == "/connexion/?next=%2Fparametres%2F"


def test_mauvais_mot_de_passe_refuse(client, utilisateur):
    reponse = client.post("/connexion/", {"username": utilisateur.username,
                                          "password": "pas-le-bon-mot"})
    assert reponse.status_code == 200
    assert "_auth_user_id" not in client.session
    assert client.get("/parametres/").status_code == 302
    assert Journal.objects.filter(action="connexion_echec").exists()


def test_connexion_renvoie_a_la_page_demandee_et_trace(client, utilisateur):
    reponse = client.post("/connexion/", {"username": utilisateur.username,
                                          "password": MOT_DE_PASSE, "next": "/journal/"})
    assert reponse["Location"] == "/journal/"
    assert Journal.objects.filter(action="connexion", utilisateur=utilisateur).exists()


def test_connexion_refuse_un_next_externe(client, utilisateur):
    reponse = client.post("/connexion/", {"username": utilisateur.username,
                                          "password": MOT_DE_PASSE,
                                          "next": "https://exemple.invalid/piege"})
    assert reponse["Location"] == "/dossiers/"  # refonte D141 : entrée du logiciel


def test_fichiers_statiques_libres(client, utilisateur):
    from django.conf import settings
    url = "/" + settings.STATIC_URL.lstrip("/") + "css/socle.css"
    reponse = client.get(url)
    assert reponse.status_code == 200, url


def test_deconnexion(connecte):
    assert connecte.post("/deconnexion/")["Location"] == "/connexion/"
    assert connecte.get("/")["Location"].startswith("/connexion/")


# --- Verrouillage ---------------------------------------------------------------------

def test_verrouillage_apres_inactivite_puis_retour_a_la_page(connecte, horloge):
    assert connecte.get("/parametres/").status_code == 200
    horloge.avancer(minutes=16)  # défaut : 15 minutes
    reponse = connecte.get("/parametres/")
    assert reponse.status_code == 302
    assert reponse["Location"] == "/verrouille/?next=%2Fparametres%2F"
    # Tout reste fermé tant que le mot de passe n'est pas ressaisi.
    assert connecte.get("/journal/")["Location"].startswith("/verrouille/")
    assert Journal.objects.filter(action="verrouillage").exists()

    page = connecte.get("/verrouille/?next=%2Fparametres%2F")
    assert page.status_code == 200
    mauvais = connecte.post("/verrouille/?next=%2Fparametres%2F",
                            {"mot_de_passe": "pas-le-bon-mot", "next": "/parametres/"})
    assert mauvais.status_code == 200
    assert connecte.get("/journal/")["Location"].startswith("/verrouille/")

    bon = connecte.post("/verrouille/?next=%2Fparametres%2F",
                        {"mot_de_passe": MOT_DE_PASSE, "next": "/parametres/"})
    assert bon["Location"] == "/parametres/"
    assert connecte.get("/parametres/").status_code == 200
    assert Journal.objects.filter(action="deverrouillage").exists()


def test_activite_reguliere_ne_verrouille_pas(connecte, horloge):
    for _ in range(4):
        assert connecte.get("/").status_code == 200
        horloge.avancer(minutes=10)
    assert connecte.get("/").status_code == 200


def test_delai_lu_dans_les_parametres_du_cabinet(connecte, horloge):
    parametres = ParametresCabinet.charger()
    parametres.verrouillage_minutes = 5
    parametres.save()
    connecte.get("/")
    horloge.avancer(minutes=4)
    assert connecte.get("/").status_code == 200
    horloge.avancer(minutes=6)
    assert connecte.get("/")["Location"].startswith("/verrouille/")


def test_requete_htmx_verrouillee_recoit_401_et_hx_redirect(connecte, horloge):
    connecte.get("/parametres/")
    horloge.avancer(minutes=16)
    reponse = connecte.post("/edition/socle/parametrescabinet/1/nom/", {"nom": "Fictive"},
                            HTTP_HX_REQUEST="true",
                            HTTP_HX_CURRENT_URL="http://testserver/parametres/")
    assert reponse.status_code == 401
    assert reponse["HX-Redirect"] == "/verrouille/?next=%2Fparametres%2F"
    assert ParametresCabinet.charger().nom == ""


def test_deverrouillage_refuse_un_next_externe(connecte, horloge):
    connecte.get("/")
    horloge.avancer(minutes=16)
    connecte.get("/")
    for piege in ("https://exemple.invalid/", "//exemple.invalid/", "javascript:alert(1)"):
        connecte.post("/verrouiller/")
        reponse = connecte.post("/verrouille/", {"mot_de_passe": MOT_DE_PASSE, "next": piege})
        assert reponse["Location"] == "/dossiers/", piege


def test_verrouillage_manuel(connecte):
    reponse = connecte.post("/verrouiller/", HTTP_REFERER="http://testserver/journal/")
    assert reponse["Location"] == "/verrouille/?next=%2Fjournal%2F"
    assert connecte.get("/")["Location"].startswith("/verrouille/")


def test_autre_compte_depuis_l_ecran_verrouille(connecte):
    connecte.post("/verrouiller/")
    assert connecte.post("/deconnexion/")["Location"] == "/connexion/"
    assert connecte.get("/connexion/").status_code == 200
