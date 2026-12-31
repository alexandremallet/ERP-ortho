"""Bilans dans un vrai navigateur : boutons de choix tactiles (unique, multiples),
commentaire libre à la perte de focus, relecture après rechargement, aperçu du compte
rendu, finalisation confirmée (le trouble est exigé, décision D134), fiche-patient, envoi
choisi sous le bilan (décision D83 ; détails dans test_bilan_envoi.py), dictée des notes
quand elle est proposée (D82), compte rendu sur deux pages au plus (D133)."""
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


def test_d134_trouble_au_doigt_presbyphagie_sans_degre(page, url):
    """D104 : deux gros boutons (dysphagie OU presbyphagie). D134 : tant que rien n'est
    coché, le diagnostic le dit ; « Presbyphagie » retire les cinq degrés et efface celui
    déjà coché ; « Dysphagie » les propose et demande d'en cocher un."""
    from apps.bilans.models import BilanDeglutition

    bilan = _bilan("brouillon")
    BilanDeglutition.objects.filter(bilan=bilan).update(donnees={})
    page.goto(url(f"/bilans/{bilan.pk}/"))

    nature = page.locator("#rubrique-nature_trouble")
    expect(nature.locator(".diagnostic-a-cocher")).to_contain_text(
        "« Dysphagie » ou « Presbyphagie »")
    rubrique = _choisir(page, bilan, "nature_trouble", "dysphagie")
    expect(rubrique.locator("input[name=choix]:checked")).to_have_value("dysphagie")
    expect(rubrique.locator("textarea[name=commentaire]")).to_have_count(0)
    expect(rubrique.locator(".diagnostic-a-cocher")).to_have_count(0)
    boite = rubrique.locator("label.bouton-choix", has=page.locator(
        "input[value=presbyphagie]")).bounding_box()
    assert boite["height"] >= 56 and boite["width"] >= 150
    severite = page.locator("#rubrique-severite_dysphagie")
    expect(severite.locator(".diagnostic-a-cocher")).to_contain_text("sévérité de la dysphagie")
    _choisir(page, bilan, "severite_dysphagie", "legere_a_moderee")
    expect(page.locator("#rubrique-severite_dysphagie .diagnostic-a-cocher")).to_have_count(0)
    assert _donnees(bilan)["severite_dysphagie"] == {"choix": "legere_a_moderee"}

    # Presbyphagie : les degrés disparaissent aussitôt, le degré coché est effacé.
    _choisir(page, bilan, "nature_trouble", "presbyphagie")
    severite = page.locator("#rubrique-severite_dysphagie")
    expect(severite.locator("input[name=choix]")).to_have_count(0)
    expect(severite).to_contain_text("Presbyphagie : pas de degré à choisir.")
    expect(severite.locator("textarea[name=commentaire]")).to_have_count(1)
    assert _donnees(bilan) == {"nature_trouble": {"choix": "presbyphagie"}}

    # Retour à la dysphagie : les cinq degrés reviennent, au doigt.
    _choisir(page, bilan, "nature_trouble", "dysphagie")
    degres = page.locator("#rubrique-severite_dysphagie label.bouton-choix")
    expect(degres).to_have_count(6)  # cinq degrés et « Non renseigné »
    for boite in (d.bounding_box() for d in degres.all()):
        assert boite["height"] >= 44


def test_d133_alerte_deux_pages(page, url):
    """D133 : le cadre caché met le compte rendu en page après chaque enregistrement ;
    l'alerte « dépasse deux pages » n'apparaît que lorsque les commentaires sont trop
    longs, même en petits caractères (texte fictif)."""
    bilan = _bilan("brouillon")
    page.goto(url(f"/bilans/{bilan.pk}/"))
    alerte = page.locator("#alerte-deux-pages")
    expect(alerte).to_have_attribute("data-mesure", "deux-pages")
    expect(alerte).to_be_hidden()

    texte = ("Commentaire fictif très long, inventé pour l'essai, sans lien avec un patient "
             "réel. ") * 54
    for code in ("posture", "vigilance"):
        commentaire = page.locator(f"#rubrique-{code} textarea[name=commentaire]")
        commentaire.fill(texte)
        with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/{code}/"):
            commentaire.press("Tab")
    expect(alerte).to_be_visible()
    expect(alerte).to_have_text("Le compte rendu dépasse deux pages, même en petits "
                                "caractères : raccourcissez les commentaires les plus longs.")
    # Raccourcis : l'alerte disparaît.
    for code in ("posture", "vigilance"):
        commentaire = page.locator(f"#rubrique-{code} textarea[name=commentaire]")
        commentaire.fill("Commentaire fictif court.")
        with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/{code}/"):
            commentaire.press("Tab")
    expect(alerte).to_be_hidden()
    expect(alerte).to_have_attribute("data-mesure", "deux-pages")


def test_d116_date_du_bilan_changee_sur_le_compte_rendu(page, url):
    """La date du bilan se change dans l'en-tête, au calendrier : c'est la date de l'acte,
    qui passe à la visite de ce jour (la page se recharge, comme sur l'écran de l'acte).
    Décision D127 : une date après aujourd'hui (12/11/2026 dans les tests) est acceptée,
    le calendrier n'a pas de borne."""
    from datetime import date

    from apps.actes.models import Acte
    from apps.bilans.models import Bilan

    from django.contrib.auth import get_user_model

    from apps.bilans import services as services_bilans

    from .conftest import NOM_COMPTE

    bilan = (Bilan.objects.filter(statut="brouillon", acte__fige_le__isnull=True)
             .order_by("pk").first())
    if bilan is None:
        # Jeu fictif : un acte de bilan pas encore facturé reçoit son compte rendu.
        acte = (Acte.objects.filter(type__in=services_bilans.TYPES_ACTE_BILAN,
                                    fige_le__isnull=True, bilan__isnull=True,
                                    date__lt=date(2026, 11, 12))
                .order_by("pk").first())
        bilan = services_bilans.creer_pour_acte(
            acte, get_user_model().objects.get(username=NOM_COMPTE))
    page.goto(url(f"/bilans/{bilan.pk}/"))
    champ = page.locator("#bloc-entete").get_by_label("Date du bilan", exact=True)
    expect(champ).to_have_value(f"{bilan.acte.date:%Y-%m-%d}")
    expect(champ).to_be_enabled()
    boite = champ.bounding_box()
    assert boite["height"] >= 44, boite

    # D127 : aucune borne au calendrier ; une date à venir est enregistrée.
    expect(champ).not_to_have_attribute("max", re.compile(".*"))
    with page.expect_navigation():
        champ.fill("2026-11-20")
    expect(page.locator("#bloc-entete").get_by_label("Date du bilan", exact=True)
           ).to_have_value("2026-11-20")
    expect(page.get_by_text("Date du bilan enregistrée : 20/11/2026")).to_be_visible()
    assert Acte.objects.get(pk=bilan.acte_id).date == date(2026, 11, 20)

    # Date passée : enregistrée, la page se recharge et dit à quelle visite le bilan passe.
    nouvelle = date(2026, 11, 10) if bilan.acte.date != date(2026, 11, 10) else date(2026, 11, 9)
    with page.expect_navigation():
        page.locator("#bloc-entete").get_by_label("Date du bilan", exact=True).fill(
            nouvelle.isoformat())
    expect(page.locator("#bloc-entete").get_by_label("Date du bilan", exact=True)
           ).to_have_value(nouvelle.isoformat())
    expect(page.get_by_text(f"Date du bilan enregistrée : {nouvelle:%d/%m/%Y}")).to_be_visible()
    acte = Acte.objects.select_related("visite").get(pk=bilan.acte_id)
    assert acte.date == nouvelle and acte.visite.date == nouvelle


def test_finaliser_generer_la_fiche_et_choisir_le_canal(page, url):
    bilan = _bilan("brouillon")
    page.goto(url(f"/bilans/{bilan.pk}/"))
    section = page.locator("#finaliser")
    bouton = section.get_by_role("button", name="Finaliser le compte rendu")
    # Les indications et le trouble (décision D134) manquent : « Finaliser » est grisé,
    # puis se débloque dès qu'ils sont saisis, sans recharger la page.
    expect(section.locator(".rappel")).to_contain_text("Indications")
    expect(section.locator(".rappel")).to_contain_text("Trouble (dysphagie ou presbyphagie)")
    expect(bouton).to_be_disabled()
    indications = page.locator("#bloc-entete").get_by_label("Indications", exact=True)
    indications.fill("Bilan de déglutition demandé (indication fictive)")
    with page.expect_response(lambda r: r.url.endswith(f"/bilans/{bilan.pk}/")
                              and r.request.method == "GET"):
        indications.press("Tab")
    expect(page.locator("#finaliser .rappel")).not_to_contain_text("Indications")
    expect(page.locator("#finaliser .rappel")).to_contain_text("Trouble (dysphagie")
    expect(page.locator("#finaliser").get_by_role(
        "button", name="Finaliser le compte rendu")).to_be_disabled()
    with page.expect_response(lambda r: r.url.endswith(f"/bilans/{bilan.pk}/")
                              and r.request.method == "GET"):
        _choisir(page, bilan, "nature_trouble", "presbyphagie")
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

    # Fiche-patient (décision D106) : l'aperçu n'imprime que les consignes cochées, chacune
    # avec son dessin ; plus rien n'est entouré.
    from apps.bilans import fiche as fiche_bilan
    retenues = fiche_bilan.pictogrammes_retenus(bilan)
    assert retenues
    bloc_fiche = page.locator("#fiche")
    expect(bloc_fiche).to_contain_text("seulement")
    bloc_fiche.locator("summary", has_text="Aperçu de la fiche").tap()
    apercu = page.frame_locator("#fiche iframe")
    expect(apercu.locator("[data-picto]")).to_have_count(len(retenues))
    expect(apercu.locator("[data-picto] >> nth=0")).to_be_visible()
    expect(apercu.locator(".feuille")).not_to_contain_text("entour")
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
