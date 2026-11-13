"""Socle dans un vrai navigateur : statiques, connexion, menu « Plus », arborescence
rétractable, édition en ligne des paramètres, verrouillage manuel et par minuteur."""
import re

import pytest
from playwright.sync_api import expect

from .conftest import MOT_DE_PASSE, NOM_COMPTE
from .outils import attendre_edition, champ_bloc

pytestmark = pytest.mark.interface


def test_statiques_servis_css_et_htmx_actifs(page, url):
    page.goto(url("/"))
    assert page.evaluate("typeof window.htmx") == "object"
    feuilles = page.evaluate(
        "Array.from(document.styleSheets).map(s => [s.href, s.cssRules.length])")
    assert len(feuilles) >= 2
    for href, regles in feuilles:
        assert regles > 0, f"Feuille vide ou non chargée : {href}"


def test_connexion_par_le_formulaire_et_retour_a_la_page_demandee(page_anonyme, url):
    page = page_anonyme
    page.goto(url("/parametres/"))
    expect(page).to_have_url(re.compile(r"/connexion/\?next=%2Fparametres%2F"))
    page.get_by_label("Nom d’utilisateur").or_(page.get_by_label("Nom d'utilisateur")).fill(
        NOM_COMPTE)
    page.get_by_label("Mot de passe").fill(MOT_DE_PASSE)
    with page.expect_navigation():
        page.get_by_role("button", name="Se connecter").tap()
    expect(page).to_have_url(re.compile(r"/parametres/$"))
    expect(page.get_by_role("heading", name="Paramètres du cabinet")).to_be_visible()


def test_mauvais_mot_de_passe_refuse_avec_message(page_anonyme, url):
    page = page_anonyme
    page.goto(url("/connexion/"))
    page.locator("input[name=username]").fill(NOM_COMPTE)
    page.locator("input[name=password]").fill("pas-le-bon-mot-de-passe")
    with page.expect_navigation():
        page.get_by_role("button", name="Se connecter").tap()
    expect(page).to_have_url(re.compile(r"/connexion/"))
    expect(page.locator(".erreurs")).to_be_visible()
    expect(page.locator(".erreurs")).not_to_be_empty()
    # Le mot de passe saisi n'est jamais réaffiché.
    assert page.locator("input[name=password]").input_value() == ""
    page.goto(url("/"))
    expect(page).to_have_url(re.compile(r"/connexion/"))


@pytest.mark.parametrize("lien, titre", [
    ("Contacts", "Contacts"),
    ("Paramètres", "Paramètres du cabinet"),
    ("Journal", "Journal"),
    ("Sauvegarde", "Sauvegarde"),
    ("Créances et encaissements", "Créances"),
])
def test_menu_plus_ouvre_et_mene_aux_ecrans(page, url, lien, titre):
    page.goto(url("/"))
    menu = page.locator("details.menu-plus")
    liens = menu.locator(".menu-plus-liens")
    expect(liens).to_be_hidden()
    menu.locator("summary").tap()
    expect(liens).to_be_visible()
    with page.expect_navigation():
        liens.get_by_role("link", name=lien, exact=True).tap()
    expect(page.get_by_role("heading", level=1).first).to_contain_text(titre)


def test_bouton_dossiers_replie_l_arborescence_et_s_en_souvient(page, url):
    page.goto(url("/"))
    arbre = page.locator("#arbre")
    bouton = page.locator("#bouton-arbre")
    expect(arbre).to_be_visible()
    expect(bouton).to_have_attribute("aria-expanded", "true")
    bouton.tap()
    expect(arbre).to_be_hidden()
    expect(bouton).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(arbre).to_be_hidden()
    expect(bouton).to_have_attribute("aria-expanded", "false")
    bouton.tap()
    expect(arbre).to_be_visible()
    page.reload()
    expect(arbre).to_be_visible()


def test_parametres_edition_en_ligne_a_la_perte_de_focus(page, url):
    page.goto(url("/parametres/"))
    ville = page.get_by_label("Ville", exact=True)
    bloc = champ_bloc(ville)
    ville.fill("Villefictive-sur-Test")
    expect(bloc).not_to_have_class(re.compile(r"champ-ok"))  # rien tant que le focus reste
    with attendre_edition(page):
        ville.press("Tab")
    bloc = page.locator("#champ-socle-parametrescabinet-1-ville")
    expect(bloc).to_have_class(re.compile(r"champ-ok"))
    expect(bloc.locator(".etat")).to_have_text("Enregistré ✓")
    page.reload()
    expect(page.get_by_label("Ville", exact=True)).to_have_value("Villefictive-sur-Test")


def test_parametres_valeur_invalide_message_et_saisie_conservee(page, url):
    page.goto(url("/parametres/"))
    champ = page.get_by_label(re.compile(r"Verrouillage après inactivité"))
    champ.fill("500")
    with attendre_edition(page) as info:
        champ.press("Tab")
    assert info.value.status == 422
    bloc = page.locator("#champ-socle-parametrescabinet-1-verrouillage_minutes")
    expect(bloc).to_have_class(re.compile(r"champ-erreur"))
    expect(bloc.locator(".erreurs")).to_be_visible()
    expect(bloc.locator(".etat")).to_have_text("Non enregistré")
    expect(page.get_by_label(re.compile(r"Verrouillage après inactivité"))).to_have_value("500")
    page.reload()
    expect(page.get_by_label(re.compile(r"Verrouillage après inactivité"))).to_have_value("15")


def test_parametres_champ_important_vide_en_gris(page, url):
    page.goto(url("/parametres/"))
    rpps = page.get_by_label(re.compile(r"RPPS"))
    bloc = champ_bloc(rpps)
    expect(bloc).to_have_class(re.compile(r"champ-vide-important"))
    expect(bloc.locator(".etat")).to_have_text("À renseigner")
    rpps.fill("10000000000")
    with attendre_edition(page):
        rpps.press("Tab")
    bloc = page.locator("#champ-socle-parametrescabinet-1-numero_rpps")
    expect(bloc).not_to_have_class(re.compile(r"champ-vide-important"))


def test_verrouillage_manuel_puis_deverrouillage_ramene_a_la_page(page, url):
    page.goto(url("/journal/"))
    with page.expect_navigation():
        page.get_by_role("button", name="Verrouiller").tap()
    expect(page).to_have_url(re.compile(r"/verrouille/\?next=%2Fjournal%2F"))
    expect(page.get_by_role("heading", name="Session verrouillée")).to_be_visible()
    # Toute page mène à l'écran de verrouillage tant que la session est verrouillée.
    page.goto(url("/parametres/"))
    expect(page).to_have_url(re.compile(r"/verrouille/"))
    page.goto(url("/journal/"))
    page.get_by_label("Mot de passe").fill("pas-le-bon")
    with page.expect_navigation():
        page.get_by_role("button", name="Déverrouiller").tap()
    expect(page.locator(".erreurs")).to_be_visible()
    page.get_by_label("Mot de passe").fill(MOT_DE_PASSE)
    with page.expect_navigation():
        page.get_by_role("button", name="Déverrouiller").tap()
    expect(page).to_have_url(re.compile(r"/journal/$"))


def test_minuteur_verrouille_l_ecran_apres_inactivite(page, url):
    page.clock.install()
    page.goto(url("/parametres/"))
    minutes = int(page.locator("body").get_attribute("data-verrouillage-minutes"))
    assert minutes == 15
    # Une saisie longue envoie un signal d'activité au serveur, au plus une fois par minute.
    page.get_by_label("Ville", exact=True).focus()
    page.keyboard.type("x")
    with page.expect_request(lambda r: r.url.endswith("/activite/") and r.method == "POST"):
        page.clock.run_for(75_000)
    # Puis plus rien : l'écran se verrouille de lui-même au bout du délai.
    with page.expect_navigation(url=re.compile(r"/verrouille/")):
        page.clock.run_for(minutes * 60_000 + 30_000)
    expect(page.get_by_role("heading", name="Session verrouillée")).to_be_visible()
