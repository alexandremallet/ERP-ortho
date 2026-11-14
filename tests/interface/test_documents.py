"""Écran « Messages » dans un vrai navigateur (1440 × 960 et 960 × 1440) : modifier le corps
d'une relance, voir l'aperçu changer sans rien enregistrer, insérer une variable par son
bouton, enregistrer, recharger ; demander « Plus courtois » (réponse simulée, aucun
réseau), « Utiliser ce texte », enregistrer ; pas de débordement ni de cible trop petite.
Captures dans ``sorties/`` (données fictives).

Le lien du menu « Plus » n'est pas dans templates/base.html (autre chantier) : les tests
ouvrent l'adresse de l'écran directement."""
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import attendre_htmx, attendre_reponse

pytestmark = pytest.mark.interface

SORTIES = Path(__file__).resolve().parents[2] / "sorties"
CODE = "relances.relance_1"
REFERENCE = "EXEMPLE Paul – 2026-0000"


def _controles_tactiles(page):
    from .tactile import cibles_trop_petites, champs_sans_libelle, defilement_horizontal

    assert defilement_horizontal(page) == 0
    assert champs_sans_libelle(page) == []
    petites = [c for c in cibles_trop_petites(page, 44) if "arbre" not in c]
    assert petites == [], petites


def _corps(page):
    return page.locator("#msg-corps_relance_1")


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_modifier_voir_l_apercu_inserer_enregistrer(nouvelle_page, url, largeur, hauteur):
    from apps.documents.models import Envoi
    from apps.relances.models import ParametresRelances

    avant = ParametresRelances.charger().corps_relance_1
    envois = Envoi.objects.count()
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url(f"/envois/messages/{CODE}/"))
    expect(page.get_by_role("heading", name="Messages", exact=True)).to_be_visible()
    apercu = page.locator("#apercu")
    expect(apercu).to_contain_text(REFERENCE)
    liste = page.locator(".messages-liste-repliable")
    if largeur < hauteur:
        # Portrait : liste repliée, texte puis aperçu l'un sous l'autre.
        expect(liste).not_to_have_attribute("open", "")
        texte_bas = _corps(page).bounding_box()
        assert apercu.bounding_box()["y"] > texte_bas["y"]
        liste.locator("summary").tap()
        expect(liste.get_by_role("link", name="Deuxième relance")).to_be_visible()
        liste.locator("summary").tap()
    else:
        # Paysage : la liste, le texte et l'aperçu côte à côte.
        expect(liste.get_by_role("link", name="Deuxième relance")).to_be_visible()
        assert apercu.bounding_box()["x"] > _corps(page).bounding_box()["x"]
    _controles_tactiles(page)

    # Taper un texte : l'aperçu change, rien n'est enregistré.
    nouveau = avant.replace("Sauf erreur de ma part", "Sauf erreur de ma part (texte fictif)")
    with attendre_reponse(page, "/apercu/"):
        _corps(page).fill(nouveau)
    expect(apercu).to_contain_text("Sauf erreur de ma part (texte fictif), la facture "
                                   + REFERENCE)
    expect(page.locator("#messages-generaux")).to_contain_text(
        "Modifications pas encore enregistrées")
    assert ParametresRelances.charger().corps_relance_1 == avant

    # Insérer une variable par son bouton, à l'endroit du curseur (ici : la fin).
    _corps(page).press("Control+End")
    with attendre_reponse(page, "/apercu/"):
        page.locator("#bloc-msg-corps_relance_1").get_by_role(
            "button", name="{numero}", exact=True).tap()
    expect(_corps(page)).to_have_value(nouveau + "{numero}")
    assert apercu.locator(".apercu-corps").inner_text().rstrip().endswith("2026-0000")
    assert "{numero}" not in apercu.locator(".apercu-corps").inner_text()

    # Enregistrer, puis recharger : le texte est gardé.
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer", exact=True).tap()
    expect(page.locator(".messages")).to_contain_text("Message enregistré.")
    assert ParametresRelances.charger().corps_relance_1 == nouveau + "{numero}"
    page.reload()
    expect(_corps(page)).to_have_value(nouveau + "{numero}")
    expect(page.locator("#messages-generaux")).to_contain_text(
        "Textes identiques à ceux enregistrés")
    _controles_tactiles(page)
    assert Envoi.objects.count() == envois  # cet écran n'envoie rien

    SORTIES.mkdir(exist_ok=True)
    nom = "paysage" if largeur > hauteur else "portrait"
    page.screenshot(path=str(SORTIES / f"messages-{nom}.png"), full_page=False)


def test_variable_inconnue_signalee(page, url):
    page.goto(url(f"/envois/messages/{CODE}/"))
    objet = page.locator("#msg-objet_relance_1")
    with attendre_reponse(page, "/apercu/"):
        objet.fill("Rappel {reference} {patient}")
    expect(page.locator("#etat-msg-objet_relance_1")).to_contain_text(
        "La variable {patient} n'existe pas dans ce texte.")
    expect(page.locator("#apercu")).to_contain_text("Aperçu impossible")
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer", exact=True).tap()
    expect(page.locator(".messages-colonne-texte")).to_contain_text("Rien n'est enregistré")
    expect(objet).to_have_value("Rappel {reference} {patient}")


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_assistant_plus_courtois(nouvelle_page, url, largeur, hauteur):
    from apps.assistant import essais, services
    from apps.documents import reformulation
    from apps.relances.models import ParametresRelances

    essais.allumer()
    avant = ParametresRelances.charger().corps_relance_1
    courtois = avant.replace("Avec mes remerciements,", "Avec mes sincères remerciements,")
    assert courtois != avant
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url(f"/envois/messages/{CODE}/"))
    bloc = page.locator("#bloc-msg-corps_relance_1")
    bloc.locator(".message-reformuler summary").tap()
    with attendre_reponse(page, "/reformuler/"):
        bloc.get_by_role("button", name="Plus courtois").tap()
    expect(bloc.locator(".message-attente")).to_contain_text(
        "L'assistant prépare une version « Plus courtois »")
    _controles_tactiles(page)

    # Le travailleur de l'assistant, simulé : la réponse arrive pendant que l'écran attend.
    with essais.reponses_simulees({reformulation.CODE: {"texte": courtois}}):
        assert services.traiter_file() == 1
    proposition = bloc.locator(".message-proposition")
    expect(proposition).to_be_visible(timeout=15_000)
    expect(proposition).to_contain_text("Avec mes sincères remerciements,")
    expect(bloc.locator(".message-attente")).to_have_count(0)
    proposition.locator(".message-proposition-apercu summary").tap()
    expect(proposition.locator(".message-proposition-apercu")).to_contain_text(REFERENCE)
    _controles_tactiles(page)
    if largeur > hauteur:
        SORTIES.mkdir(exist_ok=True)
        proposition.scroll_into_view_if_needed()
        page.screenshot(path=str(SORTIES / "messages-proposition.png"), full_page=False)

    # « Utiliser ce texte » : dans le champ, pas enregistré.
    with attendre_reponse(page, "/utiliser/"):
        proposition.get_by_role("button", name="Utiliser ce texte").tap()
    expect(_corps(page)).to_have_value(courtois)
    expect(page.locator(".messages-colonne-texte")).to_contain_text("Rien n'est encore "
                                                                     "enregistré")
    expect(page.locator("#apercu")).to_contain_text("Avec mes sincères remerciements,")
    expect(page.locator(".message-proposition")).to_have_count(0)
    attendre_htmx(page)
    assert ParametresRelances.charger().corps_relance_1 == avant

    # « Enregistrer » : c'est là seulement que le texte change.
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer", exact=True).tap()
    expect(page.locator(".messages")).to_contain_text("Message enregistré.")
    assert ParametresRelances.charger().corps_relance_1 == courtois
    _controles_tactiles(page)
