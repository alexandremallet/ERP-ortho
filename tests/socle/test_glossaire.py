"""Glossaire, balise {% terme %} et page Lexique (proposition A)."""
import re
from pathlib import Path

import pytest
from django.template import Context, Template

from apps.socle import glossaire

RACINE = Path(__file__).resolve().parents[2]
SIGLE = re.compile(r"\b[A-ZÉÈ]{2,}\b")
BALISE = re.compile(r"""\{%\s*terme\s+["']([^"']+)["']\s*%\}""")

OBLIGATOIRES = (
    "ald", "ticket_moderateur", "part_obligatoire", "circuit", "circuit_a", "circuit_b",
    "circuit_c", "circuit_d", "circuit_e", "circuit_f", "ik", "if", "ifd", "ifn", "ifs", "amo",
    "cotation", "bilan_initial", "bilan_renouvellement", "crbo", "dotation_globale",
    "entite_facturation", "payeur", "mesure_protection", "attestation_droits", "carte_vitale",
    "feuille_soins", "scor", "ordonnance_regularisation", "a_domicile", "rapprochement",
    "remise_cheques", "creance", "relance", "mise_en_demeure", "rpps", "adeli", "apicrypt",
    "mssante", "dmp", "soins2000",
)


def test_les_termes_demandes_existent():
    manquants = [c for c in OBLIGATOIRES if glossaire.terme(c) is None]
    assert not manquants


@pytest.mark.parametrize("fiche", glossaire.tous(), ids=lambda t: t.code)
def test_chaque_fiche_est_complete_et_courte(fiche):
    assert fiche.code == fiche.code.lower() and re.fullmatch(r"[a-z0-9_]+", fiche.code)
    assert fiche.libelle.strip() and fiche.explication.strip()
    assert fiche.explication.endswith(".")
    # Une ou deux phrases (trois au plus quand une énumération s'y glisse), en mots simples.
    assert len(re.findall(r"[.!?](?:\s|$)", fiche.explication)) <= 3
    assert len(fiche.explication) <= 330
    assert fiche.court and len(fiche.court) <= len(fiche.libelle)


@pytest.mark.parametrize("fiche", glossaire.tous(), ids=lambda t: t.code)
def test_les_montants_ne_sont_que_des_exemples(fiche):
    assert "€" not in fiche.explication, "un montant ne figure que dans l'exemple"
    if "€" in fiche.exemple:
        assert fiche.exemple.startswith("Par exemple")


def test_chaque_sigle_employe_a_sa_fiche():
    definis = set()
    for fiche in glossaire.tous():
        definis.update(SIGLE.findall(fiche.libelle))
    inconnus = {}
    for fiche in glossaire.tous():
        for sigle in SIGLE.findall(fiche.explication + " " + fiche.exemple):
            if sigle not in definis:
                inconnus.setdefault(fiche.code, set()).add(sigle)
    assert not inconnus, f"Sigles sans fiche : {inconnus}"


def test_tous_les_codes_des_gabarits_existent():
    inconnus = []
    for gabarit in (RACINE / "templates").rglob("*.html"):
        for code in BALISE.findall(gabarit.read_text(encoding="utf-8")):
            if glossaire.terme(code) is None:
                inconnus.append(f"{gabarit.relative_to(RACINE)} : {code}")
    assert not inconnus, "Codes absents du glossaire :\n" + "\n".join(inconnus)


def test_la_balise_est_posee_dans_les_gabarits_du_socle():
    poses = set()
    for gabarit in (RACINE / "templates" / "socle").rglob("*.html"):
        poses.update(BALISE.findall(gabarit.read_text(encoding="utf-8")))
    assert {"reste_du", "part_obligatoire", "anciennete"} <= poses


def test_recherche_sans_accents_ni_majuscules():
    assert "ticket_moderateur" in {t.code for t in glossaire.chercher("MODERATEUR")}
    assert "creance" in {t.code for t in glossaire.chercher("créance")}
    assert glossaire.chercher("mot-introuvable-fictif") == []
    assert len(glossaire.chercher("  ")) == len(glossaire.GLOSSAIRE)


# --- Balise --------------------------------------------------------------------------------


def rendre(source):
    return Template("{% load glossaire %}" + source).render(Context({}))


@pytest.mark.django_db
def test_balise_rend_un_bouton_accessible_et_sa_bulle():
    html = rendre('<h2>Titre {% terme "ald" %}</h2>')
    assert '<button type="button" class="terme-bouton"' in html
    assert 'aria-expanded="false"' in html
    assert 'aria-label="Explication : ALD"' in html
    identifiant = re.search(r'aria-controls="([^"]+)"', html).group(1)
    assert f'id="{identifiant}"' in html
    assert "remboursés à 100 %" in html
    assert 'href="/lexique/#terme-ald"' in html
    # Éléments « en ligne » seulement : valide dans un titre.
    assert "<div" not in html and "<details" not in html and "<p" not in html
    assert 'style="' not in html and "<script" not in html


@pytest.mark.django_db
def test_deux_balises_ont_des_identifiants_differents():
    html = rendre('{% terme "ik" %}{% terme "ik" %}')
    ids = re.findall(r'aria-controls="([^"]+)"', html)
    assert len(ids) == 2 and ids[0] != ids[1]


def test_code_inconnu_ne_rend_rien():
    assert rendre('<span>{% terme "code_inconnu_fictif" %}</span>') == "<span></span>"


# --- Page Lexique ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_lexique_liste_tout(connecte):
    page = connecte.get("/lexique/").content.decode()
    assert page.count('class="lexique-entree"') == len(glossaire.GLOSSAIRE)
    assert " hidden>" not in page.split('id="liste-lexique"')[1].split("</dl>")[0]
    assert 'data-filtre-lexique="#liste-lexique"' in page
    assert 'id="terme-ticket_moderateur"' in page


@pytest.mark.django_db
def test_lexique_recherche_sans_javascript(connecte):
    page = connecte.get("/lexique/?q=Relance").content.decode()
    liste = page.split('id="liste-lexique"')[1].split("</dl>")[0]
    visibles = re.findall(r'id="terme-([a-z0-9_]+)" data-recherche="[^"]*">', liste)
    assert "relance" in visibles and "ald" not in visibles
    assert page.count('class="lexique-entree"') == len(glossaire.GLOSSAIRE)
    vide = connecte.get("/lexique/?q=introuvable-fictif").content.decode()
    assert '<p class="vide" id="lexique-vide">' in vide
