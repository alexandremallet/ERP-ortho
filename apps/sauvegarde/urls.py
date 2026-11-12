"""URL de l'application sauvegarde (montées sous /sauvegarde/)."""
from django.urls import path

from . import views

app_name = "sauvegarde"

urlpatterns = [
    path("", views.ecran, name="ecran"),
    path("destination/", views.choisir_destination, name="destination"),
    path("phrase/", views.definir_phrase, name="phrase"),
    path("maintenant/", views.sauvegarder_maintenant, name="maintenant"),
]
