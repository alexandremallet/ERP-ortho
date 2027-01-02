from django.apps import AppConfig

# Paramètres éditables en ligne (brief §3) ; ce sont des paramètres, pas des constantes.
CHAMPS_PARAMETRES = (
    "format_numero", "numero_depart", "format_numero_avoir", "numero_depart_avoir",
    "echeance_jours", "regroupement_jours", "modele_objet_facture", "modele_corps_facture",
    "mention_legale_facture", "modele_objet_facture_etablissement",
    "modele_corps_facture_etablissement", "banque",
)
IMPORTANTS_PARAMETRES = (
    "format_numero", "echeance_jours", "modele_objet_facture", "modele_corps_facture",
)


class FacturationConfig(AppConfig):
    name = "apps.facturation"
    label = "facturation"
    verbose_name = "Facturation"

    def ready(self):
        from apps.socle.edition import enregistrer_modele

        from . import signals
        from .models import ParametresFacturation

        enregistrer_modele(ParametresFacturation, champs=CHAMPS_PARAMETRES,
                           importants=IMPORTANTS_PARAMETRES)
        signals.brancher()

        # Les factures et avoirs alimentent l'historique de la fiche patient.
        from apps.referentiels.views import enregistrer_historique

        from .historique import factures_du_patient

        enregistrer_historique(factures_du_patient)

        # Écran « Messages » (apps.documents) : textes modifiables avec aperçu en direct.
        from . import messages_declares

        messages_declares.declarer_messages()
