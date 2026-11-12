from django.apps import AppConfig


class ActesConfig(AppConfig):
    name = "apps.actes"
    label = "actes"

    def ready(self):
        from apps.socle import avertissements

        from . import veille

        # Les champs d'acte ne sont PAS déclarés à l'édition générique du socle : toute
        # modification d'un acte passe par services.enregistrer_acte (apps/actes/views.py).
        avertissements.enregistrer(veille.controle_des_tarifs)

        # Les actes alimentent l'historique de la fiche patient.
        from apps.referentiels.views import enregistrer_historique

        from .historique import actes_du_patient

        enregistrer_historique(actes_du_patient)
