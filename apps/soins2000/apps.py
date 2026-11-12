from django.apps import AppConfig


class Soins2000Config(AppConfig):
    name = "apps.soins2000"
    label = "soins2000"
    verbose_name = "Soins 2000"

    def ready(self):
        from apps.socle.edition import enregistrer_modele

        from . import signals
        from .models import SaisieSoins2000

        # Seule la note libre s'édite en ligne ; les statuts passent par les services.
        enregistrer_modele(SaisieSoins2000, champs=("note",))
        signals.brancher()
