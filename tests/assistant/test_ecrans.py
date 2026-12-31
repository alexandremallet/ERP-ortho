"""Écran « Assistant », composant des propositions, bouton, contrôle d'accès."""
import pytest
from django.template import Context, Template
from django.urls import reverse

from apps.assistant import essais, rendu, services
from apps.assistant.models import DemandeIA, ParametresIA
from connecteurs.ia import ClientIALocal, IAInjoignable

from .conftest import CODE
from .faux_serveur import MODELE

pytestmark = pytest.mark.django_db


def _rendre(gabarit, **contexte):
    return Template("{% load assistant %}" + gabarit).render(Context(contexte))


# --- Écran ------------------------------------------------------------------------------------

def test_ecran_eteint_puis_allume(connecte):
    page = connecte.get(reverse("assistant:ecran")).content.decode()
    assert "Éteint." in page and "ne modifie jamais rien lui-même" in page
    assert "exemple : http://192.168.1.134:1234".lower() in page.lower()
    assert "Tester la connexion" in page
    reponse = connecte.post(reverse("assistant:parametre", args=["active"]), {"active": "on"},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and "Enregistré ✓" in reponse.content.decode()
    assert reponse["HX-Trigger-After-Swap"] == "assistant-reglages"
    assert ParametresIA.charger().active is True
    page = connecte.get(reverse("assistant:ecran")).content.decode()
    assert "Allumé." in page and "Mode simulé" in page


def test_menu_plus_mene_a_l_assistant(connecte):
    page = connecte.get(reverse("socle:accueil")).content.decode()
    assert f'href="{reverse("assistant:ecran")}"' in page


def test_adresse_publique_refusee(connecte):
    reponse = connecte.post(reverse("assistant:parametre", args=["url"]),
                            {"url": "http://8.8.8.8:1234"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422
    assert "l&#x27;assistant ne parle qu&#x27;à un ordinateur de votre réseau" in \
        reponse.content.decode()
    assert ParametresIA.charger().url == ""


def test_adresse_privee_enregistree_et_normalisee(connecte):
    reponse = connecte.post(reverse("assistant:parametre", args=["url"]),
                            {"url": "http://192.168.1.134:1234/v1/"})
    assert reponse.status_code == 200
    assert ParametresIA.charger().url == "http://192.168.1.134:1234"


def test_reglage_inconnu_404(connecte):
    assert connecte.post(reverse("assistant:parametre", args=["id"]), {"id": 3}).status_code \
        == 404


def test_tester_contre_le_faux_serveur(connecte, settings, faux_serveur):
    settings.ASSISTANT_SIMULE = False
    ParametresIA.objects.update_or_create(pk=1, defaults={"url": faux_serveur.url,
                                                           "modele": "",
                                                           "fournisseur": "maison"})  # D132
    html = connecte.post(reverse("assistant:tester")).content.decode()
    assert "2 modèles disponibles" in html and MODELE in html
    assert "Choisissez le modèle" in html
    assert not DemandeIA.objects.exists()
    # Choix du modèle dans la liste rendue par le serveur.
    reponse = connecte.post(reverse("assistant:parametre", args=["modele"]), {"modele": MODELE})
    assert reponse.status_code == 200
    html = connecte.post(reverse("assistant:tester")).content.decode()
    demande = DemandeIA.objects.get(competence="assistant.essai")
    assert f"?demande={demande.pk}" in html  # l'état se rafraîchit seul
    # Le travailleur traiterait la demande ; ici, tout de suite, contre le faux serveur.
    services.traiter(demande, client=ClientIALocal(faux_serveur.url, MODELE, delai_s=5))
    reponse = connecte.get(reverse("assistant:etat") + f"?demande={demande.pk}")
    html = reponse.content.decode()
    assert "La connexion fonctionne" in html and "terminé en" in html
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    assert [r["chemin"] for r in faux_serveur.requetes].count("/v1/models") == 2


def test_tester_serveur_eteint(connecte, settings):
    settings.ASSISTANT_SIMULE = False
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    ParametresIA.objects.update_or_create(pk=1, defaults={"url": f"http://127.0.0.1:{port}",
                                                           "fournisseur": "maison"})  # D132
    html = connecte.post(reverse("assistant:tester")).content.decode()
    assert "injoignable" in html


def test_liste_des_demandes_et_compteur(connecte, tache):
    essais.allumer()
    services.demander(CODE, objet=tache)
    page = connecte.get(reverse("assistant:ecran")).content.decode()
    assert "1 demande en attente" in page
    assert "Lire la tâche (test)" in page and "Annuler" in page


def test_duree_moyenne_des_20_dernieres(connecte, tache):
    page = connecte.get(reverse("assistant:ecran")).content.decode()
    assert "Durée moyenne des 20 dernières demandes" in page and "pas encore de mesure" in page
    essais.allumer()
    for duree_ms in (1000, 3000):
        demande = services.traiter(services.demander(CODE, objet=tache))
        DemandeIA.objects.filter(pk=demande.pk).update(duree_ms=duree_ms, jetons_entree=300,
                                                       jetons_sortie=12)
    page = connecte.get(reverse("assistant:ecran")).content.decode()
    assert "<strong>2,0 s</strong> (sur 2)" in page
    assert "300 / 12" in page


def test_annuler_et_relancer_depuis_l_ecran(connecte, tache):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)
    reponse = connecte.post(reverse("assistant:annuler", args=[demande.pk]))
    assert reponse.status_code == 302
    demande.refresh_from_db()
    assert demande.statut == "annulee"


# --- Composant « propositions » --------------------------------------------------------------

def test_composant_ne_rend_rien_si_eteint(tache):
    assert _rendre("{% propositions objet %}", objet=tache).strip() == ""
    assert _rendre('{% bouton_assistant objet "test.factice" %}', objet=tache).strip() == ""


def test_composant_etat_en_file(tache, horloge):
    essais.allumer()
    services.demander(CODE, objet=tache)
    horloge.avancer(seconds=12)
    html = _rendre("{% propositions objet %}", objet=tache)
    assert "en file depuis 12 s" in html
    assert 'hx-trigger="every 3s, assistant-change from:body"' in html


def test_composant_injoignable(tache):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)

    def panne(requete):
        raise IAInjoignable("L'assistant est injoignable : il reprendra au retour sur le "
                            "réseau de la maison.")

    with essais.reponses_simulees({CODE: panne}):
        services.traiter(demande)
    html = _rendre("{% propositions objet %}", objet=tache)
    assert "il reprendra au retour sur le" in html and "Réessayer maintenant" in html


def test_composant_echec_et_reessayer(connecte, tache):
    essais.allumer(essais_max=1)
    with essais.reponses_simulees({CODE: {"faux": 1}}):
        demande = services.traiter(services.demander(CODE, objet=tache))
    html = _rendre("{% propositions objet %}", objet=tache)
    assert "forme attendue" in html and "Réessayer" in html
    assert "every 3s" not in html  # plus de rafraîchissement
    jeton = rendu.jeton_objet("socle.tache", tache.pk)
    reponse = connecte.post(reverse("assistant:relancer", args=[demande.pk]), {"jeton": jeton},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and "en file depuis" in reponse.content.decode()


def test_rafraichissement_puis_resultat(connecte, tache):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)
    jeton = rendu.jeton_objet("socle.tache", tache.pk)
    url = reverse("assistant:etat") + f"?jeton={jeton}&suivi={demande.pk}"
    reponse = connecte.get(url)
    assert "every 3s" in reponse.content.decode()
    assert "HX-Trigger-After-Swap" not in reponse
    services.traiter(demande)
    reponse = connecte.get(url)
    html = reponse.content.decode()
    assert "Libellé d&#x27;exemple" in html and "Accepter" in html and "every 3s" not in html
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"


def test_accepter_par_htmx(connecte, tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé", "note": "N"}}):
        services.traiter(services.demander(CODE, objet=tache))
    html = _rendre("{% propositions objet titre='Lecture' %}", objet=tache)
    assert "Lecture" in html and "Tout accepter" in html and "lu au début du texte" in html
    proposition = services.propositions_de(tache).get(champ="libelle")
    jeton = rendu.jeton_objet("socle.tache", tache.pk, "Lecture")
    reponse = connecte.post(reverse("assistant:accepter", args=[proposition.pk]),
                            {"jeton": jeton}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    html = reponse.content.decode()
    assert f'id="{rendu.id_bloc("socle.tache", tache.pk)}"' in html and "Lecture" in html
    tache.refresh_from_db()
    assert tache.libelle == "Proposé"


def test_accepter_valeur_corrigee_et_refus_du_metier(connecte, tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé"}}):
        services.traiter(services.demander(CODE, objet=tache))
    proposition = services.propositions_de(tache).get()
    reponse = connecte.post(reverse("assistant:accepter", args=[proposition.pk]),
                            {"valeur": "refus"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422
    assert "Valeur refusée par le métier." in reponse.content.decode()
    assert "HX-Trigger-After-Swap" not in reponse
    proposition.refresh_from_db()
    assert proposition.statut == "proposee"
    reponse = connecte.post(reverse("assistant:accepter", args=[proposition.pk]),
                            {"valeur": "Corrigé"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    proposition.refresh_from_db()
    assert proposition.statut == "corrigee"


def test_ignorer_et_tout_accepter_par_htmx(connecte, tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé", "note": "N"}}):
        services.traiter(services.demander(CODE, objet=tache))
    note = services.propositions_de(tache).get(champ="note")
    jeton = rendu.jeton_objet("socle.tache", tache.pk)
    assert connecte.post(reverse("assistant:ignorer", args=[note.pk]),
                         {"jeton": jeton}).status_code == 200
    reponse = connecte.post(reverse("assistant:tout_accepter"), {"jeton": jeton})
    assert reponse.status_code == 200
    assert not services.propositions_de(tache).exists()


def test_jeton_falsifie_refuse(connecte, tache):
    assert connecte.post(reverse("assistant:tout_accepter"),
                         {"jeton": "faux"}).status_code == 400
    assert connecte.get(reverse("assistant:etat") + "?jeton=faux").status_code == 400
    assert connecte.post(reverse("assistant:demander"), {"jeton": "faux"}).status_code == 400


# --- Bouton ------------------------------------------------------------------------------------

def test_bouton_met_en_file_et_affiche_l_etat(connecte, tache):
    essais.allumer()
    html = _rendre('{% bouton_assistant objet "test.factice" libelle="Lire la tâche" %}',
                   objet=tache)
    assert "Lire la tâche" in html
    jeton = rendu.jeton_bouton("socle.tache", tache.pk, CODE, "Lire la tâche",
                               f"{CODE}:socle.tache:{tache.pk}")
    reponse = connecte.post(reverse("assistant:demander"), {"jeton": jeton},
                            HTTP_HX_REQUEST="true")
    demande = DemandeIA.objects.get()
    assert demande.cle == f"{CODE}:socle.tache:{tache.pk}" and demande.objet_id == tache.pk
    assert "en file depuis" in reponse.content.decode()
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    # Un second appui ne crée pas de seconde demande.
    connecte.post(reverse("assistant:demander"), {"jeton": jeton})
    assert DemandeIA.objects.count() == 1
    services.traiter(demande)
    reponse = connecte.get(reverse("assistant:etat") + f"?demande={demande.pk}&bouton={jeton}")
    assert "terminé en" in reponse.content.decode() and "Lire la tâche" in reponse.content.decode()


# --- Contrôle d'accès ------------------------------------------------------------------------------

@pytest.mark.parametrize("nom,args,methode", [
    ("assistant:ecran", [], "get"),
    ("assistant:parametre", ["url"], "post"),
    ("assistant:tester", [], "post"),
    ("assistant:demander", [], "post"),
    ("assistant:etat", [], "get"),
    ("assistant:accepter", [1], "post"),
    ("assistant:ignorer", [1], "post"),
    ("assistant:tout_accepter", [], "post"),
    ("assistant:relancer", [1], "post"),
    ("assistant:annuler", [1], "post"),
])
def test_session_exigee(client, utilisateur, nom, args, methode):
    reponse = getattr(client, methode)(reverse(nom, args=args))
    assert reponse.status_code == 302
    assert reponse["Location"].startswith(reverse("socle:connexion"))


def test_session_exigee_en_htmx(client, utilisateur):
    reponse = client.post(reverse("assistant:tester"), HTTP_HX_REQUEST="true")
    assert reponse.status_code == 401 and reponse["HX-Redirect"].startswith("/connexion/")


def test_parcours_des_pages_compatible(connecte):
    """Comme tests/scenarios/test_pages.py : un GET sans paramètre répond 200, les URL
    d'action répondent 405 (jamais 4xx ni 5xx)."""
    assert connecte.get(reverse("assistant:ecran")).status_code == 200
    reponse = connecte.get(reverse("assistant:etat"))
    assert reponse.status_code == 200 and reponse.content == b""
    for nom, args in (("assistant:parametre", ["nom"]), ("assistant:tester", []),
                      ("assistant:demander", []), ("assistant:accepter", [1]),
                      ("assistant:ignorer", [1]), ("assistant:tout_accepter", []),
                      ("assistant:relancer", [1]), ("assistant:annuler", [1])):
        assert connecte.get(reverse(nom, args=args)).status_code == 405, nom
