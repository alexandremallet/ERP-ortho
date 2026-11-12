"""Jeu de démonstration (``apps.socle.demonstration``, ``manage.py demonstration``) :
complet, cohérent, entièrement fictif, idempotent, et jamais dans la base réelle."""
from __future__ import annotations

import os
import re
import struct
import zlib
from datetime import date, datetime, timedelta, timezone as tz
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.socle import demonstration

from .conftest import FauxPDF

pytestmark = pytest.mark.django_db

AUJOURD_HUI = date(2026, 11, 12)


@pytest.fixture
def horloge_fixe(monkeypatch):
    instant = datetime(2026, 11, 12, 9, 0, tzinfo=tz.utc)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: instant)
    return instant


def _valeurs(modele, champ) -> set:
    return set(modele.objects.values_list(champ, flat=True))


# --- Fichiers fictifs -------------------------------------------------------------------------


def test_image_d_ordonnance_fictive_est_un_png_valide():
    image = demonstration.image_ordonnance_fictive(3)
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    position, blocs = 8, {}
    while position < len(image):
        (longueur,) = struct.unpack(">I", image[position:position + 4])
        type_ = image[position + 4:position + 8]
        donnees = image[position + 8:position + 8 + longueur]
        (crc,) = struct.unpack(">I", image[position + 8 + longueur:position + 12 + longueur])
        assert crc == zlib.crc32(type_ + donnees) & 0xFFFFFFFF
        blocs[type_] = donnees
        position += 12 + longueur
    largeur, hauteur = struct.unpack(">II", blocs[b"IHDR"][:8])
    assert len(zlib.decompress(blocs[b"IDAT"])) == hauteur * (1 + 3 * largeur)
    assert demonstration.image_ordonnance_fictive(3) == image  # déterministe
    assert demonstration.image_ordonnance_fictive(4) != image


def test_pdf_minimal_valide(tmp_path):
    destination = tmp_path / "piece.pdf"
    demonstration.pdf_minimal("<html><head><title>Facture (fictive) é</title></head></html>",
                              destination)
    contenu = destination.read_bytes()
    assert contenu.startswith(b"%PDF-1.4") and contenu.rstrip().endswith(b"%%EOF")
    debut_xref = int(re.search(rb"startxref\n(\d+)", contenu).group(1))
    assert contenu[debut_xref:debut_xref + 4] == b"xref"
    for numero, position in enumerate(re.findall(rb"(\d{10}) 00000 n", contenu), start=1):
        assert contenu[int(position):].startswith(b"%d 0 obj" % numero)
    assert b"Facture \\(fictive\\) e" in contenu
    assert not list(tmp_path.glob(".*partiel"))


# --- Peuplement -------------------------------------------------------------------------------


def test_peupler_construit_un_jeu_complet_et_fictif(horloge_fixe):
    from apps.actes.models import Acte
    from apps.bilans.models import Bilan
    from apps.documents.models import Document, Envoi, StatutEnvoi
    from apps.facturation.models import Avoir, Facture, TypeFacture
    from apps.ordonnances.models import DemandeMedecin, Ordonnance
    from apps.paiements.cheques import cheques_hors_remise
    from apps.paiements.models import LigneReleve, RemiseCheques
    from apps.referentiels import fictif
    from apps.referentiels.models import Contact, Lieu, Patient
    from apps.relances.models import Relance
    from apps.soins2000.models import SaisieSoins2000
    from apps.socle.models import Journal, Tache

    resume = demonstration.peupler(graine=1, aujourd_hui=AUJOURD_HUI, generer_pdf=FauxPDF())
    assert not resume.deja_present and resume.utilisateur == demonstration.NOM_UTILISATEUR
    assert resume.mot_de_passe  # compte créé : mot de passe rendu une fois

    # Référentiels fictifs : ~8 lieux, ~25 patients du jeu, coordonnées en .invalid.
    assert not fictif.base_contient_des_donnees_non_fictives()
    assert len(fictif.generer(1).patients) <= Patient.objects.count()
    assert Lieu.objects.filter(notes__contains=fictif.MARQUEUR_FICTIF).count() >= 8
    emails = [e for e in Contact.objects.values_list("email", flat=True) if e]
    emails += [e for e in Lieu.objects.values_list("email_facturation", flat=True) if e]
    assert emails and all(e.endswith(".invalid") for e in emails)
    assert all(e.adresse.endswith(".invalid") for e in Envoi.objects.filter(canal="email"))

    # Six semaines d'activité couvrant les six circuits.
    assert {"A", "B", "C", "D", "E", "F"} <= _valeurs(Acte, "circuit")
    dates = _valeurs(Acte, "date")
    assert min(dates) >= AUJOURD_HUI - timedelta(days=42) and max(dates) <= AUJOURD_HUI
    assert {"conforme", "non_conforme"} <= _valeurs(Ordonnance, "verdict")
    for document in Document.objects.filter(type="ordonnance"):
        assert document.chemin_absolu.read_bytes().startswith(b"\x89PNG")
    assert DemandeMedecin.objects.filter(tache_appel__statut="a_faire").exists()
    assert DemandeMedecin.objects.exclude(statut="a_envoyer").exists()

    # Factures à chaque stade, facture mensuelle d'établissement, reprise du classeur.
    assert {"brouillon", "emise", "envoyee", "payee", "annulee"} <= _valeurs(Facture, "statut")
    assert Avoir.objects.exists()
    assert Relance.objects.filter(statut="envoyee", facture__origine="").exists()
    assert Facture.objects.filter(type=TypeFacture.ETABLISSEMENT, patient__isnull=True).exists()
    assert Facture.objects.filter(type=TypeFacture.ETABLISSEMENT, patient__isnull=False).exists()
    assert Facture.objects.filter(origine="classeur").exists()

    # Relevé à moitié rapproché, chèques en remise et hors remise.
    assert {"rapprochee", "a_rapprocher"} <= _valeurs(LigneReleve, "statut")
    assert RemiseCheques.objects.exists() and cheques_hors_remise().exists()

    # Bilans et Soins 2000 à chaque stade, quelques tâches.
    assert {"brouillon", "finalise", "envoye"} <= _valeurs(Bilan, "statut")
    assert Bilan.objects.filter(revisions__isnull=False).exists()
    assert {"carte_lue_sans_ordonnance", "pret_a_facturer", "facture", "paye", "rejete"} <= \
        _valeurs(SaisieSoins2000, "statut")
    assert Tache.objects.filter(type="libre", statut="a_faire").count() >= 2
    assert Tache.objects.filter(type="revue_hebdomadaire", statut="a_faire").exists()

    # Demandes de bilan : à planifier, planifiée avec son annonce préparée (rien ne part).
    from apps.actes.models import Demande

    assert {"a_planifier", "planifiee"} <= _valeurs(Demande, "statut")
    visite = Demande.objects.get(statut="planifiee").visite
    assert visite.date > AUJOURD_HUI
    assert Envoi.objects.filter(objet_type="actes.visite", objet_id=visite.pk,
                                statut=StatutEnvoi.A_CONFIRMER).exists()

    # Rien n'est parti ailleurs que vers la simulation.
    assert all(e.simule for e in Envoi.objects.filter(statut=StatutEnvoi.ENVOYE))
    assert Journal.objects.filter(action=demonstration.ACTION_MARQUEUR).count() == 1

    # Idempotent pour une graine donnée ; une autre graine est refusée.
    compteurs = demonstration.compter()
    second = demonstration.peupler(graine=1, generer_pdf=FauxPDF())
    assert second.deja_present and second.compteurs == compteurs == resume.compteurs
    assert second.aujourd_hui == AUJOURD_HUI
    with pytest.raises(demonstration.DemonstrationImpossible):
        demonstration.peupler(graine=2, generer_pdf=FauxPDF())
    assert demonstration.compter() == compteurs


def test_peupler_refuse_une_base_non_fictive(horloge_fixe):
    from apps.referentiels import fictif
    from apps.referentiels.models import Lieu, Patient

    lieu = Lieu.objects.create(nom_affichage="Lieu saisi à la main (fictif)")
    Patient.objects.create(nom="Saisiamain", prenom="Hélène", lieu_de_vie=lieu)
    with pytest.raises(fictif.BaseNonFictive):
        demonstration.peupler(graine=1, aujourd_hui=AUJOURD_HUI, generer_pdf=FauxPDF())
    assert Patient.objects.count() == 1 and demonstration.marqueur() is None


def test_peupler_refuse_une_date_sans_grille(horloge_fixe):
    with pytest.raises(demonstration.DemonstrationImpossible):
        demonstration.peupler(graine=1, aujourd_hui=date(2026, 3, 1), generer_pdf=FauxPDF())
    assert demonstration.marqueur() is None


# --- Commande ---------------------------------------------------------------------------------


@pytest.fixture
def dossier_explicite(monkeypatch):
    monkeypatch.setenv("ORTHO_DATA_DIR", str(settings.DATA_DIR))
    return Path(settings.DATA_DIR)


def test_commande_refuse_sans_ortho_data_dir_explicite(monkeypatch):
    from apps.referentiels.models import Patient

    monkeypatch.delenv("ORTHO_DATA_DIR", raising=False)
    with pytest.raises(CommandError, match="ORTHO_DATA_DIR"):
        call_command("demonstration", "--sans-navigateur", stdout=StringIO())
    defaut = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "OrthoGestion"
    monkeypatch.setenv("ORTHO_DATA_DIR", str(defaut))
    with pytest.raises(CommandError, match="par défaut"):
        call_command("demonstration", "--sans-navigateur", stdout=StringIO())
    assert not Patient.objects.exists()


def test_commande_refuse_une_base_avec_d_autres_patients(dossier_explicite):
    from apps.referentiels.models import Lieu, Patient

    lieu = Lieu.objects.create(nom_affichage="Lieu saisi à la main (fictif)")
    Patient.objects.create(nom="Saisiamain", prenom="Hélène", lieu_de_vie=lieu)
    with pytest.raises(CommandError, match="ne viennent pas du jeu fictif"):
        call_command("demonstration", "--sans-navigateur", stdout=StringIO())
    assert Patient.objects.count() == 1


def test_commande_dry_run_n_ecrit_rien(dossier_explicite, horloge_fixe):
    from apps.referentiels.models import Patient

    sortie = StringIO()
    call_command("demonstration", "--dry-run", "--date", "2026-11-12", stdout=sortie)
    assert "simulation, rien n'a été écrit" in sortie.getvalue()
    assert not Patient.objects.exists() and demonstration.marqueur() is None
    assert not [p for p in Path(settings.DOCUMENTS_DIR).rglob("*") if p.is_file()]


def test_commande_construit_puis_reconnait_le_jeu(dossier_explicite, horloge_fixe):
    from apps.documents.models import Document

    sortie = StringIO()
    call_command("demonstration", "--sans-navigateur", "--date", "2026-11-12", stdout=sortie)
    texte = sortie.getvalue()
    assert "construit" in texte and "patients" in texte
    assert "Compte de démonstration créé" in texte
    assert f"set ORTHO_DATA_DIR={dossier_explicite}" in texte and "manage.py lancer" in texte
    pdf = Document.objects.filter(nom_fichier__endswith=".pdf").first()
    assert b"PDF minimal" in pdf.chemin_absolu.read_bytes()

    sortie = StringIO()
    call_command("demonstration", "--sans-navigateur", stdout=sortie)
    assert "déjà présent" in sortie.getvalue()
    assert "Compte de démonstration créé" not in sortie.getvalue()
