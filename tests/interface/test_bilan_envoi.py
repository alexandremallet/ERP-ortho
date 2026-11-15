"""Décisions du 15/11/2026 dans un vrai navigateur (jeu de démonstration FICTIF, envois
simulés) :

- D83 : bloc « Envoyer le compte rendu » sous le bilan ; case grisée sans coordonnée,
  « + Ajouter » sur place (sans quitter le bilan) ; « Autre destinataire » créé, lié au
  patient et coché ; un seul aperçu de tous les envois puis une seule confirmation, avec
  un envoi décoché au dernier moment.
- D82 : formulaire au doigt (cibles d'au moins 44 px, aucun débordement en paysage
  1440 × 960 ni en portrait 960 × 1440), en-tête modifiable sur place, zone des notes
  dictées absente par défaut.
- D86 : image de la signature déposée dans les réglages (image fabriquée par le test).
"""
import re

import pytest
from playwright.sync_api import expect

from .outils import attendre_htmx, attendre_reponse, png_fictif
from .tactile import defilement_horizontal

pytestmark = pytest.mark.interface

# Cibles interactives VISIBLES d'une zone, de moins de 44 × 44 px (mêmes règles que
# tactile.cibles_trop_petites, limitées à la zone).
_CIBLES_DE_LA_ZONE = """([zone, taille]) => {
  const sortie = [];
  const racine = document.querySelector(zone);
  if (!racine) return ['zone absente : ' + zone];
  const visible = (e) => { const s = getComputedStyle(e); const r = e.getBoundingClientRect();
    return s.visibility !== 'hidden' && s.display !== 'none' && (r.width > 0 || r.height > 0); };
  for (const e of racine.querySelectorAll('a[href], button, summary, select, textarea, input:not([type=hidden])')) {
    let cible = e;
    if (e.type === 'checkbox' || e.type === 'radio') cible = e.closest('label') || e;
    if (!visible(cible)) continue;
    if (e.tagName === 'A' && getComputedStyle(e).display === 'inline'
        && e.closest('p, li, td, dd, .aide') && !e.classList.contains('bouton')) continue;
    const r = cible.getBoundingClientRect();
    if (r.width < taille || r.height < taille)
      sortie.push(`${e.tagName} ${e.name || ''} « ${(e.innerText || e.value || '').trim().slice(0, 30)} » ${Math.round(r.width)}×${Math.round(r.height)}`);
  }
  return sortie;
}"""

_DEBORDE = """(zone) => { const z = document.querySelector(zone);
  return z ? Math.max(0, z.scrollWidth - z.clientWidth) : -1; }"""


def _bilan(statut):
    from apps.bilans.models import Bilan
    return Bilan.objects.filter(statut=statut).order_by("pk").first()


def _capture(page, zone, nom):
    """Preuve visuelle sur demande (``ORTHO_CAPTURES=1``), dans sorties/."""
    import os

    if os.environ.get("ORTHO_CAPTURES"):
        from .conftest import RACINE

        page.locator(zone).screenshot(path=str(RACINE / "sorties" / nom))


def _au_doigt(page, zones):
    for zone in zones:
        petites = page.evaluate(_CIBLES_DE_LA_ZONE, [zone, 44])
        assert not petites, (zone, petites)
        assert page.evaluate(_DEBORDE, zone) == 0, f"{zone} déborde"
    assert defilement_horizontal(page) == 0, "la page déborde"


def _sans_coordonnee(bilan):
    """Une case grisée du bloc : premier moyen sans coordonnée."""
    from apps.bilans import services

    for ligne in services.lignes_envoi(bilan):
        for moyen in ligne.moyens:
            if moyen.ajoutable:
                return ligne.contact, moyen
    raise AssertionError("aucune case grisée dans le jeu de démonstration")


def test_d83_case_grisee_ajouter_sur_place_et_autre_destinataire(page, url):
    from apps.bilans import services
    from apps.referentiels.models import ContactPatient, RoleContact

    bilan = _bilan("brouillon")
    contact, moyen = _sans_coordonnee(bilan)
    page.goto(url(f"/bilans/{bilan.pk}/"))
    bloc = page.locator("#envoi")
    expect(bloc.get_by_role("heading", name="Envoyer le compte rendu")).to_be_visible()
    case = bloc.locator(f".envoi-ligne[data-contact='{contact.pk}'] "
                        f"[data-canal={moyen.canal}]")
    expect(case.locator("input[name=coche]")).to_be_disabled()
    expect(case).to_contain_text(moyen.raison)

    # « + Ajouter » : les champs s'ouvrent sur place, sans quitter le bilan.
    adresse_page = page.url
    with attendre_reponse(page, f"/bilans/{bilan.pk}/envoi/coordonnee/", "GET"):
        case.get_by_role("button", name=re.compile("Ajouter")).tap()
    formulaire = bloc.locator("form.ajout-coordonnee")
    expect(formulaire).to_be_visible()
    if moyen.canal == "courrier_simple":
        formulaire.get_by_label(re.compile("^Rue")).fill("rue de l'Essai fictive")
        formulaire.get_by_label(re.compile("^Code postal")).fill("00500")
        formulaire.get_by_label(re.compile("^Ville")).fill("Ville-Fictive")
    else:
        formulaire.locator("input:not([type=hidden])").first.fill(
            "contact.fictif@exemple.invalid")
    with attendre_reponse(page, f"/bilans/{bilan.pk}/envoi/coordonnee/"):
        formulaire.get_by_role("button", name="Enregistrer").tap()
    assert page.url == adresse_page
    expect(bloc).to_contain_text("Coordonnée enregistrée")
    case = bloc.locator(f".envoi-ligne[data-contact='{contact.pk}'] [data-canal={moyen.canal}]")
    expect(case.locator("input[name=coche]")).to_be_enabled()
    # La case devient disponible : on la coche au doigt, c'est mémorisé sur le bilan.
    with attendre_reponse(page, f"/bilans/{bilan.pk}/envoi/choix/"):
        case.locator("label.case-envoi").tap()
    expect(bloc.locator(f".envoi-ligne[data-contact='{contact.pk}'] "
                        f"[data-canal={moyen.canal}] input[name=coche]")).to_be_checked()
    assert (contact.pk, moyen.canal) in services.envois_choisis(bilan.__class__.objects.get(
        pk=bilan.pk))

    # « Autre destinataire » : créé, lié au patient, coché.
    bloc.locator("details.envoi-autre summary").tap()
    autre = bloc.locator("details.envoi-autre form")
    autre.get_by_label(re.compile("^Nom")).fill("Kinefictif")
    autre.get_by_label(re.compile("^Qualité")).fill("Kinésithérapeute (fictif)")
    autre.get_by_label(re.compile("^E-mail")).fill("kine.fictif@exemple.invalid")
    with attendre_reponse(page, f"/bilans/{bilan.pk}/envoi/autre/"):
        autre.get_by_role("button", name="Ajouter ce destinataire").tap()
    ligne = bloc.locator(".envoi-ligne", has_text="KINEFICTIF")
    expect(ligne).to_contain_text("Autre destinataire")
    expect(ligne.locator("[data-canal=email] input[name=coche]")).to_be_checked()
    assert ContactPatient.objects.filter(patient=bilan.acte.patient, role=RoleContact.AUTRE,
                                         contact__nom="Kinefictif").exists()
    _au_doigt(page, ["#envoi"])
    _capture(page, "#envoi", "bilan-envoi-paysage.png")
    page.set_viewport_size({"width": 960, "height": 1440})
    _au_doigt(page, ["#envoi"])
    _capture(page, "#envoi", "bilan-envoi-portrait.png")


def test_d83_apercu_unique_puis_confirmation(page, url):
    from apps.bilans import services
    from apps.documents.models import Envoi, StatutEnvoi

    bilan = _bilan("finalise")
    choisis = services.envois_choisis(bilan)
    assert choisis, "le médecin est coché d'office"
    # Un second envoi coché (un autre moyen joignable) pour en décocher un au dernier moment.
    from django.contrib.auth import get_user_model

    from .conftest import NOM_COMPTE
    compte = get_user_model().objects.get(username=NOM_COMPTE)
    autres = [(l.contact.pk, m.canal) for l in services.lignes_envoi(bilan) for m in l.moyens
              if m.disponible and not m.coche]
    if autres:
        services.choisir_envoi(bilan, *autres[0], True, compte)
    attendus = len(services.envois_choisis(bilan.__class__.objects.get(pk=bilan.pk)))

    page.goto(url(f"/bilans/{bilan.pk}/"))
    assert not Envoi.objects.filter(objet_id=bilan.pk, objet_type="bilans.bilan",
                                    statut=StatutEnvoi.A_CONFIRMER).exists()
    with page.expect_navigation():
        page.locator("#envoi").get_by_role(
            "button", name=f"Aperçu avant envoi ({attendus})").tap()
    assert f"/bilans/{bilan.pk}/envoi/apercu/" in page.url
    cartes = page.locator(".apercu-groupe .apercu-envoi")
    expect(cartes).to_have_count(attendus)
    expect(page.locator(".bandeau-simulation")).to_be_visible()
    for i in range(attendus):
        carte = cartes.nth(i)
        expect(carte.locator(".objet-message")).to_contain_text(bilan.acte.patient.reference)
        expect(carte.locator(".corps-message")).not_to_be_empty()
        expect(carte).to_contain_text(".pdf")
    _au_doigt(page, [".apercu-groupe"])
    _capture(page, "main", "bilan-apercu-avant-envoi.png")
    # Rien n'est parti tant qu'on n'a pas confirmé.
    envois = list(Envoi.objects.filter(objet_id=bilan.pk, objet_type="bilans.bilan",
                                       statut=StatutEnvoi.A_CONFIRMER).order_by("pk"))
    assert len(envois) == attendus
    ecarte = None
    if attendus > 1:
        ecarte = envois[-1]
        page.locator(f".apercu-envoi[data-envoi='{ecarte.pk}'] label.garder-envoi").tap()
    with page.expect_navigation():
        page.get_by_role("button", name="Confirmer et envoyer").tap()
    expect(page.locator("ul.messages")).to_contain_text("simulation")
    statuts = {e.pk: Envoi.objects.get(pk=e.pk).statut for e in envois}
    for envoi in envois:
        attendu = StatutEnvoi.ANNULE if ecarte is not None and envoi.pk == ecarte.pk \
            else StatutEnvoi.ENVOYE
        assert statuts[envoi.pk] == attendu, envoi.pk
    bilan.refresh_from_db()
    assert bilan.statut == "envoye"
    expect(page.locator("#envoi .envoi-parti").first).to_contain_text("envoyé le")


def test_d82_formulaire_au_doigt_entete_modifiable_sans_dictee(page, url):
    from apps.referentiels.models import Patient

    bilan = _bilan("brouillon")
    page.goto(url(f"/bilans/{bilan.pk}/"))
    # La dictée n'est pas le mode normal : pas de zone des notes par défaut.
    expect(page.locator("#assistant-notes")).to_have_count(0)
    # En-tête pré-rempli, modifiable sur place.
    entete = page.locator("#bloc-entete")
    patient = bilan.acte.patient
    expect(entete.locator("input[name=nom]")).to_have_value(patient.nom)
    naissance = entete.locator("input[name=date_naissance]")
    naissance.fill("1939-04-05")
    with attendre_reponse(page, "/edition/referentiels/patient/"):
        naissance.press("Tab")
    assert f"{Patient.objects.get(pk=patient.pk).date_naissance:%Y-%m-%d}" == "1939-04-05"
    expect(entete.locator("#cotation select")).to_be_visible()
    # Une case cochée au doigt est enregistrée aussitôt, sans bouton.
    rubrique = page.locator("#rubrique-deglutition_liquides")
    with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/deglutition_liquides/"):
        rubrique.locator("label.bouton-choix", has=page.locator(
            "input[name=choix][value=toux_directe]")).tap()
    with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/deglutition_liquides/"):
        page.locator("#rubrique-deglutition_liquides label.bouton-choix", has=page.locator(
            "input[name=choix][value=toux_secondaire]")).tap()
    expect(page.locator("#rubrique-deglutition_liquides")).to_have_class(
        re.compile("rubrique-ok"))
    from apps.bilans.models import BilanDeglutition
    assert BilanDeglutition.objects.get(bilan=bilan).donnees["deglutition_liquides"][
        "choix"] == ["toux_directe", "toux_secondaire"]
    attendre_htmx(page)
    zones = ["#bloc-entete", "#bloc-observations_generales", "#bloc-observations_repas",
             "#bloc-strategies", "#envoi"]
    _au_doigt(page, zones)
    _capture(page, "#bloc-entete", "bilan-entete.png")
    _capture(page, "#bloc-observations_repas", "bilan-repas-toux.png")
    page.set_viewport_size({"width": 960, "height": 1440})
    _au_doigt(page, zones)


def test_d86_signature_deposee_dans_les_reglages(page, url):
    from apps.bilans.models import ParametresBilans

    page.goto(url("/bilans/parametres/"))
    section = page.locator("#signature")
    expect(section).to_contain_text("Aucune image")
    section.locator("input[type=file]").set_input_files({
        "name": "signature-fictive.png", "mimeType": "image/png",
        "buffer": png_fictif(160, 50, (40, 40, 40))})
    with page.expect_navigation():
        section.get_by_role("button", name="Enregistrer la signature").tap()
    expect(page.locator("#signature .signature-apercu img")).to_be_visible()
    assert ParametresBilans.charger().image_signature_id is not None
    # La dictée se propose depuis le même écran (désactivée par défaut).
    expect(page.locator("#dictee")).to_contain_text("Proposer la dictée des notes")
    with page.expect_navigation():
        page.locator("#signature").get_by_role("button", name="Ne plus imprimer d'image").tap()
    assert ParametresBilans.charger().image_signature_id is None
