"""Facturation dans un vrai navigateur : préparation des brouillons, aperçu dans le cadre,
émission confirmée, PDF, envoi simulé avec aperçu, « Annuler la facture » (décision D30),
factures d'établissement."""
import re
from datetime import date

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.interface


def _premier_brouillon_avec_payeur():
    """Premier brouillon patient qui a un payeur ; son e-mail fictif est renseigné par le
    test pour suivre le circuit principal (envoi par e-mail)."""
    from apps.facturation.models import Facture

    for f in Facture.objects.filter(statut="brouillon", lieu__isnull=True).order_by("pk"):
        if f.destinataire is not None:
            if not f.destinataire.email:
                f.destinataire.email = "payeur.interface@exemple.invalid"
                f.destinataire.save()
            return f
    raise AssertionError("Aucun brouillon avec un payeur.")


def test_preparer_apercu_emettre_pdf_envoyer(page, url):
    from apps.documents.models import Envoi
    from apps.facturation.models import Facture

    page.goto(url("/facturation/"))
    brouillons_avant = Facture.objects.filter(statut="brouillon").count()
    with page.expect_navigation():
        page.get_by_role("button", name="Préparer les factures").tap()
    expect(page).to_have_url(re.compile(r"/facturation/#brouillons$"))
    expect(page.locator(".messages")).to_be_visible()
    assert Facture.objects.filter(statut="brouillon").count() >= brouillons_avant
    facture = _premier_brouillon_avec_payeur()
    numeros_avant = set(Facture.objects.exclude(numero="").values_list("numero", flat=True))

    ligne = page.locator("#brouillons tr", has_text=facture.patient.reference)
    with page.expect_navigation():
        ligne.get_by_role("link", name="Aperçu").first.tap()
    expect(page).to_have_url(re.compile(rf"/facturation/factures/{facture.pk}/$"))

    # Aperçu dans le cadre : la facture rendue, pas du HTML échappé.
    cadre = page.frame_locator("iframe.cadre-apercu")
    corps = cadre.locator("body")
    expect(corps).to_contain_text(facture.patient.reference)
    texte_cadre = corps.inner_text()
    assert "<" not in texte_cadre and "&lt;" not in texte_cadre
    assert "<!doctype" not in page.locator("main").inner_text().lower()
    hauteur = page.locator("iframe.cadre-apercu").bounding_box()["height"]
    assert hauteur > 300, f"Cadre d'aperçu trop petit pour être lu ({hauteur} px)."

    # Émettre sans cocher la confirmation : rien n'est numéroté.
    case = page.locator("#emission input[type=checkbox]")
    page.get_by_role("button", name="Émettre la facture").tap()
    expect(page).to_have_url(re.compile(rf"/facturation/factures/{facture.pk}/"))
    message = case.evaluate("e => e.validationMessage")
    if not message:  # validation côté serveur
        expect(page.locator("#emission .erreurs")).to_be_visible()
    facture.refresh_from_db()
    assert facture.statut == "brouillon" and not facture.numero

    # Avec la confirmation : numéro attribué.
    page.locator("#emission label.confirmation-case").tap()
    expect(case).to_be_checked()
    with page.expect_navigation():
        page.get_by_role("button", name="Émettre la facture").tap()
    facture.refresh_from_db()
    assert facture.numero and facture.numero not in numeros_avant
    assert facture.statut == "emise"
    expect(page.get_by_role("heading", level=1)).to_contain_text(facture.numero)
    expect(page.locator(".reference-paiement")).to_contain_text(facture.patient.reference)

    # « Ouvrir le PDF » : un onglet qui reçoit un PDF.
    lien_pdf = page.get_by_role("link", name="Ouvrir le PDF")
    expect(lien_pdf).to_have_attribute("target", "_blank")
    with page.context.expect_event(
            "response", lambda r: r.url.endswith(f"/factures/{facture.pk}/pdf/")) as info:
        lien_pdf.tap()
    reponse = info.value
    assert reponse.status == 200
    assert reponse.headers["content-type"].startswith("application/pdf")
    for autre in page.context.pages[1:]:
        autre.close()

    # Envoi : aperçu sous bandeau SIMULATION, puis confirmation.
    with page.expect_navigation():
        page.get_by_role("button", name="Préparer l'envoi").tap()
    expect(page.locator(".bandeau-simulation")).to_contain_text("SIMULATION")
    expect(page.locator(".objet-message")).to_contain_text(facture.patient.reference)
    envoi = Envoi.objects.filter(statut="a_confirmer").order_by("-pk").first()
    assert envoi is not None
    facture.refresh_from_db()
    assert facture.statut == "emise", "Rien ne part avant la confirmation."
    with page.expect_navigation():
        page.get_by_role("button", name="Confirmer et envoyer").tap()
    facture.refresh_from_db()
    assert facture.statut == "envoyee"
    page.goto(url(f"/facturation/factures/{facture.pk}/"))
    expect(page.get_by_role("heading", level=1)).to_contain_text(re.compile("envoyée", re.I))


def _facture_annulable():
    """Facture d'un patient, envoyée, sans aucun paiement reçu."""
    from apps.facturation.models import Creance, Facture

    for f in Facture.objects.filter(statut="envoyee", lieu__isnull=True).order_by("pk"):
        if not Creance.objects.filter(facture=f, allocations__isnull=False).exists():
            return f
    raise AssertionError("Aucune facture envoyée sans paiement dans le jeu fictif.")


def test_annuler_la_facture_avec_motif_et_confirmation(page, url):
    """Décision D30 : jamais d'avoir ; la facture fausse est annulée (son numéro reste) et
    ses actes reviennent dans « À facturer »."""
    from apps.facturation.models import Avoir, Facture

    facture = _facture_annulable()
    avoirs_avant = Avoir.objects.count()
    numeros_avant = set(Facture.objects.exclude(numero="").values_list("numero", flat=True))
    page.goto(url(f"/facturation/factures/{facture.pk}/"))
    # Le mot « avoir » (pièce comptable) a disparu des écrans ; « savoir » ne compte pas.
    expect(page.locator("main")).not_to_contain_text(
        re.compile(r"(?<![a-zà-ÿ])avoirs?(?![a-zà-ÿ])", re.I))
    with page.expect_navigation():
        page.get_by_role("link", name="Annuler la facture…").tap()
    expect(page.get_by_role("heading", level=1)).to_contain_text("Annuler la facture")
    motif = page.get_by_label("Pourquoi annulez-vous cette facture ?", exact=True)
    case = page.locator("input[name=confirmation]")
    bouton = page.get_by_role("button", name="Annuler la facture")
    # Motif vide puis case non cochée : rien n'est annulé.
    bouton.tap()
    assert motif.evaluate("e => e.validationMessage") or page.locator(".erreurs").count()
    motif.fill("Erreur de destinataire (motif fictif)")
    bouton.tap()
    assert case.evaluate("e => e.validationMessage") or page.locator(".erreurs").count()
    facture.refresh_from_db()
    assert facture.statut == "envoyee"
    page.locator("label.confirmation-case").tap()
    expect(case).to_be_checked()
    with page.expect_navigation():
        bouton.tap()
    facture.refresh_from_db()
    assert facture.statut == "annulee" and facture.numero in numeros_avant
    assert facture.motif_annulation == "Erreur de destinataire (motif fictif)"
    assert Avoir.objects.count() == avoirs_avant  # aucune pièce d'un autre type
    expect(page).to_have_url(re.compile(rf"/facturation/factures/{facture.pk}/$"))
    expect(page.locator(".messages")).to_contain_text("annulée")
    expect(page.locator("main")).to_contain_text("Facture annulée")
    expect(page.locator("main")).to_contain_text("Erreur de destinataire (motif fictif)")
    expect(page.get_by_role("link", name="Annuler la facture…")).to_have_count(0)
    # Les actes reviennent dans « À facturer ».
    page.goto(url("/facturation/"))
    expect(page.locator("#a-facturer")).to_contain_text(facture.patient.reference)


def test_factures_d_etablissement_mois_ehpad_et_smr_deux_brouillons(page, url):
    from apps.actes.models import Acte, Nomenclature
    from apps.actes.services import enregistrer_acte, visite_pour
    from apps.facturation.models import Facture
    from apps.referentiels.models import Lieu, Patient

    lieu = Lieu.objects.get(mode_facturation="etablissement_mensuel")
    par_entite = {}
    for patient in Patient.objects.filter(lieu_de_vie=lieu, archive_le__isnull=True,
                                          entite_facturation__isnull=False).order_by("pk"):
        par_entite.setdefault(patient.entite_facturation_id, patient)
    assert len(par_entite) == 2, "Le site doit porter deux entités (EHPAD et SMR)."
    bilan = Nomenclature.objects.get(code="BILAN_OMF_ORALITE")
    jour = date(2026, 11, 5)
    for patient in par_entite.values():
        enregistrer_acte(Acte(patient=patient, date=jour, visite=visite_pour(jour, lieu),
                              type="bilan_initial", nomenclature=bilan,
                              prescripteur=patient.prescripteur_habituel
                              or patient.medecin_traitant, carte_vitale=True))

    page.goto(url("/facturation/etablissements/"))
    filtre = page.locator("#periode")
    filtre.get_by_label("Établissement").select_option(str(lieu.pk))
    filtre.locator("input[name=debut]").fill("2026-11-01")
    filtre.locator("input[name=fin]").fill("2026-11-30")
    with page.expect_navigation():
        filtre.get_by_role("button", name="Afficher").tap()
    groupes = page.locator("#a-facturer article.groupe-etablissement")
    expect(groupes).to_have_count(2)
    avant = set(Facture.objects.values_list("pk", flat=True))
    with page.expect_navigation():
        page.locator("#a-facturer").get_by_role("button", name="Préparer les factures").tap()
    nouvelles = Facture.objects.exclude(pk__in=avant)
    assert nouvelles.count() == 2
    assert set(nouvelles.values_list("statut", flat=True)) == {"brouillon"}
    assert len(set(nouvelles.values_list("entite_id", flat=True))) == 2
    expect(page.locator(".messages")).to_be_visible()
