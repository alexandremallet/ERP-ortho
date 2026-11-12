from django.apps import AppConfig


class SauvegardeConfig(AppConfig):
    name = "apps.sauvegarde"
    label = "sauvegarde"
    verbose_name = "Sauvegarde"

    def ready(self):
        from apps.socle import avertissements

        from . import controles

        avertissements.enregistrer(controles.disque_non_chiffre)
        avertissements.enregistrer(controles.sauvegarde_en_retard)
