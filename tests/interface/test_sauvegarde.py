"""Sauvegarde et export dans un vrai navigateur : dossier absent refusé, phrase trop courte
refusée, la phrase n'apparaît jamais dans la page (coffre en mémoire, jamais le
gestionnaire d'identifiants de Windows) ; export des données d'un patient en zip."""
import io
import re
import zipfile

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.interface

PHRASE = "phrase fictive d'interface, assez longue pour passer"


def test_ecran_de_sauvegarde_refus_et_phrase_jamais_reaffichee(page, url, tmp_path,
                                                               environnement_session):
    from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE

    page.goto(url("/sauvegarde/"))
    expect(page.get_by_role("heading", name="Sauvegarde", exact=True)).to_be_visible()

    # Dossier absent : refusé, message visible, rien de mémorisé.
    absent = tmp_path / "support-absent"
    page.get_by_label("Dossier de destination", exact=True).fill(str(absent))
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer ce dossier").tap()
    section = page.locator("#destination")
    expect(section.locator(".erreurs").first).to_be_visible()
    expect(section).to_contain_text("Aucun dossier choisi")

    # Phrase trop courte : refusée par le navigateur (minlength), et par le serveur qui ne
    # réaffiche jamais la saisie.
    page.get_by_label("Nouveau mot de passe").fill("courte")
    page.get_by_label("Confirmez le mot de passe").fill("courte")
    champ = page.get_by_label("Nouveau mot de passe")
    if champ.evaluate("e => e.validationMessage"):
        adresse = page.url
        page.get_by_role("button", name="Enregistrer le mot de passe").tap()
        assert page.url == adresse  # formulaire bloqué par le navigateur
        page.locator("#phrase form").evaluate("f => { f.noValidate = true; }")
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer le mot de passe").tap()
    expect(page.locator("#phrase ul.erreurs")).to_contain_text("trop court")
    coffre = environnement_session["etat"]["coffre"]
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None
    assert "courte" not in page.locator("#phrase").evaluate(
        "s => Array.from(s.querySelectorAll('input')).map(i => i.value).join('|')")

    # Phrase valide : définie, jamais réaffichée.
    page.get_by_label("Nouveau mot de passe").fill(PHRASE)
    page.get_by_label("Confirmez le mot de passe").fill(PHRASE)
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer le mot de passe").tap()
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) == PHRASE
    expect(page.locator("#phrase")).to_contain_text("défini")
    assert PHRASE not in page.content()
    page.reload()
    assert PHRASE not in page.content()
    for valeur in page.locator("input").evaluate_all("l => l.map(i => i.value)"):
        assert PHRASE not in valeur


def test_export_des_donnees_d_un_patient_confirme_puis_zip(page, url):
    from apps.referentiels.models import Patient

    patient = Patient.objects.get(nom="Inventelin", prenom="Gaston")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    with page.expect_navigation():
        page.get_by_role("link", name="Exporter les données de ce patient").tap()
    bouton = page.get_by_role("button", name="Télécharger l'archive")
    case = page.locator("input[name=confirmer]")
    bouton.tap()  # sans confirmation : rien n'est téléchargé
    assert case.evaluate("e => e.validationMessage") or page.locator(".erreurs").count()
    case.locator("xpath=ancestor::label[1]").tap()
    expect(case).to_be_checked()
    with page.expect_download() as info:
        bouton.tap()
    telechargement = info.value
    assert telechargement.suggested_filename.endswith(".zip")
    contenu = open(telechargement.path(), "rb").read()
    with zipfile.ZipFile(io.BytesIO(contenu)) as archive:
        noms = archive.namelist()
    assert noms, "Archive vide."
    assert any(re.search(r"\.json$|\.csv$|\.txt$", n) for n in noms)
