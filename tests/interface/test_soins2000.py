"""Soins 2000 dans un vrai navigateur : boutons « Copier » (presse-papiers réel),
« Facturé dans Soins 2000 », « Rejeté » avec motif obligatoire, note libre."""
import re

import pytest
from playwright.sync_api import expect

from .outils import attendre_edition

pytestmark = pytest.mark.interface


def _saisies_pretes():
    from apps.soins2000.models import SaisieSoins2000
    return list(SaisieSoins2000.objects.filter(statut="pret_a_facturer").order_by("pk"))


def test_fiche_de_saisie_copier_facturer_et_note(nouvelle_page, url):
    page = nouvelle_page(permissions=["clipboard-read", "clipboard-write"])
    saisie = _saisies_pretes()[0]
    page.goto(url(f"/soins2000/actes/{saisie.acte_id}/"))
    valeurs = page.locator("[data-valeur]:has([data-copier])")
    n = valeurs.count()
    assert n >= 5, f"Trop peu de valeurs à copier ({n})."
    for i in range(n):
        bloc = valeurs.nth(i)
        attendu = bloc.locator("[data-texte]").inner_text().strip()
        page.evaluate("navigator.clipboard.writeText('')")
        bloc.locator("[data-copier]").tap()
        expect(bloc.locator(".copie-etat")).to_have_text("copié")
        assert page.evaluate("navigator.clipboard.readText()") == attendu, \
            bloc.locator("dt").inner_text()

    note = page.locator(f"#ed-soins2000-saisiesoins2000-{saisie.pk}-note")
    note.fill("Note de travail fictive")
    with attendre_edition(page):
        note.press("Tab")
    expect(page.locator(f"#champ-soins2000-saisiesoins2000-{saisie.pk}-note")).to_have_class(
        re.compile("champ-ok"))

    with page.expect_navigation():
        page.get_by_role("button", name="Facturé dans Soins 2000").tap()
    saisie.refresh_from_db()
    assert saisie.statut == "facture"
    expect(page.locator("#statut-saisie")).to_have_text(saisie.get_statut_display())
    expect(page.locator(f"#ed-soins2000-saisiesoins2000-{saisie.pk}-note")).to_have_value(
        "Note de travail fictive")


def test_rejet_exige_un_motif(page, url):
    saisie = _saisies_pretes()[-1]
    page.goto(url(f"/soins2000/actes/{saisie.acte_id}/"))
    rejet = page.locator("form.s2000-rejet")
    motif = rejet.locator("textarea, input[type=text]").first
    rejet.get_by_role("button", name="Rejeté").tap()
    if not motif.evaluate("e => e.validationMessage"):
        expect(rejet.locator(".erreurs")).to_be_visible()
    saisie.refresh_from_db()
    assert saisie.statut == "pret_a_facturer"
    page.locator("form.s2000-rejet textarea, form.s2000-rejet input[type=text]").first.fill(
        "Rejet fictif : numéro de prescripteur")
    with page.expect_navigation():
        page.locator("form.s2000-rejet").get_by_role("button", name="Rejeté").tap()
    saisie.refresh_from_db()
    assert saisie.statut == "rejete"
    expect(page.locator(".s2000-suivi")).to_contain_text("Rejet fictif : numéro de prescripteur")


@pytest.mark.xfail(strict=True, reason=(
    "Défaut du socle (apps/socle/edition.py, vue_edition) : le fragment renvoyé après "
    "l'enregistrement est rendu sans le libellé ni l'aide passés à {% champ %} dans le "
    "gabarit ; « Note libre » devient « Note » et l'aide « aucune donnée clinique » "
    "disparaît. Même défaut pour toute édition en ligne générique avec libelle=/aide= "
    "(bilans, socle). Hors périmètre : à corriger dans apps/socle."))
def test_libelle_et_aide_de_l_ecran_conserves_apres_enregistrement(page, url):
    saisie = _saisies_pretes()[0]
    page.goto(url(f"/soins2000/actes/{saisie.acte_id}/"))
    bloc = page.locator(f"#champ-soins2000-saisiesoins2000-{saisie.pk}-note")
    expect(bloc.locator("label")).to_have_text("Note libre")
    expect(bloc.locator(".aide")).to_contain_text("aucune donnée clinique")
    note = page.locator(f"#ed-soins2000-saisiesoins2000-{saisie.pk}-note")
    note.fill("Note fictive")
    with attendre_edition(page):
        note.press("Tab")
    bloc = page.locator(f"#champ-soins2000-saisiesoins2000-{saisie.pk}-note")
    expect(bloc).to_have_class(re.compile("champ-ok"))
    expect(bloc.locator("label")).to_have_text("Note libre", timeout=2000)
    expect(bloc.locator(".aide")).to_contain_text("aucune donnée clinique", timeout=2000)
