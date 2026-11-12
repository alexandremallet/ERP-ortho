"""Données fictives des tests du lot 8 : lieux, patients et médecins inventés, adresses
en « .invalid ». Les fixtures de montage des actes et des ordonnances viennent du lot 5."""
from datetime import date
from decimal import Decimal

import pytest

from apps.ordonnances import services as services_ordonnances
from apps.referentiels.models import ALD
from tests.ordonnances.conftest import (  # noqa: F401  (fixtures réutilisées)
    CODE_BILAN,
    DATE_ACTE,
    IMAGE,
    cabinet,
    creer_acte,
    creer_lieu,
    creer_medecin,
    creer_patient,
    donnees,
    grille,
    horloge,
    importer,
    lieu,
    ordonnance_controlee,
    renseigner,
)

IMAGE_REDRESSEE = b"\x89PNG\r\n\x1a\n ordonnance fictive redressee "
DATE_ORDONNANCE = date(2026, 2, 20)
ADELI = "123456789"
RPPS = "10000000001"


class LanceurSimule:
    """Remplace le lancement de l'Explorateur : garde les arguments reçus."""

    def __init__(self, erreur: Exception | None = None):
        self.appels: list[list[str]] = []
        self.erreur = erreur

    def __call__(self, arguments):
        self.appels.append(list(arguments))
        if self.erreur is not None:
            raise self.erreur


@pytest.fixture(autouse=True)
def aucun_explorateur(monkeypatch):
    """Jamais d'Explorateur réel pendant les tests : le lanceur système est simulé."""
    lanceur = LanceurSimule()
    monkeypatch.setattr("apps.soins2000.services._lanceur_systeme", lanceur)
    return lanceur


@pytest.fixture
def medecin_complet(creer_medecin):
    return creer_medecin(email="dr.fictif@exemple.invalid", adeli=ADELI, rpps=RPPS)


@pytest.fixture
def acte_ald_domicile(lieu, creer_patient, creer_acte, ordonnance_controlee, medecin_complet):
    """Critère du lot 8 : acte ALD à domicile, circuit C, carte Vitale présente, ordonnance
    conforme avec image exportée, acte porteur du déplacement, lieu à 30 km."""
    assert lieu.km_aller_retour == Decimal("30")
    patient = creer_patient(lieu, ald=ALD.OUI)
    acte = creer_acte(patient, prescripteur=medecin_complet)
    ordonnance, resultat = ordonnance_controlee(
        patient, actes=[acte], prescripteur=medecin_complet, date_ordonnance=DATE_ORDONNANCE,
        zone_ald="ald", mention_a_domicile=True,
    )
    assert resultat.conforme
    services_ordonnances.enregistrer_export(ordonnance, IMAGE_REDRESSEE,
                                            nom="ordonnance-redressee.png")
    acte.refresh_from_db()
    assert acte.circuit == "C" and acte.carte_vitale and acte.porte_deplacement
    return acte
