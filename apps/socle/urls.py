from django.urls import path

from . import edition, views

app_name = "socle"

urlpatterns = [
    path("", views.accueil, name="accueil"),
    path("premier-compte/", views.premier_compte, name="premier_compte"),
    path("connexion/", views.connexion, name="connexion"),
    path("deconnexion/", views.deconnexion, name="deconnexion"),
    path("verrouiller/", views.verrouiller, name="verrouiller"),
    path("verrouille/", views.verrouille, name="verrouille"),
    path("activite/", views.activite, name="activite"),
    path("taches/", views.liste_taches, name="taches"),
    path("taches/ajouter/", views.ajouter_tache, name="ajouter_tache"),
    path("taches/<int:pk>/statut/", views.statut_tache, name="statut_tache"),
    path("parametres/", views.parametres, name="parametres"),
    path("journal/", views.journal, name="journal"),
    path("edition/<slug:app_label>/<slug:modele>/<int:pk>/<slug:champ>/",
         edition.vue_edition, name="edition"),
]
