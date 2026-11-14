"""Écrans « Envois » (journal des envois) et « Messagerie » (réglages de la messagerie
réelle) — brief §1, §3, §9 « Messagerie », §10.

- Le mot de passe va directement dans le gestionnaire d'identifiants de Windows : il
  n'est jamais réaffiché, jamais renvoyé dans le HTML, jamais journalisé.
- « Tester la connexion » se connecte et s'authentifie sans envoyer de message.
- Le message d'essai ne part qu'à l'adresse de l'expéditeur, après aperçu et
  confirmation explicite, par `apps.documents.envois` comme tout envoi.
- L'écran Envois montre adresse et objet (c'est l'écran de l'utilisatrice) ; le journal
  d'audit et le journal technique n'en gardent rien.

Les écrans sont protégés par la session (apps.socle.middleware.VerrouillageMiddleware).
"""
from django.apps import apps as registre_apps
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from apps.sauvegarde.coffre import ErreurCoffre
from apps.socle.journal import tracer
from connecteurs import registre
from connecteurs.base import ConnecteurReelIndisponible, ErreurConnecteur, ErreurReseau

from . import envois, messagerie
from .apps import CHAMPS_MESSAGERIE
from .forms import ConfirmationEssaiForm, FiltreEnvoisForm, MotDePasseForm
from .models import (
    CanalEnvoi,
    Envoi,
    ModeMessagerie,
    ParametresMessagerie,
    StatutEnvoi,
)

OBJET_ESSAI = "Message d'essai de la messagerie du cabinet"
CORPS_ESSAI = (
    "Bonjour,\n\n"
    "Ce message d'essai a été envoyé par le logiciel de gestion du cabinet pour vérifier "
    "la messagerie. Il ne contient aucune donnée de patient.\n\n"
    "S'il vous parvient, la messagerie fonctionne.\n"
)

GROUPES_MESSAGERIE = (
    ("Mode d'envoi", ("mode",)),
    ("Expéditeur", ("expediteur_nom", "expediteur_adresse", "repondre_a",
                    "copie_cachee_a_soi")),
    ("Serveur d'envoi (mode SMTP)", ("smtp_hote", "smtp_port", "smtp_securite",
                                     "smtp_identifiant", "smtp_delai_s")),
    ("Brouillons (mode brouillon)", ("dossier_brouillons",)),
    ("Envois en attente", ("alerte_attente_jours",)),
)
assert {c for _, champs in GROUPES_MESSAGERIE for c in champs} == set(CHAMPS_MESSAGERIE)

ETATS_REESSAYABLES = (StatutEnvoi.EN_ATTENTE_RESEAU, StatutEnvoi.CONFIRME)
ETATS_ANNULABLES = (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU)


def _coffre():
    return messagerie._coffre()


def _est_essai(envoi: Envoi) -> bool:
    return envoi.objet_type == ParametresMessagerie._meta.label_lower


# --- Écran Envois -----------------------------------------------------------------------


def _libelle_objet(envoi: Envoi) -> str:
    """« facture n° 12 » : type et numéro seulement."""
    if not envoi.objet_type or envoi.objet_id is None:
        return ""
    if _est_essai(envoi):
        return "message d'essai"
    try:
        modele = registre_apps.get_model(envoi.objet_type)
    except (LookupError, ValueError):
        return f"{envoi.objet_type} n° {envoi.objet_id}"
    return f"{modele._meta.verbose_name} n° {envoi.objet_id}"


def _ligne(envoi: Envoi) -> dict:
    brouillon = envoi.brouillon_cree
    return {
        "envoi": envoi,
        "objet_lie": _libelle_objet(envoi),
        "brouillon": brouillon,
        "reessayable": envoi.statut in ETATS_REESSAYABLES and not brouillon,
        "annulable": envoi.statut in ETATS_ANNULABLES,
    }


@require_GET
def liste_envois(request):
    form = FiltreEnvoisForm(request.GET or None)
    qs = Envoi.objects.select_related("destinataire").order_by("-cree_le", "-id")
    if form.is_valid():
        if form.cleaned_data["statut"]:
            qs = qs.filter(statut=form.cleaned_data["statut"])
        if form.cleaned_data["canal"]:
            qs = qs.filter(canal=form.cleaned_data["canal"])
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "documents/envois.html", {
        "form": form,
        "page": page,
        "lignes": [_ligne(e) for e in page.object_list],
        "simulation_email": registre.simulation_active(CanalEnvoi.EMAIL),
    })


def _retour_liste(request):
    suite = request.POST.get("suite", "")
    url = reverse("documents:envois")
    if suite.startswith("?") and "\n" not in suite and "\r" not in suite:
        url += suite
    return redirect(url)


@require_POST
def reessayer(request, pk):
    envoi = get_object_or_404(Envoi, pk=pk)
    if envoi.statut not in ETATS_REESSAYABLES or envoi.brouillon_cree:
        messages.error(request, f"Envoi n° {envoi.pk} : rien à réessayer.")
        return _retour_liste(request)
    try:
        envoi = envois.expedier(envoi)
    except ConnecteurReelIndisponible:
        messages.error(request, "Aucun service d'envoi réel pour ce canal : rien n'est parti. "
                                "Envoyez-le depuis votre messagerie sécurisée.")
        return _retour_liste(request)
    except envois.JourSansEnvoi as erreur:
        # Décision du 14/11/2026 : facture ou relance, pas d'envoi le dimanche.
        messages.info(request, f"Envoi n° {envoi.pk} : {erreur}")
        return _retour_liste(request)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
        return _retour_liste(request)
    _message_issue(request, envoi)
    return _retour_liste(request)


def _message_issue(request, envoi: Envoi) -> None:
    if envoi.statut == StatutEnvoi.ENVOYE:
        suffixe = " (simulation : rien n'a quitté le poste)" if envoi.simule else ""
        messages.success(request, f"Envoi n° {envoi.pk} parti{suffixe}.")
    elif envoi.brouillon_cree:
        messages.info(request, f"Envoi n° {envoi.pk} : brouillon ouvert dans votre logiciel "
                               "de messagerie. Envoyez-le, puis cliquez « Je l'ai envoyé ».")
    elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
        messages.info(request, f"Envoi n° {envoi.pk} : toujours pas de connexion. Il partira "
                               "au retour du réseau.")
    elif envoi.statut == StatutEnvoi.ECHEC:
        messages.error(request, f"Envoi n° {envoi.pk} en échec : "
                                f"{envoi.erreur or 'refus du service'}")


@require_POST
def annuler(request, pk):
    envoi = get_object_or_404(Envoi, pk=pk)
    brouillon = envoi.brouillon_cree
    try:
        envois.annuler(envoi, request.user)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, str(erreur))
        return _retour_liste(request)
    texte = f"Envoi n° {envoi.pk} annulé : rien ne partira."
    if brouillon:
        texte += " Supprimez aussi le brouillon dans votre logiciel de messagerie."
    messages.success(request, texte)
    return _retour_liste(request)


@require_POST
def noter_envoye(request, pk):
    """« Je l'ai envoyé » : brouillon envoyé depuis le logiciel de messagerie."""
    envoi = get_object_or_404(Envoi, pk=pk)
    if not envoi.brouillon_cree:
        messages.error(request, "Seul un brouillon ouvert dans la messagerie se note envoyé ici.")
        return _retour_liste(request)
    try:
        envois.enregistrer_envoi_manuel(envoi, request.user)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, str(erreur))
        return _retour_liste(request)
    messages.success(request, f"Envoi n° {envoi.pk} noté envoyé depuis votre messagerie.")
    return _retour_liste(request)


@require_POST
def rouvrir(request, pk):
    envoi = get_object_or_404(Envoi, pk=pk)
    if not envoi.brouillon_cree:
        messages.error(request, "Aucun brouillon à rouvrir pour cet envoi.")
    elif messagerie.rouvrir_brouillon(envoi):
        messages.info(request, f"Brouillon de l'envoi n° {envoi.pk} rouvert dans votre "
                               "logiciel de messagerie.")
    else:
        messages.error(request, "Le brouillon n'a pas pu s'ouvrir : vérifiez le logiciel de "
                                "messagerie par défaut de Windows et le dossier des brouillons.")
    return _retour_liste(request)


# --- Écran Messagerie ------------------------------------------------------------------


def _contexte_messagerie(*, form_mot_de_passe=None) -> dict:
    parametres = ParametresMessagerie.charger()
    diagnostic = messagerie.diagnostiquer(parametres, _coffre())
    essais = Envoi.objects.filter(objet_type=ParametresMessagerie._meta.label_lower) \
        .order_by("-cree_le", "-id")[:5]
    return {
        "parametres": parametres,
        "diagnostic": diagnostic,
        "groupes": GROUPES_MESSAGERIE,
        "form_mot_de_passe": form_mot_de_passe or MotDePasseForm(),
        "essais": essais,
        "mode_smtp": parametres.mode == ModeMessagerie.SMTP,
        "dossier_brouillons_effectif": messagerie.dossier_brouillons(parametres),
    }


@require_GET
def ecran_messagerie(request):
    return render(request, "documents/messagerie.html", _contexte_messagerie())


@sensitive_variables("mot_de_passe")
@sensitive_post_parameters("mot_de_passe", "confirmation")
@require_POST
def definir_mot_de_passe(request):
    form = MotDePasseForm(request.POST)
    if not form.is_valid():
        # render_value=False : les erreurs s'affichent, les saisies jamais.
        return render(request, "documents/messagerie.html",
                      _contexte_messagerie(form_mot_de_passe=form), status=422)
    coffre = _coffre()
    remplacement = messagerie.etat_mot_de_passe(coffre) == messagerie.ETAT_DEFINI
    mot_de_passe = form.cleaned_data["mot_de_passe"]
    try:
        messagerie.definir_mot_de_passe(mot_de_passe, coffre)
    except ErreurCoffre:
        messages.error(request, "Le gestionnaire d'identifiants de Windows a refusé "
                                "l'enregistrement : le mot de passe n'a pas été changé.")
        return redirect("documents:messagerie")
    tracer("messagerie_mot_de_passe", utilisateur=request.user, remplacement=remplacement)
    messages.success(request, "Mot de passe rangé dans le gestionnaire d'identifiants de "
                              "Windows.")
    return redirect(reverse("documents:messagerie") + "#mot-de-passe")


@require_POST
def oublier_mot_de_passe(request):
    try:
        efface = messagerie.oublier_mot_de_passe(_coffre())
    except ErreurCoffre:
        messages.error(request, "Le gestionnaire d'identifiants de Windows ne répond pas : le "
                                "mot de passe n'a pas été effacé.")
        return redirect("documents:messagerie")
    tracer("messagerie_mot_de_passe_oublie", utilisateur=request.user, efface=efface)
    if efface:
        messages.success(request, "Mot de passe effacé du gestionnaire d'identifiants : plus "
                                  "aucun e-mail ne part avant d'en définir un nouveau.")
    else:
        messages.info(request, "Aucun mot de passe n'était défini.")
    return redirect(reverse("documents:messagerie") + "#mot-de-passe")


@require_POST
def tester_connexion(request):
    """Connexion et authentification au serveur d'envoi, SANS envoyer de message."""
    retour = reverse("documents:messagerie") + "#test"
    if registre.mode_simulation():
        messages.error(request, messagerie.RAISON_GARDE_FOU + " Aucune connexion n'est tentée.")
        return redirect(retour)
    parametres = ParametresMessagerie.lire()
    if parametres.mode == ModeMessagerie.BROUILLON:
        messages.info(request, "Mode brouillon : aucune connexion à tester, les messages "
                               "s'ouvrent dans votre logiciel de messagerie.")
        return redirect(retour)
    try:
        connecteur = messagerie.construire_connecteur(parametres, _coffre())
    except (ValueError, ErreurCoffre) as erreur:
        messages.error(request, f"Test impossible : {erreur}")
        return redirect(retour)
    try:
        resultat = connecteur.tester_connexion()
    except ErreurReseau as erreur:
        tracer("messagerie_test_connexion", utilisateur=request.user, issue="reseau")
        messages.error(request, f"Échec du test : {erreur}")
        return redirect(retour)
    except ErreurConnecteur as erreur:
        tracer("messagerie_test_connexion", utilisateur=request.user, issue="refus")
        messages.error(request, f"Échec du test : {erreur}")
        return redirect(retour)
    tracer("messagerie_test_connexion", utilisateur=request.user, issue="ok")
    messages.success(request, f"Test réussi : {resultat}")
    return redirect(retour)


@require_POST
def preparer_essai(request):
    """Prépare un message d'essai À L'ADRESSE DE L'EXPÉDITEUR seulement (rien ne part)."""
    parametres = ParametresMessagerie.charger()
    if not parametres.expediteur_adresse:
        messages.error(request, "Renseignez d'abord l'adresse de l'expéditeur.")
        return redirect("documents:messagerie")
    try:
        envoi = envois.preparer(canal=CanalEnvoi.EMAIL, adresse=parametres.expediteur_adresse,
                                objet=OBJET_ESSAI, corps=CORPS_ESSAI, objet_lie=parametres)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, f"Message d'essai impossible : {erreur}")
        return redirect("documents:messagerie")
    return redirect("documents:essai", pk=envoi.pk)


def _essai(pk: int) -> Envoi:
    envoi = get_object_or_404(Envoi, pk=pk)
    if not _est_essai(envoi):
        raise Http404("Ce n'est pas un message d'essai.")
    return envoi


def _rendre_essai(request, envoi: Envoi, form, status=200):
    parametres = ParametresMessagerie.lire()
    # Pas « documents/essai.html » : ce nom est le gabarit de l'essai PDF du lot 0.
    return render(request, "documents/message_essai.html", {
        "envoi": envoi,
        "a": envois.apercu(envoi),
        "form": form,
        "a_confirmer": envoi.statut == StatutEnvoi.A_CONFIRMER,
        "adresse_a_jour": envoi.adresse.lower() == parametres.expediteur_adresse.lower(),
    }, status=status)


@require_GET
def essai(request, pk):
    return _rendre_essai(request, _essai(pk), ConfirmationEssaiForm())


@require_POST
def confirmer_essai(request, pk):
    """Seule action qui fait partir le message d'essai, après confirmation explicite."""
    envoi = _essai(pk)
    form = ConfirmationEssaiForm(request.POST)
    if envoi.statut != StatutEnvoi.A_CONFIRMER:
        messages.info(request, "Ce message d'essai a déjà été traité.")
        return redirect("documents:messagerie")
    if not form.is_valid():
        return _rendre_essai(request, envoi, form, status=422)
    parametres = ParametresMessagerie.lire()
    if envoi.adresse.lower() != parametres.expediteur_adresse.lower():
        envois.annuler(envoi, request.user)
        messages.error(request, "L'adresse de l'expéditeur a changé depuis l'aperçu : le "
                                "message d'essai est annulé. Préparez-en un nouveau.")
        return redirect("documents:messagerie")
    try:
        envoi = envois.expedier(envois.confirmer(envoi, request.user))
    except ConnecteurReelIndisponible:
        messages.error(request, "Aucun service d'envoi réel : rien n'est parti.")
        return redirect("documents:messagerie")
    except envois.ErreurEnvoi as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
        return redirect("documents:messagerie")
    _message_issue(request, envoi)
    return redirect(reverse("documents:messagerie") + "#essai")
