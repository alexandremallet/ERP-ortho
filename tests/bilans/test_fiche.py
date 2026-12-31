"""Fiche-patient déglutition (brief §6.9, annexe C ; décision D106 du 22/11/2026) — données
fictives.

D106 : la page n'imprime que les consignes retenues dans les stratégies d'adaptation, une
carte par rubrique avec son dessin ; rien n'est entouré ; toujours une seule page A4 ; une
image déposée par l'orthophoniste remplace le dessin du logiciel."""
import base64
import re
from pathlib import Path

import pytest
from django.conf import settings as reglages
from django.contrib.staticfiles import finders

from apps.bilans import fiche
from apps.bilans import rendu
from apps.bilans import schema as sch
from apps.bilans import services
from apps.documents.models import TypeDocument
from apps.documents.navigateur import trouver_navigateur
from apps.documents.pdf import html_vers_pdf
from apps.documents.stockage import ouvrir
from apps.referentiels.models import Lieu, TypeLieu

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

_CONSIGNE = re.compile(r'data-picto="([^"]+)" data-retenu="oui"')
_CARTE = re.compile(r'data-carte="([^"]+)"')


def _consignes(html: str) -> list[str]:
    return _CONSIGNE.findall(html)


def _bloc_consigne(html: str, code: str) -> str:
    """La figure ou la carte qui porte une consigne (image comprise)."""
    fin = html.index(f'data-picto="{code}"')
    debut = max(html.rfind("<figure", 0, fin), html.rfind("<article", 0, fin))
    return html[debut:fin]


def _pages(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf))


# --- Référentiel de la fiche ---------------------------------------------------------------


def test_rubriques_et_pictogrammes_de_l_annexe_c():
    assert [(r.libelle, tuple(p.libelle for p in r.pictogrammes))
            for r in fiche.RUBRIQUES_FICHE] == ANNEXE_C


@pytest.mark.parametrize("version", sorted(sch.SCHEMAS))
def test_correspondance_bijective_avec_les_strategies(version):
    """Dans chaque version du schéma, chaque choix des stratégies d'adaptation désigne une
    consigne de la fiche, sous le même libellé, et chaque consigne est atteignable par
    exactement un choix."""
    schema = sch.schema(version)
    strategies = next(b for b in schema.blocs if b.code == "strategies")
    choix = {(r.code, c.code) for r in strategies.rubriques for c in r.choix}
    table = fiche.correspondances(version)
    assert set(table) == choix
    assert sorted(table.values()) == sorted(fiche.TOUS_LES_PICTOGRAMMES)
    libelles = {p.code: p.libelle for r in fiche.RUBRIQUES_FICHE for p in r.pictogrammes}
    for (code_rubrique, code_choix), consigne in table.items():
        assert schema.rubrique(code_rubrique).libelle_choix(code_choix) == libelles[consigne]


def test_chaque_rubrique_dans_un_seul_groupe():
    rangees = [code for g in fiche.GROUPES_FICHE for code in g.rubriques]
    assert sorted(rangees) == sorted(r.code for r in fiche.RUBRIQUES_FICHE)


def test_un_dessin_original_par_consigne():
    """Un SVG par consigne, sur la même grille (64 × 64), même trait, autonome : ni lien
    externe, ni texte, ni script."""
    for code in fiche.TOUS_LES_PICTOGRAMMES:
        chemin = finders.find(f"bilans/pictos/{code}.svg")
        assert chemin, code
        contenu = Path(chemin).read_text(encoding="utf-8")
        assert contenu.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"')
        assert 'stroke-width="3" stroke-linecap="round" stroke-linejoin="round"' in contenu
        for interdit in ("href", "<text", "<script", "<image", "url("):
            assert interdit not in contenu, (code, interdit)


def test_consignes_a_eviter_dessinees_barrees():
    for code in fiche.A_EVITER:
        contenu = Path(finders.find(f"bilans/pictos/{code}.svg")).read_text(encoding="utf-8")
        assert '<path d="M12 12 L52 52" stroke-width="4"/>' in contenu, code


# --- Seules les consignes retenues -----------------------------------------------------------

STRATEGIES = {
    "texture": {"choix": "texture_hachee", "commentaire": "Commentaire fictif de texture"},
    "hydratation": {"choix": ["eau_gelifiee", "liquides_epaissis"]},
    "pain": {"choix": ["pas_de_pain"]},
    "medicaments": {"choix": ["medicaments_ecrases", "medicaments_un_par_un"]},
    "autres_boissons": {"choix": ["verre_canard"]},
    "aliments_a_eviter": {"choix": ["friables"]},
    "postures": {"choix": ["tete_flechie", "dos_droit"]},
    "manoeuvres": {"choix": ["frazier"]},
    "autres_strategies": {"choix": ["sous_surveillance", "petite_cuillere"]},
    # Rubriques hors stratégies : jamais sur la fiche (données cliniques).
    "installation": {"choix": "assis_fauteuil", "commentaire": "Note clinique fictive"},
    "defauts_retenus": {"choix": ["mastication"]},
}
ATTENDUS = {
    "texture_hachee", "eau_gelifiee", "liquides_epaissis", "pas_de_pain",
    "medicaments_ecrases", "medicaments_un_par_un", "verre_canard", "friables",
    "tete_flechie", "dos_droit", "frazier", "sous_surveillance", "petite_cuillere",
}
LIBELLES = {p.code: p.libelle for r in fiche.RUBRIQUES_FICHE for p in r.pictogrammes}


def test_seules_les_consignes_retenues_sont_imprimees(bilan, remplir):
    remplir(bilan, STRATEGIES)
    assert fiche.pictogrammes_retenus(bilan) == ATTENDUS
    html = fiche.html(bilan)
    consignes = _consignes(html)
    assert sorted(consignes) == sorted(ATTENDUS)  # exactement elles, chacune une fois
    for code in fiche.TOUS_LES_PICTOGRAMMES - ATTENDUS:
        assert f'"{code}' not in html
    # Une carte par rubrique qui a au moins une consigne, aucune pour les autres.
    assert set(_CARTE.findall(html)) == {
        "texture", "hydratation", "pain", "medicaments", "aides_boisson",
        "aliments_a_eviter", "posture", "commentaires_specifiques", "autonomie",
        "aides_repas"}
    # On n'entoure plus rien ; ni la liste complète, ni les libellés non retenus.
    assert "entour" not in html.lower() and 'data-retenu="non"' not in html
    for libelle in ("Eau gazeuse", "Verre à échancrure nasale", "Tour d&#x27;assiette"):
        assert libelle not in html
    # Rien des autres rubriques du bilan (données cliniques).
    for clinique in ("Note clinique fictive", "Indication fictive", "Assis au fauteuil",
                     "mastication"):
        assert clinique not in html


def test_ordre_de_lecture_de_la_page(bilan, remplir):
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    groupes = re.findall(r'data-groupe="([^"]+)"', html)
    assert groupes == ["installation", "assiette", "verre", "medicaments", "pendant_apres"]
    assert _consignes(html)[:2] == ["tete_flechie", "dos_droit"]


def test_un_groupe_sans_consigne_disparait(bilan, remplir):
    remplir(bilan, {"hydratation": {"choix": ["eau_plate"]}})
    html = fiche.html(bilan)
    assert re.findall(r'data-groupe="([^"]+)"', html) == ["verre"]
    assert _consignes(html) == ["eau_plate"]


def test_fiche_sans_strategie(bilan):
    html = fiche.html(bilan)
    assert _consignes(html) == []
    assert "Aucune consigne n'est cochée" in html


def test_les_interdits_se_voient(bilan, remplir):
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    for carte in ("aliments_a_eviter", "pain"):  # « Pas de pain » seul dans sa carte
        debut = html.index(f'data-carte="{carte}"')
        balise = html[html.rfind("<article", 0, debut):debut]
        assert "carte-a-eviter" in balise, carte
    assert html.count('class="marque-eviter"') == 2
    assert "✕ Aliments à éviter" in html and "✕ À éviter" in html
    for code in fiche.TOUS_LES_PICTOGRAMMES & ATTENDUS - fiche.A_EVITER:
        bloc = html[html.rfind("<article", 0, html.index(f'data-picto="{code}"')):]
        assert "carte-a-eviter" not in bloc[:bloc.index(">")], code


def test_interdit_au_milieu_d_une_carte(bilan, remplir):
    remplir(bilan, {"pain": {"choix": ["pain_de_mie", "pas_de_pain"]}})
    html = fiche.html(bilan)
    assert not re.search(r'<article class="[^"]*carte-a-eviter', html)
    assert html.count('<figure class="unite unite-a-eviter">') == 1  # « Pas de pain » seul


# --- En-tête, pied, précisions -------------------------------------------------------------


def test_entete_et_pied(bilan, remplir):
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    patient = bilan.acte.patient
    assert f'<span class="nom">{patient.nom.upper()}</span>' in html
    assert f'<span class="prenom">{patient.prenom}</span>' in html
    assert "01/03/2026" in html
    assert "Résidence fictive des Tilleuls" in html  # lieu de vie (établissement)
    assert "Mme Camille Orthofictive" in html and "01 00 00 00 00" in html
    assert html.count('class="feuille') == 1
    assert "http://" not in html and "https://" not in html  # aucune ressource externe
    # Aucun texte médical inventé : pas de durée de validité des consignes.
    assert "prochain bilan" not in html


def test_domicile_sans_nom_de_lieu(bilan, remplir):
    patient = bilan.acte.patient
    patient.lieu_de_vie = Lieu.objects.create(nom_affichage="Domicile fictif Rue Essai",
                                              type=TypeLieu.DOMICILE)
    patient.save()
    remplir(bilan, STRATEGIES)
    assert "Domicile fictif" not in fiche.html(bilan)


def test_precisions_imprimees_telles_quelles(bilan, remplir):
    remplir(bilan, {**STRATEGIES, "manoeuvres": {
        "choix": ["frazier"], "commentaire": "Première ligne fictive\nSeconde ligne fictive"}})
    html = fiche.html(bilan)
    assert "Commentaire fictif de texture" in html
    assert "Première ligne fictive\nSeconde ligne fictive" in html  # retours à la ligne gardés
    assert "<strong>Commentaires spécifiques :</strong>" in html
    assert "Note clinique fictive" not in html


def test_precisions_trop_longues_raccourcies_sans_deborder(bilan, remplir):
    remplir(bilan, {**STRATEGIES, "texture": {"choix": "texture_hachee",
                                              "commentaire": "Phrase fictive. " * 300}})
    contexte = fiche.contexte(bilan)
    assert contexte["precisions_raccourcies"]
    assert contexte["precisions"][0]["texte"].endswith(fiche.SUITE_RACCOURCIE)
    assert fiche.SUITE_RACCOURCIE in fiche.html(bilan)
    assert "trop longues pour tenir sur la page" in fiche.html(bilan, apercu=True)


# --- Mise en page ----------------------------------------------------------------------------


def test_jamais_de_texte_sous_12_points(bilan, remplir):
    for g in fiche.GABARITS:
        assert g.texte_pt >= 12 and g.texte_multi_pt >= 12, g.nom
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    tailles = [float(t) for t in re.findall(r"font-size:\s*([\d.]+)pt", html)]
    assert tailles and min(tailles) >= 12


def test_la_mise_en_page_s_adapte_au_nombre_de_consignes(bilan, remplir):
    remplir(bilan, {"texture": {"choix": "texture_mixee"}})
    assert fiche.contexte(bilan)["gabarit"] == fiche.GABARITS[0]  # grandes cartes
    remplir(bilan, toutes_les_consignes())
    serre = fiche.contexte(bilan)["gabarit"]
    assert serre.colonnes == 3 and serre.picto_mm < fiche.GABARITS[0].picto_mm


def test_impression_claire_quel_que_soit_le_theme(bilan):
    html = fiche.html(bilan)
    assert "color-scheme: light" in html and "@page { size: A4; margin: 12mm; }" in html
    assert "prefers-color-scheme" not in html


# --- Images personnelles -------------------------------------------------------------------

PNG_FICTIF = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
              b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89")


def test_image_personnelle_prioritaire(bilan, remplir):
    dossier = Path(reglages.DATA_DIR) / "pictos"
    dossier.mkdir(parents=True)
    (dossier / "verre_canard.png").write_bytes(PNG_FICTIF)
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    bloc = _bloc_consigne(html, "verre_canard")
    attendu = "data:image/png;base64," + base64.b64encode(PNG_FICTIF).decode()
    assert f'src="{attendu}"' in bloc
    # Les autres consignes gardent le dessin du logiciel.
    assert 'src="data:image/svg+xml;base64,' in _bloc_consigne(html, "eau_gelifiee")
    apercu = fiche.html(bilan, apercu=True)
    assert str(dossier) in apercu and "la vôtre" in apercu


def test_image_personnelle_svg_et_fichier_invalide(bilan, remplir):
    dossier = Path(reglages.DATA_DIR) / "pictos"
    dossier.mkdir(parents=True)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle r="4"/></svg>'
    (dossier / "eau_gelifiee.svg").write_bytes(svg)
    (dossier / "dos_droit.png").write_bytes(b"pas une image")  # ignorée
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    assert base64.b64encode(svg).decode() in _bloc_consigne(html, "eau_gelifiee")
    logiciel = Path(finders.find("bilans/pictos/dos_droit.svg")).read_bytes()
    assert base64.b64encode(logiciel).decode() in _bloc_consigne(html, "dos_droit")


def test_consigne_sans_image_reste_lisible(bilan, remplir, monkeypatch):
    trouver = finders.find
    monkeypatch.setattr(fiche.finders, "find",
                        lambda chemin, *a, **k: None if "verre_canard" in chemin
                        else trouver(chemin, *a, **k))
    remplir(bilan, STRATEGIES)
    html = fiche.html(bilan)
    bloc = _bloc_consigne(html, "verre_canard")
    assert "<img" not in bloc and "Verre canard" in html


# --- Document rangé ------------------------------------------------------------------------


def test_generer_fiche_range_un_document(bilan, remplir, utilisateur, faux_pdf):
    remplir(bilan, STRATEGIES)
    document = services.generer_fiche(bilan, utilisateur, generer_pdf=faux_pdf)
    assert document.type == TypeDocument.FICHE_PATIENT
    assert document.patient_id == bilan.acte.patient_id
    assert ouvrir(document).read_bytes().startswith(b"%PDF-")
    bilan.deglutition.refresh_from_db()
    assert bilan.deglutition.document_fiche_id == document.pk
    assert sorted(_consignes(faux_pdf.html[-1])) == sorted(ATTENDUS)
    assert rendu.html_fiche(bilan) == fiche.html(bilan)


def test_fiche_generable_apres_finalisation(bilan, remplir, utilisateur, faux_pdf):
    remplir(bilan, STRATEGIES)
    services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    document = services.generer_fiche(bilan, utilisateur, generer_pdf=faux_pdf)
    assert document.type == TypeDocument.FICHE_PATIENT


# --- Une seule page A4, dans le vrai navigateur ---------------------------------------------


def toutes_les_consignes() -> dict:
    strategies = next(b for b in sch.schema().blocs if b.code == "strategies")
    return {r.code: {"choix": r.choix[0].code if r.type == sch.CHOIX_UNIQUE
                     else [c.code for c in r.choix]} for r in strategies.rubriques}


CAS_UNE_PAGE = {
    "3 consignes": {"texture": {"choix": "texture_mixee"},
                    "hydratation": {"choix": ["eau_gelifiee"]},
                    "postures": {"choix": ["dos_droit"]}},
    "une dizaine": STRATEGIES,
    "toutes les rubriques": {
        **{code: {"choix": valeur["choix"][:2] if isinstance(valeur["choix"], list)
                  else valeur["choix"]} for code, valeur in toutes_les_consignes().items()},
        "texture": {"choix": "texture_hachee", "commentaire": "Commentaire fictif de texture."},
        "manoeuvres": {"choix": ["tousser_apres_boire"],
                       "commentaire": "Commentaire fictif après le repas."}},
    "toutes les consignes": toutes_les_consignes(),
}


@pytest.mark.navigateur
@pytest.mark.skipif(trouver_navigateur() is None, reason="aucun navigateur Edge ou Chrome installé")
@pytest.mark.parametrize("cas", list(CAS_UNE_PAGE))
def test_toujours_une_seule_page_a4(cas, bilan, remplir, tmp_path):
    """Une page, et rien de coupé : sans la découpe de sécurité de la page, ce qui
    dépasserait partirait sur une seconde page."""
    remplir(bilan, CAS_UNE_PAGE[cas])
    for controle in (False, True):
        pdf = html_vers_pdf(fiche.html(bilan, controle_debordement=controle),
                            tmp_path / f"fiche-{controle}.pdf").read_bytes()
        assert _pages(pdf) == 1, (cas, controle)
        assert re.search(rb"/MediaBox\s*\[0 0 59[45](\.\d+)? 84[12](\.\d+)?\]", pdf)
