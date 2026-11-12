"""Écrans du socle : premier compte, connexion, verrouillage, accueil, tâches,
paramètres du cabinet, journal d'audit."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import avertissements, taches
from .forms import DeverrouillageForm, PremierCompteForm, TacheLibreForm
from .journal import tracer
from .middleware import (deverrouiller_session, est_htmx, session_verrouillee, url_sure,
                         verrouiller_session)
from .models import Journal, ParametresCabinet, Tache

CHAMPS_PARAMETRES = (
    ("Identité", ("civilite", "nom", "prenom")),
    ("Adresse professionnelle", ("adresse_ligne1", "adresse_ligne2", "code_postal", "ville")),
    ("Coordonnées", ("telephone", "email")),
    ("Identifiants professionnels", ("numero_rpps", "numero_adeli", "numero_assurance_maladie")),
    ("Paiement", ("iban", "bic", "ordre_cheques")),
    ("Factures", ("pied_de_page_factures",)),
    ("Comptes rendus", ("mention_confidentialite", "signature_comptes_rendus")),
    ("Sécurité", ("verrouillage_minutes",)),
)


def _suivant(request, defaut="socle:accueil"):
    cible = url_sure(request, request.POST.get("next") or request.GET.get("next"))
    return cible or redirect(defaut).url


# --- Comptes et session --------------------------------------------------------------

def premier_compte(request):
    """Création du premier compte ; fermé dès qu'un compte existe."""
    utilisateurs = get_user_model().objects
    if utilisateurs.exists():
        return redirect("socle:connexion")
    form = PremierCompteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            if utilisateurs.select_for_update().exists():
                return redirect("socle:connexion")
            # DÉCISION PROVISOIRE : le premier compte est super-utilisateur, pour
            # pouvoir créer le second compte et maintenir le logiciel (admin Django).
            utilisateur = utilisateurs.create_superuser(
                username=form.cleaned_data["nom"], email="",
                password=form.cleaned_data["mot_de_passe"],
            )
            utilisateur.groups.add(Group.objects.get(name=form.cleaned_data["role"]))
            tracer("premier_compte", utilisateur, utilisateur=utilisateur,
                   role=form.cleaned_data["role"])
        login(request, utilisateur, backend="django.contrib.auth.backends.ModelBackend")
        deverrouiller_session(request)
        tracer("connexion", utilisateur=utilisateur)
        return redirect("socle:accueil")
    return render(request, "socle/premier_compte.html", {"form": form})


def connexion(request):
    if request.user.is_authenticated and not session_verrouillee(request) \
            and request.method == "GET":
        return redirect(_suivant(request))
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            utilisateur = form.get_user()
            login(request, utilisateur)
            deverrouiller_session(request)
            tracer("connexion", utilisateur=utilisateur)
            return redirect(_suivant(request))
        tracer("connexion_echec")
    return render(request, "socle/connexion.html",
                  {"form": form, "next": url_sure(request, request.GET.get("next")) or ""})


@require_POST
def deconnexion(request):
    if request.user.is_authenticated:
        tracer("deconnexion", utilisateur=request.user)
    logout(request)
    return redirect("socle:connexion")


@require_POST
def verrouiller(request):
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
    if request.method == "POST":
        if form.is_valid():
            request.session.cycle_key()
            deverrouiller_session(request)
            tracer("deverrouillage", utilisateur=request.user)
            return redirect(_suivant(request))
        tracer("deverrouillage_echec", utilisateur=request.user)
    return render(request, "socle/verrouille.html",
                  {"form": form, "next": url_sure(request, request.GET.get("next")) or ""})


@require_POST
def activite(request):
    """Signal d'activité envoyé par le navigateur pendant une saisie longue (socle.js)."""
    return HttpResponse(status=204)


# --- Tableau de bord et tâches --------------------------------------------------

def accueil(request):
    return render(request, "socle/accueil.html", {
        "taches": Tache.objects.filter(statut=Tache.Statut.A_FAIRE),
        "avertissements": avertissements.collecter(),
        "form_tache": TacheLibreForm(),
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
    return render(request, "socle/parametres.html", {
        "parametres": ParametresCabinet.charger(),
        "groupes": CHAMPS_PARAMETRES,
    })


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
