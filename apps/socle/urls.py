from django.urls import path

from . import edition, views
from .middleware import CHEMIN_SANTE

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
    path("comptes/", views.liste_comptes, name="comptes"),
    path("comptes/creer/", views.creer_compte, name="creer_compte"),
    path("comptes/<int:pk>/role/", views.role_compte, name="role_compte"),
    path("comptes/<int:pk>/administrateur/", views.administrateur_compte,
         name="administrateur_compte"),
    path("comptes/<int:pk>/desactiver/", views.desactiver_compte, name="desactiver_compte"),
    path("comptes/<int:pk>/reactiver/", views.reactiver_compte, name="reactiver_compte"),
    path("mot-de-passe/", views.mot_de_passe, name="mot_de_passe"),
    path("mise-en-route/", views.ecran_mise_en_route, name="mise_en_route"),
    path("mise-en-route/progression/", views.progression_mise_en_route,
         name="mise_en_route_progression"),
    path("mise-en-route/masquer/", views.masquer_mise_en_route, name="masquer_mise_en_route"),
    path("lexique/", views.lexique, name="lexique"),
    # Sans nom, volontairement : la sonde répond sans session (voir middleware.CHEMIN_SANTE),
    # et le parcours de toutes les URL nommées (tests/scenarios/test_pages.py) exige
    # qu'une URL nommée renvoie vers la connexion sans session.
    path(CHEMIN_SANTE.strip("/") + "/", views.sante),
    path("edition/<slug:app_label>/<slug:modele>/<int:pk>/<slug:champ>/",
         edition.vue_edition, name="edition"),
]
