"""Modèles de messages personnalisés par établissement et par contact (décision D100,
22/11/2026) : résolution par niveau, héritage champ par champ, retour au niveau
au-dessus (archivé, journalisé sans texte), mêmes garde-fous que le modèle par défaut,
écran « Messages ». Données fictives ; aucun envoi."""
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.documents import modeles_messages as registre
from apps.documents import personnalisation as perso
from apps.documents.models import Envoi, TextePersonnalise
from apps.referentiels.models import Contact, Lieu, TypeContact, TypeLieu
from apps.relances.models import CORPS_RELANCE_1, ParametresRelances
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"
CODE = "relances.relance_1"
OBJET_LIEU = "Les Mimosas : facture {reference}"
OBJET_CONTACT = "Pour Agathe : facture {reference}"
CORPS_LIEU = CORPS_RELANCE_1.replace("Sauf erreur de ma part", "Texte fictif des Mimosas")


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


@pytest.fixture
def lieu(db):
    return Lieu.objects.create(nom_affichage="EHPAD Fictif Les Mimosas", type=TypeLieu.EHPAD,
                               ville="Villefictive")


@pytest.fixture
def contact(db):
    return Contact.objects.create(nom="FICTIF", prenom="Agathe", type=TypeContact.AIDANT)


@pytest.fixture
def autre_contact(db):
    return Contact.objects.create(nom="EXEMPLE", prenom="Bruno", type=TypeContact.TUTEUR_CURATEUR)


def _m():
    return registre.modele(CODE)


def _niveau(m, cible, **changes):
    valeurs = perso.valeurs_du_niveau(m, cible)
    valeurs.update(changes)
    return valeurs


def _personnaliser(**niveaux):
    return perso.personnaliser(ParametresRelances.charger(), (CODE,), **niveaux)


# --- Résolution : contact, sinon établissement, sinon défaut ------------------------------


def test_le_texte_le_plus_precis_l_emporte_champ_par_champ(lieu, contact, autre_contact,
                                                             utilisateur):
    m = _m()
    defaut = ParametresRelances.charger()
    perso.enregistrer(m, perso.Cible(lieu=lieu),
                      _niveau(m, perso.Cible(lieu=lieu), objet_relance_1=OBJET_LIEU,
                              corps_relance_1=CORPS_LIEU), utilisateur)
    perso.enregistrer(m, perso.Cible(contact=contact),
                      _niveau(m, perso.Cible(contact=contact), objet_relance_1=OBJET_CONTACT),
                      utilisateur)

    # Contact et établissement : objet du contact, corps de l'établissement.
    copie = _personnaliser(contact=contact, lieu=lieu)
    assert copie.objet_relance_1 == OBJET_CONTACT and copie.corps_relance_1 == CORPS_LIEU
    assert perso.mention(copie) == ("Texte personnalisé pour « FICTIF Agathe » et « EHPAD "
                                    "Fictif Les Mimosas ».")
    # Contact seul : objet du contact, corps par défaut.
    copie = _personnaliser(contact=contact)
    assert copie.objet_relance_1 == OBJET_CONTACT
    assert copie.corps_relance_1 == defaut.corps_relance_1
    assert perso.mention(copie) == "Texte personnalisé pour « FICTIF Agathe »."
    # Un autre contact dans le même établissement : textes de l'établissement.
    copie = _personnaliser(contact=autre_contact, lieu=lieu)
    assert (copie.objet_relance_1, copie.corps_relance_1) == (OBJET_LIEU, CORPS_LIEU)
    assert perso.mention(copie) == "Texte personnalisé pour « EHPAD Fictif Les Mimosas »."
    # Personne : les paramètres tels quels, sans mention.
    assert _personnaliser(contact=autre_contact) is not None
    assert perso.mention(_personnaliser(contact=autre_contact)) == ""
    assert perso.mention(_personnaliser()) == ""
    # Un autre message n'est pas touché par la personnalisation de celui-ci.
    autre = perso.personnaliser(ParametresRelances.charger(), ("relances.relance_2",),
                                contact=contact, lieu=lieu)
    assert perso.mention(autre) == ""
    # Rien n'a changé dans le modèle par défaut.
    assert ParametresRelances.charger().objet_relance_1 == defaut.objet_relance_1


def test_seuls_les_champs_modifies_sont_stockes_et_suivent_le_defaut(lieu, utilisateur):
    m = _m()
    cible = perso.Cible(lieu=lieu)
    changes = perso.enregistrer(m, cible, _niveau(m, cible, corps_relance_1=CORPS_LIEU),
                                utilisateur)
    assert changes == ["corps_relance_1"]
    assert list(TextePersonnalise.objects.values_list("champ", flat=True)) == ["corps_relance_1"]

    # Le modèle par défaut change ensuite : l'objet non personnalisé le suit.
    valeurs = registre.valeurs_enregistrees(m)
    valeurs["objet_relance_1"] = "Nouveau rappel fictif : {reference}"
    registre.enregistrer(m, valeurs, utilisateur)
    assert perso.valeurs_du_niveau(m, cible)["objet_relance_1"] == \
        "Nouveau rappel fictif : {reference}"
    copie = _personnaliser(lieu=lieu)
    assert copie.objet_relance_1 == "Nouveau rappel fictif : {reference}"
    assert copie.corps_relance_1 == CORPS_LIEU


def test_modifier_archive_l_ancien_texte_sans_rien_supprimer(lieu, utilisateur):
    m = _m()
    cible = perso.Cible(lieu=lieu)
    perso.enregistrer(m, cible, _niveau(m, cible, corps_relance_1=CORPS_LIEU), utilisateur)
    second = CORPS_LIEU.replace("Mimosas", "Mimosas (version 2)")
    perso.enregistrer(m, cible, _niveau(m, cible, corps_relance_1=second), utilisateur)
    assert TextePersonnalise.objects.count() == 2
    (actif,) = TextePersonnalise.objects.actifs()
    assert actif.valeur == second
    # Un texte remis à l'identique du modèle par défaut redevient hérité (archivé).
    perso.enregistrer(m, cible, _niveau(m, cible, corps_relance_1=CORPS_RELANCE_1), utilisateur)
    assert not TextePersonnalise.objects.actifs().exists()
    assert TextePersonnalise.objects.count() == 2
    with pytest.raises(ValidationError):
        TextePersonnalise.objects.all().delete()


def test_revenir_au_niveau_au_dessus(lieu, contact, utilisateur):
    m = _m()
    cible = perso.Cible(contact=contact)
    perso.enregistrer(m, cible, _niveau(m, cible, objet_relance_1=OBJET_CONTACT,
                                        corps_relance_1=CORPS_LIEU), utilisateur)
    assert perso.revenir(m, cible, ["objet_relance_1"], utilisateur) == ["objet_relance_1"]
    copie = _personnaliser(contact=contact)
    assert copie.objet_relance_1 == ParametresRelances.charger().objet_relance_1
    assert copie.corps_relance_1 == CORPS_LIEU
    assert perso.revenir(m, cible, None, utilisateur) == ["corps_relance_1"]
    assert perso.mention(_personnaliser(contact=contact)) == ""
    # Archivé, jamais supprimé ; journal avec le code, le champ et le niveau, sans texte.
    assert TextePersonnalise.objects.count() == 2
    assert TextePersonnalise.objects.filter(archive_le__isnull=False).count() == 2
    retraits = Journal.objects.filter(action="modele_message_perso_retire")
    assert {e.detail["champ"] for e in retraits} == {"objet_relance_1", "corps_relance_1"}
    for entree in Journal.objects.filter(action__startswith="modele_message_perso"):
        assert set(entree.detail) == {"code", "champ", "niveau"}
        assert entree.detail["niveau"] == "contact"
        assert "Agathe" not in str(entree.detail) and "fictif" not in str(entree.detail).lower()


# --- Garde-fous identiques au modèle par défaut ---------------------------------------------


@pytest.mark.parametrize("corps, attendu", [
    (CORPS_RELANCE_1 + " {nom_patient}", "La variable {nom_patient} n'existe pas dans ce texte."),
    (CORPS_RELANCE_1.replace("{reference}", "la facture"),
     "La variable {reference} est obligatoire dans ce texte"),
    ("", "Ce texte ne peut pas être vide."),
])
def test_memes_controles_que_le_modele_par_defaut(lieu, utilisateur, corps, attendu):
    m = _m()
    cible = perso.Cible(lieu=lieu)
    valeurs = _niveau(m, cible, corps_relance_1=corps)
    with pytest.raises(ValidationError) as erreur:
        perso.enregistrer(m, cible, valeurs, utilisateur)
    assert any(attendu in x for x in erreur.value.message_dict["corps_relance_1"])
    # Exactement les erreurs du modèle par défaut.
    assert registre.verifier(m, valeurs).erreurs["corps_relance_1"] == \
        erreur.value.message_dict["corps_relance_1"]
    assert not TextePersonnalise.objects.exists()


def test_un_texte_devenu_invalide_n_est_pas_utilise(lieu, contact):
    # Texte personnalisé qui ne passe plus les contrôles (règle changée depuis, par exemple).
    TextePersonnalise.objects.create(code=CODE, champ="corps_relance_1", contact=contact,
                                     valeur="Texte sans référence ni solde.")
    TextePersonnalise.objects.create(code=CODE, champ="objet_relance_1", lieu=lieu,
                                     valeur=OBJET_LIEU)
    copie = _personnaliser(contact=contact, lieu=lieu)
    assert copie.corps_relance_1 == ParametresRelances.charger().corps_relance_1
    assert copie.objet_relance_1 == OBJET_LIEU
    assert perso.mention(copie) == (
        "Texte personnalisé pour « EHPAD Fictif Les Mimosas ». Le texte personnalisé pour "
        "« FICTIF Agathe » n'est pas utilisé : il ne passe plus les contrôles ; corrigez-le "
        "dans l'écran Messages.")


def test_la_copie_personnalisee_ne_s_enregistre_jamais(lieu, utilisateur):
    m = _m()
    cible = perso.Cible(lieu=lieu)
    perso.enregistrer(m, cible, _niveau(m, cible, corps_relance_1=CORPS_LIEU), utilisateur)
    copie = _personnaliser(lieu=lieu)
    with pytest.raises(ValidationError):
        copie.save()
    assert ParametresRelances.charger().corps_relance_1 == CORPS_RELANCE_1


def test_un_seul_niveau_par_ligne(lieu, contact):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        TextePersonnalise.objects.create(code=CODE, champ="corps_relance_1", lieu=lieu,
                                         contact=contact, valeur="x")
    TextePersonnalise.objects.create(code=CODE, champ="corps_relance_1", lieu=lieu, valeur="a")
    with pytest.raises(IntegrityError), transaction.atomic():
        TextePersonnalise.objects.create(code=CODE, champ="corps_relance_1", lieu=lieu,
                                         valeur="b")


# --- Écran « Messages » -------------------------------------------------------------------


def _url(nom="message", code=CODE, pour=None):
    url = reverse(f"documents:{nom}", kwargs={"code": code})
    return f"{url}?pour={pour}" if pour else url


def test_session_exigee_pour_les_nouvelles_adresses(client, utilisateur, lieu):
    connexion = reverse("socle:connexion")
    for methode, nom in (("get", "message_chercher"), ("post", "message_revenir")):
        reponse = getattr(client, methode)(_url(nom))
        assert reponse.status_code == 302 and connexion in reponse["Location"], nom


def test_selecteur_et_niveau_par_defaut(connecte, lieu):
    html = connecte.get(_url()).content.decode()
    for attendu in ("Pour qui est ce texte ?", "Modèle par défaut", "Pour un établissement…",
                    "Pour un contact…", "le texte le plus précis l'emporte"):
        assert attendu in html, attendu
    assert "Déjà personnalisés" not in html and 'name="pour"' not in html
    # Recherche au fil de la frappe.
    reponse = connecte.get(_url("message_chercher"), {"type": "lieu", "q": "mimo"})
    assert reponse.status_code == 200
    assert "EHPAD Fictif Les Mimosas" in reponse.content.decode()
    assert f"?pour=lieu-{lieu.pk}" in reponse.content.decode()
    vide = connecte.get(_url("message_chercher"), {"type": "contact", "q": "zzz"})
    assert "Aucun contact ne correspond à « zzz »." in vide.content.decode()
    assert connecte.get(_url("message_chercher"), {"type": "x"}).status_code == 404


def test_ecran_personnaliser_pour_un_etablissement(connecte, lieu, utilisateur):
    pour = f"lieu-{lieu.pk}"
    html = connecte.get(_url(pour=pour)).content.decode()
    assert "Texte personnalisé pour l&#x27;établissement « EHPAD Fictif Les Mimosas »" in html
    assert html.count("Suit le modèle par défaut") == 2
    assert f'name="pour" value="{pour}"' in html
    assert "Revenir au texte d'origine" not in html  # remplacé à ce niveau

    # Aperçu en direct : le champ changé « sera personnalisé », rien n'est enregistré.
    valeurs = {"pour": pour, **_niveau(_m(), None, corps_relance_1=CORPS_LIEU)}
    apercu = connecte.post(_url("message_apercu"), valeurs).content.decode()
    assert "Sera personnalisé pour « EHPAD Fictif Les Mimosas »" in apercu
    assert "Texte fictif des Mimosas" in apercu and "Avec les textes personnalisés pour l&#x27;établissement" in apercu
    assert not TextePersonnalise.objects.exists()

    # Enregistrer : seul le corps est stocké ; retour au même niveau.
    reponse = connecte.post(_url("message_enregistrer"), valeurs)
    assert reponse.status_code == 302 and reponse["Location"] == _url(pour=pour)
    (texte,) = TextePersonnalise.objects.actifs()
    assert (texte.champ, texte.lieu, texte.contact, texte.cree_par) == \
        ("corps_relance_1", lieu, None, utilisateur)
    assert ParametresRelances.charger().corps_relance_1 == CORPS_RELANCE_1
    page = connecte.get(reponse["Location"]).content.decode()
    assert "Texte enregistré pour l&#x27;établissement « EHPAD Fictif Les Mimosas »" in page
    assert "Personnalisé pour « EHPAD Fictif Les Mimosas »" in page
    assert "Suit le modèle par défaut" in page  # l'objet, toujours hérité
    assert "1 texte sur 2 lui est propre" in page
    assert "Revenir au modèle par défaut pour ce texte" in page
    assert "Déjà personnalisés : 1 établissement ou contact" in page
    assert "dont celui-ci" in page
    # La liste des messages marque celui qui est personnalisé.
    assert 'class="etiquette etiquette-perso" title="Personnalisé pour EHPAD Fictif' in page
    # Le modèle par défaut, lui, n'a pas bougé et liste les niveaux personnalisés.
    defaut = connecte.get(_url()).content.decode()
    assert "Déjà personnalisés" in defaut and "Texte fictif des Mimosas" not in defaut
    assert Envoi.objects.count() == 0


def test_ecran_refuse_un_texte_invalide_et_revient_au_defaut(connecte, lieu, contact):
    pour = f"contact-{contact.pk}"
    valeurs = {"pour": pour, **_niveau(_m(), None,
                                       objet_relance_1="Rappel {reference} {patient}")}
    reponse = connecte.post(_url("message_enregistrer"), valeurs)
    html = reponse.content.decode()
    assert reponse.status_code == 422
    assert "La variable {patient} n&#x27;existe pas dans ce texte." in html
    assert "Rien n&#x27;est enregistré" in html and not TextePersonnalise.objects.exists()

    valeurs = {"pour": pour, **_niveau(_m(), None, objet_relance_1=OBJET_CONTACT)}
    connecte.post(_url("message_enregistrer"), valeurs)
    assert TextePersonnalise.objects.actifs().count() == 1
    page = connecte.get(_url(pour=pour)).content.decode()
    assert "Texte personnalisé pour le contact « FICTIF Agathe » (aidant)" in page
    assert "suit celui de l'établissement concerné" in page
    # Revenir au modèle par défaut (tout le message) : archivé, pas supprimé.
    reponse = connecte.post(_url("message_revenir"), {"pour": pour})
    assert reponse.status_code == 302 and reponse["Location"] == _url(pour=pour)
    assert not TextePersonnalise.objects.actifs().exists()
    assert TextePersonnalise.objects.count() == 1
    assert Journal.objects.filter(action="modele_message_perso_retire").count() == 1
    page = connecte.get(reponse["Location"]).content.decode()
    assert "suit de nouveau le modèle par défaut" in page
    # Adresses invalides.
    assert connecte.get(_url(pour="lieu-99999")).status_code == 404
    assert connecte.get(_url(pour="patient-1")).status_code == 404
    assert connecte.post(_url("message_revenir")).status_code == 404
    assert connecte.post(_url("message_revenir"), {"pour": pour, "champ": "x"}
                         ).status_code == 404


def test_l_assistant_n_est_pas_propose_pour_un_niveau_personnalise(connecte, lieu,
                                                                     monkeypatch):
    from apps.assistant import services as assistant

    monkeypatch.setattr(assistant, "actif", lambda: True)
    monkeypatch.setattr("apps.assistant.templatetags.assistant.aides_a_la_demande",
                        lambda *a, **k: True, raising=False)
    html = connecte.get(_url(pour=f"lieu-{lieu.pk}")).content.decode()
    assert "Demander à l&#x27;assistant de reformuler" not in html
    assert 'id="messages-veille"' not in html
