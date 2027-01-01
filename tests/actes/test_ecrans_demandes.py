"""Écrans des demandes de bilan et de l'annonce des visites (brief §1, §3, §6.2).

Données fictives ; envois en simulation seulement.
"""
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes import urls as urls_actes
from apps.actes.models import Acte, CanalDemande, Demande, Nomenclature, StatutDemande, Visite
from apps.documents.models import Envoi, StatutEnvoi
from apps.ordonnances.models import Ordonnance
from apps.referentiels.models import Contact, ContactLieu, Patient, TypeContact
from apps.socle.models import ParametresCabinet
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN

pytestmark = pytest.mark.django_db

IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive pour les tests "
HX = {"HTTP_HX_REQUEST": "true"}
JOUR = date(2026, 3, 12)

# URL de l'application avant ce module (vérifiées par tests/actes/test_ecrans.py).
URL_ANTERIEURES = {
    "visites", "nouvelle_visite", "visite", "ajouter_acte", "patients_visite", "acte",
    "champ_acte", "nouvelle_note", "note", "tarifs", "grille", "valider_grille",
    "demarrer", "programmer",  # D141, D147 : vérifiées dans test_ecrans.py
}


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture(autouse=True)
def cabinet(db):
    parametres = ParametresCabinet.charger()
    parametres.nom, parametres.prenom = "Orthofictive", "Camille"
    parametres.save()


@pytest.fixture
def bilan(grille) -> Nomenclature:
    return Nomenclature.objects.get(code=CODE_BILAN)


@pytest.fixture
def ehpad(creer_lieu):
    return creer_lieu(email="accueil-ehpad@exemple.invalid")


@pytest.fixture
def idec(ehpad):
    contact = Contact.objects.create(type=TypeContact.IDEC, nom="Coordfictive", prenom="Alix",
                                     email="idec@exemple.invalid")
    ContactLieu.objects.create(contact=contact, lieu=ehpad)
    return contact


def _demande(patient=None, **kwargs) -> Demande:
    valeurs = {"date": date(2026, 3, 2), "canal": CanalDemande.EMAIL, "patient": patient}
    valeurs.update(kwargs)
    return dem.creer_demande(**valeurs)


def _page(client, url, status=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == status, (url, reponse.status_code)
    return reponse.content.decode()


# --- Session et URL ---------------------------------------------------------------------


# Noms des URL du module « Demandes » ; test_ecrans.py s'en sert pour vérifier que chaque
# URL de l'application a son contrôle de session, ici ou là-bas.
NOMS_URL_DEMANDES = {
    "demandes", "nouvelle_demande", "demande_patients", "planifier", "parametres_demandes",
    "demande", "demande_ordonnance", "demande_identifier", "deplacer_demande",
    "annuler_demande", "creer_acte_demande", "annonce_visite", "preparer_annonce",
    "confirmer_annonce", "annuler_annonce", "demi_journee_visite",
}


def test_les_ecrans_des_demandes_exigent_une_session(client, utilisateur, ehpad,  # noqa: F811
                                                     creer_patient):
    demande = _demande(creer_patient(ehpad))
    visite = dem.planifier([demande], JOUR, ehpad)
    envoi = dem.preparer_annonce(visite, "lieu")
    adresses = [
        ("get", reverse("actes:demandes")),
        ("get", reverse("actes:nouvelle_demande")),
        ("post", reverse("actes:nouvelle_demande")),
        ("get", reverse("actes:demande_patients")),
        ("post", reverse("actes:planifier")),
        ("get", reverse("actes:parametres_demandes")),
        ("get", reverse("actes:demande", args=[demande.pk])),
        ("post", reverse("actes:demande_ordonnance", args=[demande.pk])),
        ("post", reverse("actes:demande_identifier", args=[demande.pk])),
        ("post", reverse("actes:deplacer_demande", args=[demande.pk])),
        ("post", reverse("actes:annuler_demande", args=[demande.pk])),
        ("post", reverse("actes:creer_acte_demande", args=[demande.pk])),
        ("get", reverse("actes:annonce_visite", args=[visite.pk])),
        ("post", reverse("actes:preparer_annonce", args=[visite.pk])),
        ("post", reverse("actes:confirmer_annonce", args=[visite.pk, envoi.pk])),
        ("post", reverse("actes:annuler_annonce", args=[visite.pk, envoi.pk])),
        ("post", reverse("actes:demi_journee_visite", args=[visite.pk])),
        ("post", reverse("socle:edition", args=["actes", "demande", demande.pk, "motif"])),
    ]
    from tests.actes.test_journee import NOMS_URL_JOURNEE

    from tests.actes.test_ia import NOMS_URL_IA

    nouvelles = ({m.name for m in urls_actes.urlpatterns} - URL_ANTERIEURES - NOMS_URL_JOURNEE
                 - NOMS_URL_IA)
    verifiees = {u.rsplit("/actes/", 1)[-1] for _, u in adresses}
    assert len(nouvelles) == 16 and len(verifiees) >= 16  # chaque nouvelle URL est vérifiée ici
    for methode, url in adresses:
        reponse = getattr(client, methode)(url, {"note": "x", "date": "2026-03-20",
                                                 "motif": "x", "destinataire": "lieu"})
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    demande.refresh_from_db()
    envoi.refresh_from_db()
    assert demande.statut == StatutDemande.PLANIFIEE and demande.motif == ""
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    visite.refresh_from_db()
    assert visite.demi_journee == ""


def test_aucune_url_de_suppression():
    for motif in urls_actes.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


def test_onglet_demandes_et_pages_s_affichent(connecte, ehpad, creer_patient, bilan):  # noqa: F811
    demande = _demande(creer_patient(ehpad), nomenclature_prevue=bilan)
    for url in (reverse("actes:demandes"), reverse("actes:nouvelle_demande"),
                reverse("actes:nouvelle_demande") + f"?lieu={ehpad.pk}",
                reverse("actes:demande", args=[demande.pk]),
                reverse("actes:parametres_demandes"),
                reverse("actes:demandes") + "?onglet=planifiee"):
        page = _page(connecte, url)
        assert 'href="/actes/demandes/"' in page and "css/actes.css" in page
        assert "<script src=\"http" not in page
    assert 'href="/actes/demandes/"' in _page(connecte, reverse("actes:visites"))


# --- Saisie rapide ---------------------------------------------------------------------------


def test_saisie_avec_patient_existant_et_valeurs_proposees(connecte, ehpad, creer_patient,  # noqa: F811
                                                           bilan, idec):
    patient = creer_patient(ehpad)
    page = _page(connecte, reverse("actes:nouvelle_demande") + f"?lieu={ehpad.pk}")
    assert 'value="Bilan de déglutition"' in page  # motif pré-rempli
    assert patient.reference in page and str(idec) in page
    assert 'data-depot' in page and 'type="file"' in page  # glisser-déposer
    reponse = connecte.post(reverse("actes:nouvelle_demande"), {
        "lieu": ehpad.pk, "patient": patient.pk, "demandeur": idec.pk,
        "motif": "Bilan de déglutition", "nomenclature_prevue": bilan.pk,
        "date": "2026-03-02", "canal": CanalDemande.EMAIL,
    })
    assert reponse.status_code == 302
    demande = Demande.objects.get()
    assert reponse["Location"] == reverse("actes:demande", args=[demande.pk])
    assert (demande.patient, demande.lieu, demande.demandeur, demande.nomenclature_prevue) == (
        patient, ehpad, idec, bilan)
    # La saisie suivante dans ce lieu reprend l'acte envisagé.
    page = _page(connecte, reverse("actes:nouvelle_demande") + f"?lieu={ehpad.pk}")
    assert f'<option value="{bilan.pk}" selected' in page


def test_saisie_d_un_nouveau_patient_et_d_un_nouveau_demandeur(connecte, ehpad):  # noqa: F811
    reponse = connecte.post(reverse("actes:nouvelle_demande"), {
        "lieu": ehpad.pk, "patient": "nouveau", "patient_nom": "Nouvellefictive",
        "patient_prenom": "Rose", "patient_naissance": "1938-04-05",
        "demandeur": "nouveau", "demandeur_type": TypeContact.IDEC, "demandeur_nom": "Idecfictive",
        "demandeur_email": "idec2@exemple.invalid", "date": "2026-03-02", "canal": "telephone",
    })
    assert reponse.status_code == 302, reponse.content.decode()[:3000]
    demande = Demande.objects.get()
    assert demande.patient.nom == "Nouvellefictive" and demande.patient.lieu_de_vie == ehpad
    assert demande.demandeur.type == TypeContact.IDEC
    assert ContactLieu.objects.filter(contact=demande.demandeur, lieu=ehpad).exists()


def test_saisie_sans_patient_identifie(connecte, ehpad):  # noqa: F811
    reponse = connecte.post(reverse("actes:nouvelle_demande"), {
        "lieu": ehpad.pk, "patient": "inconnu", "nom_patient_libre": "Mme Fictive (ch. 12)",
        "date": "2026-03-02", "canal": "repondeur",
    })
    assert reponse.status_code == 302
    demande = Demande.objects.get()
    assert demande.patient is None and demande.lieu == ehpad
    page = _page(connecte, reverse("actes:demande", args=[demande.pk]))
    assert "Identifier le patient" in page
    # Ordonnance refusée tant que le patient n'est pas identifié.
    reponse = connecte.post(reverse("actes:nouvelle_demande"), {
        "lieu": ehpad.pk, "patient": "inconnu", "nom_patient_libre": "Autre fictif",
        "date": "2026-03-02", "canal": "email",
        "fichier": SimpleUploadedFile("pj.png", IMAGE, content_type="image/png"),
    })
    assert reponse.status_code == 422
    assert "choisissez ou créez le patient" in reponse.content.decode()
    assert Demande.objects.count() == 1 and not Ordonnance.objects.exists()


def test_ordonnance_jointe_a_la_saisie_puis_controle_propose(connecte, ehpad, creer_patient,  # noqa: F811
                                                            bilan):
    patient = creer_patient(ehpad)
    reponse = connecte.post(reverse("actes:nouvelle_demande"), {
        "lieu": ehpad.pk, "patient": patient.pk, "nomenclature_prevue": bilan.pk,
        "date": "2026-03-02", "canal": "email",
        "fichier": SimpleUploadedFile("piece-jointe.png", IMAGE, content_type="image/png"),
    })
    assert reponse.status_code == 302
    demande = Demande.objects.get()
    ordonnance = demande.ordonnance
    assert ordonnance.patient == patient and ordonnance.nomenclature_prevue == bilan
    assert ordonnance.document.chemin_absolu.read_bytes() == IMAGE
    page = _page(connecte, reverse("actes:demande", args=[demande.pk]))
    assert "Contrôler cette ordonnance" in page
    assert reverse("ordonnances:fiche", args=[ordonnance.pk]) in page
    # Un fichier d'un autre type est refusé, comme à l'écran des ordonnances.
    reponse = connecte.post(reverse("actes:nouvelle_demande"), {
        "lieu": ehpad.pk, "patient": patient.pk, "date": "2026-03-02", "canal": "email",
        "fichier": SimpleUploadedFile("faux.png", b"MZ pas une image", content_type="image/png"),
    })
    assert reponse.status_code == 422 and "Type de fichier non pris en charge" in \
        reponse.content.decode()


# --- Bilans en attente, planification, annonce ------------------------------------------------


def test_bilans_en_attente_par_lieu_les_plus_anciens_d_abord(connecte, creer_lieu,  # noqa: F811
                                                             creer_patient):
    recent, ancien = creer_lieu(), creer_lieu()
    _demande(creer_patient(recent), date=date(2026, 3, 1))
    _demande(creer_patient(ancien), date=date(2026, 2, 1))
    _demande(creer_patient(ancien), date=date(2026, 2, 20))
    page = _page(connecte, reverse("actes:demandes"))
    page = page[page.index('<main'):]  # l'arborescence de gauche liste aussi les lieux
    assert page.index(ancien.nom_affichage) < page.index(recent.nom_affichage)
    assert 'title="Demandes à planifier">2<' in page
    assert 'type="date"' in page and "Créer la visite ce jour-là" in page


def test_choisir_un_jour_puis_annoncer_et_confirmer(connecte, ehpad, creer_patient, bilan,  # noqa: F811
                                                    idec, monkeypatch):
    # Un lundi : l'annonce d'une visite ne part pas le dimanche (D92), et ce test ne doit
    # pas dépendre du jour où on le lance.
    from datetime import datetime, timezone as fuseau
    monkeypatch.setattr("apps.socle.horloge.maintenant",
                        lambda: datetime(2026, 11, 16, 9, tzinfo=fuseau.utc))
    d1 = _demande(creer_patient(ehpad), nomenclature_prevue=bilan, motif="Motif clinique fictif")
    d2 = _demande(creer_patient(ehpad), nomenclature_prevue=bilan)
    reponse = connecte.post(reverse("actes:planifier"), {
        "lieu": ehpad.pk, "date": JOUR.isoformat(), "demandes": [d1.pk, d2.pk]})
    visite = Visite.objects.get(date=JOUR, lieu=ehpad)
    assert reponse["Location"] == reverse("actes:annonce_visite", args=[visite.pk])
    # Même jour, même lieu : même visite.
    d3 = _demande(creer_patient(ehpad), nomenclature_prevue=bilan)
    connecte.post(reverse("actes:planifier"), {"lieu": ehpad.pk, "date": JOUR.isoformat(),
                                               "demandes": [d3.pk]})
    assert Visite.objects.filter(lieu=ehpad).count() == 1
    assert Demande.objects.filter(visite=visite, statut=StatutDemande.PLANIFIEE).count() == 3

    page = _page(connecte, reverse("actes:annonce_visite", args=[visite.pk]))
    assert d1.patient.reference in page and bilan.libelle in page
    assert "Motif clinique fictif" not in page
    assert not Envoi.objects.exists()  # rien de préparé sans action
    reponse = connecte.post(reverse("actes:preparer_annonce", args=[visite.pk]),
                            {"destinataire": f"contact:{idec.pk}"})
    envoi = Envoi.objects.get()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER and envoi.adresse == idec.email
    page = _page(connecte, reponse["Location"])
    assert "SIMULATION" in page and "Confirmer et envoyer" in page and idec.email in page
    connecte.post(reverse("actes:confirmer_annonce", args=[visite.pk, envoi.pk]))
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    page = _page(connecte, reverse("actes:visite", args=[visite.pk]))
    assert "Annoncer la visite" in page and "Créer l'acte" in page


def test_annuler_une_annonce_avant_son_depart(connecte, ehpad, creer_patient):  # noqa: F811
    visite = dem.planifier([_demande(creer_patient(ehpad))], JOUR, ehpad)
    envoi = dem.preparer_annonce(visite, "lieu")
    connecte.post(reverse("actes:annuler_annonce", args=[visite.pk, envoi.pk]))
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ANNULE


def test_creer_l_acte_depuis_la_fiche_visite(connecte, ehpad, creer_patient, bilan):  # noqa: F811
    patient = creer_patient(ehpad)
    demande = _demande(patient, nomenclature_prevue=bilan)
    ordonnance = dem.importer_ordonnance(demande, IMAGE, extension=".png")
    visite = dem.planifier([demande], JOUR, ehpad)
    reponse = connecte.post(reverse("actes:creer_acte_demande", args=[demande.pk]))
    acte = Acte.objects.get()
    assert reponse["Location"] == f"{reverse('actes:visite', args=[visite.pk])}#acte-{acte.pk}"
    assert acte.patient == patient and acte.nomenclature == bilan and acte.date == JOUR
    assert acte in ordonnance.actes.all()
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.REALISEE
    page = _page(connecte, reverse("actes:visite", args=[visite.pk]))
    assert "Acte créé ✓" in page


def test_annulation_avec_note(connecte, ehpad, creer_patient):  # noqa: F811
    demande = _demande(creer_patient(ehpad))
    reponse = connecte.post(reverse("actes:annuler_demande", args=[demande.pk]), {"note": ""})
    assert reponse.status_code == 422
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.A_PLANIFIER
    connecte.post(reverse("actes:annuler_demande", args=[demande.pk]),
                  {"note": "Bilan déjà fait par un confrère (fictif)"})
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ANNULEE
    page = _page(connecte, reverse("actes:demande", args=[demande.pk]))
    assert "Bilan déjà fait par un confrère" in page and "Annuler cette demande" not in page
    assert Demande.objects.count() == 1


def test_identifier_le_patient_depuis_la_fiche(connecte, ehpad, creer_patient):  # noqa: F811
    demande = _demande(None, nom_patient_libre="Fictif sans fiche", lieu=ehpad)
    patient = creer_patient(ehpad)
    connecte.post(reverse("actes:demande_identifier", args=[demande.pk]), {"patient": patient.pk})
    demande.refresh_from_db()
    assert demande.patient == patient


# --- Édition en ligne -------------------------------------------------------------------------


def test_edition_en_ligne_relue_apres_rechargement(connecte, ehpad, creer_patient):  # noqa: F811
    demande = _demande(creer_patient(ehpad), motif="Bilan de déglutition")
    url = reverse("socle:edition", args=["actes", "demande", demande.pk, "motif"])
    reponse = connecte.post(url, {"motif": "Bilan de déglutition, renouvellement"}, **HX)
    assert reponse.status_code == 200 and "Enregistré" in reponse.content.decode()
    page = _page(connecte, reverse("actes:demande", args=[demande.pk]))
    assert 'value="Bilan de déglutition, renouvellement"' in page
    assert "modifier" not in page.lower().replace("se modifie", "")
    # Demande annulée : plus modifiable.
    dem.annuler(demande, "fictif")
    assert connecte.post(url, {"motif": "autre"}, **HX).status_code == 409


def test_modele_de_l_annonce_modifiable_a_l_ecran(connecte, ehpad, creer_patient):  # noqa: F811
    url = reverse("socle:edition", args=["actes", "parametresdemandes", 1, "objet_annonce"])
    _page(connecte, reverse("actes:parametres_demandes"))
    reponse = connecte.post(url, {"objet_annonce": "Passage le {date_visite} {inconnue}"}, **HX)
    assert reponse.status_code == 422 and "Variable inconnue" in reponse.content.decode()
    reponse = connecte.post(url, {"objet_annonce": "Passage de l'orthophoniste le {date_visite}"},
                            **HX)
    assert reponse.status_code == 200
    visite = dem.planifier([_demande(creer_patient(ehpad))], JOUR, ehpad)
    assert dem.composer_annonce(visite)[0] == "Passage de l'orthophoniste le 12/03/2026"


def test_la_liste_ouvre_les_taches_des_demandes_anciennes(connecte, ehpad, creer_patient):  # noqa: F811
    from apps.socle import horloge

    ancienne = _demande(creer_patient(ehpad), date=horloge.aujourdhui() - timedelta(days=30))
    _page(connecte, reverse("actes:demandes"))
    _page(connecte, reverse("actes:demandes"))
    from apps.socle.models import Tache

    assert Tache.objects.filter(cle=f"demande:{ancienne.pk}:attente",
                                statut=Tache.Statut.A_FAIRE).count() == 1
    assert Patient.objects.get().nom not in Tache.objects.get().libelle
