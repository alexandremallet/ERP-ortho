"""Décision D133 : le compte rendu tient sur DEUX pages A4 au plus, aux tailles du modèle —
vrais PDF par Chrome (ou Edge) sans interface, chaîne normale de l'application
(``apps.documents.pdf``).

Bilans FICTIFS : presque vide (une page, pas de page blanche), typique (une vingtaine de
cases, commentaires de 2 à 3 lignes : deux pages aux tailles du modèle, sans réduction),
très rempli (tout coché, commentaires raisonnables : deux pages, texte réduit juste assez,
jamais sous le plancher), démesuré (même au plancher, plus de deux pages : la finalisation
refuse). Les sauts de page sont vérifiés dans le document mis en page par le navigateur
(``--dump-dom``) : jamais un titre de bloc seul en bas de page, jamais la signature seule
en haut de la page 2. Les preuves sont copiées dans ``sorties/reponses-2311-soir/``
(ignoré par git) : patient, médecin et cabinet fictifs.
"""
import os
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.conf import settings

from apps.bilans import rendu
from apps.bilans import schema as sch
from apps.bilans import services
from apps.bilans.models import Bilan, StatutBilan
from apps.documents.models import Document
from apps.documents.navigateur import trouver_navigateur
from apps.documents.pdf import arguments_navigateur
from apps.documents.stockage import ouvrir

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.navigateur,
    pytest.mark.skipif(trouver_navigateur() is None,
                       reason="aucun navigateur Edge ou Chrome installé"),
]

SORTIES = Path(settings.BASE_DIR) / "sorties" / "reponses-2311-soir"


def _phrase(n: int, sujet: str) -> str:
    """Texte fictif d'environ ``n`` caractères."""
    base = (f"{sujet} (texte fictif) : observation clinique inventée pour l'essai, sans "
            "aucun lien avec un patient réel ; ")
    texte = (base * (n // len(base) + 1))[:n]
    return texte.rstrip(" ;,") + "."


PRESQUE_VIDE = {"installation": {"choix": "assis_fauteuil"},
                "nature_trouble": {"choix": "presbyphagie"}}

# Une vingtaine de cases, commentaires de 2 à 3 lignes du compte rendu (texte de 10 pt).
TYPIQUE = {
    "installation": {"choix": "assis_fauteuil"},
    "posture": {"choix": ["penchee"]},
    "type_alimentation": "Mixé lisse, eau gélifiée (fictif).",
    "mode_alimentation": {"choix": ["per_os"]},
    "respiration": {"choix": "normale"},
    "vigilance": {"choix": "somnolence", "commentaire": _phrase(200, "Vigilance")},
    "toux_volontaire": {"choix": "non_efficace"},
    "toux_reflexe": {"choix": "diminuee"},
    "dentition": {"choix": ["edentement"]},
    "motricite_levres": {"choix": ["tonicite"]},
    "motricite_langue": {"choix": ["amplitude", "vitesse"]},
    "commentaire_specifique": _phrase(260, "Commentaire"),
    "mise_en_bouche_solides": {"etat": "alteree", "choix": ["grosses_quantites"]},
    "mise_en_bouche_liquides": {"etat": "correcte"},
    "mastication": {"etat": "alteree", "choix": ["ralentie", "peu_efficace"],
                    "commentaire": _phrase(150, "Mastication")},
    "deglutition_solides": {"etat": "alteree", "choix": ["deglutitions_multiples",
                                                         "stases_buccales"]},
    "deglutition_liquides": {"etat": "alteree", "choix": ["toux_directe",
                                                          "hemmage_voix_mouillee"],
                             "commentaire": _phrase(150, "Liquides")},
    "nature_trouble": {"choix": "dysphagie"},
    "severite_dysphagie": {"choix": "legere_a_moderee"},
    "defauts_retenus": {"choix": ["protection_voies_aeriennes", "mastication"],
                        "precisions": {"mastication": "efficacité réduite (fictif)"}},
    "texture": {"choix": "texture_hachee"},
    "hydratation": {"choix": ["eau_gelifiee"]},
    "pain": {"choix": ["pain_de_mie"]},
    "medicaments": {"choix": ["medicaments_ecrases"]},
    "postures": {"choix": ["tete_flechie"]},
    "manoeuvres": {"choix": ["tousser_apres_boire"]},
    "autres_strategies": {"choix": ["sous_surveillance"]},
}
TEXTES_TYPIQUES = {
    "observations_generales": _phrase(150, "Observations"),
    "conclusion": _phrase(200, "Conclusion"),
    "projet_therapeutique": _phrase(150, "Projet"),
}


def _tout_coche(longueur_commentaire: int, longueur_texte: int) -> dict:
    """Toutes les cases cochées, états « altérée », « autre » rempli, une précision par
    défaut ; un commentaire sur les rubriques qui en portent le plus souvent. Trouble :
    presbyphagie (décision D134 : sans degré ; le commentaire du diagnostic reste)."""
    schema = sch.schema()
    commentees = ("posture", "vigilance", "dentition", "motricite_langue", "mastication",
                  "deglutition_liquides", "severite_dysphagie", "texture", "hydratation")
    valeurs = {}
    for r in schema.rubriques_stockees:
        if r.type == sch.TEXTE:
            valeurs[r.code] = _phrase(longueur_texte if r.code == "commentaire_specifique"
                                      else 60, r.libelle)
            continue
        valeur = {"choix": r.codes_proposes[-1] if r.type == sch.CHOIX_UNIQUE
                  else list(r.codes_proposes)}
        if r.etat:
            valeur["etat"] = "alteree"
        if r.type == sch.CHOIX_AUTRE:
            valeur["autre"] = "autre fictif"
        if r.precisions:
            valeur["precisions"] = {c: "précision fictive" for c in r.codes_proposes}
        if r.code in commentees:
            valeur["commentaire"] = _phrase(longueur_commentaire, r.libelle)
        valeurs[r.code] = valeur
    valeurs["nature_trouble"] = {"choix": "presbyphagie"}
    del valeurs["severite_dysphagie"]["choix"]
    return valeurs


# Tout coché ; commentaires raisonnables : une à deux lignes du compte rendu.
TRES_REMPLI = _tout_coche(longueur_commentaire=110, longueur_texte=300)
TEXTES_TRES_REMPLI = {
    "observations_generales": _phrase(160, "Observations"),
    "conclusion": _phrase(260, "Conclusion"),
    "projet_therapeutique": _phrase(200, "Projet"),
}
# Commentaires démesurés : même au plancher de lisibilité, plus de deux pages.
DEMESURE = _tout_coche(longueur_commentaire=1500, longueur_texte=4000)
TEXTES_DEMESURES = {c: _phrase(2500, c) for c in TEXTES_TRES_REMPLI}


def pages(contenu: bytes) -> int:
    return rendu.nombre_de_pages(contenu)


def _copier(source: Path, nom: str) -> Path:
    SORTIES.mkdir(parents=True, exist_ok=True)
    destination = SORTIES / nom
    fd, temporaire = tempfile.mkstemp(dir=SORTIES, prefix=".crbo-", suffix=".partiel")
    with os.fdopen(fd, "wb") as sortie, open(source, "rb") as entree:
        shutil.copyfileobj(entree, sortie)
    os.replace(temporaire, destination)
    return destination


class _Morceaux(HTMLParser):
    """Morceaux insécables du document mis en page, dans l'ordre : (sorte, saut avant)."""

    def __init__(self):
        super().__init__()
        self.morceaux: list[tuple[str, bool]] = []
        self.corps: dict = {}

    def handle_starttag(self, balise, attributs):
        attributs = dict(attributs)
        if balise == "body":
            self.corps = attributs
        if "data-insecable" in attributs and "hidden" not in attributs:
            classes = (attributs.get("class") or "").split()
            self.morceaux.append((attributs["data-insecable"] or "", "saut-avant" in classes))


def mise_en_page(html: str) -> _Morceaux:
    """Le document tel que le navigateur l'a mis en page (script exécuté), sans réseau :
    mêmes options que l'impression en PDF, ``--dump-dom`` au lieu de ``--print-to-pdf``."""
    dossier = Path(tempfile.mkdtemp(prefix="ortho-crbo-mesure-"))
    try:
        page = dossier / "document.html"
        page.write_text(html, encoding="utf-8")
        arguments = [a for a in arguments_navigateur(trouver_navigateur(), page,
                                                     dossier / "inutile.pdf",
                                                     dossier / "profil")
                     if not a.startswith("--print-to-pdf")]
        arguments.insert(-1, "--dump-dom")
        sortie = subprocess.run(arguments, capture_output=True, timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lecteur = _Morceaux()
        lecteur.feed(sortie.stdout.decode("utf-8", "replace"))
        assert lecteur.corps.get("data-pages"), "le script de mise en page n'a pas tourné"
        return lecteur
    finally:
        shutil.rmtree(dossier, ignore_errors=True)


def _sauts_soignes(lecteur: _Morceaux) -> None:
    """Jamais un titre seul en bas de page ; jamais un morceau « suite » (signature,
    commentaire d'une ligne) seul en haut de page."""
    morceaux = lecteur.morceaux
    sauts = [i for i, (_sorte, saut) in enumerate(morceaux) if saut]
    assert len(sauts) == int(lecteur.corps["data-pages"]) - 1
    for i in sauts:
        assert i > 0
        assert morceaux[i - 1][0] != "titre", f"titre seul en bas de page (morceau {i - 1})"
        assert morceaux[i][0] != "suite", f"morceau « suite » seul en haut de page ({i})"
    # La signature (dernier morceau) n'est jamais seule sur sa page.
    assert morceaux[-1][0] == "suite" and not morceaux[-1][1]


@pytest.fixture
def cabinet_complet(cabinet):
    cabinet.numero_adeli = "000000000"
    cabinet.email = "cabinet.fictif@exemple.invalid"
    cabinet.signature_comptes_rendus = "Camille ORTHOFICTIVE\nOrthophoniste conventionnée"
    cabinet.save()
    return cabinet


@pytest.fixture
def produire(bilan, remplir, utilisateur, cabinet_complet):
    """Remplit le bilan fictif, le finalise (vrai PDF) et rend (PDF, HTML imprimé, mise en
    page lue dans le navigateur)."""

    def _produire(valeurs: dict, textes: dict, nom: str | None = None):
        for champ, texte in textes.items():
            setattr(bilan, champ, texte)
        bilan.copie_equipe_soignante = True
        bilan.save()
        remplir(bilan, valeurs)
        html = rendu.html_crbo(bilan)
        lecteur = mise_en_page(html)
        finalise = services.finaliser(bilan, utilisateur)  # générateur par défaut
        chemin = ouvrir(finalise.document)
        contenu = chemin.read_bytes()
        assert contenu.startswith(b"%PDF-") and b"%%EOF" in contenu[-1024:]
        if nom:
            _copier(chemin, nom)
        return contenu, html, lecteur

    return _produire


def test_d133_bilan_presque_vide_sans_page_blanche(produire):
    """Le modèle imprime toutes ses cases, même vides : une ou deux pages selon la place,
    jamais de page blanche (chaque page commence par un morceau du compte rendu, et le PDF
    a exactement les pages de la mise en page)."""
    contenu, _, lecteur = produire(PRESQUE_VIDE, {})
    assert lecteur.corps["data-pages"] in ("1", "2") and lecteur.corps["data-echelle"] == "1"
    assert pages(contenu) == int(lecteur.corps["data-pages"])
    _sauts_soignes(lecteur)
    assert re.search(rb"/MediaBox\s*\[0 0 59[45](\.\d+)? 84[12](\.\d+)?\]", contenu)


def test_d133_bilan_typique_deux_pages_aux_tailles_du_modele(produire):
    contenu, html, lecteur = produire(TYPIQUE, TEXTES_TYPIQUES, "crbo-typique.pdf")
    # Aux tailles du modèle : aucune réduction.
    assert lecteur.corps["data-echelle"] == "1"
    assert lecteur.corps["data-pages"] == "2" and lecteur.corps["data-depasse"] == "non"
    assert pages(contenu) == 2
    _sauts_soignes(lecteur)
    assert "Dysphagie" in html and "Presbyphagie" not in html


def test_d133_bilan_tres_rempli_deux_pages_au_plus(produire):
    """Tout coché, commentaires raisonnables : deux pages au plus ; le texte n'est réduit
    que s'il le faut, jamais sous le plancher de 8 pt."""
    contenu, html, lecteur = produire(TRES_REMPLI, TEXTES_TRES_REMPLI, "crbo-tres-rempli.pdf")
    echelle = float(lecteur.corps["data-echelle"])
    assert float(rendu.dimensions_page()["echelle_min"]) - 1e-6 <= echelle <= 1
    assert lecteur.corps["data-depasse"] == "non"
    assert pages(contenu) == int(lecteur.corps["data-pages"]) <= 2
    _sauts_soignes(lecteur)
    # D134 : la presbyphagie s'écrit seule, sans degré.
    assert "Presbyphagie" in html and "Dysphagie" not in html
    trouble = re.search(r'<div class="trouble"[^>]*>(.*?)</div>', html, re.S).group(1)
    assert re.sub(r"<[^>]+>|\s", "", trouble) == "Presbyphagie"


def test_d133_bilan_demesure_refuse_plutot_que_trois_pages(bilan, remplir, utilisateur,
                                                          cabinet_complet):
    """Même au plancher de lisibilité, le texte ne tient pas sur deux pages : l'aperçu le
    dit (data-depasse) et la finalisation refuse ; le bilan reste en cours, aucun PDF
    n'est gardé."""
    for champ, texte in TEXTES_DEMESURES.items():
        setattr(bilan, champ, texte)
    bilan.save()
    remplir(bilan, DEMESURE)
    lecteur = mise_en_page(rendu.html_crbo(bilan))
    assert lecteur.corps["data-depasse"] == "oui"
    assert float(lecteur.corps["data-echelle"]) == pytest.approx(
        float(rendu.dimensions_page()["echelle_min"]), abs=1e-3)
    documents = Document.objects.count()
    with pytest.raises(services.CompteRenduTropLong) as erreur:
        services.finaliser(bilan, utilisateur)
    assert "deux pages" in str(erreur.value)
    assert Bilan.objects.get(pk=bilan.pk).statut == StatutBilan.BROUILLON
    assert Document.objects.count() == documents


def test_d133_script_de_mise_en_page_integre_au_document_imprime(bilan):
    """Le PDF est produit depuis un fichier local : le script est dans le document, avec
    la hauteur utile de la page, deux pages au plus et le plancher de 8 pt."""
    html = rendu.html_crbo(bilan)
    assert "crbo-mesure" in html and "<script src=" not in html
    page = rendu.dimensions_page()
    assert f'data-hauteur-utile-mm="{page["hauteur_utile"]}"' in html
    assert 'data-pages-max="2"' in html
    assert rendu.TAILLE_TEXTE_PT == 10  # texte du modèle
    assert float(page["echelle_min"]) * rendu.TAILLE_TEXTE_PT == pytest.approx(8, abs=0.01)
    ecran = rendu.html_crbo(bilan, ecran=True)
    assert '<script src="/static/bilans/crbo_deux_pages.js"' in ecran
    assert rendu.MESSAGE_DEPASSEMENT in ecran
