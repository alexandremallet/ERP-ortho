"""Données fictives des tests du lot 2 : aucun nom réel, lieux et patients inventés."""
from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command

from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    GrilleTarifaire,
    Nomenclature,
    TypeActe,
    ZoneALDOrdonnance,
)
from apps.actes.services import enregistrer_acte
from apps.referentiels.models import ALD, Lieu, ModeFacturation, Patient, TypeLieu

DATE_ACTE = date(2026, 3, 1)
CODE_BILAN = "BILAN_OMF_ORALITE"


def charger_grille_json(*args) -> str:
    sortie = StringIO()
    call_command("charger_grille", *args, stdout=sortie)
    return sortie.getvalue()


@pytest.fixture
def grille(db) -> GrilleTarifaire:
    charger_grille_json()
    return GrilleTarifaire.objects.get(date_effet=date(2026, 2, 23))


@pytest.fixture
def creer_lieu(db):
    compteur = iter(range(1, 1000))

    def _creer(mode=ModeFacturation.ASSURANCE_MALADIE, km=Decimal("30"), **kwargs):
        n = next(compteur)
        return Lieu.objects.create(
            nom_affichage=f"Résidence fictive n°{n}",
            nom_simple=f"Fictive {n}",
            type=TypeLieu.EHPAD,
            code_postal="00000",
            mode_facturation=mode,
            km_aller_retour=km,
            **kwargs,
        )

    return _creer


@pytest.fixture
def lieu(creer_lieu) -> Lieu:
    return creer_lieu()


@pytest.fixture
def creer_patient(db):
    compteur = iter(range(1, 1000))

    def _creer(lieu, ald=ALD.NON):
        n = next(compteur)
        return Patient.objects.create(
            nom=f"Fictif{n}",
            prenom=f"Prenom{n}",
            date_naissance=date(1940, 1, n % 28 + 1),
            lieu_de_vie=lieu,
            ald=ald,
        )

    return _creer


@pytest.fixture
def creer_acte(grille):
    """Bilan initial hors ALD, ordonnance conforme, carte Vitale lue : circuit D par défaut."""

    def _creer(patient, **kwargs):
        valeurs = {
            "date": DATE_ACTE,
            "type": TypeActe.BILAN_INITIAL,
            "nomenclature": Nomenclature.objects.get(code=kwargs.pop("code", CODE_BILAN)),
            "base_prise_en_charge": BasePriseEnCharge.ORDONNANCE,
            "etat_ordonnance": EtatOrdonnance.CONFORME,
            "zone_ald_ordonnance": ZoneALDOrdonnance.HORS_ALD,
            "carte_vitale": True,
        }
        valeurs.update(kwargs)
        return enregistrer_acte(Acte(patient=patient, **valeurs))

    return _creer
