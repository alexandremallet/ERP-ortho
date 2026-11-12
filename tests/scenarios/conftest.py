"""Fixtures des scénarios de bout en bout (brief §11 « Tests », §12) : données
entièrement fictives, horloge simulée, faux générateur de PDF, envois simulés, aucun
réseau, aucun trousseau Windows."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone as tz
from pathlib import Path

import keyring
import pytest
from django.contrib.auth.models import Group
from keyring.backends.fail import Keyring as TrousseauRefus

PDF_FICTIF = b"%PDF-1.4\n% document fictif de scenario\n%%EOF\n"
MOT_DE_PASSE = "Fictif-mot-de-passe-2026"


class Horloge:
    """Horloge simulée : remplace ``apps.socle.horloge.maintenant``."""

    def __init__(self, instant: datetime):
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant

    def avancer(self, **duree) -> None:
        self.instant += timedelta(**duree)

    def le(self, jour: date, heure: int = 9) -> None:
        """Place l'horloge au jour donné, à ``heure`` h UTC (même jour à Paris)."""
        self.instant = datetime.combine(jour, time(heure, 0), tzinfo=tz.utc)

    @property
    def jour(self) -> date:
        return self.instant.date()


class FauxPDF:
    """Générateur de PDF simulé : écrit un faux PDF et garde le HTML reçu."""

    def __init__(self):
        self.html: list[str] = []

    def __call__(self, html: str, destination: Path) -> None:
        self.html.append(html)
        Path(destination).write_bytes(PDF_FICTIF + str(len(self.html)).encode())


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    """Dossier de données du test : jamais le dossier réel."""
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)
    return Path(settings.DATA_DIR)


@pytest.fixture(autouse=True)
def trousseau_interdit():
    """Le gestionnaire d'identifiants de Windows n'est jamais touché."""
    precedent = keyring.get_keyring()
    keyring.set_keyring(TrousseauRefus())
    yield
    keyring.set_keyring(precedent)


@pytest.fixture(autouse=True)
def aucun_explorateur(monkeypatch):
    """Jamais d'Explorateur Windows lancé par la fiche Soins 2000."""
    appels = []
    monkeypatch.setattr("apps.soins2000.services._lanceur_systeme",
                        lambda arguments: appels.append(list(arguments)))
    return appels


@pytest.fixture
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


@pytest.fixture
def faux_pdf():
    return FauxPDF()


@pytest.fixture
def utilisateur(db, django_user_model):
    compte = django_user_model.objects.create_user(username="ortho-fictive-scenario",
                                                   password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Orthophoniste"))
    return compte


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
