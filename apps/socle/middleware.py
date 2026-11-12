"""Mot de passe à l'ouverture et verrouillage après inactivité (brief §10).

- Aucun compte : toute URL mène à l'écran « Créer le premier compte ».
- Pas de session : écran de connexion.
- Session sans requête depuis N minutes : la session est verrouillée, l'écran
  « Verrouillé » redemande le mot de passe puis renvoie à la page d'origine.
- Requête HTMX : réponse 401 et en-tête `HX-Redirect` (HTMX recharge la page cible).

N = ParametresCabinet.verrouillage_minutes, repli settings.VERROUILLAGE_INACTIVITE_MINUTES.
"""
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from . import horloge

CLE_ACTIVITE = "socle_derniere_activite"
CLE_VERROU = "socle_verrouille"


def maintenant() -> datetime:
    """Horloge du verrouillage ; les tests la remplacent."""
    return horloge.maintenant()


def delai_verrouillage() -> timedelta:
    from .models import ParametresCabinet

    minutes = (ParametresCabinet.objects.filter(pk=ParametresCabinet.PK_UNIQUE)
               .values_list("verrouillage_minutes", flat=True).first())
    if not minutes:
        minutes = settings.VERROUILLAGE_INACTIVITE_MINUTES
    return timedelta(minutes=minutes)


def noter_activite(request) -> None:
    request.session[CLE_ACTIVITE] = maintenant().timestamp()


def deverrouiller_session(request) -> None:
    request.session[CLE_VERROU] = False
    noter_activite(request)


def verrouiller_session(request) -> None:
    request.session[CLE_VERROU] = True


def session_verrouillee(request) -> bool:
    return bool(request.session.get(CLE_VERROU))


def est_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def url_sure(request, url: str | None) -> str | None:
    """Renvoie `url` si c'est un chemin de cette application, sinon None."""
    if not url:
        return None
    if url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                       require_https=request.is_secure()):
        morceaux = urlsplit(url)
        chemin = morceaux.path or "/"
        if not chemin.startswith("/"):
            return None
        return chemin + (f"?{morceaux.query}" if morceaux.query else "")
    return None


def page_d_origine(request) -> str | None:
    """Page à retrouver après connexion ou déverrouillage."""
    if est_htmx(request):
        return url_sure(request, request.headers.get("HX-Current-URL"))
    if request.method == "GET":
        return url_sure(request, request.get_full_path())
    return url_sure(request, request.headers.get("Referer"))


def rediriger(request, nom_url: str, *, avec_retour: bool = True) -> HttpResponse:
    cible = reverse(nom_url)
    retour = page_d_origine(request) if avec_retour else None
    if retour and retour != cible:
        cible = f"{cible}?{urlencode({'next': retour})}"
    if est_htmx(request):
        reponse = HttpResponse(status=401)
        reponse["HX-Redirect"] = cible
        return reponse
    return HttpResponseRedirect(cible)


class VerrouillageMiddleware:
    """À placer après AuthenticationMiddleware."""

    LIBRES_TOUJOURS = ("socle:connexion",)
    LIBRES_SI_VERROUILLE = ("socle:verrouille", "socle:deconnexion")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        reponse = self._controler(request)
        if reponse is not None:
            return reponse
        return self.get_response(request)

    def _chemins(self, noms):
        return {reverse(nom) for nom in noms}

    def _controler(self, request):
        chemin = request.path_info
        static = "/" + settings.STATIC_URL.lstrip("/")
        if chemin.startswith(static) or chemin == "/favicon.ico":
            return None

        premier_compte = reverse("socle:premier_compte")
        if not get_user_model().objects.exists():
            if chemin == premier_compte:
                return None
            return rediriger(request, "socle:premier_compte", avec_retour=False)
        if chemin == premier_compte:
            return None  # la vue elle-même renvoie vers la connexion

        if chemin in self._chemins(self.LIBRES_TOUJOURS):
            return None

        if not request.user.is_authenticated:
            return rediriger(request, "socle:connexion")

        if session_verrouillee(request):
            if chemin in self._chemins(self.LIBRES_SI_VERROUILLE):
                return None
            return rediriger(request, "socle:verrouille")

        derniere = request.session.get(CLE_ACTIVITE)
        instant = maintenant()
        if derniere is not None and instant.timestamp() - float(derniere) \
                > delai_verrouillage().total_seconds():
            verrouiller_session(request)
            from .journal import tracer
            tracer("verrouillage", utilisateur=request.user, cause="inactivite")
            return rediriger(request, "socle:verrouille")

        # Une écriture de session au plus toutes les 15 s suffit à la précision voulue.
        if derniere is None or instant.timestamp() - float(derniere) >= 15:
            request.session[CLE_ACTIVITE] = instant.timestamp()
        return None
