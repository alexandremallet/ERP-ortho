"""Socle dans un vrai navigateur : statiques, connexion, menu « Plus », arborescence
rétractable, édition en ligne des paramètres, verrouillage manuel et par minuteur."""
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .conftest import MOT_DE_PASSE, NOM_COMPTE
from .outils import attendre_edition, attendre_htmx, champ_bloc

pytestmark = pytest.mark.interface


def test_statiques_servis_css_et_htmx_actifs(page, url):
    page.goto(url("/"))
    assert page.evaluate("typeof window.htmx") == "object"
    feuilles = page.evaluate(
        "Array.from(document.styleSheets).map(s => [s.href, s.cssRules.length])")
    assert len(feuilles) >= 2
    for href, regles in feuilles:
        assert regles > 0, f"Feuille vide ou non chargée : {href}"


def test_connexion_par_le_formulaire_et_retour_a_la_page_demandee(page_anonyme, url):
    page = page_anonyme
    page.goto(url("/parametres/"))
    expect(page).to_have_url(re.compile(r"/connexion/\?next=%2Fparametres%2F"))
    page.get_by_label("Nom d’utilisateur").or_(page.get_by_label("Nom d'utilisateur")).fill(
        NOM_COMPTE)
    page.get_by_label("Mot de passe").fill(MOT_DE_PASSE)
    with page.expect_navigation():
        page.get_by_role("button", name="Se connecter").tap()
    expect(page).to_have_url(re.compile(r"/parametres/$"))
    expect(page.get_by_role("heading", name="Paramètres du cabinet")).to_be_visible()


def test_mauvais_mot_de_passe_refuse_avec_message(page_anonyme, url):
    page = page_anonyme
    page.goto(url("/connexion/"))
    page.locator("input[name=username]").fill(NOM_COMPTE)
    page.locator("input[name=password]").fill("pas-le-bon-mot-de-passe")
    with page.expect_navigation():
        page.get_by_role("button", name="Se connecter").tap()
    expect(page).to_have_url(re.compile(r"/connexion/"))
    expect(page.locator(".erreurs")).to_be_visible()
    expect(page.locator(".erreurs")).not_to_be_empty()
    # Le mot de passe saisi n'est jamais réaffiché.
    assert page.locator("input[name=password]").input_value() == ""
    page.goto(url("/"))
    expect(page).to_have_url(re.compile(r"/connexion/"))


@pytest.mark.parametrize("lien, titre", [
    ("Contacts", "Contacts"),
    ("Paramètres", "Paramètres du cabinet"),
    ("Journal", "Journal"),
    ("Sauvegarde", "Sauvegarde"),
    ("Créances et encaissements", "Créances"),
])
def test_menu_plus_ouvre_et_mene_aux_ecrans(page, url, lien, titre):
    page.goto(url("/"))
    menu = page.locator("details.menu-plus")
    liens = menu.locator(".menu-plus-liens")
    expect(liens).to_be_hidden()
    menu.locator("summary").tap()
    expect(liens).to_be_visible()
    with page.expect_navigation():
        liens.get_by_role("link", name=lien, exact=True).tap()
    expect(page.get_by_role("heading", level=1).first).to_contain_text(titre)


def test_bouton_dossiers_replie_l_arborescence_et_s_en_souvient(page, url):
    page.goto(url("/"))
    arbre = page.locator("#arbre")
    bouton = page.locator("#bouton-arbre")
    expect(arbre).to_be_visible()
    expect(bouton).to_have_attribute("aria-expanded", "true")
    bouton.tap()
    expect(arbre).to_be_hidden()
    expect(bouton).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(arbre).to_be_hidden()
    expect(bouton).to_have_attribute("aria-expanded", "false")
    bouton.tap()
    expect(arbre).to_be_visible()
    page.reload()
    expect(arbre).to_be_visible()


def test_parametres_edition_en_ligne_a_la_perte_de_focus(page, url):
    page.goto(url("/parametres/"))
    ville = page.get_by_label("Ville", exact=True)
    bloc = champ_bloc(ville)
    ville.fill("Villefictive-sur-Test")
    expect(bloc).not_to_have_class(re.compile(r"champ-ok"))  # rien tant que le focus reste
    with attendre_edition(page):
        ville.press("Tab")
    bloc = page.locator("#champ-socle-parametrescabinet-1-ville")
    expect(bloc).to_have_class(re.compile(r"champ-ok"))
    expect(bloc.locator(".etat")).to_have_text("Enregistré ✓")
    page.reload()
    expect(page.get_by_label("Ville", exact=True)).to_have_value("Villefictive-sur-Test")


def test_parametres_valeur_invalide_message_et_saisie_conservee(page, url):
    page.goto(url("/parametres/"))
    champ = page.get_by_label(re.compile(r"Verrouillage après inactivité"))
    champ.fill("500")
    with attendre_edition(page) as info:
        champ.press("Tab")
    assert info.value.status == 422
    bloc = page.locator("#champ-socle-parametrescabinet-1-verrouillage_minutes")
    expect(bloc).to_have_class(re.compile(r"champ-erreur"))
    expect(bloc.locator(".erreurs")).to_be_visible()
    expect(bloc.locator(".etat")).to_have_text("Non enregistré")
    expect(page.get_by_label(re.compile(r"Verrouillage après inactivité"))).to_have_value("500")
    page.reload()
    expect(page.get_by_label(re.compile(r"Verrouillage après inactivité"))).to_have_value("15")


def test_parametres_champ_important_vide_en_gris(page, url):
    page.goto(url("/parametres/"))
    rpps = page.get_by_role("textbox", name=re.compile(r"RPPS"))  # pas le « ? » RPPS
    bloc = champ_bloc(rpps)
    expect(bloc).to_have_class(re.compile(r"champ-vide-important"))
    expect(bloc.locator(".etat")).to_have_text("À renseigner")
    rpps.fill("10000000000")
    with attendre_edition(page):
        rpps.press("Tab")
    bloc = page.locator("#champ-socle-parametrescabinet-1-numero_rpps")
    expect(bloc).not_to_have_class(re.compile(r"champ-vide-important"))


def test_verrouillage_manuel_puis_deverrouillage_ramene_a_la_page(page, url):
    page.goto(url("/journal/"))
    with page.expect_navigation():
        page.get_by_role("button", name="Verrouiller").tap()
    expect(page).to_have_url(re.compile(r"/verrouille/\?next=%2Fjournal%2F"))
    expect(page.get_by_role("heading", name="Session verrouillée")).to_be_visible()
    # Toute page mène à l'écran de verrouillage tant que la session est verrouillée.
    page.goto(url("/parametres/"))
    expect(page).to_have_url(re.compile(r"/verrouille/"))
    page.goto(url("/journal/"))
    page.get_by_label("Mot de passe").fill("pas-le-bon")
    with page.expect_navigation():
        page.get_by_role("button", name="Déverrouiller").tap()
    expect(page.locator(".erreurs")).to_be_visible()
    page.get_by_label("Mot de passe").fill(MOT_DE_PASSE)
    with page.expect_navigation():
        page.get_by_role("button", name="Déverrouiller").tap()
    expect(page).to_have_url(re.compile(r"/journal/$"))


def test_minuteur_verrouille_l_ecran_apres_inactivite(page, url):
    page.clock.install()
    page.goto(url("/parametres/"))
    minutes = int(page.locator("body").get_attribute("data-verrouillage-minutes"))
    assert minutes == 15
    # Une saisie longue envoie un signal d'activité au serveur, au plus une fois par minute.
    page.get_by_label("Ville", exact=True).focus()
    page.keyboard.type("x")
    with page.expect_request(lambda r: r.url.endswith("/activite/") and r.method == "POST"):
        page.clock.run_for(75_000)
    # Puis plus rien : l'écran se verrouille de lui-même au bout du délai.
    with page.expect_navigation(url=re.compile(r"/verrouille/")):
        page.clock.run_for(minutes * 60_000 + 30_000)
    expect(page.get_by_role("heading", name="Session verrouillée")).to_be_visible()


# =====================================================================================
# Ergonomie du 14/11/2026 : tableau de bord, mise en route, thème clair / sombre, « ? »
# =====================================================================================

SORTIES = Path(__file__).resolve().parents[2] / "sorties"


def _capture(page, nom):
    SORTIES.mkdir(exist_ok=True)
    page.screenshot(path=str(SORTIES / nom), full_page=False)


def _morceaux_base():
    """Lignes à ajouter à templates/base.html (gabarits du socle), rendues par Django."""
    from django.template.loader import render_to_string
    return (render_to_string("socle/_theme_tete.html").strip(),
            render_to_string("socle/_bouton_theme.html").strip())


def injecter_theme(page):
    """Simule base.html complété (base.html appartient à un autre chantier) : la balise
    script du thème en tête de <head>, le bouton juste avant « Verrouiller »."""
    tete, bouton = _morceaux_base()

    def remplacer(route):
        if route.request.resource_type != "document":
            route.continue_()
            return
        reponse = route.fetch()
        corps = reponse.text()
        if "js/theme.js" not in corps:
            corps = corps.replace("<head>", "<head>\n  " + tete, 1)
        if "data-bascule-theme" not in corps:
            corps = corps.replace('<form method="post" action="/verrouiller/"',
                                  bouton + '\n    <form method="post" action="/verrouiller/"', 1)
        route.fulfill(response=reponse, body=corps)

    page.route("**/*", remplacer)


_CONTRASTE = """() => {
  const rgb = t => t.match(/[\\d.]+/g).slice(0, 3).map(Number);
  const lum = ([r, g, b]) => {
    const c = [r, g, b].map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const s = getComputedStyle(document.body);
  const a = lum(rgb(s.color)), b = lum(rgb(s.backgroundColor));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}"""


def test_tableau_de_bord_sur_l_accueil(page, url):
    page.goto(url("/"))
    for titre in ("Facturé ce mois", "Encaissé ce mois", "En attente de paiement", "À faire"):
        expect(page.locator(".tuile-titre", has_text=titre)).to_be_visible()
    expect(page.locator(".anciennete-ligne")).to_have_count(4)  # dont « Pas encore envoyées » (D95)
    expect(page.locator("#titre-a-faire")).to_have_text("À faire")
    mois = page.locator(".tdb-mois-nom").inner_text()
    with page.expect_navigation():
        page.get_by_role("link", name="Mois précédent").tap()
    expect(page).to_have_url(re.compile(r"\?mois=\d{4}-\d{2}$"))
    assert page.locator(".tdb-mois-nom").inner_text() != mois
    expect(page.get_by_role("link", name="Revenir à ce mois-ci")).to_be_visible()


def test_bascule_clair_sombre_memorisee_et_contrastee(page, url):
    injecter_theme(page)
    page.goto(url("/"))
    racine = page.locator("html")
    bouton = page.locator("#bouton-theme")
    expect(racine).not_to_have_attribute("data-theme", "clair")
    expect(bouton).to_have_attribute("aria-label", "Passer en thème clair")
    assert page.evaluate(_CONTRASTE) >= 7
    _capture(page, "ux-accueil-sombre.png")

    bouton.tap()
    expect(racine).to_have_attribute("data-theme", "clair")
    expect(bouton).to_have_attribute("aria-label", "Passer en thème sombre")
    assert page.evaluate("localStorage.getItem('ortho-theme')") == "clair"
    assert page.evaluate(_CONTRASTE) >= 7
    fond = page.evaluate("getComputedStyle(document.body).backgroundColor")

    page.reload()
    expect(racine).to_have_attribute("data-theme", "clair")
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == fond
    _capture(page, "ux-accueil-clair.png")

    page.goto(url("/parametres/"))  # le choix suit sur les autres écrans
    expect(racine).to_have_attribute("data-theme", "clair")
    page.locator("#bouton-theme").tap()
    expect(racine).not_to_have_attribute("data-theme", "clair")
    page.reload()
    expect(racine).not_to_have_attribute("data-theme", "clair")


def test_le_theme_est_pose_avant_le_premier_affichage(page, url):
    """Le thème est déjà sur <html> quand le document devient interactif, et le script est
    placé avant la première feuille de style : pas d'éclair sombre."""
    injecter_theme(page)
    page.goto(url("/"))
    page.evaluate("localStorage.setItem('ortho-theme', 'clair')")
    page.add_init_script("""
      document.addEventListener('readystatechange', () => {
        if (document.readyState === 'interactive' && !window.__themeVu) {
          window.__themeVu = document.documentElement.getAttribute('data-theme') || 'aucun';
        }
      });""")
    page.reload()
    assert page.evaluate("window.__themeVu") == "clair"
    position_script = page.evaluate(
        "() => [...document.head.children].findIndex(e => (e.src || '').includes('theme.js'))")
    position_css = page.evaluate(
        "() => [...document.head.children].findIndex(e => e.rel === 'stylesheet')")
    assert 0 <= position_script < position_css


def test_impression_toujours_en_clair(page, url):
    injecter_theme(page)
    page.goto(url("/"))
    page.emulate_media(media="print")
    texte = page.evaluate("getComputedStyle(document.body).color")
    page.emulate_media(media="screen")
    assert page.evaluate("getComputedStyle(document.body).color") != texte
    assert texte == "rgb(17, 26, 28)"  # --texte du thème clair


def _dans_l_ecran(page, locator):
    boite = locator.bounding_box()
    largeur, hauteur = page.viewport_size["width"], page.viewport_size["height"]
    assert boite["x"] >= 0 and boite["y"] >= 0, boite
    assert boite["x"] + boite["width"] <= largeur, boite
    assert boite["y"] + boite["height"] <= hauteur, boite


def test_bulle_explication_au_doigt_en_portrait(nouvelle_page, url):
    page = nouvelle_page(viewport={"width": 960, "height": 1440})
    page.goto(url("/"))
    boutons = page.locator(".terme-bouton")
    assert boutons.count() >= 3
    for index in range(boutons.count()):
        bouton = boutons.nth(index)
        bulle = page.locator("#" + bouton.get_attribute("aria-controls"))
        bouton.scroll_into_view_if_needed()
        expect(bouton).to_have_attribute("aria-expanded", "false")
        expect(bulle).to_be_hidden()
        boite = bouton.bounding_box()
        assert boite["width"] >= 44 and boite["height"] >= 44
        bouton.tap()
        expect(bouton).to_have_attribute("aria-expanded", "true")
        expect(bulle).to_be_visible()
        _dans_l_ecran(page, bulle)
        # Rien ne passe devant la bulle (ni les autres « ? », ni les cartes voisines).
        devant = bulle.evaluate("""b => {
          const r = b.getBoundingClientRect();
          const points = [[0.5, 0.5], [0.1, 0.2], [0.9, 0.2], [0.1, 0.85], [0.9, 0.85]];
          return points.every(([x, y]) => b.contains(document.elementFromPoint(
            r.left + r.width * x, r.top + r.height * y)));
        }""")
        assert devant, f"Bulle n° {index} masquée en partie"
        if index == 0:
            _capture(page, "ux-bulle-ouverte-portrait.png")
        # Fermeture au toucher dehors.
        page.locator("#titre-tableau-de-bord").tap()
        expect(bulle).to_be_hidden()
        expect(bouton).to_have_attribute("aria-expanded", "false")
    # Une seule bulle ouverte à la fois ; Échap ferme et rend le focus au « ? ».
    premier, second = boutons.nth(0), boutons.nth(1)
    premier.tap()
    second.tap()
    expect(page.locator(".terme.terme-ouvert")).to_have_count(1)
    page.keyboard.press("Escape")
    expect(page.locator(".terme.terme-ouvert")).to_have_count(0)
    expect(second).to_be_focused()


def test_bulle_nommee_et_lisible_sans_javascript(navigateur, jeu, url, request):
    from .conftest import _cloturer, _ouvrir_contexte, _page_surveillee
    contexte = _ouvrir_contexte(navigateur, etat=jeu["etat"], java_script_enabled=False)
    page = _page_surveillee(request, contexte)
    try:
        page.goto(url("/"))
        bouton = page.get_by_role("button", name="Explication : Reste dû")
        bulle = page.locator("#" + bouton.get_attribute("aria-controls"))
        expect(bulle).to_be_hidden()
        bouton.focus()
        expect(bulle).to_be_visible()
        expect(bulle).to_contain_text("Ce qu'il reste à payer")
    finally:
        _cloturer(request, contexte, page)


def test_lexique_recherche_au_fil_de_la_frappe(page, url):
    page.goto(url("/lexique/"))
    total = page.locator(".lexique-entree").count()
    assert total >= 40
    champ = page.get_by_label("Chercher un mot", exact=True)
    champ.fill("modérateur")
    expect(page.locator("#terme-ticket_moderateur")).to_be_visible()
    expect(page.locator("#terme-ald")).to_be_hidden()
    visibles = page.locator(".lexique-entree:visible").count()
    assert 0 < visibles < total
    expect(page.locator("#compte-lexique")).to_have_text(
        f"{visibles} mot{'s' if visibles > 1 else ''} sur {total}.")
    champ.fill("zzz introuvable")
    expect(page.locator("#lexique-vide")).to_be_visible()
    champ.fill("")
    expect(page.locator(".lexique-entree:visible")).to_have_count(total)


def test_mise_en_route_etapes_et_progression(page, url):
    page.goto(url("/mise-en-route/?etape=2"))
    expect(page.get_by_role("heading", name=re.compile("Étape 2 sur 5"))).to_be_visible()
    etape2 = page.locator("#progression-mise-en-route .progression-etape").nth(1)
    bic = page.get_by_label("BIC", exact=True)

    def saisir(valeur):
        bic.fill(valeur)
        with page.expect_response(lambda r: "/mise-en-route/progression/" in r.url):
            with attendre_edition(page):
                bic.press("Tab")
        attendre_htmx(page)

    # Le jeu de démonstration a déjà un compte bancaire complet : on vide le BIC…
    saisir("")
    etape2 = page.locator("#progression-mise-en-route .progression-etape").nth(1)
    expect(etape2.locator(".progression-etat")).to_have_text("à faire")
    # … puis on le remplit : la progression se met à jour sans recharger la page.
    saisir("ABCDFRPPXXX")
    etape2 = page.locator("#progression-mise-en-route .progression-etape").nth(1)
    expect(etape2).to_have_class(re.compile(r"etape-fait"))
    expect(etape2.locator(".progression-etat")).to_have_text("fait")
    _capture(page, "ux-mise-en-route.png")
    # On passe aux étapes suivantes : chacune renvoie vers son écran existant.
    for numero, lien in ((3, re.compile("tarifs")), (4, "Ouvrir l'écran Sauvegarde"),
                         (5, "Ouvrir le réglage des e-mails")):
        with page.expect_navigation():
            page.locator(".navigation-etapes .bouton-principal").tap()
        expect(page.get_by_role("heading", name=re.compile(f"Étape {numero} sur 5"))).to_be_visible()
        expect(page.locator(".etape-mise-en-route .bouton-principal")).to_contain_text(lien)
    with page.expect_navigation():
        page.get_by_role("link", name="Terminer et revenir à l'accueil").tap()
    expect(page).to_have_url(re.compile(r"/$"))


def test_bandeau_mise_en_route_ne_plus_afficher(page, url):
    page.goto(url("/"))
    bandeau = page.locator(".bandeau-mise-en-route")
    if bandeau.count() == 0:
        pytest.skip("Le jeu de démonstration a déjà toutes les étapes faites.")
    expect(bandeau).to_contain_text("Mise en route")
    with page.expect_navigation():
        bandeau.get_by_role("button", name="Ne plus afficher").tap()
    expect(page.locator(".bandeau-mise-en-route")).to_have_count(0)
    page.reload()
    expect(page.locator(".bandeau-mise-en-route")).to_have_count(0)


@pytest.mark.parametrize("chemin", ["/", "/mise-en-route/?etape=1", "/mise-en-route/?etape=4",
                                    "/lexique/"])
@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_nouveaux_ecrans_tactiles(nouvelle_page, url, chemin, largeur, hauteur):
    from .tactile import cibles_trop_petites, champs_sans_libelle, defilement_horizontal
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url(chemin))
    assert champs_sans_libelle(page) == []
    assert defilement_horizontal(page) == 0
    petites = [c for c in cibles_trop_petites(page, 44) if "arbre" not in c]
    assert petites == [], petites


# --- Recherche unique (templates/socle/_recherche.html) ------------------------------------

SORTIES = Path(__file__).resolve().parents[2] / "sorties"
QUESTION = "Quelles factures sont encore impayées ?"


@pytest.fixture
def recherche_dans_base(settings):
    """La case de recherche est incluse dans base.html (zone de travail) : la fixture le
    vérifie seulement — elle n'ajoute plus rien, pour ne pas la rendre deux fois."""
    base = (settings.BASE_DIR / "templates" / "base.html").read_text(encoding="utf-8")
    assert base.count('{% include "socle/_recherche.html" %}') == 1


def _patient_trouvable():
    """Un patient du jeu fictif que ses trois premières lettres font apparaître dans les
    cinq premiers résultats."""
    from apps.referentiels.models import Patient
    from apps.socle import recherche

    for patient in Patient.objects.actifs().order_by("pk"):
        debut = patient.nom[:3]
        groupes = recherche.chercher(debut)
        titres = [r.titre for g in groupes if g.nom == "Patients" for r in g.resultats]
        if patient.reference in titres:
            return patient, debut
    pytest.skip("Aucun patient fictif trouvable par trois lettres.")


def _zone_dans_l_ecran(page, selecteur: str) -> None:
    boite = page.locator(selecteur).bounding_box()
    largeur = page.viewport_size["width"]
    hauteur = page.viewport_size["height"]
    assert boite["x"] >= 0 and boite["x"] + boite["width"] <= largeur + 1, boite
    assert boite["y"] >= 0 and boite["y"] + boite["height"] <= hauteur + 1, boite


def _theme(page, theme: str) -> None:
    page.evaluate(f"localStorage.setItem('ortho-theme', '{theme}')")
    page.reload()


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_recherche_trois_lettres_puis_toucher_le_patient(nouvelle_page, url, recherche_dans_base,
                                                          largeur, hauteur):
    from .tactile import cibles_trop_petites, defilement_horizontal

    patient, debut = _patient_trouvable()
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url("/taches/"))
    champ = page.locator("#recherche-champ")
    if largeur < 1024:
        expect(champ).to_be_hidden()  # portrait : une loupe
        SORTIES.mkdir(exist_ok=True)
        page.screenshot(path=str(SORTIES / "recherche-loupe-portrait.png"))
        page.locator("#recherche-loupe").tap()
    else:
        expect(page.locator("#recherche-loupe")).to_be_hidden()
    expect(champ).to_be_visible()
    champ.tap()
    champ.press_sequentially(debut, delay=40)
    option = page.locator("#recherche-panneau .recherche-option").filter(
        has_text=patient.reference)
    expect(option.first).to_be_visible()
    expect(champ).to_have_attribute("aria-expanded", "true")
    assert defilement_horizontal(page) == 0
    _zone_dans_l_ecran(page, "#recherche-deroulant")
    petites = [c for c in cibles_trop_petites(page, 44) if "arbre" not in c]
    assert petites == [], petites
    with page.expect_navigation():
        option.first.tap()
    expect(page).to_have_url(re.compile(rf"/dossiers/patients/{patient.pk}/$"))


def test_recherche_au_clavier(page, url, recherche_dans_base):
    page.goto(url("/taches/"))
    champ = page.locator("#recherche-champ")
    page.locator("h1").first.click()
    page.keyboard.press("/")
    expect(champ).to_be_focused()
    page.keyboard.type("relances dues")
    deroulant = page.locator("#recherche-deroulant")
    expect(deroulant).to_be_visible()
    expect(page.locator("#recherche-panneau")).to_contain_text("Relances dues")
    page.keyboard.press("ArrowDown")
    premiere = page.locator("#recherche-panneau .recherche-option").first
    expect(premiere).to_have_class(re.compile("recherche-actif"))
    expect(champ).to_have_attribute("aria-activedescendant", premiere.get_attribute("id"))
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    expect(premiere).to_have_class(re.compile("recherche-actif"))
    page.keyboard.press("Escape")
    expect(deroulant).to_be_hidden()
    expect(champ).to_have_attribute("aria-expanded", "false")
    page.keyboard.press("ArrowDown")  # rouvre, sans requête de plus
    expect(deroulant).to_be_visible()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"/relances/revue/\?etape=4$"))


def test_recherche_entree_sans_choix_mene_a_la_page_complete(page, url, recherche_dans_base):
    page.goto(url("/taches/"))
    champ = page.locator("#recherche-champ")
    champ.fill("tarifs")
    with page.expect_navigation():
        champ.press("Enter")
    expect(page).to_have_url(re.compile(r"/recherche/\?q=tarifs$"))
    expect(page.locator("main").get_by_role("link", name="Tarifs et nomenclature")).to_be_visible()


def test_toucher_dehors_ferme_le_panneau(page, url, recherche_dans_base):
    page.goto(url("/taches/"))
    page.locator("#recherche-champ").fill("sauvegarde")
    deroulant = page.locator("#recherche-deroulant")
    expect(deroulant).to_be_visible()
    page.locator("h1").first.tap()
    expect(deroulant).to_be_hidden()


def _debut_le_plus_riche() -> str:
    """Trois lettres du jeu fictif qui font apparaître le plus de groupes (capture)."""
    from apps.referentiels.models import Contact, Lieu, Patient
    from apps.socle import recherche

    debuts = {o.nom[:3] for o in Patient.objects.actifs()} | {
        o.nom[:3] for o in Contact.objects.actifs()} | {
        o.nom_affichage[:3] for o in Lieu.objects.actifs()}
    return max(sorted(debuts), key=lambda d: (len(recherche.chercher(d)), d))


@pytest.mark.parametrize("theme", ["sombre", "clair"])
def test_capture_du_panneau(nouvelle_page, url, recherche_dans_base, theme):
    debut = _debut_le_plus_riche()
    page = nouvelle_page(viewport={"width": 1440, "height": 960})
    page.goto(url("/taches/"))
    _theme(page, theme)
    SORTIES.mkdir(exist_ok=True)
    page.screenshot(path=str(SORTIES / f"recherche-barre-{theme}.png"))
    champ = page.locator("#recherche-champ")
    champ.tap()
    champ.press_sequentially(debut, delay=40)
    expect(page.locator("#recherche-panneau .recherche-groupe").first).to_be_visible()
    page.keyboard.press("ArrowDown")
    SORTIES.mkdir(exist_ok=True)
    page.screenshot(path=str(SORTIES / f"recherche-panneau-{theme}.png"))


@pytest.mark.parametrize("theme, largeur, hauteur", [("sombre", 1440, 960),
                                                      ("clair", 1440, 960),
                                                      ("sombre", 960, 1440)])
def test_question_a_l_assistant_puis_toucher_le_lien(nouvelle_page, url, recherche_dans_base,
                                                     theme, largeur, hauteur):
    from apps.assistant import essais, services

    from .tactile import defilement_horizontal

    essais.allumer()
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url("/taches/"))
    _theme(page, theme)
    if largeur < 1024:
        page.locator("#recherche-loupe").tap()
    champ = page.locator("#recherche-champ")
    champ.fill(QUESTION)
    demander = page.get_by_role("option", name=re.compile("Demander à l'assistant"))
    expect(demander).to_be_visible()
    demander.tap()
    expect(page.locator("#recherche-assistant")).to_contain_text(
        "L'assistant cherche… (cela peut prendre une minute)")
    with essais.reponses_simulees({"socle.question": {
            "destination": "impayes", "terme": None, "mots": ["impayées"]}}):
        assert services.traiter_file() == 1
    lien = page.get_by_role("button", name="Ouvrir : Factures en attente de paiement")
    expect(lien).to_be_visible()
    # Rien ne s'est ouvert sans le geste de l'utilisateur.
    expect(page).to_have_url(re.compile(r"/taches/$"))
    assert defilement_horizontal(page) == 0
    _zone_dans_l_ecran(page, "#recherche-deroulant")
    SORTIES.mkdir(exist_ok=True)
    orientation = "paysage" if largeur > hauteur else "portrait"
    page.screenshot(path=str(SORTIES / f"recherche-question-{theme}-{orientation}.png"))
    with page.expect_navigation():
        lien.tap()
    expect(page).to_have_url(re.compile(r"/paiements/$"))


def test_question_absente_si_assistant_eteint(page, url, recherche_dans_base):
    page.goto(url("/taches/"))
    page.locator("#recherche-champ").fill(QUESTION)
    expect(page.locator("#recherche-deroulant")).to_be_visible()
    expect(page.get_by_role("option", name=re.compile("Demander à l'assistant"))).to_have_count(0)
