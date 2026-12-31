"""Bouton « + » : créer une fiche sans quitter l'écran (décision D101), dans un vrai
navigateur, au doigt. Données fictives du jeu de démonstration.

- patient créé depuis l'ajout d'acte d'une visite, aussitôt choisi, puis l'acte ajouté ;
- médecin créé depuis l'écran d'ordonnance, aussitôt choisi, sans perdre la saisie en
  cours (page non rechargée) ;
- médecin destinataire créé depuis le bilan, choisi et enregistré par l'édition en ligne ;
- homonyme proposé, puis « Utiliser celui-ci » ;
- fenêtre fermée par « Annuler » et par Échap ; jamais hors de l'écran ;
- captures (thème sombre, 1440 × 960 et 960 × 1440) dans ``sorties/retours-2211/``.

Les champs de la fenêtre se ciblent par identifiant (« ajout-rapide-nom »…) : la dictée
ajoute un bouton micro à côté de chaque champ de texte.
"""
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import attendre_edition, attendre_htmx, attendre_reponse

pytestmark = pytest.mark.interface

LIEU = "Résidence fictive Les Tilleuls Bleus"
FENETRE = "#fenetre-ajout-rapide"
PLUS_PATIENT = "#ajout-acte .bouton-ajout-rapide[data-cible='#choix-patients']"
CAPTURES = Path(__file__).resolve().parents[2] / "sorties" / "retours-2211"


def _ouvrir_visite(page, url, jour="2026-11-12", lieu=LIEU):
    page.goto(url("/actes/visites/"))
    formulaire = page.locator("form", has=page.get_by_label("Lieu", exact=True)).filter(
        has=page.locator("input[type=date]")).first
    formulaire.locator("input[type=date]").fill(jour)
    formulaire.get_by_label("Lieu", exact=True).select_option(label=lieu)
    with page.expect_navigation():
        formulaire.locator("button[type=submit]").tap()
    expect(page).to_have_url(re.compile(r"/actes/visites/\d+/"))


def _ouvrir_fenetre(page, bouton):
    """Touche le « + » et attend le formulaire chargé dans la fenêtre."""
    with attendre_reponse(page, "/dossiers/ajout-rapide/", "GET"):
        bouton.tap()
    fenetre = page.locator(FENETRE)
    expect(fenetre).to_be_visible()
    expect(fenetre.locator("form")).to_have_count(1)
    return fenetre


def _entite_si_demandee(fenetre):
    """Site à plusieurs entités (D12) : la fenêtre demande l'entité dans le même geste."""
    entites = fenetre.locator("input[name=entite]")
    if entites.count():
        fenetre.locator("label.bouton-choix").first.tap()


def _valider(page, fenetre, libelle="Créer et choisir"):
    with attendre_reponse(page, "/dossiers/ajout-rapide/"):
        fenetre.get_by_role("button", name=libelle, exact=True).tap()


def _dans_l_ecran(page, selecteur=FENETRE):
    boite = page.locator(selecteur).bounding_box()
    largeur, hauteur = page.viewport_size["width"], page.viewport_size["height"]
    assert boite is not None
    assert boite["x"] >= 0 and boite["y"] >= 0, boite
    assert boite["x"] + boite["width"] <= largeur + 1, boite
    assert boite["y"] + boite["height"] <= hauteur + 1, boite


def _sans_chevauchement(page):
    """Ni le « + » ni les boutons de la fenêtre ne passent sous un micro de la dictée."""
    chevauchements = page.evaluate("""() => {
        const micros = [...document.querySelectorAll('.dictee-micro')]
          .map(m => m.getBoundingClientRect()).filter(r => r.width && r.height);
        const boutons = [...document.querySelectorAll('.bouton-ajout-rapide, #fenetre-ajout-rapide .bouton')]
          .map(b => b.getBoundingClientRect()).filter(r => r.width && r.height);
        let n = 0;
        for (const a of boutons) for (const m of micros) {
          if (a.left < m.right - 1 && m.left < a.right - 1 && a.top < m.bottom - 1 && m.top < a.bottom - 1) n++;
        }
        return n;
    }""")
    assert chevauchements == 0


# --- Patient créé depuis l'ajout d'acte d'une visite ---------------------------------------


def test_patient_cree_depuis_l_ajout_d_acte_puis_acte_ajoute(page, url):
    from apps.actes.models import Acte
    from apps.referentiels.models import Patient

    _ouvrir_visite(page, url)
    page.evaluate("window.__sans_rechargement = true")
    with attendre_reponse(page, "/patients/", "GET"):
        page.locator("#recherche-patient").fill("Nouvelfictif")
    plus = page.locator(PLUS_PATIENT)
    boite = plus.bounding_box()
    assert boite["width"] >= 44 and boite["height"] >= 44
    fenetre = _ouvrir_fenetre(page, plus)
    expect(fenetre.locator("#ajout-rapide-nom")).to_have_value("Nouvelfictif")
    expect(fenetre).to_contain_text(f"Lieu de vie : {LIEU}")
    fenetre.locator("#ajout-rapide-prenom").fill("Odile")
    fenetre.locator("#ajout-rapide-date_naissance").fill("1936-05-14")
    _entite_si_demandee(fenetre)
    _sans_chevauchement(page)
    _valider(page, fenetre)

    expect(page.locator(FENETRE)).to_be_hidden()
    patient = Patient.objects.get(nom="Nouvelfictif")
    assert patient.lieu_de_vie.nom_affichage == LIEU
    radio = page.locator(f"#choix-patients input[name=patient][value='{patient.pk}']")
    expect(radio).to_be_checked()
    expect(page.locator("#ajout-rapide-annonce")).to_have_text("Fiche créée et choisie.")
    assert page.evaluate("window.__sans_rechargement") is True  # page non rechargée

    # Décision D136 : premier bilan ou renouvellement, choisi à chaque ajout.
    page.locator("fieldset.ajout-acte-type label", has_text="Premier bilan").tap()
    with page.expect_navigation():
        page.get_by_role("button", name="Ajouter l'acte").tap()
    expect(page.locator("article.acte", has=page.locator("h2", has_text="NOUVELFICTIF Odile"))
           ).to_have_count(1)
    assert Acte.objects.filter(patient=patient).count() == 1


def test_homonyme_propose_puis_utiliser_celui_ci(page, url):
    from apps.referentiels.models import Patient

    _ouvrir_visite(page, url)
    existant = Patient.objects.get(nom__iexact="Simulard", prenom="Lucienne")
    avant = Patient.objects.count()
    fenetre = _ouvrir_fenetre(page, page.locator(PLUS_PATIENT))
    fenetre.locator("#ajout-rapide-nom").fill("Simulard")
    fenetre.locator("#ajout-rapide-prenom").fill("Lucienne")
    _entite_si_demandee(fenetre)
    _valider(page, fenetre)
    expect(fenetre).to_contain_text("Existe peut-être déjà")
    expect(fenetre.get_by_role("button", name="Créer quand même")).to_be_visible()
    _valider(page, fenetre, "Utiliser celui-ci")

    expect(page.locator(FENETRE)).to_be_hidden()
    expect(page.locator(f"#choix-patients input[name=patient][value='{existant.pk}']")
           ).to_be_checked()
    expect(page.locator("#ajout-rapide-annonce")).to_have_text("Fiche existante choisie.")
    assert Patient.objects.count() == avant


# --- Médecin créé depuis l'écran d'ordonnance ---------------------------------------------


def test_medecin_cree_depuis_l_ordonnance_sans_perdre_la_saisie(page, url):
    from apps.referentiels.models import Contact, TypeContact

    page.goto(url("/ordonnances/nouvelle/"))
    with attendre_reponse(page, "/ordonnances/patients/", "GET"):
        page.locator("#recherche-patient").fill("inventelin")
    with page.expect_navigation():
        page.locator("#patients-trouves a", has_text="INVENTELIN Gaston").tap()
    page.evaluate("window.__sans_rechargement = true")
    page.locator("#id_date_ordonnance").fill("2026-11-10")
    page.locator("#id_nomenclature_prevue").select_option(index=1)
    choix_nomenclature = page.locator("#id_nomenclature_prevue").input_value()

    plus = page.locator(".avec-ajout-rapide:has(#id_prescripteur) .bouton-ajout-rapide")
    fenetre = _ouvrir_fenetre(page, plus)
    expect(fenetre.get_by_role("heading", name="Nouveau médecin")).to_be_visible()
    fenetre.locator("#ajout-rapide-nom").fill("Docfictif")
    fenetre.locator("#ajout-rapide-prenom").fill("Jean")
    _valider(page, fenetre)

    expect(page.locator(FENETRE)).to_be_hidden()
    medecin = Contact.objects.get(nom="Docfictif")
    assert medecin.type == TypeContact.MEDECIN
    expect(page.locator("#id_prescripteur")).to_have_value(str(medecin.pk))
    expect(page.locator("#id_prescripteur option:checked")).to_have_text("DOCFICTIF Jean")
    # Rien de la saisie en cours n'est perdu.
    expect(page.locator("#id_date_ordonnance")).to_have_value("2026-11-10")
    expect(page.locator("#id_nomenclature_prevue")).to_have_value(choix_nomenclature)
    assert page.evaluate("window.__sans_rechargement") is True


# --- Contact (médecin destinataire) créé depuis le bilan -----------------------------------


def test_medecin_destinataire_cree_depuis_le_bilan(page, url):
    from apps.bilans.models import Bilan
    from apps.referentiels.models import Contact

    bilan = Bilan.objects.filter(statut="brouillon").order_by("pk").first()
    page.goto(url(f"/bilans/{bilan.pk}/"))
    plus = page.locator("#bloc-entete .bouton-ajout-rapide")
    fenetre = _ouvrir_fenetre(page, plus)
    fenetre.locator("#ajout-rapide-nom").fill("Destifictif")
    fenetre.locator("#ajout-rapide-prenom").fill("Claire")
    with attendre_edition(page):
        _valider(page, fenetre)
    medecin = Contact.objects.get(nom="Destifictif")
    controle = page.locator(f"#ed-bilans-bilan-{bilan.pk}-destinataire")
    expect(controle).to_have_value(str(medecin.pk))
    expect(page.locator(f"#champ-bilans-bilan-{bilan.pk}-destinataire")).to_have_class(
        re.compile("champ-ok"))
    assert Bilan.objects.get(pk=bilan.pk).destinataire_id == medecin.pk


# --- Fermer la fenêtre ----------------------------------------------------------------------


def test_fermer_par_annuler_et_par_echap(page, url):
    from apps.referentiels.models import Patient

    _ouvrir_visite(page, url)
    avant = Patient.objects.count()
    plus = page.locator(PLUS_PATIENT)

    fenetre = _ouvrir_fenetre(page, plus)
    fenetre.locator("#ajout-rapide-nom").fill("Abandonfictif")
    _dans_l_ecran(page)
    fenetre.get_by_role("button", name="Annuler").tap()
    expect(page.locator(FENETRE)).to_be_hidden()
    expect(plus).to_be_focused()

    fenetre = _ouvrir_fenetre(page, plus)
    expect(fenetre.locator("#ajout-rapide-nom")).to_have_value("")  # rien ne reste
    page.keyboard.press("Escape")
    expect(page.locator(FENETRE)).to_be_hidden()
    assert Patient.objects.count() == avant


# --- Captures : la fenêtre ouverte depuis trois écrans, paysage et portrait ----------------


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_captures_de_la_fenetre(nouvelle_page, url, largeur, hauteur):
    from apps.bilans.models import Bilan
    from apps.referentiels.models import Patient

    page = nouvelle_page(viewport={"width": largeur, "height": hauteur}, color_scheme="dark")
    CAPTURES.mkdir(parents=True, exist_ok=True)
    suffixe = f"{largeur}x{hauteur}"

    _ouvrir_visite(page, url)
    page.locator("#recherche-patient").fill("Nouvelfictif")
    attendre_htmx(page)
    _ouvrir_fenetre(page, page.locator(PLUS_PATIENT))
    _dans_l_ecran(page)
    _sans_chevauchement(page)
    page.screenshot(path=str(CAPTURES / f"ajout-rapide-visite-patient-{suffixe}.png"))
    page.keyboard.press("Escape")

    patient = Patient.objects.filter(date_deces__isnull=True, archive_le__isnull=True).first()
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    plus = page.locator("#contacts .bouton-ajout-rapide")
    plus.scroll_into_view_if_needed()
    fenetre = _ouvrir_fenetre(page, plus)
    expect(fenetre.locator("#ajout-rapide-role")).to_be_visible()
    _dans_l_ecran(page)
    _sans_chevauchement(page)
    page.screenshot(path=str(CAPTURES / f"ajout-rapide-fiche-patient-contact-{suffixe}.png"))
    page.keyboard.press("Escape")

    bilan = Bilan.objects.filter(statut="brouillon").order_by("pk").first()
    page.goto(url(f"/bilans/{bilan.pk}/"))
    fenetre = _ouvrir_fenetre(page, page.locator("#bloc-entete .bouton-ajout-rapide"))
    _dans_l_ecran(page)
    _sans_chevauchement(page)
    page.screenshot(path=str(CAPTURES / f"ajout-rapide-bilan-medecin-{suffixe}.png"))
    expect(fenetre.get_by_role("button", name="Annuler")).to_be_in_viewport()
