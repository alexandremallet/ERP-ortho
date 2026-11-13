"""URL de l'application documents (montées sous /envois/)."""
from django.urls import path

from . import views

app_name = "documents"

urlpatterns = [
    path("", views.liste_envois, name="envois"),
    path("<int:pk>/reessayer/", views.reessayer, name="reessayer"),
    path("<int:pk>/annuler/", views.annuler, name="annuler"),
    path("<int:pk>/envoye/", views.noter_envoye, name="noter_envoye"),
    path("<int:pk>/rouvrir/", views.rouvrir, name="rouvrir"),
    path("messagerie/", views.ecran_messagerie, name="messagerie"),
    path("messagerie/mot-de-passe/", views.definir_mot_de_passe, name="mot_de_passe"),
    path("messagerie/mot-de-passe/oublier/", views.oublier_mot_de_passe,
         name="oublier_mot_de_passe"),
    path("messagerie/tester/", views.tester_connexion, name="tester"),
    path("messagerie/essai/", views.preparer_essai, name="preparer_essai"),
    path("messagerie/essai/<int:pk>/", views.essai, name="essai"),
    path("messagerie/essai/<int:pk>/confirmer/", views.confirmer_essai, name="confirmer_essai"),
]
