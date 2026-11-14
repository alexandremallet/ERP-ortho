from django.apps import AppConfig


class SocleConfig(AppConfig):
    name = "apps.socle"
    label = "socle"
    verbose_name = "Socle"

    def ready(self):
        from pathlib import Path

        from django.conf import settings

        # WhiteNoise sert static/ par ses « finders » ; il attend aussi STATIC_ROOT.
        if settings.STATIC_ROOT:
            Path(settings.STATIC_ROOT).mkdir(parents=True, exist_ok=True)

        from . import avertissements, controles
        from .edition import enregistrer_modele
        from .models import ParametresCabinet

        enregistrer_modele(
            ParametresCabinet,
            champs=controles.CHAMPS_EDITABLES_PARAMETRES,
            importants=controles.CHAMPS_IMPORTANTS_PARAMETRES,
        )
        avertissements.enregistrer(controles.parametres_incomplets)
        avertissements.enregistrer(controles.mode_des_envois)

        # Recherche unique : fournisseurs du socle (patients, lieux, contacts, factures,
        # écrans) ; « Demander à l'assistant » (compétence socle.question).
        from . import ia, recherche

        recherche.brancher()
        ia.brancher()
