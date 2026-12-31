"""Capture d'une ordonnance en PDF, dans un vrai Chrome (retours des essais sur la Surface
du 22/11/2026 : « on a sélectionné un PDF, le logiciel s'est totalement obscurci et on
n'avait plus la main ; j'ai dû fermer la fenêtre »).

Parcours : Ordonnances → Nouvelle ; Ma journée → Scanner l'ordonnance (patient à identifier,
patient identifié). Fichier choisi, glissé dans la zone, lâché AILLEURS sur la page (vrai
glisser-déposer du navigateur, par le protocole de Chrome), PDF d'une et de trois pages.
À chaque étape : capture d'écran dans ``sorties/retours-2211/`` et vérification qu'une
sortie reste visible (menu, bouton d'enregistrement ou de retour).

Causes verrouillées ici (reproduites le 22/11/2026 dans Chrome avec interface, avec le
script d'avant la correction) : un PDF lâché hors de la zone de dépôt était OUVERT par
Chrome dans une page à lui, et « Ouvrir en grand » ouvrait le PDF seul dans une nouvelle
fenêtre : dans les deux cas, le lecteur PDF gris foncé de Chrome remplit l'écran, sans le
menu de l'application ni bouton de retour. (Le protocole de Chrome sans interface délivre le
fichier lâché à la page mais n'ouvre pas de page : ces tests vérifient donc que la page
PREND le fichier.) Durcissements : erreur du serveur affichée dans la page de capture, PDF
de la fiche jamais plein écran, fenêtre de choix obligatoire toujours avec une sortie.

Données fictives : PDF fabriqué ici, jeu de démonstration.
"""
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import deposer_fichier

pytestmark = pytest.mark.interface

SORTIES = Path(__file__).resolve().parents[2] / "sorties" / "retours-2211"
PATIENT = ("Inventelin", "INVENTELIN Gaston")
LIEU = "Résidence fictive Les Tilleuls Bleus"
FENETRES = {"paysage": (1440, 960), "portrait": (960, 1440)}


def pdf_fictif(pages: int = 1) -> bytes:
    """PDF fictif valide (table des renvois exacte), une ligne de texte par page."""
    objets = ["<< /Type /Catalog /Pages 2 0 R >>"]
    enfants = " ".join(f"{3 + 2 * i} 0 R" for i in range(pages))
    objets.append(f"<< /Type /Pages /Kids [{enfants}] /Count {pages} >>")
    police = 3 + 2 * pages
    for i in range(pages):
        flux = f"BT /F1 24 Tf 72 720 Td (Ordonnance fictive, page {i + 1}) Tj ET"
        objets.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                      f"/Contents {4 + 2 * i} 0 R /Resources << /Font << /F1 {police} 0 R >> >> >>")
        objets.append(f"<< /Length {len(flux)} >>\nstream\n{flux}\nendstream")
    objets.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    sortie = bytearray(b"%PDF-1.4\n")
    positions = []
    for numero, corps in enumerate(objets, start=1):
        positions.append(len(sortie))
        sortie += f"{numero} 0 obj\n{corps}\nendobj\n".encode("ascii")
    renvois = len(sortie)
    sortie += f"xref\n0 {len(objets) + 1}\n0000000000 65535 f \n".encode("ascii")
    for position in positions:
        sortie += f"{position:010d} 00000 n \n".encode("ascii")
    sortie += (f"trailer\n<< /Size {len(objets) + 1} /Root 1 0 R >>\nstartxref\n{renvois}\n"
               "%%EOF\n").encode("ascii")
    return bytes(sortie)


def _capture(page, nom: str) -> None:
    SORTIES.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SORTIES / f"{nom}.png"), full_page=False)


def _dans_l_ecran(page, locator) -> bool:
    """Élément visible ET entièrement dans la fenêtre (rien de caché hors de l'écran)."""
    if not locator.is_visible():
        return False
    boite = locator.bounding_box()
    taille = page.viewport_size
    return (boite is not None and boite["x"] >= 0 and boite["y"] >= 0
            and boite["x"] + boite["width"] <= taille["width"] + 1
            and boite["y"] + boite["height"] <= taille["height"] + 1)


def _une_sortie_visible(page) -> None:
    """Toujours une issue : la page est bien celle de l'application (pas un fichier ouvert
    seul), et le menu de navigation est à l'écran."""
    assert page.url.startswith("http"), f"La fenêtre a quitté l'application : {page.url}"
    menu = page.locator("nav.navigation a", has_text="Accueil")
    expect(menu).to_be_visible()
    assert _dans_l_ecran(page, menu), "Le menu n'est pas à l'écran."


def _choisir_fichier(page, nom: str, contenu: bytes, type_mime: str = "application/pdf"):
    """Le doigt touche « Choisir un fichier » ; le dialogue de Windows est remplacé par
    Playwright, qui remet le fichier au navigateur comme le ferait l'utilisatrice."""
    with page.expect_file_chooser() as info:
        page.locator("[data-capture] label", has_text="Choisir un fichier").tap()
    info.value.set_files({"name": nom, "mimeType": type_mime, "buffer": contenu})


def _patient_choisi(page, url):
    from apps.referentiels.models import Patient

    patient = Patient.objects.get(nom__iexact=PATIENT[0])
    page.goto(url(f"/ordonnances/nouvelle/?patient={patient.pk}"))
    expect(page.locator(".patient-choisi")).to_contain_text(PATIENT[1])
    return patient


def _lacher_un_vrai_fichier(page, chemin: Path, x: int, y: int) -> None:
    """Vrai glisser-déposer d'un fichier du disque, par le protocole de Chrome : le
    navigateur se comporte comme pour un fichier tiré depuis l'Explorateur (y compris
    l'ouverture du fichier si la page ne le prend pas)."""
    cdp = page.context.new_cdp_session(page)
    donnees = {"items": [], "files": [str(chemin)], "dragOperationsMask": 1}
    for type_ in ("dragEnter", "dragOver", "drop"):
        cdp.send("Input.dispatchDragEvent", {"type": type_, "x": x, "y": y, "data": donnees})
    page.wait_for_timeout(800)


# --- Ordonnances → Nouvelle -------------------------------------------------------------------


@pytest.mark.parametrize("orientation", list(FENETRES))
@pytest.mark.parametrize("pages", [1, 3])
def test_pdf_nouvelle_ordonnance_jusqu_a_la_fiche(nouvelle_page, url, orientation, pages):
    from apps.ordonnances.models import Ordonnance

    largeur, hauteur = FENETRES[orientation]
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    nom = f"nouvelle-{pages}p-{orientation}"
    _patient_choisi(page, url)
    _capture(page, f"{nom}-1-patient")
    contenu = pdf_fictif(pages)
    _choisir_fichier(page, "ordonnance-fictive.pdf", contenu)
    message = page.locator("[data-capture-message]")
    expect(message).to_contain_text("Fichier prêt")
    expect(page.locator("[data-capture-nom]")).to_contain_text("ordonnance-fictive.pdf")
    _capture(page, f"{nom}-2-pdf-choisi")
    _une_sortie_visible(page)
    # Aucune fenêtre ni voile posé sur la page : le bouton d'enregistrement répond au doigt.
    assert page.locator("dialog[open]").count() == 0
    bouton = page.get_by_role("button", name="Enregistrer l'ordonnance")
    bouton.scroll_into_view_if_needed()
    assert _dans_l_ecran(page, bouton)
    avant = set(Ordonnance.objects.values_list("pk", flat=True))
    with page.expect_navigation():
        bouton.tap()
    ordonnance = Ordonnance.objects.exclude(pk__in=avant).get()
    assert ordonnance.document.chemin_absolu.read_bytes() == contenu, "Le PDF part tel quel."
    expect(page).to_have_url(re.compile(rf"/ordonnances/{ordonnance.pk}/$"))
    cadre = page.locator("iframe.scan-pdf")
    expect(cadre).to_be_visible()
    page.wait_for_timeout(1000)  # lecteur PDF de Chrome chargé
    _capture(page, f"{nom}-3-fiche")
    _une_sortie_visible(page)

    # Le PDF ne remplit jamais l'écran : il reste de quoi toucher la page pour la faire
    # défiler, et la page défile.
    boite = cadre.bounding_box()
    assert boite["height"] <= hauteur * 0.75, boite
    assert boite["width"] <= largeur * 0.75 or boite["height"] <= hauteur * 0.5, boite
    detail = page.locator("#detail")
    assert detail.evaluate("d => d.scrollHeight > d.clientHeight"), "La page doit défiler."
    controle = page.get_by_role("button", name="Contrôler")
    controle.scroll_into_view_if_needed()
    assert _dans_l_ecran(page, controle)
    _capture(page, f"{nom}-4-fiche-defilee")

    # « Ouvrir en grand » : une page de l'application, avec un retour, jamais le PDF seul
    # (ni dans la fenêtre, ni dans une nouvelle fenêtre).
    assert page.locator("a[target=_blank][href*='/scan/']").count() == 0
    with page.expect_navigation():
        page.get_by_role("link", name="Ouvrir en grand").tap()
    expect(page).to_have_url(re.compile(rf"/ordonnances/{ordonnance.pk}/scan/en-grand/$"))
    expect(page.locator("iframe.scan-pdf")).to_be_visible()
    retour = page.get_by_role("link", name="← Retour à l'ordonnance").first
    assert _dans_l_ecran(page, retour)
    page.wait_for_timeout(800)
    _capture(page, f"{nom}-5-en-grand")
    _une_sortie_visible(page)
    with page.expect_navigation():
        retour.tap()
    expect(page).to_have_url(re.compile(rf"/ordonnances/{ordonnance.pk}/$"))


def test_pdf_glisse_dans_la_zone_de_depot(page, url):
    _patient_choisi(page, url)
    deposer_fichier(page, "[data-depot]", "ordonnance-fictive.pdf", pdf_fictif(2),
                    "application/pdf")
    expect(page.locator("[data-capture-message]")).to_contain_text("Fichier prêt")
    assert page.locator("[data-capture] input[type=file]").evaluate(
        "e => e.files.length && e.files[0].type") == "application/pdf"
    _capture(page, "depot-zone-pdf")
    _une_sortie_visible(page)


@pytest.mark.parametrize("orientation", list(FENETRES))
def test_pdf_lache_hors_de_la_zone_va_dans_la_capture(nouvelle_page, url, tmp_path,
                                                      orientation):
    largeur, hauteur = FENETRES[orientation]
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    _patient_choisi(page, url)
    chemin = tmp_path / "ordonnance-fictive.pdf"
    chemin.write_bytes(pdf_fictif(1))
    adresse = page.url
    titre = page.locator("h1", has_text="Nouvelle ordonnance").bounding_box()
    _lacher_un_vrai_fichier(page, chemin, int(titre["x"] + 40), int(titre["y"] + 10))
    _capture(page, f"pdf-lache-hors-zone-{orientation}")
    assert page.url == adresse, f"La fenêtre a quitté l'application : {page.url}"
    assert [p.url for p in page.context.pages] == [adresse], "Aucune fenêtre ne s'ouvre."
    expect(page.locator("[data-capture-message]")).to_contain_text("Fichier prêt")
    assert page.locator("[data-capture] input[type=file]").evaluate(
        "e => e.files.length && e.files[0].name") == "ordonnance-fictive.pdf"
    _une_sortie_visible(page)


def test_pdf_lache_sur_la_fiche_n_ouvre_pas_le_fichier(page, url, tmp_path):
    """Page des ordonnances sans capture (la fiche) : le fichier lâché est ignoré."""
    from apps.ordonnances.models import Ordonnance

    ordonnance = Ordonnance.objects.order_by("pk").first()
    page.goto(url(f"/ordonnances/{ordonnance.pk}/"))
    chemin = tmp_path / "ordonnance-fictive.pdf"
    chemin.write_bytes(pdf_fictif(1))
    titre = page.locator("h1").first.bounding_box()
    _lacher_un_vrai_fichier(page, chemin, int(titre["x"] + 40), int(titre["y"] + 10))
    assert page.url.startswith("http"), page.url
    _une_sortie_visible(page)


def test_erreur_du_serveur_affichee_en_clair_avec_une_issue(page, url, monkeypatch):
    from apps.ordonnances import services
    from apps.ordonnances.models import Ordonnance

    def panne(*args, **kwargs):
        raise RuntimeError("panne fictive du test")

    monkeypatch.setattr(services, "importer_ordonnance", panne)
    page.surveillance.autoriser(r"Réponse 500 : POST .*/ordonnances/nouvelle/")
    page.surveillance.autoriser(r"status of 500")
    _patient_choisi(page, url)
    _choisir_fichier(page, "ordonnance-fictive.pdf", pdf_fictif(1))
    avant = Ordonnance.objects.count()
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer l'ordonnance").tap()
    expect(page.locator("ul.erreurs")).to_contain_text("erreur inattendue")
    expect(page.locator("ul.erreurs")).not_to_contain_text("panne fictive")
    _capture(page, "erreur-serveur-capture")
    _une_sortie_visible(page)
    expect(page.get_by_role("button", name="Enregistrer l'ordonnance")).to_be_visible()
    assert Ordonnance.objects.count() == avant
    # La panne réparée, on réessaie depuis la même page.
    monkeypatch.undo()
    _choisir_fichier(page, "ordonnance-fictive.pdf", pdf_fictif(1))
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer l'ordonnance").tap()
    expect(page).to_have_url(re.compile(r"/ordonnances/\d+/$"))


# --- Ma journée → Scanner l'ordonnance ---------------------------------------------------------


def _journee(identifie: bool):
    """Visite du 12/11/2026 ; une demande pour un patient connu, ou un bilan vide."""
    from datetime import date

    from apps.actes import demandes as dem
    from apps.actes import jour_j
    from apps.actes.models import CanalDemande, Nomenclature, StatutDemande
    from apps.referentiels.forms import entites_a_choisir
    from apps.referentiels.models import Lieu, Patient

    jour = date(2026, 11, 12)
    bilan = Nomenclature.objects.filter(type="bilan", archive_le__isnull=True).order_by("code").first()
    lieu = Lieu.objects.get(nom_affichage=LIEU)
    patient = next(p for p in Patient.objects.filter(lieu_de_vie=lieu, archive_le__isnull=True)
                   .exclude(demandes_bilan__statut__in=[StatutDemande.A_PLANIFIER,
                                                        StatutDemande.PLANIFIEE])
                   .exclude(actes__date=jour).order_by("nom")
                   if not entites_a_choisir(p, lieu))
    demande = dem.creer_demande(date=date(2026, 11, 9), canal=CanalDemande.TELEPHONE,
                                patient=patient, lieu=lieu, nomenclature_prevue=bilan)
    visite = dem.planifier([demande], jour, lieu)
    if not identifie:
        demande = jour_j.ajouter_bilan(visite, bilan)
    return demande


@pytest.mark.parametrize("orientation", list(FENETRES))
def test_pdf_ma_journee_bilan_vide(nouvelle_page, url, orientation):
    from apps.actes.models import Demande

    largeur, hauteur = FENETRES[orientation]
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    nom = f"journee-a-identifier-{orientation}"
    demande = _journee(identifie=False)
    page.goto(url("/actes/journee/2026-11-12/"))
    with page.expect_navigation():
        page.locator(f"#carte-demande-{demande.pk} a.interrupteur-ordonnance").tap()
    expect(page).to_have_url(re.compile(rf"/actes/journee/demandes/{demande.pk}/scanner/$"))
    _capture(page, f"{nom}-1-scanner")
    _une_sortie_visible(page)
    _choisir_fichier(page, "ordonnance-fictive.pdf", pdf_fictif(3))
    expect(page.locator("[data-capture-message]")).to_contain_text("Fichier prêt")
    _capture(page, f"{nom}-2-pdf-choisi")
    retour = page.get_by_role("link", name="← Retour à Ma journée")
    assert retour.is_visible()
    with page.expect_navigation():
        page.get_by_role("button", name="Garder cette ordonnance").tap()
    expect(page).to_have_url(re.compile(r"/actes/journee/2026-11-12/"))
    carte = page.locator(f"#carte-demande-{demande.pk}")
    expect(carte).to_contain_text("Ordonnance scannée")
    _capture(page, f"{nom}-3-retour-journee")
    _une_sortie_visible(page)
    assert page.locator("dialog[open]").count() == 0
    assert Demande.objects.get(pk=demande.pk).photo_ordonnance_id is not None


def test_pdf_ma_journee_patient_identifie(page, url):
    """Patient connu : la carte mène à la capture des ordonnances ; l'écran de scan de la
    journée accepte aussi le PDF (import habituel dans le dossier du patient)."""
    from apps.actes.models import Demande

    demande = _journee(identifie=True)
    page.goto(url("/actes/journee/2026-11-12/"))
    with page.expect_navigation():
        page.locator(f"#carte-demande-{demande.pk} a.interrupteur-ordonnance").tap()
    expect(page).to_have_url(re.compile(r"/ordonnances/nouvelle/\?patient=\d+"))
    _une_sortie_visible(page)
    page.goto(url(f"/actes/journee/demandes/{demande.pk}/scanner/"))
    _choisir_fichier(page, "ordonnance-fictive.pdf", pdf_fictif(1))
    _capture(page, "journee-identifie-2-pdf-choisi")
    with page.expect_navigation():
        page.get_by_role("button", name="Garder cette ordonnance").tap()
    expect(page.locator(".messages")).to_contain_text("Ordonnance rangée")
    _capture(page, "journee-identifie-3-retour-journee")
    _une_sortie_visible(page)
    assert Demande.objects.get(pk=demande.pk).ordonnance_id is not None


def test_erreur_du_serveur_ma_journee(page, url, monkeypatch):
    from apps.actes import jour_j

    def panne(*args, **kwargs):
        raise RuntimeError("panne fictive du test")

    monkeypatch.setattr(jour_j, "garder_photo", panne)
    page.surveillance.autoriser(r"Réponse 500 : POST .*/scanner/")
    page.surveillance.autoriser(r"status of 500")
    demande = _journee(identifie=False)
    page.goto(url(f"/actes/journee/demandes/{demande.pk}/scanner/"))
    _choisir_fichier(page, "ordonnance-fictive.pdf", pdf_fictif(1))
    with page.expect_navigation():
        page.get_by_role("button", name="Garder cette ordonnance").tap()
    expect(page.locator("ul.erreurs")).to_contain_text("erreur inattendue")
    expect(page.get_by_role("link", name="← Retour à Ma journée")).to_be_visible()
    _une_sortie_visible(page)


# --- Fenêtre de choix obligatoire : toujours une sortie à l'écran -------------------------------


@pytest.mark.parametrize("orientation", list(FENETRES))
def test_fenetre_obligatoire_toujours_une_sortie(nouvelle_page, url, orientation):
    """Une fenêtre de choix obligatoire (Ma journée, décision D12) sans bouton de sortie en
    reçoit un, visible à l'écran même quand la fenêtre est très haute ; vide, elle ne
    s'ouvre pas."""
    largeur, hauteur = FENETRES[orientation]
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    _journee(identifie=False)
    page.goto(url("/actes/journee/2026-11-12/"))
    page.evaluate("""() => {
        const zone = document.getElementById('zone-fenetre');
        zone.innerHTML = '<dialog class="fenetre-choix" data-fenetre-obligatoire open>'
          + '<h2>Fenêtre fictive</h2>' + '<p>Ligne de texte fictive.</p>'.repeat(60)
          + '</dialog><dialog class="fenetre-choix" id="vide" data-fenetre-obligatoire open>'
          + '   </dialog>';
        document.dispatchEvent(new CustomEvent('htmx:afterSettle'));
    }""")
    fenetre = page.locator("dialog.fenetre-choix[open]")
    expect(fenetre).to_have_count(1)
    sortie = fenetre.get_by_role("button", name="Fermer cette fenêtre")
    expect(sortie).to_be_visible()
    assert _dans_l_ecran(page, fenetre), "La fenêtre dépasse de l'écran."
    assert _dans_l_ecran(page, sortie), "Le bouton de sortie est hors de l'écran."
    assert sortie.bounding_box()["height"] >= 44
    _capture(page, f"fenetre-obligatoire-sortie-{orientation}")
    sortie.tap()
    expect(page.locator("dialog[open]")).to_have_count(0)
