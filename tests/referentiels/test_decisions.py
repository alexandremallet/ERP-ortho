"""Fiches des référentiels et décisions du 13/11/2026 — données fictives.

- D12 : patient d'un site à plusieurs entités (EHPAD, SMR) : choix forcé de l'entité à la
  création rapide, au changement de lieu de vie et sur la fiche ;
- D22 : ordre des moyens de contact d'un médecin ;
- D45 : notaire chargé de la succession d'un patient décédé.
"""
import html as html_texte
import re
from datetime import date

import pytest
from django.urls import reverse

from apps.referentiels.models import (Canal, Contact, ContactPatient, EntiteFacturation, Lieu,
                                      ModeFacturation, Patient, RoleContact, TypeContact,
                                      TypeLieu)
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def site():
    lieu = Lieu.objects.create(nom_affichage="Pôle fictif des Essais", type=TypeLieu.SMR,
                               mode_facturation=ModeFacturation.ETABLISSEMENT_MENSUEL)
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif")
    smr = EntiteFacturation.objects.create(lieu=lieu, nom="SMR fictif")
    return lieu, ehpad, smr


@pytest.fixture
def maison():
    return Lieu.objects.create(nom_affichage="Résidence fictive Les Essais", type=TypeLieu.EHPAD)


def _fenetre(html: str) -> str:
    trouve = re.search(r"<dialog[^>]*data-fenetre-obligatoire.*?</dialog>", html, re.S)
    assert trouve, "fenêtre de choix absente"
    return html_texte.unescape(trouve.group(0))


def _page(client, url) -> str:
    reponse = client.get(url)
    assert reponse.status_code == 200
    return reponse.content.decode()


# --- D12 : entité de facturation ------------------------------------------------------------


def test_creation_d_un_patient_dans_un_site_a_deux_entites(connecte, site):
    lieu, ehpad, smr = site
    url = reverse("referentiels:creer_patient")
    donnees = {"nom": "Essaifictif", "prenom": "Rose", "lieu_de_vie": lieu.pk}
    reponse = connecte.post(url, donnees)
    assert reponse.status_code == 200
    assert not Patient.objects.exists()
    fenetre = _fenetre(reponse.content.decode())
    assert "Pôle fictif des Essais facture séparément : EHPAD fictif, SMR fictif." in fenetre
    assert "À laquelle rattacher ESSAIFICTIF Rose ?" in fenetre
    assert 'name="nom" value="Essaifictif"' in fenetre
    assert "data-fenetre-fermer" in fenetre  # « Revenir au formulaire sans créer »

    reponse = connecte.post(url, {**donnees, "entite": ehpad.pk})
    assert reponse.status_code == 302
    patient = Patient.objects.get()
    assert patient.entite_facturation == ehpad
    assert Journal.objects.filter(action="patient_entite", objet_id=patient.pk).exists()


def test_creation_dans_un_lieu_sans_entite_inchangee(connecte, maison):
    reponse = connecte.post(reverse("referentiels:creer_patient"),
                            {"nom": "Essaifictif", "prenom": "Rose", "lieu_de_vie": maison.pk})
    assert reponse.status_code == 302
    assert Patient.objects.get().entite_facturation is None


def test_changement_de_lieu_vers_un_site_a_deux_entites(connecte, site, maison):
    lieu, _ehpad, smr = site
    patient = Patient.objects.create(nom="Essaifictif", prenom="Rose", lieu_de_vie=maison)
    url = reverse("referentiels:edition", args=["patient", patient.pk, "lieu_de_vie"])
    reponse = connecte.post(url, {"lieu_de_vie": lieu.pk}, **HX)
    assert reponse.status_code == 200
    html = reponse.content.decode()
    patient.refresh_from_db()
    assert patient.lieu_de_vie == maison  # rien n'est enregistré avant le choix
    assert 'id="zone-fenetre" hx-swap-oob="true"' in html
    fenetre = _fenetre(html)
    assert f'name="lieu_de_vie" value="{lieu.pk}"' in fenetre
    assert "Garder l'ancien lieu de vie" in fenetre
    assert "Non enregistré" in html

    reponse = connecte.post(reverse("referentiels:patient_entite", args=[patient.pk]),
                            {"entite": smr.pk, "lieu_de_vie": lieu.pk})
    assert reponse.status_code == 302
    patient.refresh_from_db()
    assert patient.lieu_de_vie == lieu and patient.entite_facturation == smr
    assert Journal.objects.filter(action="modification", objet_id=patient.pk,
                                  detail__champ="lieu_de_vie").exists()


def test_la_fiche_patient_force_le_choix(connecte, site):
    lieu, ehpad, _smr = site
    patient = Patient.objects.create(nom="Essaifictif", prenom="Rose", lieu_de_vie=lieu)
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    fenetre = _fenetre(page)
    assert reverse("referentiels:patient_entite", args=[patient.pk]) in fenetre
    # Pas d'annulation : seule autre sortie, corriger un lieu de vie erroné.
    assert "Annuler" not in fenetre
    assert "Ce n'est pas son lieu de vie : le changer" in fenetre
    connecte.post(reverse("referentiels:patient_entite", args=[patient.pk]), {"entite": ehpad.pk})
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    assert "data-fenetre-obligatoire" not in page


def test_choix_d_une_entite_d_un_autre_lieu_refuse(connecte, site, maison):
    lieu, _ehpad, _smr = site
    etrangere = EntiteFacturation.objects.create(lieu=maison, nom="Entité étrangère")
    patient = Patient.objects.create(nom="Essaifictif", prenom="Rose", lieu_de_vie=lieu)
    reponse = connecte.post(reverse("referentiels:patient_entite", args=[patient.pk]),
                            {"entite": etrangere.pk})
    assert reponse.status_code == 302
    patient.refresh_from_db()
    assert patient.entite_facturation is None


# --- D22 : ordre des moyens de contact d'un médecin ------------------------------------------


def _medecin(**champs) -> Contact:
    return Contact.objects.create(type=TypeContact.MEDECIN, nom="Docteurfictif", prenom="Alex",
                                  **champs)


def _ordre(page: str) -> list[str]:
    bloc = re.search(r'<section[^>]*id="ordre-canaux".*?</section>', page, re.S).group(0)
    return re.findall(r'data-canal="([a-z]+)"', bloc)


def test_ordre_affiche_avec_les_adresses(connecte):
    medecin = _medecin(email="dr.fictif@exemple.invalid")
    page = _page(connecte, reverse("referentiels:contact", args=[medecin.pk]))
    assert "Dans quel ordre le contacter" in page
    assert len(_ordre(page)) == 4 and set(_ordre(page)) == {"email", "apicrypt", "mssante",
                                                             "courrier"}
    bloc = re.search(r'<section[^>]*id="ordre-canaux".*?</section>', page, re.S).group(0)
    assert "dr.fictif@exemple.invalid" in bloc
    assert bloc.count("adresse non renseignée") == 3
    # L'ancien champ « canal préféré » n'est plus à l'écran.
    assert "canal_prefere" not in page


def test_monter_descendre_et_revenir_au_defaut(connecte):
    medecin = _medecin()
    url_fiche = reverse("referentiels:contact", args=[medecin.pk])
    url = reverse("referentiels:ordre_canaux", args=[medecin.pk])
    depart = _ordre(_page(connecte, url_fiche))
    dernier = depart[-1]

    reponse = connecte.post(url, {"canal": dernier, "sens": "monter"})
    assert reponse.status_code == 302 and reponse["Location"].endswith("#ordre-canaux")
    attendu = depart[:-2] + [depart[-1], depart[-2]]
    medecin.refresh_from_db()
    assert medecin.ordre_canaux == attendu
    assert _ordre(_page(connecte, url_fiche)) == attendu

    connecte.post(url, {"canal": attendu[0], "sens": "descendre"})
    medecin.refresh_from_db()
    assert medecin.ordre_canaux[:2] == [attendu[1], attendu[0]]
    traces = Journal.objects.filter(action="ordre_canaux", objet_id=medecin.pk)
    assert traces.count() == 2
    assert traces.order_by("pk").first().detail == {"ordre": attendu}

    page = _page(connecte, url_fiche)
    assert "Revenir à l'ordre par défaut" in page
    connecte.post(url, {"defaut": "1"})
    medecin.refresh_from_db()
    assert medecin.ordre_canaux == []
    assert _ordre(_page(connecte, url_fiche)) == depart
    assert Journal.objects.filter(action="ordre_canaux", objet_id=medecin.pk,
                                  detail__ordre="defaut").exists()


def test_monter_le_premier_ne_change_rien_et_saisie_inconnue_refusee(connecte):
    medecin = _medecin()
    url = reverse("referentiels:ordre_canaux", args=[medecin.pk])
    premier = _ordre(_page(connecte, reverse("referentiels:contact", args=[medecin.pk])))[0]
    connecte.post(url, {"canal": premier, "sens": "monter"})
    connecte.post(url, {"canal": "pigeon", "sens": "monter"})
    medecin.refresh_from_db()
    assert medecin.ordre_canaux == []
    assert not Journal.objects.filter(action="ordre_canaux").exists()


def test_ancien_canal_prefere_repris_puis_efface_au_retour_par_defaut(connecte):
    medecin = _medecin(canal_prefere=Canal.COURRIER)
    url_fiche = reverse("referentiels:contact", args=[medecin.pk])
    assert _ordre(_page(connecte, url_fiche))[0] == "courrier"
    connecte.post(reverse("referentiels:ordre_canaux", args=[medecin.pk]), {"defaut": "1"})
    medecin.refresh_from_db()
    assert medecin.canal_prefere == "" and _ordre(_page(connecte, url_fiche))[0] != "courrier"


def test_pas_de_bloc_pour_un_autre_contact(connecte):
    aidant = Contact.objects.create(type=TypeContact.AIDANT, nom="Aidantfictif")
    assert 'id="ordre-canaux"' not in _page(connecte, reverse("referentiels:contact",
                                                               args=[aidant.pk]))


# --- D45 : notaire de la succession ---------------------------------------------------------


@pytest.fixture
def defunt(maison):
    return Patient.objects.create(nom="Essaifictif", prenom="Rose", lieu_de_vie=maison,
                                  date_deces=date(2026, 10, 1))


def test_type_et_role_notaire_dans_les_listes(connecte, defunt):
    page = _page(connecte, reverse("referentiels:creer_contact"))
    assert '<option value="notaire">Notaire</option>' in page
    page = _page(connecte, reverse("referentiels:patient", args=[defunt.pk]))
    assert '<option value="notaire">Notaire (succession)</option>' in page


def test_encadre_succession_absent_pour_un_patient_vivant(connecte, maison):
    vivant = Patient.objects.create(nom="Vivantfictif", prenom="Paul", lieu_de_vie=maison)
    page = _page(connecte, reverse("referentiels:patient", args=[vivant.pk]))
    assert 'id="succession"' not in page and "Renseigner le notaire" not in page


def test_renseigner_le_notaire_par_creation_rapide(connecte, defunt):
    page = _page(connecte, reverse("referentiels:patient", args=[defunt.pk]))
    assert 'id="succession"' in page and "Renseigner le notaire" in page
    reponse = connecte.post(reverse("referentiels:creer_notaire", args=[defunt.pk]), {
        "nom": "Étude notariale fictive", "email": "etude@exemple.invalid",
        "telephone_fixe": "01 00 00 00 99"})
    assert reponse.status_code == 302
    notaire = Contact.objects.get(type=TypeContact.NOTAIRE)
    assert defunt.notaire() == notaire
    lien = ContactPatient.objects.get(patient=defunt, contact=notaire)
    assert lien.role == RoleContact.NOTAIRE
    page = _page(connecte, reverse("referentiels:patient", args=[defunt.pk]))
    bloc = re.search(r'<section[^>]*id="succession".*?</section>', page, re.S).group(0)
    assert "ÉTUDE NOTARIALE FICTIVE" in bloc.upper()
    assert "etude@exemple.invalid" in bloc and "01 00 00 00 99" in bloc
    assert "Renseigner le notaire" not in bloc


def test_renseigner_un_notaire_existant(connecte, defunt):
    notaire = Contact.objects.create(type=TypeContact.NOTAIRE, nom="Notairefictif",
                                     prenom="Maître")
    Contact.objects.create(type=TypeContact.AIDANT, nom="Notairefictif", prenom="Homonyme")
    url = reverse("referentiels:chercher_contacts")
    html = connecte.get(url, {"pour": "notaire", "cible": defunt.pk, "q": "notairefictif"}) \
        .content.decode()
    assert "Choisir ce notaire" in html
    assert html.count('name="contact"') == 1  # seuls les contacts de type notaire
    assert 'name="role" value="notaire"' in html
    connecte.post(reverse("referentiels:lier_contact", args=[defunt.pk]),
                  {"contact": notaire.pk, "role": RoleContact.NOTAIRE})
    assert defunt.notaire() == notaire


def test_creation_du_notaire_refusee_pour_un_patient_vivant(connecte, maison):
    vivant = Patient.objects.create(nom="Vivantfictif", prenom="Paul", lieu_de_vie=maison)
    connecte.post(reverse("referentiels:creer_notaire", args=[vivant.pk]), {"nom": "Étude"})
    assert not Contact.objects.filter(type=TypeContact.NOTAIRE).exists()


def test_date_de_deces_saisie_fait_apparaitre_l_encadre(connecte, maison):
    patient = Patient.objects.create(nom="Essaifictif", prenom="Rose", lieu_de_vie=maison)
    reponse = connecte.post(reverse("referentiels:edition",
                                    args=["patient", patient.pk, "date_deces"]),
                            {"date_deces": "2026-10-01"}, **HX)
    html = reponse.content.decode()
    assert 'id="bloc-succession" hx-swap-oob="true"' in html
    assert "Renseigner le notaire" in html
