"""Écran « Ma journée » (proposition acceptée par l'utilisateur le 14/11/2026) — données
fictives : lieux, patients et marqueurs inventés."""
import html
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.urls import resolve, reverse
from django.utils import timezone

from apps.actes import demandes as dem
from apps.actes.models import (
    Acte,
    CanalDemande,
    Demande,
    Nomenclature,
    NoteSeance,
    Realisation,
    StatutDemande,
    Visite,
)
from apps.ordonnances import services as ordonnances
from apps.referentiels.models import EntiteFacturation, ModeFacturation, Patient
from apps.socle import horloge
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive pour les tests "

# URL de l'écran « Ma journée » (contrôle de session ci-dessous ; les autres modules de
# tests en tiennent compte dans leur décompte).
NOMS_URL_JOURNEE = {"journee", "journee_geste", "journee_bilan_demande", "journee_patients",
                    "journee_ajouter_patient"}

MARQUEURS_CLINIQUES = ("MARQUEUR-NOTE-SEANCE-7Q", "MARQUEUR-MOTIF-7Q", "MARQUEUR-NOTE-DEMANDE-7Q")


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture
def bilan(grille) -> Nomenclature:
    return Nomenclature.objects.get(code=CODE_BILAN)


def _demande_planifiee(patient, lieu, bilan, jour=DATE_ACTE, **kwargs) -> Demande:
    demande = dem.creer_demande(date=jour - timedelta(days=5), canal=CanalDemande.EMAIL,
                                patient=patient, lieu=lieu, nomenclature_prevue=bilan, **kwargs)
    dem.planifier([demande], jour, lieu)
    demande.refresh_from_db()
    return demande


@pytest.fixture
def journee(lieu, creer_patient, creer_acte, bilan):
    """Une visite le 01/03/2026 : un acte déjà saisi, une demande planifiée sans acte."""
    vu = creer_patient(lieu)
    acte = creer_acte(vu)
    attendu = creer_patient(lieu)
    demande = _demande_planifiee(attendu, lieu, bilan)
    return {"lieu": lieu, "acte": acte, "demande": demande, "vu": vu, "attendu": attendu,
            "visite": acte.visite}


def _page(client, url, status=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == status, (url, reponse.status_code)
    return html.unescape(reponse.content.decode())


def _geste(client, acte, geste, valeur, **extra):
    return client.post(reverse("actes:journee_geste", args=[acte.pk, geste]),
                       {"valeur": valeur}, **extra)


def _url_jour(jour=DATE_ACTE):
    return reverse("actes:journee", args=[jour])


# --- Session et URL -----------------------------------------------------------------------------


def test_toutes_les_urls_exigent_une_session(client, utilisateur, journee):  # noqa: F811
    acte, demande, visite = journee["acte"], journee["demande"], journee["visite"]
    adresses = [
        ("get", reverse("actes:journee")),
        ("get", _url_jour()),
        ("post", reverse("actes:journee_geste", args=[acte.pk, "carte-vitale"])),
        ("post", reverse("actes:journee_bilan_demande", args=[demande.pk])),
        ("get", reverse("actes:journee_patients", args=[visite.pk])),
        ("post", reverse("actes:journee_ajouter_patient", args=[visite.pk])),
    ]
    noms = {resolve(u).url_name for _, u in adresses}
    assert noms == NOMS_URL_JOURNEE
    for methode, url in adresses:
        reponse = getattr(client, methode)(url, {"valeur": "0"})
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    acte.refresh_from_db()
    assert acte.carte_vitale is True
    assert not Acte.objects.filter(demandes=demande).exists()


def test_adresse_du_jour(connecte):  # noqa: F811
    assert _url_jour(date(2026, 3, 1)) == "/actes/journee/2026-03-01/"
    assert connecte.get("/actes/journee/2026-02-30/").status_code == 404
    assert connecte.get("/actes/journee/hier/").status_code == 404


# --- Page du jour --------------------------------------------------------------------------------


def test_page_liste_visites_actes_et_demandes(connecte, journee):  # noqa: F811
    page = _page(connecte, _url_jour())
    assert str(journee["lieu"]) in page
    assert "30 km aller-retour" in page or "30.0 km aller-retour" in page or "30,0 km" in page
    assert journee["vu"].reference in page
    assert journee["attendu"].reference in page
    assert f'id="carte-acte-{journee["acte"].pk}"' in page
    assert f'id="carte-demande-{journee["demande"].pk}"' in page
    for libelle in ("Carte Vitale lue", "Ordonnance photographiée", "Bilan fait",
                    "Attestation de droits", "Ouvrir le compte rendu", "Ouvrir l'acte",
                    "+ Ajouter un patient à cette visite"):
        assert libelle in page, libelle
    assert "2 patients · 1 bilan fait · 2 ordonnances à photographier" in page
    assert reverse("bilans:acte", args=[journee["acte"].pk]) in page
    assert "js/journee.js" in page and "css/actes.css" in page


def test_page_par_defaut_aujourdhui_et_navigation(connecte, journee):  # noqa: F811
    aujourd_hui = horloge.aujourdhui()
    page = _page(connecte, reverse("actes:journee"))
    assert f'data-jour="{aujourd_hui.isoformat()}"' in page
    page = _page(connecte, _url_jour())
    assert _url_jour(DATE_ACTE - timedelta(days=1)) in page
    assert _url_jour(DATE_ACTE + timedelta(days=1)) in page
    assert "Aujourd'hui" in page
    assert "Jour précédent" in page and "Jour suivant" in page


def test_jour_sans_visite(connecte, grille):  # noqa: F811
    jour = date(2026, 3, 9)
    page = _page(connecte, _url_jour(jour))
    assert "Aucune visite ce jour-là." in page
    lien = f"{reverse('actes:visites')}?jour=2026-03-09"
    assert lien in page and "Créer une visite" in page
    formulaire = _page(connecte, lien)
    assert 'value="2026-03-09"' in formulaire


def test_ecran_des_visites_a_le_bouton_ma_journee(connecte, grille):  # noqa: F811
    page = _page(connecte, reverse("actes:visites"))
    assert f'href="{reverse("actes:journee")}"' in page and "Ma journée" in page


def test_aucune_donnee_clinique(connecte, journee):  # noqa: F811
    note_seance, motif, note_demande = MARQUEURS_CLINIQUES
    NoteSeance.objects.create(acte=journee["acte"], texte=note_seance)
    Demande.objects.filter(pk=journee["demande"].pk).update(motif=motif, note=note_demande)
    page = _page(connecte, _url_jour())
    for marqueur in MARQUEURS_CLINIQUES:
        assert marqueur not in page
    # Ni l'intitulé de l'acte, ni sa cotation.
    assert journee["acte"].nomenclature.libelle not in page
    assert "Note de séance" not in page


# --- Interrupteurs d'un acte ---------------------------------------------------------------------


@pytest.mark.parametrize(("geste", "champ", "oui", "non"), [
    ("carte-vitale", "carte_vitale", True, False),
    ("attestation", "attestation_droits", True, False),
    ("bilan-fait", "realisation", Realisation.REALISE, Realisation.ANNULE),
])
def test_chaque_interrupteur_enregistre_et_se_defait(connecte, journee, geste, champ, oui, non):  # noqa: F811
    acte = journee["acte"]
    for valeur, attendu in (("1", oui), ("0", non), ("0", non), ("1", oui)):
        reponse = _geste(connecte, acte, geste, valeur, **HX)
        assert reponse.status_code == 200
        texte = html.unescape(reponse.content.decode())
        assert f'id="carte-acte-{acte.pk}"' in texte and "Enregistré ✓" in texte
        assert f'id="resume-visite-{acte.visite_id}" aria-live="polite" hx-swap-oob="true"' in texte
        acte.refresh_from_db()
        assert getattr(acte, champ) == attendu
    traces = Journal.objects.filter(action="modification", objet_id=acte.pk,
                                    detail__champ=champ, detail__ecran="journee")
    assert traces.count() >= 2  # le geste répété (même valeur) ne trace rien de plus


def test_bilan_defait_ne_facture_rien_puis_revient(connecte, journee):  # noqa: F811
    acte = journee["acte"]
    montant = acte.montant_acte
    _geste(connecte, acte, "bilan-fait", "0", **HX)
    acte.refresh_from_db()
    assert acte.realisation == Realisation.ANNULE and acte.montant_acte == 0
    page = _page(connecte, _url_jour())
    assert "0 bilan fait" in page and "annulé" in page
    _geste(connecte, acte, "bilan-fait", "1", **HX)
    acte.refresh_from_db()
    assert acte.realisation == Realisation.REALISE and acte.montant_acte == montant


def test_sans_htmx_retour_a_la_page_du_jour(connecte, journee):  # noqa: F811
    acte = journee["acte"]
    reponse = _geste(connecte, acte, "carte-vitale", "0")
    assert reponse.status_code == 302
    assert reponse["Location"] == f"{_url_jour()}#carte-acte-{acte.pk}"
    acte.refresh_from_db()
    assert acte.carte_vitale is False


def test_geste_inconnu(connecte, journee):  # noqa: F811
    reponse = connecte.post(reverse("actes:journee_geste", args=[journee["acte"].pk, "note"]),
                            {"valeur": "1"}, **HX)
    assert reponse.status_code == 404


def test_acte_facture_en_lecture_seule(connecte, journee):  # noqa: F811
    acte = journee["acte"]
    Acte.objects.filter(pk=acte.pk).update(fige_le=timezone.now())
    avant = Acte.objects.filter(pk=acte.pk).values().get()
    reponse = _geste(connecte, acte, "carte-vitale", "0", **HX)
    assert reponse.status_code == 409
    assert "annulez d'abord la facture, puis refaites-la" in html.unescape(
        reponse.content.decode())
    assert Acte.objects.filter(pk=acte.pk).values().get() == avant
    page = _page(connecte, _url_jour())
    carte = re.search(rf'<article[^>]*id="carte-acte-{acte.pk}".*?</article>', page, re.S).group(0)
    assert "Déjà facturé : lecture seule" in carte
    assert "hx-post" not in carte and "disabled" in carte


# --- Ordonnance photographiée ---------------------------------------------------------------------


def test_ordonnance_ouvre_la_capture_puis_la_fiche(connecte, journee):  # noqa: F811
    acte, patient = journee["acte"], journee["vu"]
    page = _page(connecte, _url_jour())
    capture = f"{reverse('ordonnances:nouvelle')}?patient={patient.pk}&acte={acte.pk}"
    assert capture in page
    capture_demande = f"{reverse('ordonnances:nouvelle')}?patient={journee['attendu'].pk}"
    assert f'href="{capture_demande}"' in page
    ordonnance = ordonnances.importer_ordonnance(IMAGE, nom="ordonnance-fictive.png",
                                                 patient=patient, actes=[acte])
    page = _page(connecte, _url_jour())
    carte = re.search(rf'<article[^>]*id="carte-acte-{acte.pk}".*?</article>', page, re.S).group(0)
    assert reverse("ordonnances:fiche", args=[ordonnance.pk]) in carte
    assert 'data-coche="oui"' in carte
    assert "1 ordonnance à photographier" in page


# --- « Bilan fait » d'une demande planifiée ------------------------------------------------------------


def test_bilan_fait_cree_l_acte_de_la_demande(connecte, journee):  # noqa: F811
    demande = journee["demande"]
    url = reverse("actes:journee_bilan_demande", args=[demande.pk])
    reponse = connecte.post(url, {"valeur": "1"}, **HX)
    assert reponse.status_code == 200
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.REALISEE and demande.acte is not None
    acte = demande.acte
    assert acte.visite_id == journee["visite"].pk and acte.realisation == Realisation.REALISE
    texte = html.unescape(reponse.content.decode())
    assert f'id="carte-acte-{acte.pk}"' in texte and "Enregistré ✓" in texte
    assert "2 patients · 2 bilans faits" in texte
    # Second toucher rapide : rien de plus.
    assert connecte.post(url, {"valeur": "1"}, **HX).status_code == 200
    assert Acte.objects.filter(patient=journee["attendu"]).count() == 1


def test_pieces_avant_bilan_inactives(connecte, journee):  # noqa: F811
    page = _page(connecte, _url_jour())
    carte = re.search(rf'<article[^>]*id="carte-demande-{journee["demande"].pk}".*?</article>',
                      page, re.S).group(0)
    assert "Se coche après « Bilan fait »." in carte
    assert reverse("actes:journee_bilan_demande", args=[journee["demande"].pk]) in carte
    assert "journee/actes/" not in carte


def test_site_a_plusieurs_entites_ouvre_la_fenetre(connecte, creer_lieu, creer_patient, bilan):  # noqa: F811
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif des Essais")
    EntiteFacturation.objects.create(lieu=lieu, nom="SMR fictif des Essais")
    patient = creer_patient(lieu)
    demande = _demande_planifiee(patient, lieu, bilan)
    url = reverse("actes:journee_bilan_demande", args=[demande.pk])

    reponse = connecte.post(url, {"valeur": "1"}, **HX)
    assert reponse.status_code == 200
    texte = html.unescape(reponse.content.decode())
    fenetre = re.search(r"<dialog[^>]*data-fenetre-obligatoire.*?</dialog>", texte, re.S).group(0)
    assert f'action="{url}"' in fenetre and 'name="valeur" value="1"' in fenetre
    assert '<div id="zone-fenetre" hx-swap-oob="true">' in texte
    assert not Acte.objects.exists()

    # Le choix revient par un envoi classique, puis retour à la page du jour.
    reponse = connecte.post(url, {"valeur": "1", "entite": ehpad.pk})
    assert reponse.status_code == 302
    acte = Acte.objects.get()
    assert reponse["Location"] == f"{_url_jour()}#carte-acte-{acte.pk}"
    patient.refresh_from_db()
    assert patient.entite_facturation == ehpad


def test_demande_sans_patient_identifie(connecte, lieu, bilan):  # noqa: F811
    demande = dem.creer_demande(date=DATE_ACTE, canal=CanalDemande.TELEPHONE,
                                nom_patient_libre="Fictif sans fiche", lieu=lieu,
                                nomenclature_prevue=bilan)
    dem.planifier([demande], DATE_ACTE, lieu)
    page = _page(connecte, _url_jour())
    assert "Fictif sans fiche" in page and "patient à identifier" in page
    reponse = connecte.post(reverse("actes:journee_bilan_demande", args=[demande.pk]),
                            {"valeur": "1"}, **HX)
    assert reponse.status_code == 422
    assert not Acte.objects.exists()


# --- Ajouter un patient -------------------------------------------------------------------------


def test_ajouter_un_patient_du_lieu_puis_d_ailleurs(connecte, journee, creer_lieu, creer_patient):  # noqa: F811
    visite, lieu = journee["visite"], journee["lieu"]
    voisin = creer_patient(lieu)
    lointain = creer_patient(creer_lieu())
    fragment = _page(connecte, reverse("actes:journee_patients", args=[visite.pk]))
    assert voisin.reference in fragment
    assert journee["vu"].reference not in fragment  # déjà sur la liste
    assert lointain.reference not in fragment       # les autres seulement sur recherche
    fragment = _page(connecte, reverse("actes:journee_patients", args=[visite.pk])
                     + f"?q={lointain.nom}")
    assert lointain.reference in fragment

    reponse = connecte.post(reverse("actes:journee_ajouter_patient", args=[visite.pk]),
                            {"patient": lointain.pk})
    assert reponse.status_code == 302
    demande = Demande.objects.get(patient=lointain)
    assert demande.statut == StatutDemande.PLANIFIEE and demande.visite == visite
    assert demande.canal == CanalDemande.SUR_PLACE
    assert reponse["Location"] == f"{_url_jour()}#carte-demande-{demande.pk}"
    page = _page(connecte, _url_jour())
    assert lointain.reference in page and "3 patients" in page
    # Une seconde fois : pas de doublon.
    connecte.post(reverse("actes:journee_ajouter_patient", args=[visite.pk]),
                  {"patient": lointain.pk})
    assert Demande.objects.filter(patient=lointain).count() == 1
    assert not Patient.objects.filter(archive_le__isnull=False).exists()
    assert Visite.objects.count() == 1
