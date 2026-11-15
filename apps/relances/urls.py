"""URL de l'application relances (montées sous /relances/).

Aucune URL de suppression : une relance préparée s'annule avant son départ, une créance
s'abandonne avec un motif (brief §3, §7 « Données »).
"""
from django.urls import path

from . import views

app_name = "relances"

urlpatterns = [
    path("revue/", views.revue_hebdomadaire, name="revue"),
    path("revue/continuer-sans-releve/", views.forcer, name="forcer"),
    path("revue/preparer/", views.preparer, name="preparer"),
    path("revue/valider-lot/", views.valider_lot, name="valider_lot"),
    path("<int:pk>/annuler/", views.annuler, name="annuler"),
    path("<int:pk>/documents/<int:document_pk>/", views.document, name="document"),
    path("<int:pk>/mise-en-demeure/", views.mise_en_demeure, name="mise_en_demeure"),
    path("<int:pk>/mise-en-demeure/valider/", views.valider_mise_en_demeure,
         name="valider_mise_en_demeure"),
    path("<int:pk>/avis-de-reception/", views.avis_reception, name="avis_reception"),
    path("factures/<int:pk>/mise-en-demeure/preparer/", views.preparer_mise_en_demeure,
         name="preparer_mise_en_demeure"),
    path("factures/<int:pk>/contester/", views.contester, name="contester"),
    path("factures/<int:pk>/lever-contestation/", views.lever_contestation,
         name="lever_contestation"),
    path("factures/<int:pk>/decider/", views.decider, name="decider"),
    path("factures/<int:pk>/arreter/", views.arreter, name="arreter"),
    path("factures/<int:pk>/reprendre/", views.reprendre, name="reprendre"),
    path("factures/<int:pk>/dossier/", views.exporter, name="exporter_dossier"),
    path("revue/declarations/<int:patient_pk>/preparer/", views.preparer_declaration,
         name="preparer_declaration"),
    path("declarations/<int:pk>/", views.declaration, name="declaration"),
    path("declarations/<int:pk>/valider/", views.valider_declaration,
         name="valider_declaration"),
    path("declarations/<int:pk>/annuler/", views.annuler_declaration,
         name="annuler_declaration"),
    path("declarations/<int:pk>/documents/<int:document_pk>/", views.document_declaration,
         name="document_declaration"),
    path("declarations/<int:pk>/reponse/", views.noter_reponse_notaire,
         name="noter_reponse_notaire"),
    path("declarations/<int:pk>/courrier/preparer/", views.preparer_courrier_declaration,
         name="preparer_courrier_declaration"),
    path("declarations/<int:pk>/courrier/valider/", views.valider_courrier_declaration,
         name="valider_courrier_declaration"),
    path("declarations/<int:pk>/courrier/annuler/", views.annuler_courrier_declaration,
         name="annuler_courrier_declaration"),
    path("parametres/calendrier-notaire/", views.calendrier_notaire,
         name="calendrier_notaire"),
    path("appels/<int:pk>/fait/", views.appel_fait, name="appel_fait"),
    path("parametres/", views.parametres, name="parametres"),
    path("parametres/calendrier/", views.calendrier, name="calendrier"),
    path("parametres/envois/", views.reglages, name="reglages"),
]
