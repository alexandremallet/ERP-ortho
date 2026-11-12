"""Données fictives des tests du lot 5 : aucun nom réel ; lieux, patients et médecins
inventés, adresses en « .invalid »."""
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    GrilleTarifaire,
    Nomenclature,
    TypeActe,
)
from apps.actes.services import enregistrer_acte
from apps.ordonnances import services
from apps.referentiels.models import ALD, Contact, Lieu, ModeFacturation, Patient, TypeContact, TypeLieu
from apps.socle.models import ParametresCabinet

DATE_ACTE = date(2026, 3, 2)
CODE_BILAN = "BILAN_OMF_ORALITE"
IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive "


class Horloge:
    """Horloge simulée : remplace apps.socle.horloge.maintenant."""

    def __init__(self, instant: datetime):
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant

    def avancer(self, **duree) -> None:
        self.instant += timedelta(**duree)


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)
    return Path(settings.DATA_DIR)


@pytest.fixture(autouse=True)
def cabinet(db):
    parametres = ParametresCabinet.charger()
    parametres.nom = "Orthofictive"
    parametres.prenom = "Camille"
    parametres.save()
    return parametres


@pytest.fixture
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


@pytest.fixture
def grille(db) -> GrilleTarifaire:
    call_command("charger_grille", stdout=StringIO())
    return GrilleTarifaire.objects.get(date_effet=date(2026, 2, 23))


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="ortho-fictive",
                                                 password="mot-de-passe-fictif")


@pytest.fixture
def creer_lieu(db):
    compteur = iter(range(1, 1000))

    def _creer(km=Decimal("30"), type=TypeLieu.EHPAD, **kwargs):
        n = next(compteur)
        return Lieu.objects.create(
            nom_affichage=f"Résidence fictive n°{n}", nom_simple=f"Fictive {n}",
            type=type, code_postal="00000", mode_facturation=ModeFacturation.ASSURANCE_MALADIE,
            km_aller_retour=km, **kwargs,
        )

    return _creer


@pytest.fixture
def lieu(creer_lieu) -> Lieu:
    return creer_lieu()


@pytest.fixture
def creer_medecin(db):
    compteur = iter(range(1, 1000))

    def _creer(*, email="", apicrypt="", adeli="", canal_prefere="", **kwargs):
        n = next(compteur)
        return Contact.objects.create(
            type=TypeContact.MEDECIN, nom=f"Docteurfictif{n}", prenom="Dominique",
            email=email, adresse_apicrypt=apicrypt, adeli=adeli, canal_prefere=canal_prefere,
            telephone_secretariat="01 00 00 00 00", **kwargs,
        )

    return _creer


@pytest.fixture
def medecin(creer_medecin) -> Contact:
    return creer_medecin(email="dr.fictif@exemple.invalid", adeli="123456789")


@pytest.fixture
def creer_patient(db):
    compteur = iter(range(1, 1000))

    def _creer(lieu, *, ald=ALD.NON, medecin=None):
        n = next(compteur)
        return Patient.objects.create(
            nom=f"Patientfictif{n}", prenom=f"Prenom{n}", date_naissance=date(1940, 1, n % 28 + 1),
            lieu_de_vie=lieu, ald=ald, medecin_traitant=medecin,
        )

    return _creer


@pytest.fixture
def creer_acte(grille):
    """Bilan initial sur ordonnance, carte Vitale lue, ordonnance pas encore contrôlée :
    circuit E « ordonnance absente » tant que le contrôle n'est pas fait."""

    def _creer(patient, **kwargs):
        valeurs = {
            "date": DATE_ACTE,
            "type": TypeActe.BILAN_INITIAL,
            "nomenclature": Nomenclature.objects.get(code=kwargs.pop("code", CODE_BILAN)),
            "base_prise_en_charge": BasePriseEnCharge.ORDONNANCE,
            "etat_ordonnance": EtatOrdonnance.ABSENTE,
            "carte_vitale": True,
        }
        valeurs.update(kwargs)
        return enregistrer_acte(Acte(patient=patient, **valeurs))

    return _creer


CASES_CONFORMES = {
    "signature_presente": True,
    "prescripteur_identifie": True,
    "patient_identifie": True,
    "libelle_conforme": True,
    "zone_ald": "hors_ald",
    "mention_a_domicile": True,
}


def renseigner(ordonnance, **cases):
    """Coche les cases du contrôle (valeurs conformes par défaut)."""
    valeurs = {**CASES_CONFORMES, **cases}
    for nom, valeur in valeurs.items():
        setattr(ordonnance, nom, valeur)
    ordonnance.save()
    return ordonnance


@pytest.fixture
def importer():
    def _importer(patient, *, actes=(), prescripteur=None, date_ordonnance=date(2026, 2, 20),
                  contenu=IMAGE, nom="ordonnance.png", **kwargs):
        return services.importer_ordonnance(
            contenu, nom=nom, patient=patient, prescripteur=prescripteur, actes=actes,
            date_ordonnance=date_ordonnance, **kwargs,
        )

    return _importer


@pytest.fixture
def ordonnance_controlee(importer):
    """Importe, coche les cases et contrôle ; rend (ordonnance, résultat)."""

    def _faire(patient, *, actes=(), prescripteur=None, date_ordonnance=date(2026, 2, 20),
               utilisateur=None, **cases):
        ordonnance = importer(patient, actes=actes, prescripteur=prescripteur,
                              date_ordonnance=date_ordonnance)
        renseigner(ordonnance, **cases)
        resultat = services.controler(ordonnance, utilisateur)
        ordonnance.refresh_from_db()
        return ordonnance, resultat

    return _faire
