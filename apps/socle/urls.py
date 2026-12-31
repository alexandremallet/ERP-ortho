from django.urls import path

from . import edition, views, vues_journaux, vues_mise_a_jour, vues_recherche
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
    path("parametres/dictee/", views.reglage_dictee, name="dictee"),
    # Écran « Journal » (décision D78) : incidents, journal technique, audit, fichiers,
    # rapport de problème. Remplace l'ancienne liste seule du journal d'audit.
    path("journal/", vues_journaux.ecran, name="journal"),
    path("journal/incidents/vu/", vues_journaux.incident_vu, name="journal_incident_vu"),
    path("journal/rapport/", vues_journaux.rapport, name="journal_rapport"),
    # Mise à jour du logiciel (décision D140).
    path("mise-a-jour/", vues_mise_a_jour.ecran, name="mise_a_jour"),
    path("mise-a-jour/verifier/", vues_mise_a_jour.verifier, name="mise_a_jour_verifier"),
    path("mise-a-jour/installer/", vues_mise_a_jour.installer, name="mise_a_jour_installer"),
    path("mise-a-jour/cle/", vues_mise_a_jour.cle, name="mise_a_jour_cle"),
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
    # Recherche unique : page complète (GET, ?q=) et panneau au fil de la frappe (POST :
    # le texte tapé ne figure dans aucune adresse) ; questions à l'assistant (POST).
    path("recherche/", vues_recherche.recherche_page, name="recherche"),
    path("recherche/panneau/", vues_recherche.panneau, name="recherche_panneau"),
    path("recherche/question/", vues_recherche.question, name="recherche_question"),
    path("recherche/question/etat/", vues_recherche.question_etat,
         name="recherche_question_etat"),
    path("recherche/question/ouvrir/", vues_recherche.question_ouvrir,
         name="recherche_question_ouvrir"),
    path("recherche/question/vu/", vues_recherche.question_vu, name="recherche_question_vu"),
    # Sans nom, volontairement : la sonde répond sans session (voir middleware.CHEMIN_SANTE),
    # et le parcours de toutes les URL nommées (tests/scenarios/test_pages.py) exige
    # qu'une URL nommée renvoie vers la connexion sans session.
    path(CHEMIN_SANTE.strip("/") + "/", views.sante),
    path("edition/<slug:app_label>/<slug:modele>/<int:pk>/<slug:champ>/",
         edition.vue_edition, name="edition"),
]
