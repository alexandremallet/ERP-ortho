"""Logo des factures d'établissement (décision D156) : image déposée dans les paramètres de
facturation, rangée avec les données du poste comme la signature (D86), jamais dans le
logiciel. Le remplacer ou le retirer ne supprime aucun fichier."""
import base64
import logging

from django.db import transaction

from apps.documents import stockage
from apps.documents.models import TypeDocument
from apps.socle.journal import tracer

from .models import ParametresFacturation

logger = logging.getLogger("ortho.facturation")


def deposer(contenu: bytes, utilisateur):
    from apps.bilans.signature import lire_image

    extension = lire_image(contenu)[1]  # ImageInvalide si ce n'est ni PNG ni JPEG
    document = stockage.ranger(contenu, type=TypeDocument.AUTRE, nom="logo-factures" + extension)
    with transaction.atomic():
        parametres = ParametresFacturation.charger()
        parametres.logo = document
        parametres.save(update_fields=["logo"])
        tracer("logo_depose", parametres, utilisateur=utilisateur, document=document.pk)
    return document


def retirer(utilisateur) -> None:
    parametres = ParametresFacturation.charger()
    if parametres.logo_id is None:
        return
    ancien, parametres.logo = parametres.logo_id, None
    parametres.save(update_fields=["logo"])
    tracer("logo_retire", parametres, utilisateur=utilisateur, document=ancien)


def en_donnees(parametres: ParametresFacturation) -> str:
    """``data:`` du logo, ou chaîne vide (aucun logo, fichier disparu ou modifié)."""
    from apps.bilans.signature import ImageInvalide, lire_image

    if parametres.logo_id is None:
        return ""
    try:
        contenu = stockage.ouvrir(parametres.logo).read_bytes()
        mime = lire_image(contenu)[0]
    except (stockage.DocumentAltere, OSError, ImageInvalide):
        logger.warning("facturation logo illisible document=%s", parametres.logo_id)
        return ""
    return f"data:{mime};base64,{base64.b64encode(contenu).decode('ascii')}"
