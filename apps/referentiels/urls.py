"""URL de l'application referentiels (montées sous /dossiers/).

Aucune URL de suppression : on archive, on ne supprime jamais (brief §3).
"""
from django.urls import path

from . import ajout_rapide, views, vues_fiches

app_name = "referentiels"

urlpatterns = [
    # Fiches lues par l'assistant, créées seulement après relecture (décision D79).
    path("fiches-a-relire/", vues_fiches.liste, name="fiches_a_relire"),
    path("fiches-a-relire/<int:pk>/", vues_fiches.fiche_a_relire, name="fiche_a_relire"),
    path("fiches-a-relire/<int:pk>/creer/", vues_fiches.creer, name="fiche_a_relire_creer"),
    path("fiches-a-relire/<int:pk>/reprendre/", vues_fiches.reprendre,
         name="fiche_a_relire_reprendre"),
    path("fiches-a-relire/<int:pk>/ignorer/", vues_fiches.ignorer,
         name="fiche_a_relire_ignorer"),
    path("", views.etablissements, name="etablissements"),
    path("arbre/", views.arbre, name="arbre"),
    # Fenêtre « + » : créer une fiche sans quitter l'écran (décision D101).
    path("ajout-rapide/<slug:genre>/", ajout_rapide.vue, name="ajout_rapide"),
    path("lieux/nouveau/", views.creer_lieu, name="creer_lieu"),
    path("lieux/<int:pk>/", views.lieu, name="lieu"),
    path("lieux/<int:pk>/entites/ajouter/", views.ajouter_entite, name="ajouter_entite"),
    path("lieux/<int:pk>/contacts/rattacher/", views.rattacher_contact, name="rattacher_contact"),
    path("lieux/<int:pk>/contacts/creer/", views.creer_contact_rattache,
         name="creer_contact_rattache"),
    path("patients/nouveau/", views.creer_patient, name="creer_patient"),
    path("patients/<int:pk>/", views.patient, name="patient"),
    path("patients/<int:pk>/deces/", views.deces, name="deces"),
    path("patients/<int:pk>/supprimer/", views.supprimer_patient, name="supprimer_patient"),
    path("patients/<int:pk>/exporter/", views.exporter_patient, name="exporter_patient"),
    path("patients/<int:pk>/contacts/lier/", views.lier_contact, name="lier_contact"),
    path("patients/<int:pk>/contacts/creer/", views.creer_contact_lie, name="creer_contact_lie"),
    path("patients/<int:pk>/entite/", views.patient_entite, name="patient_entite"),
    path("patients/<int:pk>/notaire/creer/", views.creer_notaire, name="creer_notaire"),
    path("contacts/<int:pk>/ordre-canaux/", views.ordre_canaux, name="ordre_canaux"),
    path("liens/<int:pk>/payeur-par-defaut/", views.payeur_par_defaut, name="payeur_par_defaut"),
    path("liens/<int:pk>/retirer/", views.retirer_lien, name="retirer_lien"),
    path("contacts/", views.contacts, name="contacts"),
    path("contacts/nouveau/", views.creer_contact, name="creer_contact"),
    path("contacts/chercher/", views.chercher_contacts, name="chercher_contacts"),
    path("contacts/<int:pk>/", views.contact, name="contact"),
    # Assistant : remplir une fiche contact depuis un texte collé (propose, on vérifie).
    path("contacts/<int:pk>/assistant/", views.contact_texte, name="contact_texte"),
    path("contacts/<int:pk>/champs/", views.contact_champs, name="contact_champs"),
    path("contacts/nouveau/assistant/", views.contact_texte_creation,
         name="contact_texte_creation"),
    path("contacts/nouveau/assistant/etat/", views.contact_texte_creation_etat,
         name="contact_texte_creation_etat"),
    path("contacts/<int:pk>/annuaire/reprendre/", views.annuaire_reprendre,
         name="annuaire_reprendre"),
    path("medecins-a-appeler/", views.medecins_a_appeler, name="medecins_a_appeler"),
    # Autres numéros de téléphone d'une fiche de contact ou de lieu (décision D124).
    path("<slug:modele>/<int:pk>/numeros/", views.numeros, name="numeros"),
    path("<slug:modele>/<int:pk>/numeros/ajouter/", views.numero_ajouter,
         name="numero_ajouter"),
    path("numeros/<int:pk>/retirer/", views.numero_retirer, name="numero_retirer"),
    path("numeros/<int:pk>/remettre/", views.numero_remettre, name="numero_remettre"),
    path("<slug:modele>/<int:pk>/archiver/", views.archiver, name="archiver"),
    path("<slug:modele>/<int:pk>/desarchiver/", views.desarchiver, name="desarchiver"),
    path("edition/<slug:modele>/<int:pk>/<slug:champ>/", views.edition, name="edition"),
]
