"""Dictée à la voix (décision D105) : réglage des Paramètres du cabinet, écran, journal,
attribut lu par static/js/dictee.js. Le comportement du micro dans le navigateur est
vérifié par tests/interface/test_dictee.py."""
import json
import re
from html import unescape

import pytest
from django.urls import reverse

from apps.socle.context_processors import mode_dictee
from apps.socle.models import Journal, ModeDictee, ParametresCabinet

URL = "/parametres/dictee/"


def _mode_du_corps(html: str) -> str:
    trouve = re.search(r'<body[^>]*\sdata-dictee="([^"]*)"', html)
    assert trouve, "attribut data-dictee absent de <body>"
    return trouve.group(1)


@pytest.mark.django_db
def test_par_defaut_sur_la_tablette():
    assert ParametresCabinet.charger().mode_dictee == ModeDictee.APPAREIL
    assert reverse("socle:dictee") == URL


@pytest.mark.django_db
def test_mode_lu_avant_toute_creation_des_parametres():
    assert not ParametresCabinet.objects.exists()
    assert mode_dictee() == "appareil"


def test_ecran_des_parametres_propose_les_trois_choix(connecte):
    html = unescape(connecte.get("/parametres/").content.decode())
    assert 'id="reglage-dictee"' in html
    for code in ("appareil", "en_ligne", "eteinte"):
        assert f'name="mode_dictee" value="{code}"' in html
    assert re.search(r'value="appareil"\s+checked', html)
    assert "le son de ce que vous dictez ne quitte jamais l'appareil" in html
    assert "envoyé au service de reconnaissance de Chrome" in html
    assert "chez Google" in html
    # Script, feuille de style et mode posés par base.html sur toutes les pages.
    assert "js/dictee.js" in html and "css/dictee.css" in html
    assert _mode_du_corps(html) == "appareil"


def test_choisir_en_ligne_enregistre_trace_et_previent_la_page(connecte, utilisateur):
    reponse = connecte.post(URL, {"mode_dictee": "en_ligne"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert "Enregistré ✓" in html
    assert re.search(r'value="en_ligne"\s+checked', html)
    assert json.loads(reponse["HX-Trigger"]) == {"dictee-mode": {"mode": "en_ligne"}}
    assert ParametresCabinet.charger().mode_dictee == "en_ligne"
    entree = Journal.objects.get(action="reglage_dictee")
    assert entree.detail == {"ancien": "appareil", "nouveau": "en_ligne"}
    assert entree.utilisateur == utilisateur
    assert entree.objet_type == "socle.parametrescabinet"
    assert _mode_du_corps(connecte.get("/").content.decode()) == "en_ligne"


def test_meme_choix_rien_de_trace(connecte):
    reponse = connecte.post(URL, {"mode_dictee": "appareil"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert not Journal.objects.filter(action="reglage_dictee").exists()


def test_eteinte_puis_retour_chaque_changement_trace(connecte):
    connecte.post(URL, {"mode_dictee": "eteinte"}, HTTP_HX_REQUEST="true")
    assert _mode_du_corps(connecte.get("/parametres/").content.decode()) == "eteinte"
    connecte.post(URL, {"mode_dictee": "appareil"}, HTTP_HX_REQUEST="true")
    details = [e.detail for e in Journal.objects.filter(action="reglage_dictee")
               .order_by("horodatage", "id")]
    assert details == [{"ancien": "appareil", "nouveau": "eteinte"},
                       {"ancien": "eteinte", "nouveau": "appareil"}]


@pytest.mark.parametrize("valeur", ["", "partout", "EN_LIGNE"])
def test_choix_inconnu_refuse(connecte, valeur):
    reponse = connecte.post(URL, {"mode_dictee": valeur}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422
    assert "Choix non reconnu" in reponse.content.decode()
    assert "HX-Trigger" not in reponse
    assert ParametresCabinet.charger().mode_dictee == "appareil"
    assert not Journal.objects.filter(action="reglage_dictee").exists()


def test_sans_javascript_formulaire_ordinaire(connecte):
    reponse = connecte.post(URL, {"mode_dictee": "eteinte"})
    assert reponse.status_code == 302 and reponse["Location"] == "/parametres/"
    assert ParametresCabinet.charger().mode_dictee == "eteinte"
    reponse = connecte.post(URL, {"mode_dictee": "nulle-part"}, follow=True)
    assert "Choix non reconnu" in reponse.content.decode()
    assert ParametresCabinet.charger().mode_dictee == "eteinte"


def test_get_refuse(connecte):
    assert connecte.get(URL).status_code == 405


def test_sans_session_pas_de_changement(db, client, settings):
    settings.FORCER_MOT_DE_PASSE = True
    reponse = client.post(URL, {"mode_dictee": "en_ligne"})
    assert reponse.status_code in (302, 401)
    assert ParametresCabinet.charger().mode_dictee == "appareil"


def test_pas_par_l_edition_en_ligne_generique(connecte):
    """Le mode ne passe que par sa vue : le changement y est tracé avec l'ancien et le
    nouveau mode."""
    reponse = connecte.post("/edition/socle/parametrescabinet/1/mode_dictee/",
                            {"mode_dictee": "en_ligne"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 404
    assert ParametresCabinet.charger().mode_dictee == "appareil"


def test_fragment_htmx_sans_requete_pour_le_mode(rf, utilisateur):
    """Le processeur de contexte fournit une fonction : seul base.html la lit."""
    from apps.socle.context_processors import socle

    requete = rf.get("/")
    requete.user = utilisateur
    assert callable(socle(requete)["mode_dictee"])
