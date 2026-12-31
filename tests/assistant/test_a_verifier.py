"""Écran « À vérifier », pastille du menu et bloc d'accueil."""
import re

import pytest
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse

from apps.assistant import a_verifier, essais, rendu, services
from apps.assistant.models import DemandeIA, Proposition
from apps.socle.models import Journal, Tache
from connecteurs.ia import IAInjoignable

from . import outils
from .conftest import CODE
from .outils import CODE_PROPRE, CODE_VALEURS

pytestmark = pytest.mark.django_db

URL = "/assistant/a-verifier/"


@pytest.fixture(autouse=True)
def competences():
    outils.brancher(
        outils.competence(CODE_VALEURS, titre_objet=outils.titre_tache,
                          url_objet=outils.url_tache, description="Propose des valeurs."),
        outils.competence(CODE_PROPRE, presentation="propre", titre_objet=outils.titre_tache,
                          url_objet=outils.url_tache),
    )
    yield
    outils.debrancher(CODE_VALEURS, CODE_PROPRE)


def _tache(libelle="Tâche fictive"):
    return Tache.objects.create(type=Tache.Type.LIBRE, libelle=libelle)


def _groupes(html):
    """Identifiants des groupes VISIBLES, dans l'ordre de la page."""
    return re.findall(r'class="assistant-bloc a-verifier-groupe" id="([^"]+)"', html)


def _jeton_groupe(tache):
    return rendu.jeton_objet("socle.tache", tache.pk, groupe=True)


def _rendre(gabarit, **contexte):
    return Template("{% load assistant %}" + gabarit).render(Context(contexte))


# --- Groupes ------------------------------------------------------------------------------------

def test_url_et_nom():
    assert reverse("assistant:a_verifier") == URL


def test_groupes_par_objet_les_plus_anciens_d_abord(connecte, horloge):
    recente, ancienne = _tache(), _tache()
    outils.preparer(ancienne, CODE_VALEURS, {"libelle": "A", "note": "B"})
    horloge.avancer(minutes=5)
    outils.preparer(recente, CODE_VALEURS, {"libelle": "C"})
    horloge.avancer(minutes=5)
    outils.preparer(ancienne, CODE_PROPRE, {"autre": "D"})  # même objet : même groupe
    html = connecte.get(URL).content.decode()
    assert _groupes(html) == [rendu.id_groupe("socle.tache", ancienne.pk),
                              rendu.id_groupe("socle.tache", recente.pk)]
    assert f"Tâche fictive n°{ancienne.pk}" in html
    assert f'href="/taches/?tache={ancienne.pk}"' in html
    assert "3 propositions à vérifier" in html and "1 proposition à vérifier" in html
    # Les propositions standard sont dans la liste, avec leurs gestes.
    assert html.count(">Accepter</button>") == 3
    assert "Tout accepter" in html
    # La proposition « propre » n'est que comptée, avec le renvoi vers l'écran de l'objet.
    assert "1 autre proposition se vérifie sur l'écran de l'élément" in html
    assert "Rien à vérifier pour l'instant." in html  # masqué par la feuille de style


def test_titre_par_defaut_et_pas_de_lien(connecte, tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé"}}):
        services.traiter(services.demander(CODE, objet=tache))
    html = connecte.get(URL).content.decode()
    assert "Lire la tâche (test)" in html  # libellé de la compétence
    assert ">Ouvrir</a>" not in html


def test_accepter_depuis_la_liste_le_groupe_disparait(connecte, tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé", "note": "N"}}):
        services.traiter(services.demander(CODE, objet=tache))
    libelle = services.propositions_de(tache).get(champ="libelle")
    note = services.propositions_de(tache).get(champ="note")
    jeton = _jeton_groupe(tache)
    reponse = connecte.post(reverse("assistant:accepter", args=[libelle.pk]), {"jeton": jeton},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    html = reponse.content.decode()
    assert f'id="{rendu.id_groupe("socle.tache", tache.pk)}"' in html
    assert "1 proposition à vérifier" in html and "assistant-bloc-vide" not in html
    tache.refresh_from_db()
    assert tache.libelle == "Proposé"
    reponse = connecte.post(reverse("assistant:ignorer", args=[note.pk]), {"jeton": jeton},
                            HTTP_HX_REQUEST="true")
    html = reponse.content.decode()
    assert "assistant-bloc-vide" in html and "Accepter" not in html  # le groupe disparaît
    assert not _groupes(connecte.get(URL).content.decode())


def test_tout_accepter_depuis_la_liste_seulement_la_presentation_standard(connecte):
    tache = _tache()
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A", "note": "B"})
    outils.preparer(tache, CODE_PROPRE, {"autre": "C"})
    reponse = connecte.post(reverse("assistant:tout_accepter"), {"jeton": _jeton_groupe(tache)},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert sorted(c for c, _ in outils.ACCEPTEES) == ["libelle", "note"]
    restantes = list(services.propositions_de(tache))
    assert [p.champ for p in restantes] == ["autre"]
    html = reponse.content.decode()
    assert "Cette proposition se vérifie sur l'écran de l'élément" in html
    assert "Ouvrir" in html and ">Accepter</button>" not in html


def test_tout_accepter_groupe_vide(connecte):
    tache = _tache()
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A", "note": "B"})
    reponse = connecte.post(reverse("assistant:tout_accepter"), {"jeton": _jeton_groupe(tache)},
                            HTTP_HX_REQUEST="true")
    assert "assistant-bloc-vide" in reponse.content.decode()
    assert not services.propositions_de(tache).exists()


def test_presentation_propre_titre_compte_lien_seulement(connecte):
    tache = _tache()
    outils.preparer(tache, CODE_PROPRE, {"libelle": "A", "note": "B"})
    html = connecte.get(URL).content.decode()
    assert f"Tâche fictive n°{tache.pk}" in html and "2 propositions à vérifier" in html
    assert f'href="/taches/?tache={tache.pk}"' in html and ">Ouvrir</a>" in html
    assert ">Accepter</button>" not in html and "Tout accepter" not in html
    assert "Ces propositions se vérifient" in html


def test_objet_introuvable_ne_casse_pas_l_ecran(connecte, tache):
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    Proposition.objects.update(objet_id=999999)  # objet disparu (simulation)
    html = connecte.get(URL).content.decode()
    assert "Compétence test.valeurs (élément introuvable)" in html
    assert ">Ouvrir</a>" not in html and ">Accepter</button>" not in html
    assert "Ne plus afficher" in html
    jeton = rendu.jeton_objet("socle.tache", 999999, groupe=True)
    reponse = connecte.post(reverse("assistant:ecarter"), {"jeton": jeton},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and "assistant-bloc-vide" in reponse.content.decode()
    assert Proposition.objects.get().statut == "perimee"
    assert Journal.objects.filter(action="ia_propositions_perimees").exists()


def test_ecarter_refuse_si_l_objet_existe(connecte, tache):
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    reponse = connecte.post(reverse("assistant:ecarter"), {"jeton": _jeton_groupe(tache)})
    assert reponse.status_code == 422
    assert Proposition.objects.get().statut == "proposee"
    assert connecte.post(reverse("assistant:ecarter"), {"jeton": "faux"}).status_code == 400


def test_titre_ou_lien_en_erreur_repli_sur_le_libelle(connecte, tache):
    def casse(objet):
        raise RuntimeError("panne")

    outils.brancher(outils.competence(CODE_VALEURS, titre_objet=casse, url_objet=casse))
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    reponse = connecte.get(URL)
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert "Compétence test.valeurs" in html and ">Ouvrir</a>" not in html


def test_lien_hors_application_refuse(connecte, tache):
    outils.brancher(outils.competence(CODE_VALEURS, url_objet=lambda o: "https://exemple.org/"))
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    assert "exemple.org" not in connecte.get(URL).content.decode()


# --- États de l'assistant ----------------------------------------------------------------------

def test_assistant_eteint(connecte, tache):
    html = connecte.get(URL).content.decode()
    assert "L'assistant est éteint." in html
    assert f'href="{reverse("assistant:ecran")}"' in html
    assert "Rien à vérifier" not in html
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    essais.allumer(active=False)
    html = connecte.get(URL).content.decode()
    assert "1 élément préparé avant l'arrêt attend encore" in html
    assert not _groupes(html)


def test_rien_a_verifier(connecte):
    essais.allumer()
    html = connecte.get(URL).content.decode()
    assert "Rien à vérifier pour l'instant." in html and not _groupes(html)
    assert "L'assistant travaille" not in html


def test_en_cours(connecte, horloge):
    essais.allumer()
    services.demander(CODE, objet=_tache())
    horloge.avancer(minutes=3)
    services.demander(CODE, objet=_tache())
    horloge.avancer(minutes=1)
    html = connecte.get(URL).content.decode()
    assert "L'assistant travaille sur 2 demandes · la plus ancienne attend depuis 4 min" \
        in html
    assert "every 10s" in html


def test_injoignable_puis_reessayer_maintenant(connecte, horloge, tache):
    essais.allumer(fournisseur="maison")  # D132 : le cas de l'ordinateur de la maison
    premiere = services.demander(CODE, objet=tache)
    seconde = services.demander(CODE, objet=_tache())

    def panne(requete):
        raise IAInjoignable("L'assistant est injoignable.")

    with essais.reponses_simulees({CODE: panne}):
        services.traiter_file()
    premiere.refresh_from_db()
    assert premiere.prochain_essai_le > horloge()
    assert premiere.pk not in services.demandes_dues().values_list("pk", flat=True)
    html = connecte.get(URL).content.decode()
    assert ("L'assistant est injoignable : il reprendra dès que la tablette sera sur le "
            "réseau de la maison. 2 demandes attendent.") in html
    assert "Réessayer maintenant" in html
    horloge.avancer(seconds=20)
    reponse = connecte.post(reverse("assistant:relancer_tout"), {"depuis": "0"},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert "Nouvel essai demandé pour 2 demandes." in reponse.content.decode()
    assert "est injoignable" not in reponse.content.decode()
    for demande in (premiere, seconde):
        demande.refresh_from_db()
        assert demande.prochain_essai_le == horloge() and demande.statut == "en_attente"
    assert set(services.demandes_dues().values_list("pk", flat=True)) == {premiere.pk,
                                                                          seconde.pk}
    entree = Journal.objects.get(action="ia_relance_generale")
    assert entree.detail == {"demandes": 2} and entree.utilisateur is not None


def test_reessayer_maintenant_sans_htmx_redirige(connecte):
    reponse = connecte.post(reverse("assistant:relancer_tout"))
    assert reponse.status_code == 302 and reponse["Location"] == URL


def test_echecs_listes_reessayer_et_abandonner(connecte, tache):
    essais.allumer(essais_max=1)
    autre = _tache()
    with essais.reponses_simulees({CODE: {"faux": 1}, CODE_VALEURS: {"faux": 1}}):
        premier = services.traiter(services.demander(CODE, objet=tache))
        second = services.traiter(services.demander(CODE_VALEURS, objet=autre))
    assert premier.statut == second.statut == "echec"
    html = connecte.get(URL).content.decode()
    assert "Demandes en échec" in html and "forme attendue" in html
    assert f"Tâche fictive n°{autre.pk}" in html  # titre donné par la compétence
    assert "Réessayer" in html and "Abandonner" in html
    reponse = connecte.post(reverse("assistant:relancer", args=[premier.pk]),
                            {"suite": "a_verifier"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and 'id="a-verifier-etat"' in reponse.content.decode()
    premier.refresh_from_db()
    assert premier.statut == "en_attente"
    reponse = connecte.post(reverse("assistant:annuler", args=[second.pk]),
                            {"suite": "a_verifier"})
    assert reponse.status_code == 302 and reponse["Location"] == URL
    second.refresh_from_db()
    assert second.statut == "annulee"
    assert "Demandes en échec" not in connecte.get(URL).content.decode()


def test_nouvelles_propositions_signalees(connecte, tache):
    essais.allumer()
    en_file = services.demander(CODE_VALEURS, objet=tache, entree={"valeurs": {"a": "A"}})
    page = connecte.get(URL).content.decode()
    # Tant que l'assistant travaille, l'état se redemande toutes les 10 s (seule la
    # pastille écoute « assistant-change » : jamais deux rechargements simultanés).
    assert 'hx-trigger="every 10s"' in page
    depuis = re.search(r"depuis=(\d+)", page).group(1)
    with essais.reponses_simulees({CODE_VALEURS: {"libelle": "x"}}):
        services.traiter(en_file)
    fragment = connecte.get(URL + f"?fragment=etat&depuis={depuis}").content.decode()
    assert "L'assistant vient de préparer autre chose." in fragment
    assert "every 10s" not in fragment  # plus rien en cours : plus de rafraîchissement
    # Seule la pastille du menu écoute « assistant-change » sur cet écran.
    assert page.count("assistant-change from:body") == 1
    assert "pastille" in page.split("assistant-change from:body")[0][-400:]


def test_adresses_sans_contenu(connecte, tache):
    """Les adresses de l'écran ne portent que des identifiants (jamais de jeton lisible
    ni de titre)."""
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    html = connecte.get(URL).content.decode()
    for adresse in re.findall(r'(?:href|hx-get|hx-post|action)="([^"]+)"', html):
        assert "jeton" not in adresse and "Tâche" not in adresse, adresse


# --- Accès ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("nom,methode", [
    ("assistant:a_verifier", "get"), ("assistant:compte", "get"),
    ("assistant:relancer_tout", "post"), ("assistant:ecarter", "post"),
])
def test_session_exigee(client, utilisateur, nom, methode):
    reponse = getattr(client, methode)(reverse(nom))
    assert reponse.status_code == 302
    assert reponse["Location"].startswith(reverse("socle:connexion"))


def test_parcours_des_pages_compatible(connecte):
    for nom in ("assistant:a_verifier", "assistant:compte"):
        assert connecte.get(reverse(nom)).status_code == 200, nom
    for nom in ("assistant:relancer_tout", "assistant:ecarter"):
        assert connecte.get(reverse(nom)).status_code == 405, nom


# --- Pastille du menu --------------------------------------------------------------------------

def test_pastille_rien_si_eteint_et_rien(db):
    assert _rendre("{% pastille_assistant %}").strip() == ""


def test_pastille_comptes(tache):
    essais.allumer()
    html = _rendre("{% pastille_assistant %}")
    assert f'href="{URL}"' in html and "assistant-compte" not in html
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A", "note": "B"})
    outils.preparer(_tache(), CODE_PROPRE, {"libelle": "C"})
    html = _rendre("{% pastille_assistant %}")
    assert '<span class="assistant-compte" aria-hidden="true">2</span>' in html
    assert "2 éléments préparés par l'assistant" in html
    assert 'hx-trigger="assistant-change from:body delay:1500ms, every 30s"' in html
    essais.allumer(active=False)  # éteint, mais il reste quelque chose : affichée
    assert ">2</span>" in _rendre("{% pastille_assistant %}")


def test_pastille_page_courante(tache):
    essais.allumer()
    requete = RequestFactory().get(URL)
    html = _rendre("{% pastille_assistant %}", request=requete)
    assert 'aria-current="page"' in html and "?actuel=1" in html


def test_pastille_requete_legere(connecte, tache, django_assert_max_num_queries,
                                 django_assert_num_queries):
    essais.allumer()
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    with django_assert_num_queries(1):  # un seul comptage quand il y a quelque chose
        rendu.rendre_pastille()
    connecte.get(reverse("assistant:compte"))  # session chargée une première fois
    with django_assert_max_num_queries(6):  # session, compte, verrouillage, comptage
        reponse = connecte.get(reverse("assistant:compte"))
    assert ">1</span>" in reponse.content.decode()


# --- Bloc d'accueil -----------------------------------------------------------------------------

def test_resume_rien_si_rien(db):
    essais.allumer()
    assert _rendre("{% resume_assistant %}").strip() == ""


def test_resume_comptes_et_trois_titres(horloge):
    taches = [_tache() for _ in range(4)]
    for t in taches:
        outils.preparer(t, CODE_VALEURS, {"libelle": "A"})
        horloge.avancer(minutes=1)
    html = _rendre("{% resume_assistant %}")
    assert "L'assistant a préparé 4 choses à vérifier" in html
    for t in taches[:3]:
        assert f"Tâche fictive n°{t.pk}" in html
    assert f"Tâche fictive n°{taches[3].pk}" not in html and "et 1 autre" in html
    assert f'href="{URL}"' in html


def test_resume_fragment(connecte, tache):
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A"})
    html = connecte.get(URL + "?fragment=resume").content.decode()
    assert "L'assistant a préparé 1 chose à vérifier" in html


def test_nombre_groupes_et_groupes_coherents(tache):
    outils.preparer(tache, CODE_VALEURS, {"libelle": "A", "note": "B"})
    outils.preparer(_tache(), CODE_PROPRE, {"libelle": "C"})
    groupes, total = a_verifier.groupes()
    assert a_verifier.nombre_groupes() == total == len(groupes) == 2
    assert [g.nombre for g in groupes] == [2, 1]
    assert DemandeIA.objects.count() == 2


def test_propositions_sans_objet_ni_introuvables_ni_cassees(connecte):
    """Une compétence sans objet métier (e-mail collé) : titre = son libellé, lien donné par
    `url_objet(None)`, et jamais « introuvable »."""
    from apps.assistant import a_verifier, registre

    code = "essai.sans_objet"
    registre.enregistrer(registre.Competence(
        code=code, libelle="Demandes lues dans un e-mail",
        preparer=lambda d: None, interpreter=lambda d, r: [],
        presentation="propre", url_objet=lambda objet: "/actes/demandes/assistant/"))
    assert a_verifier.presenter("", None, [code]) == (
        "Demandes lues dans un e-mail", "/actes/demandes/assistant/", False)
    registre.enregistrer(registre.Competence(
        code=code, libelle="Demandes lues dans un e-mail",
        preparer=lambda d: None, interpreter=lambda d, r: [],
        url_objet=lambda objet: "https://exemple.invalid/"))
    assert a_verifier.presenter("", None, [code]) == ("Demandes lues dans un e-mail", "", False)
