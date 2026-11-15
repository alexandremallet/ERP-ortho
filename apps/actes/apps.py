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

        # Ordonnance importée rattachée d'office à la demande de bilan (D24) ; visites
        # recalculées quand l'ALD d'un patient ou le mode de facturation d'un lieu change.
        from . import signals

        signals.brancher()

        # Les actes alimentent l'historique de la fiche patient.
        from apps.referentiels.views import enregistrer_historique

        from .historique import actes_du_patient

        enregistrer_historique(actes_du_patient)

        # Demandes de bilan (brief §6.2) : historique du patient, édition en ligne des
        # champs d'une demande ouverte et des paramètres de l'annonce.
        from apps.socle.edition import enregistrer_modele

        from .demandes import demandes_du_patient
        from .models import Demande, ParametresDemandes, StatutDemande

        enregistrer_historique(demandes_du_patient)

        # Assistant (décision D60) : e-mail collé → demandes ; photo de l'agenda → visites.
        from . import ia

        ia.brancher()
        # Décision D75 : ordonnance scannée d'un « bilan vide » le jour J.
        from . import lecture_bilan_vide

        lecture_bilan_vide.brancher()
        enregistrer_modele(
            Demande,
            champs=("motif", "nomenclature_prevue", "date", "canal", "note",
                    "nom_patient_libre"),
            importants=("nomenclature_prevue",),
            modifiable=lambda demande: demande.statut in (StatutDemande.A_PLANIFIER,
                                                          StatutDemande.PLANIFIEE),
        )
        enregistrer_modele(
            ParametresDemandes,
            champs=("delai_attente_jours", "motif_par_defaut", "objet_annonce",
                    "introduction_annonce", "creneau_matin", "creneau_apres_midi",
                    "ligne_patient", "ligne_autre_un", "ligne_autres",
                    "invitation_ordonnances", "piece_vitale", "piece_payeur",
                    "piece_ordonnance", "piece_ordonnance_sans_intitule", "ordonnance_recue",
                    "ordonnance_a_controler", "ordonnance_non_conforme", "rappel_a_domicile",
                    "formule_fin", "acces_direct_propose"),
            importants=("delai_attente_jours",),
        )

        # Écran « Messages » (apps.documents) : textes modifiables avec aperçu en direct.
        from . import messages_declares

        messages_declares.declarer_messages()
