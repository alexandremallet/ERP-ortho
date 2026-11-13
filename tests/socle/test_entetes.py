"""En-têtes de sécurité, sonde de santé, contrôle d'accès de TOUTES les URL (brief §10)."""
import re

import pytest
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import URLPattern, URLResolver, get_resolver

from apps.socle import securite
from apps.socle.models import Tache

pytestmark = pytest.mark.django_db


def _directives(politique: str) -> dict[str, list[str]]:
    resultat = {}
    for morceau in politique.split(";"):
        mots = morceau.split()
        if mots:
            resultat[mots[0]] = mots[1:]
    return resultat


# --- Pages HTML ----------------------------------------------------------------------------

def test_politique_stricte_sur_les_pages(connecte):
    reponse = connecte.get("/")
    csp = _directives(reponse["Content-Security-Policy"])
    assert csp["default-src"] == ["'self'"]
    assert csp["frame-ancestors"] == ["'self'"]
    assert csp["object-src"] == ["'none'"]
    assert csp["base-uri"] == ["'none'"]
    assert csp["form-action"] == ["'self'"]
    # Scripts : le seul dossier des fichiers statiques, jamais 'self', ni eval, ni en ligne.
    assert csp["script-src"][0] == "http://testserver/static/"
    assert "'self'" not in csp["script-src"]
    assert "'unsafe-eval'" not in reponse["Content-Security-Policy"]
    assert "'unsafe-inline'" not in csp["script-src"]
    assert all(s.startswith(("http://testserver/static/", "'unsafe-hashes'", "'sha256-"))
               for s in csp["script-src"])
    assert not any("http" in s for d, v in csp.items() if d != "script-src" for s in v)
    assert reponse["X-Content-Type-Options"] == "nosniff"
    assert reponse["Referrer-Policy"] == "same-origin"
    assert reponse["X-Frame-Options"] == "SAMEORIGIN"
    assert "no-store" in reponse["Cache-Control"]


def test_empreinte_du_seul_gestionnaire_en_ligne_tolere():
    import base64
    import hashlib

    attendu = base64.b64encode(hashlib.sha256(b"this.form.submit()").digest()).decode()
    assert securite.EMPREINTES_EN_LIGNE == (f"'sha256-{attendu}'",)


def test_gabarits_du_socle_sans_script_en_ligne():
    from django.conf import settings

    racine = settings.BASE_DIR / "templates"
    for chemin in [racine / "base.html", *sorted((racine / "socle").glob("*.html"))]:
        texte = chemin.read_text(encoding="utf-8")
        assert not re.search(r"\son[a-z]+=", texte), chemin
        assert not re.search(r"<script(?![^>]*\ssrc=)", texte), chemin
        assert "javascript:" not in texte, chemin


def test_redirections_de_connexion_et_de_verrouillage_protegees(client, utilisateur, connecte):
    from django.test import Client

    anonyme = Client().get("/parametres/")
    assert anonyme.status_code == 302
    assert "Content-Security-Policy" in anonyme and "no-store" in anonyme["Cache-Control"]
    connecte.post("/verrouiller/")
    verrou = connecte.get("/journal/", HTTP_HX_REQUEST="true")
    assert verrou.status_code == 401
    assert "no-store" in verrou["Cache-Control"]


def test_pages_hors_session_aussi(client, utilisateur):
    reponse = client.get("/connexion/")
    assert reponse.status_code == 200
    assert "frame-ancestors 'self'" in reponse["Content-Security-Policy"]
    assert "no-store" in reponse["Cache-Control"]


# --- Fichiers ----------------------------------------------------------------------------

def _reponse(contenu=b"x", type_="text/html; charset=utf-8", disposition=None):
    r = HttpResponse(contenu, content_type=type_)
    if disposition:
        r["Content-Disposition"] = disposition
    return r


def test_politique_adaptee_aux_pdf_et_aux_fichiers():
    requete = RequestFactory().get("/x/")
    pdf = securite.appliquer(requete, _reponse(b"%PDF-1.4", "application/pdf",
                                               'inline; filename="f.pdf"'))
    # Le lecteur PDF de Chromium ne supporte pas object-src/default-src restrictifs.
    assert pdf["Content-Security-Policy"] == "frame-ancestors 'self'"
    assert pdf["X-Content-Type-Options"] == "nosniff" and "no-store" in pdf["Cache-Control"]
    image = securite.appliquer(requete, _reponse(b"\x89PNG", "image/png"))
    assert image["Content-Security-Policy"] == "sandbox; frame-ancestors 'self'"
    svg = securite.appliquer(requete, _reponse(b"<svg/>", "image/svg+xml"))
    assert "sandbox" in svg["Content-Security-Policy"]  # un SVG n'exécute aucun script
    zip_ = securite.appliquer(requete, _reponse(b"PK", "application/zip",
                                                'attachment; filename="d.zip"'))
    assert zip_["Content-Security-Policy"] == "frame-ancestors 'self'"


def test_cache_control_existant_conserve_s_il_interdit_deja_le_cache():
    requete = RequestFactory().get("/x/")
    r = _reponse()
    r["Cache-Control"] = "no-store, private"
    assert securite.appliquer(requete, r)["Cache-Control"] == "no-store, private"
    r = _reponse()
    r["Cache-Control"] = "max-age=3600"
    assert securite.appliquer(requete, r)["Cache-Control"] == "no-store"


# --- Sonde de santé ----------------------------------------------------------------------

def test_sante_sans_session_sans_donnee(client, utilisateur):
    reponse = client.get("/sante/")
    assert reponse.status_code == 200
    assert reponse.json() == {"application": "ortho-gestion", "etat": "ok"}
    assert "sessionid" not in reponse.cookies and "csrftoken" not in reponse.cookies
    assert "sessionid" not in client.cookies
    assert client.post("/sante/").status_code == 405


def test_sante_meme_sans_aucun_compte(client):
    assert client.get("/sante/").status_code == 200


# --- Contrôle d'accès de toutes les URL ----------------------------------------------------

LIBRES = {"/connexion/", "/premier-compte/", "/sante/"}
VALEURS = {"int": "1", "slug": "patient", "str": "x", "path": "x", "uuid":
           "00000000-0000-0000-0000-000000000000"}


def _chemins():
    """Un chemin concret par motif d'URL de l'application (administration comprise)."""
    def parcourir(resolver, prefixe):
        for motif in resolver.url_patterns:
            texte = str(motif.pattern)
            if isinstance(motif, URLResolver):
                if texte == "admin/":
                    yield "/admin/"
                    yield "/admin/socle/journal/"
                    yield "/admin/auth/user/"
                    continue
                yield from parcourir(motif, prefixe + texte)
            elif isinstance(motif, URLPattern):
                chemin = re.sub(r"<(?:(\w+):)?(\w+)>",
                                lambda m: VALEURS.get(m.group(1) or "str", "x"),
                                prefixe + texte)
                yield "/" + chemin.lstrip("^").rstrip("$")
    vus = []
    for chemin in parcourir(get_resolver(), ""):
        if chemin not in vus:
            vus.append(chemin)
    return vus


def test_chaque_url_exige_une_session(client, utilisateur):
    chemins = _chemins()
    assert len(chemins) > 150
    for chemin in chemins:
        if chemin in LIBRES:
            continue
        for methode in (client.get, client.post):
            reponse = methode(chemin)
            assert reponse.status_code == 302, (chemin, reponse.status_code)
            assert reponse["Location"].startswith("/connexion/"), chemin
            reponse = methode(chemin, HTTP_HX_REQUEST="true")
            assert reponse.status_code == 401, chemin


def test_chaque_url_coupee_par_le_verrouillage(connecte, utilisateur):
    connecte.post("/verrouiller/")
    for chemin in _chemins():
        if chemin in LIBRES | {"/verrouille/", "/deconnexion/"}:
            continue
        for methode in (connecte.get, connecte.post):
            reponse = methode(chemin)
            assert reponse.status_code == 302, (chemin, reponse.status_code)
            assert reponse["Location"].startswith("/verrouille/"), chemin
        assert connecte.get(chemin, HTTP_HX_REQUEST="true").status_code == 401, chemin


def test_lien_de_tache_toujours_local(connecte):
    from apps.socle import taches

    tache = taches.ajouter_libre("Tâche fictive")
    Tache.objects.filter(pk=tache.pk).update(url_cible="javascript:alert(1)")
    tache.refresh_from_db()
    assert tache.lien_sur == ""
    html = connecte.get("/taches/").content.decode()
    assert "javascript:" not in html
    for url, attendu in (("/dossiers/", "/dossiers/"), ("//exemple.invalid/", ""),
                         ("https://exemple.invalid/", ""), ("/\\exemple.invalid", "")):
        tache.url_cible = url
        assert tache.lien_sur == attendu, url
