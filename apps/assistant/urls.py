from django.urls import path

from . import views, vues_boite

app_name = "assistant"

# Seuls paramètres d'URL : `pk` et `champ` (le parcours de toutes les pages,
# tests/scenarios/test_pages.py, sait les fournir). Les objets métier passent par un
# jeton signé dans le corps ou la requête.
urlpatterns = [
    path("", views.ecran, name="ecran"),
    path("a-verifier/", views.a_verifier_ecran, name="a_verifier"),
    path("a-verifier/compte/", views.compte, name="compte"),
    path("a-verifier/ecarter/", views.ecarter, name="ecarter"),
    path("parametre/<slug:champ>/", views.parametre, name="parametre"),
    path("tester/", views.tester, name="tester"),
    # Clé du modèle payant, rangée dans le coffre de Windows (décision D120).
    path("cle/enregistrer/", views.cle_enregistrer, name="cle_enregistrer"),
    path("cle/retirer/", views.cle_retirer, name="cle_retirer"),
    path("cle/ranger/", views.cle_ranger, name="cle_ranger"),
    path("demander/", views.demander, name="demander"),
    path("etat/", views.etat, name="etat"),
    path("propositions/<int:pk>/accepter/", views.accepter, name="accepter"),
    path("propositions/<int:pk>/ignorer/", views.ignorer, name="ignorer"),
    path("propositions/tout-accepter/", views.tout_accepter, name="tout_accepter"),
    path("demandes/<int:pk>/relancer/", views.relancer, name="relancer"),
    path("demandes/<int:pk>/annuler/", views.annuler, name="annuler"),
    path("demandes/relancer-tout/", views.relancer_tout, name="relancer_tout"),
    # Boîte de réception relevée par l'assistant (décisions D74, D75).
    path("boite/", vues_boite.boite_reception, name="boite"),
    path("boite/relever/", vues_boite.relever, name="boite_relever"),
    path("boite/messages/<int:pk>/", vues_boite.message, name="message"),
    path("boite/messages/<int:pk>/transcrire/", vues_boite.transcrire,
         name="message_transcrire"),
    path("boite/messages/<int:pk>/annuler/", vues_boite.annuler_demandes,
         name="message_annuler"),
    path("boite/messages/<int:pk>/traite/", vues_boite.marquer_traite, name="message_traite"),
    path("boite/messages/<int:pk>/reprendre/", vues_boite.reprendre, name="message_reprendre"),
    path("boite/messages/<int:pk>/recopier/", vues_boite.recopier, name="message_recopier"),
    path("boite/pieces/<int:pk>/", vues_boite.piece, name="piece"),
    path("boite/pieces/<int:pk>/classer/", vues_boite.classer_piece, name="piece_classer"),
    path("boite/pieces/<int:pk>/ignorer/", vues_boite.ignorer_piece, name="piece_ignorer"),
]
