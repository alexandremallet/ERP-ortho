"""L'assistant aide à reformuler un modèle de message (``documents.reformuler``) : mise en
file seulement à la demande et assistant allumé ; garde-fous de ``interpreter`` par table
de cas ; « Utiliser ce texte » ne sauvegarde pas ; journal sans texte ; écran « À
vérifier ». Réponses simulées (aucun appel réseau), données fictives."""
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.assistant import a_verifier, essais, services
from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.documents import modeles_messages as registre
from apps.documents import reformulation
from apps.documents.models import Envoi, MessageType
from apps.relances.models import CORPS_RELANCE_1, ParametresRelances
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"
CODE = "relances.relance_1"
CHAMP = "corps_relance_1"
COURTOIS = CORPS_RELANCE_1.replace("Avec mes remerciements,", "Avec mes sincères remerciements,")


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture
def utilisateur(db):
    compte = get_user_model().objects.create_user(username="gestion-fictive",
                                                  password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Gestionnaire"))
    return compte


@pytest.fixture
def connecte(client, utilisateur):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    return client


def _formulaire(**changes):
    parametres = ParametresRelances.charger()
    valeurs = {"objet_relance_1": parametres.objet_relance_1, CHAMP: parametres.corps_relance_1}
    valeurs.update(changes)
    return valeurs


def _demander(connecte, style="courtois", **changes):
    donnees = _formulaire(**changes)
    donnees.update({"champ": CHAMP, "style": style})
    return connecte.post(reverse("documents:message_reformuler", kwargs={"code": CODE}), donnees)


# --- Mise en file -------------------------------------------------------------------------


def test_rien_n_est_demande_assistant_eteint(connecte):
    reponse = _demander(connecte)
    assert reponse.status_code == 200
    assert "L&#x27;assistant est éteint : rien n&#x27;a été demandé" in reponse.content.decode()
    assert DemandeIA.objects.count() == 0 and MessageType.objects.count() == 0


def test_reformuler_masque_sans_les_aides_a_la_demande(connecte):
    """Décision D74 : « reformuler » est une aide à la demande, masquée par défaut."""
    essais.allumer(aides_a_la_demande=False)
    page = connecte.get(reverse("documents:message", kwargs={"code": CODE})).content.decode()
    assert "Demander à l" not in page and "Plus courtois" not in page
    essais.allumer()
    page = connecte.get(reverse("documents:message", kwargs={"code": CODE})).content.decode()
    assert "Plus courtois" in page


def test_mise_en_file_a_la_demande_seulement(connecte):
    essais.allumer()
    # Afficher l'écran ou l'aperçu ne demande rien à l'assistant.
    connecte.get(reverse("documents:message", kwargs={"code": CODE}))
    connecte.post(reverse("documents:message_apercu", kwargs={"code": CODE}), _formulaire())
    assert DemandeIA.objects.count() == 0
    page = connecte.get(reverse("documents:message", kwargs={"code": CODE})).content.decode()
    assert "Plus courtois" in page and "Corriger les fautes" in page
    texte_saisi = CORPS_RELANCE_1.replace("Sauf erreur de ma part", "Texte saisi non enregistré")
    reponse = _demander(connecte, **{CHAMP: texte_saisi})
    assert reponse.status_code == 200
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    assert "L'assistant prépare une version « Plus courtois »" in reponse.content.decode()
    (demande,) = DemandeIA.objects.all()
    assert demande.competence == "documents.reformuler"
    assert demande.cle == f"documents.reformuler:{CODE}:{CHAMP}:courtois"
    assert demande.entree == {"code": CODE, "champ": CHAMP, "style": "courtois",
                              "texte": texte_saisi}
    assert demande.objet() == MessageType.objects.get(code=CODE)
    # Même demande encore en file : pas de doublon.
    _demander(connecte)
    assert DemandeIA.objects.count() == 1
    # Style inconnu : refusé.
    assert _demander(connecte, style="poetique").status_code == 422
    assert Proposition.objects.count() == 0


# --- Requête et réponse --------------------------------------------------------------------


def test_consigne_et_taille_de_la_requete(connecte):
    essais.allumer()
    _demander(connecte, style="ferme")
    with essais.reponses_simulees({reformulation.CODE: {"texte": COURTOIS}}) as client:
        services.traiter_file()
    (requete,) = client.requetes
    assert "Garde exactement les variables entre accolades" in requete.systeme
    assert "plus ferme" in requete.systeme and '{"texte"' in requete.systeme
    assert CORPS_RELANCE_1 in requete.utilisateur
    assert requete.max_jetons == reformulation.jetons_max(CORPS_RELANCE_1)
    assert 300 < requete.max_jetons < 800  # proportionné au texte (environ 160 mots)
    assert requete.schema["required"] == ["texte"]


def test_proposition_utiliser_sans_enregistrer(connecte, utilisateur):
    essais.allumer()
    _demander(connecte)
    with essais.reponses_simulees({reformulation.CODE: {"texte": COURTOIS}}):
        services.traiter_file()
    (proposition,) = Proposition.objects.all()
    assert proposition.valeur == COURTOIS and proposition.champ == CHAMP
    # La veille de l'écran affiche la proposition sous le champ, avec son aperçu.
    html = connecte.post(reverse("documents:message_propositions", kwargs={"code": CODE}),
                         _formulaire()).content.decode()
    assert 'id="propositions-msg-corps_relance_1" hx-swap-oob="true"' in html
    assert "Proposition de l'assistant : Plus courtois" in html
    assert "Avec mes sincères remerciements," in html and "EXEMPLE Paul – 2026-0000" in html
    # « Utiliser ce texte » : placé dans le champ, rien d'enregistré.
    reponse = connecte.post(reverse("documents:message_utiliser",
                                    kwargs={"code": CODE, "pk": proposition.pk}), _formulaire())
    html = reponse.content.decode()
    assert reponse.status_code == 200 and 'id="editeur"' in html
    assert "Avec mes sincères remerciements," in html
    assert "Rien n&#x27;est encore enregistré" in html
    assert ParametresRelances.charger().corps_relance_1 == CORPS_RELANCE_1
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.ACCEPTEE
    assert not Journal.objects.filter(action="modele_message_modifie").exists()
    # Puis « Enregistrer » : c'est là seulement que le texte change.
    connecte.post(reverse("documents:message_enregistrer", kwargs={"code": CODE}),
                  _formulaire(**{CHAMP: COURTOIS}))
    assert ParametresRelances.charger().corps_relance_1 == COURTOIS
    # Journal : codes et identifiants, jamais le texte.
    for entree in Journal.objects.all():
        assert "sincères" not in str(entree.detail) and "Madame" not in str(entree.detail)
    assert Envoi.objects.count() == 0


def test_ignorer(connecte):
    essais.allumer()
    _demander(connecte)
    with essais.reponses_simulees({reformulation.CODE: {"texte": COURTOIS}}):
        services.traiter_file()
    (proposition,) = Proposition.objects.all()
    reponse = connecte.post(reverse("documents:message_ignorer",
                                    kwargs={"code": CODE, "pk": proposition.pk}), _formulaire())
    assert reponse.status_code == 200
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.IGNOREE
    assert "sincères" not in reponse.content.decode()


def test_proposition_ecartee_affichee_simplement(connecte):
    essais.allumer()
    _demander(connecte)
    retiree = CORPS_RELANCE_1.replace(" (BIC {bic})", "")
    with essais.reponses_simulees({reformulation.CODE: {"texte": retiree}}):
        services.traiter_file()
    (demande,) = DemandeIA.objects.all()
    assert demande.statut == StatutDemande.ECHEC
    assert demande.message_erreur == ("L'assistant a retiré une variable ({bic}) : proposition "
                                      "écartée.")
    assert Proposition.objects.count() == 0
    html = connecte.get(reverse("documents:message", kwargs={"code": CODE})).content.decode()
    assert "« Plus courtois » : L&#x27;assistant a retiré une variable ({bic})" in html


def test_mode_simule_exemple_accepte():
    """L'exemple du mode simulé passe les garde-fous (formule de politesse modifiée)."""
    essais.allumer()
    for style in ("courtois", "ferme", "court", "fautes"):
        reformulation.demander(CODE, CHAMP, style, CORPS_RELANCE_1)
    services.traiter_file()  # client simulé des tests : réponse = Competence.exemple
    assert DemandeIA.objects.filter(statut=StatutDemande.TERMINEE).count() == 4
    valeurs = {p.demande.entree["style"]: p.valeur for p in Proposition.objects.all()}
    assert "Avec mes sincères remerciements," in valeurs["courtois"]
    assert valeurs["court"].endswith("Merci,\n\n{signature}")


def test_ecran_a_verifier():
    essais.allumer()
    reformulation.demander(CODE, CHAMP, "courtois", CORPS_RELANCE_1)
    services.traiter_file()
    groupes, total = a_verifier.groupes()
    assert total == 1
    (groupe,) = groupes
    assert groupe.titre == "Message « Première relance »"
    assert groupe.url == reverse("documents:message", kwargs={"code": CODE})
    assert groupe.standard == []  # présentation propre : on vérifie sur l'écran du message


# --- Garde-fous de interpreter : table de cas ---------------------------------------------------

BASE = ("Madame, Monsieur,\n\nLa facture {reference} du {date_facture}, de {montant}, reste due : "
        "{solde}. Merci de payer sous 30 jours par virement (IBAN {iban}) ou par chèque à "
        "l'ordre de {ordre_cheque}.\n\nAvec mes remerciements,\n\n{signature}")


@pytest.mark.parametrize("style, propose, motif", [
    ("courtois", BASE.replace("Avec mes remerciements,", "Avec mes sincères remerciements,"), ""),
    ("fautes", BASE.replace("Merci de payer", "Merci de bien vouloir payer"), ""),
    ("court", BASE.replace("Madame, Monsieur,", "Bonjour,"), ""),
    ("courtois", BASE, "L'assistant n'a rien changé au texte."),
    ("courtois", BASE.replace(" (IBAN {iban})", ""),
     "L'assistant a retiré une variable ({iban}) : proposition écartée."),
    ("courtois", BASE + " {telephone}",
     "L'assistant a ajouté une variable ({telephone}) : proposition écartée."),
    ("courtois", BASE.replace("{solde}", "{reste}"),
     "L'assistant a modifié une variable ({solde} remplacée par {reste}) : proposition écartée."),
    ("courtois", BASE.replace("{montant}", "{montant"),
     "L'assistant a abîmé une variable (accolade mal fermée) : proposition écartée."),
    ("ferme", BASE.replace("30 jours", "15 jours"),
     "L'assistant a changé un nombre (montant, délai ou date) : proposition écartée."),
    ("ferme", BASE.replace("reste due", "reste due depuis 2 mois"),
     "L'assistant a changé un nombre (montant, délai ou date) : proposition écartée."),
    ("courtois", BASE + "\n\n" + "Merci encore de votre confiance et de votre patience. " * 6,
     "La proposition de l'assistant est beaucoup trop longue : proposition écartée."),
    ("courtois", "{reference} {date_facture} {montant} {solde} 30 {iban} {ordre_cheque} "
                 "{signature}",
     "La proposition de l'assistant est beaucoup trop courte : proposition écartée."),
    ("court", BASE.replace("Avec mes remerciements,", "Avec mes plus sincères et chaleureux "
                                                       "remerciements,"),
     "La proposition de l'assistant est plus longue que le texte d'origine : proposition "
     "écartée."),
    ("courtois", BASE.replace("reste due", "reste due pour le bilan de déglutition"),
     "L'assistant a ajouté un mot médical (« déglutition ») : proposition écartée."),
])
def test_garde_fous(style, propose, motif):
    m = registre.modele(CODE)
    champ = m.champ(CHAMP)
    assert reformulation.motif_ecart(m, champ, style, BASE, propose) == motif


def test_garde_fou_validation_de_l_application():
    """Mêmes variables, mêmes nombres, longueur correcte, mais refusé par l'application."""
    m = registre.modele("ordonnances.lignes_patient")
    champ = m.champ("gabarit_identite")
    origine = "{patient}, né(e) le {date_naissance}"
    motif = reformulation.motif_ecart(m, champ, "courtois", origine,
                                      "{patient:>12}, né(e) le {date_naissance}")
    assert motif.startswith("La proposition ne respecte pas les règles de ce message (Une "
                            "variable s'écrit seulement {nom}")
    # Médecin : une demande de date ajoutée est écartée.
    m = registre.modele("ordonnances.courrier")
    champ = m.champ("phrase_regularisation")
    origine = "Pourriez-vous établir une ordonnance de régularisation ?"
    motif = reformulation.motif_ecart(m, champ, "courtois", origine,
                                      "Pourriez-vous établir une ordonnance datée du bilan ?")
    assert motif == ("L'assistant a ajouté une demande de date pour l'ordonnance : proposition "
                     "écartée.")
