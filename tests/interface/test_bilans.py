"""Bilans dans un vrai navigateur : boutons de choix tactiles (unique, multiples),
commentaire libre à la perte de focus, relecture après rechargement, aperçu du compte
rendu, finalisation confirmée, fiche-patient, envoi choisi sous le bilan (décision D83 ;
détails dans test_bilan_envoi.py), dictée des notes quand elle est proposée (D82)."""
import re

import pytest
from playwright.sync_api import expect

from .outils import attendre_reponse

pytestmark = pytest.mark.interface


def _bilan(statut):
    from apps.bilans.models import Bilan
    return Bilan.objects.filter(statut=statut).order_by("pk").first()


def _proposer_la_dictee():
    """Décision D82 : la zone des notes et l'assistant n'apparaissent que si le réglage
    « Proposer la dictée des notes » est coché (désactivé par défaut)."""
    from apps.bilans.models import ParametresBilans

    parametres = ParametresBilans.charger()
    parametres.proposer_dictee = True
    parametres.save()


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

    # Envoi (décisions D23 et D83) : sous le bilan, le médecin coché d'office sur le premier
    # moyen joignable de sa fiche ; ni avertissement ni case supplémentaire pour l'e-mail.
    from apps.bilans import services as services_bilans
    premier = services_bilans.canaux_possibles(bilan)[0].canal
    ligne = page.locator(f"#envoi .envoi-ligne[data-contact='{bilan.destinataire_id}']")
    expect(ligne.locator(f"[data-canal={premier}] input[name=coche]")).to_be_checked()
    expect(ligne.locator("input[name=coche]:checked")).to_have_count(1)
    expect(page.locator("#envoi .avertissement-email")).to_have_count(0)
    with page.expect_navigation():
        page.locator("#envoi").get_by_role("button", name=re.compile("Aperçu avant envoi")).tap()
    # Aperçu puis confirmation : rien n'est parti.
    from apps.documents.models import Envoi
    assert Envoi.objects.filter(canal=premier, statut="a_confirmer",
                                destinataire=bilan.destinataire).exists()
    expect(page.locator(".bandeau-simulation, .apercu-envoi").first).to_be_visible()
    expect(page.get_by_text("non sécurisé")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("Confirmer"))).to_be_visible()


# Décision D84 : la toux se dit « directe » ou « secondaire » pour être cochée.
NOTES_FICTIVES = ("assise au fauteuil, vigilance normale, toux directe aux liquides, je "
                  "propose eau gélifiée et texture hachée")


def _sans_debordement(page):
    assert page.evaluate("document.documentElement.scrollWidth "
                         "<= document.documentElement.clientWidth"), "la page déborde"
    assert page.evaluate("(() => { const s = document.querySelector('#assistant-notes');"
                         " return s.scrollWidth <= s.clientWidth; })()"), "la zone déborde"


def _cibles_tactiles(page):
    for cible in page.locator("#assistant-notes button:visible, "
                              "#assistant-notes a.assistant-libelle:visible").all():
        boite = cible.bounding_box()
        assert boite["height"] >= 44 and boite["width"] >= 44, (cible.inner_text(), boite)


def test_assistant_remplit_le_compte_rendu(page, url):
    """Notes saisies, bouton « Remplir… », cases proposées (réponses du mode simulé, aucun
    réseau), une acceptée puis « Tout accepter » ; vérifié à l'écran et en base, en paysage
    et en portrait."""
    import os

    from apps.assistant import essais
    from apps.assistant import services as assistant
    from apps.bilans.models import BilanDeglutition

    essais.allumer()
    _proposer_la_dictee()
    bilan = _bilan("brouillon")
    BilanDeglutition.objects.filter(bilan=bilan).update(donnees={})
    page.goto(url(f"/bilans/{bilan.pk}/"))

    notes = page.locator("#assistant-notes textarea[name=notes_dictees]")
    notes.fill(NOTES_FICTIVES)
    with attendre_reponse(page, f"/bilans/{bilan.pk}/assistant/remplir/"):
        page.get_by_role("button", name="Remplir le compte rendu avec l'assistant").tap()
    suivi = page.locator("#assistant-dictee")
    expect(suivi.locator(".assistant-partie")).to_have_count(5)
    expect(suivi.locator("[data-bloc=motricite_bucco_faciale]")).to_contain_text(
        "rien dans vos notes")
    bilan.refresh_from_db()
    assert bilan.notes_dictees == NOTES_FICTIVES

    # Le travailleur de l'assistant (ici : appelé par le test) traite la file ; l'écran
    # se met à jour seul.
    assert assistant.traiter_file() >= 3
    expect(suivi.locator(".assistant-proposition")).to_have_count(5)
    expect(suivi.locator("[data-bloc=strategies]")).to_contain_text("prêt : 2 cases")
    _sans_debordement(page)
    _cibles_tactiles(page)
    if os.environ.get("ORTHO_CAPTURES"):
        from .conftest import HAUTEUR, LARGEUR, RACINE

        page.set_viewport_size({"width": LARGEUR, "height": 2400})
        page.locator("#assistant-notes").screenshot(
            path=str(RACINE / "sorties" / "bilan-assistant-propositions.png"))
        page.set_viewport_size({"width": LARGEUR, "height": HAUTEUR})

    # Une proposition acceptée : la rubrique se met à jour dans la page et en base.
    ligne = suivi.locator(".assistant-proposition[data-champ=installation]")
    expect(ligne).to_contain_text("Assis au fauteuil")
    expect(ligne).to_contain_text("Dans vos notes")
    with attendre_reponse(page, "/accepter/"):
        ligne.get_by_role("button", name="Accepter").tap()
    expect(page.locator("#rubrique-installation input[name=choix]:checked")).to_have_value(
        "assis_fauteuil")
    assert _donnees(bilan)["installation"] == {"choix": "assis_fauteuil"}

    # « Tout accepter » pour le reste.
    with attendre_reponse(page, "/assistant/tout-accepter/"):
        suivi.get_by_role("button", name=re.compile("Tout accepter")).tap()
    expect(suivi.locator(".assistant-proposition")).to_have_count(0)
    expect(page.locator("#rubrique-texture input[name=choix]:checked")).to_have_value(
        "texture_hachee")
    expect(page.locator("#rubrique-hydratation input[name=choix]:checked")).to_have_value(
        "eau_gelifiee")
    donnees = _donnees(bilan)
    assert donnees["vigilance"] == {"choix": "normale"}
    assert donnees["deglutition_liquides"] == {"etat": "alteree", "choix": ["toux_directe"]}

    # Portrait : rien ne déborde.
    page.set_viewport_size({"width": 960, "height": 1440})
    _sans_debordement(page)
    _cibles_tactiles(page)


def test_assistant_propose_les_textes_modifiables(page, url):
    from apps.assistant import essais
    from apps.assistant import services as assistant
    from apps.bilans import services as services_bilans
    from apps.bilans.models import Bilan, BilanDeglutition

    essais.allumer()
    _proposer_la_dictee()
    bilan = _bilan("brouillon")
    BilanDeglutition.objects.filter(bilan=bilan).update(donnees={})
    from django.contrib.auth import get_user_model

    from .conftest import NOM_COMPTE
    compte = get_user_model().objects.get(username=NOM_COMPTE)
    services_bilans.enregistrer_rubrique(bilan, "texture", {"choix": "texture_mixee"}, compte)
    page.goto(url(f"/bilans/{bilan.pk}/"))
    with attendre_reponse(page, f"/bilans/{bilan.pk}/assistant/textes/"):
        page.get_by_role("button", name="Proposer les textes").tap()
    assistant.traiter_file()
    zone = page.locator("#assistant-redaction")
    texte = zone.locator("textarea[name=valeur]")
    expect(texte).to_have_count(1)
    expect(texte).to_have_value(re.compile("texture mixée"))
    texte.fill("Adaptations proposées : texture mixée (texte relu, fictif).")
    with attendre_reponse(page, "/accepter/"):
        zone.get_by_role("button", name="Accepter ce texte").tap()
    expect(zone.locator("textarea")).to_have_count(0)
    champ = page.locator(f"#champ-bilans-bilan-{bilan.pk}-projet_therapeutique textarea")
    expect(champ).to_have_value("Adaptations proposées : texture mixée (texte relu, fictif).")
    assert Bilan.objects.get(pk=bilan.pk).projet_therapeutique.endswith("(texte relu, fictif).")
