"""Actes dans un vrai navigateur : fiche visite (interrupteurs, fragments hors bande,
porteur du déplacement et case « Facturer le déplacement (IK/IF) sur ce patient », boutons
radio indépendants), ajout rapide et fenêtre de choix de l'entité de facturation (site EHPAD
+ SMR), note de séance, demande de bilan avec dépôt d'ordonnance, « Choisir un jour »."""
import re
from datetime import date

import pytest
from playwright.sync_api import expect

from .outils import attendre_htmx, attendre_reponse, deposer_fichier, png_fictif

pytestmark = pytest.mark.interface

LIEU = "Résidence fictive Les Tilleuls Bleus"  # 24 km aller-retour


def _ouvrir_visite(page, url, jour="2026-11-12", lieu=LIEU):
    page.goto(url("/actes/visites/"))
    formulaire = page.locator("form", has=page.get_by_label("Lieu", exact=True)).filter(
        has=page.locator("input[type=date]")).first
    formulaire.locator("input[type=date]").fill(jour)
    formulaire.get_by_label("Lieu", exact=True).select_option(label=lieu)
    with page.expect_navigation():
        formulaire.locator("button[type=submit]").tap()
    expect(page).to_have_url(re.compile(r"/actes/visites/\d+/"))


def _ajouter_acte(page, recherche, reference):
    with attendre_reponse(page, "/patients/", "GET"):
        page.locator("#recherche-patient").fill(recherche)
    choix = page.locator("#choix-patients label.choix-patient", has_text=reference)
    expect(choix).to_have_count(1)
    choix.tap()
    expect(choix.locator("input[type=radio]")).to_be_checked()
    with page.expect_navigation():
        page.get_by_role("button", name="Ajouter l'acte").tap()
    acte = page.locator("article.acte", has=page.locator("h2", has_text=reference))
    expect(acte).to_have_count(1)
    return acte


def _du(article, terme):
    """Montant « dû par » ``terme`` (CPAM, Payeur, Établissement) affiché sur l'acte."""
    return article.locator(f".montants-dus div:has(dt:text-is('{terme}')) dd").inner_text()


def test_fiche_visite_interrupteurs_fragments_hors_bande_et_porteur(page, url):
    from apps.actes.models import Acte

    _ouvrir_visite(page, url)
    a1 = _ajouter_acte(page, "simul", "SIMULARD Lucienne")
    a2 = _ajouter_acte(page, "fantais", "FANTAISOIS Éliane")
    page.evaluate("window.__sans_rechargement = true")
    entete = page.locator("#visite-entete")
    pk1 = int(a1.get_attribute("id").split("-")[1])
    pk2 = int(a2.get_attribute("id").split("-")[1])

    # Sans pièce : facture totale au payeur (F).
    expect(a2.locator(".acte-resultats .pastille")).to_have_text("F")
    payeur_avant = _du(a2, "Payeur")
    total_avant = entete.locator(".fait-total dd").inner_text()

    # Interrupteur « Carte Vitale » au doigt : circuit et montants changent sans recharger.
    vitale = page.locator(f"#ed-actes-acte-{pk2}-carte_vitale")
    with attendre_reponse(page, f"/actes/{pk2}/champ/carte_vitale/"):
        page.locator(f"label[for='ed-actes-acte-{pk2}-carte_vitale']").tap()
    expect(page.locator(f"#champ-actes-acte-{pk2}-carte_vitale")).to_have_class(
        re.compile("champ-ok"))
    expect(page.locator(f"#ed-actes-acte-{pk2}-carte_vitale")).to_be_checked()
    a2 = page.locator(f"#acte-{pk2}")
    expect(a2.locator(".acte-resultats .pastille")).not_to_have_text("F")
    expect(a2.locator(".acte-titre .pastille")).not_to_have_text("F")
    assert _du(a2, "Payeur") != payeur_avant
    assert page.evaluate("window.__sans_rechargement") is True
    assert Acte.objects.get(pk=pk2).carte_vitale is True

    # Carte Vitale sans ordonnance : le second acte attend son ordonnance. La mention
    # « à domicile » ne lui fait pas porter le déplacement (décision D10).
    porteur_avant = entete.get_attribute("data-porteur")
    assert porteur_avant == str(pk1)
    with attendre_reponse(page, f"/actes/{pk2}/champ/mention_a_domicile/"):
        page.locator(f"label[for='ed-actes-acte-{pk2}-mention_a_domicile']").tap()
    expect(page.locator("#visite-entete")).to_have_attribute("data-porteur", str(pk1))

    # Case « Facturer le déplacement (IK/IF) sur ce patient » : refusée tant qu'il attend.
    case = f"ed-actes-acte-{pk2}-deplacement_choisi"
    with attendre_reponse(page, f"/actes/{pk2}/champ/deplacement_choisi/"):
        page.locator(f"label[for='{case}']").tap()
    expect(page.locator(f"#{case}")).to_be_checked()
    expect(page.locator(f"#acte-{pk2}-deplacement-info")).to_contain_text(
        "Cet acte attend son ordonnance")
    expect(page.locator("#visite-entete")).to_have_attribute("data-porteur", str(pk1))

    # Carte Vitale retirée : plus d'attente (facture totale) ; la case cochée l'emporte.
    with attendre_reponse(page, f"/actes/{pk2}/champ/carte_vitale/"):
        page.locator(f"label[for='ed-actes-acte-{pk2}-carte_vitale']").tap()
    expect(page.locator("#visite-entete")).to_have_attribute("data-porteur", str(pk2))
    expect(page.locator("#visite-entete")).to_contain_text("FANTAISOIS Éliane")
    expect(page.locator("#visite-entete")).to_contain_text("choisi par vous")
    expect(page.locator(f"#acte-{pk2}-deplacement-info")).not_to_contain_text("attend")
    expect(page.locator(f"#acte-{pk2}-titre .badge-deplacement")).to_be_visible()
    expect(page.locator(f"#acte-{pk1}-titre .badge-deplacement")).to_have_count(0)
    expect(page.locator(f"#acte-{pk1}-resultats")).to_contain_text("non porté")
    assert Acte.objects.get(pk=pk2).porte_deplacement
    assert not Acte.objects.get(pk=pk1).porte_deplacement

    # Cocher le premier décoche le second, sans recharger la page.
    with attendre_reponse(page, f"/actes/{pk1}/champ/deplacement_choisi/"):
        page.locator(f"label[for='ed-actes-acte-{pk1}-deplacement_choisi']").tap()
    expect(page.locator(f"#{case}")).not_to_be_checked()
    expect(page.locator("#visite-entete")).to_have_attribute("data-porteur", str(pk1))
    with attendre_reponse(page, f"/actes/{pk2}/champ/deplacement_choisi/"):
        page.locator(f"label[for='{case}']").tap()
    expect(page.locator(f"#ed-actes-acte-{pk1}-deplacement_choisi")).not_to_be_checked()
    expect(page.locator("#visite-entete")).to_have_attribute("data-porteur", str(pk2))

    # Boutons radio de deux actes : indépendants.
    type1 = page.locator(f"input[name='acte-{pk1}-type']:checked")
    valeur1 = type1.get_attribute("value")
    renouvellement = page.locator(f"#champ-actes-acte-{pk2}-type label",
                                  has_text=re.compile("renouvellement", re.I))
    with attendre_reponse(page, f"/actes/{pk2}/champ/type/"):
        renouvellement.tap()
    expect(page.locator(f"#champ-actes-acte-{pk2}-type")).to_have_class(re.compile("champ-ok"))
    expect(page.locator(f"input[name='acte-{pk1}-type']:checked")).to_have_attribute(
        "value", valeur1)
    expect(page.locator(f"input[name='acte-{pk2}-type']:checked")).to_have_attribute(
        "value", "bilan_renouvellement")
    expect(page.locator(f"#acte-{pk2}-resultats")).to_contain_text("61,85")
    expect(page.locator(f"#acte-{pk1}-resultats")).to_contain_text("88,37")
    # L'en-tête suit : le total de la visite a changé.
    expect(page.locator("#visite-entete .fait-total dd")).not_to_have_text(total_avant)
    assert page.evaluate("window.__sans_rechargement") is True

    page.reload()
    expect(page.locator(f"#ed-actes-acte-{pk2}-carte_vitale")).not_to_be_checked()
    expect(page.locator(f"#ed-actes-acte-{pk2}-mention_a_domicile")).to_be_checked()
    expect(page.locator(f"#ed-actes-acte-{pk2}-deplacement_choisi")).to_be_checked()
    expect(page.locator(f"#ed-actes-acte-{pk1}-deplacement_choisi")).not_to_be_checked()
    expect(page.locator("#visite-entete")).to_have_attribute("data-porteur", str(pk2))


def _patient_sans_entite():
    """Patient fictif du site à deux entités (EHPAD et SMR), rattaché à aucune."""
    from apps.referentiels.models import Lieu, Patient

    lieu = Lieu.objects.get(nom_affichage="Pôle fictif des Sources")
    assert lieu.entites.filter(archive_le__isnull=True).count() == 2
    return Patient.objects.create(nom="Fenetrefictive", prenom="Lise", lieu_de_vie=lieu,
                                  date_naissance=date(1934, 5, 6))


def _demander_l_acte(page, patient):
    from apps.actes.models import Nomenclature

    with attendre_reponse(page, "/patients/", "GET"):
        page.locator("#recherche-patient").fill("fenetrefic")
    page.locator("#choix-patients label.choix-patient", has_text=patient.reference).tap()
    page.locator("#ajout-acte select[name=nomenclature]").select_option(
        str(Nomenclature.objects.get(code="BILAN_OMF_ORALITE").pk))
    with page.expect_navigation():
        page.get_by_role("button", name="Ajouter l'acte").tap()


def test_fenetre_de_choix_de_l_entite_avant_l_acte(page, url):
    from apps.actes.models import Acte

    patient = _patient_sans_entite()
    _ouvrir_visite(page, url, lieu="Pôle fictif des Sources")
    _demander_l_acte(page, patient)
    fenetre = page.locator("dialog#fenetre-entite")
    expect(fenetre).to_be_visible()
    expect(fenetre).to_contain_text("Pôle fictif des Sources facture séparément")
    expect(fenetre).to_contain_text(f"À laquelle rattacher {patient.reference} ?")
    assert fenetre.evaluate("d => d.matches(':modal')") is True
    assert not Acte.objects.filter(patient=patient).exists()
    # Échap ne ferme pas la fenêtre : il faut choisir ou annuler l'ajout.
    page.keyboard.press("Escape")
    expect(fenetre).to_be_visible()
    assert fenetre.evaluate("d => d.open && d.matches(':modal')") is True

    with page.expect_navigation():
        fenetre.get_by_role("button", name="SMR des Sources (fictif)").tap()
    acte = Acte.objects.get(patient=patient)
    patient.refresh_from_db()
    assert patient.entite_facturation.nom == "SMR des Sources (fictif)"
    expect(page.locator(f"#acte-{acte.pk}")).to_be_visible()
    expect(page.locator("dialog#fenetre-entite")).to_have_count(0)


def test_fenetre_de_choix_de_l_entite_annuler_l_ajout(page, url):
    from apps.actes.models import Acte

    patient = _patient_sans_entite()
    _ouvrir_visite(page, url, lieu="Pôle fictif des Sources")
    _demander_l_acte(page, patient)
    fenetre = page.locator("dialog#fenetre-entite")
    expect(fenetre).to_be_visible()
    with page.expect_navigation():
        fenetre.get_by_role("link", name="Annuler l'ajout de l'acte").tap()
    expect(page.locator("dialog#fenetre-entite")).to_have_count(0)
    assert not Acte.objects.filter(patient=patient).exists()
    patient.refresh_from_db()
    assert patient.entite_facturation is None


def test_note_de_seance_enregistree_et_repliee_par_defaut(page, url):
    from apps.actes.models import Acte, NoteSeance

    acte = Acte.objects.filter(notes_seance__isnull=True).order_by("pk").first()
    page.goto(url(f"/actes/{acte.pk}/"))
    repli = page.locator("details.note-seance")
    expect(repli).not_to_have_attribute("open", "")
    zone = page.locator(f"#ed-actes-acte-{acte.pk}-nouvelle-note")
    expect(zone).to_be_hidden()
    repli.locator("summary").tap()
    expect(zone).to_be_visible()
    zone.fill("Note fictive : séance du test d'interface.")
    with attendre_reponse(page, f"/actes/{acte.pk}/notes/nouvelle/"):
        zone.press("Tab")
    note = NoteSeance.objects.get(acte=acte)
    bloc = page.locator(f"#champ-actes-note-{note.pk}")
    expect(bloc).to_have_class(re.compile("champ-ok"))
    expect(page.locator(f"#ed-actes-note-{note.pk}")).to_have_value(
        "Note fictive : séance du test d'interface.")
    # Modification de la note existante, à la perte de focus.
    page.locator(f"#ed-actes-note-{note.pk}").fill("Note fictive modifiée.")
    with attendre_reponse(page, f"/actes/notes/{note.pk}/"):
        page.locator(f"#ed-actes-note-{note.pk}").press("Tab")
    page.reload()
    expect(page.locator("details.note-seance")).not_to_have_attribute("open", "")
    page.locator("details.note-seance summary").tap()
    expect(page.locator(f"#ed-actes-note-{note.pk}")).to_have_value("Note fictive modifiée.")
    # Jamais sur la visite.
    page.goto(url(f"/actes/visites/{acte.visite_id}/"))
    expect(page.locator("body")).not_to_contain_text("Note fictive modifiée.")


def _nouvelle_demande(page, url, lieu="Résidence fictive Les Quatre Vents"):
    from apps.referentiels.models import Lieu

    page.goto(url("/actes/demandes/nouvelle/"))
    page.get_by_label("Lieu de la demande").select_option(
        str(Lieu.objects.get(nom_affichage=lieu).pk))
    with page.expect_navigation():
        page.get_by_role("button", name="Choisir ce lieu").tap()
    with attendre_reponse(page, "/actes/demandes/patients/", "GET"):
        page.locator("#recherche-patient").fill("bidulard")
    page.locator("#choix-patients label.choix-patient", has_text="BIDULARD Simone").tap()


@pytest.mark.parametrize("maniere", ["selecteur", "glisser_deposer"])
def test_demande_de_bilan_avec_ordonnance_jointe(page, url, maniere):
    from apps.actes.models import Demande

    avant = set(Demande.objects.values_list("pk", flat=True))
    _nouvelle_demande(page, url)
    image = png_fictif()
    message = page.locator("[data-capture-message]")
    if maniere == "selecteur":
        page.locator("[data-capture] input[type=file]").set_input_files(
            {"name": "ordonnance-fictive.png", "mimeType": "image/png", "buffer": image})
    else:
        deposer_fichier(page, "[data-depot]", "ordonnance-fictive.png", image, "image/png")
    expect(message).to_contain_text("Fichier prêt")
    expect(page.locator("[data-capture-image]")).to_be_visible()
    expect(page.locator("[data-capture-nom]")).to_contain_text("ordonnance-fictive.png")
    assert page.locator("[data-capture] input[type=file]").evaluate("e => e.files.length") == 1
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer la demande").tap()
    nouvelles = Demande.objects.exclude(pk__in=avant)
    assert nouvelles.count() == 1
    demande = nouvelles.get()
    assert demande.patient.nom == "Bidulard"
    assert demande.ordonnance is not None
    expect(page.locator("body")).to_contain_text("BIDULARD Simone")


def test_choisir_un_jour_cree_la_visite(page, url):
    from apps.actes.models import Demande, Visite

    page.goto(url("/actes/demandes/"))
    groupe = page.locator("section.lieu-demandes").filter(
        has=page.locator("form")).first
    expect(groupe).to_be_visible()
    lieu_pk = int(groupe.locator("input[name=lieu]").get_attribute("value"))
    cochees = [int(v) for v in groupe.locator("input[name=demandes]:checked").evaluate_all(
        "l => l.map(e => e.value)")]
    assert cochees
    groupe.locator("input[type=date]").fill("2026-11-24")
    with page.expect_navigation():
        groupe.get_by_role("button", name="Créer la visite ce jour-là").tap()
    visite = Visite.objects.get(lieu_id=lieu_pk, date="2026-11-24")
    assert set(Demande.objects.filter(visite=visite).values_list("pk", flat=True)) \
        == set(cochees)
    expect(page.locator(".messages")).to_contain_text("Visite du 24/11/2026")
    attendre_htmx(page)
