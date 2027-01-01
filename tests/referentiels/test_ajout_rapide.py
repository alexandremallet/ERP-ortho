"""Fenêtre « + » : créer une fiche sans quitter l'écran (décision D101) — données fictives.

Mêmes règles que la création habituelle (homonymes, entité exigée dans un site à deux
entités, journal d'audit), action liée faite dans la même requête (lier au patient,
rattacher au lieu), et une réponse finale qui ne porte que l'identifiant et le libellé.
"""
import html as html_texte
import re
from datetime import date

import pytest
from django.template import Context, Template
from django.urls import reverse

from apps.referentiels.forms import est_un_portable
from apps.referentiels.models import (Contact, ContactLieu, ContactPatient, EntiteFacturation,
                                      Lieu, ModeFacturation, Patient, RoleContact, TypeContact,
                                      TypeLieu)
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


def _url(genre: str) -> str:
    return reverse("referentiels:ajout_rapide", args=[genre])


def _resultat(reponse) -> dict:
    """Attributs data-* du fragment « fiche créée »."""
    texte = reponse.content.decode()
    trouve = re.search(r"<div[^>]*data-ajout-rapide-resultat[^>]*>", texte, re.S)
    assert trouve, f"pas de résultat : {texte[:500]}"
    return {nom: html_texte.unescape(valeur)
            for nom, valeur in re.findall(r'data-([a-z-]+)="([^"]*)"', trouve.group(0))}


@pytest.fixture
def maison():
    return Lieu.objects.create(nom_affichage="Résidence fictive Les Essais", type=TypeLieu.EHPAD)


@pytest.fixture
def site():
    lieu = Lieu.objects.create(nom_affichage="Pôle fictif des Essais", type=TypeLieu.SMR,
                               mode_facturation=ModeFacturation.ETABLISSEMENT_MENSUEL)
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif")
    smr = EntiteFacturation.objects.create(lieu=lieu, nom="SMR fictif")
    return lieu, ehpad, smr


# --- Formulaire de la fenêtre --------------------------------------------------------------


def test_formulaire_patient_pre_rempli(connecte, maison):
    reponse = connecte.get(_url("patient"), {"ctx_lieu": maison.pk, "nom": "Fictivon"}, **HX)
    assert reponse.status_code == 200
    texte = reponse.content.decode()
    assert "Nouveau patient" in texte
    assert 'value="Fictivon"' in texte
    assert f'<option value="{maison.pk}" selected>' in texte
    assert "data-ajout-rapide-fermer" in texte  # « Annuler » toujours présent
    assert 'id="ajout-rapide-nom"' in texte


def test_lieu_impose_en_mode_strict(connecte, maison):
    texte = connecte.get(_url("patient"), {"ctx_lieu": maison.pk, "ctx_strict": "1"}).content.decode()
    assert f'type="hidden" name="lieu_de_vie" value="{maison.pk}"' in texte
    assert "Lieu de vie : <strong>Résidence fictive Les Essais</strong>" in texte


def test_genre_inconnu(connecte):
    assert connecte.get(_url("lieu")).status_code == 404


# --- Création -------------------------------------------------------------------------------


def test_patient_cree_trace_et_rendu(connecte, maison, utilisateur):
    reponse = connecte.post(_url("patient"), {
        "nom": "Fictivon", "prenom": "Albertine", "date_naissance": "1938-04-02",
        "lieu_de_vie": maison.pk, "ctx_lieu": maison.pk}, **HX)
    assert reponse.status_code == 200
    patient = Patient.objects.get()
    resultat = _resultat(reponse)
    assert resultat["pk"] == str(patient.pk)
    assert resultat["libelle"] == "FICTIVON Albertine"
    assert resultat["lieu"] == str(maison.pk)
    assert "né(e) le 02/04/1938" in resultat["detail"]
    assert resultat["message"] == "Fiche créée et choisie."
    trace = Journal.objects.get(action="creation", objet_id=patient.pk)
    assert trace.detail == {"doublon_signale": False, "origine": "ajout_rapide"}
    assert trace.utilisateur == utilisateur


def test_mode_strict_refuse_un_autre_lieu(connecte, maison):
    ailleurs = Lieu.objects.create(nom_affichage="Domicile fictif", type=TypeLieu.DOMICILE)
    reponse = connecte.post(_url("patient"), {
        "nom": "Fictivon", "prenom": "Albertine", "lieu_de_vie": ailleurs.pk,
        "ctx_lieu": maison.pk, "ctx_strict": "1"}, **HX)
    assert reponse.status_code == 422
    assert not Patient.objects.exists()


def test_homonyme_propose_puis_utiliser_celui_ci(connecte, maison):
    existant = Patient.objects.create(nom="Fictivon", prenom="Albertine", lieu_de_vie=maison)
    donnees = {"nom": "fictivon", "prenom": "albertine", "lieu_de_vie": maison.pk,
               "ctx_lieu": maison.pk, "ctx_strict": "1"}
    reponse = connecte.post(_url("patient"), donnees, **HX)
    texte = reponse.content.decode()
    assert "Existe peut-être déjà" in texte
    assert f'name="utiliser" value="{existant.pk}"' in texte
    assert "Créer quand même" in texte
    assert Patient.objects.count() == 1

    reponse = connecte.post(_url("patient"), {**donnees, "utiliser": existant.pk}, **HX)
    resultat = _resultat(reponse)
    assert resultat["pk"] == str(existant.pk)
    assert resultat["message"] == "Fiche existante choisie."
    assert Patient.objects.count() == 1

    reponse = connecte.post(_url("patient"), {**donnees, "creer_quand_meme": "1"}, **HX)
    assert _resultat(reponse)["pk"] != str(existant.pk)
    assert Patient.objects.count() == 2
    assert Journal.objects.filter(action="creation", detail__doublon_signale=True).exists()


def test_homonyme_d_un_autre_lieu_non_utilisable_en_mode_strict(connecte, maison):
    ailleurs = Lieu.objects.create(nom_affichage="Domicile fictif", type=TypeLieu.DOMICILE)
    existant = Patient.objects.create(nom="Fictivon", prenom="Albertine", lieu_de_vie=ailleurs)
    donnees = {"nom": "Fictivon", "prenom": "Albertine", "lieu_de_vie": maison.pk,
               "ctx_lieu": maison.pk, "ctx_strict": "1"}
    texte = connecte.post(_url("patient"), donnees, **HX).content.decode()
    assert "Existe peut-être déjà" in texte
    assert 'name="utiliser"' not in texte
    assert "changez d&#x27;abord son lieu de vie" in texte
    # Même forcé, le choix est refusé côté serveur.
    reponse = connecte.post(_url("patient"), {**donnees, "utiliser": existant.pk}, **HX)
    assert reponse.status_code == 422
    assert "data-ajout-rapide-resultat" not in reponse.content.decode()


def test_site_a_deux_entites_demande_l_entite_dans_la_fenetre(connecte, site):
    lieu, ehpad, smr = site
    texte = connecte.get(_url("patient"), {"ctx_lieu": lieu.pk}).content.decode()
    assert "Partie de l'établissement (obligatoire)" in texte
    assert f'name="entite" value="{smr.pk}"' in texte
    donnees = {"nom": "Fictivon", "prenom": "Rose", "lieu_de_vie": lieu.pk, "ctx_lieu": lieu.pk}
    reponse = connecte.post(_url("patient"), donnees, **HX)
    assert reponse.status_code == 422
    assert not Patient.objects.exists()
    assert "Choisissez à quelle partie" in reponse.content.decode()

    reponse = connecte.post(_url("patient"), {**donnees, "entite": smr.pk}, **HX)
    patient = Patient.objects.get()
    assert _resultat(reponse)["pk"] == str(patient.pk)
    assert patient.entite_facturation == smr
    assert Journal.objects.filter(action="patient_entite", objet_id=patient.pk).exists()


def test_bloc_entites_suit_le_lieu_choisi(connecte, site, maison):
    lieu, ehpad, _smr = site
    texte = connecte.get(_url("patient"), {"bloc": "entites", "lieu_de_vie": lieu.pk}).content.decode()
    assert f'value="{ehpad.pk}"' in texte
    texte = connecte.get(_url("patient"), {"bloc": "entites", "lieu_de_vie": maison.pk}).content.decode()
    assert "entite" not in texte


def test_medecin_cree(connecte):
    reponse = connecte.post(_url("medecin"), {"nom": "Essai", "prenom": "Paul"}, **HX)
    medecin = Contact.objects.get()
    assert medecin.type == TypeContact.MEDECIN
    assert _resultat(reponse)["libelle"] == "ESSAI Paul"


def test_contact_lie_au_patient_avec_son_role(connecte, maison):
    patient = Patient.objects.create(nom="Fictivon", prenom="Rose", lieu_de_vie=maison)
    texte = connecte.get(_url("contact"), {"ctx_patient": patient.pk}).content.decode()
    assert "Rôle auprès du patient" in texte
    reponse = connecte.post(_url("contact"), {
        "nom": "Fictivon", "prenom": "Marc", "type": TypeContact.AIDANT, "role": "payeur",
        "telephone": "06 00 00 00 01", "email": "", "ctx_patient": patient.pk}, **HX)
    contact = Contact.objects.get()
    assert contact.telephone_portable == "06 00 00 00 01" and contact.telephone_fixe == ""
    lien = ContactPatient.objects.get()
    assert (lien.patient, lien.contact, lien.role) == (patient, contact, RoleContact.PAYEUR)
    assert lien.payeur_par_defaut
    assert "lié(e) au patient (Payeur)" in _resultat(reponse)["message"]
    assert Journal.objects.filter(action="lien_contact", objet_id=patient.pk).exists()


def test_notaire_type_et_role_imposes(connecte, maison):
    patient = Patient.objects.create(nom="Fictivon", prenom="Rose", lieu_de_vie=maison,
                                     date_deces=date(2026, 10, 1))
    contexte = {"ctx_patient": patient.pk, "ctx_role": "notaire"}
    texte = connecte.get(_url("contact"), contexte).content.decode()
    assert 'name="type"' not in texte and 'name="role"' not in texte
    connecte.post(_url("contact"), {**contexte, "nom": "Étude fictive", "telephone": "01 00 00 00 02"}, **HX)
    notaire = Contact.objects.get()
    assert notaire.type == TypeContact.NOTAIRE and notaire.telephone_fixe == "01 00 00 00 02"
    assert patient.notaire() == notaire


def test_notaire_refuse_pour_un_patient_vivant(connecte, maison):
    patient = Patient.objects.create(nom="Fictivon", prenom="Rose", lieu_de_vie=maison)
    reponse = connecte.post(_url("contact"), {"ctx_patient": patient.pk, "ctx_role": "notaire",
                                              "nom": "Étude fictive"}, **HX)
    assert reponse.status_code == 422
    assert not Contact.objects.exists()
    assert "data-ajout-rapide-fermer" in reponse.content.decode()


def test_contact_rattache_au_lieu(connecte, maison):
    connecte.post(_url("contact"), {"nom": "Essai", "type": TypeContact.IDEC,
                                    "fonction": "IDEC de jour", "ctx_rattacher": maison.pk}, **HX)
    lien = ContactLieu.objects.get()
    # Refonte D141 : plus de « Fonction sur place » ; la fonction se lit dans le type.
    assert lien.lieu == maison and lien.fonction == "" and lien.contact.type == TypeContact.IDEC


def test_patient_archive_refuse(connecte, maison):
    patient = Patient.objects.create(nom="Fictivon", prenom="Rose", lieu_de_vie=maison)
    patient.archiver()
    reponse = connecte.post(_url("contact"), {"ctx_patient": patient.pk, "nom": "Essai",
                                              "role": "aidant"}, **HX)
    assert reponse.status_code == 422
    assert not Contact.objects.exists()


@pytest.mark.parametrize("numero, portable", [
    ("06 12 34 56 78", True), ("07.12.34.56.78", True), ("+33 6 12 34 56 78", True),
    ("01 23 45 67 89", False), ("05 00 00 00 00", False), ("", False)])
def test_portable_ou_fixe(numero, portable):
    assert est_un_portable(numero) is portable


# --- Bouton ---------------------------------------------------------------------------------


def test_balise_du_bouton(maison):
    gabarit = Template('{% load ajout_rapide %}{% ajout_rapide "patient" mode="radios" '
                       'cible="#choix" champ="patient" recherche="#q" lieu=lieu strict=True %}')
    texte = gabarit.render(Context({"lieu": maison}))
    assert 'aria-label="Ajouter un patient"' in texte
    assert f'data-ajout-rapide="/dossiers/ajout-rapide/patient/?ctx_lieu={maison.pk}&amp;ctx_strict=1"' in texte
    assert 'data-mode="radios"' in texte and 'data-cible="#choix"' in texte
    assert 'type="button"' in texte
