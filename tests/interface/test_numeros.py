"""« Autres numéros » d'une fiche (décision D124 du 22/11/2026), dans un vrai navigateur, au
doigt : ajouter puis retirer un numéro sur une fiche contact sans la quitter, en paysage
(1440 × 960) et en portrait (960 × 1440) ; captures (thème sombre) d'une fiche contact et
d'une fiche de lieu à trois numéros dans ``sorties/retours-2211/``.

Les champs se ciblent par identifiant : la dictée ajoute un bouton micro à côté des champs
de texte. Données fictives du jeu de démonstration.
"""
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import attendre_reponse
from .tactile import defilement_horizontal

pytestmark = pytest.mark.interface

CAPTURES = Path(__file__).resolve().parents[2] / "sorties" / "retours-2211"
NUMERO = "01 00 00 00 71"


def _cibles_trop_petites(bloc) -> list[str]:
    trop_petites = []
    cibles = bloc.locator("a.bouton:visible, button:visible, input:visible, select:visible")
    for i in range(cibles.count()):
        boite = cibles.nth(i).bounding_box()
        if boite and (boite["width"] < 44 or boite["height"] < 44):
            trop_petites.append(f"{cibles.nth(i).evaluate('e => e.outerHTML')[:80]} {boite}")
    return trop_petites


def _dans_l_ecran(page, locator):
    boite = locator.bounding_box()
    assert boite is not None
    assert boite["x"] >= 0 and boite["x"] + boite["width"] <= page.viewport_size["width"] + 1


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_ajouter_puis_retirer_un_numero_sur_une_fiche_contact(nouvelle_page, url, largeur,
                                                             hauteur):
    from apps.referentiels.models import Contact, NumeroTelephone

    contact = (Contact.objects.filter(archive_le__isnull=True).exclude(type="medecin")
               .order_by("pk").first())
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    ident = f"numeros-contact-{contact.pk}"
    bloc = page.locator(f"#{ident}")
    bloc.scroll_into_view_if_needed()
    expect(bloc.get_by_role("heading", name="Autres numéros")).to_be_visible()
    expect(bloc.locator(".numero-ligne")).to_have_count(0)

    champ = page.locator(f"#{ident}-numero")
    champ.tap()
    champ.fill("+33 1 00 00 00 71")
    page.locator(f"#{ident}-note").fill("accueil de nuit")
    with attendre_reponse(page, f"/dossiers/contact/{contact.pk}/numeros/ajouter/"):
        bloc.get_by_role("button", name="Ajouter ce numéro", exact=True).tap()
    ligne = page.locator(f"#{ident} .numero-ligne")
    expect(ligne).to_have_count(1)
    expect(ligne).to_contain_text(NUMERO)
    expect(ligne).to_contain_text("accueil de nuit")
    expect(ligne.get_by_role("link", name=f"Appeler le {NUMERO}")).to_have_attribute(
        "href", "tel:0100000071")
    expect(page.locator(f"#{ident} .numeros-message")).to_contain_text(f"Numéro {NUMERO} ajouté.")
    expect(page.locator(f"#{ident}-numero")).to_have_value("")
    assert _cibles_trop_petites(page.locator(f"#{ident}")) == []
    assert defilement_horizontal(page) == 0
    _dans_l_ecran(page, page.locator(f"#{ident}"))
    autre = NumeroTelephone.objects.get(contact=contact)
    assert autre.numero == NUMERO and autre.archive_le is None

    with attendre_reponse(page, f"/dossiers/numeros/{autre.pk}/retirer/"):
        ligne.get_by_role("button", name=f"Retirer le {NUMERO}").tap()
    expect(page.locator(f"#{ident} .numero-ligne")).to_have_count(0)
    message = page.locator(f"#{ident} .numeros-message")
    expect(message).to_contain_text("retiré de la fiche")
    expect(message.get_by_role("button", name="Remettre ce numéro")).to_be_visible()
    autre.refresh_from_db()
    assert autre.archive_le is not None                       # archivé, pas supprimé
    assert _cibles_trop_petites(page.locator(f"#{ident}")) == []

    # Rechargement : toujours retiré.
    page.reload()
    expect(page.locator(f"#{ident} .numero-ligne")).to_have_count(0)


def test_numero_en_double_refuse_avec_un_message_simple(page, url):
    from apps.referentiels import telephones
    from apps.referentiels.models import Contact

    contact = (Contact.objects.filter(archive_le__isnull=True).exclude(type="medecin")
               .order_by("pk").first())
    telephones.ajouter(contact, NUMERO)
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    ident = f"numeros-contact-{contact.pk}"
    page.locator(f"#{ident}-numero").fill("0100000071")
    with attendre_reponse(page, "/numeros/ajouter/"):
        page.locator(f"#{ident}").get_by_role("button", name="Ajouter ce numéro",
                                              exact=True).tap()
    expect(page.locator(f"#{ident} .numeros-erreur")).to_contain_text("déjà sur la fiche")
    expect(page.locator(f"#{ident} .numero-ligne")).to_have_count(1)


def _capture(page, locator, nom: str) -> None:
    CAPTURES.mkdir(parents=True, exist_ok=True)
    locator.scroll_into_view_if_needed()
    page.screenshot(path=str(CAPTURES / f"{nom}.png"), full_page=False)
    locator.screenshot(path=str(CAPTURES / f"{nom}-bloc.png"))


def test_captures_fiches_a_trois_numeros(nouvelle_page, url):
    """Fiche contact et fiche de lieu à trois numéros (principal + deux autres), thème
    sombre, 1440 × 960."""
    from apps.referentiels import telephones
    from apps.referentiels.models import Contact, Lieu

    contact = (Contact.objects.filter(archive_le__isnull=True, type="idec").order_by("pk")
               .first() or Contact.objects.filter(archive_le__isnull=True).order_by("pk").first())
    if not contact.telephone_fixe:
        contact.telephone_fixe = "01 00 00 00 72"
        contact.save()
    telephones.ajouter(contact, "01 00 00 00 73", note="accueil de nuit")
    telephones.ajouter(contact, "06 00 00 00 74", note="ligne directe")
    lieu = Lieu.objects.filter(archive_le__isnull=True).exclude(type="domicile").order_by(
        "pk").first()
    if not lieu.telephone:
        lieu.telephone = "01 00 00 00 75"
        lieu.save()
    telephones.ajouter(lieu, "01 00 00 00 76", note="infirmerie")
    telephones.ajouter(lieu, "06 00 00 00 77", sorte="portable", note="cadre de santé")

    page = nouvelle_page(viewport={"width": 1440, "height": 960})
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    assert page.evaluate("document.documentElement.getAttribute('data-theme')") != "clair"
    bloc = page.locator(f"#numeros-contact-{contact.pk}")
    expect(bloc.locator(".numero-ligne")).to_have_count(2)
    section = page.locator("section.groupe-champs", has=bloc)
    expect(section.locator(".appels a.bouton").first).to_be_visible()
    assert _cibles_trop_petites(bloc) == []
    _capture(page, section, "numeros-fiche-contact-sombre")

    page.goto(url(f"/dossiers/lieux/{lieu.pk}/"))
    bloc = page.locator(f"#numeros-lieu-{lieu.pk}")
    expect(bloc.locator(".numero-ligne")).to_have_count(2)
    expect(page.get_by_role("link", name=f"Appeler {lieu.telephone}")).to_be_visible()
    assert _cibles_trop_petites(bloc) == []
    assert defilement_horizontal(page) == 0
    _capture(page, page.locator("section.groupe-champs", has=bloc), "numeros-fiche-lieu-sombre")
