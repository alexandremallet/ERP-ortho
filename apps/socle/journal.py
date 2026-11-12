"""Journal d'audit (brief §7 « Données », §10).

Usage : `tracer("emission_facture", facture, utilisateur=request.user, numero="2026-0012")`.

Règle : `detail` ne reçoit jamais une valeur saisie, un nom de patient, un contenu de
document ni une donnée clinique ; seulement des codes, des identifiants, des noms de
champ, des montants ou des numéros de pièce.
"""
import json
import logging

from django.core.serializers.json import DjangoJSONEncoder

from .models import Journal

logger = logging.getLogger("ortho.journal")


def _utilisateur_reel(utilisateur):
    if utilisateur is None or not getattr(utilisateur, "is_authenticated", False):
        return None
    return utilisateur


def tracer(action: str, objet=None, *, utilisateur=None, **detail) -> Journal:
    """Ajoute une entrée au journal d'audit et la renvoie."""
    if not action or len(action) > 50:
        raise ValueError("Le code d'action doit faire 1 à 50 caractères.")
    # Refuse tôt ce qui ne se sérialise pas, plutôt qu'à l'écriture en base.
    json.dumps(detail, cls=DjangoJSONEncoder)
    objet_type, objet_id = "", None
    if objet is not None:
        objet_type = objet._meta.label_lower
        objet_id = objet.pk
    entree = Journal.objects.create(
        utilisateur=_utilisateur_reel(utilisateur),
        action=action,
        objet_type=objet_type,
        objet_id=objet_id,
        detail=detail,
    )
    # Journal technique : identifiants numériques seulement (brief §10).
    logger.info("audit id=%s action=%s objet=%s#%s", entree.pk, action, objet_type or "-",
                objet_id if objet_id is not None else "-")
    return entree
