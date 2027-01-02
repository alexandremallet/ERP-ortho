from django.apps import AppConfig

# Champs éditables en ligne (brief §3). L'importance « fixe » est déclarée au socle ;
# l'importance qui dépend de l'objet (type de contact, lieu en dotation, ALD inconnue)
# est calculée par apps.referentiels.views.importants().
CHAMPS_LIEU = (
    "nom_affichage", "nom_simple", "type", "mode_facturation", "km_aller_retour",
    "telephone", "email", "email_facturation", "joindre_ordonnances", "facture_papier",
    "adresse_ligne1", "adresse_ligne2", "code_postal", "ville", "notes",
)
IMPORTANTS_LIEU = (
    "nom_affichage", "type", "mode_facturation", "km_aller_retour",
    "adresse_ligne1", "code_postal", "ville",
)
CHAMPS_ENTITE = ("nom", "email_facturation", "adresse_ligne1", "adresse_ligne2",
                 "code_postal", "ville")
IMPORTANTS_ENTITE = ("nom",)
CHAMPS_CONTACT = (
    "type", "civilite", "nom", "prenom",
    "email", "adresse_apicrypt", "adresse_mssante",
    "telephone_portable", "telephone_fixe", "telephone_secretariat",
    "adresse_numero", "adresse_rue", "adresse_complement", "code_postal", "ville",
    "rpps", "adeli", "canal_prefere", "notes",
)
IMPORTANTS_CONTACT = ("nom",)
CHAMPS_PATIENT = (
    "nom", "prenom", "date_naissance", "lieu_de_vie", "entite_facturation",
    "medecin_traitant", "prescripteur_habituel", "ald", "ald_date", "mutuelle", "service",
    "mesure_protection", "date_deces", "numero_securite_sociale",
)
IMPORTANTS_PATIENT = ("nom", "prenom", "date_naissance", "lieu_de_vie", "medecin_traitant", "ald")
CHAMPS_CONTACT_LIEU = ("fonction",)


def _non_archive(objet) -> bool:
    return not objet.est_archive


def _rattachement_modifiable(lien) -> bool:
    return not (lien.contact.est_archive or lien.lieu.est_archive)


def _entite_modifiable(entite) -> bool:
    return not (entite.est_archive or entite.lieu.est_archive)


class ReferentielsConfig(AppConfig):
    name = "apps.referentiels"
    label = "referentiels"
    verbose_name = "Référentiels"

    def ready(self):
        from apps.socle.edition import enregistrer_modele

        from . import signals
        from .models import Contact, ContactLieu, EntiteFacturation, Lieu, Patient

        enregistrer_modele(Lieu, champs=CHAMPS_LIEU, importants=IMPORTANTS_LIEU,
                           modifiable=_non_archive)
        enregistrer_modele(EntiteFacturation, champs=CHAMPS_ENTITE,
                           importants=IMPORTANTS_ENTITE, modifiable=_entite_modifiable)
        enregistrer_modele(Contact, champs=CHAMPS_CONTACT, importants=IMPORTANTS_CONTACT,
                           modifiable=_non_archive)
        enregistrer_modele(Patient, champs=CHAMPS_PATIENT, importants=IMPORTANTS_PATIENT,
                           modifiable=_non_archive)
        enregistrer_modele(ContactLieu, champs=CHAMPS_CONTACT_LIEU,
                           modifiable=_rattachement_modifiable)
        signals.brancher()

        # Assistant : « Remplir une fiche contact depuis un texte collé » (14/11/2026).
        from apps.assistant.registre import enregistrer

        from .ia import COMPETENCE

        enregistrer(COMPETENCE)

        # Fiches lues par l'assistant, créées seulement après relecture (décision D79).
        from .fiches_proposees import COMPETENCE as COMPETENCE_FICHES

        enregistrer(COMPETENCE_FICHES)

        # Numéro lu dans un e-mail : proposé, jamais écrit sans geste (décision D125).
        from .telephones import COMPETENCE as COMPETENCE_NUMEROS

        enregistrer(COMPETENCE_NUMEROS)
