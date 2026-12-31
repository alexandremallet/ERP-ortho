"""Écran « Mise à jour du logiciel » (décision D140)."""
from datetime import datetime

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from . import mise_a_jour
from .journal import tracer

LONGUEUR_MAX_CLE = 300


def _cle_presente() -> bool | None:
    """None si le coffre de Windows ne répond pas ; jamais la clé elle-même."""
    try:
        return bool(mise_a_jour.coffre().lire(mise_a_jour.NOM_JETON))
    except Exception:  # noqa: BLE001 - coffre absent du système
        return None


@require_GET
def ecran(request):
    situation = mise_a_jour.situation()
    verifie_le = None
    if situation.get("verifie_le"):
        try:
            verifie_le = timezone.localtime(datetime.fromisoformat(situation["verifie_le"]))
        except ValueError:
            pass
    return render(request, "socle/mise_a_jour.html", {
        "situation": situation, "verifie_le": verifie_le,
        "cle_presente": _cle_presente() if situation["active"] else None})


@require_POST
def verifier(request):
    version = mise_a_jour.verifier()
    erreur = mise_a_jour.lire_etat().erreur
    if version:
        messages.success(request, "Une nouvelle version est prête à être installée.")
    elif erreur:
        messages.error(request, erreur)
    else:
        messages.success(request, "Le logiciel est à jour.")
    return redirect("socle:mise_a_jour")


@require_POST
def installer(request):
    from .management.commands import lancer

    try:
        lancee = mise_a_jour.lancer_installation(reessayer=True)
    except OSError:
        messages.error(request, "La mise à jour n'a pas pu démarrer. Le logiciel continue de "
                                "fonctionner dans sa version actuelle.")
        return redirect("socle:mise_a_jour")
    if not lancee:
        messages.success(request, "Aucune mise à jour à installer.")
        return redirect("socle:mise_a_jour")
    tracer("mise_a_jour_lancee", utilisateur=request.user)
    lancer.arreter_pour_mise_a_jour()
    return render(request, "socle/mise_a_jour_en_cours.html")


@sensitive_post_parameters("cle")
@sensitive_variables("valeur")
@require_POST
def cle(request):
    """Range la clé de lecture du dépôt privé dans le coffre de Windows, ou la retire."""
    valeur = request.POST.get("cle", "").strip()
    try:
        if "retirer" in request.POST:
            mise_a_jour.coffre().effacer(mise_a_jour.NOM_JETON)
            tracer("mise_a_jour_cle_retiree", utilisateur=request.user)
            messages.success(request, "Clé d'accès retirée.")
        elif not valeur or len(valeur) > LONGUEUR_MAX_CLE or not valeur.isascii() \
                or not valeur.replace("_", "").isalnum():
            messages.error(request, "Cette clé n'a pas la forme attendue : recopiez-la en entier.")
        else:
            mise_a_jour.coffre().ecrire(mise_a_jour.NOM_JETON, valeur)
            tracer("mise_a_jour_cle_enregistree", utilisateur=request.user)
            messages.success(request, "Clé d'accès enregistrée dans le coffre de Windows.")
    except Exception:  # noqa: BLE001 - coffre absent ou refus : jamais la clé dans une trace
        messages.error(request, "Le coffre de Windows n'a pas répondu : rien n'a été changé.")
    return redirect("socle:mise_a_jour")
