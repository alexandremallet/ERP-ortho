"""URL de l'application actes (montées sous /actes/).

Aucune URL de suppression : on archive, on ne supprime jamais (brief §3).
"""
from datetime import date

from django.urls import path, register_converter

from . import demarrer, journee, programmer, views, vues_assistant

app_name = "actes"


class ConvertisseurJour:
    """Jour au format AAAA-MM-JJ ; une date impossible (31/02) donne une page introuvable."""

    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, valeur: str) -> date:
        return date.fromisoformat(valeur)

    def to_url(self, valeur) -> str:
        return valeur.isoformat() if isinstance(valeur, date) else str(valeur)


register_converter(ConvertisseurJour, "jour")

urlpatterns = [
    path("visites/", views.visites, name="visites"),
    path("visites/nouvelle/", views.nouvelle_visite, name="nouvelle_visite"),
    path("visites/<int:pk>/", views.visite, name="visite"),
    path("visites/<int:pk>/actes/ajouter/", views.ajouter_acte, name="ajouter_acte"),
    path("visites/<int:pk>/patients/", views.patients_visite, name="patients_visite"),
    path("patients/<int:pk>/demarrer/", demarrer.demarrer, name="demarrer"),
    path("patients/<int:pk>/programmer/", programmer.programmer, name="programmer"),
    path("<int:pk>/", views.acte, name="acte"),
    path("<int:pk>/champ/<slug:champ>/", views.champ_acte, name="champ_acte"),
    path("<int:pk>/notes/nouvelle/", views.nouvelle_note, name="nouvelle_note"),
    path("notes/<int:pk>/", views.note, name="note"),
    path("tarifs/", views.tarifs, name="tarifs"),
    path("tarifs/<int:pk>/", views.grille, name="grille"),
    path("tarifs/<int:pk>/valider/", views.valider_grille, name="valider_grille"),
    # Demandes de bilan et annonce des visites (brief §6.2). Les champs d'une demande et
    # ses paramètres s'éditent par l'édition générique du socle (socle:edition).
    path("demandes/", views.demandes, name="demandes"),
    path("demandes/nouvelle/", views.nouvelle_demande, name="nouvelle_demande"),
    path("demandes/patients/", views.demande_patients, name="demande_patients"),
    path("demandes/planifier/", views.planifier, name="planifier"),
    path("demandes/parametres/", views.parametres_demandes, name="parametres_demandes"),
    path("demandes/<int:pk>/", views.demande, name="demande"),
    path("demandes/<int:pk>/ordonnance/", views.demande_ordonnance, name="demande_ordonnance"),
    path("demandes/<int:pk>/patient/", views.demande_identifier, name="demande_identifier"),
    path("demandes/<int:pk>/deplacer/", views.deplacer_demande, name="deplacer_demande"),
    path("demandes/<int:pk>/annuler/", views.annuler_demande, name="annuler_demande"),
    path("demandes/<int:pk>/acte/", views.creer_acte_demande, name="creer_acte_demande"),
    # « Ma journée » : la journée de visite au doigt (apps/actes/journee.py).
    path("journee/", journee.journee, name="journee"),
    path("journee/<jour:jour>/", journee.journee, name="journee"),
    path("journee/actes/<int:pk>/<slug:geste>/", journee.geste_acte, name="journee_geste"),
    # Décisions D75 et D88 : bilans prévus, bilans vides, carte Vitale à tout moment.
    path("journee/demandes/<int:pk>/carte-vitale/", journee.vitale_demande,
         name="journee_vitale"),
    # Décisions du 23/11/2026 : attestation de droits avant le bilan (D137), « premier
    # bilan » ou « renouvellement » changeable d'un toucher (D136).
    path("journee/demandes/<int:pk>/attestation/", journee.attestation_demande,
         name="journee_attestation"),
    path("journee/demandes/<int:pk>/type-bilan/", journee.type_bilan_demande,
         name="journee_type_bilan"),
    path("journee/demandes/<int:pk>/commencer/", journee.commencer,
         name="journee_commencer"),
    path("journee/demandes/<int:pk>/scanner/", journee.scanner, name="journee_scanner"),
    path("journee/demandes/<int:pk>/patient/", journee.saisir, name="journee_saisir"),
    path("journee/visites/<int:pk>/patients/", journee.patients, name="journee_patients"),
    path("journee/visites/<int:pk>/ajouter/", journee.ajouter_bilan,
         name="journee_ajouter_bilan"),
    path("visites/<int:pk>/demi-journee/", views.demi_journee_visite,
         name="demi_journee_visite"),
    path("visites/<int:pk>/annonce/", views.annonce_visite, name="annonce_visite"),
    path("visites/<int:pk>/annonce/preparer/", views.preparer_annonce, name="preparer_annonce"),
    path("visites/<int:pk>/annonce/<int:envoi_pk>/confirmer/", views.confirmer_annonce,
         name="confirmer_annonce"),
    path("visites/<int:pk>/annonce/<int:envoi_pk>/annuler/", views.annuler_annonce,
         name="annuler_annonce"),
    # Assistant (décision D60) : e-mail collé → demandes ; photo de l'agenda → visites.
    path("demandes/assistant/", vues_assistant.assistant_email, name="assistant_email"),
    path("demandes/assistant/lire/", vues_assistant.assistant_email_lire,
         name="assistant_email_lire"),
    path("demandes/assistant/<int:pk>/creer/", vues_assistant.assistant_email_creer,
         name="assistant_email_creer"),
    path("demandes/assistant/<int:pk>/ignorer/", vues_assistant.assistant_email_ignorer,
         name="assistant_email_ignorer"),
    path("demandes/assistant/tout-creer/", vues_assistant.assistant_email_tout_creer,
         name="assistant_email_tout_creer"),
    path("agenda/", vues_assistant.agenda, name="agenda"),
    path("agenda/<int:pk>/", vues_assistant.agenda_page, name="agenda_page"),
    path("agenda/<int:pk>/tableau/", vues_assistant.agenda_tableau, name="agenda_tableau"),
    path("agenda/<int:pk>/image/", vues_assistant.agenda_image, name="agenda_image"),
    path("agenda/<int:pk>/creer/", vues_assistant.agenda_creer, name="agenda_creer"),
    path("agenda/<int:pk>/fermer/", vues_assistant.agenda_fermer, name="agenda_fermer"),
    path("assistant/<int:pk>/relancer/", vues_assistant.assistant_relancer,
         name="assistant_relancer"),
    path("assistant/<int:pk>/abandonner/", vues_assistant.assistant_abandonner,
         name="assistant_abandonner"),
]
