"""Mot de passe à l'ouverture et verrouillage après inactivité (brief §10).

Mot de passe FACULTATIF (décision de l'utilisatrice du 13/11/2026, Q10) : sans
`settings.FORCER_MOT_DE_PASSE` ni la case `ParametresCabinet.mot_de_passe_exige`, la
session du compte local « cabinet » s'ouvre d'office (mode direct) : ni connexion, ni
verrouillage. Sinon, les règles ci-dessous s'appliquent.

- Aucun compte actif avec un mot de passe : toute URL mène à l'écran qui le fait définir.
- Pas de session : écran de connexion.
- Session sans requête depuis N minutes : la session est verrouillée, l'écran
  « Verrouillé » redemande le mot de passe puis renvoie à la page d'origine.
- Requête HTMX : réponse 401 et en-tête `HX-Redirect` (HTMX recharge la page cible).

N = ParametresCabinet.verrouillage_minutes, repli settings.VERROUILLAGE_INACTIVITE_MINUTES.
"""
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseRedirect
from django.urls import NoReverseMatch, reverse
from django.utils.http import url_has_allowed_host_and_scheme

from . import horloge

CLE_ACTIVITE = "socle_derniere_activite"
CLE_VERROU = "socle_verrouille"
# Sonde de santé (manage.py lancer) : chemin fixe, libre d'accès, sans donnée.
CHEMIN_SANTE = "/sante/"
IDENTIFIANT_APPLICATION = "ortho-gestion"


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
        from . import securite

        reponse = self._controler(request)
        if reponse is None:
            reponse = self.get_response(request)
        return securite.appliquer(request, reponse)

    def _chemins(self, noms):
        return {reverse(nom) for nom in noms}

    def _controler(self, request):
        chemin = request.path_info
        static = "/" + settings.STATIC_URL.lstrip("/")
        if chemin.startswith(static) or chemin == "/favicon.ico":
            return None
        # Sonde de santé de `manage.py lancer` : ni session, ni base, ni donnée.
        if chemin == CHEMIN_SANTE:
            return None

        if not mot_de_passe_requis():
            return self._mode_direct(request, chemin)

        premier_compte = reverse("socle:premier_compte")
        if not comptes_avec_mot_de_passe().exists():
            # Aucun compte (première ouverture) ou mot de passe tout juste activé : on fait
            # définir un mot de passe, sans jamais enfermer l'utilisatrice dehors.
            if chemin == premier_compte:
                return None
            return rediriger(request, "socle:premier_compte", avec_retour=False)
        if chemin == premier_compte:
            return None  # la vue elle-même renvoie vers la connexion

        if chemin in self._chemins(self.LIBRES_TOUJOURS):
            return None

        if not request.user.is_authenticated:
            return rediriger(request, "socle:connexion")
        if not request.user.has_usable_password():
            # Session ouverte sans mot de passe (compte local du mode direct) : le mot de
            # passe est maintenant exigé, il faut se connecter avec un compte qui en a un.
            logout(request)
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

        # L'écran de connexion de l'administration Django authentifierait sans la
        # temporisation des mots de passe faux : la seule connexion est celle du socle.
        if chemin == _chemin_connexion_admin():
            return HttpResponseForbidden(
                "L'administration technique est réservée aux comptes administrateurs ; "
                "changez de compte par l'écran de connexion de l'application.")
        return None

    def _mode_direct(self, request, chemin):
        """Sans mot de passe (choix de l'utilisatrice) : la session du compte local est
        ouverte d'office ; ni connexion, ni verrouillage après inactivité."""
        if not request.user.is_authenticated or not request.user.is_active:
            compte = compte_local()
            login(request, compte, backend="django.contrib.auth.backends.ModelBackend")
            from .journal import tracer
            tracer("connexion", utilisateur=compte, mode="sans_mot_de_passe")
        if session_verrouillee(request):
            request.session[CLE_VERROU] = False
        if chemin == _chemin_connexion_admin():
            return HttpResponseForbidden("L'administration technique ne se connecte pas par "
                                         "cet écran.")
        return None


# --- Incidents (décision D78 du 15/11/2026) -------------------------------------------


class IncidentsMiddleware:
    """Laisse une trace durable (modèle Incident) de chaque erreur non prévue d'une page :
    exception d'une vue (process_exception), ou réponse 500 sans exception connue.

    Ne masque jamais l'erreur d'origine (process_exception rend toujours None) et n'en
    provoque jamais une autre (tout échec de l'enregistrement est avalé). Les refus prévus
    (page introuvable, accès refusé, requête invalide) ne sont pas des incidents.
    """

    ATTRIBUT = "_ortho_incident_note"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        reponse = self.get_response(request)
        try:
            if getattr(reponse, "status_code", 200) == 500 \
                    and not getattr(request, self.ATTRIBUT, False):
                self._noter(request, None)
        except Exception:
            pass
        return reponse

    def process_exception(self, request, exception):
        try:
            from django.core.exceptions import BadRequest, PermissionDenied, SuspiciousOperation
            from django.http import Http404
            from django.http.multipartparser import MultiPartParserError

            if not isinstance(exception, (Http404, PermissionDenied, BadRequest,
                                          SuspiciousOperation, MultiPartParserError)):
                self._noter(request, exception)
        except Exception:
            pass
        return None

    def _noter(self, request, exception) -> None:
        from .journaux import ORIGINE_PAGE, chemin_sur, noter_incident

        setattr(request, self.ATTRIBUT, True)
        correspondance = getattr(request, "resolver_match", None)
        noter_incident(ORIGINE_PAGE, exception, chemin=chemin_sur(request.path),
                       methode=request.method or "",
                       vue=getattr(correspondance, "view_name", "") or "")


# --- Mot de passe facultatif (décision de l'utilisatrice du 13/11/2026, Q10) -----------

NOM_COMPTE_LOCAL = "cabinet"


def mot_de_passe_requis() -> bool:
    """Vrai si la connexion est exigée : réglage FORCER_MOT_DE_PASSE (tests, poste
    configuré) ou case « Demander un mot de passe à l'ouverture » des paramètres."""
    if getattr(settings, "FORCER_MOT_DE_PASSE", False):
        return True
    from .models import ParametresCabinet

    return bool(ParametresCabinet.objects.filter(pk=ParametresCabinet.PK_UNIQUE)
                .values_list("mot_de_passe_exige", flat=True).first())


def comptes_avec_mot_de_passe():
    """Comptes actifs dotés d'un mot de passe utilisable."""
    return get_user_model().objects.filter(is_active=True).exclude(
        password__startswith=UNUSABLE_PASSWORD_PREFIX).exclude(password="")


def compte_local():
    """Compte local unique du mode sans mot de passe : « cabinet », administrateur, mot de
    passe inutilisable ; créé ou réactivé au besoin (le journal garde un utilisateur)."""
    modele = get_user_model()
    compte = modele.objects.filter(username=NOM_COMPTE_LOCAL).first()
    if compte is None:
        compte = modele(username=NOM_COMPTE_LOCAL, is_staff=True, is_superuser=True)
        compte.set_unusable_password()
        compte.save()
        from .journal import tracer
        tracer("compte_local_cree", compte, utilisateur=compte)
    elif not compte.is_active:
        compte.is_active = True
        compte.save(update_fields=["is_active"])
        from .journal import tracer
        tracer("compte_reactive", compte, utilisateur=compte, cause="mode_sans_mot_de_passe")
    return compte


def _chemin_connexion_admin() -> str | None:
    try:
        return reverse("admin:login")
    except NoReverseMatch:
        return None
