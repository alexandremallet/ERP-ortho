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
    "corps_succession", "objet_declaration", "corps_declaration",
    "calendrier_notaire", "delai_courrier_declaration_jours",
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

        # Décision du 14/11/2026 : rien de ce qui part vers une famille ou un établissement
        # (factures, relances, déclarations de créance) ne part un jour sans envoi
        # (dimanche par défaut). Les courriers aux médecins et les comptes rendus partent.
        from apps.documents import envois
        from apps.referentiels import coordonnees

        from . import services

        envois.restreindre_jours_d_envoi(
            ("facturation.facture", "relances.relance", "relances.declarationcreance"),
            lambda: ParametresRelances.charger().jours_sans_envoi or ())
        # Décision D92 (15/11/2026) : l'e-mail qui annonce une visite à un établissement
        # ne part pas non plus un jour sans envoi ; confirmé ce jour-là, il attend et part
        # tout seul le jour d'envoi suivant (lundi).
        envois.differer_jours_d_envoi(
            ("actes.visite",), lambda: ParametresRelances.charger().jours_sans_envoi or ())
        # Décision du 14/11/2026 : relance due pour un destinataire sans e-mail ni
        # portable → tâche « Trouver le téléphone ou l'e-mail de … » (une par personne).
        coordonnees.enregistrer_regle_relance(services.relance_sans_moyen_de_contact)

        # Écran « Messages » (apps.documents) : textes modifiables avec aperçu en direct.
        from . import messages_declares

        messages_declares.declarer_messages()
