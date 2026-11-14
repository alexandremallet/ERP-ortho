from django.apps import AppConfig

# Champs des paramètres de la messagerie éditables en ligne (le mot de passe n'en est pas :
# il vit dans le gestionnaire d'identifiants de Windows).
CHAMPS_MESSAGERIE = (
    "mode", "expediteur_nom", "expediteur_adresse", "repondre_a", "smtp_hote", "smtp_port",
    "smtp_securite", "smtp_identifiant", "smtp_delai_s", "copie_cachee_a_soi",
    "dossier_brouillons", "alerte_attente_jours",
)
CHAMPS_IMPORTANTS_MESSAGERIE = ("expediteur_adresse", "smtp_hote", "smtp_identifiant")


class DocumentsConfig(AppConfig):
    name = "apps.documents"
    label = "documents"

    def ready(self):
        from apps.socle import avertissements
        from apps.socle.edition import enregistrer_modele
        from connecteurs import registre

        from . import messagerie
        from .models import ParametresMessagerie

        enregistrer_modele(ParametresMessagerie, champs=CHAMPS_MESSAGERIE,
                           importants=CHAMPS_IMPORTANTS_MESSAGERIE)
        avertissements.enregistrer(messagerie.avertissement_messagerie)
        # Le registre ne consulte ce fournisseur que si le garde-fou global est coupé.
        registre.definir_fournisseur_messagerie(messagerie.connecteur_reel)

        # Assistant (décision D60) : reformuler un modèle de message à la demande.
        from apps.assistant.registre import enregistrer

        from .reformulation import COMPETENCE

        enregistrer(COMPETENCE)
