from django.apps import AppConfig

# Paramètres éditables en ligne (brief §3) ; ce sont des paramètres, pas des constantes.
CHAMPS_PARAMETRES = (
    "calendrier", "delai_mise_en_demeure_jours", "seuil_mise_en_demeure",
    "ecart_minimal_jours", "sms_actif", "duree_prescription_jours",
    "preavis_prescription_jours", "telephone_rappel",
    "objet_relance_1", "corps_relance_1", "objet_relance_2", "corps_relance_2",
    "objet_relance_3", "corps_relance_3", "objet_mise_en_demeure", "corps_mise_en_demeure",
    "suite_mise_en_demeure", "corps_copie_mise_en_demeure", "texte_sms",
    "rappel_periode_jours", "objet_rappel", "corps_rappel", "objet_succession",
    "corps_succession",
)
IMPORTANTS_PARAMETRES = (
    "calendrier", "delai_mise_en_demeure_jours", "telephone_rappel",
    "corps_relance_1", "corps_relance_2", "corps_relance_3", "corps_mise_en_demeure",
)


class RelancesConfig(AppConfig):
    name = "apps.relances"
    label = "relances"
    verbose_name = "Relances et recouvrement"

    def ready(self):
        from apps.socle.edition import enregistrer_modele

        from . import signals
        from .models import ParametresRelances

        enregistrer_modele(ParametresRelances, champs=CHAMPS_PARAMETRES,
                           importants=IMPORTANTS_PARAMETRES)
        signals.brancher()
