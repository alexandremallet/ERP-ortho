"""Actes dans un vrai navigateur : fiche visite (interrupteurs, fragments hors bande,
porteur du déplacement et case « Facturer le déplacement (IK/IF) sur ce patient », boutons
radio indépendants), ajout rapide et fenêtre de choix de l'entité de facturation (site EHPAD
+ SMR), note de séance, demande de bilan avec dépôt d'ordonnance, « Choisir un jour »,
écran « Ma journée » (décisions D75 et D88, en fin de fichier)."""
import re
from datetime import date
from pathlib import Path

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
    # Décision D136 : premier bilan ou renouvellement, choisi à chaque ajout (rien d'office).
    type_acte = page.locator("fieldset.ajout-acte-type")
    expect(type_acte.locator("input[type=radio]:checked")).to_have_count(0)
    type_acte.locator("label", has_text="Premier bilan").tap()
    with page.expect_navigation():
        page.get_by_role("button", name="Ajouter l'acte").tap()
    acte = page.locator("article.acte", has=page.locator("h2", has_text=reference))
    expect(acte).to_have_count(1)
    return acte


def _du(article, terme):
    """Montant « dû par » ``terme`` (CPAM, Payeur, Établissement) affiché sur l'acte.
    Le libellé commence par ``terme`` : il peut être suivi de la bulle « ? » qui l'explique."""
    return article.locator(
        f".montants-dus div:has(dt:text-matches('^{terme}(\\\\s|$)')) dd").inner_text()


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
    page.locator("fieldset.ajout-acte-type label", has_text="Premier bilan").tap()  # D136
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
    # Décision D75 : matin ou après-midi, deux gros boutons facultatifs.
    apres_midi = groupe.get_by_text("Après-midi", exact=True)
    assert apres_midi.bounding_box()["height"] >= 44
    apres_midi.tap()
    with page.expect_navigation():
        groupe.get_by_role("button", name="Créer la visite ce jour-là").tap()
    visite = Visite.objects.get(lieu_id=lieu_pk, date="2026-11-24")
    assert visite.demi_journee == "apres_midi"
    assert set(Demande.objects.filter(visite=visite).values_list("pk", flat=True)) \
        == set(cochees)
    expect(page.locator(".messages")).to_contain_text("Visite du 24/11/2026")
    attendre_htmx(page)


# --- « Ma journée » (proposition acceptée le 14/11/2026) ------------------------------------------

RACINE_SORTIES = Path(__file__).resolve().parents[2] / "sorties"

def _cibles_trop_petites_journee(page) -> list[str]:
    """Même mesure que tests/interface/tactile.py, limitée à l'écran « Ma journée »."""
    from . import tactile

    script = tactile._MESURE.replace("document.querySelectorAll(selecteur)",
                                     "document.querySelector('#journee').querySelectorAll(selecteur)")
    return page.evaluate(script, 44)


def _journee_preparee():
    """Une visite le 12/11/2026 aux Tilleuls Bleus, avec un patient planifié (demande)."""
    from apps.actes import demandes as dem
    from apps.actes.models import CanalDemande, Nomenclature, StatutDemande
    from apps.referentiels.forms import entites_a_choisir
    from apps.referentiels.models import Lieu, Patient

    jour = date(2026, 11, 12)
    bilan = Nomenclature.objects.filter(type="bilan", archive_le__isnull=True).order_by("code").first()

    def libres(lieu):
        return [p for p in Patient.objects.filter(lieu_de_vie=lieu, archive_le__isnull=True)
                .exclude(demandes_bilan__statut__in=[StatutDemande.A_PLANIFIER,
                                                     StatutDemande.PLANIFIEE])
                .exclude(actes__date=jour).order_by("nom")
                if not entites_a_choisir(p, lieu)]

    def planifier(patient, lieu):
        demande = dem.creer_demande(date=date(2026, 11, 9), canal=CanalDemande.TELEPHONE,
                                    patient=patient, lieu=lieu, nomenclature_prevue=bilan)
        return demande, dem.planifier([demande], jour, lieu)

    lieu = Lieu.objects.get(nom_affichage=LIEU)
    patient, *autres = libres(lieu)
    demande, visite = planifier(patient, lieu)
    for autre in autres[:2]:  # d'autres patients du même lieu, pour un écran réaliste
        planifier(autre, lieu)
    # Un second lieu le même jour, s'il y en a un : les lieux côte à côte en paysage.
    for second in Lieu.objects.filter(archive_le__isnull=True).exclude(pk=lieu.pk).order_by("pk"):
        candidats = libres(second)
        if candidats:
            planifier(candidats[0], second)
            break
    return visite, demande, patient


@pytest.mark.parametrize("taille", [(1440, 960), (960, 1440)], ids=["paysage", "portrait"])
def test_ma_journee_bilans_au_doigt(nouvelle_page, url, taille):
    """Décisions D75 et D88 : une carte par bilan prévu ; carte Vitale à tout moment ;
    « Commencer le bilan » ouvre le compte rendu ; plus de bouton « Bilan fait » ; bilan
    vide « Bilan 1 » ; annuler un bilan commencé par erreur, puis le rétablir."""
    from apps.actes import jour_j
    from apps.actes.models import Acte, Demande, Realisation

    largeur, hauteur = taille
    visite, demande, patient = _journee_preparee()
    vide = jour_j.ajouter_bilan(visite, demande.nomenclature_prevue)
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url("/actes/journee/2026-11-12/"))
    expect(page.locator("#journee h1")).to_contain_text("12 novembre 2026")
    expect(page.locator(f"#visite-{visite.pk} h2")).to_contain_text(LIEU)
    # L'arborescence est repliée d'office sur cet écran.
    expect(page.locator("#maitre-detail")).to_have_class(re.compile("arbre-replie"))
    expect(page.locator("#journee")).not_to_contain_text("Bilan fait")

    carte = page.locator(f"#carte-demande-{demande.pk}")
    expect(carte.locator(".journee-nom")).to_have_text(patient.reference)
    # Carte Vitale notée avant que le bilan existe (D88).
    vitale = carte.get_by_role("switch", name="Carte Vitale lue")
    expect(vitale).to_be_enabled()
    with attendre_reponse(page, f"/actes/journee/demandes/{demande.pk}/carte-vitale/"):
        vitale.tap()
    expect(carte.get_by_role("switch", name="Carte Vitale lue")).to_have_attribute(
        "aria-checked", "true")
    assert Demande.objects.get(pk=demande.pk).carte_vitale_lue is True
    # Attestation de droits notée elle aussi avant le bilan (D137).
    attestation = carte.get_by_role("switch", name="Attestation de droits")
    expect(attestation).to_be_enabled()
    with attendre_reponse(page, f"/actes/journee/demandes/{demande.pk}/attestation/"):
        attestation.tap()
    expect(carte.get_by_role("switch", name="Attestation de droits")).to_have_attribute(
        "aria-checked", "true")
    assert Demande.objects.get(pk=demande.pk).attestation_droits_lue is True
    # Premier bilan d'office (demande reçue), changé d'un toucher (D136).
    groupe = carte.get_by_role("group", name="Premier bilan ou renouvellement")
    expect(groupe.get_by_role("button", name="Premier bilan")).to_have_attribute(
        "aria-pressed", "true")
    with attendre_reponse(page, f"/actes/journee/demandes/{demande.pk}/type-bilan/"):
        groupe.get_by_role("button", name="Renouvellement").tap()
    expect(carte.get_by_role("group", name="Premier bilan ou renouvellement").get_by_role(
        "button", name="Renouvellement")).to_have_attribute("aria-pressed", "true")
    assert Demande.objects.get(pk=demande.pk).type_bilan_prevu == "bilan_renouvellement"
    with attendre_reponse(page, f"/actes/journee/demandes/{demande.pk}/type-bilan/"):
        carte.get_by_role("group", name="Premier bilan ou renouvellement").get_by_role(
            "button", name="Premier bilan").tap()
    expect(carte.get_by_role("group", name="Premier bilan ou renouvellement").get_by_role(
        "button", name="Premier bilan")).to_have_attribute("aria-pressed", "true")

    # Bilan vide : « Bilan 1 », saisir le patient ou scanner l'ordonnance.
    carte_vide = page.locator(f"#carte-demande-{vide.pk}")
    expect(carte_vide.locator(".journee-nom")).to_have_text("Bilan 1")
    expect(carte_vide.get_by_role("link", name="Saisir le patient")).to_be_visible()
    expect(carte_vide.locator("a.interrupteur-ordonnance")).to_contain_text(
        "Scanner l'ordonnance")

    # Mesures au doigt : gros gestes ≥ 64 px, toutes les cibles ≥ 44 px, pas de débord.
    commencer = carte.get_by_role("button", name="Commencer le bilan")
    for element in (carte.get_by_role("switch", name="Carte Vitale lue"), commencer,
                    carte.locator("a.interrupteur-ordonnance"),
                    carte_vide.get_by_role("link", name="Saisir le patient")):
        boite = element.bounding_box()
        assert boite["height"] >= 64, boite
    if largeur < hauteur:  # portrait : toute la largeur de la carte
        boite_carte = carte.bounding_box()
        assert commencer.bounding_box()["width"] >= boite_carte["width"] - 2 * 20
    RACINE_SORTIES.mkdir(exist_ok=True)
    nom = "paysage" if largeur > hauteur else "portrait"
    page.evaluate("() => window.scrollTo(0, 0)")
    page.screenshot(path=str(RACINE_SORTIES / f"ma-journee-{nom}.png"), full_page=False)
    page.locator(f"#visite-{visite.pk} .journee-ajout > summary").tap()
    expect(page.locator(f"#ajout-type-{visite.pk}")).to_be_visible()
    # D136 : « Premier bilan » / « Renouvellement » visibles, rien de coché d'office.
    choix_type = page.locator(f"#ajout-bilan-{visite.pk} .journee-ajout-type")
    expect(choix_type.locator("input[type=radio]")).to_have_count(2)
    expect(choix_type.locator("input[type=radio]:checked")).to_have_count(0)
    assert _cibles_trop_petites_journee(page) == []
    assert page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert page.evaluate(
        "() => { const d = document.getElementById('detail'); return d.scrollWidth - d.clientWidth; }"
    ) <= 0
    page.screenshot(path=str(RACINE_SORTIES / f"ma-journee-{nom}-ajout.png"), full_page=False)

    # « Commencer le bilan » : acte et compte rendu créés, le formulaire s'ouvre.
    with page.expect_navigation():
        commencer.tap()
    expect(page).to_have_url(re.compile(r"/bilans/\d+/$"))
    acte = Acte.objects.get(demandes=demande)
    assert acte.carte_vitale is True and acte.realisation == Realisation.REALISE

    # Retour à la journée : l'état découle du compte rendu.
    page.goto(url("/actes/journee/2026-11-12/"))
    carte = page.locator(f"#carte-acte-{acte.pk}")
    expect(carte).to_have_attribute("data-etat-bilan", "en_cours")
    expect(carte.get_by_role("link", name="Reprendre le bilan")).to_be_visible()

    # Annuler un bilan commencé par erreur, puis le rétablir.
    carte.locator(".journee-annuler > summary").tap()
    with attendre_reponse(page, f"/actes/journee/actes/{acte.pk}/bilan-fait/"):
        carte.get_by_role("button", name="Oui, annuler ce bilan").tap()
    expect(page.locator(f"#carte-acte-{acte.pk}")).to_have_attribute("data-etat-bilan", "annule")
    assert Acte.objects.get(pk=acte.pk).realisation == Realisation.ANNULE
    with attendre_reponse(page, f"/actes/journee/actes/{acte.pk}/bilan-fait/"):
        page.locator(f"#carte-acte-{acte.pk}").get_by_role(
            "button", name="Rétablir ce bilan").tap()
    expect(page.locator(f"#carte-acte-{acte.pk}")).to_have_attribute(
        "data-etat-bilan", "en_cours")
    assert Acte.objects.get(pk=acte.pk).realisation == Realisation.REALISE

    # « Ordonnance » : ouvre la capture existante pour ce patient et cet acte.
    with page.expect_navigation():
        page.locator(f"#carte-acte-{acte.pk} a.interrupteur-ordonnance").tap()
    expect(page).to_have_url(re.compile(rf"/ordonnances/nouvelle/\?patient={patient.pk}&acte={acte.pk}$"))


def test_ma_journee_bilan_vide_saisir_le_patient(page, url):
    """Sur place, sans l'assistant : « Saisir le patient » → homonymes → le bilan s'ouvre."""
    from apps.actes import jour_j
    from apps.actes.models import Demande

    visite, demande, patient = _journee_preparee()
    vide = jour_j.ajouter_bilan(visite, demande.nomenclature_prevue)
    page.goto(url("/actes/journee/2026-11-12/"))
    with page.expect_navigation():
        page.locator(f"#carte-demande-{vide.pk}").get_by_role(
            "link", name="Saisir le patient").tap()
    page.get_by_label("Nom", exact=True).fill(patient.nom)
    page.get_by_label("Prénom", exact=True).fill(patient.prenom)
    if patient.date_naissance:
        page.get_by_label("Date de naissance").fill(patient.date_naissance.isoformat())
    with page.expect_navigation():
        page.get_by_role("button", name="Continuer : ouvrir le bilan").tap()
    expect(page.get_by_role("heading", name="Déjà dans le logiciel ?")).to_be_visible()
    choix = page.locator("li", has_text=patient.reference).get_by_role(
        "button", name="C'est cette personne")
    assert choix.bounding_box()["height"] >= 44
    with page.expect_navigation():
        choix.tap()
    expect(page).to_have_url(re.compile(r"/bilans/\d+/$"))
    vide = Demande.objects.get(pk=vide.pk)
    assert vide.patient_id == patient.pk and vide.acte_id is not None


# =============================================================================================
# Assistant (décision D60) : e-mail collé → demandes ; photo de l'agenda → visites.
# Réponses simulées (aucun réseau) ; le travailleur de l'assistant est appelé par le test.
# =============================================================================================


def _cibles_trop_petites_dans(page, selecteur: str) -> list[str]:
    from . import tactile

    script = tactile._MESURE.replace(
        "document.querySelectorAll(selecteur)",
        f"document.querySelector({selecteur!r}).querySelectorAll(selecteur)")
    return page.evaluate(script, 44)


def _sans_debordement(page, selecteur: str) -> None:
    assert page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert page.evaluate(
        f"() => {{ const z = document.querySelector({selecteur!r});"
        " return z.scrollWidth - z.clientWidth; }") <= 0


def _lieu_le_plus_peuple():
    from django.db.models import Count

    from apps.referentiels.models import Lieu, TypeLieu

    return (Lieu.objects.filter(archive_le__isnull=True).exclude(type=TypeLieu.DOMICILE)
            .annotate(n=Count("patients")).order_by("-n", "pk").first())


def _orientation() -> str:
    from .conftest import HAUTEUR, LARGEUR

    return "paysage" if LARGEUR > HAUTEUR else "portrait"


def test_assistant_prepare_les_demandes_depuis_un_email(page, url):
    from apps.actes import ia
    from apps.actes.models import CanalDemande, Demande
    from apps.assistant import essais
    from apps.assistant import services as assistant
    from apps.referentiels.models import Patient

    essais.allumer()
    lieu = _lieu_le_plus_peuple()
    patients = list(Patient.objects.filter(lieu_de_vie=lieu, archive_le__isnull=True)
                    .order_by("nom", "prenom")[:3])
    assert len(patients) == 3
    noms = " et ".join(f"{p.nom.upper()} {p.prenom}" for p in patients)
    email = (f"Bonjour, ici l'infirmière coordinatrice de {lieu.nom_affichage}. Pourriez-vous "
             f"passer pour un bilan de déglutition pour {noms} ? Merci. (e-mail fictif)")
    avant = Demande.objects.count()

    page.goto(url("/actes/demandes/"))
    bloc = page.locator("#assistant-email")
    expect(bloc.get_by_text("L'assistant prépare une demande par patient ; vous vérifiez.")
           ).to_be_visible()
    bloc.get_by_label("Texte de l'e-mail", exact=True).fill(email)
    with page.expect_navigation():
        bloc.get_by_role("button", name="Préparer les demandes avec l'assistant").tap()
    expect(page.locator("#assistant-email-suivi .assistant-sablier")).to_have_count(1)
    assert Demande.objects.count() == avant

    reponse = {"demandeur": None, "fonction": "infirmière coordinatrice",
               "etablissement": lieu.nom_affichage,
               "patients": [{"nom": p.nom.upper(), "prenom": p.prenom, "naissance": None}
                            for p in patients],
               "motif": "bilan de déglutition", "date_email": None,
               "ordonnance_jointe": "non_dit"}
    with essais.reponses_simulees({ia.CODE_EMAIL: reponse}):
        assert assistant.traiter_file() == 1
    cartes = page.locator("#assistant-email-suivi .assistant-carte")
    expect(cartes).to_have_count(3, timeout=15_000)  # le suivi se rafraîchit seul
    expect(cartes.first).to_contain_text(str(lieu))
    expect(cartes.first).to_contain_text("Dans l'e-mail")
    assert Demande.objects.count() == avant  # rien n'est créé avant le geste
    _sans_debordement(page, "#detail")
    assert _cibles_trop_petites_dans(page, "#assistant-email") == []
    RACINE_SORTIES.mkdir(exist_ok=True)
    bloc.screenshot(path=str(RACINE_SORTIES / f"assistant-email-cartes-{_orientation()}.png"))

    # « Corriger » ouvre les champs pré-remplis.
    cartes.first.locator("summary", has_text="Corriger").tap()
    expect(cartes.first.locator("select[name=lieu]")).to_have_value(str(lieu.pk))
    assert _cibles_trop_petites_dans(page, "#assistant-email") == []

    # Une demande créée : enchaîne sur son écran habituel.
    with page.expect_navigation():
        cartes.nth(1).get_by_role("button", name="Créer la demande", exact=True).tap()
    expect(page).to_have_url(re.compile(r"/actes/demandes/\d+/$"))
    assert Demande.objects.count() == avant + 1

    # « Tout créer » pour les deux autres.
    page.goto(url("/actes/demandes/"))
    expect(cartes).to_have_count(2)
    with page.expect_navigation():
        page.get_by_role("button", name=re.compile("Tout créer")).tap()
    expect(cartes).to_have_count(0)
    assert Demande.objects.count() == avant + 3
    nouvelles = list(Demande.objects.order_by("-pk")[:3])
    assert {d.patient_id for d in nouvelles} == {p.pk for p in patients}
    assert {d.canal for d in nouvelles} == {CanalDemande.EMAIL}


def test_assistant_lit_une_page_de_l_agenda(page, url):
    from apps.actes import ia
    from apps.actes.models import Acte, Visite
    from apps.assistant import essais
    from apps.assistant import services as assistant
    from apps.assistant.images import reducteur_impose
    from apps.referentiels.models import Lieu, Patient
    from connecteurs.ia import ImageIA

    essais.allumer()
    tilleuls = Lieu.objects.get(nom_affichage=LIEU)
    quatre_vents = Lieu.objects.get(nom_simple="Quatre Vents")
    clos = Lieu.objects.get(nom_simple="Clos Imaginaire")
    demain = date(2026, 11, 13)
    assert not Visite.objects.filter(date=demain, lieu=quatre_vents).exists()
    assert not Visite.objects.filter(date=date(2026, 11, 19), lieu=tilleuls).exists()
    avant = (Visite.objects.count(), Acte.objects.count(), Patient.objects.count())

    page.goto(url("/actes/visites/"))
    bloc = page.locator("#agenda")
    expect(bloc.get_by_text("Photographier ou importer une page de l'agenda")).to_be_visible()
    assert bloc.locator("input[type=file]").get_attribute("capture") == "environment"
    with page.expect_navigation():
        bloc.locator("input[type=file]").set_input_files(
            {"name": "agenda.png", "mimeType": "image/png", "buffer": png_fictif(1200, 900)})
    expect(page).to_have_url(re.compile(r"/actes/agenda/\d+/$"))
    expect(page.locator(".agenda-image img")).to_be_visible()

    reponse = {"lignes": [
        {"date": "jeudi 19 novembre", "lieu": LIEU, "heure": "9h30", "texte": "Tilleuls bilans",
         "barree": False},
        {"date": "demain", "lieu": "Quatre Vents", "heure": None, "texte": "Quatre Vents",
         "barree": False},
        {"date": "20/11", "lieu": "Lac imaginaire", "heure": None, "texte": "Lac ?",
         "barree": False},
        {"date": "21/11", "lieu": "Sources", "heure": None, "texte": "Sources", "barree": True},
    ]}
    with reducteur_impose(lambda contenu, mime, cote: ImageIA(contenu, mime)):
        with essais.reponses_simulees({ia.CODE_AGENDA: reponse}):
            assert assistant.traiter_file() == 1
    lignes = page.locator("#agenda-tableau tr.ligne-agenda")
    expect(lignes).to_have_count(3, timeout=15_000)  # la ligne barrée est écartée
    cases = page.locator("#agenda-tableau input[name=creer]")
    expect(cases.nth(0)).to_be_checked()          # lieu exact, date complète à venir
    expect(cases.nth(1)).not_to_be_checked()      # « demain » : à vérifier
    expect(cases.nth(2)).not_to_be_checked()      # lieu inconnu
    expect(lignes.nth(0)).to_contain_text("9h30")

    # Recherche d'un lieu dans la troisième ligne : la liste choisit le premier trouvé.
    lignes.nth(2).locator("input[type=search]").fill("clos")
    expect(lignes.nth(2).locator("select")).to_have_value(str(clos.pk))

    _sans_debordement(page, "#detail")
    assert _cibles_trop_petites_dans(page, "#agenda-tableau") == []
    RACINE_SORTIES.mkdir(exist_ok=True)
    page.screenshot(path=str(RACINE_SORTIES / f"assistant-agenda-tableau-{_orientation()}.png"),
                    full_page=True)

    # On décoche la première, on coche la deuxième : seule la visite cochée est créée.
    cases.nth(0).locator("xpath=ancestor::label[1]").tap()
    cases.nth(1).locator("xpath=ancestor::label[1]").tap()
    expect(cases.nth(0)).not_to_be_checked()
    expect(cases.nth(1)).to_be_checked()
    with page.expect_navigation():
        page.get_by_role("button", name="Créer les visites cochées").tap()
    assert Visite.objects.filter(date=demain, lieu=quatre_vents).count() == 1
    assert not Visite.objects.filter(date=date(2026, 11, 19), lieu=tilleuls).exists()
    assert (Visite.objects.count(), Acte.objects.count(), Patient.objects.count()) == (
        avant[0] + 1, avant[1], avant[2])
    expect(page.locator("#agenda-tableau")).to_contain_text("visite créée")

    # Portrait : rien ne déborde.
    page.set_viewport_size({"width": 960, "height": 1440})
    _sans_debordement(page, "#detail")
    assert _cibles_trop_petites_dans(page, "#agenda-tableau") == []


# =============================================================================================
# Retours des essais sur la tablette du 22/11/2026 : case « Facturer le déplacement » sur la
# fiche de l'acte, « Débuter le bilan » (D103), établissement qui paie lui-même (D102).
# Captures (thème sombre, 1440 × 960) dans sorties/retours-2211/.
# =============================================================================================

SORTIES_2211 = RACINE_SORTIES / "retours-2211"
EUROS = " €"


def _capture(page, nom: str) -> None:
    SORTIES_2211.mkdir(parents=True, exist_ok=True)
    page.evaluate("() => window.scrollTo(0, 0)")
    page.screenshot(path=str(SORTIES_2211 / f"{nom}-{_orientation()}.png"), full_page=False)


def _pk(article) -> int:
    return int(article.get_attribute("id").split("-")[1])


def test_fiche_acte_case_deplacement_met_a_jour_le_total(page, url):
    """Cocher « Facturer le déplacement » sur la fiche d'un acte : son total passe à
    tarif + déplacement, sans recharger ; décocher : il revient, et l'explication dit sur
    quel patient le déplacement est retourné."""
    from apps.actes.models import Acte

    _ouvrir_visite(page, url)
    pk1 = _pk(_ajouter_acte(page, "simul", "SIMULARD Lucienne"))
    pk2 = _pk(_ajouter_acte(page, "fantais", "FANTAISOIS Éliane"))
    page.goto(url(f"/actes/{pk2}/"))
    page.evaluate("window.__sans_rechargement = true")
    total = page.locator(f"#acte-{pk2}-resultats .montant-total dd")
    info = page.locator(f"#acte-{pk2}-deplacement-info")
    expect(total).to_have_text("88,37" + EUROS)
    expect(page.locator(f"#acte-{pk2}-resultats")).to_contain_text(
        "non porté (facturé sur SIMULARD Lucienne)")
    expect(info).to_contain_text("facturé sur SIMULARD Lucienne, choisi automatiquement")
    _capture(page, "deplacement-1-avant-de-cocher")

    case = f"ed-actes-acte-{pk2}-deplacement_choisi"
    with attendre_reponse(page, f"/actes/{pk2}/champ/deplacement_choisi/"):
        page.locator(f"label[for='{case}']").tap()
    expect(page.locator(f"#{case}")).to_be_checked()
    expect(total).to_have_text("98,47" + EUROS)  # 88,37 + IFD 2,50 + IK 20 × 0,38
    expect(page.locator(f"#acte-{pk2}-resultats")).to_contain_text("IFD 2,50")
    expect(info).to_contain_text("facturé sur ce patient, comme vous l'avez choisi")
    expect(page.locator(f"#acte-{pk2}-titre .badge-deplacement")).to_be_visible()
    assert Acte.objects.get(pk=pk2).porte_deplacement
    assert not Acte.objects.get(pk=pk1).porte_deplacement
    _capture(page, "deplacement-2-coche")

    with attendre_reponse(page, f"/actes/{pk2}/champ/deplacement_choisi/"):
        page.locator(f"label[for='{case}']").tap()
    expect(page.locator(f"#{case}")).not_to_be_checked()
    expect(total).to_have_text("88,37" + EUROS)
    expect(info).to_contain_text("facturé sur SIMULARD Lucienne, choisi automatiquement")
    expect(page.locator(f"#acte-{pk2}-titre .badge-deplacement")).to_have_count(0)
    assert Acte.objects.get(pk=pk1).porte_deplacement
    assert page.evaluate("window.__sans_rechargement") is True
    _capture(page, "deplacement-3-decoche")

    # L'acte qui porte le déplacement d'office : la case n'y change rien, l'écran le dit.
    page.goto(url(f"/actes/{pk1}/"))
    expect(page.locator(f"#acte-{pk1}-deplacement-info")).to_contain_text(
        "choisi automatiquement : une visite compte toujours un déplacement")
    expect(page.locator(f"#acte-{pk1}-resultats .montant-total dd")).to_have_text(
        "98,47" + EUROS)
    _capture(page, "deplacement-4-porteur-automatique")


def _touchers_rapides(page, id_case: str, nombre: int) -> None:
    """``nombre`` touchers de la case dans le même instant (moins de 30 ms entre eux) : le
    deuxième change part avant la réponse au premier."""
    with page.expect_response(lambda r: "/champ/deplacement_choisi/" in r.url
                              and r.request.method == "POST"):
        page.evaluate("""([id, n]) => {
            const etiquette = document.querySelector(`label[for='${id}']`);
            for (let i = 0; i < n; i++) etiquette.click();
        }""", [id_case, nombre])
    attendre_htmx(page)


def _attendre_en_base(acte_pk: int, valeur: bool) -> None:
    from time import monotonic, sleep

    from apps.actes.models import Acte

    fin = monotonic() + 10
    while Acte.objects.get(pk=acte_pk).deplacement_choisi is not valeur:
        assert monotonic() < fin, f"deplacement_choisi reste {not valeur} en base"
        sleep(0.05)


def test_fiche_acte_deux_touchers_rapides_case_deplacement(page, url):
    """Deux touchers très rapprochés de « Facturer le déplacement » sur la fiche de l'acte
    (défaut du 22/11/2026) : la réponse au premier remplaçait la case et HTMX abandonnait
    la requête en file du second, partie d'une case retirée de la page ; la case restait
    cochée. L'état final est toujours celui du dernier toucher, à l'écran et en base."""
    from apps.actes.models import Acte

    _ouvrir_visite(page, url)
    pk1 = _pk(_ajouter_acte(page, "simul", "SIMULARD Lucienne"))
    pk2 = _pk(_ajouter_acte(page, "fantais", "FANTAISOIS Éliane"))
    page.goto(url(f"/actes/{pk2}/"))
    page.evaluate("window.__sans_rechargement = true")
    case = f"ed-actes-acte-{pk2}-deplacement_choisi"
    total = page.locator(f"#acte-{pk2}-resultats .montant-total dd")
    info = page.locator(f"#acte-{pk2}-deplacement-info")

    # Cocher puis décocher aussitôt : décochée.
    _touchers_rapides(page, case, 2)
    expect(page.locator(f"#{case}")).not_to_be_checked()
    _attendre_en_base(pk2, False)
    attendre_htmx(page)
    expect(page.locator(f"#{case}")).not_to_be_checked()
    expect(total).to_have_text("88,37" + EUROS)
    expect(info).to_contain_text("facturé sur SIMULARD Lucienne, choisi automatiquement")
    assert Acte.objects.get(pk=pk1).porte_deplacement

    # Trois touchers : cochée, le déplacement passe sur ce patient.
    _touchers_rapides(page, case, 3)
    _attendre_en_base(pk2, True)
    attendre_htmx(page)
    expect(page.locator(f"#{case}")).to_be_checked()
    expect(total).to_have_text("98,47" + EUROS)
    expect(info).to_contain_text("facturé sur ce patient, comme vous l'avez choisi")

    # Décocher puis recocher aussitôt : cochée.
    _touchers_rapides(page, case, 2)
    attendre_htmx(page)
    expect(page.locator(f"#{case}")).to_be_checked()
    _attendre_en_base(pk2, True)
    assert page.evaluate("window.__sans_rechargement") is True

    page.reload()
    expect(page.locator(f"#{case}")).to_be_checked()


def test_debuter_le_bilan_depuis_l_acte(page, url):
    """Décision D103 : dès l'acte créé, « Débuter le bilan » ouvre le formulaire du compte
    rendu ; ensuite le bouton devient « Ouvrir le bilan ». Gros bouton visible sans faire
    défiler."""
    from apps.bilans.models import Bilan

    _ouvrir_visite(page, url)
    article = _ajouter_acte(page, "simul", "SIMULARD Lucienne")
    pk = _pk(article)
    # Sur la visite, juste après l'ajout (la page s'ouvre sur l'acte) : le bouton est là.
    bouton = article.get_by_role("button", name="Débuter le bilan")
    expect(bouton).to_be_in_viewport()
    assert bouton.bounding_box()["height"] >= 44

    page.goto(url(f"/actes/{pk}/"))
    bouton = page.get_by_role("button", name="Débuter le bilan")
    boite = bouton.bounding_box()
    assert boite["height"] >= 44 and boite["y"] >= 0
    assert boite["y"] + boite["height"] <= page.viewport_size["height"], boite
    _capture(page, "bilan-1-debuter")
    with page.expect_navigation():
        bouton.tap()
    bilan = Bilan.objects.get(acte_id=pk)
    expect(page).to_have_url(re.compile(rf"/bilans/{bilan.pk}/$"))

    page.goto(url(f"/actes/{pk}/"))
    expect(page.get_by_role("button", name="Débuter le bilan")).to_have_count(0)
    ouvrir = page.get_by_role("link", name="Ouvrir le bilan")
    expect(ouvrir).to_be_in_viewport()
    assert ouvrir.bounding_box()["height"] >= 44
    _capture(page, "bilan-2-ouvrir")
    with page.expect_navigation():
        ouvrir.tap()
    expect(page).to_have_url(re.compile(rf"/bilans/{bilan.pk}/$"))
    assert Bilan.objects.filter(acte_id=pk).count() == 1


def test_etablissement_qui_paie_ald_et_prescripteur_facultatifs(page, url):
    """Décision D102 : lieu en facture par patient, patient à ALD inconnue et sans médecin.
    Prescripteur non signalé, ordonnance « Conforme » acceptée sans zone ALD. Décision
    D138 : « ordonnance absente » signalée en gris, mais l'acte reste en circuit A."""
    from apps.actes.models import Acte
    from apps.referentiels.models import ALD, Lieu, Patient

    lieu = Lieu.objects.get(nom_simple="Clos Imaginaire")
    assert lieu.en_dotation_globale
    patient = Patient.objects.create(nom="Dotationfictive", prenom="Odile", lieu_de_vie=lieu,
                                     date_naissance=date(1931, 2, 3), ald=ALD.INCONNUE)
    _ouvrir_visite(page, url, jour="2026-11-13", lieu=lieu.nom_affichage)
    with attendre_reponse(page, "/patients/", "GET"):
        page.locator("#recherche-patient").fill("dotationfic")
    choix = page.locator("#choix-patients label.choix-patient", has_text=patient.reference)
    expect(choix).to_contain_text("aucun (facultatif ici)")
    choix.tap()
    page.locator("fieldset.ajout-acte-type label", has_text="Premier bilan").tap()  # D136
    with page.expect_navigation():
        page.get_by_role("button", name="Ajouter l'acte").tap()
    acte = Acte.objects.get(patient=patient)
    assert acte.prescripteur is None and acte.circuit == "A"
    page.goto(url(f"/actes/{acte.pk}/"))
    bloc = page.locator(f"#champ-actes-acte-{acte.pk}-prescripteur")
    expect(bloc).not_to_have_class(re.compile("champ-vide-important"))
    expect(bloc).to_contain_text("Facultatif ici")
    expect(page.locator(f"#champ-actes-acte-{acte.pk}-zone_ald_ordonnance")).to_contain_text(
        "Facultatif ici")
    # Décision D138 : « ordonnance absente » de nouveau signalée en gris, sans bloquer (A).
    ordonnance = page.locator(f"#champ-actes-acte-{acte.pk}-etat_ordonnance")
    expect(ordonnance).to_have_class(re.compile("champ-vide-important"))
    expect(ordonnance).to_contain_text("sa facture peut partir sans ordonnance")
    with attendre_reponse(page, f"/actes/{acte.pk}/champ/etat_ordonnance/"):
        page.locator(f"#champ-actes-acte-{acte.pk}-etat_ordonnance").get_by_text(
            "Conforme", exact=True).tap()
    expect(page.locator(f"#champ-actes-acte-{acte.pk}-etat_ordonnance")).to_have_class(
        re.compile("champ-ok"))
    expect(page.locator(f"#acte-{acte.pk}-resultats .pastille")).to_have_text("A")
    acte.refresh_from_db()
    assert acte.etat_ordonnance == "conforme" and acte.zone_ald_ordonnance == ""
    _capture(page, "dotation-ald-prescripteur-facultatifs")
