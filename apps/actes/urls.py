"""URL de l'application actes (montées sous /actes/).

Aucune URL de suppression : on archive, on ne supprime jamais (brief §3).
"""
from django.urls import path

from . import views

app_name = "actes"

urlpatterns = [
    path("visites/", views.visites, name="visites"),
    path("visites/nouvelle/", views.nouvelle_visite, name="nouvelle_visite"),
    path("visites/<int:pk>/", views.visite, name="visite"),
    path("visites/<int:pk>/actes/ajouter/", views.ajouter_acte, name="ajouter_acte"),
    path("visites/<int:pk>/patients/", views.patients_visite, name="patients_visite"),
    path("<int:pk>/", views.acte, name="acte"),
    path("<int:pk>/champ/<slug:champ>/", views.champ_acte, name="champ_acte"),
    path("<int:pk>/notes/nouvelle/", views.nouvelle_note, name="nouvelle_note"),
    path("notes/<int:pk>/", views.note, name="note"),
    path("tarifs/", views.tarifs, name="tarifs"),
    path("tarifs/<int:pk>/", views.grille, name="grille"),
    path("tarifs/<int:pk>/valider/", views.valider_grille, name="valider_grille"),
]
