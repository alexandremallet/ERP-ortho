"""URL de l'application documents (montées sous /envois/)."""
from django.urls import path

from . import views, vues_messages

app_name = "documents"

urlpatterns = [
    path("", views.liste_envois, name="envois"),
    path("<int:pk>/reessayer/", views.reessayer, name="reessayer"),
    path("<int:pk>/annuler/", views.annuler, name="annuler"),
    path("<int:pk>/envoye/", views.noter_envoye, name="noter_envoye"),
    path("<int:pk>/rouvrir/", views.rouvrir, name="rouvrir"),
    path("messagerie/", views.ecran_messagerie, name="messagerie"),
    path("messagerie/mot-de-passe/", views.definir_mot_de_passe, name="mot_de_passe"),
    path("messagerie/mot-de-passe/oublier/", views.oublier_mot_de_passe,
         name="oublier_mot_de_passe"),
    path("messagerie/tester/", views.tester_connexion, name="tester"),
    path("messagerie/essai/", views.preparer_essai, name="preparer_essai"),
    path("messagerie/essai/<int:pk>/", views.essai, name="essai"),
    path("messagerie/essai/<int:pk>/confirmer/", views.confirmer_essai, name="confirmer_essai"),
    # Écran « Messages » : modèles de messages, aperçu en direct, aide de l'assistant.
    path("messages/", vues_messages.liste, name="messages"),
    path("messages/<str:code>/", vues_messages.message, name="message"),
    path("messages/<str:code>/apercu/", vues_messages.apercu, name="message_apercu"),
    path("messages/<str:code>/enregistrer/", vues_messages.enregistrer,
         name="message_enregistrer"),
    path("messages/<str:code>/origine/", vues_messages.origine, name="message_origine"),
    # Décision D100 : textes personnalisés pour un établissement ou un contact.
    path("messages/<str:code>/revenir/", vues_messages.revenir, name="message_revenir"),
    path("messages/<str:code>/chercher/", vues_messages.chercher, name="message_chercher"),
    path("messages/<str:code>/reformuler/", vues_messages.reformuler,
         name="message_reformuler"),
    path("messages/<str:code>/propositions/", vues_messages.propositions,
         name="message_propositions"),
    path("messages/<str:code>/propositions/<int:pk>/utiliser/", vues_messages.utiliser,
         name="message_utiliser"),
    path("messages/<str:code>/propositions/<int:pk>/ignorer/", vues_messages.ignorer,
         name="message_ignorer"),
]
