"""En-têtes de sécurité de toutes les réponses de l'application (brief §10).

Appliqués par `VerrouillageMiddleware` (déjà installé dans `settings.MIDDLEWARE`) à
toute réponse qui le traverse, redirections de connexion et de verrouillage comprises.
Les fichiers statiques, servis plus tôt par WhiteNoise, n'en ont pas besoin : ils ne
contiennent aucune donnée.

- Pages HTML : politique de contenu stricte, ressources locales seulement. Les scripts
  ne viennent QUE de `STATIC_URL` (pas de `'self'` : un fichier téléversé servi par
  l'application ne peut pas devenir un script) ; aucun `unsafe-eval` ; aucun script en
  ligne, sauf le seul gestionnaire `onchange="this.form.submit()"` encore présent dans
  quelques gabarits, autorisé par son empreinte (`'unsafe-hashes'`).
  `style-src 'unsafe-inline'` reste nécessaire : aperçu de facture dans un cadre
  `srcdoc` (qui hérite de la politique de la page) et aperçus HTML des comptes rendus,
  tous deux avec un bloc `<style>`, et deux attributs `style=""` (voir docs/SECURITE.md).
- PDF : seulement `frame-ancestors 'self'` (le lecteur PDF de Chromium ne s'affiche
  pas sous une politique `object-src` ou `default-src` restrictive).
- Autres fichiers affichés (images, texte) : `sandbox` en plus ; téléchargements
  (`Content-Disposition: attachment`) : `frame-ancestors 'self'` seulement.
- Toujours : `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
  `X-Frame-Options: SAMEORIGIN` (cohérent avec `frame-ancestors 'self'`), et
  `Cache-Control: no-store` : toutes les pages portent des données de patients (ne
  serait-ce que l'arborescence de gauche), un navigateur partagé ne doit rien en garder.
"""
from __future__ import annotations

import base64
import hashlib

from django.conf import settings

# Seuls gestionnaires d'événement en ligne tolérés (gabarits hors socle, à migrer vers
# l'attribut `data-soumission-auto` géré par static/js/socle.js).
GESTIONNAIRES_EN_LIGNE = ("this.form.submit()",)


def _empreinte(source: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(source.encode()).digest()).decode() + "'"


EMPREINTES_EN_LIGNE = tuple(_empreinte(s) for s in GESTIONNAIRES_EN_LIGNE)


def origine_statique(request) -> str:
    """« http://127.0.0.1:8765/static/ » : seule source de scripts autorisée."""
    statique = "/" + settings.STATIC_URL.strip("/") + "/"
    return f"{request.scheme}://{request.get_host()}{statique}"


def politique_html(request) -> str:
    scripts = " ".join((origine_statique(request), "'unsafe-hashes'", *EMPREINTES_EN_LIGNE))
    directives = (
        "default-src 'self'",
        f"script-src {scripts}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "media-src 'self' blob:",
        "frame-src 'self'",
        "worker-src 'none'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'self'",
    )
    return "; ".join(directives)


POLITIQUE_PDF = "frame-ancestors 'self'"
POLITIQUE_FICHIER = "sandbox; frame-ancestors 'self'"


def _type(reponse) -> str:
    return (reponse.get("Content-Type") or "").split(";", 1)[0].strip().lower()


def politique_pour(request, reponse) -> str:
    type_ = _type(reponse)
    disposition = (reponse.get("Content-Disposition") or "").lower()
    if disposition.startswith("attachment"):
        return POLITIQUE_PDF
    if type_ in ("", "text/html", "application/xhtml+xml"):
        return politique_html(request)
    if type_ == "application/pdf":
        return POLITIQUE_PDF
    return POLITIQUE_FICHIER


def appliquer(request, reponse):
    """Pose les en-têtes de sécurité sur `reponse` (et la renvoie)."""
    if "Content-Security-Policy" not in reponse:
        reponse["Content-Security-Policy"] = politique_pour(request, reponse)
    reponse["X-Content-Type-Options"] = "nosniff"
    reponse["Referrer-Policy"] = "same-origin"
    reponse["X-Frame-Options"] = "SAMEORIGIN"
    cache = reponse.get("Cache-Control", "")
    if "no-store" not in cache:
        reponse["Cache-Control"] = "no-store"
    return reponse
