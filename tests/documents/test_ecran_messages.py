"""Écran « Messages » : session exigée, édition, aperçu en direct sans enregistrement,
« Enregistrer » (validation de l'application, message simple), « Annuler mes
changements », « Revenir au texte d'origine », avertissements, journal sans texte, aucun
envoi créé. Données fictives."""
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.documents.models import Envoi
from apps.relances.models import CORPS_RELANCE_1, ParametresRelances
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"
CODE = "relances.relance_1"
REFERENCE = "EXEMPLE Paul – 2026-0000"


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


def _valeurs(**changes):
    parametres = ParametresRelances.charger()
    valeurs = {"objet_relance_1": parametres.objet_relance_1,
               "corps_relance_1": parametres.corps_relance_1}
    valeurs.update(changes)
    return valeurs


def test_session_exigee(client, utilisateur):
    connexion = reverse("socle:connexion")
    for methode, nom, kwargs in (
            ("get", "messages", {}), ("get", "message", {"code": CODE}),
            ("post", "message_apercu", {"code": CODE}),
            ("post", "message_enregistrer", {"code": CODE}),
            ("post", "message_origine", {"code": CODE}),
            ("post", "message_reformuler", {"code": CODE}),
            ("post", "message_propositions", {"code": CODE}),
            ("post", "message_utiliser", {"code": CODE, "pk": 1}),
            ("post", "message_ignorer", {"code": CODE, "pk": 1})):
        donnees = _valeurs(corps_relance_1="x") if methode == "post" else None
        reponse = getattr(client, methode)(reverse(f"documents:{nom}", kwargs=kwargs), donnees)
        assert reponse.status_code == 302 and reponse["Location"].startswith(connexion), nom
    assert ParametresRelances.charger().corps_relance_1 == CORPS_RELANCE_1


def test_liste_et_editeur(connecte):
    reponse = connecte.get(reverse("documents:messages"))
    assert reponse.status_code == 200
    page = connecte.get(reverse("documents:message", kwargs={"code": CODE}))
    html = page.content.decode()
    assert page.status_code == 200
    for attendu in ("Première relance", "Factures", "Relances", "Médecins", "Comptes rendus",
                    "Visites", 'name="corps_relance_1"', 'data-inserer="{reference}"',
                    "Enregistrer", "Annuler mes changements", "Revenir au texte d'origine",
                    "Exemple inventé", REFERENCE, 'aria-current="page"',
                    "30 jours après l&#x27;envoi de la facture"):
        assert attendu in html, attendu
    # Assistant éteint par défaut : pas de bouton de reformulation.
    assert "Plus courtois" not in html
    assert connecte.get(reverse("documents:message", kwargs={"code": "inconnu.x"})
                        ).status_code == 404
    assert Envoi.objects.count() == 0


def test_apercu_en_direct_sans_enregistrement(connecte):
    corps = CORPS_RELANCE_1.replace("Sauf erreur de ma part", "Texte fictif d'essai")
    reponse = connecte.post(reverse("documents:message_apercu", kwargs={"code": CODE}),
                            _valeurs(corps_relance_1=corps))
    html = reponse.content.decode()
    assert reponse.status_code == 200
    assert 'id="apercu"' in html and "Texte fictif d&#x27;essai, la facture " + REFERENCE in html
    assert 'hx-swap-oob="true"' in html and "Modifié, pas encore enregistré" in html
    assert ParametresRelances.charger().corps_relance_1 == CORPS_RELANCE_1
    assert not Journal.objects.filter(action="modele_message_modifie").exists()
    assert Envoi.objects.count() == 0


def test_apercu_signale_les_erreurs_et_avertissements(connecte):
    url = reverse("documents:message_apercu", kwargs={"code": CODE})
    html = connecte.post(url, _valeurs(corps_relance_1=CORPS_RELANCE_1 + " {nom_patient}")
                         ).content.decode()
    assert "La variable {nom_patient} n&#x27;existe pas dans ce texte." in html
    assert "Aperçu impossible tant que le texte contient une erreur" in html
    html = connecte.post(url, _valeurs(corps_relance_1=CORPS_RELANCE_1 + "\nBilan de "
                                                                         "déglutition.")
                         ).content.decode()
    # Décision D94 (15/11/2026) : plus d'alerte « mots médicaux » ; l'aperçu est fait.
    assert "Mot médical" not in html and "donnée de santé" not in html and REFERENCE in html
    html = connecte.post(reverse("documents:message_apercu",
                                 kwargs={"code": "ordonnances.courrier"}),
                         {"phrase_regularisation": "Pourriez-vous établir une ordonnance "
                                                   "datée du 01/09/2026 ?"}).content.decode()
    assert "on ne demande jamais au médecin de dater une ordonnance" in html
    # Décision D93 : la référence est désormais obligatoire dans l'objet de la déclaration.
    html = connecte.post(reverse("documents:message_apercu",
                                 kwargs={"code": "relances.declaration"}),
                         {"objet_declaration": "Succession de {defunt}"}).content.decode()
    assert "La variable {reference} est obligatoire dans ce texte" in html


def test_enregistrer(connecte, utilisateur):
    url = reverse("documents:message_enregistrer", kwargs={"code": CODE})
    corps = CORPS_RELANCE_1.replace("Sauf erreur de ma part", "Texte fictif enregistré")
    reponse = connecte.post(url, _valeurs(corps_relance_1=corps))
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("documents:message", kwargs={"code": CODE})
    assert ParametresRelances.charger().corps_relance_1 == corps
    (entree,) = Journal.objects.filter(action="modele_message_modifie")
    assert entree.detail == {"code": CODE, "champ": "corps_relance_1"}
    assert "fictif" not in str(entree.detail) and entree.utilisateur == utilisateur
    page = connecte.get(reponse["Location"]).content.decode()
    assert "Message enregistré." in page and "Texte fictif enregistré" in page
    assert Envoi.objects.count() == 0


def test_enregistrer_refuse_une_variable_inconnue(connecte):
    url = reverse("documents:message_enregistrer", kwargs={"code": CODE})
    reponse = connecte.post(url, _valeurs(objet_relance_1="Rappel {reference} {patient}"))
    html = reponse.content.decode()
    assert reponse.status_code == 422
    assert "La variable {patient} n&#x27;existe pas dans ce texte." in html
    assert "Rien n&#x27;est enregistré" in html
    assert 'value="Rappel {reference} {patient}"' in html  # la saisie est gardée
    assert ParametresRelances.charger().objet_relance_1 == "Rappel : facture {reference}"
    assert not Journal.objects.filter(action="modele_message_modifie").exists()


def test_annuler_et_revenir_au_texte_d_origine(connecte):
    parametres = ParametresRelances.charger()
    parametres.corps_relance_1 = CORPS_RELANCE_1.replace("Sauf erreur de ma part", "Version fictive")
    parametres.save()
    # « Annuler mes changements » : la page recharge les textes enregistrés.
    page = connecte.get(reverse("documents:message", kwargs={"code": CODE})).content.decode()
    assert "Version fictive" in page
    # « Revenir au texte d'origine » : les champs reprennent le texte livré, sans enregistrer.
    reponse = connecte.post(reverse("documents:message_origine", kwargs={"code": CODE}),
                            _valeurs())
    html = reponse.content.decode()
    assert reponse.status_code == 200
    assert "Texte d&#x27;origine remis dans les champs" in html
    assert "Sauf erreur de ma part" in html and "Modifications pas encore enregistrées" in html
    assert "Version fictive" in ParametresRelances.charger().corps_relance_1
    assert Envoi.objects.count() == 0
