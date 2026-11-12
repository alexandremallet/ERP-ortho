"""Fiche-patient déglutition (brief §6.9, §12 lot 7 « la fiche entoure exactement les
consignes choisies », annexe C) — données fictives."""
import re

import pytest

from apps.bilans import fiche
from apps.bilans import rendu
from apps.bilans import schema as sch
from apps.bilans import services
from apps.documents.models import TypeDocument
from apps.documents.stockage import ouvrir

pytestmark = pytest.mark.django_db

# Annexe C, recopiée du brief : rubriques et pictogrammes, dans l'ordre.
ANNEXE_C = [
    ("Texture", ("Texture normale", "Texture hachée", "Texture mixée")),  # libellés provisoires
    ("Aliments à éviter", ("Dispersibles sans sauce nappante", "Doubles textures",
                           "Aliments friables")),
    ("Aides spécifiques au repas", ("Petite cuillère", "Couverts ergonomiques",
                                    "Tour d'assiette")),
    ("Potage", ("Normal", "Épaissi", "Au verre à paille avec couvercle")),
    ("Commentaires spécifiques", ("Faire tousser volontairement après avoir bu",
                                  "Hygiène intra-buccale quotidienne stricte",
                                  "Frazier Water Protocol")),
    ("Autonomie", ("En autonomie", "Sous surveillance")),
    ("Hydratation", ("Eau plate", "Eau gazeuse", "Eau gélifiée", "Tout liquide à épaissir")),
    ("Aides spécifiques à la boisson", ("Paille coudée",
                                        "Verre avec couvercle et paille coudée intégrée",
                                        "Verre à échancrure nasale", "Verre canard")),
    ("Médicaments", ("Écrasés ou pilés", "Entiers", "Sécables ou coupés",
                     "Un par un dans la compote à la petite cuillère")),
    ("Pain", ("Normal ou baguette", "Pain de mie", "Pas de pain", "Coupé en petits morceaux")),
    ("Plaisir alimentaire", ("Demi-tasse de café ou autre boisson appréciée",
                             "Petits morceaux mous")),
    ("Posture", ("Tête fléchie", "Dos droit à 90°", "Têtière et tête droite")),
]

_PICTO = re.compile(r'data-picto="([^"]+)" data-retenu="(oui|non)"')


def _pictos(html: str) -> dict[str, str]:
    trouves = _PICTO.findall(html)
    assert len(trouves) == len({c for c, _ in trouves}), "pictogramme en double"
    return dict(trouves)


def test_rubriques_et_pictogrammes_de_l_annexe_c():
    assert [(r.libelle, tuple(p.libelle for p in r.pictogrammes))
            for r in fiche.RUBRIQUES_FICHE] == ANNEXE_C


def test_correspondance_bijective_avec_les_strategies():
    """Chaque choix des stratégies d'adaptation désigne un pictogramme, et chaque
    pictogramme de la fiche est atteignable par exactement un choix."""
    schema = sch.schema(1)
    strategies = schema.blocs[[b.code for b in schema.blocs].index("strategies")]
    choix = {(r.code, c.code) for r in strategies.rubriques for c in r.choix}
    table = fiche.CORRESPONDANCES[1]
    assert set(table) == choix
    assert sorted(table.values()) == sorted(fiche.TOUS_LES_PICTOGRAMMES)
    libelles_pictos = {p.code: p.libelle for r in fiche.RUBRIQUES_FICHE for p in r.pictogrammes}
    for (code_rubrique, code_choix), picto in table.items():
        assert schema.rubrique(code_rubrique).libelle_choix(code_choix) == libelles_pictos[picto]


STRATEGIES = {
    "texture": {"choix": "texture_hachee", "commentaire": "Commentaire fictif"},
    "hydratation": {"choix": ["eau_gelifiee", "liquides_epaissis"]},
    "pain": {"choix": ["pas_de_pain"]},
    "medicaments": {"choix": ["medicaments_ecrases", "medicaments_un_par_un"]},
    "autres_boissons": {"choix": ["verre_canard"]},
    "postures": {"choix": ["tete_flechie", "dos_droit"]},
    "manoeuvres": {"choix": ["frazier"]},
    "autres_strategies": {"choix": ["sous_surveillance", "petite_cuillere"]},
    # Rubriques hors stratégies : n'entourent rien sur la fiche.
    "installation": {"choix": "assis_fauteuil"},
    "defauts_retenus": {"choix": ["mastication"]},
}
ATTENDUS = {
    "texture_hachee", "eau_gelifiee", "liquides_epaissis", "pas_de_pain",
    "medicaments_ecrases", "medicaments_un_par_un", "verre_canard", "tete_flechie",
    "dos_droit", "frazier", "sous_surveillance", "petite_cuillere",
}


def test_critere_lot7_la_fiche_entoure_exactement_les_consignes_choisies(bilan, remplir):
    remplir(bilan, STRATEGIES)
    assert fiche.pictogrammes_retenus(bilan) == ATTENDUS
    pictos = _pictos(rendu.html_fiche(bilan))
    assert set(pictos) == fiche.TOUS_LES_PICTOGRAMMES  # tous ceux de l'annexe C présents
    assert {c for c, retenu in pictos.items() if retenu == "oui"} == ATTENDUS


def test_fiche_sans_strategie_n_entoure_rien(bilan):
    pictos = _pictos(rendu.html_fiche(bilan))
    assert set(pictos) == fiche.TOUS_LES_PICTOGRAMMES
    assert set(pictos.values()) == {"non"}


def test_fiche_porte_nom_et_date_et_une_page(bilan):
    html = rendu.html_fiche(bilan)
    assert bilan.acte.patient.reference in html
    assert "01/03/2026" in html
    assert html.count('class="page"') == 1
    assert "http://" not in html and "https://" not in html  # aucune ressource externe
    for libelle, _ in ANNEXE_C:
        assert f"<h2>{libelle.replace(chr(39), '&#x27;')}</h2>" in html


def test_image_fournie_remplace_la_vignette(bilan, tmp_path, settings):
    dossier = tmp_path / "statiques" / "bilans" / "pictos"
    dossier.mkdir(parents=True)
    (dossier / "verre_canard.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle r="4"/></svg>',
        encoding="utf-8")
    settings.STATICFILES_DIRS = [*settings.STATICFILES_DIRS, tmp_path / "statiques"]
    from django.contrib.staticfiles import finders

    finders.get_finder.cache_clear()
    try:
        html = rendu.html_fiche(bilan)
    finally:
        finders.get_finder.cache_clear()
    bloc = html[html.index('data-picto="verre_canard"'):]
    bloc = bloc[:bloc.index("</figure>")]
    assert 'src="data:image/svg+xml;base64,' in bloc and "<svg" not in bloc


def test_generer_fiche_range_un_document(bilan, remplir, utilisateur, faux_pdf):
    remplir(bilan, STRATEGIES)
    document = services.generer_fiche(bilan, utilisateur, generer_pdf=faux_pdf)
    assert document.type == TypeDocument.FICHE_PATIENT
    assert document.patient_id == bilan.acte.patient_id
    assert ouvrir(document).read_bytes().startswith(b"%PDF-")
    bilan.deglutition.refresh_from_db()
    assert bilan.deglutition.document_fiche_id == document.pk
    retenus = {c for c, r in _pictos(faux_pdf.html[-1]).items() if r == "oui"}
    assert retenus == ATTENDUS


def test_fiche_generable_apres_finalisation(bilan, remplir, utilisateur, faux_pdf):
    remplir(bilan, STRATEGIES)
    services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    document = services.generer_fiche(bilan, utilisateur, generer_pdf=faux_pdf)
    assert document.type == TypeDocument.FICHE_PATIENT
