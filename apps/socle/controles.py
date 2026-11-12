"""Déclarations du socle : champs éditables des paramètres et avertissements propres."""
from django.conf import settings
from django.urls import reverse

from .avertissements import Avertissement

CHAMPS_EDITABLES_PARAMETRES = (
    "civilite", "nom", "prenom", "adresse_ligne1", "adresse_ligne2", "code_postal", "ville",
    "telephone", "email", "numero_adeli", "numero_rpps", "numero_assurance_maladie",
    "iban", "bic", "ordre_cheques", "pied_de_page_factures", "mention_confidentialite",
    "signature_comptes_rendus", "verrouillage_minutes",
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


def mode_des_envois():
    if settings.CONNECTEURS_MODE_SIMULATION:
        return Avertissement("info", "Mode simulation : aucun envoi ne quitte le poste.")
    return None
