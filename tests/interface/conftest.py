"""Tests d'interface dans un vrai navigateur (Playwright, API synchrone).

- Navigateur : le Chrome ou l'Edge déjà installé, jamais téléchargé. Canal choisi par
  ``ORTHO_NAVIGATEUR_TESTS`` (défaut ``chrome``, repli ``msedge``) ; sans navigateur
  utilisable, les tests sont ignorés. Fenêtre tactile ``ORTHO_FENETRE_TESTS`` (défaut
  ``1440x960``, portrait ``960x1440``).
- Serveur : ``live_server`` de pytest-django (base de test en mémoire, partagée avec le
  fil du serveur), fichiers statiques servis par les « finders ».
- Données : le jeu de démonstration FICTIF (``apps.socle.demonstration.peupler``)
  construit une seule fois par session, à une date fixe ; la base et le dossier des
  documents sont restaurés à l'identique avant chaque test (copie SQLite par l'API
  ``backup``), ce qui garde les tests indépendants sans reconstruire le jeu.
- Horloge : jour fixe (jeudi 12/11/2026), l'heure avance avec le temps réel depuis le
  début du test.
- Connexion par le formulaire réel une fois par session ; l'état de session
  (``storage_state``) est réutilisé, la ligne de session faisant partie de la copie.
- Aucun envoi réel (connecteurs en simulation), aucun gestionnaire d'identifiants de
  Windows, aucun Explorateur lancé, PDF minimal sans navigateur.
- En cas d'échec : capture d'écran et HTML dans ``sorties/interface-echecs/``.
- Chaque test échoue aussi sur une erreur JavaScript, une erreur de console, une réponse
  5xx ou un fichier statique introuvable.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
from datetime import date, datetime, time, timezone as tz
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

RACINE = Path(__file__).resolve().parents[2]
DOSSIER_ECHECS = RACINE / "sorties" / "interface-echecs"
JOUR = date(2026, 11, 12)  # jeudi
GRAINE = 1
NOM_COMPTE = "ortho-fictive-interface"
MOT_DE_PASSE = "Fictif-mot-de-passe-interface-2026"


def _fenetre() -> tuple[int, int]:
    """Taille de fenêtre des tests : ``ORTHO_FENETRE_TESTS`` = « 1440x960 » (Surface Pro 10
    en paysage, défaut) ou « 960x1440 » (portrait)."""
    valeur = os.environ.get("ORTHO_FENETRE_TESTS", "1440x960").lower().replace("×", "x")
    largeur, _, hauteur = valeur.partition("x")
    try:
        return int(largeur), int(hauteur)
    except ValueError:
        raise pytest.UsageError(f"ORTHO_FENETRE_TESTS invalide : {valeur!r} (ex. 960x1440)")


LARGEUR, HAUTEUR = _fenetre()
DELAI_MS = 15_000


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    rapport = yield
    setattr(item, f"rapport_{rapport.when}", rapport)
    return rapport


# --- Navigateur ----------------------------------------------------------------------------


def _canaux() -> list[str]:
    choisi = os.environ.get("ORTHO_NAVIGATEUR_TESTS", "chrome").strip() or "chrome"
    return [choisi] + [c for c in ("chrome", "msedge") if c != choisi]


@pytest.fixture(scope="session")
def playwright_session():
    precedent = os.environ.get("DJANGO_ALLOW_ASYNC_UNSAFE")
    # L'API synchrone de Playwright garde une boucle asyncio dans le fil des tests :
    # sans ce réglage, Django refuse les requêtes en base du code de test.
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_api.sync_playwright() as p:
        yield p
    if precedent is None:
        os.environ.pop("DJANGO_ALLOW_ASYNC_UNSAFE", None)
    else:
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = precedent


@pytest.fixture(scope="session")
def navigateur(playwright_session):
    erreurs = []
    for canal in _canaux():
        try:
            nav = playwright_session.chromium.launch(
                channel=canal, headless=True,
                args=["--use-fake-device-for-media-stream"])
        except Exception as exc:  # canal absent du poste
            erreurs.append(f"{canal} : {str(exc).splitlines()[0]}")
            continue
        nav.canal = canal
        yield nav
        nav.close()
        return
    pytest.skip("Aucun navigateur Chrome ou Edge utilisable : " + " ; ".join(erreurs))


# --- Environnement de l'application ------------------------------------------------------


class HorlogeTest:
    """Jour fixe ; l'heure avance avec le temps réel depuis ``repartir()``."""

    def __init__(self):
        self.origine = datetime.combine(JOUR, time(9, 0), tzinfo=tz.utc)
        self.repartir()

    def repartir(self):
        self.debut = datetime.now(tz.utc)

    def __call__(self) -> datetime:
        return self.origine + (datetime.now(tz.utc) - self.debut)


@pytest.fixture(scope="session")
def environnement_session():
    """Réglages et remplacements valables pour toute la session d'interface."""
    import keyring
    from django.test import override_settings
    from keyring.backends.fail import Keyring as TrousseauRefus

    from apps.sauvegarde.coffre import CoffreMemoire

    horloge = HorlogeTest()
    etat = {"coffre": CoffreMemoire()}
    lancements: list[list[str]] = []
    precedent_trousseau = keyring.get_keyring()
    keyring.set_keyring(TrousseauRefus())
    mp = pytest.MonkeyPatch()
    mp.setattr("apps.socle.horloge.maintenant", horloge)
    mp.setattr("apps.soins2000.services._lanceur_systeme",
               lambda arguments: lancements.append(list(arguments)))
    mp.setattr("apps.sauvegarde.views._coffre", lambda: etat["coffre"])
    reglages = override_settings(
        CONNECTEURS_MODE_SIMULATION=True,
        FACTURATION_GENERATEUR_PDF="apps.socle.demonstration.pdf_minimal",
        RELANCES_GENERATEUR_PDF="apps.socle.demonstration.pdf_minimal",
        BILANS_GENERATEUR_PDF="apps.socle.demonstration.pdf_minimal",
    )
    reglages.enable()
    try:
        yield {"horloge": horloge, "etat": etat, "lancements": lancements,
               "nouveau_coffre": CoffreMemoire}
    finally:
        reglages.disable()
        mp.undo()
        keyring.set_keyring(precedent_trousseau)


def _copier_base(source, destination) -> None:
    source.backup(destination)


def _brut():
    from django.db import connection

    connection.ensure_connection()
    return connection.connection


@pytest.fixture(scope="session")
def jeu(django_db_setup, django_db_blocker, environnement_session, live_server, navigateur):
    """Jeu de démonstration construit une fois, compte de test connecté une fois, puis
    copie de la base (session comprise) et du dossier des documents."""
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group

    from apps.socle import demonstration
    from apps.socle.models import GROUPE_ORTHOPHONISTE, ROLES

    documents = Path(settings.DOCUMENTS_DIR)
    copie_documents = Path(settings.DATA_DIR) / "interface-copie-documents"
    with django_db_blocker.unblock():
        base_vide = sqlite3.connect(":memory:", check_same_thread=False)
        _copier_base(_brut(), base_vide)
        # Les rôles viennent d'une migration : un test « transactionnel » lancé plus tôt
        # dans la même session vide la base et les emporte. On les recrée au besoin.
        for role in ROLES:
            Group.objects.get_or_create(name=role)
        compte = get_user_model().objects.create_user(username=NOM_COMPTE,
                                                      password=MOT_DE_PASSE)
        compte.groups.add(Group.objects.get(name=GROUPE_ORTHOPHONISTE))
        resume = demonstration.peupler(graine=GRAINE, aujourd_hui=JOUR,
                                       generer_pdf=demonstration.pdf_minimal,
                                       utilisateur=compte)
        # Connexion par le formulaire réel, une fois pour toute la session.
        contexte = navigateur.new_context(viewport={"width": LARGEUR, "height": HAUTEUR})
        page = contexte.new_page()
        page.goto(live_server.url + "/connexion/")
        page.fill("input[name=username]", NOM_COMPTE)
        page.fill("input[name=password]", MOT_DE_PASSE)
        with page.expect_navigation():
            page.click("button[type=submit]")
        assert "/connexion/" not in page.url, "La connexion du compte de test a échoué."
        etat = contexte.storage_state()
        contexte.close()
        base_demo = sqlite3.connect(":memory:", check_same_thread=False)
        _copier_base(_brut(), base_demo)
        if copie_documents.exists():
            shutil.rmtree(copie_documents)
        if documents.exists():
            shutil.copytree(documents, copie_documents)
        _copier_base(base_vide, _brut())
    yield {"resume": resume, "etat": etat, "base_demo": base_demo,
           "documents": documents, "copie_documents": copie_documents,
           "compte": NOM_COMPTE, "mot_de_passe": MOT_DE_PASSE}
    with django_db_blocker.unblock():
        _copier_base(base_vide, _brut())


@pytest.fixture(autouse=True)
def base_restauree(request, jeu, environnement_session, transactional_db, live_server):
    """Avant chaque test : base et documents du jeu de démonstration, à l'identique."""
    _copier_base(jeu["base_demo"], _brut())
    documents, copie = jeu["documents"], jeu["copie_documents"]
    if documents.exists():
        shutil.rmtree(documents)
    if copie.exists():
        shutil.copytree(copie, documents)
    else:
        documents.mkdir(parents=True)
    environnement_session["horloge"].repartir()
    environnement_session["lancements"].clear()
    environnement_session["etat"]["coffre"] = environnement_session["nouveau_coffre"]()
    yield


@pytest.fixture
def url(live_server):
    def construire(chemin: str) -> str:
        return live_server.url + chemin
    return construire


# --- Pages -------------------------------------------------------------------------------


class Surveillance:
    """Erreurs JavaScript, erreurs de console, réponses 5xx et statiques introuvables."""

    RESSOURCE_4XX = re.compile(r"Failed to load resource: the server responded with a "
                               r"status of 4\d\d")

    def __init__(self):
        self.erreurs: list[str] = []
        self.ignorer: list[re.Pattern] = []

    def autoriser(self, motif: str) -> None:
        """Erreur de console attendue par le test (par exemple caméra refusée)."""
        self.ignorer.append(re.compile(motif))

    def _noter(self, texte: str) -> None:
        if not any(m.search(texte) for m in self.ignorer):
            self.erreurs.append(texte)

    def brancher(self, page) -> None:
        page.on("pageerror", lambda exc: self._noter(f"Erreur JavaScript : {exc}"))
        page.on("console", self._console)
        page.on("response", self._reponse)

    def _console(self, message) -> None:
        if message.type == "error" and not self.RESSOURCE_4XX.search(message.text):
            self._noter(f"Console : {message.text}")

    def _reponse(self, reponse) -> None:
        if reponse.status >= 500:
            self._noter(f"Réponse {reponse.status} : {reponse.request.method} {reponse.url}")
        elif reponse.status == 404 and "/static/" in reponse.url:
            self._noter(f"Statique introuvable : {reponse.url}")


def _nom_fichier(nodeid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", nodeid)[-150:]


def _ouvrir_contexte(navigateur, *, etat=None, **options):
    reglages = {"viewport": {"width": LARGEUR, "height": HAUTEUR}, "has_touch": True,
                "locale": "fr-FR", "timezone_id": "Europe/Paris", "accept_downloads": True}
    reglages.update(options)
    if etat is not None:
        reglages["storage_state"] = etat
    contexte = navigateur.new_context(**reglages)
    contexte.set_default_timeout(DELAI_MS)
    return contexte


def _page_surveillee(request, contexte):
    page = contexte.new_page()
    surveillance = Surveillance()
    surveillance.brancher(page)
    page.surveillance = surveillance
    return page


def _cloturer(request, contexte, page):
    rapport = getattr(request.node, "rapport_call", None)
    try:
        if rapport is not None and rapport.failed:
            DOSSIER_ECHECS.mkdir(parents=True, exist_ok=True)
            nom = _nom_fichier(request.node.nodeid)
            for p_index, p in enumerate(contexte.pages):
                suffixe = "" if p_index == 0 else f"-{p_index}"
                try:
                    p.screenshot(path=str(DOSSIER_ECHECS / f"{nom}{suffixe}.png"),
                                 full_page=True)
                    (DOSSIER_ECHECS / f"{nom}{suffixe}.html").write_text(p.content(),
                                                                         encoding="utf-8")
                except Exception:
                    pass
        erreurs = list(page.surveillance.erreurs)
    finally:
        contexte.close()
    if erreurs and (rapport is None or rapport.passed):
        pytest.fail("Erreurs relevées pendant le test :\n" + "\n".join(erreurs))


@pytest.fixture
def contexte(request, navigateur, jeu):
    """Contexte connecté (état de session réutilisé), tactile, 1440 × 960."""
    ctx = _ouvrir_contexte(navigateur, etat=jeu["etat"])
    yield ctx


@pytest.fixture
def page(request, contexte):
    p = _page_surveillee(request, contexte)
    yield p
    _cloturer(request, contexte, p)


@pytest.fixture
def page_anonyme(request, navigateur, jeu):
    """Page sans session (connexion à faire)."""
    ctx = _ouvrir_contexte(navigateur)
    p = _page_surveillee(request, ctx)
    yield p
    _cloturer(request, ctx, p)


@pytest.fixture
def nouvelle_page(request, navigateur, jeu):
    """Fabrique de pages connectées avec des options de contexte particulières
    (permissions, presse-papiers…)."""
    ouverts = []

    def fabriquer(**options):
        ctx = _ouvrir_contexte(navigateur, etat=jeu["etat"], **options)
        p = _page_surveillee(request, ctx)
        ouverts.append((ctx, p))
        return p

    yield fabriquer
    for ctx, p in ouverts:
        _cloturer(request, ctx, p)
