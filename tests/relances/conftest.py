"""Données fictives des tests des relances (lot 4) : aucun nom réel.

Reprend la forme des fixtures de ``tests/paiements/conftest.py`` (copiées ici pour que
les tests des relances ne dépendent pas d'un dossier tenu par un autre lot).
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
    NoteSeance,
    TypeActe,
    ZoneALDOrdonnance,
)
from apps.actes.services import enregistrer_acte
from apps.facturation import services as facturation
from apps.facturation.models import Creance, Debiteur, Facture
from apps.paiements import rapprochement
from apps.paiements.models import LigneReleve
from apps.paiements.releves import importer_releve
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
from apps.relances import services
from apps.socle.models import ParametresCabinet

DATE_ACTE = date(2026, 3, 1)
J0 = datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc)  # lundi
CODE_BILAN = "BILAN_OMF_ORALITE"
IBAN_FICTIF = "FR7630006000011234567890189"  # exemple de documentation, aucun compte réel
PDF_FICTIF = b"%PDF-1.4\n% document fictif\n%%EOF\n"
NOTE_CLINIQUE = "NOTE-CLINIQUE-FICTIVE fausses routes aux liquides"
D = Decimal


class Horloge:
    def __init__(self, instant: datetime):
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant

    def avancer(self, **duree) -> None:
        self.instant += timedelta(**duree)

    def jour(self, n: int) -> None:
        """Place l'horloge à J+n (9 h UTC), J0 étant l'envoi de la facture."""
        self.instant = J0 + timedelta(days=n)


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)
    return Path(settings.DATA_DIR)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    h = Horloge(J0)
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


class FauxPDF:
    """Générateur de PDF injecté : garde le HTML rendu pour les contrôles de contenu."""

    def __init__(self):
        self.appels = 0
        self.htmls: list[str] = []

    def __call__(self, html: str, destination: Path) -> None:
        self.appels += 1
        self.htmls.append(html)
        Path(destination).write_bytes(PDF_FICTIF + str(self.appels).encode())


@pytest.fixture
def faux_pdf():
    """Générateur des factures et avoirs."""
    return FauxPDF()


@pytest.fixture
def pdf_relances():
    """Générateur des courriers de relance et des mises en demeure (contrôlé à part)."""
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
    parametres.adresse_ligne1 = "1 rue de l'Exemple"
    parametres.code_postal = "00000"
    parametres.ville = "Ville-Fictive"
    parametres.telephone = "01 00 00 00 00"
    parametres.email = "cabinet@exemple.invalid"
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
def lieu(db) -> Lieu:
    return Lieu.objects.create(
        nom_affichage="Résidence fictive", nom_simple="Fictive", type=TypeLieu.EHPAD,
        code_postal="00000", mode_facturation=ModeFacturation.ASSURANCE_MALADIE,
        km_aller_retour=D("30"),
    )


@pytest.fixture
def creer_contact(db):
    compteur = iter(range(1, 1000))

    def _creer(*, email=True, adresse=True, portable=False, type=TypeContact.AIDANT):
        n = next(compteur)
        valeurs = {"type": type, "civilite": "Mme", "nom": f"Payeuse{n}", "prenom": f"Claire{n}"}
        if email:
            valeurs["email"] = f"payeur{n}@exemple.invalid"
        if adresse:
            valeurs.update(adresse_numero="3", adresse_rue="allée des Essais",
                           code_postal="00100", ville="Ville-Test")
        if portable:
            valeurs["telephone_portable"] = f"06 00 00 00 {n:02d}"
        return Contact.objects.create(**valeurs)

    return _creer


@pytest.fixture
def creer_patient(db, creer_contact, lieu):
    compteur = iter(range(1, 1000))

    def _creer(ald=ALD.NON, payeur=None, **kwargs):
        n = next(compteur)
        patient = Patient.objects.create(
            nom=f"Fictif{n}", prenom=f"Prenom{n}", date_naissance=date(1940, 1, n % 28 + 1),
            lieu_de_vie=lieu, ald=ald, **kwargs,
        )
        ContactPatient.objects.create(patient=patient, contact=payeur or creer_contact(),
                                      role=RoleContact.PAYEUR, payeur_par_defaut=True)
        return patient

    return _creer


@pytest.fixture
def creer_acte(grille):
    """Bilan initial hors ALD, ordonnance conforme, carte Vitale lue : circuit D."""

    def _creer(patient, **kwargs):
        valeurs = {
            "date": DATE_ACTE,
            "type": TypeActe.BILAN_INITIAL,
            "nomenclature": Nomenclature.objects.get(code=CODE_BILAN),
            "base_prise_en_charge": BasePriseEnCharge.ORDONNANCE,
            "etat_ordonnance": EtatOrdonnance.CONFORME,
            "zone_ald_ordonnance": ZoneALDOrdonnance.HORS_ALD,
            "carte_vitale": True,
        }
        valeurs.update(kwargs)
        return enregistrer_acte(Acte(patient=patient, **valeurs))

    return _creer


@pytest.fixture
def ancre(lieu, creer_acte, creer_patient, cabinet):
    """Acte ALD (circuit C) « à domicile » qui porte le déplacement de la visite."""
    patient = creer_patient(ald=ALD.OUI)
    return creer_acte(patient, mention_a_domicile=True, zone_ald_ordonnance=ZoneALDOrdonnance.ALD)


@pytest.fixture
def emettre_et_envoyer(utilisateur, faux_pdf, horloge):
    """Émet la facture du payeur d'un acte et l'envoie à J0 (e-mail simulé)."""

    def _faire(acte) -> Facture:
        (brouillon,) = facturation.preparer_brouillons(patient=acte.patient)
        facture = facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
        envoi = facturation.preparer_envoi(facture)
        facture = facturation.envoyer(facture, envoi, utilisateur)
        assert facture.statut == "envoyee"
        return Facture.objects.get(pk=facture.pk)

    return _faire


@pytest.fixture
def facture(ancre, creer_acte, creer_patient, emettre_et_envoyer):
    """Facture du ticket modérateur (35,35 €) envoyée à J0, avec une note de séance."""
    acte = creer_acte(creer_patient())
    assert acte.circuit == "D" and not acte.porte_deplacement
    NoteSeance.objects.create(acte=acte, texte=NOTE_CLINIQUE)
    facture = emettre_et_envoyer(acte)
    assert facture.total == D("35.35")
    return facture


def creance_payeur(facture) -> Creance:
    return Creance.objects.get(facture=facture, debiteur=Debiteur.PAYEUR)


def ofx(transactions) -> str:
    """OFX 1.x (SGML) fictif : ``transactions`` = [(date, montant texte, libellé, fitid)]."""
    blocs = "".join(
        "<STMTTRN>\n<TRNTYPE>CREDIT\n"
        f"<DTPOSTED>{jour:%Y%m%d}\n<TRNAMT>{montant}\n<FITID>{fitid}\n"
        f"<NAME>{libelle}\n</STMTTRN>\n"
        for jour, montant, libelle, fitid in transactions
    )
    return (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n"
        "<OFX>\n<BANKMSGSRSV1>\n<STMTTRNRS>\n<STMTRS>\n<BANKTRANLIST>\n"
        f"{blocs}</BANKTRANLIST>\n</STMTRS>\n</STMTTRNRS>\n</BANKMSGSRSV1>\n</OFX>\n"
    )


@pytest.fixture
def payer(utilisateur, horloge):
    """Importe un relevé fictif portant un virement du patient et le rapproche.

    Montant égal au solde : proposition directe validée ; sinon rapprochement manuel
    (paiement partiel).
    """
    compteur = iter(range(1, 1000))

    def _payer(facture, montant: Decimal) -> LigneReleve:
        n = next(compteur)
        patient = facture.patient
        jour = horloge.instant.date()
        importer_releve(ofx([(jour, f"{montant:.2f}",
                              f"VIR SEPA {patient.nom.upper()} {patient.prenom.upper()}",
                              f"PAY{n}")]), nom=f"releve-{n}.ofx", utilisateur=utilisateur)
        ligne = LigneReleve.objects.get(identifiant_banque=f"PAY{n}")
        propositions = rapprochement.propositions(ligne)
        if propositions and propositions[0].type == "directe" and propositions[0].total == montant:
            rapprochement.valider(ligne, propositions[0], utilisateur)
        else:
            rapprochement.rapprocher_manuellement(ligne, [(creance_payeur(facture), montant)],
                                                  utilisateur)
        return ligne

    return _payer


def releve_neutre(utilisateur, horloge, fitid: str):
    """Relevé de la semaine sans rapport avec les factures : débloque la règle 1."""
    jour = horloge.instant.date()
    return importer_releve(ofx([(jour, "1.23", "VIR SANS RAPPORT", fitid)]),
                           nom=f"releve-{fitid}.ofx", utilisateur=utilisateur)


@pytest.fixture
def traiter_jour(utilisateur, pdf_relances):
    """Traite les relances dues du jour pour ``facture`` comme le ferait la revue :
    prépare puis valide chaque étape due, destinataires cochés par défaut. Rend les
    codes traités ce jour-là."""

    def _traiter(facture, *, valider=True) -> list[str]:
        faits = []
        for due in services.relances_dues():
            if due.facture.pk != facture.pk:
                continue
            if due.mise_en_demeure:
                relance = services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
                if valider:
                    services.valider_mise_en_demeure(relance, utilisateur, confirmation=True)
            else:
                relance = services.preparer_relance(facture, due.etape.code,
                                                    due.destinataires_coches,
                                                    utilisateur=utilisateur,
                                                    generer_pdf=pdf_relances)
                if valider:
                    services.valider_lot([relance], utilisateur)
            faits.append(due.code)
        for decision in services.decisions_dues():
            if decision.facture.pk == facture.pk and decision.motif == "fin_procedure":
                services.ouvrir_taches_decision(utilisateur=utilisateur)
                faits.append("fin_amiable")
        return faits

    return _traiter


@pytest.fixture
def avancer_jusqua(horloge, traiter_jour):
    """Fait avancer l'horloge jour après jour en traitant chaque étape due, et s'arrête le
    jour où l'étape ``code`` est due (sans la traiter). Rend le numéro du jour."""

    def _avancer(facture, code: str, *, depuis: int = 0, jusqua: int = 120) -> int:
        for n in range(depuis, jusqua + 1):
            horloge.jour(n)
            dues = [d.code for d in services.relances_dues() if d.facture.pk == facture.pk]
            dues += [d.motif for d in services.decisions_dues() if d.facture.pk == facture.pk]
            if code in dues:
                return n
            traiter_jour(facture)
        raise AssertionError(f"étape {code} jamais due")

    return _avancer
