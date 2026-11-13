"""Déclarations du socle : champs éditables des paramètres et avertissements propres."""
from django.urls import reverse

from .avertissements import Avertissement

CHAMPS_EDITABLES_PARAMETRES = (
    "civilite", "nom", "prenom", "adresse_ligne1", "adresse_ligne2", "code_postal", "ville",
    "telephone", "email", "numero_adeli", "numero_rpps", "numero_assurance_maladie",
    "iban", "bic", "ordre_cheques", "pied_de_page_factures", "mention_confidentialite",
    "signature_comptes_rendus", "mot_de_passe_exige", "verrouillage_minutes",
    "seuil_echecs_connexion",
)

# DÉCISION PROVISOIRE : champs nécessaires à une facture (brief §6.5) et au courrier.
# L'ADELI n'y figure pas : l'identifiant de l'orthophoniste est désormais le RPPS.
CHAMPS_IMPORTANTS_PARAMETRES = (
    "nom", "prenom", "adresse_ligne1", "code_postal", "ville", "telephone", "email",
    "numero_rpps", "numero_assurance_maladie", "iban", "bic", "ordre_cheques",
)


def parametres_incomplets():
    from .models import ParametresCabinet

    parametres = ParametresCabinet.objects.filter(pk=ParametresCabinet.PK_UNIQUE).first()
    manquants = [c for c in CHAMPS_IMPORTANTS_PARAMETRES
                 if not parametres or not getattr(parametres, c)]
    if manquants:
        return Avertissement(
            "attention",
            f"Paramètres du cabinet incomplets : {len(manquants)} champ(s) important(s) à "
            "renseigner avant d'émettre une facture.",
            reverse("socle:parametres"),
        )
    return None


# Un canal représentatif par service d'envoi (connecteurs.registre.service_du_canal).
CANAUX_PAR_SERVICE = (("e-mail", "email"), ("courrier", "courrier_simple"), ("SMS", "sms"))


def mode_des_envois():
    """Dit, service par service, ce qui part en simulation (rien ne quitte alors le poste)."""
    from connecteurs import registre

    simules = [nom for nom, canal in CANAUX_PAR_SERVICE if registre.simulation_active(canal)]
    if not simules:
        return None
    if len(simules) == len(CANAUX_PAR_SERVICE):
        return Avertissement("info", "Mode simulation : aucun envoi ne quitte le poste.")
    return Avertissement("info", "Envois en simulation : " + ", ".join(simules)
                         + " (rien ne quitte le poste par ces canaux).")
