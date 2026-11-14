"""URL de l'application paiements (montées sous /paiements/).

Aucune URL de suppression : un paiement s'annule avec un motif, une ligne du relevé
s'ignore avec une note et peut être remise à rapprocher (brief §3, §7 « Données »).
"""
from django.urls import path

from . import views

app_name = "paiements"

urlpatterns = [
    # Synthèses (onglets).
    path("", views.creances, name="creances"),
    path("encaissements/", views.encaissements, name="encaissements"),
    path("encaissements/export/", views.exporter_encaissements, name="export_encaissements"),
    path("paiements/", views.liste_paiements, name="paiements"),
    path("paiements/<int:pk>/annuler/", views.annuler_paiement, name="annuler_paiement"),
    path("trop-percus/", views.trop_percus, name="trop_percus"),
    path("trop-percus/<int:pk>/traiter/", views.traiter_trop_percu, name="traiter_trop_percu"),
    path("cpam/", views.creances_cpam, name="cpam"),
    path("cpam/taches/<int:pk>/verifiee/", views.cpam_verifiee, name="cpam_verifiee"),
    path("parametres/", views.parametres, name="parametres"),
    # Revue hebdomadaire, étapes 1 à 3 (écran guide : relances:revue).
    path("releves/", views.liste_releves, name="releves"),
    path("releves/importer/", views.importer, name="importer_releve"),
    path("lignes/<int:pk>/valider/", views.valider, name="valider"),
    path("lignes/<int:pk>/rapprocher/", views.rapprocher, name="rapprocher"),
    path("lignes/<int:pk>/a-expliquer/", views.a_expliquer, name="a_expliquer"),
    path("lignes/<int:pk>/ignorer/", views.ignorer, name="ignorer"),
    path("lignes/<int:pk>/remettre/", views.remettre, name="remettre"),
    # Assistant : « Expliquer une ligne du relevé » (propose ; l'utilisatrice valide).
    path("lignes/<int:pk>/assistant/", views.assistant_ligne, name="assistant_ligne"),
    path("lignes/<int:pk>/assistant/demander/", views.assistant_demander,
         name="assistant_demander"),
    path("assistant/lignes/", views.assistant_zone, name="assistant_zone"),
    path("assistant/propositions/<int:pk>/valider/", views.assistant_valider,
         name="assistant_valider"),
    path("assistant/propositions/<int:pk>/ignorer/", views.assistant_ignorer,
         name="assistant_ignorer"),
    path("cheques/saisir/", views.saisir_cheque, name="saisir_cheque"),
    path("remises/creer/", views.creer_remise, name="creer_remise"),
    path("remises/<int:pk>/rapprocher/", views.rapprocher_remise, name="rapprocher_remise"),
]
