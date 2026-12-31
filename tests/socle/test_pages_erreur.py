"""Pages d'erreur avec une sortie (retour d'essai du 22/11/2026).

Dans la fenêtre du logiciel (Chrome en mode application : ni barre d'adresse ni bouton
retour), une erreur affichait une page nue « Server Error (500) » : l'utilisateur restait
coincé. Les pages 400, 403, 404 et 500 du projet sont autonomes (pas de base.html, aucune
donnée, aucun processeur de contexte pour la 500), sans script en ligne, et donnent un
bouton « Revenir à l'accueil ». L'erreur 500 reste notée dans le rapport des problèmes
(modèle Incident, apps.socle.middleware.IncidentsMiddleware).

Mode non-DEBUG (config/settings_test.py) ; vues d'essai propres à ce module.
"""
import re

import pytest
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.template import loader
from django.urls import path

from apps.socle.models import Incident
from config.urls import urlpatterns as urlpatterns_du_logiciel

PHRASE_500 = ("Le logiciel a rencontré un problème.", "Rien n'a été perdu de ce qui était "
              "déjà enregistré.")
SECOURS = ("Si le logiciel reste bloqué : fermez la fenêtre, puis double-cliquez sur "
           "« Relancer Gestion orthophonique » sur le bureau.")


class ErreurDEssai(RuntimeError):
    """Exception levée exprès par la vue d'essai."""


def _vue_en_panne(request):
    raise ErreurDEssai("panne d'essai")


def _vue_interdite(request):
    raise PermissionDenied("refus d'essai")


def _vue_requete_invalide(request):
    raise SuspiciousOperation("requête d'essai invalide")


urlpatterns = [
    path("essai-erreurs/500/", _vue_en_panne),
    path("essai-erreurs/403/", _vue_interdite),
    path("essai-erreurs/400/", _vue_requete_invalide),
    *urlpatterns_du_logiciel,
]

pytestmark = [pytest.mark.django_db, pytest.mark.urls(__name__)]


@pytest.fixture
def navigateur(connecte):
    """Client connecté qui reçoit la page d'erreur au lieu de relever l'exception."""
    connecte.raise_request_exception = False
    return connecte


def _sortie_commune(page: str) -> None:
    html = page.replace("&#x27;", "'")
    assert 'href="/"' in html and "Revenir à l'accueil" in html
    # Bouton « page précédente » : présent mais caché, montré par erreurs/retour.js si la
    # page précédente est une page du logiciel.
    assert 'id="lien-page-precedente"' in html and "Revenir à la page précédente" in html
    assert re.search(r'<a [^>]*id="lien-page-precedente"[^>]*\bhidden\b', html)
    assert SECOURS in html
    # Aucun script en ligne : chaque <script> a une source statique.
    scripts = re.findall(r"<script\b[^>]*>", html)
    assert scripts and all('src="/static/' in s for s in scripts)
    assert "erreurs/retour.js" in html and "erreurs/erreurs.css" in html
    assert "onclick" not in html and "javascript:" not in html
    # Page autonome : ni la barre du logiciel, ni l'arborescence des dossiers.
    assert 'class="barre"' not in html and "bouton-arbre" not in html
    assert "Server Error" not in html


def _en_tetes(reponse) -> None:
    assert "script-src" in reponse["Content-Security-Policy"]
    assert "unsafe-inline" not in reponse["Content-Security-Policy"].split("script-src")[1] \
        .split(";")[0]
    assert "no-store" in reponse["Cache-Control"]


def test_500_page_avec_sortie_et_incident_note(navigateur, settings):
    assert settings.DEBUG is False
    avant = Incident.objects.count()
    reponse = navigateur.get("/essai-erreurs/500/")
    assert reponse.status_code == 500
    page = reponse.content.decode()
    for phrase in PHRASE_500:
        assert phrase.replace("'", "&#x27;") in page or phrase in page
    _sortie_commune(page)
    _en_tetes(reponse)
    # Rien du détail de l'erreur sur la page.
    assert "panne d'essai" not in page and "ErreurDEssai" not in page
    assert "Traceback" not in page
    # Déjà noté dans le rapport des problèmes (sans rien changer à journaux.py).
    assert Incident.objects.count() == avant + 1
    incident = Incident.objects.latest("horodatage")
    assert incident.chemin == "/essai-erreurs/500/" and incident.type_exception.endswith(
        "ErreurDEssai")


def test_500_rendu_sans_contexte_ni_base_de_donnees(django_assert_num_queries):
    """Django rend 500.html sans contexte : la page ne lit rien en base."""
    with django_assert_num_queries(0):
        page = loader.get_template("500.html").render()
    assert "Revenir à l&#x27;accueil" in page or "Revenir à l'accueil" in page
    assert "{%" not in page and "{{" not in page


def test_404_page_avec_sortie(navigateur):
    reponse = navigateur.get("/essai-erreurs/page-qui-n-existe-pas/")
    assert reponse.status_code == 404
    page = reponse.content.decode()
    assert "Cette page n&#x27;existe pas, ou plus." in page or \
        "Cette page n'existe pas, ou plus." in page
    _sortie_commune(page)
    _en_tetes(reponse)
    # L'adresse demandée n'est pas recopiée sur la page.
    assert "page-qui-n-existe-pas" not in page
    assert not Incident.objects.filter(chemin__contains="page-qui-n-existe-pas").exists()


def test_403_page_avec_sortie(navigateur):
    reponse = navigateur.get("/essai-erreurs/403/")
    assert reponse.status_code == 403
    page = reponse.content.decode()
    assert "Cette page ne vous est pas ouverte." in page
    assert "refus d" not in page
    _sortie_commune(page)
    _en_tetes(reponse)


def test_400_page_avec_sortie(navigateur):
    reponse = navigateur.get("/essai-erreurs/400/")
    assert reponse.status_code == 400
    page = reponse.content.decode()
    assert "compris cette demande" in page
    assert "invalide" not in page
    _sortie_commune(page)
    _en_tetes(reponse)


def test_formulaire_expire_page_avec_sortie(utilisateur):
    """Jeton de formulaire refusé (page restée ouverte trop longtemps) : la page de Django
    « Forbidden (403) CSRF » est remplacée par une page du logiciel, avec une sortie."""
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    client.force_login(utilisateur)
    reponse = client.post("/verrouiller/")
    assert reponse.status_code == 403
    page = reponse.content.decode()
    assert "ouverte depuis trop longtemps" in page
    assert "CSRF" not in page and "Forbidden" not in page
    _sortie_commune(page)


@pytest.mark.parametrize("gabarit", ["400.html", "403.html", "403_csrf.html", "404.html",
                                     "500.html"])
def test_gabarits_autonomes(gabarit):
    """Aucune page d'erreur n'hérite de base.html (qui interroge la base)."""
    source = open(loader.get_template(gabarit).origin.name, encoding="utf-8").read()
    assert "{% extends" not in source and "{% include" not in source
    assert "<script>" not in source  # aucun script en ligne
    assert "Relancer Gestion orthophonique" in source
