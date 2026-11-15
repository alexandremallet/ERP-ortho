"""Vrais PDF du lot 7 par Edge (ou Chrome) sans interface — patient et contenu FICTIFS.

Copie les preuves dans ``sorties/`` (ignoré par git) : lot7-crbo-fictif.pdf et
lot7-fiche-patient-fictive.pdf.
"""
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest
from django.conf import settings

from apps.bilans import services
from apps.documents.navigateur import trouver_navigateur
from apps.documents.stockage import ouvrir

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.navigateur,
    pytest.mark.skipif(trouver_navigateur() is None,
                       reason="aucun navigateur Edge ou Chrome installé"),
]

CONTENU_FICTIF = {
    "installation": {"choix": "assis_fauteuil"},
    "posture": {"choix": ["penchee", "voutee"], "commentaire": "Tête penchée à droite (fictif)."},
    "type_alimentation": "Texture hachée, eau gélifiée (exemple fictif).",
    "mode_alimentation": {"choix": ["per_os"]},
    "respiration": {"choix": "normale"},
    "vigilance": {"choix": "somnolence", "commentaire": "Fluctuante en fin de repas (fictif)."},
    "paralysie_faciale": {"choix": ["non_observee"]},
    "dissociation_auto_volontaire": {"choix": "non_observee"},
    "canule": {"choix": "absence"},
    "toux_volontaire": {"choix": "non_efficace"},
    "toux_reflexe": {"choix": "diminuee"},
    "dentition": {"choix": ["edentement", "appareil_haut_bas"]},
    "motricite_levres": {"choix": ["tonicite"]},
    "motricite_langue": {"choix": ["amplitude", "vitesse"]},
    "commentaire_specifique": "Patient fictif coopérant, fatigabilité marquée.",
    "mise_en_bouche_solides": {"etat": "alteree", "choix": ["grosses_quantites"]},
    "mise_en_bouche_liquides": {"etat": "correcte"},
    "mastication": {"etat": "alteree", "choix": ["ralentie", "peu_efficace"]},
    "deglutition_solides": {"etat": "alteree", "choix": ["deglutitions_multiples",
                                                         "toux_directe", "stases_buccales"]},
    # Décision D84 : toux directe et secondaire, cochées séparément.
    "deglutition_liquides": {"etat": "alteree", "choix": ["toux_directe", "toux_secondaire",
                                                          "hemmage_voix_mouillee"]},
    "severite_dysphagie": {"choix": "moderee"},
    "defauts_retenus": {"choix": ["protection_voies_aeriennes", "mastication"],
                        "precisions": {"mastication": "efficacité réduite (fictif)"}},
    "texture": {"choix": "texture_hachee"},
    "hydratation": {"choix": ["eau_gelifiee", "liquides_epaissis"]},
    "pain": {"choix": ["pain_de_mie", "pain_petits_morceaux"]},
    "medicaments": {"choix": ["medicaments_ecrases"]},
    "potages": {"choix": ["potage_epaissi"]},
    "autres_boissons": {"choix": ["verre_echancrure"]},
    "aliments_a_eviter": {"choix": ["doubles_textures", "friables"]},
    "postures": {"choix": ["tete_flechie", "dos_droit"]},
    "manoeuvres": {"choix": ["tousser_apres_boire"]},
    "autres_strategies": {"choix": ["sous_surveillance", "petite_cuillere"]},
}


def _copier_dans_sorties(source: Path, nom: str) -> Path:
    sorties = Path(settings.BASE_DIR) / "sorties"
    sorties.mkdir(exist_ok=True)
    destination = sorties / nom
    fd, temporaire = tempfile.mkstemp(dir=sorties, prefix=".lot7-", suffix=".partiel")
    with os.fdopen(fd, "wb") as sortie, open(source, "rb") as entree:
        shutil.copyfileobj(entree, sortie)
    os.replace(temporaire, destination)
    return destination


def _pages(contenu: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", contenu))


@pytest.fixture
def bilan_rempli(bilan, remplir):
    bilan.observations_generales = "Résident fictif vu au fauteuil, en salle à manger."
    bilan.conclusion = "Dysphagie fictive modérée, aux solides comme aux liquides."
    bilan.projet_therapeutique = "Adaptations des textures ; réévaluation dans trois mois (fictif)."
    bilan.copie_equipe_soignante = True
    bilan.save()
    remplir(bilan, CONTENU_FICTIF)
    return bilan


def test_vrai_pdf_du_crbo(bilan_rempli, utilisateur):
    bilan = services.finaliser(bilan_rempli, utilisateur)  # générateur par défaut : Edge
    chemin = ouvrir(bilan.document)
    contenu = chemin.read_bytes()
    assert contenu.startswith(b"%PDF-") and b"%%EOF" in contenu[-1024:]
    assert 1 <= _pages(contenu) <= 4
    assert _copier_dans_sorties(chemin, "lot7-crbo-fictif.pdf").read_bytes() == contenu


def test_d50_vrai_pdf_fidele_au_modele(bilan_rempli, utilisateur, cabinet):
    """Preuve de la décision D50 : sorties/crbo-fidele-au-modele.pdf, patient, contenu et
    coordonnées du cabinet FICTIFS (paramètres), mise en page du modèle."""
    cabinet.numero_adeli = "000000000"
    cabinet.email = "cabinet.fictif@exemple.invalid"
    cabinet.signature_comptes_rendus = "Camille ORTHOFICTIVE\nOrthophoniste conventionnée"
    cabinet.save()
    bilan = services.finaliser(bilan_rempli, utilisateur)  # générateur par défaut
    chemin = ouvrir(bilan.document)
    contenu = chemin.read_bytes()
    assert contenu.startswith(b"%PDF-") and b"%%EOF" in contenu[-1024:]
    assert 1 <= _pages(contenu) <= 4
    assert _copier_dans_sorties(chemin, "crbo-fidele-au-modele.pdf").read_bytes() == contenu


def test_d86_vrai_pdf_avec_l_image_de_la_signature(bilan_rempli, utilisateur, cabinet):
    """Preuve de la décision D86 : sorties/crbo-avec-signature.pdf, image FABRIQUÉE par le
    test (quelques pixels gris), jamais une vraie signature."""
    from apps.bilans import signature

    from .test_signature import png_fictif

    signature.deposer(png_fictif(40, 12), utilisateur)
    bilan = services.finaliser(bilan_rempli, utilisateur)
    contenu = ouvrir(bilan.document).read_bytes()
    assert contenu.startswith(b"%PDF-") and 1 <= _pages(contenu) <= 4
    assert b"/Subtype /Image" in contenu or b"/Subtype/Image" in contenu
    _copier_dans_sorties(ouvrir(bilan.document), "crbo-avec-signature.pdf")


def test_vrai_pdf_de_la_fiche_patient_une_page(bilan_rempli, utilisateur):
    document = services.generer_fiche(bilan_rempli, utilisateur)
    chemin = ouvrir(document)
    contenu = chemin.read_bytes()
    assert contenu.startswith(b"%PDF-")
    assert _pages(contenu) == 1
    assert re.search(rb"/MediaBox\s*\[0 0 59[45](\.\d+)? 84[12](\.\d+)?\]", contenu)
    assert _copier_dans_sorties(chemin, "lot7-fiche-patient-fictive.pdf").read_bytes() == contenu
