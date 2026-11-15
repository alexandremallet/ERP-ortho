"""Écran « Journal » (menu Plus → Journal ; décision D78 du 15/11/2026).

Sur une page : créer un rapport de problème, les problèmes enregistrés (incidents) avec
« Vu », l'activité technique du jour (filtre « erreurs seulement »), les actions
enregistrées (journal d'audit, filtre par action et pages), les fichiers de journaux.
"""
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import horloge, journaux
from .models import Incident, Journal

NOMBRE_INCIDENTS = 20
NOMBRE_LIGNES = 200
PAR_PAGE_AUDIT = 50


def ecran(request):
    action = request.GET.get("action", "")
    erreurs_seulement = request.GET.get("erreurs") == "1"

    audit = Journal.objects.select_related("utilisateur")
    if action:
        audit = audit.filter(action=action)
    actions = list(Journal.objects.order_by("action").values_list("action", flat=True)
                   .distinct())
    page = Paginator(audit, PAR_PAGE_AUDIT).get_page(request.GET.get("page"))

    jour = horloge.aujourdhui()
    return render(request, "socle/journaux.html", {
        "incidents": list(Incident.objects.all()[:NOMBRE_INCIDENTS]),
        "incidents_non_vus": Incident.objects.filter(vu=False).count(),
        "jour": jour,
        "lignes": [(ligne, journaux.est_ligne_d_erreur(ligne)) for ligne in
                   journaux.dernieres_lignes(jour, NOMBRE_LIGNES,
                                             erreurs_seulement=erreurs_seulement)],
        "nombre_lignes": NOMBRE_LIGNES,
        "erreurs_seulement": erreurs_seulement,
        "page": page, "action": action, "actions": actions,
        "fichiers": journaux.lister_fichiers(),
        "version": journaux.version_logiciel(),
        "jours_consolidation": journaux.jours_consolidation(),
    })


@require_POST
def incident_vu(request):
    """« Vu » sur un incident (champ `incident`) ou sur tous (champ `tous`)."""
    a_marquer = Incident.objects.filter(vu=False)
    if request.POST.get("tous") != "1":
        identifiant = request.POST.get("incident", "")
        if not identifiant.isdigit():
            messages.error(request, "Problème introuvable.")
            return redirect(reverse("socle:journal") + "#incidents")
        a_marquer = a_marquer.filter(pk=int(identifiant))
    nombre = a_marquer.update(vu=True, vu_le=horloge.maintenant())
    if nombre:
        from .journal import tracer

        tracer("incidents_vus", utilisateur=request.user, nombre=nombre)
    return redirect(reverse("socle:journal") + "#incidents")


@require_POST
def rapport(request):
    """Fabrique le rapport de problème et le fait enregistrer par le navigateur."""
    description = request.POST.get("description", "")
    try:
        chemin = journaux.creer_rapport(description, utilisateur=request.user)
    except OSError as erreur:
        journaux.logger.error("rapport de problème impossible (%s)", type(erreur).__name__)
        messages.error(request, "Le rapport n'a pas pu être créé : le dossier des journaux "
                                "n'est pas accessible en écriture.")
        return redirect(reverse("socle:journal") + "#rapport")
    return FileResponse(open(chemin, "rb"), as_attachment=True, filename=chemin.name,
                        content_type="application/zip")
