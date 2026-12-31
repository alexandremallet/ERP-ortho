"""URL de l'application sauvegarde (montées sous /sauvegarde/)."""
from django.urls import path

from . import views

app_name = "sauvegarde"

urlpatterns = [
    path("", views.ecran, name="ecran"),
    path("destination/", views.choisir_destination, name="destination"),
    path("google-drive/", views.utiliser_google_drive, name="google_drive"),
    path("phrase/", views.definir_phrase, name="phrase"),
    path("phrase/generer/", views.generer_phrase, name="generer"),
    path("phrase/generee/", views.confirmer_phrase_generee, name="confirmer_generee"),
    path("maintenant/", views.sauvegarder_maintenant, name="maintenant"),
]
