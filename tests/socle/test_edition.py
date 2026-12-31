"""Édition en ligne (brief §3) appliquée aux paramètres du cabinet."""
import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.socle import edition
from apps.socle.models import Journal, ParametresCabinet

pytestmark = pytest.mark.django_db

URL = "/edition/socle/parametrescabinet/{pk}/{champ}/"


def _url(champ, pk=1):
    return URL.format(pk=pk, champ=champ)


@pytest.fixture(autouse=True)
def parametres(db):
    return ParametresCabinet.charger()


def test_modification_en_ligne_survit_au_rechargement(connecte):
    ParametresCabinet.charger()
    reponse = connecte.post(_url("ville"), {"ville": "Villefictive"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert "Enregistré ✓" in html
    assert 'id="champ-socle-parametrescabinet-1-ville"' in html

    page = connecte.get("/parametres/").content.decode()
    assert 'value="Villefictive"' in page
    assert ParametresCabinet.charger().ville == "Villefictive"


def test_le_controle_porte_les_attributs_htmx(connecte):
    page = connecte.get("/parametres/").content.decode()
    assert 'hx-post="/edition/socle/parametrescabinet/1/nom/"' in page
    assert 'hx-trigger="change"' in page
    assert 'hx-swap="outerHTML"' in page
    assert 'hx-target="#champ-socle-parametrescabinet-1-nom"' in page
    assert "X-CSRFToken" in page  # jeton CSRF transmis par HTMX


def test_chaque_controle_porte_une_classe(connecte):
    """Sans attribut « class », HTMX pouvait laisser « htmx-request » sur le contrôle
    remplacé : le champ restait affiché « Enregistrement… » (22/11/2026)."""
    reponse = connecte.post(_url("ville"), {"ville": "Villefictive"}, HTTP_HX_REQUEST="true")
    assert 'class="controle-champ"' in reponse.content.decode()
    page = connecte.get("/parametres/").content.decode()
    assert page.count('class="controle-champ"') >= 3


def test_types_de_controles(connecte):
    page = connecte.get("/parametres/").content.decode()
    assert '<textarea name="pied_de_page_factures"' in page
    assert 'type="email" name="email"' in page
    assert 'type="number" name="verrouillage_minutes"' in page


def test_champ_non_enregistre_404(connecte):
    ParametresCabinet.charger()
    assert connecte.post(_url("inexistant"), {"inexistant": "x"}).status_code == 404
    assert connecte.post(_url("id"), {"id": "7"}).status_code == 404


def test_modele_non_enregistre_404(connecte, utilisateur):
    reponse = connecte.post(f"/edition/auth/user/{utilisateur.pk}/is_superuser/",
                            {"is_superuser": "on"})
    assert reponse.status_code == 404
    utilisateur.refresh_from_db()
    assert not utilisateur.is_superuser


def test_objet_absent_404(connecte):
    assert connecte.post(_url("nom", pk=999), {"nom": "x"}).status_code == 404


def test_get_refuse(connecte):
    ParametresCabinet.charger()
    assert connecte.get(_url("nom")).status_code == 405


@pytest.mark.parametrize("champ,valeur", [
    ("verrouillage_minutes", "abc"),
    ("verrouillage_minutes", "0"),
    ("email", "pas-un-email"),
    ("numero_rpps", "123"),
    ("iban", "GB82WEST12345698765433"),  # clé fausse
])
def test_valeur_invalide_422_rien_n_est_sauvegarde(connecte, champ, valeur):
    avant = ParametresCabinet.charger()
    reponse = connecte.post(_url(champ), {champ: valeur}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422
    html = reponse.content.decode()
    assert "champ-erreur" in html
    assert f'value="{valeur}"' in html  # la saisie est conservée
    apres = ParametresCabinet.charger()
    assert getattr(apres, champ) == getattr(avant, champ)
    assert not Journal.objects.filter(action="modification").exists()


def test_iban_valide_normalise(connecte):
    # IBAN d'exemple de la norme ISO 13616, fictif.
    reponse = connecte.post(_url("iban"), {"iban": "gb82 west 1234 5698 7654 32"})
    assert reponse.status_code == 200
    assert ParametresCabinet.charger().iban == "GB82WEST12345698765432"


def test_champ_important_vide_en_gris(connecte):
    page = connecte.get("/parametres/").content.decode()
    assert 'class="champ champ-vide-important" id="champ-socle-parametrescabinet-1-nom"' in page
    # Un champ non important n'est jamais grisé.
    assert 'class="champ" id="champ-socle-parametrescabinet-1-adresse_ligne2"' in page

    connecte.post(_url("nom"), {"nom": "Fictive"})
    page = connecte.get("/parametres/").content.decode()
    assert 'class="champ" id="champ-socle-parametrescabinet-1-nom"' in page


def test_vider_un_champ_important_le_regrise(connecte):
    connecte.post(_url("nom"), {"nom": "Fictive"})
    reponse = connecte.post(_url("nom"), {"nom": ""})
    assert reponse.status_code == 200
    assert "champ-vide-important" in reponse.content.decode()


def test_modification_tracee_sans_la_valeur(connecte, utilisateur):
    connecte.post(_url("telephone"), {"telephone": "0100000000"})
    entree = Journal.objects.get(action="modification")
    assert entree.utilisateur == utilisateur
    assert entree.objet_type == "socle.parametrescabinet" and entree.objet_id == 1
    assert entree.detail == {"champ": "telephone"}
    assert "0100000000" not in str(entree.detail)


def test_valeur_inchangee_pas_de_trace(connecte):
    connecte.post(_url("ville"), {"ville": "Villefictive"})
    connecte.post(_url("ville"), {"ville": "Villefictive"})
    assert Journal.objects.filter(action="modification").count() == 1


def test_enregistrement_refuse_un_champ_inconnu():
    with pytest.raises(ImproperlyConfigured):
        edition.enregistrer_modele(ParametresCabinet, champs=["inexistant"])
    with pytest.raises(ImproperlyConfigured):
        edition.enregistrer_modele(ParametresCabinet, champs=["id"])
    with pytest.raises(ImproperlyConfigured):
        edition.enregistrer_modele(ParametresCabinet, champs=["nom"], importants=["ville"])


def test_objet_non_modifiable_409(connecte):
    config = edition.config_pour("socle", "parametrescabinet")
    try:
        edition.enregistrer_modele(ParametresCabinet, champs=config.champs,
                                   importants=config.importants, modifiable=lambda o: False)
        ParametresCabinet.charger()
        reponse = connecte.post(_url("nom"), {"nom": "Fictive"})
        assert reponse.status_code == 409
        assert ParametresCabinet.charger().nom == ""
    finally:
        edition.enregistrer_modele(ParametresCabinet, champs=config.champs,
                                   importants=config.importants)


def test_libelle_et_aide_de_l_ecran_conserves_apres_enregistrement(connecte):
    """Le libellé et l'aide donnés par l'écran restent après l'enregistrement et après un refus."""
    objet = ParametresCabinet.charger()
    fragment = edition.rendre_champ(objet, "ville", libelle="Commune du cabinet",
                                    aide="Telle qu'elle figure sur les factures.")
    assert "hx-vals" in fragment and "_libelle_ecran" in fragment
    ecran = {"_libelle_ecran": "Commune du cabinet",
             "_aide_ecran": "Telle qu'elle figure sur les factures."}
    reponse = connecte.post(_url("ville"), {"ville": "Villefictive", **ecran},
                            HTTP_HX_REQUEST="true")
    html = reponse.content.decode()
    assert reponse.status_code == 200
    assert ">Commune du cabinet</label>" in html
    assert "Telle qu&#x27;elle figure sur les factures." in html
    assert "hx-vals" in html  # le fragment renvoyé les porte encore pour la saisie suivante

    refus = connecte.post(_url("email"), {"email": "pas-une-adresse",
                                          "_libelle_ecran": "Adresse du cabinet"},
                          HTTP_HX_REQUEST="true")
    assert refus.status_code == 422
    assert ">Adresse du cabinet</label>" in refus.content.decode()


def test_libelle_de_l_ecran_echappe_et_borne(connecte):
    reponse = connecte.post(_url("ville"), {"ville": "Villefictive",
                                            "_libelle_ecran": "<script>x</script>" + "a" * 400},
                            HTTP_HX_REQUEST="true")
    html = reponse.content.decode()
    assert "<script>x" not in html
    assert "a" * 201 not in html
