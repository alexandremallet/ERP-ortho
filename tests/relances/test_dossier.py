"""Export du dossier de recouvrement (brief §6.7 « Fin de procédure ») : facture, relances,
preuves d'envoi, avis de réception, chronologie ; tracé au journal."""
import csv
import io
import zipfile

import pytest

from apps.relances import services
from apps.relances.dossier import exporter_dossier
from apps.relances.models import SuiviRecouvrement
from apps.socle.models import Journal

from .conftest import NOTE_CLINIQUE

pytestmark = pytest.mark.django_db


@pytest.fixture
def dossier_complet(facture, avancer_jusqua, traiter_jour, utilisateur):
    # Décision D43 : plus de fin de procédure d'office ; après la mise en demeure, les
    # rappels continuent jusqu'à ce que l'utilisatrice décide (ici : action en justice).
    n = avancer_jusqua(facture, "rappel")
    traiter_jour(facture)  # premier rappel, par e-mail
    med = facture.relances.get(etape="mise_en_demeure")
    services.enregistrer_avis_reception(med, b"%PDF-1.4 avis fictif", "Avis de reception.pdf",
                                        utilisateur)
    services.decider(facture, "action_en_justice", "", utilisateur)
    assert n == 105  # 30 jours après la mise en demeure du 16/05 : lundi 15/06
    return facture


def test_export_du_dossier_complet(dossier_complet, tmp_path, utilisateur):
    facture = dossier_complet
    chemin = exporter_dossier(facture, tmp_path / "exports", utilisateur)
    assert chemin.name == f"Dossier recouvrement {facture.numero}.zip"
    with zipfile.ZipFile(chemin) as archive:
        noms = archive.namelist()
        assert f"facture/{facture.document.nom_fichier}" in noms
        assert any(n.startswith("relances/01-relance_1-") and n.endswith("-email.txt") for n in noms)
        assert any(n.startswith("relances/02-relance_2-") for n in noms)
        assert any(n.startswith("relances/03-relance_3-") and n.endswith("-courrier_simple.pdf")
                   for n in noms)
        assert any(n.startswith("relances/04-mise_en_demeure-lettre") for n in noms)
        assert any(n.startswith("relances/05-rappel-") and n.endswith("-email.txt") for n in noms)
        assert "avis_reception/Avis de reception.pdf" in noms
        assert "preuves.csv" in noms and "chronologie.txt" in noms
        contenus = {n: archive.read(n) for n in noms}

    for nom, contenu in contenus.items():
        assert NOTE_CLINIQUE.encode("utf-8") not in contenu, nom
    texte_r1 = next(c for n, c in contenus.items() if n.startswith("relances/01-")).decode("utf-8")
    assert facture.reference_paiement in texte_r1

    preuves = list(csv.DictReader(io.StringIO(contenus["preuves.csv"].decode("utf-8-sig")),
                                  delimiter=";"))
    assert {p["etape"] for p in preuves} >= {"envoi de la facture", "Relance 1", "Relance 2",
                                            "Relance 3", "Mise en demeure", "Rappel"}
    recommande = next(p for p in preuves if p["canal"] == "recommande_ar")
    assert recommande["statut"] == "envoye" and recommande["identifiant_externe"]
    assert recommande["numero_suivi"] == recommande["identifiant_externe"]
    assert all(p["envoye_le"] and p["identifiant_externe"] for p in preuves)

    chronologie = contenus["chronologie.txt"].decode("utf-8")
    for attendu in ("émise", "Facture envoyée", "Relance 1 envoyée", "Mise en demeure envoyée",
                    "date limite de paiement le 31/05/2026", "Avis de réception",
                    "Action en justice"):
        assert attendu in chronologie, attendu
    assert chronologie.index("Relance 1 envoyée") < chronologie.index("Mise en demeure envoyée")

    entree = Journal.objects.get(action="export_dossier_recouvrement")
    assert entree.objet_id == facture.pk and entree.utilisateur == utilisateur
    assert SuiviRecouvrement.objects.get(facture=facture).dossier_exporte_le


def test_un_second_export_n_ecrase_pas_le_premier(facture, tmp_path, utilisateur):
    premier = exporter_dossier(facture, tmp_path, utilisateur)
    second = exporter_dossier(facture, tmp_path, utilisateur)
    assert premier != second and premier.exists() and second.exists()
    assert second.name.endswith("-2.zip")
    vers_fichier = exporter_dossier(facture, tmp_path / "choisi.zip", utilisateur)
    assert vers_fichier == tmp_path / "choisi.zip"
    assert not list(tmp_path.glob(".*.partiel"))


def test_export_exige_un_utilisateur(facture, tmp_path):
    with pytest.raises(ValueError):
        exporter_dossier(facture, tmp_path, None)
