"""Données fictives des tests du lot 4 (paiements) : aucun nom réel.

Reprend la forme des fixtures de ``tests/facturation/conftest.py`` (copiées ici pour que
les tests des paiements ne dépendent pas d'un dossier tenu par un autre lot).
"""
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
    ZoneALDOrdonnance,
)
from apps.actes.services import enregistrer_acte
from apps.facturation.models import Creance, Debiteur, Facture
from apps.facturation.services import emettre, preparer_brouillons
from apps.referentiels.models import (
    ALD,
    Contact,
    ContactPatient,
    Lieu,
    ModeFacturation,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.socle.models import ParametresCabinet

DATE_ACTE = date(2026, 3, 1)
CODE_BILAN = "BILAN_OMF_ORALITE"
IBAN_FICTIF = "FR7630006000011234567890189"  # exemple de documentation, aucun compte réel
PDF_FICTIF = b"%PDF-1.4\n% facture fictive\n%%EOF\n"
D = Decimal


class Horloge:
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
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


class FauxPDF:
    def __init__(self):
        self.appels = 0

    def __call__(self, html: str, destination: Path) -> None:
        self.appels += 1
        Path(destination).write_bytes(PDF_FICTIF + str(self.appels).encode())


@pytest.fixture
def faux_pdf():
    return FauxPDF()


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="gestionnaire-fictif",
                                                 password="mot-de-passe-fictif")


@pytest.fixture
def cabinet(db):
    parametres = ParametresCabinet.charger()
    parametres.civilite = "Mme"
    parametres.prenom = "Camille"
    parametres.nom = "Orthofictive"
    parametres.iban = IBAN_FICTIF
    parametres.bic = "ABCDFRPPXXX"
    parametres.ordre_cheques = "Camille Orthofictive"
    parametres.save()
    return parametres


@pytest.fixture
def grille(db) -> GrilleTarifaire:
    call_command("charger_grille", stdout=StringIO())
    return GrilleTarifaire.objects.get(date_effet=date(2026, 2, 23))


@pytest.fixture
def creer_lieu(db):
    compteur = iter(range(1, 1000))

    def _creer(mode=ModeFacturation.ASSURANCE_MALADIE, km=D("30")):
        n = next(compteur)
        return Lieu.objects.create(
            nom_affichage=f"Résidence fictive n°{n}", nom_simple=f"Fictive {n}",
            type=TypeLieu.EHPAD, code_postal="00000", mode_facturation=mode, km_aller_retour=km,
        )

    return _creer


@pytest.fixture
def lieu(creer_lieu) -> Lieu:
    return creer_lieu()


@pytest.fixture
def creer_contact(db):
    compteur = iter(range(1, 1000))

    def _creer():
        n = next(compteur)
        return Contact.objects.create(
            type=TypeContact.AIDANT, civilite="Mme", nom=f"Payeuse{n}", prenom=f"Claire{n}",
            email=f"payeur{n}@exemple.invalid", adresse_numero="3",
            adresse_rue="allée des Essais", code_postal="00100", ville="Ville-Test",
        )

    return _creer


@pytest.fixture
def creer_patient(db, creer_contact):
    compteur = iter(range(1, 1000))

    def _creer(lieu, ald=ALD.NON):
        n = next(compteur)
        patient = Patient.objects.create(
            nom=f"Fictif{n}", prenom=f"Prenom{n}", date_naissance=date(1940, 1, n % 28 + 1),
            lieu_de_vie=lieu, ald=ald,
        )
        ContactPatient.objects.create(patient=patient, contact=creer_contact(),
                                      role=RoleContact.PAYEUR, payeur_par_defaut=True)
        return patient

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


@pytest.fixture
def ancrer(creer_acte, creer_patient):
    """Acte ALD (circuit C) « à domicile » qui porte le déplacement de la visite."""

    def _ancrer(lieu, date_acte=DATE_ACTE):
        patient = creer_patient(lieu, ald=ALD.OUI)
        return creer_acte(patient, date=date_acte, mention_a_domicile=True,
                          zone_ald_ordonnance=ZoneALDOrdonnance.ALD)

    return _ancrer


@pytest.fixture
def facturer(utilisateur, faux_pdf):
    """Émet la facture du payeur d'un acte et la rend."""

    def _facturer(acte) -> Facture:
        (brouillon,) = preparer_brouillons(patient=acte.patient)
        return emettre(brouillon, utilisateur, generer_pdf=faux_pdf)

    return _facturer


def creance_de(acte, debiteur) -> Creance:
    return Creance.objects.get(acte=acte, debiteur=debiteur)


def creance_payeur(acte) -> Creance:
    return creance_de(acte, Debiteur.PAYEUR)


def creance_cpam(acte) -> Creance:
    return creance_de(acte, Debiteur.CPAM)


@pytest.fixture
def actes_d(lieu, ancrer, creer_acte, creer_patient, cabinet):
    """Un acte ALD ancre (créance CPAM) et trois bilans hors ALD avec Vitale (circuit D)."""
    ancre = ancrer(lieu)
    actes = [creer_acte(creer_patient(lieu)) for _ in range(3)]
    assert all(a.circuit == "D" and not a.porte_deplacement for a in actes)
    return ancre, actes


@pytest.fixture
def acte_d(actes_d):
    return actes_d[1][0]


def ofx(transactions) -> str:
    """OFX 1.x (SGML) fictif : ``transactions`` = [(date, montant texte, libellé, fitid)]."""
    blocs = "".join(
        "<STMTTRN>\n<TRNTYPE>CREDIT\n"
        f"<DTPOSTED>{jour:%Y%m%d}\n<TRNAMT>{montant}\n"
        + (f"<FITID>{fitid}\n" if fitid else "")
        + f"<NAME>{libelle}\n</STMTTRN>\n"
        for jour, montant, libelle, fitid in transactions
    )
    return (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n"
        "<OFX>\n<BANKMSGSRSV1>\n<STMTTRNRS>\n<STMTRS>\n<BANKTRANLIST>\n"
        f"{blocs}</BANKTRANLIST>\n</STMTRS>\n</STMTTRNRS>\n</BANKMSGSRSV1>\n</OFX>\n"
    )


def montant_ofx(montant: Decimal) -> str:
    return f"{montant:.2f}"
