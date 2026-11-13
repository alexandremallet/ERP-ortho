"""Données fictives des tests du lot 3 : aucun nom réel, lieux, patients et payeurs inventés."""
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
# IBAN d'exemple de la documentation bancaire (clé valide, aucun compte réel).
IBAN_FICTIF = "FR7630006000011234567890189"
PDF_FICTIF = b"%PDF-1.4\n% facture fictive\n%%EOF\n"
D = Decimal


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
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


class FauxPDF:
    """Générateur de PDF simulé : écrit un faux PDF et garde le HTML reçu."""

    def __init__(self, echouer_au: set[int] | None = None):
        self.html: list[str] = []
        self.appels = 0
        self.echouer_au = echouer_au or set()

    def __call__(self, html: str, destination: Path) -> None:
        self.appels += 1
        if self.appels in self.echouer_au:
            raise RuntimeError("échec simulé du navigateur")
        self.html.append(html)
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
    parametres.adresse_ligne1 = "1 rue de l'Essai"
    parametres.code_postal = "00000"
    parametres.ville = "Villefictive"
    parametres.iban = IBAN_FICTIF
    parametres.bic = "ABCDFRPPXXX"
    parametres.ordre_cheques = "Camille Orthofictive"
    parametres.pied_de_page_factures = "Pied de page fictif des factures"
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

    def _creer(*, email=True, adresse=True, type=TypeContact.AIDANT):
        n = next(compteur)
        valeurs = {"type": type, "civilite": "Mme", "nom": f"Payeuse{n}", "prenom": f"Claire{n}"}
        if email:
            valeurs["email"] = f"payeur{n}@exemple.invalid"
        if adresse:
            valeurs.update(adresse_numero="3", adresse_rue="allée des Essais",
                           code_postal="00100", ville="Ville-Test")
        return Contact.objects.create(**valeurs)

    return _creer


@pytest.fixture
def creer_patient(db, creer_contact):
    compteur = iter(range(1, 1000))

    def _creer(lieu, ald=ALD.NON, payeur="defaut", **kwargs):
        n = next(compteur)
        patient = Patient.objects.create(
            nom=f"Fictif{n}", prenom=f"Prenom{n}", date_naissance=date(1940, 1, n % 28 + 1),
            lieu_de_vie=lieu, ald=ald, **kwargs,
        )
        if payeur == "defaut":
            payeur = creer_contact()
        if payeur is not None:
            ContactPatient.objects.create(patient=patient, contact=payeur,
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
    """Crée dans le lieu, à la date donnée, un acte ALD (circuit C) « à domicile » qui
    porte le déplacement de la visite : les actes testés ensuite n'en ont pas."""

    def _ancrer(lieu, date_acte=DATE_ACTE):
        patient = creer_patient(lieu, ald=ALD.OUI)
        return creer_acte(patient, date=date_acte, mention_a_domicile=True,
                          zone_ald_ordonnance=ZoneALDOrdonnance.ALD)

    return _ancrer


@pytest.fixture
def acte_d(lieu, ancrer, creer_acte, creer_patient, cabinet):
    """Bilan 33,99 hors ALD, Vitale, ordonnance conforme, sans déplacement : circuit D."""
    ancrer(lieu)
    acte = creer_acte(creer_patient(lieu))
    assert acte.circuit == "D" and not acte.porte_deplacement
    return acte


@pytest.fixture
def acte_f(lieu, ancrer, creer_acte, creer_patient, cabinet):
    """Même bilan sans carte Vitale ni attestation, sans déplacement : circuit F."""
    ancrer(lieu)
    acte = creer_acte(creer_patient(lieu), carte_vitale=False)
    assert acte.circuit == "F" and not acte.porte_deplacement
    return acte


def acte_sans_rattachement(creer_acte, patient, **kwargs) -> Acte:
    """Acte d'un patient d'un site à plusieurs entités (EHPAD, SMR) qui n'est rattaché à
    aucune, comme ceux saisis avant la décision D12 : depuis, la saisie exige le choix ;
    l'acte est donc saisi rattaché, puis le rattachement est retiré et l'acte réenregistré
    (les factures d'établissement savent encore traiter ce cas)."""
    from apps.referentiels.models import EntiteFacturation

    patient.entite_facturation = EntiteFacturation.objects.filter(
        lieu=patient.lieu_de_vie).order_by("pk").first()
    patient.save()
    acte = creer_acte(patient, **kwargs)
    patient.entite_facturation = None
    patient.save()
    return enregistrer_acte(Acte.objects.get(pk=acte.pk))
