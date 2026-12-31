"""Données fictives des tests du lot 7 : aucun nom réel, patients, médecins et lieux inventés."""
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
from apps.bilans import schema as sch
from apps.bilans import services
from apps.referentiels.models import (
    ALD,
    Contact,
    ContactLieu,
    Lieu,
    ModeFacturation,
    Patient,
    TypeContact,
    TypeLieu,
)
from apps.socle.models import ParametresCabinet

DATE_ACTE = date(2026, 3, 1)
CODE_BILAN = "BILAN_OMF_ORALITE"
PDF_FICTIF = b"%PDF-1.4\n% compte rendu fictif\n%%EOF\n"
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


@pytest.fixture
def boite_envoi(donnees) -> Path:
    return donnees / "simulation" / "boite_envoi"


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


class FauxPDF:
    """Générateur de PDF simulé : écrit un faux PDF et garde le HTML reçu."""

    def __init__(self, echouer: bool = False):
        self.html: list[str] = []
        self.echouer = echouer

    def __call__(self, html: str, destination: Path) -> None:
        if self.echouer:
            raise RuntimeError("échec simulé du navigateur")
        self.html.append(html)
        Path(destination).write_bytes(PDF_FICTIF + str(len(self.html)).encode())


@pytest.fixture
def faux_pdf():
    return FauxPDF()


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="ortho-fictive-bilans",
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
    parametres.telephone = "01 00 00 00 00"
    parametres.mention_confidentialite = "Mention de confidentialité fictive du cabinet."
    parametres.signature_comptes_rendus = "Camille Orthofictive, orthophoniste (signature fictive)"
    parametres.save()
    return parametres


@pytest.fixture
def grille(db) -> GrilleTarifaire:
    call_command("charger_grille", stdout=StringIO())
    return GrilleTarifaire.objects.get(date_effet=date(2026, 2, 23))


@pytest.fixture
def lieu(db) -> Lieu:
    return Lieu.objects.create(nom_affichage="Résidence fictive des Tilleuls",
                               nom_simple="Tilleuls fictifs", type=TypeLieu.EHPAD,
                               code_postal="00000", mode_facturation=ModeFacturation.ASSURANCE_MALADIE,
                               km_aller_retour=D("30"))


@pytest.fixture
def creer_contact(db):
    compteur = iter(range(1, 1000))

    def _creer(type=TypeContact.MEDECIN, *, email=False, apicrypt=False, mssante=False,
               adresse=False, prefere="", lieu=None):
        n = next(compteur)
        valeurs = {"type": type, "nom": f"Docfictif{n}", "prenom": f"Alex{n}",
                   "canal_prefere": prefere}
        if email:
            valeurs["email"] = f"medecin{n}@exemple.invalid"
        if apicrypt:
            valeurs["adresse_apicrypt"] = f"alex{n}.docfictif@medecin.apicrypt.invalid"
        if mssante:
            valeurs["adresse_mssante"] = f"alex{n}.docfictif@mssante.invalid"
        if adresse:
            valeurs.update(adresse_numero="2", adresse_rue="rue du Cabinet fictif",
                           code_postal="00200", ville="Ville-Essai")
        contact = Contact.objects.create(**valeurs)
        if lieu is not None:
            ContactLieu.objects.create(contact=contact, lieu=lieu)
        return contact

    return _creer


@pytest.fixture
def medecin(creer_contact) -> Contact:
    return creer_contact(apicrypt=True, mssante=True, email=True, adresse=True)


@pytest.fixture
def creer_patient(db):
    compteur = iter(range(1, 1000))

    def _creer(lieu, *, medecin_traitant=None, prescripteur_habituel=None, ald=ALD.NON,
               naissance=True):
        n = next(compteur)
        return Patient.objects.create(
            nom=f"Fictif{n}", prenom=f"Prenom{n}",
            date_naissance=date(1940, 1, n % 28 + 1) if naissance else None,
            lieu_de_vie=lieu, ald=ald, medecin_traitant=medecin_traitant,
            prescripteur_habituel=prescripteur_habituel,
        )

    return _creer


@pytest.fixture
def patient(lieu, creer_patient, medecin) -> Patient:
    return creer_patient(lieu, medecin_traitant=medecin)


@pytest.fixture
def creer_acte(grille):
    """Bilan initial hors ALD, ordonnance conforme, carte Vitale lue."""

    def _creer(patient, **kwargs):
        valeurs = {
            "date": DATE_ACTE,
            "type": TypeActe.BILAN_INITIAL,
            "nomenclature": Nomenclature.objects.get(code=kwargs.pop("code", CODE_BILAN)),
            "base_prise_en_charge": BasePriseEnCharge.ORDONNANCE,
            "etat_ordonnance": EtatOrdonnance.CONFORME,
            "zone_ald_ordonnance": ZoneALDOrdonnance.HORS_ALD,
            "carte_vitale": True,
            "mention_a_domicile": True,
        }
        valeurs.update(kwargs)
        return enregistrer_acte(Acte(patient=patient, **valeurs))

    return _creer


@pytest.fixture
def acte(patient, creer_acte, medecin) -> Acte:
    return creer_acte(patient, prescripteur=medecin)


# Décision D134 : le trouble (et, pour une dysphagie, son degré) est exigé pour finaliser.
DIAGNOSTIC_COMPLET = {"nature_trouble": {"choix": "dysphagie"},
                      "severite_dysphagie": {"choix": "legere"}}


def choisir_le_trouble(bilan, utilisateur, diagnostic=None):
    for code, valeur in (diagnostic or DIAGNOSTIC_COMPLET).items():
        services.enregistrer_rubrique(bilan, code, valeur, utilisateur)
    return bilan


@pytest.fixture
def bilan(acte, utilisateur, cabinet):
    """Brouillon prêt à finaliser : en-tête complet (indications renseignées) et trouble
    choisi (dysphagie légère, décision D134)."""
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive : bilan de déglutition"
    bilan.save()
    return choisir_le_trouble(bilan, utilisateur)


@pytest.fixture
def bilan_vide(acte, utilisateur, cabinet):
    """Brouillon à l'en-tête complet, sans aucune rubrique saisie (trouble compris)."""
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive : bilan de déglutition"
    bilan.save()
    return bilan


def valeur_complete(rubrique: sch.Rubrique):
    """Valeur fictive qui renseigne tout ce que la rubrique accepte."""
    if rubrique.type == sch.TEXTE:
        return f"Texte fictif {rubrique.code}"
    codes = rubrique.codes_choix
    valeur = {"commentaire": f"Commentaire fictif {rubrique.code}"}
    if rubrique.code == sch.NATURE_TROUBLE:
        # Décision D134 : un degré n'existe que pour la dysphagie ; « tout rempli » la
        # choisit donc, avec son degré.
        valeur["choix"] = sch.DYSPHAGIE
    elif rubrique.type == sch.CHOIX_UNIQUE:
        valeur["choix"] = codes[-1]
    else:
        valeur["choix"] = list(codes[:2])
    if rubrique.etat:
        valeur["etat"] = "alteree"
    if rubrique.type == sch.CHOIX_AUTRE:
        valeur["autre"] = f"Autre fictif {rubrique.code}"
    if rubrique.precisions:
        valeur["precisions"] = {codes[0]: f"Précision fictive {rubrique.code}"}
    return valeur


@pytest.fixture
def remplir(utilisateur):
    def _remplir(bilan, valeurs: dict | None = None):
        if valeurs is None:
            valeurs = {r.code: valeur_complete(r) for r in sch.schema().rubriques_stockees}
        for code, valeur in valeurs.items():
            services.enregistrer_rubrique(bilan, code, valeur, utilisateur)
        return valeurs

    return _remplir
