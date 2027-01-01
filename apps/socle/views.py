"""Écrans du socle : premier compte, connexion, verrouillage, accueil, tâches,
paramètres du cabinet, journal d'audit."""
import json
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from . import (avertissements, comptes, glossaire, mise_en_route, tableau_de_bord, taches,
               temporisation)
from .forms import (CompteForm, DeverrouillageForm, DicteeForm, MotDePasseForm,
                    PremierCompteForm, TacheLibreForm)
from .journal import tracer
from .middleware import (IDENTIFIANT_APPLICATION, NOM_COMPTE_LOCAL, comptes_avec_mot_de_passe,
                         deverrouiller_session, est_htmx, mot_de_passe_requis,
                         session_verrouillee, url_sure, verrouiller_session)
from .models import ROLES, Journal, ModeDictee, ParametresCabinet, Tache

MESSAGE_SANS_MOT_DE_PASSE = (
    "Aucun mot de passe n'est demandé sur ce poste : c'est la session Windows qui le protège "
    "(touches Windows + L pour la verrouiller). Pour verrouiller l'application et gérer des "
    "comptes, cochez « Demander un mot de passe à l'ouverture » dans Paramètres, rubrique "
    "Sécurité.")

CHAMPS_PARAMETRES = (
    ("Identité", ("civilite", "nom", "prenom")),
    ("Adresse professionnelle", ("adresse_ligne1", "adresse_ligne2", "code_postal", "ville")),
    ("Coordonnées", ("telephone", "email")),
    ("Identifiants professionnels", ("numero_rpps", "numero_adeli", "numero_assurance_maladie")),
    ("Paiement", ("iban", "bic", "ordre_cheques")),
    ("Factures", ("pied_de_page_factures",)),
    ("Comptes rendus", ("mention_confidentialite", "signature_comptes_rendus")),
    ("Sécurité", ("mot_de_passe_exige", "verrouillage_minutes", "seuil_echecs_connexion")),
)


def _suivant(request, defaut=None):
    """Après la connexion ou le déverrouillage : la page demandée, sinon l'entrée du logiciel
    (refonte D141 : la liste des établissements, ``settings.LOGIN_REDIRECT_URL``)."""
    from django.conf import settings

    cible = url_sure(request, request.POST.get("next") or request.GET.get("next"))
    return cible or redirect(defaut or settings.LOGIN_REDIRECT_URL).url


# --- Comptes et session --------------------------------------------------------------

@sensitive_post_parameters("mot_de_passe", "confirmation")
def premier_compte(request):
    """Définit le premier mot de passe : création du premier compte, ou, quand le mot de
    passe vient d'être activé et qu'aucun compte n'en a, mot de passe du compte ouvert
    (compte local du mode direct). Fermé dès qu'un compte actif a un mot de passe."""
    if not mot_de_passe_requis():
        return redirect("socle:accueil")
    if comptes_avec_mot_de_passe().exists():
        return redirect("socle:connexion")
    modele = get_user_model()
    cible = None
    if request.user.is_authenticated:
        cible = request.user
    elif modele.objects.exists():
        # Session fermée entre-temps : le compte local, ou à défaut le premier
        # administrateur. Aucun compte n'ayant de mot de passe, rien n'est affaibli.
        cible = (modele.objects.filter(username=NOM_COMPTE_LOCAL).first()
                 or modele.objects.filter(is_superuser=True).order_by("pk").first())
    initial = {"nom": cible.get_username()} if cible is not None else None
    form = PremierCompteForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        nom = form.cleaned_data["nom"]
        if modele.objects.filter(username__iexact=nom).exclude(
                pk=getattr(cible, "pk", None)).exists():
            form.add_error("nom", "Un autre compte porte déjà ce nom.")
        else:
            with transaction.atomic():
                if comptes_avec_mot_de_passe().select_for_update().exists():
                    return redirect("socle:connexion")
                if cible is None:
                    # DÉCISION PROVISOIRE : le premier compte est administrateur, pour
                    # pouvoir créer le second compte (écran « Comptes »).
                    utilisateur = modele.objects.create_superuser(
                        username=nom, email="", password=form.cleaned_data["mot_de_passe"])
                    action = "premier_compte"
                else:
                    utilisateur = modele.objects.get(pk=cible.pk)
                    utilisateur.username = nom
                    utilisateur.set_password(form.cleaned_data["mot_de_passe"])
                    utilisateur.is_active = utilisateur.is_superuser = utilisateur.is_staff = True
                    utilisateur.save()
                    action = "mot_de_passe_defini"
                utilisateur.groups.remove(*Group.objects.filter(name__in=ROLES))
                utilisateur.groups.add(Group.objects.get(name=form.cleaned_data["role"]))
                tracer(action, utilisateur, utilisateur=utilisateur,
                       role=form.cleaned_data["role"])
            login(request, utilisateur, backend="django.contrib.auth.backends.ModelBackend")
            deverrouiller_session(request)
            tracer("connexion", utilisateur=utilisateur)
            return redirect("socle:accueil")
    return render(request, "socle/premier_compte.html",
                  {"form": form, "compte_existant": cible is not None})


@sensitive_post_parameters("password")
def connexion(request):
    if request.user.is_authenticated and not session_verrouillee(request) \
            and request.method == "GET":
        return redirect(_suivant(request))
    form = AuthenticationForm(request, data=request.POST or None)
    attente = None
    status = 200
    if request.method == "POST":
        vise = temporisation.utilisateur_de(request.POST.get("username", ""))
        attente = temporisation.attente(vise)
        if attente.active:
            # Le mot de passe n'est pas même vérifié pendant l'attente.
            form = AuthenticationForm(request)
            status = 429
        elif form.is_valid():
            utilisateur = form.get_user()
            login(request, utilisateur)
            deverrouiller_session(request)
            temporisation.remettre_a_zero(utilisateur)
            tracer("connexion", utilisateur=utilisateur)
            return redirect(_suivant(request))
        else:
            tracer("connexion_echec", utilisateur=vise)
            attente = temporisation.noter_echec(vise, ecran="connexion")
    return render(request, "socle/connexion.html", {
        "form": form, "next": url_sure(request, request.POST.get("next")
                                       or request.GET.get("next")) or "",
        "attente": attente if attente and attente.active else None,
        "message_attente": temporisation.message(attente) if attente and attente.active else "",
    }, status=status)


@require_POST
def deconnexion(request):
    if request.user.is_authenticated:
        tracer("deconnexion", utilisateur=request.user)
    logout(request)
    return redirect("socle:connexion")


@require_POST
def verrouiller(request):
    if not mot_de_passe_requis():
        messages.info(request, MESSAGE_SANS_MOT_DE_PASSE)
        return redirect(url_sure(request, request.headers.get("Referer"))
                        or redirect("socle:accueil").url)
    verrouiller_session(request)
    tracer("verrouillage", utilisateur=request.user, cause="manuel")
    retour = url_sure(request, request.headers.get("Referer"))
    cible = redirect("socle:verrouille").url
    if retour:
        cible = f"{cible}?{urlencode({'next': retour})}"
    return redirect(cible)


def verrouille(request):
    """Écran « Verrouillé » : redemande le mot de passe du compte ouvert."""
    if not request.user.is_authenticated:
        return redirect("socle:connexion")
    if not session_verrouillee(request):
        return redirect(_suivant(request))
    form = DeverrouillageForm(request.user, request.POST or None)
    attente = None
    status = 200
    if request.method == "POST":
        attente = temporisation.attente(request.user)
        if attente.active:
            form = DeverrouillageForm(request.user)
            status = 429
        elif form.is_valid():
            request.session.cycle_key()
            deverrouiller_session(request)
            temporisation.remettre_a_zero(request.user)
            tracer("deverrouillage", utilisateur=request.user)
            return redirect(_suivant(request))
        else:
            tracer("deverrouillage_echec", utilisateur=request.user)
            attente = temporisation.noter_echec(request.user, ecran="deverrouillage")
    return render(request, "socle/verrouille.html", {
        "form": form, "next": url_sure(request, request.POST.get("next")
                                       or request.GET.get("next")) or "",
        "attente": attente if attente and attente.active else None,
        "message_attente": temporisation.message(attente) if attente and attente.active else "",
    }, status=status)


@require_POST
def activite(request):
    """Signal d'activité envoyé par le navigateur pendant une saisie longue (socle.js)."""
    return HttpResponse(status=204)


@require_GET
def sante(request):
    """Sonde de `manage.py lancer` : dit seulement « c'est bien cette application ».

    Sans session (le middleware la laisse passer sans rien lire), sans base, sans donnée.
    """
    return JsonResponse({"application": IDENTIFIANT_APPLICATION, "etat": "ok"})


# --- Comptes (réservé aux administrateurs, sauf « Changer mon mot de passe ») -----------

def _refus_comptes(request):
    if not mot_de_passe_requis():
        messages.info(request, MESSAGE_SANS_MOT_DE_PASSE)
        return redirect("socle:comptes")
    return HttpResponseForbidden("Réservé à un compte administrateur.")


def _ligne_compte(compte) -> dict:
    return {"compte": compte, "role": comptes.role_de(compte)}


def _rendre_comptes(request, form=None, *, status=200):
    if not mot_de_passe_requis():
        return render(request, "socle/comptes.html",
                      {"sans_mot_de_passe": MESSAGE_SANS_MOT_DE_PASSE}, status=status)
    administrateur = comptes.est_administrateur(request.user)
    contexte = {"administrateur": administrateur, "roles": ROLES}
    if administrateur:
        contexte.update({
            "lignes": [_ligne_compte(c) for c in comptes.comptes()],
            "form": form or CompteForm(),
        })
    return render(request, "socle/comptes.html", contexte, status=status)


@require_GET
def liste_comptes(request):
    return _rendre_comptes(request)


@sensitive_post_parameters("mot_de_passe", "confirmation")
@require_POST
def creer_compte(request):
    if not mot_de_passe_requis() or not comptes.est_administrateur(request.user):
        return _refus_comptes(request)
    form = CompteForm(request.POST)
    if not form.is_valid():
        return _rendre_comptes(request, form, status=422)
    try:
        compte = comptes.creer(nom=form.cleaned_data["nom"], role=form.cleaned_data["role"],
                               mot_de_passe=form.cleaned_data["mot_de_passe"],
                               administrateur=form.cleaned_data["administrateur"],
                               par=request.user)
    except comptes.CompteRefuse as erreur:
        form.add_error("nom", str(erreur))
        return _rendre_comptes(request, form, status=422)
    messages.success(request, f"Compte « {compte.get_username()} » créé.")
    return redirect("socle:comptes")


def _action_compte(request, pk, action):
    if not mot_de_passe_requis() or not comptes.est_administrateur(request.user):
        return _refus_comptes(request)
    compte = get_object_or_404(get_user_model(), pk=pk)
    try:
        action(compte)
    except comptes.CompteRefuse as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, f"Compte « {compte.get_username()} » mis à jour.")
    return redirect("socle:comptes")


@require_POST
def role_compte(request, pk):
    role = request.POST.get("role", "")
    if role not in ROLES:
        return HttpResponse("Rôle inconnu.", status=400)
    return _action_compte(request, pk, lambda c: comptes.changer_role(c, role, par=request.user))


@require_POST
def administrateur_compte(request, pk):
    valeur = request.POST.get("administrateur") == "oui"
    return _action_compte(request, pk, lambda c: comptes.changer_administrateur(
        c, valeur, par=request.user))


@require_POST
def desactiver_compte(request, pk):
    return _action_compte(request, pk, lambda c: comptes.desactiver(c, par=request.user))


@require_POST
def reactiver_compte(request, pk):
    return _action_compte(request, pk, lambda c: comptes.reactiver(c, par=request.user))


@sensitive_post_parameters("ancien", "mot_de_passe", "confirmation")
def mot_de_passe(request):
    """« Changer mon mot de passe », pour tout compte : l'ancien est exigé ; les autres
    sessions du compte sont fermées."""
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    if not mot_de_passe_requis():
        return render(request, "socle/mot_de_passe.html",
                      {"sans_mot_de_passe": MESSAGE_SANS_MOT_DE_PASSE})
    form = MotDePasseForm(request.user, request.POST or None)
    attente = None
    status = 200
    if request.method == "POST":
        attente = temporisation.attente(request.user)
        if attente.active:
            form = MotDePasseForm(request.user)
            status = 429
        elif form.is_valid():
            comptes.changer_mot_de_passe(request, form.cleaned_data["mot_de_passe"])
            temporisation.remettre_a_zero(request.user)
            messages.success(request, "Mot de passe changé. Les autres sessions de ce compte "
                                      "sont fermées.")
            return redirect("socle:accueil")
        else:
            status = 422
            if form.ancien_faux:
                tracer("mot_de_passe_echec", utilisateur=request.user)
                attente = temporisation.noter_echec(request.user, ecran="mot_de_passe")
    return render(request, "socle/mot_de_passe.html", {
        "form": form,
        "message_attente": temporisation.message(attente) if attente and attente.active else "",
    }, status=status)


# --- Tableau de bord et tâches --------------------------------------------------

def accueil(request):
    mois = tableau_de_bord.lire_mois(request.GET.get("mois"))
    return render(request, "socle/accueil.html", {
        "taches": Tache.objects.filter(statut=Tache.Statut.A_FAIRE),
        "avertissements": avertissements.collecter(),
        "form_tache": TacheLibreForm(),
        "tableau": tableau_de_bord.calculer(mois),
        "definitions": tableau_de_bord.DEFINITIONS,
        "mise_en_route": mise_en_route.bandeau(),
    })


# --- Mise en route ---------------------------------------------------------------------

def _etape_choisie(request, etapes) -> int:
    try:
        numero = int(request.GET.get("etape", ""))
    except ValueError:
        numero = 0
    if 1 <= numero <= len(etapes):
        return numero
    # Par défaut : la première étape qui reste à faire (la première si tout est fait).
    return next((e.numero for e in etapes if not e.fait), 1)


@require_GET
def ecran_mise_en_route(request):
    etapes = mise_en_route.etats(detail=True)
    numero = _etape_choisie(request, etapes)
    etape = etapes[numero - 1]
    parametres = ParametresCabinet.charger()
    meta = ParametresCabinet._meta
    return render(request, "socle/mise_en_route.html", {
        "etapes": etapes,
        "etape": etape,
        "restantes": mise_en_route.restantes(etapes),
        "parametres": parametres,
        "champs_etape": [(nom, mise_en_route.AIDES.get(nom, meta.get_field(nom).help_text))
                         for nom in etape.champs],
        "precedente": numero - 1 if numero > 1 else None,
        "suivante": numero + 1 if numero < len(etapes) else None,
    })


@require_GET
def progression_mise_en_route(request):
    """Fragment de la barre de progression, rechargé après chaque champ enregistré."""
    etapes = mise_en_route.etats(detail=False)
    numero = _etape_choisie(request, etapes)
    return render(request, "socle/_mise_en_route_progression.html", {
        "etapes": etapes, "etape": etapes[numero - 1],
        "restantes": mise_en_route.restantes(etapes),
    })


@require_POST
def masquer_mise_en_route(request):
    """« Ne plus afficher » (ou « Afficher de nouveau ») le bandeau de l'accueil."""
    masquer = request.POST.get("afficher") != "oui"
    parametres = ParametresCabinet.charger()
    if parametres.mise_en_route_masquee != masquer:
        parametres.mise_en_route_masquee = masquer
        parametres.save(update_fields=["mise_en_route_masquee"])
        tracer("modification", parametres, utilisateur=request.user,
               champ="mise_en_route_masquee")
    if masquer:
        messages.info(request, "Le rappel de mise en route n'apparaîtra plus sur l'accueil. "
                               "Il reste dans le menu « Plus ».")
    return redirect(_suivant(request))


# --- Lexique -------------------------------------------------------------------------------

@require_GET
def lexique(request):
    """Tous les termes ; une recherche (sans JavaScript) masque ceux qui ne correspondent
    pas, et la recherche au fil de la frappe (socle.js) filtre la même liste."""
    recherche = (request.GET.get("q") or "").strip()[:100]
    trouves = {t.code for t in glossaire.chercher(recherche)}
    return render(request, "socle/lexique.html", {
        "termes": [(t, t.code in trouves) for t in glossaire.tous()],
        "trouves": len(trouves),
        "recherche": recherche,
        "total": len(glossaire.GLOSSAIRE),
    })


FILTRES_TACHES = {
    "a_faire": ("À faire", {"statut": Tache.Statut.A_FAIRE}),
    "faite": ("Faites", {"statut": Tache.Statut.FAITE}),
    "annulee": ("Annulées", {"statut": Tache.Statut.ANNULEE}),
    "toutes": ("Toutes", {}),
}


def liste_taches(request):
    filtre = request.GET.get("statut", "a_faire")
    if filtre not in FILTRES_TACHES:
        filtre = "a_faire"
    qs = Tache.objects.filter(**FILTRES_TACHES[filtre][1])
    type_ = request.GET.get("type", "")
    if type_ in Tache.Type.values:
        qs = qs.filter(type=type_)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "socle/taches.html", {
        "page": page, "filtre": filtre, "type": type_,
        "filtres": [(k, v[0]) for k, v in FILTRES_TACHES.items()],
        "types": Tache.Type.choices, "form_tache": TacheLibreForm(),
    })


@require_POST
def ajouter_tache(request):
    form = TacheLibreForm(request.POST)
    if form.is_valid():
        taches.ajouter_libre(form.cleaned_data["libelle"], form.cleaned_data["echeance"],
                             utilisateur=request.user)
        messages.success(request, "Tâche ajoutée.")
    else:
        messages.error(request, "Tâche non ajoutée : le libellé est obligatoire.")
    return redirect(_suivant(request))


@require_POST
def statut_tache(request, pk):
    tache = get_object_or_404(Tache, pk=pk)
    statut = request.POST.get("statut")
    if statut not in (Tache.Statut.FAITE, Tache.Statut.ANNULEE) or not tache.ouverte:
        return HttpResponse("Changement de statut impossible.", status=400)
    taches.changer_statut(tache, statut, utilisateur=request.user)
    if est_htmx(request):
        return render(request, "socle/_tache.html", {"tache": tache})
    return redirect(_suivant(request))


# --- Paramètres et journal ---------------------------------------------------------

def parametres(request):
    meta = ParametresCabinet._meta
    groupes = [(titre, [(nom, meta.get_field(nom).help_text) for nom in champs])
               for titre, champs in CHAMPS_PARAMETRES]
    parametres = ParametresCabinet.charger()
    return render(request, "socle/parametres.html", {
        "parametres": parametres,
        "groupes": groupes,
        "dictee": _contexte_dictee(parametres.mode_dictee),
    })


# --- Dictée à la voix (décision D105) ------------------------------------------------

EXPLICATIONS_DICTEE = {
    ModeDictee.APPAREIL: (
        "Conseillé. Chrome reconnaît la voix sur la tablette elle-même : le son de ce que "
        "vous dictez ne quitte jamais l'appareil. La première fois, Chrome télécharge la "
        "reconnaissance du français (une seule fois, sans rien envoyer de vos données). "
        "Si ce Chrome ne sait pas le faire, le micro le dit et rien n'est envoyé."),
    ModeDictee.EN_LIGNE: (
        "Le son de ce que vous dictez est envoyé au service de reconnaissance de Chrome, "
        "chez Google, qui renvoie le texte. Ce que vous dictez sur un patient (son nom, "
        "sa santé) sort alors de la tablette. Il faut une connexion à Internet. À choisir "
        "seulement en connaissance de cause, si la dictée sur la tablette ne marche pas."),
    ModeDictee.ETEINTE: "Aucun micro n'est affiché à côté des champs de texte.",
}


def _contexte_dictee(mode, etat="", erreur=""):
    return {
        "mode": mode,
        "choix": [(code, libelle, EXPLICATIONS_DICTEE[code])
                  for code, libelle in ModeDictee.choices],
        "etat": etat,
        "erreur": erreur,
    }


@require_POST
def reglage_dictee(request):
    """Choix du mode de la dictée. Un changement est tracé au journal (ancien et nouveau
    mode : des codes, aucune donnée saisie)."""
    parametres = ParametresCabinet.charger()
    form = DicteeForm(request.POST)
    if not form.is_valid():
        erreur = "Choix non reconnu : touchez l'une des trois possibilités."
        if est_htmx(request):
            return render(request, "socle/_dictee.html", {
                "dictee": _contexte_dictee(parametres.mode_dictee, "erreur", erreur)},
                status=422)
        messages.error(request, erreur)
        return redirect("socle:parametres")
    ancien, nouveau = parametres.mode_dictee, form.cleaned_data["mode_dictee"]
    if nouveau != ancien:
        parametres.mode_dictee = nouveau
        parametres.save(update_fields=["mode_dictee"])
        tracer("reglage_dictee", parametres, utilisateur=request.user,
               ancien=ancien, nouveau=nouveau)
    if est_htmx(request):
        reponse = render(request, "socle/_dictee.html",
                         {"dictee": _contexte_dictee(nouveau, "ok")})
        # La page ouverte applique le nouveau mode sans rechargement (static/js/dictee.js).
        reponse["HX-Trigger"] = json.dumps({"dictee-mode": {"mode": nouveau}})
        return reponse
    messages.success(request, "Réglage de la dictée enregistré.")
    return redirect("socle:parametres")


def journal(request):
    action = request.GET.get("action", "")
    qs = Journal.objects.select_related("utilisateur")
    if action:
        qs = qs.filter(action=action)
    actions = (Journal.objects.order_by("action").values_list("action", flat=True)
               .distinct())
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "socle/journal.html",
                  {"page": page, "action": action, "actions": list(actions)})
