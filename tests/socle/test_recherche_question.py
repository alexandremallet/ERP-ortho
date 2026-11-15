"""« Demander à l'assistant » depuis la recherche (compétence socle.question) : mise en
file seulement assistant allumé et pour une phrase ; schéma fermé (enum) ; garde-fous de
l'interprétation ; la destination « avec terme » passe par la recherche par mots ; rien ne
s'ouvre sans le geste de l'utilisateur ; ni la question ni le terme dans les journaux.
Réponses simulées seulement (aucun réseau)."""
import html as html_module
import json
import logging
import re

import pytest
from django.urls import reverse

from apps.assistant import a_verifier, essais, registre, services
from apps.assistant.models import DemandeIA, Proposition, StatutProposition
from apps.socle import ia
from apps.socle.models import Journal

QUESTION = "Quelles factures sont encore impayées ?"
TEMOIN = "Zorglubienne"


@pytest.fixture
def patients(db):
    from apps.referentiels.models import Lieu, Patient

    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Glycines")
    unique = Patient.objects.create(nom="Pimprenelle", prenom="Odette", lieu_de_vie=lieu)
    Patient.objects.create(nom="Doublonnet", prenom="Ariane", lieu_de_vie=lieu)
    Patient.objects.create(nom="Doublonnet", prenom="Basile", lieu_de_vie=lieu)
    return {"lieu": lieu, "unique": unique}


def _panneau(client, texte):
    return client.post(reverse("socle:recherche_panneau"), {"q": texte},
                       HTTP_HX_REQUEST="true").content.decode()


def _poser(client, texte):
    return client.post(reverse("socle:recherche_question"), {"q": texte},
                       HTTP_HX_REQUEST="true")


# --- Mise en file -------------------------------------------------------------------------


def test_assistant_eteint_pas_d_option_ni_de_demande(connecte):
    assert "Demander à l'assistant" not in _panneau(connecte, QUESTION)
    reponse = _poser(connecte, QUESTION)
    assert "éteint" in reponse.content.decode()
    assert not DemandeIA.objects.filter(competence=ia.CODE).exists()


@pytest.mark.parametrize("texte, phrase", [
    ("factures impayées", False),
    ("factures encore impayées", False),          # trois mots, sans « ? »
    ("les factures encore impayées", True),       # quatre mots
    ("impayées ?", True),                         # point d'interrogation
    ("?", False),                                 # aucun mot
])
def test_option_et_mise_en_file_pour_une_phrase(connecte, texte, phrase):
    essais.allumer()
    assert ("Demander à l'assistant" in _panneau(connecte, texte)) is phrase
    reponse = _poser(connecte, texte)
    assert DemandeIA.objects.filter(competence=ia.CODE).exists() is phrase
    if phrase:
        assert reponse.status_code == 200
        assert "L'assistant cherche… (cela peut prendre une minute)" in reponse.content.decode()
        assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    else:
        assert reponse.status_code == 422


def test_question_masquee_sans_les_aides_a_la_demande(connecte):
    """Décision D74 : « Demander à l'assistant » est une aide à la demande, masquée par
    défaut ; la recherche elle-même reste."""
    essais.allumer(aides_a_la_demande=False)
    panneau = _panneau(connecte, QUESTION)
    assert "Demander à l'assistant" not in panneau
    assert "Tous les résultats sur une page" in panneau
    page = connecte.get(reverse("socle:recherche"), {"q": QUESTION}).content.decode()
    assert "Demander à l'assistant : «" not in page and 'id="recherche-page-champ"' in page
    essais.allumer()
    assert "Demander à l'assistant" in _panneau(connecte, QUESTION)


def test_meme_question_une_seule_demande_en_file(connecte):
    essais.allumer()
    _poser(connecte, QUESTION)
    _poser(connecte, QUESTION)
    assert DemandeIA.objects.filter(competence=ia.CODE).count() == 1


def test_sans_javascript_la_question_ramene_a_la_page(connecte):
    essais.allumer()
    reponse = connecte.post(reverse("socle:recherche_question"), {"q": QUESTION})
    assert reponse.status_code == 302 and reponse["Location"] == reverse("socle:recherche")
    page = connecte.get(reverse("socle:recherche")).content.decode()
    assert "Réponses de l'assistant à vos questions" in page and "impayées" in page


# --- Requête et schéma ------------------------------------------------------------------


def test_schema_ferme_et_consigne_courte():
    assert len(ia.DESTINATIONS) <= 25
    assert ia.SCHEMA["properties"]["destination"]["enum"] == [*ia.CODES, "aucune"]
    assert ia.SCHEMA["additionalProperties"] is False
    assert set(ia.SCHEMA["required"]) == {"destination", "terme", "mots"}
    assert ia.SYSTEME.endswith("Si rien ne correspond, réponds aucune.")
    assert len(ia.SYSTEME) < 450
    for d in ia.DESTINATIONS:
        assert len(d.description.split()) <= 9, d.code
        assert bool(d.nom_url) != d.avec_terme, d.code
    assert {d.code for d in ia.DESTINATIONS if d.avec_terme} == {
        "patient", "contact", "lieu", "facture"}


def test_chaque_destination_mene_a_une_adresse(db):
    for d in ia.DESTINATIONS:
        if not d.avec_terme:
            assert ia.adresse({"destination": d.code}).startswith("/"), d.code


def test_requete_envoyee(connecte):
    essais.allumer()
    _poser(connecte, QUESTION)
    with essais.reponses_simulees({ia.CODE: {"destination": "impayes", "terme": None,
                                             "mots": ["impayées"]}}) as client:
        services.traiter_file()
    requete = client.requetes[0]
    assert QUESTION in requete.utilisateur
    assert "impayes : " in requete.utilisateur and "patient : " in requete.utilisateur
    assert requete.max_jetons == 80 and requete.raisonnement is False
    assert requete.schema == ia.SCHEMA and requete.images == ()


# --- Interprétation (table de cas) -------------------------------------------------------


@pytest.mark.parametrize("donnees, phrase, attendu", [
    # destination valide sans terme
    ({"destination": "impayes", "terme": None, "mots": ["impayées"]},
     "Quelles factures sont impayées ?", ("impayes", None)),
    # mots sans accents ni casse, mots entiers
    ({"destination": "cheques", "terme": None, "mots": ["CHEQUES"]},
     "Où sont les chèques à déposer ?", ("cheques", None)),
    # avec terme présent dans la phrase
    ({"destination": "patient", "terme": "Pimprenelle", "mots": ["dossier"]},
     "Ouvre le dossier de Mme Pimprenelle", ("patient", "Pimprenelle")),
    # terme inventé : écarté → destination « avec terme » sans terme
    ({"destination": "patient", "terme": "Dupont", "mots": ["dossier"]},
     "Ouvre le dossier de Mme Pimprenelle", ("aucune", "terme")),
    # terme inventé sur une destination sans terme : seulement ignoré
    ({"destination": "tarifs", "terme": "bilan", "mots": ["tarifs"]},
     "Montre-moi les tarifs actuels svp", ("tarifs", None)),
    # mots absents de la phrase : réponse écartée
    ({"destination": "impayes", "terme": None, "mots": ["créances"]},
     "Quelles factures sont impayées ?", ("aucune", None)),
    # mot présent seulement comme morceau d'un autre mot : écarté (mots entiers)
    ({"destination": "relances", "terme": None, "mots": ["relance"]},
     "Faut-il des relances cette semaine ?", ("aucune", None)),
    # aucun mot donné
    ({"destination": "impayes", "terme": None, "mots": []},
     "Quelles factures sont impayées ?", ("aucune", None)),
    # code hors liste : écarté
    ({"destination": "comptabilite", "terme": None, "mots": ["factures"]},
     "Quelles factures sont impayées ?", ("aucune", None)),
    # « aucune »
    ({"destination": "aucune", "terme": None, "mots": []},
     "Quel temps fera-t-il demain ?", ("aucune", None)),
    # réponse illisible
    (None, "Quelles factures sont impayées ?", ("aucune", None)),
])
def test_interpreter_par_table_de_cas(donnees, phrase, attendu):
    projets = ia.projets(donnees, phrase)
    assert len(projets) == 1
    projet = projets[0]
    assert projet.information is True
    code, terme = attendu
    assert projet.valeur["destination"] == code
    if code == "aucune":
        message = ia.MESSAGE_SANS_TERME if terme == "terme" else ia.MESSAGE_AUCUNE
        assert projet.libelle == message
    else:
        assert projet.valeur["terme"] == terme
        assert projet.libelle.startswith("Ouvrir : ")


def test_figure_dans_mots_entiers():
    assert ia.figure_dans("en attente", "Les factures EN ATTENTE de paiement")
    assert not ia.figure_dans("attente", "Les factures attentes")
    assert not ia.figure_dans("", "texte")
    assert not ia.figure_dans(None, "texte")


def test_exemple_du_mode_simule():
    class Demande:
        def __init__(self, question):
            self.entree = {"question": question}

    assert ia.exemple(Demande(QUESTION))["destination"] == "impayes"
    assert ia.exemple(Demande("Où en est la facture 2026-0012 ?")) == {
        "destination": "facture", "terme": "2026-0012", "mots": ["2026-0012"]}
    assert ia.exemple(Demande("Ouvre le dossier du patient Pimprenelle"))["terme"] == \
        "Pimprenelle"
    assert ia.exemple(Demande("Quel temps fera-t-il demain ?"))["destination"] == "aucune"
    for question in (QUESTION, "Ouvre le dossier du patient Pimprenelle",
                     "Où sont les chèques à déposer ?", "Que veut dire ALD ?"):
        projet = ia.projets(ia.exemple(Demande(question)), question)[0]
        assert projet.valeur["destination"] != "aucune", question


# --- Parcours : réponse, lien, geste -----------------------------------------------------


def _repondre(connecte, question, donnees):
    essais.allumer()
    demande = DemandeIA.objects.get(pk=int(re.search(
        r'recherche-question-(\d+)', _poser(connecte, question).content.decode()).group(1)))
    with essais.reponses_simulees({ia.CODE: donnees}):
        services.traiter_file()
    return demande


def _etat(connecte, demande):
    return connecte.post(reverse("socle:recherche_question_etat"), {"demande": demande.pk},
                         HTTP_HX_REQUEST="true")


def _texte(reponse) -> str:
    return html_module.unescape(reponse.content.decode())


def test_rien_ne_s_ouvre_sans_geste_puis_le_lien_mene_a_l_ecran(connecte):
    demande = _repondre(connecte, QUESTION, {"destination": "impayes", "terme": None,
                                             "mots": ["impayées"]})
    reponse = _etat(connecte, demande)
    html = _texte(reponse)
    assert reponse.status_code == 200 and "HX-Redirect" not in reponse
    assert "Ouvrir : Factures en attente de paiement" in html
    assert "d'après les mots « impayées »" in html
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    proposition = Proposition.objects.get(demande=demande)
    assert proposition.statut == StatutProposition.PROPOSEE  # rien d'ouvert ni de décidé
    ouvrir = connecte.post(reverse("socle:recherche_question_ouvrir"),
                           {"proposition": proposition.pk})
    assert ouvrir.status_code == 302 and ouvrir["Location"] == reverse("paiements:creances")
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.IGNOREE  # « vue »


def test_en_cours_le_bloc_se_redemande(connecte):
    essais.allumer()
    html = _poser(connecte, QUESTION).content.decode()
    assert 'hx-trigger="every 2s"' in html
    assert reverse("socle:recherche_question_etat") in html


def test_destination_avec_terme_resultat_unique(connecte, patients):
    question = "Ouvre le dossier de Mme Pimprenelle"
    demande = _repondre(connecte, question, {"destination": "patient", "terme": "Pimprenelle",
                                             "mots": ["dossier"]})
    proposition = Proposition.objects.get(demande=demande)
    assert proposition.valeur == {"destination": "patient", "terme": "Pimprenelle"}
    ouvrir = connecte.post(reverse("socle:recherche_question_ouvrir"),
                           {"proposition": proposition.pk})
    assert ouvrir["Location"] == reverse("referentiels:patient", args=[patients["unique"].pk])


def test_destination_avec_terme_plusieurs_resultats(connecte, patients):
    question = "Ouvre le dossier de Mme Doublonnet"
    demande = _repondre(connecte, question, {"destination": "patient", "terme": "Doublonnet",
                                             "mots": ["dossier"]})
    proposition = Proposition.objects.get(demande=demande)
    ouvrir = connecte.post(reverse("socle:recherche_question_ouvrir"),
                           {"proposition": proposition.pk})
    assert ouvrir["Location"] == reverse("socle:recherche") + "?q=Doublonnet&groupe=patients"


def test_aucune_destination_information_seulement(connecte):
    demande = _repondre(connecte, "Quel temps fera-t-il demain ?",
                        {"destination": "aucune", "terme": None, "mots": []})
    html = _texte(_etat(connecte, demande))
    assert ia.MESSAGE_AUCUNE in html
    assert reverse("socle:recherche_question_ouvrir") not in html
    proposition = Proposition.objects.get(demande=demande)
    reponse = connecte.post(reverse("socle:recherche_question_vu"),
                            {"proposition": proposition.pk}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.IGNOREE


def test_visible_dans_a_verifier_et_sur_la_page_de_recherche(connecte):
    _repondre(connecte, QUESTION, {"destination": "impayes", "terme": None,
                                   "mots": ["impayées"]})
    groupes, _ = a_verifier.groupes()
    assert [(g.titre, g.url) for g in groupes] == [
        ("Trouver l'écran qui répond à une question", reverse("socle:recherche"))]
    assert registre.competence(ia.CODE).presentation == "propre"
    page = _texte(connecte.get(reverse("socle:recherche")))
    assert f"« {QUESTION} »" in page
    assert "Ouvrir : Factures en attente de paiement" in page


def test_reponse_invalide_hors_enum_n_ouvre_rien(connecte):
    demande = _repondre(connecte, QUESTION, {"destination": "comptabilite", "terme": None,
                                             "mots": ["factures"]})
    demande.refresh_from_db()
    assert demande.statut in ("en_attente", "echec")  # refusée par le schéma, réessayée
    assert not Proposition.objects.filter(demande=demande).exists()


def test_ni_question_ni_terme_dans_les_journaux(connecte, patients, caplog):
    from apps.referentiels.models import Patient

    Patient.objects.create(nom=TEMOIN, prenom="Fictive", lieu_de_vie=patients["lieu"])
    question = f"Ouvre le dossier de Mme {TEMOIN}"
    with caplog.at_level(logging.INFO):
        demande = _repondre(connecte, question, {"destination": "patient", "terme": TEMOIN,
                                                 "mots": ["dossier"]})
        _etat(connecte, demande)
        proposition = Proposition.objects.get(demande=demande)
        connecte.post(reverse("socle:recherche_question_ouvrir"),
                      {"proposition": proposition.pk})
    assert TEMOIN.lower() not in caplog.text.lower()
    actions = set()
    for action, detail in Journal.objects.values_list("action", "detail"):
        actions.add(action)
        assert TEMOIN.lower() not in json.dumps(detail, ensure_ascii=False).lower()
    assert {"ia_demande_creee", "ia_demande_terminee", "ia_proposition_ignoree"} <= actions


def test_proposition_d_une_autre_competence_refusee(connecte):
    reponse = connecte.post(reverse("socle:recherche_question_ouvrir"), {"proposition": "999"})
    assert reponse.status_code == 400
    assert connecte.post(reverse("socle:recherche_question_etat"),
                         {"demande": "abc"}).status_code == 400
