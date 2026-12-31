"""Écran « À vérifier » de l'assistant dans un vrai navigateur : une compétence factice, des
réponses simulées (aucun appel réseau), accepter une proposition, « Tout accepter », le
groupe disparaît sans recharger la page ; pastille du menu ; 1440 × 960 et 960 × 1440,
thèmes sombre et clair, sans débordement ni cible trop petite.

La pastille n'est pas encore dans templates/base.html (autre chantier) : le test l'ajoute
dans la page reçue, juste après « Tâches », telle que la balise {% pastille_assistant %}
la rend."""
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import attendre_reponse

pytestmark = pytest.mark.interface

CODE = "test.interface"
SORTIES = Path(__file__).resolve().parents[2] / "sorties"
SCHEMA = {"type": "object", "properties": {"libelle": {"type": "string"}},
          "required": ["libelle"], "additionalProperties": False}


@pytest.fixture
def competence():
    from apps.assistant import registre
    from apps.assistant.registre import Competence, ProjetProposition
    from connecteurs.ia import RequeteIA

    def preparer(demande):
        return RequeteIA(systeme="Propose.", utilisateur="?", schema=SCHEMA, max_jetons=50)

    def interpreter(demande, reponse):
        return [ProjetProposition(champ=champ, libelle=libelle, valeur=valeur)
                for champ, libelle, valeur in demande.entree["valeurs"]]

    def accepter(proposition, utilisateur, valeur):
        tache = proposition.objet()
        if proposition.champ == "libelle":
            tache.libelle = valeur
            tache.save(update_fields=["libelle"])

    registre.enregistrer(Competence(
        code=CODE, libelle="Relire la tâche (essai)", preparer=preparer,
        interpreter=interpreter, accepter=accepter,
        exemple=lambda demande: {"libelle": "x"},
        titre_objet=lambda tache: f"Tâche fictive n°{tache.pk}",
        url_objet=lambda tache: "/taches/",
        description="Propose un libellé plus clair (essai)."))
    yield
    registre._competences.pop(CODE, None)


def _preparer(competence):
    """Deux tâches fictives, chacune avec ses propositions, traitées tout de suite."""
    from apps.assistant import essais, services
    from apps.socle.models import Tache

    essais.allumer()
    taches = []
    jeux = [
        [("libelle", "Libellé", "Appeler le secrétariat fictif"),
         ("date", "Échéance", "2026-11-20"),
         ("urgent", "Urgent", True)],
        [("libelle", "Libellé", "Relancer la famille fictive"),
         ("note", "Note", "Une note proposée assez longue pour s'afficher dans une zone de "
                          "texte de plusieurs lignes si on la corrige.")],
    ]
    with essais.reponses_simulees({CODE: {"libelle": "x"}}):
        for valeurs in jeux:
            tache = Tache.objects.create(type=Tache.Type.LIBRE, libelle="Tâche fictive")
            services.traiter(services.demander(CODE, objet=tache, entree={"valeurs": valeurs}))
            taches.append(tache)
    return taches


def _injecter_pastille(page):
    from apps.assistant import rendu

    def remplacer(route):
        if route.request.resource_type != "document":
            route.continue_()
            return
        reponse = route.fetch()
        corps = reponse.text()
        if "assistant-pastille" not in corps:
            chemin = route.request.url.split("://", 1)[1].split("/", 1)[1]
            pastille = rendu.rendre_pastille("/" + chemin)
            corps = corps.replace(">Tâches</a>", ">Tâches</a>\n      " + pastille, 1)
        route.fulfill(response=reponse, body=corps)

    page.route("**/*", remplacer)


def _controles_tactiles(page):
    from .tactile import cibles_trop_petites, champs_sans_libelle, defilement_horizontal

    assert defilement_horizontal(page) == 0
    assert champs_sans_libelle(page) == []
    petites = [c for c in cibles_trop_petites(page, 44) if "arbre" not in c]
    assert petites == [], petites


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_verifier_a_la_chaine(nouvelle_page, url, competence, largeur, hauteur):
    from apps.socle.models import Tache

    premiere, seconde = _preparer(competence)
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    _injecter_pastille(page)
    page.goto(url("/assistant/a-verifier/"))
    expect(page.get_by_role("heading", name="À vérifier", exact=True)).to_be_visible()
    groupes = page.locator(".a-verifier-groupe:visible")
    expect(groupes).to_have_count(2)
    pastille = page.locator("#assistant-pastille")
    expect(pastille.locator(".assistant-compte")).to_have_text("2")
    expect(pastille).to_have_attribute("aria-current", "page")
    groupe_1 = page.locator(".a-verifier-groupe", has_text=f"Tâche fictive n°{premiere.pk}")
    groupe_2 = page.locator(".a-verifier-groupe", has_text=f"Tâche fictive n°{seconde.pk}")
    expect(groupe_1).to_contain_text("3 propositions à vérifier")
    expect(groupe_1.get_by_role("link", name="Ouvrir")).to_have_attribute("href", "/taches/")
    _controles_tactiles(page)

    # Correction typée : une date dans un sélecteur de date, oui/non en deux boutons.
    date = groupe_1.locator(".assistant-proposition", has_text="Échéance")
    date.locator("summary").tap()
    expect(date.locator("input[type=date]")).to_have_value("2026-11-20")
    urgent = groupe_1.locator(".assistant-proposition", has_text="Urgent")
    urgent.locator("summary").tap()
    expect(urgent.get_by_role("radio", name="Oui")).to_be_checked()
    note = groupe_2.locator(".assistant-proposition", has_text="Note")
    note.locator("summary").tap()
    expect(note.locator("textarea")).to_be_visible()
    _controles_tactiles(page)

    # Accepter une proposition depuis la liste : le groupe reste, avec une de moins.
    libelle = groupe_1.locator(".assistant-proposition", has_text="Libellé")
    with attendre_reponse(page, "/accepter/"):
        libelle.get_by_role("button", name="Accepter", exact=True).tap()
    expect(groupe_1).to_contain_text("2 propositions à vérifier")
    expect(groupe_1.locator(".assistant-proposition")).to_have_count(2)
    premiere.refresh_from_db()
    assert premiere.libelle == "Appeler le secrétariat fictif"

    # « Tout accepter » sur le second : il disparaît sans recharger la page.
    with attendre_reponse(page, "/assistant/propositions/tout-accepter/"):
        groupe_2.get_by_role("button", name="Tout accepter").tap()
    expect(groupes).to_have_count(1)
    assert Tache.objects.get(pk=seconde.pk).libelle == "Relancer la famille fictive"
    # La pastille se met à jour d'elle-même (événement « assistant-change »).
    expect(pastille.locator(".assistant-compte")).to_have_text("1")

    with attendre_reponse(page, "/assistant/propositions/tout-accepter/"):
        groupe_1.get_by_role("button", name="Tout accepter").tap()
    expect(groupes).to_have_count(0)
    expect(page.get_by_text("Rien à vérifier pour l'instant.")).to_be_visible()
    expect(pastille.locator(".assistant-compte")).to_have_count(0)
    _controles_tactiles(page)


@pytest.mark.parametrize("theme", ["sombre", "clair"])
def test_capture_de_l_ecran(nouvelle_page, url, competence, theme):
    from apps.assistant import essais, services
    from apps.socle.models import Tache
    from connecteurs.ia import IAInjoignable

    _preparer(competence)
    # Une demande en attente du réseau : bandeau « injoignable » et « Réessayer maintenant ».
    essais.allumer(fournisseur="maison")  # D132 : cas de l'ordinateur de la maison
    demande = services.demander(CODE, objet=Tache.objects.create(
        type=Tache.Type.LIBRE, libelle="Tâche fictive"), entree={"valeurs": []})

    def panne(requete):
        raise IAInjoignable("L'assistant est injoignable.")

    with essais.reponses_simulees({CODE: panne}):
        services.traiter(demande)
    page = nouvelle_page(viewport={"width": 1440, "height": 960})
    _injecter_pastille(page)
    page.goto(url("/assistant/a-verifier/"))
    if theme == "clair":
        page.evaluate("document.documentElement.setAttribute('data-theme', 'clair')")
    bandeau = page.locator(".a-verifier-bandeau")
    expect(bandeau).to_contain_text("L'assistant est injoignable : il reprendra dès que la "
                                     "tablette sera sur le réseau de la maison. 1 demande "
                                     "attend.")
    _controles_tactiles(page)
    SORTIES.mkdir(exist_ok=True)
    page.screenshot(path=str(SORTIES / f"assistant-a-verifier-{theme}.png"), full_page=False)
    with attendre_reponse(page, "/assistant/demandes/relancer-tout/"):
        bandeau.get_by_role("button", name="Réessayer maintenant").tap()
    expect(page.locator(".a-verifier-bandeau")).to_have_count(0)
    expect(page.locator("#a-verifier-etat")).to_contain_text("Nouvel essai demandé pour 1 demande.")


# --- Décisions D110 et D112 du 22/11/2026 : l'accueil -------------------------------------------


def _deux_a_trier_et_un_probleme():
    """Deux e-mails fictifs à trier et un problème enregistré, seuls de leur sorte."""
    from datetime import timedelta

    from apps.assistant.models import EtatMessage, MessageRecu
    from apps.socle import horloge, journaux
    from apps.socle.models import Incident

    maintenant = horloge.maintenant()
    MessageRecu.objects.filter(etat=EtatMessage.A_TRIER).update(vu_le=maintenant)
    Incident.objects.filter(vu=False).update(vu=True, vu_le=maintenant)
    messages = [MessageRecu.objects.create(
        identifiant=f"<interface-a-trier-{i}@exemple.invalid>", expediteur_nom=nom,
        expediteur_adresse=adresse, objet=objet, texte=texte, etat=EtatMessage.A_TRIER,
        recu_le=maintenant - timedelta(hours=i + 1))
        for i, (nom, adresse, objet, texte) in enumerate([
            ("Lettre d'information fictive", "info@exemple.invalid",
             "Les nouveautés du mois de novembre",
             "Bonjour, découvrez ce mois-ci nos nouveaux ateliers fictifs, nos horaires "
             "d'hiver et le programme des conférences. Inscription gratuite."),
            ("Mairie fictive", "mairie@exemple.invalid", "Travaux rue des Exemples",
             "Madame, Monsieur,\nla rue des Exemples sera fermée à la circulation du 1er au "
             "5 décembre pour des travaux de voirie.")])]
    try:
        raise RuntimeError("panne fictive")
    except RuntimeError as erreur:
        journaux.noter_incident(journaux.ORIGINE_ENTRETIEN, erreur, chemin="essai")
    return messages


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_accueil_messages_a_trier_et_probleme_a_voir(nouvelle_page, url, largeur, hauteur):
    messages = _deux_a_trier_et_un_probleme()
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url("/"))
    lignes = page.locator("a.message-a-trier")
    expect(lignes).to_have_count(2)
    expect(page.locator(".messages-a-trier-titre")).to_have_text("2 messages à trier")
    expect(lignes.first).to_contain_text("Lettre d'information fictive")
    expect(lignes.first).to_contain_text("Les nouveautés du mois de novembre")
    expect(lignes.nth(1)).to_contain_text("Mairie fictive")
    for ligne in (lignes.first, lignes.nth(1)):
        boite_ligne = ligne.bounding_box()
        assert boite_ligne["height"] >= 44 and boite_ligne["width"] >= 44
    # L'aperçu tient sur une ligne (coupé par des points de suspension).
    apercu = lignes.first.locator(".message-a-trier-apercu")
    assert apercu.evaluate("e => e.scrollHeight <= e.clientHeight + 2")
    probleme = page.locator(".avertissement a", has_text="1 problème à voir")
    expect(probleme).to_have_attribute("href", "/journal/#incidents")
    assert probleme.bounding_box()["height"] >= 44

    from .tactile import defilement_horizontal

    assert defilement_horizontal(page) == 0
    SORTIES_2211 = SORTIES / "retours-2211"
    SORTIES_2211.mkdir(parents=True, exist_ok=True)
    nom = "paysage" if largeur > hauteur else "portrait"
    page.locator("#demandes-recues").screenshot(
        path=str(SORTIES_2211 / f"accueil-a-trier-sombre-{nom}.png"))
    page.screenshot(path=str(SORTIES_2211 / f"accueil-sombre-{nom}.png"), full_page=True)

    # Un toucher ouvre le message ; « C'est fait » l'écarte de l'accueil.
    with page.expect_navigation():
        lignes.first.tap()
    expect(page).to_have_url(url(f"/assistant/boite/messages/{messages[0].pk}/"))
    expect(page.get_by_text("Message à trier :")).to_be_visible()
    with page.expect_navigation():
        page.get_by_role("button", name="C'est fait : retirer de l'accueil").tap()
    page.goto(url("/"))
    expect(page.locator("a.message-a-trier")).to_have_count(1)
    expect(page.locator(".messages-a-trier-titre")).to_have_text("1 message à trier")

    # « Vu » sur l'écran Journal : le signalement disparaît.
    with page.expect_navigation():
        probleme.tap()
    with page.expect_navigation():
        page.get_by_role("button", name="Tout marquer « Vu »").tap()
    page.goto(url("/"))
    expect(page.locator(".avertissement", has_text="problème à voir")).to_have_count(0)


# --- Décisions D120 et D121 du 22/11/2026 : clé du modèle payant, deux plages ----------------


def test_cle_du_modele_payant_et_deux_plages(nouvelle_page, url, monkeypatch):
    """La clé (FICTIVE) se colle dans un champ masqué, sans micro, part dans un coffre EN
    MÉMOIRE et n'est plus jamais affichée ; les deux plages se lisent sur deux lignes.
    Capture de l'écran en thème sombre, 1440 × 960."""
    from apps.assistant import cle as cle_payant
    from apps.sauvegarde.coffre import CoffreMemoire

    coffre = CoffreMemoire()
    monkeypatch.setattr(cle_payant, "_coffre", lambda: coffre)
    cle_fictive = "sk-ant-cle-fictive-interface-0123456789abcdef"
    page = nouvelle_page(viewport={"width": 1440, "height": 960})
    page.goto(url("/assistant/"))
    zone = page.locator("#assistant-cle")
    expect(zone.locator("#assistant-cle-etat")).to_have_text("Aucune clé.")
    champ = page.locator("#assistant-cle-saisie")
    expect(champ).to_have_attribute("type", "password")
    expect(champ).to_have_attribute("autocomplete", "off")
    expect(zone.locator(".dictee-micro")).to_have_count(0)  # aucun micro sur la clé
    plages = page.locator("#assistant-plage")
    expect(plages.locator("#assistant-plage-1 select")).to_have_count(2)
    expect(plages.locator("#assistant-plage-2 select")).to_have_count(2)
    # D132 : modèle payant par défaut ; les heures (de la maison) restent réglables.
    expect(page.locator("#assistant-etat-plage")).to_contain_text(
        "à toute heure (modèle payant)")
    dossier = SORTIES / "retours-2211"
    dossier.mkdir(parents=True, exist_ok=True)
    zone.evaluate("e => e.scrollIntoView({block: 'center'})")
    page.screenshot(path=str(dossier / "assistant-cle-a-saisir-sombre.png"), full_page=False)
    champ.fill(cle_fictive)
    with page.expect_navigation():
        zone.get_by_role("button", name="Enregistrer la clé").tap()
    expect(page.locator("#assistant-cle-etat")).to_contain_text("Clé enregistrée le ")
    assert coffre.lire(cle_payant.NOM_COFFRE) == cle_fictive
    assert cle_fictive not in page.content() and cle_fictive[-8:] not in page.content()
    expect(page.locator("#assistant-cle summary", has_text="Remplacer")).to_be_visible()
    expect(page.locator("#assistant-cle summary", has_text="Retirer la clé")).to_be_visible()
    _controles_tactiles(page)
    page.locator("#assistant-cle").evaluate("e => e.scrollIntoView({block: 'center'})")
    page.screenshot(path=str(dossier / "assistant-cle-sombre.png"), full_page=False)
    page.locator("#assistant-plage").evaluate("e => e.scrollIntoView({block: 'center'})")
    page.screenshot(path=str(dossier / "assistant-plages-sombre.png"), full_page=False)
    page.screenshot(path=str(dossier / "assistant-ecran-sombre.png"), full_page=True)
