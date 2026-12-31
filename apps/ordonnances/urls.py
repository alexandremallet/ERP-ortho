"""URL de l'application ordonnances (montées sous /ordonnances/).

Aucune URL de suppression : une ordonnance scannée ne se modifie ni ne s'efface ; une
demande se suit jusqu'à sa résolution (brief §1, §3).
"""
from django.urls import path

from . import views

app_name = "ordonnances"

urlpatterns = [
    path("", views.liste, name="liste"),
    path("nouvelle/", views.nouvelle, name="nouvelle"),
    path("patients/", views.recherche_patients, name="recherche_patients"),
    path("<int:pk>/", views.fiche, name="fiche"),
    path("<int:pk>/scan/", views.scan, name="scan"),
    path("<int:pk>/scan/en-grand/", views.scan_grand, name="scan_grand"),
    path("<int:pk>/image-soins2000/", views.image_export, name="image_export"),
    path("<int:pk>/exporter/", views.exporter, name="exporter"),
    path("<int:pk>/case/<slug:champ>/", views.case, name="case"),
    path("<int:pk>/controler/", views.controler, name="controler"),
    path("<int:pk>/fiche-ald/", views.ald_fiche_choix, name="ald_fiche"),
    path("<int:pk>/lier-acte/", views.lier_acte, name="lier_acte"),
    path("<int:pk>/liste-de-controle/", views.cases_controle, name="cases"),
    path("<int:pk>/assistant/", views.actions_assistant, name="actions_assistant"),
    path("<int:pk>/assistant/tout-accepter-et-controler/", views.tout_accepter_et_controler,
         name="tout_accepter_et_controler"),
    path("demandes/", views.liste_demandes, name="demandes"),
    path("demandes/preparer/", views.preparer_demandes, name="preparer_demandes"),
    path("demandes/<int:pk>/", views.demande, name="demande"),
    path("demandes/<int:pk>/zone-envoi/", views.zone_envoi, name="zone_envoi"),
    path("demandes/<int:pk>/preparer-envoi/", views.preparer_envoi, name="preparer_envoi"),
    path("demandes/<int:pk>/envois/<int:envoi_pk>/confirmer/", views.confirmer_envoi,
         name="confirmer_envoi"),
    path("demandes/<int:pk>/envois/<int:envoi_pk>/apimail/", views.envoi_manuel,
         name="envoi_manuel"),
    path("demandes/<int:pk>/lettre/<int:document_pk>/", views.lettre, name="lettre"),
    path("medecins/<int:medecin_pk>/demande-adeli/", views.demande_adeli, name="demande_adeli"),
    path("points/<int:point_pk>/facture-totale/", views.basculer, name="basculer"),
    path("actes/<int:pk>/facture-totale/", views.basculer_acte, name="basculer_acte"),
    path("points/<int:point_pk>/ordonnance-recue/", views.recevoir, name="recevoir"),
    path("points/<int:point_pk>/ald/", views.repondre_ald, name="repondre_ald"),
    path("parametres/", views.parametres, name="parametres"),
    path("parametres/ordre-des-moyens/", views.ordre_canaux, name="ordre_canaux"),
    path("parametres/<slug:champ>/", views.parametre, name="parametre"),
]
