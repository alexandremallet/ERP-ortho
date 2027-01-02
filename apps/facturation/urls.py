"""URL de l'application facturation (montées sous /facturation/).

Aucune URL de suppression : un brouillon s'abandonne, une facture émise fausse s'annule
(elle garde son numéro) puis se refait (décision D30), un envoi s'annule avant son départ
(brief §3, §7 « Factures », « Données »).
"""
from django.urls import path

from . import views

app_name = "facturation"

urlpatterns = [
    path("", views.tableau, name="tableau"),
    path("preparer/", views.preparer, name="preparer"),
    path("factures/<int:pk>/", views.facture, name="facture"),
    path("factures/<int:pk>/emettre/", views.emettre, name="emettre"),
    path("factures/<int:pk>/abandonner/", views.abandonner, name="abandonner"),
    path("factures/<int:pk>/pdf/", views.pdf_facture, name="pdf"),
    path("factures/<int:pk>/a-imprimer/", views.pdf_a_imprimer, name="a_imprimer"),
    path("factures/<int:pk>/remise-papier/", views.remise_papier, name="remise_papier"),
    path("factures/<int:pk>/envois/preparer/", views.preparer_envoi, name="preparer_envoi"),
    path("factures/<int:pk>/envois/<int:envoi_pk>/", views.envoi, name="envoi"),
    path("factures/<int:pk>/envois/<int:envoi_pk>/confirmer/", views.confirmer_envoi,
         name="confirmer_envoi"),
    path("factures/<int:pk>/envois/<int:envoi_pk>/annuler/", views.annuler_envoi,
         name="annuler_envoi"),
    path("factures/<int:pk>/annuler/", views.annuler, name="annuler"),
    # Ancienne adresse (avant D30) : le même écran « Annuler la facture ».
    path("factures/<int:pk>/avoir/", views.annuler, name="avoir"),
    path("factures/<int:pk>/feuille-de-soins/", views.feuille_soins, name="feuille_soins"),
    # PDF des pièces d'annulation de l'ancien système (consultation seulement).
    path("avoirs/<int:pk>/pdf/", views.pdf_avoir, name="pdf_avoir"),
    path("attestations/", views.attestations, name="attestations"),
    path("attestations/<int:pk>/relancee/", views.attestation_relancee,
         name="attestation_relancee"),
    path("attestations/<int:pk>/obtenue/", views.attestation_obtenue, name="attestation_obtenue"),
    path("attestations/<int:pk>/non-obtenue/", views.attestation_non_obtenue,
         name="attestation_non_obtenue"),
    path("attestations/<int:pk>/bascule/", views.bascule, name="bascule"),
    path("etablissements/", views.etablissements, name="etablissements"),
    path("etablissements/preparer/", views.preparer_etablissement,
         name="preparer_etablissement"),
    path("creances/", views.creances, name="creances"),
    path("parametres/", views.parametres, name="parametres"),
    path("parametres/logo/", views.logo, name="logo"),
]
