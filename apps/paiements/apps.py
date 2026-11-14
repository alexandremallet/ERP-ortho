from django.apps import AppConfig

# Paramètres éditables en ligne (brief §3) ; ce sont des paramètres, pas des constantes.
CHAMPS_PARAMETRES = (
    "motifs_cpam", "max_creances_combinaison", "csv_separateur", "csv_colonne_date",
    "csv_format_date", "csv_colonne_libelle", "csv_colonne_montant", "csv_colonne_debit",
    "csv_colonne_credit", "csv_separateur_decimal", "csv_lignes_entete",
    "delai_verification_cpam_jours",
)
IMPORTANTS_PARAMETRES = ("motifs_cpam", "delai_verification_cpam_jours")


class PaiementsConfig(AppConfig):
    name = "apps.paiements"
    label = "paiements"
    verbose_name = "Paiements et rapprochement"

    def ready(self):
        from apps.socle.edition import enregistrer_modele

        from .models import ParametresPaiements

        enregistrer_modele(ParametresPaiements, champs=CHAMPS_PARAMETRES,
                           importants=IMPORTANTS_PARAMETRES)

        # Assistant : « Expliquer une ligne du relevé » (décision du 14/11/2026).
        from apps.assistant.registre import enregistrer

        from .ia import COMPETENCE

        enregistrer(COMPETENCE)
