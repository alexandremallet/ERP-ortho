"""Écran « Messages » : texte personnalisé pour un établissement (décision D100, retours
du 22/11/2026), dans un vrai navigateur (1440 × 960, thème sombre). Choisir
« Pour un établissement… », chercher au fil de la frappe, toucher le résultat, modifier le
texte (« Sera personnalisé… »), enregistrer ; voir ce qui est hérité et ce qui est
personnalisé, puis la liste « Déjà personnalisés » au niveau du modèle par défaut ;
revenir au modèle par défaut. Pas de débordement ni de cible trop petite. Captures dans
``sorties/retours-2211/`` (données fictives du jeu de démonstration)."""
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import attendre_reponse

pytestmark = pytest.mark.interface

SORTIES = Path(__file__).resolve().parents[2] / "sorties" / "retours-2211"
CODE = "relances.relance_1"


def _capture(page, nom: str) -> None:
    SORTIES.mkdir(parents=True, exist_ok=True)
    page.evaluate("() => window.scrollTo(0, 0)")
    page.screenshot(path=str(SORTIES / f"{nom}.png"), full_page=False)


def _controles_tactiles(page):
    from .tactile import cibles_trop_petites, champs_sans_libelle, defilement_horizontal

    assert defilement_horizontal(page) == 0
    assert champs_sans_libelle(page) == []
    petites = [c for c in cibles_trop_petites(page, 44) if "arbre" not in c]
    assert petites == [], petites


def test_personnaliser_un_message_pour_un_etablissement(nouvelle_page, url):
    from apps.documents.models import Envoi, TextePersonnalise
    from apps.referentiels.models import Lieu
    from apps.relances.models import ParametresRelances

    lieu = Lieu.objects.actifs().exclude(type="domicile").order_by("nom_affichage").first()
    defaut = ParametresRelances.charger().corps_relance_1
    envois = Envoi.objects.count()
    page = nouvelle_page(viewport={"width": 1440, "height": 960})
    page.goto(url(f"/envois/messages/{CODE}/"))
    niveau = page.locator(".messages-niveau")
    expect(niveau).to_contain_text("Pour qui est ce texte ?")

    # Pour un établissement… : recherche au fil de la frappe, au doigt.
    niveau.get_by_text("Pour un établissement…").tap()
    mot = lieu.nom_affichage.split()[-1][:5]
    with attendre_reponse(page, "/chercher/", methode="GET"):
        page.locator("#niveau-q-lieu").fill(mot)
    resultat = page.locator("#niveau-resultats-lieu").get_by_role(
        "link", name=lieu.nom_affichage)
    expect(resultat.first).to_be_visible()
    _controles_tactiles(page)
    _capture(page, "messages-personnalises-1-recherche")
    with page.expect_navigation():
        resultat.first.tap()

    expect(page.locator(".messages-niveau-entete")).to_contain_text(
        f"Texte personnalisé pour l'établissement « {lieu.nom_affichage} »")
    expect(page.locator("#etat-msg-corps_relance_1")).to_contain_text(
        "Suit le modèle par défaut")
    nouveau = defaut.replace("Sauf erreur de ma part",
                             "Sauf erreur de ma part (texte fictif de l'établissement)")
    with attendre_reponse(page, "/apercu/"):
        page.locator("#msg-corps_relance_1").fill(nouveau)
    expect(page.locator("#etat-msg-corps_relance_1")).to_contain_text("Sera personnalisé")
    expect(page.locator("#apercu")).to_contain_text("texte fictif de l'établissement")
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer", exact=True).tap()
    expect(page.locator(".messages")).to_contain_text("Texte enregistré pour l'établissement")
    expect(page.locator("#etat-msg-corps_relance_1")).to_contain_text("Personnalisé pour")
    expect(page.locator("#etat-msg-objet_relance_1")).to_contain_text(
        "Suit le modèle par défaut")
    assert TextePersonnalise.objects.actifs().filter(lieu=lieu).count() == 1
    assert ParametresRelances.charger().corps_relance_1 == defaut
    _controles_tactiles(page)
    _capture(page, "messages-personnalises-2-etablissement")

    # Modèle par défaut : inchangé, et la liste des établissements personnalisés.
    with page.expect_navigation():
        niveau.get_by_role("link", name="Modèle par défaut").tap()
    expect(page.locator("#msg-corps_relance_1")).to_have_value(defaut)
    existants = page.locator(".niveau-existants")
    existants.locator("summary").tap()
    expect(existants).to_contain_text(lieu.nom_affichage)
    expect(existants).to_contain_text("dont celui-ci")
    _controles_tactiles(page)
    _capture(page, "messages-personnalises-3-liste")

    # Revenir au modèle par défaut pour ce texte : archivé, pas supprimé.
    with page.expect_navigation():
        existants.get_by_role("link", name=lieu.nom_affichage).tap()
    with page.expect_navigation():
        page.get_by_role("button", name="Revenir au modèle par défaut pour ce texte").tap()
    expect(page.locator(".messages")).to_contain_text("suit de nouveau le modèle par défaut")
    assert not TextePersonnalise.objects.actifs().filter(lieu=lieu).exists()
    assert TextePersonnalise.objects.filter(lieu=lieu).count() == 1
    assert Envoi.objects.count() == envois  # cet écran n'envoie rien
