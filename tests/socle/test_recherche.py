"""Recherche unique (apps/socle/recherche.py, vues_recherche.py) : correspondance sans
accents ni casse par débuts de mots, groupes de 5, archivés après les actifs, numéros de
facture, index des écrans, registre de fournisseurs, requêtes SQL bornées, rien dans les
journaux, session exigée. Données fictives seulement."""
import json
import logging
from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.socle import recherche
from apps.socle.models import Journal

TEMOIN = "Zorglubienne"  # nom fictif témoin : ne doit apparaître dans aucun journal


@pytest.fixture
def donnees(db):
    from apps.facturation.models import Facture, StatutFacture, TypeFacture
    from apps.referentiels.models import Contact, Lieu, Patient, TypeContact, TypeLieu

    hortensias = Lieu.objects.create(nom_affichage="Résidence Les Hortensias Fictives",
                                     nom_simple="Hortensias", ville="Sète-la-Fictive",
                                     type=TypeLieu.EHPAD)
    domicile = Lieu.objects.create(nom_affichage="Domicile fictif Quiétude",
                                   ville="Brumeville", type=TypeLieu.DOMICILE)
    mireille = Patient.objects.create(nom="Chimérinette", prenom="Mireille",
                                      lieu_de_vie=hortensias)
    archibald = Patient.objects.create(nom="Chimérinette", prenom="Archibald",
                                       lieu_de_vie=domicile)
    archibald.archiver()
    # Rangé avant les autres par le nom, mais archivé : il vient après les actifs.
    aaron = Patient.objects.create(nom="Chimabelle", prenom="Aaron", lieu_de_vie=domicile)
    aaron.archiver()
    eloise = Patient.objects.create(nom="Durandal", prenom="Éloïse", lieu_de_vie=domicile)
    medecin = Contact.objects.create(type=TypeContact.MEDECIN, nom="Fictivus",
                                     prenom="Hubert", ville="Béziers-les-Essais")
    Contact.objects.create(type=TypeContact.IDEC, nom="Imaginaire", prenom="Cunégonde")
    f12 = Facture.objects.create(type=TypeFacture.TOTAL, patient=mireille, numero="2026-0012",
                                 statut=StatutFacture.ENVOYEE, total=Decimal("88.37"),
                                 reference_paiement="CHIMÉRINETTE Mireille – 2026-0012",
                                 date_emission=date(2026, 3, 2))
    f120 = Facture.objects.create(type=TypeFacture.TICKET_MODERATEUR, patient=eloise,
                                  numero="2026-0120", statut=StatutFacture.EMISE,
                                  total=Decimal("35.35"),
                                  reference_paiement="DURANDAL Éloïse – 2026-0120",
                                  date_emission=date(2026, 4, 2))
    brouillon = Facture.objects.create(type=TypeFacture.TOTAL, patient=eloise,
                                       total=Decimal("10.00"))
    return {"hortensias": hortensias, "domicile": domicile, "mireille": mireille,
            "archibald": archibald, "aaron": aaron, "eloise": eloise, "medecin": medecin,
            "f12": f12, "f120": f120, "brouillon": brouillon}


def _titres(groupes, nom):
    for g in groupes:
        if g.nom == nom:
            return [r.titre for r in g.resultats]
    return []


# --- Correspondance ----------------------------------------------------------------------


@pytest.mark.parametrize("requete, groupe, attendus", [
    ("chimerinette", "Patients", ["CHIMÉRINETTE Mireille", "CHIMÉRINETTE Archibald"]),
    ("CHIMÉRINETTE", "Patients", ["CHIMÉRINETTE Mireille", "CHIMÉRINETTE Archibald"]),
    ("ChImÉ", "Patients", ["CHIMÉRINETTE Mireille", "CHIMÉRINETTE Archibald"]),
    ("chim mir", "Patients", ["CHIMÉRINETTE Mireille"]),
    ("mir chim", "Patients", ["CHIMÉRINETTE Mireille"]),
    ("eloise", "Patients", ["DURANDAL Éloïse"]),
    ("rinette", "Patients", []),                         # pas un début de mot
    ("chim", "Patients", ["CHIMÉRINETTE Mireille", "CHIMABELLE Aaron",
                          "CHIMÉRINETTE Archibald"]),     # archivés après les actifs
    ("hort", "Lieux", ["Résidence Les Hortensias Fictives"]),
    ("residence fict", "Lieux", ["Résidence Les Hortensias Fictives"]),
    ("sete", "Lieux", ["Résidence Les Hortensias Fictives"]),        # ville, sans accent
    ("quietude", "Lieux", ["Domicile fictif Quiétude"]),
    ("fictivus", "Contacts", ["FICTIVUS Hubert"]),
    ("hub fic", "Contacts", ["FICTIVUS Hubert"]),
    ("beziers", "Contacts", ["FICTIVUS Hubert"]),                    # ville du contact
    ("cunegonde", "Contacts", ["IMAGINAIRE Cunégonde"]),
    ("2026-0012", "Factures", ["Facture 2026-0012"]),
    ("0012", "Factures", ["Facture 2026-0012"]),
    ("12", "Factures", ["Facture 2026-0120", "Facture 2026-0012"]),   # sans les zéros
    ("2026", "Factures", ["Facture 2026-0120", "Facture 2026-0012"]),  # plus récente d'abord
    ("mireille 2026", "Factures", ["Facture 2026-0012"]),             # référence de paiement
])
def test_correspondance_par_table_de_cas(donnees, requete, groupe, attendus):
    resultats = _titres(recherche.chercher(requete), groupe)
    assert resultats == attendus


def test_le_patient_s_affiche_nom_prenom_et_lieu(donnees):
    groupe = recherche.chercher("chim mir")[0]
    r = groupe.resultats[0]
    assert (r.titre, r.sous_titre, r.archive) == ("CHIMÉRINETTE Mireille",
                                                  "Résidence Les Hortensias Fictives", False)
    assert r.url == reverse("referentiels:patient", args=[donnees["mireille"].pk])


def test_archive_marque(donnees):
    resultats = recherche.chercher("archibald")[0].resultats
    assert resultats[0].archive is True


def test_contact_affiche_son_type(donnees):
    r = [g for g in recherche.chercher("fictivus") if g.nom == "Contacts"][0].resultats[0]
    assert "Médecin" in r.sous_titre and "Béziers-les-Essais" in r.sous_titre


def test_facture_sans_brouillon_et_avec_lien(donnees):
    groupes = recherche.chercher("2026-0012")
    facture = [g for g in groupes if g.nom == "Factures"][0].resultats[0]
    assert facture.url == reverse("facturation:facture", args=[donnees["f12"].pk])
    assert "88,37 €" in facture.sous_titre and "CHIMÉRINETTE Mireille" in facture.sous_titre
    # Le brouillon (sans numéro) n'apparaît jamais, même cherché par le nom.
    tous = [r.url for g in recherche.chercher("durandal") for r in g.resultats]
    assert reverse("facturation:facture", args=[donnees["brouillon"].pk]) not in tous


@pytest.mark.parametrize("requete", ["", " ", "a", "é", "--", "  ?  "])
def test_rien_sous_deux_caracteres_ou_sans_mot(donnees, requete):
    assert recherche.chercher(requete) == []


def test_cinq_par_groupe_et_tout_voir(donnees):
    from apps.referentiels.models import Patient

    for i in range(7):
        Patient.objects.create(nom="Testalpha", prenom=f"Prénom{i}",
                               lieu_de_vie=donnees["domicile"])
    groupe = recherche.chercher("testalpha")[0]
    assert len(groupe.resultats) == 5 and groupe.plus
    page = recherche.chercher("testalpha", recherche.LIMITE_PAGE)[0]
    assert len(page.resultats) == 7 and not page.plus
    assert recherche.chercher("testalpha", 7)[0].plus is False


def test_groupe_seul(donnees):
    groupes = recherche.chercher("chim", groupe="patients")
    assert [g.nom for g in groupes] == ["Patients"]
    assert recherche.chercher("chim", groupe="lieux") == []
    assert recherche.chercher("chim", groupe="inconnu") == []


# --- Écrans -------------------------------------------------------------------------------


@pytest.mark.parametrize("requete, ecran", [
    ("relances", "Relances dues"),
    ("relevé", "Relevé bancaire"),
    ("cheques", "Chèques à remettre"),
    ("tarifs", "Tarifs et nomenclature"),
    ("sauvegarde", "Sauvegarde"),
    ("messagerie", "Messagerie (réglage des e-mails)"),
    ("lexique", "Lexique (mots du métier)"),
    ("assistant", "Assistant (réglages)"),
    ("a verifier", "À vérifier (propositions de l'assistant)"),
    ("ma journee", "Ma journée"),
    ("ordonnances a controler", "Ordonnances à contrôler"),
    ("medecins a appeler", "Médecins à appeler"),
    ("impayes", "Créances et impayés"),
])
def test_index_des_ecrans(db, requete, ecran):
    titres = [r.titre for r in recherche.ecrans(requete, 10)]
    assert ecran in titres


def test_chaque_ecran_de_l_index_a_une_adresse(db):
    for ecran in recherche.ECRANS:
        assert ecran.url().startswith("/"), ecran.nom_url  # NoReverseMatch sinon


def test_ecran_d_une_etape_de_la_revue(db):
    cheques = [r for r in recherche.ecrans("cheques", 5) if r.titre == "Chèques à remettre"][0]
    assert cheques.url == reverse("relances:revue") + "?etape=3"


# --- Registre et orchestration -------------------------------------------------------------


def test_orchestrer_fonction_pure():
    def un(requete, limite):
        return [recherche.Resultat(f"A{i}", url=f"/a/{i}") for i in range(limite)]

    def deux(requete, limite):
        return [recherche.Resultat("B", url="/b/", groupe="Autre groupe")]

    groupes = recherche.orchestrer("xx", [recherche.Fournisseur(un, "Premier"),
                                          recherche.Fournisseur(deux, "Second")], 3)
    assert [g.nom for g in groupes] == ["Premier", "Autre groupe"]
    assert [r.titre for r in groupes[0].resultats] == ["A0", "A1", "A2"] and groupes[0].plus
    assert groupes[1].plus is False


def test_un_fournisseur_en_erreur_ne_casse_pas_la_recherche(donnees, caplog):
    def casse(requete, limite):
        raise RuntimeError(f"panne avec {requete}")

    recherche.enregistrer_fournisseur(casse, groupe="Cassé", ordre=1)
    try:
        with caplog.at_level(logging.INFO):
            groupes = recherche.chercher(f"chim {TEMOIN.lower()[:3]}")
            groupes_ok = recherche.chercher("chim mir")
    finally:
        recherche._fournisseurs[:] = [f for f in recherche._fournisseurs if f.fonction is not casse]
    assert _titres(groupes_ok, "Patients") == ["CHIMÉRINETTE Mireille"]
    assert "Cassé" not in [g.nom for g in groupes]
    assert "casse" in caplog.text and "RuntimeError" in caplog.text
    assert "chim" not in caplog.text  # ni la requête ni le message de l'erreur


def test_enregistrer_deux_fois_ne_double_pas():
    avant = len(recherche.fournisseurs())
    recherche.enregistrer_fournisseur(recherche.patients, groupe="Patients", ordre=10)
    assert len(recherche.fournisseurs()) == avant


# --- Vues -----------------------------------------------------------------------------------


def test_panneau_resultats_groupes(donnees, connecte):
    reponse = connecte.post(reverse("socle:recherche_panneau"), {"q": "chim"},
                            HTTP_HX_REQUEST="true")
    html = reponse.content.decode()
    assert reponse.status_code == 200
    assert "CHIMÉRINETTE Mireille" in html and "Résidence Les Hortensias Fictives" in html
    assert html.index("CHIMÉRINETTE Mireille") < html.index("CHIMABELLE Aaron")
    assert "archivé" in html
    assert 'role="option"' in html
    assert "Tous les résultats sur une page" in html


def test_panneau_vide_sous_deux_caracteres(donnees, connecte):
    reponse = connecte.post(reverse("socle:recherche_panneau"), {"q": "c"})
    assert reponse.status_code == 200 and reponse.content == b""


def test_panneau_refuse_en_get(donnees, connecte):
    assert connecte.get(reverse("socle:recherche_panneau") + "?q=chim").status_code == 405


def test_panneau_tout_voir(donnees, connecte):
    from apps.referentiels.models import Patient

    for i in range(6):
        Patient.objects.create(nom="Testbeta", prenom=f"P{i}", lieu_de_vie=donnees["domicile"])
    html = connecte.post(reverse("socle:recherche_panneau"), {"q": "testbeta"}).content.decode()
    assert html.count('class="recherche-option-titre"') == 5
    assert "Tout voir : patients" in html
    assert "q=testbeta&amp;groupe=patients" in html
    page = connecte.get(reverse("socle:recherche"), {"q": "testbeta", "groupe": "patients"})
    principal = page.content.decode().split('<main class="detail"')[1]
    assert principal.count("TESTBETA P") == 6


def test_page_complete_sans_javascript(donnees, connecte):
    reponse = connecte.get(reverse("socle:recherche"), {"q": "chim mir"})
    html = reponse.content.decode()
    assert reponse.status_code == 200
    assert reverse("referentiels:patient", args=[donnees["mireille"].pk]) in html
    assert 'value="chim mir"' in html
    vide = connecte.get(reverse("socle:recherche"))
    assert vide.status_code == 200


def test_page_complete_rien_trouve(donnees, connecte):
    html = connecte.get(reverse("socle:recherche"), {"q": "qwxz"}).content.decode()
    assert "Rien trouvé" in html


def test_requetes_sql_bornees_par_frappe(donnees, connecte):
    from apps.referentiels.models import Contact, Lieu, Patient

    url = reverse("socle:recherche_panneau")
    connecte.post(url, {"q": "chim"})  # session et réglages déjà lus une fois
    with CaptureQueriesContext(connection) as peu:
        connecte.post(url, {"q": "chim"})
    for i in range(30):
        lieu = Lieu.objects.create(nom_affichage=f"Lieu chimérique {i}", ville="Chimay")
        Patient.objects.create(nom=f"Chimera{i}", prenom="Fictif", lieu_de_vie=lieu)
        Contact.objects.create(nom=f"Chimiste{i}", prenom="Fictif")
    with CaptureQueriesContext(connection) as beaucoup:
        connecte.post(url, {"q": "chim"})
    assert len(beaucoup) == len(peu)
    assert len(beaucoup) <= 12, [q["sql"][:80] for q in beaucoup]


def test_rien_dans_les_journaux(donnees, connecte, caplog):
    from apps.referentiels.models import Patient

    Patient.objects.create(nom=TEMOIN, prenom="Fictive", lieu_de_vie=donnees["domicile"])
    with caplog.at_level(logging.INFO):
        connecte.post(reverse("socle:recherche_panneau"), {"q": TEMOIN.lower()})
        connecte.get(reverse("socle:recherche"), {"q": TEMOIN})
        connecte.get(reverse("socle:recherche"), {"q": TEMOIN, "groupe": "inconnu"})
    assert TEMOIN.lower() not in caplog.text.lower()
    for detail in Journal.objects.values_list("detail", flat=True):
        assert TEMOIN.lower() not in json.dumps(detail, ensure_ascii=False).lower()


@pytest.mark.parametrize("nom, methode", [
    ("socle:recherche", "get"), ("socle:recherche_panneau", "post"),
    ("socle:recherche_question", "post"), ("socle:recherche_question_etat", "post"),
    ("socle:recherche_question_ouvrir", "post"), ("socle:recherche_question_vu", "post"),
])
def test_session_exigee(client, utilisateur, nom, methode):
    reponse = getattr(client, methode)(reverse(nom), {"q": "chim mir"})
    assert reponse.status_code == 302 and reponse["Location"].startswith("/connexion/")
    reponse = getattr(client, methode)(reverse(nom), {"q": "chim"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 401


def test_gabarit_partiel_sans_script_ni_style_en_ligne():
    from django.conf import settings

    import re

    for nom in ("_recherche.html", "_recherche_panneau.html", "_recherche_question.html",
                "_recherche_reponse.html", "recherche.html"):
        texte = (settings.BASE_DIR / "templates" / "socle" / nom).read_text(encoding="utf-8")
        assert not re.search(r"\son[a-z]+=", texte), nom
        assert "<script" not in texte and "style=" not in texte, nom


def test_partiel_rendu_dans_une_page(donnees, connecte, settings, tmp_path):
    """Le partiel inclus dans base.html (comme le fera le chef d'orchestre) : la case,
    le panneau vide et la loupe ; aucun texte cherché dans l'adresse du panneau."""
    base = (settings.BASE_DIR / "templates" / "base.html").read_text(encoding="utf-8")
    ligne = '<main class="detail" id="detail">'
    assert ligne in base
    (tmp_path / "base.html").write_text(
        base.replace(ligne, ligne + '\n      {% include "socle/_recherche.html" %}'),
        encoding="utf-8")
    moteur = dict(settings.TEMPLATES[0])
    moteur["DIRS"] = [tmp_path, *moteur["DIRS"]]
    settings.TEMPLATES = [moteur]
    html = connecte.get(reverse("socle:taches")).content.decode()
    assert 'id="recherche-champ"' in html and 'role="combobox"' in html
    assert f'hx-post="{reverse("socle:recherche_panneau")}"' in html
    assert 'id="recherche-loupe"' in html and 'aria-keyshortcuts="/"' in html
    assert f'action="{reverse("socle:recherche")}"' in html
