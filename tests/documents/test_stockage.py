"""Stockage des documents : arborescence lisible, noms Windows, aucun écrasement, empreinte."""
import logging
from pathlib import Path

import pytest

from apps.documents.models import (
    CheminHorsDocuments,
    ContenuFige,
    Document,
    SuppressionInterdite,
    TypeDocument,
)
from apps.documents.stockage import (
    LONGUEUR_FICHIER,
    DocumentAltere,
    assainir_nom_fichier,
    assainir_segment,
    ouvrir,
    ranger,
)
from apps.documents.pdf import empreinte_fichier
from apps.referentiels.models import Lieu, Patient

PDF = b"%PDF-1.4\n% document fictif\n%%EOF\n"


@pytest.fixture
def documents_dir(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    return Path(settings.DOCUMENTS_DIR)


@pytest.fixture
def lieu(db):
    return Lieu.objects.create(nom_affichage="Résidence fictive des Tilleuls",
                               nom_simple="Tilleuls fictifs", code_postal="00000")


@pytest.fixture
def patient(lieu):
    return Patient.objects.create(nom="Fictif", prenom="Alice", lieu_de_vie=lieu)


def test_arborescence_lieu_patient_type(documents_dir, patient):
    document = ranger(PDF, type=TypeDocument.FACTURE, nom="F-0001.pdf", patient=patient)
    assert document.chemin_relatif == "Tilleuls fictifs/FICTIF Alice/facture/F-0001.pdf"
    assert document.lieu == patient.lieu_de_vie  # lieu de vie pris par défaut
    assert document.chemin_absolu == (documents_dir / "Tilleuls fictifs" / "FICTIF Alice"
                                      / "facture" / "F-0001.pdf").resolve()
    assert document.chemin_absolu.read_bytes() == PDF
    assert document.taille == len(PDF)
    assert document.empreinte == empreinte_fichier(document.chemin_absolu)
    assert document.verifier_empreinte()
    # Aucun fichier temporaire ne reste.
    assert [f.name for f in document.chemin_absolu.parent.iterdir()] == ["F-0001.pdf"]


def test_lieu_sans_patient_et_cabinet(documents_dir, lieu):
    sans_nom_simple = Lieu.objects.create(nom_affichage="EHPAD fictif Les Essais", code_postal="00000")
    assert ranger(PDF, type="facture", nom="m.pdf", lieu=lieu).chemin_relatif == \
        "Tilleuls fictifs/facture/m.pdf"
    assert ranger(PDF, type="facture", nom="m.pdf", lieu=sans_nom_simple).chemin_relatif == \
        "EHPAD fictif Les Essais/facture/m.pdf"
    assert ranger(b"date;montant\n", type="releve", nom="releve.csv").chemin_relatif == \
        "_cabinet/releve/releve.csv"


def test_copie_depuis_un_fichier(documents_dir, tmp_path, patient):
    source = tmp_path / "photo.jpg"
    source.write_bytes(b"\xff\xd8\xff fausse image")
    document = ranger(source, type="ordonnance", nom=source.name, patient=patient)
    assert document.chemin_absolu.read_bytes() == source.read_bytes()
    assert source.exists()  # copie, pas déplacement


def test_type_inconnu_refuse(documents_dir):
    with pytest.raises(ValueError):
        ranger(PDF, type="secret", nom="x.pdf")


@pytest.mark.parametrize("nom, attendu", [
    ('fac<tu>re:"1"/2\\3|4?5*.pdf', "3_4_5_.pdf"),  # le chemin est réduit au nom final
    ("a<b>c:d|e?f*g.pdf", "a_b_c_d_e_f_g.pdf"),
    ("CON", "_CON"),
    ("con.txt", "_con.txt"),
    ("Lpt1.tar.gz", "_Lpt1.tar.gz"),
    ("rapport. ", "rapport"),
    ("rapport.pdf. . ", "rapport.pdf"),
    ("..", "document"),
    ("", "document"),
    ("tab\tet\nretour.pdf", "tab_et_retour.pdf"),
    ("deux   espaces.pdf", "deux espaces.pdf"),
])
def test_noms_de_fichier_assainis(nom, attendu):
    assert assainir_nom_fichier(nom) == attendu


def test_nom_tres_long_tronque_en_gardant_l_extension():
    nom = assainir_nom_fichier("x" * 300 + ".pdf")
    assert len(nom) == LONGUEUR_FICHIER and nom.endswith(".pdf")


@pytest.mark.parametrize("texte, attendu", [
    ("NUL", "_NUL"), ("Résidence. ", "Résidence"), ("A/B", "A_B"), ("...", "sans_nom"),
    ("COM1", "_COM1"),
])
def test_segments_assainis(texte, attendu):
    assert assainir_segment(texte) == attendu


def test_dossiers_assainis(documents_dir, db):
    lieu = Lieu.objects.create(nom_affichage="x", nom_simple='CON', code_postal="00000")
    patient = Patient.objects.create(nom="Fic:tif.", prenom="Bob ...", lieu_de_vie=lieu)
    document = ranger(PDF, type="crbo", nom="crbo.pdf", patient=patient)
    assert document.chemin_relatif == "_CON/FIC_TIF. Bob/crbo/crbo.pdf"
    assert document.chemin_absolu.is_file()


def test_jamais_d_ecrasement(documents_dir, patient):
    premier = ranger(PDF, type="facture", nom="F.pdf", patient=patient)
    second = ranger(b"%PDF-autre", type="facture", nom="F.pdf", patient=patient)
    troisieme = ranger(b"%PDF-encore", type="facture", nom="f.PDF", patient=patient)
    assert premier.nom_fichier == "F.pdf"
    assert second.nom_fichier == "F-2.pdf"
    assert troisieme.nom_fichier == "f-3.pdf"  # casse ignorée, comme sous Windows
    assert premier.chemin_absolu.read_bytes() == PDF
    assert premier.verifier_empreinte() and second.verifier_empreinte()


def test_fichier_present_hors_base_non_ecrase(documents_dir, patient):
    dossier = documents_dir / "Tilleuls fictifs" / "FICTIF Alice" / "facture"
    dossier.mkdir(parents=True)
    (dossier / "F.pdf").write_bytes(b"deja la")
    document = ranger(PDF, type="facture", nom="F.pdf", patient=patient)
    assert document.nom_fichier == "F-2.pdf"
    assert (dossier / "F.pdf").read_bytes() == b"deja la"


def test_ouvrir_verifie_l_empreinte(documents_dir, patient):
    document = ranger(PDF, type="facture", nom="F.pdf", patient=patient)
    assert ouvrir(document) == document.chemin_absolu
    document.chemin_absolu.write_bytes(PDF + b"modifie")
    assert not document.verifier_empreinte()
    with pytest.raises(DocumentAltere):
        ouvrir(document)
    document.chemin_absolu.unlink()
    with pytest.raises(DocumentAltere):
        ouvrir(document)


@pytest.mark.parametrize("chemin", ["../hors.pdf", "a/../../hors.pdf", "/abs/hors.pdf",
                                    "C:/Windows/hors.pdf", "..\\hors.pdf", ""])
def test_sortie_du_dossier_refusee(documents_dir, db, chemin, tmp_path):
    (tmp_path / "donnees").mkdir(exist_ok=True)
    (tmp_path / "donnees" / "hors.pdf").write_bytes(PDF)
    document = Document(type="autre", nom_fichier="hors.pdf", chemin_relatif=chemin,
                        empreinte="0" * 64, taille=1)
    with pytest.raises(CheminHorsDocuments):
        document.chemin_absolu
    assert not document.verifier_empreinte()
    with pytest.raises(DocumentAltere):
        ouvrir(document)


def test_nom_avec_remontee_reste_dans_le_dossier(documents_dir, patient):
    document = ranger(PDF, type="autre", nom="..\\..\\..\\evade.pdf", patient=patient)
    assert document.chemin_absolu.is_relative_to(documents_dir.resolve())
    assert document.nom_fichier == "evade.pdf"


def test_suppression_refusee(documents_dir, patient):
    document = ranger(PDF, type="facture", nom="F.pdf", patient=patient)
    with pytest.raises(SuppressionInterdite):
        document.delete()
    with pytest.raises(SuppressionInterdite):
        Document.objects.all().delete()
    assert Document.objects.count() == 1 and document.chemin_absolu.exists()


def test_fichier_fige_mais_rattachement_modifiable(documents_dir, lieu, patient):
    document = ranger(PDF, type="facture", nom="F.pdf", lieu=lieu)
    document.empreinte = "0" * 64
    with pytest.raises(ContenuFige):
        document.save()
    document.refresh_from_db()
    document.patient = patient
    document.save()


def test_str_et_journal_sans_nom_de_patient(documents_dir, patient, caplog):
    with caplog.at_level(logging.DEBUG):
        document = ranger(PDF, type="facture", nom="FICTIF-Alice.pdf", patient=patient)
    assert "Fictif" not in str(document) and "FICTIF" not in str(document)
    assert caplog.records
    assert "fictif" not in caplog.text.lower() and "Tilleuls" not in caplog.text
