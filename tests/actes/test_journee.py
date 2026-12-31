"""Écran « Ma journée » (proposition acceptée le 14/11/2026, refondue selon les décisions D75
et D88 du 15/11/2026) — données fictives : lieux, patients, médecins et marqueurs inventés.
Assistant : réponses simulées seulement (aucun appel réseau)."""
import html
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import resolve, reverse
from django.utils import timezone

from apps.actes import demandes as dem
from apps.actes import jour_j
from apps.actes import lecture_bilan_vide as lecture
from apps.actes.models import (
    NOM_A_IDENTIFIER,
    Acte,
    CanalDemande,
    Demande,
    Nomenclature,
    NoteSeance,
    Realisation,
    StatutDemande,
    Visite,
)
from apps.assistant import essais
from apps.assistant import services as assistant
from apps.assistant.images import reducteur_impose
from apps.assistant.models import DemandeIA, StatutProposition
from apps.bilans.models import Bilan, StatutBilan
from apps.ordonnances import services as ordonnances
from apps.ordonnances.models import Ordonnance
from apps.referentiels import fiches_proposees as fiches
from apps.referentiels.models import (
    Contact,
    EntiteFacturation,
    ModeFacturation,
    Patient,
    TypeContact,
)
from apps.socle import horloge
from apps.socle.models import Journal
from connecteurs.ia import ImageIA
from tests.interface.outils import png_fictif
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive pour les tests "

# URL de l'écran « Ma journée » (contrôle de session ci-dessous ; les autres modules de
# tests en tiennent compte dans leur décompte).
NOMS_URL_JOURNEE = {"journee", "journee_geste", "journee_vitale", "journee_commencer",
                    "journee_scanner", "journee_saisir", "journee_patients",
                    "journee_ajouter_bilan",
                    # Décisions D136 et D137 (23/11/2026).
                    "journee_attestation", "journee_type_bilan"}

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


def _bilan_vide(lieu, bilan, jour=DATE_ACTE, libre=NOM_A_IDENTIFIER) -> Demande:
    demande = dem.creer_demande(date=jour - timedelta(days=5), canal=CanalDemande.REPONDEUR,
                                nom_patient_libre=libre, lieu=lieu, nomenclature_prevue=bilan)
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


def _carte(page: str, cle: str) -> str:
    return re.search(rf'<article[^>]*id="carte-{cle}".*?</article>', page, re.S).group(0)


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
        ("post", reverse("actes:journee_vitale", args=[demande.pk])),
        ("post", reverse("actes:journee_attestation", args=[demande.pk])),
        ("post", reverse("actes:journee_type_bilan", args=[demande.pk])),
        ("post", reverse("actes:journee_commencer", args=[demande.pk])),
        ("get", reverse("actes:journee_scanner", args=[demande.pk])),
        ("post", reverse("actes:journee_saisir", args=[demande.pk])),
        ("get", reverse("actes:journee_patients", args=[visite.pk])),
        ("post", reverse("actes:journee_ajouter_bilan", args=[visite.pk])),
    ]
    noms = {resolve(u).url_name for _, u in adresses}
    assert noms == NOMS_URL_JOURNEE
    for methode, url in adresses:
        reponse = getattr(client, methode)(url, {"valeur": "1"})
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    acte.refresh_from_db()
    demande.refresh_from_db()
    assert acte.carte_vitale is True
    assert not demande.carte_vitale_lue and demande.acte is None
    assert not demande.attestation_droits_lue


def test_adresse_du_jour(connecte):  # noqa: F811
    assert _url_jour(date(2026, 3, 1)) == "/actes/journee/2026-03-01/"
    assert connecte.get("/actes/journee/2026-02-30/").status_code == 404
    assert connecte.get("/actes/journee/hier/").status_code == 404


# --- Page du jour --------------------------------------------------------------------------------


def test_page_une_carte_par_bilan_prevu_sans_bouton_bilan_fait(connecte, journee):  # noqa: F811
    page = _page(connecte, _url_jour())
    assert str(journee["lieu"]) in page
    assert "30 km aller-retour" in page or "30.0 km aller-retour" in page or "30,0 km" in page
    assert journee["vu"].reference in page and journee["attendu"].reference in page
    acte_carte = _carte(page, f"acte-{journee['acte'].pk}")
    demande_carte = _carte(page, f"demande-{journee['demande'].pk}")
    for carte in (acte_carte, demande_carte):
        assert "Carte Vitale lue" in carte and "Ordonnance" in carte
    assert "Commencer le bilan" in demande_carte
    assert "Commencer le compte rendu" in acte_carte  # acte sans compte rendu
    assert "Annuler ce bilan (commencé par erreur)" in acte_carte
    assert "Attestation de droits" in acte_carte
    # D88 : « Bilan fait » n'est plus un bouton.
    assert "Bilan fait" not in page and "bilan-fait/" not in demande_carte
    assert "+ Ajouter un bilan" in page
    assert "2 bilans · 0 terminé · 1 en cours · 2 ordonnances manquantes" in page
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


def test_aucune_donnee_clinique_sur_les_cartes(connecte, journee):  # noqa: F811
    note_seance, motif, note_demande = MARQUEURS_CLINIQUES
    NoteSeance.objects.create(acte=journee["acte"], texte=note_seance)
    Demande.objects.filter(pk=journee["demande"].pk).update(motif=motif, note=note_demande)
    page = _page(connecte, _url_jour())
    for marqueur in MARQUEURS_CLINIQUES:
        assert marqueur not in page
    assert "Note de séance" not in page
    # L'intitulé de l'acte n'apparaît que dans la liste des types de bilan à choisir.
    libelle = journee["acte"].nomenclature.libelle
    for cle in (f"acte-{journee['acte'].pk}", f"demande-{journee['demande'].pk}"):
        assert libelle not in _carte(page, cle)
    sans_options = re.sub(r"<option[^>]*>.*?</option>", "", page, flags=re.S)
    assert libelle not in sans_options


def test_demi_journee_affichee(connecte, journee):  # noqa: F811
    dem.fixer_demi_journee(journee["visite"], "matin")
    page = _page(connecte, _url_jour())
    entete = re.search(r'<header class="journee-visite-entete">.*?</header>', page, re.S).group(0)
    assert "Matin" in entete


# --- Gestes sur un acte ------------------------------------------------------------------------


@pytest.mark.parametrize(("geste", "champ", "oui", "non"), [
    ("carte-vitale", "carte_vitale", True, False),
    ("attestation", "attestation_droits", True, False),
    ("bilan-fait", "realisation", Realisation.REALISE, Realisation.ANNULE),
])
def test_chaque_geste_enregistre_et_se_defait(connecte, journee, geste, champ, oui, non):  # noqa: F811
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


def test_annuler_un_bilan_commence_par_erreur_puis_le_retablir(connecte, journee):  # noqa: F811
    acte = journee["acte"]
    montant = acte.montant_acte
    reponse = _geste(connecte, acte, "bilan-fait", "0", **HX)
    texte = html.unescape(reponse.content.decode())
    assert "Rétablir ce bilan" in texte and 'data-etat-bilan="annule"' in texte
    acte.refresh_from_db()
    assert acte.realisation == Realisation.ANNULE and acte.montant_acte == 0
    page = _page(connecte, _url_jour())
    assert "1 bilan · 0 terminé" in page and "annulé" in page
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
    carte = _carte(_page(connecte, _url_jour()), f"acte-{acte.pk}")
    assert "Déjà facturé : lecture seule" in carte
    assert "hx-post" not in carte and "disabled" in carte
    assert "Annuler ce bilan" not in carte


# --- Ordonnance --------------------------------------------------------------------------------------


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
    carte = _carte(page, f"acte-{acte.pk}")
    assert reverse("ordonnances:fiche", args=[ordonnance.pk]) in carte
    assert 'data-coche="oui"' in carte and "Ordonnance reçue" in carte
    assert "Reçue, à contrôler" in carte
    assert "1 ordonnance manquante" in page


# --- Carte Vitale à tout moment (D88) --------------------------------------------------------------


def test_carte_vitale_avant_le_bilan_puis_reportee_sur_l_acte(connecte, journee, utilisateur):  # noqa: F811
    demande = journee["demande"]
    url = reverse("actes:journee_vitale", args=[demande.pk])
    for valeur, attendu in (("1", True), ("0", False), ("1", True), ("1", True)):
        reponse = connecte.post(url, {"valeur": valeur}, **HX)
        assert reponse.status_code == 200
        texte = html.unescape(reponse.content.decode())
        assert f'id="carte-demande-{demande.pk}"' in texte and "Enregistré ✓" in texte
        demande.refresh_from_db()
        assert demande.carte_vitale_lue is attendu
    assert Journal.objects.filter(action="demande_vitale", objet_id=demande.pk).count() == 3
    carte = _carte(_page(connecte, _url_jour()), f"demande-{demande.pk}")
    assert 'aria-checked="true"' in carte
    assert not Acte.objects.filter(patient=journee["attendu"]).exists()
    # Le bilan commence : l'acte porte la carte Vitale notée avant.
    acte = jour_j.commencer(demande, utilisateur)
    assert acte.carte_vitale is True
    # Ensuite, le geste sur la demande s'applique à l'acte.
    connecte.post(url, {"valeur": "0"}, **HX)
    acte.refresh_from_db()
    assert acte.carte_vitale is False


# --- Commencer le bilan ; état dérivé du compte rendu (D88) ---------------------------------------


def test_commencer_le_bilan_cree_l_acte_et_le_compte_rendu(connecte, journee):  # noqa: F811
    demande = journee["demande"]
    url = reverse("actes:journee_commencer", args=[demande.pk])
    reponse = connecte.post(url)
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.REALISEE and demande.acte is not None
    acte = demande.acte
    assert acte.visite_id == journee["visite"].pk and acte.realisation == Realisation.REALISE
    compte_rendu = Bilan.objects.get(acte=acte)
    assert compte_rendu.est_brouillon
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("bilans:acte", args=[acte.pk])
    # Deux touchers : rien de plus, le même compte rendu.
    assert connecte.post(url).status_code == 302
    assert Acte.objects.filter(patient=journee["attendu"]).count() == 1
    assert Bilan.objects.filter(acte=acte).count() == 1
    # En HTMX : redirection du navigateur vers le formulaire.
    reponse = connecte.post(url, **HX)
    assert reponse["HX-Redirect"] == reverse("bilans:acte", args=[acte.pk])


def test_etat_du_bilan_decoule_du_compte_rendu(connecte, journee, utilisateur):  # noqa: F811
    acte = jour_j.commencer(journee["demande"], utilisateur)
    cle = f"acte-{acte.pk}"
    carte = _carte(_page(connecte, _url_jour()), cle)
    assert 'data-etat-bilan="en_cours"' in carte and "Reprendre le bilan" in carte
    Bilan.objects.filter(acte=acte).update(statut=StatutBilan.FINALISE)
    page = _page(connecte, _url_jour())
    carte = _carte(page, cle)
    assert 'data-etat-bilan="termine"' in carte and "Terminé" in carte
    assert "Voir le compte rendu" in carte
    assert "2 bilans · 1 terminé" in page
    Bilan.objects.filter(acte=acte).update(statut=StatutBilan.ENVOYE)
    assert "Terminé et envoyé" in _carte(_page(connecte, _url_jour()), cle)
    # Un acte sans compte rendu : à rédiger.
    carte = _carte(_page(connecte, _url_jour()), f"acte-{journee['acte'].pk}")
    assert 'data-etat-bilan="a_rediger"' in carte


def test_commencer_demande_le_type_s_il_manque(connecte, lieu, creer_patient, bilan):  # noqa: F811
    patient = creer_patient(lieu)
    demande = _demande_planifiee(patient, lieu, None)
    carte = _carte(_page(connecte, _url_jour()), f"demande-{demande.pk}")
    assert 'name="nomenclature" required' in carte and bilan.libelle in carte
    url = reverse("actes:journee_commencer", args=[demande.pk])
    reponse = connecte.post(url)
    assert reponse.status_code == 302 and not Acte.objects.exists()
    reponse = connecte.post(url, {"nomenclature": bilan.pk})
    acte = Acte.objects.get()
    assert acte.nomenclature == bilan
    assert reponse["Location"] == reverse("bilans:acte", args=[acte.pk])


def test_site_a_plusieurs_entites_ouvre_la_fenetre(connecte, creer_lieu, creer_patient, bilan):  # noqa: F811
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif des Essais")
    EntiteFacturation.objects.create(lieu=lieu, nom="SMR fictif des Essais")
    patient = creer_patient(lieu)
    demande = _demande_planifiee(patient, lieu, bilan)
    url = reverse("actes:journee_commencer", args=[demande.pk])

    reponse = connecte.post(url)
    assert reponse.status_code == 200
    texte = html.unescape(reponse.content.decode())
    fenetre = re.search(r"<dialog[^>]*data-fenetre-obligatoire.*?</dialog>", texte, re.S).group(0)
    assert f'action="{url}"' in fenetre
    assert not Acte.objects.exists()

    reponse = connecte.post(url, {"entite": ehpad.pk})
    assert reponse.status_code == 302
    acte = Acte.objects.get()
    assert reponse["Location"] == reverse("bilans:acte", args=[acte.pk])
    patient.refresh_from_db()
    assert patient.entite_facturation == ehpad


# --- Bilans vides (D75) -----------------------------------------------------------------------------


def test_bilans_vides_numerotes(connecte, lieu, bilan):  # noqa: F811
    vides = [_bilan_vide(lieu, bilan, libre=f"{NOM_A_IDENTIFIER} ({n} sur 3)") for n in (1, 2, 3)]
    nomme = _bilan_vide(lieu, bilan, libre="FICTIVETTE Jeanne")
    page = _page(connecte, _url_jour())
    for rang, demande in enumerate(vides + [nomme], start=1):
        carte = _carte(page, f"demande-{demande.pk}")
        assert f">Bilan {rang}</h3>" in carte and "patient à identifier" in carte
        assert "Saisir le patient" in carte and "Scanner l'ordonnance" in carte
        assert "Commencer le bilan" not in carte
    assert "Nom noté : FICTIVETTE Jeanne" in _carte(page, f"demande-{nomme.pk}")
    assert "4 bilans · 0 terminé · 4 ordonnances manquantes" in page
    # Un bilan vide ne commence pas sans patient.
    reponse = connecte.post(reverse("actes:journee_commencer", args=[vides[0].pk]))
    assert reponse.status_code == 302 and not Acte.objects.exists()


def test_saisir_le_patient_homonyme_repris_puis_bilan(connecte, lieu, creer_patient, bilan):  # noqa: F811
    existant = creer_patient(lieu)
    demande = _bilan_vide(lieu, bilan)
    url = reverse("actes:journee_saisir", args=[demande.pk])
    assert "Saisir le patient" in _page(connecte, url)
    saisie = {"nom": existant.nom.upper(), "prenom": existant.prenom,
              "date_naissance": existant.date_naissance.isoformat()}
    reponse = connecte.post(url, saisie)
    assert reponse.status_code == 200  # homonymes proposés, rien n'est créé
    texte = html.unescape(reponse.content.decode())
    assert "Déjà dans le logiciel ?" in texte and existant.reference in texte
    assert "même nom, prénom et date de naissance" in texte
    assert f'name="reprendre" value="{existant.pk}"' in texte
    assert Patient.objects.count() == 1 and not Acte.objects.exists()

    reponse = connecte.post(url, {**saisie, "reprendre": existant.pk})
    demande.refresh_from_db()
    assert demande.patient == existant and demande.statut == StatutDemande.REALISEE
    acte = demande.acte
    assert acte.patient == existant and Bilan.objects.filter(acte=acte).exists()
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("bilans:acte", args=[acte.pk])
    assert Patient.objects.count() == 1


def test_saisir_un_nouveau_patient(connecte, lieu, creer_patient, bilan):  # noqa: F811
    homonyme = creer_patient(lieu)
    demande = _bilan_vide(lieu, bilan)
    url = reverse("actes:journee_saisir", args=[demande.pk])
    reponse = connecte.post(url, {"nom": "", "prenom": "Odile"})
    assert reponse.status_code == 422 and not Patient.objects.exclude(pk=homonyme.pk).exists()
    # Même nom, autre prénom : proposé, puis « créer la fiche ».
    saisie = {"nom": homonyme.nom, "prenom": "Odile", "date_naissance": "1938-03-03"}
    assert "Déjà dans le logiciel ?" in html.unescape(connecte.post(url, saisie).content.decode())
    reponse = connecte.post(url, {**saisie, "creer": "1"})
    nouveau = Patient.objects.get(prenom="Odile")
    assert nouveau.lieu_de_vie == lieu and nouveau.date_naissance == date(1938, 3, 3)
    demande.refresh_from_db()
    assert demande.patient == nouveau and demande.acte is not None
    assert reponse["Location"] == reverse("bilans:acte", args=[demande.acte_id])
    # Une seconde saisie sur le même bilan ne crée rien de plus.
    assert connecte.post(url, {**saisie, "creer": "1"}).status_code == 302
    assert Patient.objects.filter(prenom="Odile").count() == 1


def test_saisir_sans_homonyme_cree_directement(connecte, lieu, bilan):  # noqa: F811
    demande = _bilan_vide(lieu, bilan)
    reponse = connecte.post(reverse("actes:journee_saisir", args=[demande.pk]),
                            {"nom": "Inventaire", "prenom": "Rose"})
    patient = Patient.objects.get(nom="Inventaire")
    demande.refresh_from_db()
    assert demande.patient == patient and reponse.status_code == 302


# --- Bilan vide : ordonnance scannée, lue par l'assistant, fiches à relire ---------------------------


def _lecture(**valeurs):
    from apps.ordonnances.ia import CHAMPS_TEXTE

    base = {nom: None for nom in CHAMPS_TEXTE}
    base.update(signature_presente=True, mention_a_domicile=False, zone_ald="pas_de_zone",
                lisible=True)
    base.update(valeurs)
    return base


LU = {"patient_nom": "FICTIVAL", "patient_prenom": "Odile", "patient_naissance": "03/03/1938",
      "medecin_nom": "Dr Alexis EXEMPLAIRE", "medecin_prenom": None,
      "date_ordonnance": "20/02/2026"}


def _scanner(client, demande, contenu=None):
    contenu = contenu if contenu is not None else png_fictif(400, 300)
    return client.post(reverse("actes:journee_scanner", args=[demande.pk]),
                       {"fichier": SimpleUploadedFile("ordo.png", contenu,
                                                      content_type="image/png")})


def test_scanner_sans_assistant_garde_la_photo(connecte, lieu, bilan):  # noqa: F811
    demande = _bilan_vide(lieu, bilan)
    assert "Garder cette ordonnance" in _page(connecte, reverse("actes:journee_scanner",
                                                                args=[demande.pk]))
    reponse = _scanner(connecte, demande)
    assert reponse.status_code == 302
    assert reponse["Location"] == f"{_url_jour()}#carte-demande-{demande.pk}"
    demande.refresh_from_db()
    document = demande.photo_ordonnance
    assert document is not None and document.patient is None and document.lieu == lieu
    assert not Ordonnance.objects.exists() and not DemandeIA.objects.exists()
    carte = _carte(_page(connecte, _url_jour()), f"demande-{demande.pk}")
    assert "Ordonnance scannée" in carte and 'data-coche="oui"' in carte
    # Refusé : un fichier qui n'est ni une image ni un PDF.
    reponse = _scanner(connecte, demande, b"pas une image")
    assert reponse.status_code == 422


def test_bilan_vide_scanne_lu_releve_puis_tout_rattache(connecte, allume, lieu, bilan,  # noqa: F811
                                                         utilisateur):  # noqa: F811
    demande = _bilan_vide(lieu, bilan)
    with reducteur_impose(lambda contenu, mime, cote: ImageIA(contenu, mime)):
        assert _scanner(connecte, demande).status_code == 302
        carte = _carte(_page(connecte, _url_jour()), f"demande-{demande.pk}")
        assert "L'assistant lira l'ordonnance dès qu'il sera joignable" in carte
        with essais.reponses_simulees({lecture.CODE: _lecture(**LU)}) as client:
            demande_ia = DemandeIA.objects.get(competence=lecture.CODE)
            demande_ia = assistant.traiter(demande_ia)
    assert demande_ia.statut == "terminee", demande_ia.message_erreur
    (requete,) = client.requetes
    assert requete.images and requete.schema["required"]

    # Deux fiches à relire sur la demande : le patient, et le médecin inconnu.
    ouvertes = {fiches.lire(p).role: p for p in fiches.ouvertes(objet=demande)}
    assert set(ouvertes) == {"patient", "prescripteur"}
    patient_lu = fiches.lire(ouvertes["patient"])
    assert patient_lu.valeurs == {"nom": "FICTIVAL", "prenom": "Odile",
                                  "date_naissance": "1938-03-03"}
    assert patient_lu.cibles == {"lieu": lieu.pk, "demande": demande.pk}
    assert fiches.lire(ouvertes["prescripteur"]).valeurs["nom"] == "EXEMPLAIRE"
    carte = _carte(_page(connecte, _url_jour()), f"demande-{demande.pk}")
    assert carte.count("Relire :") == 2
    assert fiches.url_relecture(ouvertes["patient"]) in carte
    assert not Patient.objects.exists() and not Contact.objects.exists()  # rien sans relecture

    # Relecture du patient : la fiche est créée, devient le patient de la demande ; la
    # photo devient son ordonnance, l'acte et le compte rendu sont créés.
    assistant.accepter(ouvertes["patient"], utilisateur, {
        "geste": "creer", "valeurs": {"nom": "FICTIVAL", "prenom": "Odile",
                                      "date_naissance": "1938-03-03", "lieu_de_vie": lieu.pk}},
        relue=True)
    demande.refresh_from_db()
    patient = Patient.objects.get()
    assert demande.patient == patient
    ordonnance = Ordonnance.objects.get()
    assert ordonnance.patient == patient and demande.ordonnance == ordonnance
    assert ordonnance.document.patient == patient
    acte = demande.acte
    assert acte is not None and acte.patient == patient
    assert list(ordonnance.actes.all()) == [acte]
    assert Bilan.objects.filter(acte=acte).exists()
    # La fiche du médecin est passée sur l'ordonnance (elle en deviendra le prescripteur).
    assert not fiches.ouvertes(objet=demande).exists()
    (fiche_medecin,) = fiches.ouvertes(objet=ordonnance)
    assert fiches.lire(fiche_medecin).cibles == {"ordonnance": ordonnance.pk,
                                                  "patient": patient.pk, "lieu": lieu.pk}
    assistant.accepter(fiche_medecin, utilisateur, {
        "geste": "creer", "valeurs": {"type": TypeContact.MEDECIN, "nom": "EXEMPLAIRE",
                                      "prenom": "Alexis"}}, relue=True)
    medecin = Contact.objects.get(type=TypeContact.MEDECIN)
    ordonnance.refresh_from_db()
    patient.refresh_from_db()
    assert ordonnance.prescripteur == medecin and patient.medecin_traitant == medecin
    # La carte est devenue celle de l'acte.
    page = _page(connecte, _url_jour())
    assert f'id="carte-acte-{acte.pk}"' in page and patient.reference in page


def test_saisie_a_la_main_puis_lecture_inutile(connecte, allume, lieu, bilan):  # noqa: F811
    """Sur place l'assistant ne répond pas : le patient est saisi à la main ; l'ordonnance
    scannée va dans son dossier et la lecture en attente du bilan vide est abandonnée."""
    demande = _bilan_vide(lieu, bilan)
    with reducteur_impose(lambda contenu, mime, cote: ImageIA(contenu, mime)):
        _scanner(connecte, demande)
    lecture_en_file = DemandeIA.objects.get(competence=lecture.CODE)
    reponse = connecte.post(reverse("actes:journee_saisir", args=[demande.pk]),
                            {"nom": "Inventaire", "prenom": "Rose"})
    demande.refresh_from_db()
    assert demande.patient is not None and demande.ordonnance is not None
    assert demande.acte is not None
    assert reponse["Location"] == reverse("bilans:acte", args=[demande.acte_id])
    lecture_en_file.refresh_from_db()
    assert lecture_en_file.statut == "annulee"
    # L'ordonnance du patient est lue à son tour, comme toute ordonnance importée.
    assert DemandeIA.objects.filter(competence="ordonnances.lecture").exists()


def test_lecture_sans_nom_ne_propose_rien(allume, lieu, bilan, utilisateur):  # noqa: F811
    demande = _bilan_vide(lieu, bilan)
    jour_j.garder_photo(demande, png_fictif(400, 300), extension=".png")
    with reducteur_impose(lambda contenu, mime, cote: ImageIA(contenu, mime)):
        with essais.reponses_simulees({lecture.CODE: _lecture(lisible=False)}):
            assistant.traiter(DemandeIA.objects.get(competence=lecture.CODE))
    assert not fiches.ouvertes(objet=demande).exists()


# --- Ajouter un bilan (type obligatoire, D88) ---------------------------------------------------------


def test_ajouter_un_bilan_vide_type_obligatoire(connecte, journee, bilan):  # noqa: F811
    visite = journee["visite"]
    url = reverse("actes:journee_ajouter_bilan", args=[visite.pk])
    page = _page(connecte, _url_jour())
    formulaire = re.search(rf'<form[^>]*id="ajout-bilan-{visite.pk}".*?</form>', page, re.S).group(0)
    assert '<select id="ajout-type' in formulaire and 'required' in formulaire
    assert re.search(r'<option value="">— Choisissez le type de bilan —</option>', formulaire)
    assert "selected" not in formulaire  # rien n'est choisi d'office
    avant = Demande.objects.count()
    reponse = connecte.post(url, {})
    assert reponse.status_code == 302 and Demande.objects.count() == avant
    reponse = connecte.post(url, {"nomenclature": bilan.pk})
    assert Demande.objects.count() == avant  # D136 : premier bilan ou renouvellement aussi
    reponse = connecte.post(url, {"nomenclature": bilan.pk, "type_bilan": "bilan_initial"})
    demande = Demande.objects.latest("pk")
    assert demande.patient is None and demande.sans_nom and demande.visite == visite
    assert demande.nomenclature_prevue == bilan and demande.canal == CanalDemande.SUR_PLACE
    assert reponse["Location"] == f"{_url_jour()}#carte-demande-{demande.pk}"
    page = _page(connecte, _url_jour())
    assert ">Bilan 1</h3>" in _carte(page, f"demande-{demande.pk}")
    assert "3 bilans" in page


def test_ajouter_un_patient_du_lieu_puis_d_ailleurs(connecte, journee, creer_lieu,  # noqa: F811
                                                    creer_patient, bilan):
    visite, lieu = journee["visite"], journee["lieu"]
    voisin = creer_patient(lieu)
    lointain = creer_patient(creer_lieu())
    fragment = _page(connecte, reverse("actes:journee_patients", args=[visite.pk]))
    assert voisin.reference in fragment
    assert f'form="ajout-bilan-{visite.pk}"' in fragment
    assert journee["vu"].reference not in fragment  # déjà sur la liste
    assert lointain.reference not in fragment       # les autres seulement sur recherche
    fragment = _page(connecte, reverse("actes:journee_patients", args=[visite.pk])
                     + f"?q={lointain.nom}")
    assert lointain.reference in fragment

    url = reverse("actes:journee_ajouter_bilan", args=[visite.pk])
    assert connecte.post(url, {"patient": lointain.pk}).status_code == 302
    assert not Demande.objects.filter(patient=lointain).exists()  # type obligatoire
    reponse = connecte.post(url, {"patient": lointain.pk, "nomenclature": bilan.pk,
                                  "type_bilan": "bilan_initial"})
    demande = Demande.objects.get(patient=lointain)
    assert demande.statut == StatutDemande.PLANIFIEE and demande.visite == visite
    assert demande.canal == CanalDemande.SUR_PLACE
    assert reponse["Location"] == f"{_url_jour()}#carte-demande-{demande.pk}"
    page = _page(connecte, _url_jour())
    assert lointain.reference in page and "3 bilans" in page
    # Une seconde fois : pas de doublon.
    connecte.post(url, {"patient": lointain.pk, "nomenclature": bilan.pk,
                        "type_bilan": "bilan_initial"})
    assert Demande.objects.filter(patient=lointain).count() == 1
    assert not Patient.objects.filter(archive_le__isnull=False).exists()
    assert Visite.objects.count() == 1


# --- Assistant allumé (réponses simulées) -----------------------------------------------------------


@pytest.fixture
def allume(db):
    return essais.allumer()
