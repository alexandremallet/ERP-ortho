from django.apps import AppConfig

# Paramètres éditables en ligne (brief §3) ; ce sont des paramètres, pas des constantes.
# Les séparateurs de liste ne sont pas proposés : le formulaire supprimerait leurs espaces.
CHAMPS_PARAMETRES = (
    "ordonnance_du_jour_acceptee", "regularisation_posterieure_acceptee",
    "ald_inconnue_suit_ordonnance", "relance_jours", "bascule_jours", "ordre_canaux",
    "libelle_canal_apicrypt", "libelle_canal_email", "prefixe_objet_relance",
    "mode_libelle", "libelle_ngap",
    "objet", "objet_adeli_seul", "appel", "introduction_actes_realises",
    "phrase_regularisation", "introduction_actes_a_venir", "phrase_nouvelle_ordonnance",
    "gabarit_identite", "gabarit_identite_sans_naissance", "gabarit_acte_realise",
    "gabarit_acte_a_venir", "gabarit_ordonnance_initiale", "gabarit_sans_ordonnance",
    "gabarit_defauts", "gabarit_corrections", "question_ald", "demande_adeli",
    "demande_adeli_seule", "gabarit_reponse", "remerciements", "gabarit_signature",
    "gabarit_les_deux", "correction_signature", "correction_date",
    "correction_prescripteur", "correction_patient", "correction_libelle",
    "correction_a_domicile", "format_date",
    "libelle_canal_mssante", "libelle_canal_courrier",
    "introduction_domicile_realises", "introduction_domicile_a_venir", "designation_domicile",
)
IMPORTANTS_PARAMETRES = ("relance_jours", "bascule_jours", "ordre_canaux", "mode_libelle")


class OrdonnancesConfig(AppConfig):
    name = "apps.ordonnances"
    label = "ordonnances"
    verbose_name = "Ordonnances"

    def ready(self):
        from apps.socle.edition import enregistrer_modele

        from . import signals
        from .models import ParametresOrdonnances

        enregistrer_modele(ParametresOrdonnances, champs=CHAMPS_PARAMETRES,
                           importants=IMPORTANTS_PARAMETRES)
        signals.brancher()

        # Les ordonnances alimentent l'historique de la fiche patient.
        from apps.referentiels.views import enregistrer_historique

        from .historique import ordonnances_du_patient

        enregistrer_historique(ordonnances_du_patient)

        # Assistant (décision D60) : lecture de l'ordonnance photographiée.
        from apps.assistant.registre import enregistrer

        from .ia import COMPETENCE

        enregistrer(COMPETENCE)

        # Écran « Messages » (apps.documents) : textes modifiables avec aperçu en direct.
        from . import messages_declares

        messages_declares.declarer_messages()
