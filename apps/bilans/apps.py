from django.apps import AppConfig

# Données communes du bilan éditées en ligne (brief §3) : modifiables en brouillon
# seulement ; un compte rendu finalisé se rouvre explicitement (services.rouvrir).
CHAMPS_COMMUNS = (
    "titre", "indications", "destinataire", "copie_equipe_soignante",
    "observations_generales", "conclusion", "projet_therapeutique", "notes_dictees",
)
IMPORTANTS_COMMUNS = ("titre", "indications", "destinataire")
IMPORTANTS_PARAMETRES = (
    "texte_remise_equipe", "texte_sans_remise", "objet_envoi", "corps_envoi",
    "objet_envoi_non_securise", "corps_envoi_non_securise", "qualite_professionnelle",
)
# Décision D82 : « Proposer la dictée des notes » (désactivé par défaut).
CHAMPS_PARAMETRES = (*IMPORTANTS_PARAMETRES, "proposer_dictee")


class BilansConfig(AppConfig):
    name = "apps.bilans"
    label = "bilans"
    verbose_name = "Bilans et comptes rendus"

    def ready(self):
        from apps.referentiels.views import enregistrer_historique
        from apps.socle.edition import enregistrer_modele

        from . import ia, signals
        from .historique import bilans_du_patient
        from .models import Bilan, ParametresBilans

        enregistrer_modele(Bilan, champs=CHAMPS_COMMUNS, importants=IMPORTANTS_COMMUNS,
                           modifiable=lambda bilan: bilan.est_brouillon)
        enregistrer_modele(ParametresBilans, champs=CHAMPS_PARAMETRES,
                           importants=IMPORTANTS_PARAMETRES)
        signals.brancher()
        enregistrer_historique(bilans_du_patient)
        # Compétences de l'assistant : remplir le formulaire depuis les notes dictées,
        # proposer les textes de synthèse (décision D60).
        ia.brancher()

        # Écran « Messages » (apps.documents) : textes modifiables avec aperçu en direct.
        from . import messages_declares

        messages_declares.declarer_messages()
