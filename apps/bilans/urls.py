"""URL de l'application bilans (montées sous /bilans/).

Aucune URL de suppression : rien ne se supprime (brief §3).
"""
from django.urls import path

from . import views, vues_assistant, vues_envoi, vues_suite

app_name = "bilans"

urlpatterns = [
    path("", views.liste, name="liste"),
    path("parametres/", views.parametres, name="parametres"),
    # Image de la signature (décision D86) : déposer, remplacer, ne plus l'utiliser.
    path("parametres/signature/", views.signature, name="signature"),
    path("acte/<int:pk>/", views.acte, name="acte"),
    path("<int:pk>/", views.bilan, name="bilan"),
    path("<int:pk>/rubrique/<slug:code>/", views.rubrique, name="rubrique"),
    path("<int:pk>/cotation/", views.cotation, name="cotation"),
    # Décision D116 : la date du bilan (celle de l'acte) se change sur le compte rendu.
    path("<int:pk>/date/", views.date, name="date"),
    path("<int:pk>/copier/", views.copier, name="copier"),
    path("<int:pk>/apercu/", views.apercu, name="apercu"),
    path("<int:pk>/finaliser/", views.finaliser, name="finaliser"),
    path("<int:pk>/fait-hors-logiciel/", vues_suite.fait_hors_logiciel, name="fait_hors_logiciel"),
    path("<int:pk>/facture/", vues_suite.facture, name="suite_facture"),
    path("<int:pk>/ordonnance/", vues_suite.ordonnance, name="suite_ordonnance"),
    path("<int:pk>/rouvrir/", views.rouvrir, name="rouvrir"),
    path("<int:pk>/pdf/", views.pdf, name="pdf"),
    path("<int:pk>/revisions/<int:numero>/pdf/", views.pdf_revision, name="pdf_revision"),
    path("<int:pk>/fiche/apercu/", views.apercu_fiche, name="apercu_fiche"),
    path("<int:pk>/fiche/", views.generer_fiche, name="generer_fiche"),
    path("<int:pk>/fiche/pdf/", views.pdf_fiche, name="pdf_fiche"),
    path("<int:pk>/envois/preparer/", views.preparer_envoi, name="preparer_envoi"),
    path("<int:pk>/envois/<int:envoi_pk>/", views.envoi, name="envoi"),
    path("<int:pk>/envois/<int:envoi_pk>/confirmer/", views.confirmer_envoi,
         name="confirmer_envoi"),
    path("<int:pk>/envois/<int:envoi_pk>/manuel/", views.envoi_manuel, name="envoi_manuel"),
    path("<int:pk>/envois/<int:envoi_pk>/annuler/", views.annuler_envoi, name="annuler_envoi"),
    # Bloc « Envoyer le compte rendu » sous le bilan (décision D83) : les cases choisissent,
    # un seul aperçu puis une seule confirmation font partir.
    path("<int:pk>/envoi/choix/", vues_envoi.choix, name="envoi_choix"),
    path("<int:pk>/envoi/coordonnee/", vues_envoi.coordonnee, name="envoi_coordonnee"),
    path("<int:pk>/envoi/autre/", vues_envoi.autre, name="envoi_autre"),
    path("<int:pk>/envoi/preparer/", vues_envoi.preparer, name="preparer_envois"),
    path("<int:pk>/envoi/apercu/", vues_envoi.apercu, name="apercu_envois"),
    path("<int:pk>/envoi/confirmer/", vues_envoi.confirmer, name="confirmer_envois"),
    # Assistant (décision D60) : il propose, l'utilisatrice accepte ou ignore.
    path("<int:pk>/assistant/dictee/", vues_assistant.dictee, name="assistant_dictee"),
    path("<int:pk>/assistant/redaction/", vues_assistant.redaction,
         name="assistant_redaction"),
    path("<int:pk>/assistant/remplir/", vues_assistant.remplir, name="assistant_remplir"),
    path("<int:pk>/assistant/textes/", vues_assistant.textes, name="assistant_textes"),
    path("<int:pk>/assistant/tout-accepter/", vues_assistant.tout_accepter,
         name="assistant_tout_accepter"),
    path("<int:pk>/assistant/propositions/<int:proposition_pk>/accepter/",
         vues_assistant.accepter, name="assistant_accepter"),
    path("<int:pk>/assistant/propositions/<int:proposition_pk>/ignorer/",
         vues_assistant.ignorer, name="assistant_ignorer"),
]
