"""URL de l'application soins2000 (montées sous /soins2000/).

Aucune URL de suppression : on archive, on ne supprime jamais (brief §3). Aucune URL ne
télétransmet ni ne pilote Soins 2000 : la saisie reste faite par l'utilisatrice.
"""
from django.urls import path

from . import views

app_name = "soins2000"

urlpatterns = [
    path("", views.liste, name="liste"),
    path("actes/<int:pk>/", views.fiche, name="fiche"),
    path("actes/<int:pk>/facture/", views.marquer_facture, name="marquer_facture"),
    path("actes/<int:pk>/rejet/", views.marquer_rejete, name="marquer_rejete"),
    path("actes/<int:pk>/dossier/", views.ouvrir_dossier, name="ouvrir_dossier"),
]
