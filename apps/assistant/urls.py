from django.urls import path

from . import views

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
    path("demander/", views.demander, name="demander"),
    path("etat/", views.etat, name="etat"),
    path("propositions/<int:pk>/accepter/", views.accepter, name="accepter"),
    path("propositions/<int:pk>/ignorer/", views.ignorer, name="ignorer"),
    path("propositions/tout-accepter/", views.tout_accepter, name="tout_accepter"),
    path("demandes/<int:pk>/relancer/", views.relancer, name="relancer"),
    path("demandes/<int:pk>/annuler/", views.annuler, name="annuler"),
    path("demandes/relancer-tout/", views.relancer_tout, name="relancer_tout"),
]
