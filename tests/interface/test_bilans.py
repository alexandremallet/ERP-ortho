"""Bilans dans un vrai navigateur : boutons de choix tactiles (unique, multiples),
commentaire libre à la perte de focus, relecture après rechargement, aperçu du compte
rendu, finalisation confirmée, fiche-patient, choix du canal avec l'avertissement e-mail."""
import re

import pytest
from playwright.sync_api import expect

from .outils import attendre_reponse

pytestmark = pytest.mark.interface


def _bilan(statut):
    from apps.bilans.models import Bilan
    return Bilan.objects.filter(statut=statut).order_by("pk").first()


def _donnees(bilan):
    from apps.bilans.models import BilanDeglutition
    return BilanDeglutition.objects.get(bilan=bilan).donnees


def _choisir(page, bilan, code, valeur):
    rubrique = page.locator(f"#rubrique-{code}")
    with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/{code}/"):
        rubrique.locator("label.bouton-choix", has=page.locator(
            f"input[name=choix][value={valeur}]")).tap()
    rubrique = page.locator(f"#rubrique-{code}")
    expect(rubrique).to_have_class(re.compile("rubrique-ok"))
    return rubrique


def test_boutons_de_choix_commentaire_et_relecture(page, url):
    bilan = _bilan("brouillon")
    page.goto(url(f"/bilans/{bilan.pk}/"))

    # Choix unique : un seul bouton retenu.
    _choisir(page, bilan, "installation", "assis_lit")
    rubrique = _choisir(page, bilan, "installation", "assis_fauteuil")
    expect(rubrique.locator("input[name=choix]:checked")).to_have_count(1)
    expect(rubrique.locator("input[name=choix]:checked")).to_have_value("assis_fauteuil")
    assert _donnees(bilan)["installation"]["choix"] == "assis_fauteuil"

    # Choix multiples : plusieurs boutons retenus.
    _choisir(page, bilan, "posture", "droite")
    rubrique = _choisir(page, bilan, "posture", "flexion")
    expect(rubrique.locator("input[name=choix]:checked")).to_have_count(2)
    assert set(_donnees(bilan)["posture"]["choix"]) == {"droite", "flexion"}

    # Commentaire libre : enregistré à la perte de focus.
    commentaire = rubrique.locator("textarea[name=commentaire]")
    commentaire.fill("Commentaire fictif de posture")
    with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/posture/"):
        commentaire.press("Tab")
    expect(page.locator("#rubrique-posture")).to_have_class(re.compile("rubrique-ok"))
    assert _donnees(bilan)["posture"]["commentaire"] == "Commentaire fictif de posture"

    page.reload()
    expect(page.locator("#rubrique-installation input[name=choix]:checked")).to_have_value(
        "assis_fauteuil")
    expect(page.locator("#rubrique-posture input[name=choix]:checked")).to_have_count(2)
    expect(page.locator("#rubrique-posture textarea[name=commentaire]")).to_have_value(
        "Commentaire fictif de posture")

    # Aperçu du compte rendu dans son cadre.
    page.locator("#apercu summary").tap()
    cadre = page.frame_locator("#apercu iframe")
    expect(cadre.locator("body")).to_contain_text(bilan.acte.patient.reference)
    expect(cadre.locator("body")).to_contain_text("Assis au fauteuil")


def test_finaliser_generer_la_fiche_et_choisir_le_canal(page, url):
    bilan = _bilan("brouillon")
    page.goto(url(f"/bilans/{bilan.pk}/"))
    section = page.locator("#finaliser")
    bouton = section.get_by_role("button", name="Finaliser le compte rendu")
    # Les indications manquent : « Finaliser » est grisé, puis se débloque dès qu'elles
    # sont saisies en ligne, sans recharger la page.
    expect(section.locator(".rappel")).to_contain_text("Indications")
    expect(bouton).to_be_disabled()
    indications = page.locator("#bloc-entete").get_by_label("Indications")
    indications.fill("Bilan de déglutition demandé (indication fictive)")
    with page.expect_response(lambda r: r.url.endswith(f"/bilans/{bilan.pk}/")
                              and r.request.method == "GET"):
        indications.press("Tab")
    expect(page.locator("#finaliser .rappel")).to_have_count(0)
    bouton = page.locator("#finaliser").get_by_role("button", name="Finaliser le compte rendu")
    expect(bouton).to_be_enabled()
    bouton.tap()  # sans la case : rien ne se passe
    bilan.refresh_from_db()
    assert bilan.statut == "brouillon"
    section.locator("label.libelle-case").tap()
    with page.expect_navigation():
        section.get_by_role("button", name="Finaliser le compte rendu").tap()
    bilan.refresh_from_db()
    assert bilan.statut == "finalise"
    expect(page.locator(".bandeau-fige")).to_be_visible()
    # Lecture seule : les boutons de choix sont désactivés.
    expect(page.locator("#rubrique-installation input[name=choix]").first).to_be_disabled()

    with page.expect_navigation():
        page.get_by_role("button", name="Générer la fiche-patient").tap()
    from apps.bilans.models import BilanDeglutition
    assert BilanDeglutition.objects.get(bilan=bilan).document_fiche_id is not None
    expect(page.locator("#fiche").get_by_role("link", name=re.compile("Imprimer la fiche"))
           ).to_be_visible()

    # Choix du canal : l'e-mail ordinaire exige sa case d'avertissement.
    choix = page.locator("#envoi form.choix-canal").first
    email = choix.locator("label.bouton-choix", has=page.locator("input[value=email]"))
    expect(email).to_have_count(1)
    expect(choix.locator(".avertissement-email")).to_be_visible()
    email.tap()
    expect(email.locator("input")).to_be_checked()
    expect(choix.locator("input[name=canal]:checked")).to_have_count(1)
    with page.expect_navigation():
        choix.get_by_role("button", name="Préparer l'envoi (aperçu)").tap()
    from apps.documents.models import Envoi
    assert not Envoi.objects.filter(canal="email", statut="a_confirmer",
                                    destinataire=bilan.destinataire).exists() or \
        page.locator(".messages .message-error, .erreurs").count()
    page.goto(url(f"/bilans/{bilan.pk}/#envoi"))
    choix = page.locator("#envoi form.choix-canal").first
    choix.locator("label.bouton-choix", has=page.locator("input[value=email]")).tap()
    choix.locator(".avertissement-email label.libelle-case").tap()
    with page.expect_navigation():
        choix.get_by_role("button", name="Préparer l'envoi (aperçu)").tap()
    expect(page.locator(".bandeau-simulation, .apercu-envoi").first).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Confirmer"))).to_be_visible()
