"""Écran « Comptes » et « Changer mon mot de passe » (brief §3, §10)."""
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client

from apps.socle.models import Journal

from .conftest import MOT_DE_PASSE

pytestmark = pytest.mark.django_db

NOUVEAU = "Autre-mot-de-passe-fictif-2026"


@pytest.fixture
def admin(db):
    compte = get_user_model().objects.create_superuser(username="admin-fictive", email="",
                                                       password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Gestionnaire"))
    return compte


@pytest.fixture
def client_admin(admin):
    c = Client()
    assert c.login(username=admin.username, password=MOT_DE_PASSE)
    return c


def _creer(client, **valeurs):
    donnees = {"nom": "ortho-seconde", "role": "Orthophoniste", "mot_de_passe": NOUVEAU,
               "confirmation": NOUVEAU, **valeurs}
    return client.post("/comptes/creer/", donnees)


# --- Accès --------------------------------------------------------------------------------

def test_liste_reservee_aux_administrateurs(connecte, utilisateur, admin):
    page = connecte.get("/comptes/")
    assert page.status_code == 200
    html = page.content.decode()
    assert "réservée à un compte administrateur" in html
    assert admin.username not in html  # aucune liste des comptes
    assert "Changer mon mot de passe" in html
    assert 'href="/comptes/"' not in connecte.get("/").content.decode()
    for url in ("/comptes/creer/", f"/comptes/{admin.pk}/role/",
                f"/comptes/{admin.pk}/desactiver/", f"/comptes/{admin.pk}/administrateur/",
                f"/comptes/{admin.pk}/reactiver/"):
        assert connecte.post(url, {"role": "Orthophoniste", "administrateur": "non"}) \
            .status_code == 403, url
    admin.refresh_from_db()
    assert admin.is_active and admin.is_superuser


def test_liste_des_comptes_avec_role_et_derniere_connexion(client_admin, admin, utilisateur):
    html = client_admin.get("/comptes/").content.decode()
    assert admin.username in html and utilisateur.username in html
    assert "Gestionnaire" in html and "Orthophoniste" in html
    assert "Dernière connexion" in html
    assert 'href="/comptes/"' in client_admin.get("/").content.decode()


def test_actions_en_post_seulement(client_admin, utilisateur):
    for url in ("/comptes/creer/", f"/comptes/{utilisateur.pk}/desactiver/"):
        assert client_admin.get(url).status_code == 405


# --- Création ------------------------------------------------------------------------------

def test_creation_d_un_second_compte(client_admin, admin):
    reponse = _creer(client_admin)
    assert reponse.status_code == 302 and reponse["Location"] == "/comptes/"
    compte = get_user_model().objects.get(username="ortho-seconde")
    assert compte.check_password(NOUVEAU)
    assert list(compte.groups.values_list("name", flat=True)) == ["Orthophoniste"]
    assert not compte.is_superuser and not compte.is_staff
    entree = Journal.objects.get(action="compte_cree")
    assert entree.utilisateur == admin and entree.objet_id == compte.pk
    assert NOUVEAU not in str(entree.detail)
    nouveau = Client()
    assert nouveau.post("/connexion/", {"username": "ortho-seconde",
                                        "password": NOUVEAU}).status_code == 302


def test_creation_administrateur(client_admin):
    _creer(client_admin, administrateur="on")
    compte = get_user_model().objects.get(username="ortho-seconde")
    assert compte.is_superuser and compte.is_staff


@pytest.mark.parametrize("valeurs", [
    {"mot_de_passe": "court", "confirmation": "court"},
    {"confirmation": NOUVEAU + "x"},
    {"nom": "admin-fictive"},
    {"nom": "ADMIN-FICTIVE"},
    {"role": "Directeur"},
])
def test_creation_refusee(client_admin, valeurs):
    avant = get_user_model().objects.count()
    reponse = _creer(client_admin, **valeurs)
    assert reponse.status_code == 422
    assert get_user_model().objects.count() == avant


# --- Rôle, administrateur, désactivation ------------------------------------------------

def test_changement_de_role(client_admin, utilisateur):
    client_admin.post(f"/comptes/{utilisateur.pk}/role/", {"role": "Gestionnaire"})
    assert list(utilisateur.groups.values_list("name", flat=True)) == ["Gestionnaire"]
    entree = Journal.objects.get(action="compte_role")
    assert entree.detail == {"de": "Orthophoniste", "vers": "Gestionnaire"}
    assert client_admin.post(f"/comptes/{utilisateur.pk}/role/",
                             {"role": "Directeur"}).status_code == 400


def test_desactivation_ferme_les_sessions_et_se_trace(client_admin, utilisateur, connecte):
    assert connecte.get("/").status_code == 200
    client_admin.post(f"/comptes/{utilisateur.pk}/desactiver/")
    utilisateur.refresh_from_db()
    assert not utilisateur.is_active
    assert get_user_model().objects.filter(pk=utilisateur.pk).exists()  # jamais supprimé
    assert connecte.get("/")["Location"].startswith("/connexion/")
    assert Client().post("/connexion/", {"username": utilisateur.username,
                                         "password": MOT_DE_PASSE}).status_code == 200
    assert Journal.objects.filter(action="compte_desactive", objet_id=utilisateur.pk).exists()
    client_admin.post(f"/comptes/{utilisateur.pk}/reactiver/")
    utilisateur.refresh_from_db()
    assert utilisateur.is_active
    assert Journal.objects.filter(action="compte_reactive").exists()


def test_se_desactiver_soi_meme_refuse(client_admin, admin):
    reponse = client_admin.post(f"/comptes/{admin.pk}/desactiver/", follow=True)
    admin.refresh_from_db()
    assert admin.is_active
    assert "votre propre compte" in reponse.content.decode()


def test_dernier_administrateur_protege_par_l_ecran(client_admin, admin):
    autre = get_user_model().objects.create_superuser(username="admin-bis", email="",
                                                      password=MOT_DE_PASSE)
    # Deux administrateurs actifs : l'un peut retirer le droit de l'autre.
    client_admin.post(f"/comptes/{autre.pk}/administrateur/", {"administrateur": "non"})
    autre.refresh_from_db()
    assert not autre.is_superuser and not autre.is_staff
    # Désormais seul administrateur actif : il ne peut pas se retirer ce droit.
    reponse = client_admin.post(f"/comptes/{admin.pk}/administrateur/",
                                {"administrateur": "non"}, follow=True)
    admin.refresh_from_db()
    assert admin.is_superuser
    assert "vous-même" in reponse.content.decode()


def test_dernier_administrateur_actif_par_le_service(admin):
    """Même par un administrateur dont l'objet en mémoire est périmé (désactivé entre-temps
    en base), le dernier administrateur actif n'est ni désactivé ni privé de son droit."""
    from apps.socle import comptes

    perime = get_user_model().objects.create_superuser(username="admin-perime", email="",
                                                       password=MOT_DE_PASSE)
    get_user_model().objects.filter(pk=perime.pk).update(is_active=False)
    assert comptes.est_administrateur(perime)  # l'objet en mémoire croit encore l'être
    with pytest.raises(comptes.CompteRefuse, match="dernier compte administrateur"):
        comptes.desactiver(admin, par=perime)
    with pytest.raises(comptes.CompteRefuse, match="dernier compte administrateur"):
        comptes.changer_administrateur(admin, False, par=perime)
    admin.refresh_from_db()
    assert admin.is_active and admin.is_superuser
    simple = get_user_model().objects.create_user(username="simple", password=MOT_DE_PASSE)
    with pytest.raises(comptes.CompteRefuse, match="Seul un compte administrateur"):
        comptes.desactiver(admin, par=simple)


def test_aucune_suppression_par_l_administration_technique(admin_client, utilisateur):
    from django.contrib import admin as admin_django

    from apps.socle.admin import CompteLectureSeuleAdmin

    instance = admin_django.site._registry[get_user_model()]
    assert isinstance(instance, CompteLectureSeuleAdmin)
    for permission in (instance.has_delete_permission, instance.has_add_permission,
                       instance.has_change_permission):
        assert not permission(None)
    assert admin_client.get(f"/admin/auth/user/{utilisateur.pk}/delete/").status_code == 403
    assert admin_client.get("/admin/auth/user/add/").status_code == 403
    admin_client.post(f"/admin/auth/user/{utilisateur.pk}/change/", {"username": "renomme"})
    groupe = Group.objects.get(name="Orthophoniste")
    assert admin_client.get(f"/admin/auth/group/{groupe.pk}/delete/").status_code == 403
    assert admin_client.get("/admin/auth/user/").status_code == 200  # consultation
    utilisateur.refresh_from_db()
    assert utilisateur.username == "ortho-fictive"


# --- Changer mon mot de passe --------------------------------------------------------

def test_changer_mon_mot_de_passe(connecte, utilisateur):
    autre_session = Client()
    assert autre_session.login(username=utilisateur.username, password=MOT_DE_PASSE)
    assert autre_session.get("/").status_code == 200
    page = connecte.get("/mot-de-passe/")
    assert page.status_code == 200
    reponse = connecte.post("/mot-de-passe/", {"ancien": MOT_DE_PASSE, "mot_de_passe": NOUVEAU,
                                               "confirmation": NOUVEAU})
    assert reponse.status_code == 302
    utilisateur.refresh_from_db()
    assert utilisateur.check_password(NOUVEAU)
    assert connecte.get("/").status_code == 200  # cette session reste ouverte
    assert autre_session.get("/")["Location"].startswith("/connexion/")  # l'autre est fermée
    entree = Journal.objects.get(action="mot_de_passe_change")
    assert NOUVEAU not in str(entree.detail) and MOT_DE_PASSE not in str(entree.detail)


@pytest.mark.parametrize("valeurs", [
    {"ancien": "pas-le-bon"},
    {"confirmation": NOUVEAU + "x"},
    {"mot_de_passe": "court", "confirmation": "court"},
    {"mot_de_passe": MOT_DE_PASSE, "confirmation": MOT_DE_PASSE},
])
def test_changement_refuse(connecte, utilisateur, valeurs):
    donnees = {"ancien": MOT_DE_PASSE, "mot_de_passe": NOUVEAU, "confirmation": NOUVEAU,
               **valeurs}
    assert connecte.post("/mot-de-passe/", donnees).status_code == 422
    utilisateur.refresh_from_db()
    assert utilisateur.check_password(MOT_DE_PASSE)


def test_menu_plus_propose_mon_mot_de_passe(connecte):
    assert 'href="/mot-de-passe/"' in connecte.get("/").content.decode()


def test_menu_plus_propose_les_envois_et_la_messagerie(connecte):
    page = connecte.get("/").content.decode()
    assert 'href="/envois/"' in page
    assert 'href="/envois/messagerie/"' in page
    # « Envois » n'est pas marqué courant quand on est sur l'écran de la messagerie.
    messagerie = connecte.get("/envois/messagerie/").content.decode()
    assert 'href="/envois/messagerie/" aria-current="page"' in messagerie
    assert 'href="/envois/" aria-current="page"' not in messagerie
