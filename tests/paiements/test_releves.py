"""Import des relevés : sans doublon, tout ou rien, profil CSV des paramètres (brief §6.6)."""
from datetime import date
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command

from apps.documents.models import Document, TypeDocument
from apps.documents.stockage import ouvrir
from apps.paiements.models import LigneReleve, ParametresPaiements, ReleveBancaire, StatutLigne
from apps.paiements.releves import ReleveDejaImporte, importer_releve
from apps.socle.models import Journal
from regles.releves import ReleveIllisible

from .conftest import D, ofx

pytestmark = pytest.mark.django_db

CSV_1 = (
    "Date;Libellé;Montant\n"
    "02/03/2026;VIR SEPA FICTIF A;35,35\n"
    "03/03/2026;VIR SEPA FICTIF B;35,35\n"
    "03/03/2026;VIR SEPA FICTIF B;35,35\n"
    "04/03/2026;PRLV FICTIF;-12,00\n"
)
CSV_2 = (  # chevauche CSV_1 sur le 03/03 et le 04/03
    "Date;Libellé;Montant\n"
    "03/03/2026;VIR SEPA FICTIF B;35,35\n"
    "03/03/2026;VIR SEPA FICTIF B;35,35\n"
    "04/03/2026;PRLV FICTIF;-12,00\n"
    "05/03/2026;VIR CPAM FICTIF;53,02\n"
)


def _fichiers_documents():
    return [p for p in Path(settings.DOCUMENTS_DIR).rglob("*") if p.is_file()]


def test_import_csv_avec_le_profil_par_defaut(utilisateur):
    rapport = importer_releve(CSV_1.encode("utf-8"), nom="releve.csv", utilisateur=utilisateur)
    assert rapport.format == "csv"
    assert (rapport.lues, rapport.nouvelles, rapport.deja_connues, rapport.ignorees) == (4, 4, 0, 1)
    assert (rapport.date_debut, rapport.date_fin) == (date(2026, 3, 2), date(2026, 3, 4))
    releve = rapport.releve
    assert releve.importe_par == utilisateur
    assert releve.document.type == TypeDocument.RELEVE
    assert ouvrir(releve.document).read_bytes() == CSV_1.encode("utf-8")
    # Les deux opérations identiques du même jour sont deux lignes distinctes.
    assert LigneReleve.objects.filter(date=date(2026, 3, 3)).count() == 2
    debit = LigneReleve.objects.get(montant=D("-12.00"))
    assert debit.statut == StatutLigne.IGNOREE
    assert Journal.objects.filter(action="releve_importe", objet_id=releve.pk).exists()
    assert "FICTIF" not in rapport.en_texte()


def test_releves_qui_se_chevauchent_sans_doublon():
    importer_releve(CSV_1, nom="mars-1.csv")
    rapport = importer_releve(CSV_2, nom="mars-2.csv")
    assert (rapport.lues, rapport.nouvelles, rapport.deja_connues) == (4, 1, 3)
    assert LigneReleve.objects.count() == 5
    assert ReleveBancaire.objects.count() == 2


def test_ofx_avec_identifiants_de_la_banque_sans_doublon():
    premier = ofx([(date(2026, 3, 2), "35.35", "VIR A", "F1"), (date(2026, 3, 3), "20.00", "VIR B", "F2")])
    second = ofx([(date(2026, 3, 3), "20.00", "VIR B", "F2"), (date(2026, 3, 4), "10.00", "VIR C", "F3")])
    assert importer_releve(premier, nom="a.ofx").nouvelles == 2
    rapport = importer_releve(second, nom="b.ofx")
    assert rapport.format == "ofx"
    assert (rapport.nouvelles, rapport.deja_connues) == (1, 1)
    assert sorted(LigneReleve.objects.values_list("identifiant_banque", flat=True)) == ["F1", "F2", "F3"]


def test_reimport_du_meme_fichier_refuse():
    importer_releve(CSV_1, nom="releve.csv")
    avant = (Document.objects.count(), len(_fichiers_documents()))
    with pytest.raises(ReleveDejaImporte):
        importer_releve(CSV_1, nom="copie.csv")
    assert ReleveBancaire.objects.count() == 1
    assert (Document.objects.count(), len(_fichiers_documents())) == avant


@pytest.mark.parametrize("contenu, nom", [
    ("Date;Libellé;Montant\n02/03/2026;VIR;35,35\n31/02/2026;VIR;10,00\n", "illisible.csv"),
    ("Date;Libellé;Montant\n02/03/2026;VIR;12.50\n", "point.csv"),
    ("Date;Libellé;Montant\n", "vide.csv"),
    ("<OFX><STMTTRN><DTPOSTED>2026XX01<TRNAMT>1.00</STMTTRN></OFX>", "x.ofx"),
    ("Date;Libellé;Montant\n02/03/2026;VIR;1,234\n", "millieme.csv"),
])
def test_releve_illisible_n_ecrit_rien(contenu, nom):
    with pytest.raises(ReleveIllisible):
        importer_releve(contenu, nom=nom)
    assert not ReleveBancaire.objects.exists()
    assert not LigneReleve.objects.exists()
    assert not Document.objects.exists()
    assert _fichiers_documents() == []


def test_profil_csv_debit_credit_des_parametres():
    parametres = ParametresPaiements.charger()
    parametres.csv_separateur = ","
    parametres.csv_colonne_date = 0
    parametres.csv_format_date = "%Y-%m-%d"
    parametres.csv_colonne_libelle = "1,2"
    parametres.csv_colonne_montant = None
    parametres.csv_colonne_debit = 3
    parametres.csv_colonne_credit = 4
    parametres.csv_separateur_decimal = "."
    parametres.csv_lignes_entete = 2
    parametres.full_clean()
    parametres.save()
    contenu = (
        "Banque fictive\n"
        "date,libelle,complement,debit,credit\n"
        '2026-03-02,VIR SEPA,FICTIF A,,35.35\n'
        '2026-03-03,PRLV,FICTIF,12.00,\n'
    )
    rapport = importer_releve(contenu.encode("cp1252"), nom="export.txt")
    assert (rapport.lues, rapport.ignorees) == (2, 1)
    credit = LigneReleve.objects.get(statut=StatutLigne.A_RAPPROCHER)
    assert (credit.montant, credit.libelle) == (D("35.35"), "VIR SEPA FICTIF A")
    assert LigneReleve.objects.get(statut=StatutLigne.IGNOREE).montant == D("-12.00")


def test_profil_csv_incoherent_refuse():
    parametres = ParametresPaiements.charger()
    parametres.csv_colonne_montant = None  # ni montant, ni débit et crédit
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        parametres.full_clean()


def test_encodage_windows_1252():
    contenu = "Date;Libellé;Montant\n02/03/2026;VIR SEPA FICTIF ÉLODIE;35,35\n".encode("cp1252")
    importer_releve(contenu, nom="releve.csv")
    assert LigneReleve.objects.get().libelle == "VIR SEPA FICTIF ÉLODIE"


def test_commande_dry_run_puis_import(tmp_path):
    fichier = tmp_path / "releve.csv"
    fichier.write_text(CSV_1, encoding="utf-8")
    sortie = StringIO()
    call_command("importer_releve", str(fichier), "--dry-run", stdout=sortie)
    assert "Simulation" in sortie.getvalue() and "nouvelles              : 4" in sortie.getvalue()
    assert not ReleveBancaire.objects.exists() and not Document.objects.exists()
    call_command("importer_releve", str(fichier), "--format", "csv", stdout=StringIO())
    assert ReleveBancaire.objects.count() == 1 and LigneReleve.objects.count() == 4
    with pytest.raises(CommandError, match="déjà été importé"):
        call_command("importer_releve", str(fichier), stdout=StringIO())
    illisible = tmp_path / "illisible.csv"
    illisible.write_text("Date;Libellé;Montant\nxx;VIR;1,00\n", encoding="utf-8")
    with pytest.raises(CommandError, match="rien n'a été écrit"):
        call_command("importer_releve", str(illisible), stdout=StringIO())


def test_dry_run_compte_les_lignes_deja_connues():
    importer_releve(CSV_1, nom="mars-1.csv")
    rapport = importer_releve(CSV_2, nom="mars-2.csv", simulation=True)
    assert rapport.simulation and rapport.releve is None
    assert (rapport.nouvelles, rapport.deja_connues) == (1, 3)
    assert LigneReleve.objects.count() == 4
