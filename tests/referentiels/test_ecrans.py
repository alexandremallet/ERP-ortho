"""Écrans du lot 1 « Référentiels » (brief §3, §6.1, §12) — données entièrement fictives."""
from datetime import date

import pytest
from django.contrib import admin
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from apps.referentiels.models import (ALD, Contact, ContactLieu, ContactPatient,
                                      EntiteFacturation, Lieu, MesureProtection,
                                      ModeFacturation, Patient, RoleContact, TypeContact,
                                      TypeLieu)
from apps.referentiels.views import FOURNISSEURS_HISTORIQUE, donnees_arbre, enregistrer_historique
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def lieu():
    return Lieu.objects.create(nom_affichage="Résidence Les Tilleuls (fictive)",
                               nom_simple="Les Tilleuls", type=TypeLieu.EHPAD, code_postal="99000")


@pytest.fixture
def patient(lieu):
    return Patient.objects.create(nom="Testard", prenom="Hélène", date_naissance=date(1935, 4, 2),
                                  lieu_de_vie=lieu)


def _contact(nom, prenom="", type=TypeContact.AIDANT, **champs):
    return Contact.objects.create(nom=nom, prenom=prenom, type=type, **champs)


def _url_edition(objet, champ):
    return reverse("referentiels:edition", args=[objet._meta.model_name, objet.pk, champ])


def _page(client, url):
    reponse = client.get(url)
    assert reponse.status_code == 200
    return reponse.content.decode()


# --- Critère du lot 1 : une modification en ligne survit au rechargement -------------

def test_edition_en_ligne_d_un_lieu_survit_au_rechargement(connecte, lieu):
    reponse = connecte.post(_url_edition(lieu, "ville"), {"ville": "Villefictive"}, **HX)
    assert reponse.status_code == 200
    assert "Enregistré ✓" in reponse.content.decode()
    page = _page(connecte, reverse("referentiels:lieu", args=[lieu.pk]))
    assert 'value="Villefictive"' in page
    lieu.refresh_from_db()
    assert lieu.ville == "Villefictive"


def test_edition_en_ligne_d_un_patient_survit_au_rechargement(connecte, patient):
    reponse = connecte.post(_url_edition(patient, "mutuelle"), {"mutuelle": "Mutuelle fictive"}, **HX)
    assert reponse.status_code == 200
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    assert 'value="Mutuelle fictive"' in page


def test_edition_en_ligne_d_un_contact_survit_au_rechargement(connecte):
    c = _contact("Fictif", "Paul")
    reponse = connecte.post(_url_edition(c, "telephone_portable"),
                            {"telephone_portable": "0600000000"}, **HX)
    assert reponse.status_code == 200
    page = _page(connecte, reverse("referentiels:contact", args=[c.pk]))
    assert 'value="0600000000"' in page


def test_le_point_d_edition_du_socle_marche_aussi(connecte, lieu):
    reponse = connecte.post(f"/edition/referentiels/lieu/{lieu.pk}/telephone/",
                            {"telephone": "0100000000"}, **HX)
    assert reponse.status_code == 200
    assert 'value="0100000000"' in _page(connecte, reverse("referentiels:lieu", args=[lieu.pk]))


def test_les_champs_des_fiches_pointent_vers_l_edition_en_ligne(connecte, patient):
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    assert f'hx-post="/dossiers/edition/patient/{patient.pk}/nom/"' in page
    assert 'hx-trigger="change"' in page
    assert "modifier" not in page.lower().replace("modifiable", "")


def test_valeur_invalide_422_rien_n_est_enregistre(connecte, patient):
    reponse = connecte.post(_url_edition(patient, "numero_securite_sociale"),
                            {"numero_securite_sociale": "123"}, **HX)
    assert reponse.status_code == 422
    assert "15 chiffres" in reponse.content.decode()
    patient.refresh_from_db()
    assert patient.numero_securite_sociale == ""


def test_champ_non_declare_404(connecte, patient):
    assert connecte.post(_url_edition(patient, "cle_rapprochement"), {"x": "y"}).status_code == 404
    assert connecte.post(reverse("referentiels:edition", args=["tache", 1, "libelle"]),
                         {"libelle": "x"}).status_code == 404


# --- Champs importants vides, selon l'objet ------------------------------------------

def _classe_du_bloc(html, objet, champ):
    ident = f'id="champ-referentiels-{objet._meta.model_name}-{objet.pk}-{champ}"'
    debut = html.index(ident)
    return html[html.rindex("<div", 0, debut):debut]


def test_medecin_e_mail_ou_apicrypt_adeli_en_gris(connecte):
    medecin = _contact("Docteur", "Fictif", type=TypeContact.MEDECIN)
    page = _page(connecte, reverse("referentiels:contact", args=[medecin.pk]))
    for champ in ("email", "adresse_apicrypt", "adeli", "rpps", "telephone_secretariat"):
        assert "champ-vide-important" in _classe_du_bloc(page, medecin, champ), champ
    assert "champ-vide-important" not in _classe_du_bloc(page, medecin, "telephone_portable")

    # L'adresse Apicrypt suffit : l'e-mail n'est plus signalé (rendu hors bande).
    reponse = connecte.post(_url_edition(medecin, "adresse_apicrypt"),
                            {"adresse_apicrypt": "docteur.fictif@apicrypt.example"}, **HX)
    html = reponse.content.decode()
    assert 'hx-swap-oob="true"' in html
    assert "champ-vide-important" not in _classe_du_bloc(html, medecin, "email")
    page = _page(connecte, reverse("referentiels:contact", args=[medecin.pk]))
    assert "champ-vide-important" not in _classe_du_bloc(page, medecin, "email")


def test_autre_contact_e_mail_et_portable_en_gris(connecte):
    aidant = _contact("Aidant", "Fictif")
    page = _page(connecte, reverse("referentiels:contact", args=[aidant.pk]))
    assert "champ-vide-important" in _classe_du_bloc(page, aidant, "email")
    assert "champ-vide-important" in _classe_du_bloc(page, aidant, "telephone_portable")
    assert "champ-vide-important" not in _classe_du_bloc(page, aidant, "adeli")


def test_e_mail_de_facturation_important_seulement_en_dotation(connecte, lieu):
    url = reverse("referentiels:lieu", args=[lieu.pk])
    assert "champ-vide-important" not in _classe_du_bloc(_page(connecte, url), lieu, "email_facturation")
    reponse = connecte.post(_url_edition(lieu, "mode_facturation"),
                            {"mode_facturation": ModeFacturation.ETABLISSEMENT_MENSUEL}, **HX)
    assert "champ-vide-important" in _classe_du_bloc(reponse.content.decode(), lieu, "email_facturation")
    assert "champ-vide-important" in _classe_du_bloc(_page(connecte, url), lieu, "email_facturation")


def test_ald_inconnue_en_gris(connecte, patient):
    url = reverse("referentiels:patient", args=[patient.pk])
    assert patient.ald == ALD.INCONNUE
    assert "champ-vide-important" in _classe_du_bloc(_page(connecte, url), patient, "ald")
    connecte.post(_url_edition(patient, "ald"), {"ald": ALD.NON}, **HX)
    assert "champ-vide-important" not in _classe_du_bloc(_page(connecte, url), patient, "ald")


# --- Entités de facturation ---------------------------------------------------------

def test_entite_limitee_au_lieu_de_vie(connecte, lieu, patient):
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif")
    autre_lieu = Lieu.objects.create(nom_affichage="Autre lieu fictif")
    etrangere = EntiteFacturation.objects.create(lieu=autre_lieu, nom="Entité étrangère")
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    bloc = page[page.index('name="entite_facturation"'):]
    bloc = bloc[:bloc.index("</select>")]
    assert "EHPAD fictif" in bloc and "Entité étrangère" not in bloc

    refus = connecte.post(_url_edition(patient, "entite_facturation"),
                          {"entite_facturation": etrangere.pk}, **HX)
    assert refus.status_code == 422
    ok = connecte.post(_url_edition(patient, "entite_facturation"),
                       {"entite_facturation": ehpad.pk}, **HX)
    assert ok.status_code == 200
    patient.refresh_from_db()
    assert patient.entite_facturation == ehpad

    # Changer de lieu de vie retire l'entité de l'ancien lieu.
    reponse = connecte.post(_url_edition(patient, "lieu_de_vie"), {"lieu_de_vie": autre_lieu.pk}, **HX)
    assert reponse.status_code == 200
    assert reponse["HX-Trigger"] == "dossiers-modifies"
    patient.refresh_from_db()
    assert patient.lieu_de_vie == autre_lieu and patient.entite_facturation is None


def test_entites_ajout_doublon_et_archivage(connecte, lieu):
    url = reverse("referentiels:ajouter_entite", args=[lieu.pk])
    assert connecte.post(url, {"nom": "SMR fictif"}).status_code == 302
    entite = EntiteFacturation.objects.get(lieu=lieu, nom="SMR fictif")
    assert connecte.post(url, {"nom": "smr fictif"}).status_code == 422
    EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif")
    # Renommer en un nom déjà pris : refus propre, pas d'erreur serveur.
    reponse = connecte.post(_url_edition(entite, "nom"), {"nom": "EHPAD fictif"}, **HX)
    assert reponse.status_code == 422
    connecte.post(reverse("referentiels:archiver", args=["entite", entite.pk]))
    entite.refresh_from_db()
    assert entite.est_archive
    assert connecte.post(_url_edition(entite, "ville"), {"ville": "X"}, **HX).status_code == 409


# --- Arborescence --------------------------------------------------------------------

def test_arbre_lieux_et_patients_actifs(connecte, lieu, patient):
    archive = Patient.objects.create(nom="Archivé", prenom="Fictif", lieu_de_vie=lieu)
    archive.archiver()
    lieu_archive = Lieu.objects.create(nom_affichage="Lieu fermé fictif")
    lieu_archive.archiver()
    # Refonte D141 : la liste des établissements remplace le volet « Dossiers ».
    assert 'id="arbre"' not in _page(connecte, "/")
    page = _page(connecte, reverse("referentiels:etablissements") + "?q=testard")
    assert "Résidence Les Tilleuls (fictive)" in page
    assert "TESTARD Hélène" in page
    assert "ARCHIVÉ Fictif" not in page and "Lieu fermé fictif" not in page
    fragment = _page(connecte, reverse("referentiels:arbre") + "?archives=1")
    assert "ARCHIVÉ Fictif" in fragment and "Lieu fermé fictif" in fragment


def test_arbre_recherche_insensible_aux_accents(connecte, lieu, patient):
    Lieu.objects.create(nom_affichage="Domicile Autre (fictif)", type=TypeLieu.DOMICILE)
    fragment = _page(connecte, reverse("referentiels:arbre") + "?q=HELENE")
    assert "TESTARD Hélène" in fragment and "Domicile Autre" not in fragment
    fragment = _page(connecte, reverse("referentiels:arbre") + "?q=tilleuls")
    assert "Résidence Les Tilleuls" in fragment and "TESTARD Hélène" in fragment
    fragment = _page(connecte, reverse("referentiels:arbre") + "?q=helene%20testard")
    assert "TESTARD Hélène" in fragment
    fragment = _page(connecte, reverse("referentiels:arbre") + "?q=zzzz")
    assert "Aucun lieu ni patient" in fragment


def test_arbre_ouvre_le_lieu_du_patient_courant_et_son_historique(connecte, lieu, patient):
    def fournisseur(p):
        return [(date(2026, 3, 1), "Bilan fictif", "/")] if p.pk == patient.pk else []

    enregistrer_historique(fournisseur)
    try:
        page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    finally:
        FOURNISSEURS_HISTORIQUE.remove(fournisseur)
    # Refonte D141 : fil d'Ariane Établissements › lieu › patient ; plus d'arbre.
    assert f'<a href="{reverse("referentiels:lieu", args=[lieu.pk])}">{lieu}</a>' in page
    assert 'aria-current="page">TESTARD Hélène' in page
    assert page.count("Bilan fictif") == 1  # section Historique de la fiche


def test_arbre_requetes_bornees(connecte, django_assert_num_queries, django_assert_max_num_queries):
    lieux = Lieu.objects.bulk_create(
        Lieu(nom_affichage=f"Lieu fictif {i:03d}", cle_rapprochement=f"lieu fictif {i:03d}|")
        for i in range(100))
    Patient.objects.bulk_create(
        Patient(nom=f"Patient{i:03d}", prenom="Fictif", lieu_de_vie=lieux[i % 100],
                cle_rapprochement=f"patient{i:03d}|fictif|") for i in range(300))
    # Deux requêtes pour l'arbre lui-même, quel que soit le volume…
    with django_assert_num_queries(2):
        noeuds = donnees_arbre()
    assert len(noeuds) == 100 and sum(len(n["patients"]) for n in noeuds) == 300
    with django_assert_num_queries(2):
        donnees_arbre("fictif 012")
    # … et la page entière reste bornée (session, compte, verrouillage : 7 requêtes).
    with django_assert_max_num_queries(10):
        fragment = _page(connecte, reverse("referentiels:arbre"))
    assert fragment.count("data-lieu=") == 100 and fragment.count('class="arbre-patient"') == 300
    with django_assert_max_num_queries(10):
        _page(connecte, reverse("referentiels:arbre") + "?q=fictif%20012")
    with django_assert_max_num_queries(25):
        _page(connecte, reverse("referentiels:lieu", args=[lieux[0].pk]))


# --- Création rapide -----------------------------------------------------------------

def test_creation_rapide_d_un_lieu_ouvre_la_fiche(connecte):
    reponse = connecte.post(reverse("referentiels:creer_lieu"),
                            {"nom_affichage": "EHPAD Neuf (fictif)", "type": TypeLieu.EHPAD})
    nouveau = Lieu.objects.get(nom_affichage="EHPAD Neuf (fictif)")
    assert reponse.status_code == 302 and reponse.url == reverse("referentiels:lieu", args=[nouveau.pk])
    assert Journal.objects.filter(action="creation", objet_type="referentiels.lieu",
                                  objet_id=nouveau.pk).exists()


def test_creation_rapide_signale_un_doublon_probable(connecte, lieu, patient):
    donnees = {"nom": "TESTARD", "prenom": "helene", "lieu_de_vie": lieu.pk}
    reponse = connecte.post(reverse("referentiels:creer_patient"), donnees)
    html = reponse.content.decode()
    assert reponse.status_code == 200
    assert "Existe peut-être déjà" in html
    assert reverse("referentiels:patient", args=[patient.pk]) in html
    assert "Créer quand même" in html
    assert Patient.objects.count() == 1

    reponse = connecte.post(reverse("referentiels:creer_patient"), {**donnees, "creer_quand_meme": "1"})
    assert reponse.status_code == 302
    assert Patient.objects.count() == 2


def test_doublon_de_lieu_et_de_contact(connecte, lieu):
    reponse = connecte.post(reverse("referentiels:creer_lieu"),
                            {"nom_affichage": "Les tilleuls", "type": TypeLieu.EHPAD})
    assert "Existe peut-être déjà" in reponse.content.decode()
    _contact("Dupont-Fictif", "Jean", type=TypeContact.MEDECIN)
    reponse = connecte.post(reverse("referentiels:creer_contact"),
                            {"nom": "dupont fictif", "prenom": "Jean", "type": TypeContact.MEDECIN})
    assert "Existe peut-être déjà" in reponse.content.decode()
    # Même nom, autre type : pas un doublon.
    reponse = connecte.post(reverse("referentiels:creer_contact"),
                            {"nom": "Dupont-Fictif", "prenom": "Jean", "type": TypeContact.AIDANT})
    assert reponse.status_code == 302


def test_creation_d_un_patient_preremplit_le_lieu(connecte, lieu):
    page = _page(connecte, reverse("referentiels:creer_patient") + f"?lieu={lieu.pk}")
    assert f'<option value="{lieu.pk}" selected>' in page


# --- Archivage, jamais de suppression --------------------------------------------------

@pytest.mark.parametrize("modele", ["lieu", "patient", "contact"])
def test_archiver_desarchiver_trace_et_bloque_l_edition(connecte, lieu, patient, modele):
    objet = {"lieu": Lieu.objects.create(nom_affichage="Lieu vide fictif"), "patient": patient,
             "contact": _contact("Fictif", "Archivable")}[modele]
    champ = {"lieu": "ville", "patient": "mutuelle", "contact": "ville"}[modele]
    assert connecte.post(reverse("referentiels:archiver", args=[modele, objet.pk])).status_code == 302
    objet.refresh_from_db()
    assert objet.est_archive
    assert Journal.objects.filter(action="archivage", objet_id=objet.pk,
                                  objet_type=f"referentiels.{modele}").exists()
    # Toujours consultable, plus modifiable (les deux points d'édition).
    page = _page(connecte, reverse(f"referentiels:{modele}", args=[objet.pk]))
    assert "Désarchiver" in page and "disabled" in page
    assert connecte.post(_url_edition(objet, champ), {champ: "X"}, **HX).status_code == 409
    assert connecte.post(f"/edition/referentiels/{modele}/{objet.pk}/{champ}/",
                         {champ: "X"}, **HX).status_code == 409

    connecte.post(reverse("referentiels:desarchiver", args=[modele, objet.pk]))
    objet.refresh_from_db()
    assert not objet.est_archive
    assert Journal.objects.filter(action="desarchivage", objet_id=objet.pk).exists()
    assert connecte.post(_url_edition(objet, champ), {champ: "X"}, **HX).status_code == 200


def test_un_lieu_avec_des_patients_actifs_ne_s_archive_pas(connecte, lieu, patient):
    connecte.post(reverse("referentiels:archiver", args=["lieu", lieu.pk]))
    lieu.refresh_from_db()
    assert not lieu.est_archive


def _routes(resolver, prefixe=""):
    for motif in resolver.url_patterns:
        if isinstance(motif, URLResolver):
            if motif.namespace == "admin":
                continue
            yield from _routes(motif, prefixe + str(motif.pattern))
        elif isinstance(motif, URLPattern):
            yield prefixe + str(motif.pattern), motif.name or ""


def test_aucune_url_de_suppression():
    routes = list(_routes(get_resolver()))
    assert any("archiver" in r for r, _ in routes)
    # Seule exception, demandée par l'utilisateur le 01/01/2027 (D146) : le patient sans
    # aucune pièce (voir tests/actes/test_patients_etablissement.py).
    exceptions = [nom for _, nom in routes if nom == "supprimer_patient"]
    assert exceptions == ["supprimer_patient"]
    for route, nom in routes:
        if nom == "supprimer_patient":
            continue
        for mot in ("suppr", "delete", "effacer"):
            assert mot not in route.lower() and mot not in nom.lower(), route
    # L'administration Django n'expose pas les référentiels (et donc pas leur suppression).
    for modele in (Lieu, EntiteFacturation, Contact, ContactLieu, Patient, ContactPatient):
        assert modele not in admin.site._registry


# --- Contacts du patient ------------------------------------------------------------------

def test_un_seul_payeur_par_defaut_apres_bascule(connecte, patient):
    a, b = _contact("Fictif", "Anne"), _contact("Fictif", "Bruno")
    connecte.post(reverse("referentiels:lier_contact", args=[patient.pk]),
                  {"contact": a.pk, "role": RoleContact.PAYEUR})
    connecte.post(reverse("referentiels:lier_contact", args=[patient.pk]),
                  {"contact": b.pk, "role": RoleContact.AIDANT})
    lien_a = ContactPatient.objects.get(contact=a)
    lien_b = ContactPatient.objects.get(contact=b)
    assert lien_a.payeur_par_defaut  # premier payeur : payeur par défaut
    connecte.post(reverse("referentiels:payeur_par_defaut", args=[lien_b.pk]))
    assert list(ContactPatient.objects.filter(patient=patient, payeur_par_defaut=True)) == [lien_b]
    assert patient.payeur_par_defaut() == b
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    assert page.count("pastille-accent\">Payeur par défaut") == 1


def test_retirer_un_lien_l_archive_et_le_relier_le_retablit(connecte, patient):
    a = _contact("Fictif", "Anne")
    connecte.post(reverse("referentiels:lier_contact", args=[patient.pk]),
                  {"contact": a.pk, "role": RoleContact.PAYEUR})
    lien = ContactPatient.objects.get(contact=a)
    connecte.post(reverse("referentiels:retirer_lien", args=[lien.pk]))
    lien.refresh_from_db()
    assert lien.archive_le is not None and not lien.payeur_par_defaut
    assert Journal.objects.filter(action="retrait_lien").exists()
    page = _page(connecte, reverse("referentiels:patient", args=[patient.pk]))
    assert "Liens retirés (1)" in page
    connecte.post(reverse("referentiels:lier_contact", args=[patient.pk]),
                  {"contact": a.pk, "role": RoleContact.PAYEUR})
    assert ContactPatient.objects.filter(contact=a).count() == 1
    lien.refresh_from_db()
    assert lien.archive_le is None


def test_creation_rapide_d_un_contact_lie(connecte, patient):
    url = reverse("referentiels:creer_contact_lie", args=[patient.pk])
    connecte.post(url, {"nom": "Tuteur", "prenom": "Fictif", "type": TypeContact.TUTEUR_CURATEUR,
                        "role": RoleContact.REPRESENTANT_LEGAL})
    lien = ContactPatient.objects.get(patient=patient)
    assert lien.role == RoleContact.REPRESENTANT_LEGAL and lien.contact.nom == "Tuteur"
    # Même nom : doublon signalé, avec un bouton pour lier l'existant.
    reponse = connecte.post(url, {"nom": "tuteur", "prenom": "fictif",
                                  "type": TypeContact.TUTEUR_CURATEUR, "role": RoleContact.AIDANT})
    html = reponse.content.decode()
    assert "Existe peut-être déjà" in html and "Utiliser celui-ci" in html
    assert Contact.objects.filter(nom__iexact="tuteur").count() == 1


def test_recherche_de_contacts_a_lier(connecte, patient):
    _contact("Éloïse", "Fictive")
    url = reverse("referentiels:chercher_contacts")
    html = _page(connecte, f"{url}?pour=patient&cible={patient.pk}&q=eloise")
    assert "ÉLOÏSE Fictive" in html and reverse("referentiels:lier_contact", args=[patient.pk]) in html
    assert connecte.get(f"{url}?q=eloise").status_code == 404


def test_bandeau_representant_legal_sous_mesure_de_protection(connecte, patient):
    url = reverse("referentiels:patient", args=[patient.pk])
    assert "représentant légal :" not in _page(connecte, url)
    reponse = connecte.post(_url_edition(patient, "mesure_protection"),
                            {"mesure_protection": MesureProtection.TUTELLE}, **HX)
    html = reponse.content.decode()
    assert 'id="bandeaux-patient" hx-swap-oob="true"' in html
    assert "aucun représentant légal enregistré" in html
    tuteur = _contact("Tuteur", "Fictif", type=TypeContact.TUTEUR_CURATEUR)
    ContactPatient.objects.create(patient=patient, contact=tuteur, role=RoleContact.REPRESENTANT_LEGAL)
    page = _page(connecte, url)
    assert "factures et relances au représentant légal" in page and "TUTEUR Fictif" in page


def test_bandeau_deces(connecte, patient):
    connecte.post(_url_edition(patient, "date_deces"), {"date_deces": "2026-03-01"}, **HX)
    assert "Décédé(e) le 01/03/2026" in _page(connecte, reverse("referentiels:patient", args=[patient.pk]))


# --- Fiche lieu : contacts rattachés ------------------------------------------------------------

def test_rattacher_un_contact_a_un_lieu(connecte, lieu):
    idec = _contact("Idec", "Fictive", type=TypeContact.IDEC)
    # Refonte D141 : l'e-mail se saisit en rattachant ; plus de « Fonction sur place ».
    connecte.post(reverse("referentiels:rattacher_contact", args=[lieu.pk]),
                  {"contact": idec.pk, "email": "idec.fictive@exemple.invalid"})
    assert ContactLieu.objects.filter(lieu=lieu, contact=idec).exists()
    idec.refresh_from_db()
    assert idec.email == "idec.fictive@exemple.invalid"
    connecte.post(reverse("referentiels:creer_contact_rattache", args=[lieu.pk]),
                  {"nom": "Secretariat", "prenom": "", "type": TypeContact.DIRECTEUR,
                   "telephone": "01 00 00 00 12", "email": "direction@exemple.invalid"})
    assert lieu.contacts.count() == 2
    directeur = Contact.objects.get(nom="Secretariat")
    assert directeur.type == TypeContact.DIRECTEUR and directeur.telephone_fixe
    reponse = connecte.post(_url_edition(idec, "email"), {"email": "nuit@exemple.invalid"}, **HX)
    assert reponse.status_code == 200
    page = _page(connecte, reverse("referentiels:lieu", args=[lieu.pk]) + "?onglet=contacts")
    assert 'value="nuit@exemple.invalid"' in page and "SECRETARIAT" in page
    assert "Fonction sur place" not in page and "Médecin coordonnateur" in page
    # E-mail invalide : rien n'est rattaché.
    autre = _contact("Autre", "Fictif")
    connecte.post(reverse("referentiels:rattacher_contact", args=[lieu.pk]),
                  {"contact": autre.pk, "email": "pas-une-adresse"})
    assert not ContactLieu.objects.filter(contact=autre).exists()


# --- Liste des contacts ---------------------------------------------------------------------

def test_liste_des_contacts_filtrable(connecte):
    _contact("Médecin", "Fictif", type=TypeContact.MEDECIN)
    _contact("Aidant", "Fictif")
    page = _page(connecte, reverse("referentiels:contacts") + "?type=medecin")
    assert "MÉDECIN Fictif" in page and "AIDANT Fictif" not in page
    page = _page(connecte, reverse("referentiels:contacts") + "?q=medecin")
    assert "MÉDECIN Fictif" in page and "AIDANT Fictif" not in page


# --- Session obligatoire ------------------------------------------------------------------------

def test_toutes_les_pages_exigent_une_session(client, utilisateur, lieu, patient):
    c = _contact("Fictif", "Paul")
    urls = [
        reverse("referentiels:arbre"), reverse("referentiels:creer_lieu"),
        reverse("referentiels:lieu", args=[lieu.pk]), reverse("referentiels:creer_patient"),
        reverse("referentiels:patient", args=[patient.pk]), reverse("referentiels:contacts"),
        reverse("referentiels:creer_contact"), reverse("referentiels:contact", args=[c.pk]),
        reverse("referentiels:medecins_a_appeler"),
        reverse("referentiels:chercher_contacts") + f"?pour=patient&cible={patient.pk}&q=x",
    ]
    for url in urls:
        reponse = client.get(url)
        assert reponse.status_code == 302 and reponse.url.startswith("/connexion/"), url
    for url in (_url_edition(lieu, "ville"), reverse("referentiels:archiver", args=["lieu", lieu.pk]),
                reverse("referentiels:lier_contact", args=[patient.pk])):
        reponse = client.post(url, {"ville": "X"})
        assert reponse.status_code == 302 and reponse.url.startswith("/connexion/"), url
    lieu.refresh_from_db()
    assert lieu.ville == "" and not lieu.est_archive


def test_fiche_contact_bouton_de_retour_vers_l_ecran_d_origine(connecte):
    """Ouverte depuis un autre écran (« Saisir son e-mail… » dans la revue), la fiche
    propose d'y revenir ; une adresse extérieure au logiciel est ignorée."""
    fiche = reverse("referentiels:contact", args=[_contact("Retournier", "Paul").pk])
    page = connecte.get(fiche, {"retour": "/relances/revue/?etape=4"}).content.decode()
    assert 'href="/relances/revue/?etape=4"' in page and "Revenir à l'écran précédent" in page
    assert "Revenir à l" not in connecte.get(fiche).content.decode()
    for exterieur in ("https://exemple.invalid/", "//exemple.invalid/", "javascript:alert(1)"):
        assert "Revenir à l" not in connecte.get(fiche, {"retour": exterieur}).content.decode()
