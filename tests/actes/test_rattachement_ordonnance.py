"""Ordonnance importée rattachée d'office à la demande de bilan du même patient
(décision D24) — données fictives."""
from datetime import date
from pathlib import Path

import pytest
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes.models import CanalDemande, Demande, Nomenclature, StatutDemande
from apps.ordonnances import services as services_ordonnances
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive pour les tests "


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


def _demande(patient, jour=date(2026, 2, 20), **kwargs) -> Demande:
    return dem.creer_demande(date=jour, canal=CanalDemande.EMAIL, patient=patient, **kwargs)


def _importer(patient, **kwargs):
    """Import depuis l'écran des ordonnances (application ``ordonnances``)."""
    return services_ordonnances.importer_ordonnance(IMAGE, nom="ordonnance-fictive.png",
                                                    patient=patient, **kwargs)


def test_cas_nominal(creer_lieu, creer_patient, grille):
    patient = creer_patient(creer_lieu())
    bilan = Nomenclature.objects.get(code=CODE_BILAN)
    demande = _demande(patient, nomenclature_prevue=bilan)
    ordonnance = _importer(patient)
    demande.refresh_from_db()
    assert demande.ordonnance == ordonnance
    trace = Journal.objects.get(action=dem.ACTION_RATTACHEMENT_AUTO, objet_id=demande.pk)
    assert trace.detail == {"ordonnance": ordonnance.pk, "remplace": None}
    # Comme à l'import depuis la demande : l'acte prévu est repris sur l'ordonnance.
    ordonnance.refresh_from_db()
    assert ordonnance.nomenclature_prevue == bilan


def test_plusieurs_demandes_la_plus_ancienne_d_abord(creer_lieu, creer_patient, grille):
    lieu = creer_lieu()
    patient = creer_patient(lieu)
    recente = _demande(patient, jour=date(2026, 2, 25))
    ancienne = _demande(patient, jour=date(2026, 2, 10))
    dem.planifier([recente], DATE_ACTE, lieu)  # planifiée : reste ouverte
    premiere = _importer(patient)
    seconde = _importer(patient)
    ancienne.refresh_from_db()
    recente.refresh_from_db()
    assert ancienne.ordonnance == premiere
    assert recente.ordonnance == seconde
    # Une troisième n'a plus de demande sans ordonnance : rien ne bouge.
    _importer(patient)
    assert {d.ordonnance_id for d in Demande.objects.all()} == {premiere.pk, seconde.pk}


def test_jamais_une_demande_realisee_ou_annulee(creer_lieu, creer_patient, grille):
    lieu = creer_lieu()
    patient = creer_patient(lieu)
    annulee = _demande(patient, jour=date(2026, 2, 1))
    dem.annuler(annulee, "Motif fictif d'annulation")
    realisee = _demande(patient, jour=date(2026, 2, 2),
                        nomenclature_prevue=Nomenclature.objects.get(code=CODE_BILAN))
    dem.planifier([realisee], DATE_ACTE, lieu)
    dem.creer_acte(realisee)
    _importer(patient)
    for demande in (annulee, realisee):
        demande.refresh_from_db()
        assert demande.ordonnance_id is None
        assert demande.statut in (StatutDemande.ANNULEE, StatutDemande.REALISEE)
    assert not Journal.objects.filter(action=dem.ACTION_RATTACHEMENT_AUTO).exists()


def test_autre_patient_non_concerne(creer_lieu, creer_patient, grille):
    lieu = creer_lieu()
    demande = _demande(creer_patient(lieu))
    _importer(creer_patient(lieu))
    demande.refresh_from_db()
    assert demande.ordonnance_id is None


def test_idempotent(creer_lieu, creer_patient, grille):
    patient = creer_patient(creer_lieu())
    demande = _demande(patient)
    ordonnance = _importer(patient)
    ordonnance.signature_presente = True
    ordonnance.save()  # un enregistrement ultérieur ne rattache rien de plus
    assert dem.rattacher_ordonnance_d_office(ordonnance) is None
    autre = _demande(patient, jour=date(2026, 2, 21))
    ordonnance.save()
    autre.refresh_from_db()
    demande.refresh_from_db()
    assert demande.ordonnance == ordonnance and autre.ordonnance_id is None
    assert Journal.objects.filter(action=dem.ACTION_RATTACHEMENT_AUTO).count() == 1


def test_ordonnance_corrigee_prend_la_place_de_l_ancienne(creer_lieu, creer_patient, grille):
    patient = creer_patient(creer_lieu())
    demande = _demande(patient)
    initiale = _importer(patient)
    corrigee = _importer(patient, remplace=initiale)
    demande.refresh_from_db()
    assert demande.ordonnance == corrigee
    assert dem.ordonnance_courante(demande) == corrigee
    trace = Journal.objects.filter(action=dem.ACTION_RATTACHEMENT_AUTO).latest("pk")
    assert trace.detail == {"ordonnance": corrigee.pk, "remplace": initiale.pk}


def test_import_depuis_une_demande_n_est_pas_detourne(creer_lieu, creer_patient, grille):
    patient = creer_patient(creer_lieu())
    ancienne = _demande(patient, jour=date(2026, 2, 10))
    choisie = _demande(patient, jour=date(2026, 2, 20))
    ordonnance = dem.importer_ordonnance(choisie, IMAGE, extension=".png")
    ancienne.refresh_from_db()
    choisie.refresh_from_db()
    assert choisie.ordonnance == ordonnance
    assert ancienne.ordonnance_id is None


def test_la_fiche_de_la_demande_le_montre(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    patient = creer_patient(creer_lieu())
    demande = _demande(patient)
    _importer(patient)
    page = connecte.get(reverse("actes:demande", args=[demande.pk])).content.decode()
    assert 'id="ordonnance-rattachee-auto"' in page
    assert "Ordonnance rattachée automatiquement" in page
