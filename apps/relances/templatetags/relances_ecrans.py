"""Balises des écrans des relances : `{% load relances_ecrans %}`.

- `{{ code|libelle_canal }}` : « E-mail », « Courrier simple », « Tâche d'appel »… ;
- `{{ code|libelle_role }}` : rôle d'un contact auprès du patient ;
- `{{ code|libelle_etape }}` : « Relance 1 »… « Mise en demeure » ;
- `{{ motif|libelle_decision }}` : motif d'une décision due, en clair ;
- `{{ motif|libelle_signalement }}` : pourquoi un envoi n'a pas pu être préparé ;
- `{% badge_relance relance %}`.
"""
from django import template
from django.utils.html import format_html

from apps.documents.models import CanalEnvoi
from apps.referentiels.models import RoleContact
from regles.relances import CodeEtape

from ..models import StatutRelance
from ..services import LIBELLES_ETAPES

register = template.Library()

LIBELLES_CANAUX = {
    **{c.value: c.label for c in CanalEnvoi},
    "tache_appel": "Tâche d'appel",
    "tache_decision": "Tâche de décision",
}
LIBELLES_DECISIONS = {
    "suspendue_contestation": "Relances suspendues : facture contestée",
    "suspendue_deces": "Relances suspendues : décès enregistré",
    "abandon_a_proposer": "Solde sous le seuil de mise en demeure : abandon à décider",
    "fin_procedure": "Fin de la procédure amiable : abandon ou action en justice",
    "historique_incoherent": "Historique de relance incohérent (calendrier modifié) : à examiner",
    "decision_a_prendre": "Décision de fin de procédure à prendre",
    "contestation": "Contestation à traiter",
}
LIBELLES_SIGNALEMENTS = {
    "coordonnee_manquante": "coordonnée manquante",
    "aucun_canal": "aucun canal retenu",
    "sms_inactif": "SMS désactivés dans les paramètres",
    "telephone_manquant": "aucun numéro de téléphone connu",
}
CLASSES_RELANCE = {
    StatutRelance.PROPOSEE: "badge-attente",
    StatutRelance.A_CONFIRMER: "badge-attente",
    StatutRelance.ENVOYEE: "badge-ok",
    StatutRelance.ANNULEE: "badge-annulee",
}


@register.filter
def libelle_canal(code):
    return LIBELLES_CANAUX.get(str(code), str(code))


@register.filter
def libelle_role(code):
    if code == "etablissement":
        return "Établissement (coordonnées de facturation)"
    try:
        return RoleContact(code).label
    except ValueError:
        return str(code)


@register.filter
def libelle_etape(code):
    try:
        return LIBELLES_ETAPES[CodeEtape(code)]
    except (ValueError, KeyError):
        return str(code)


@register.filter
def libelle_decision(motif):
    return LIBELLES_DECISIONS.get(motif, motif)


@register.filter
def libelle_signalement(motif):
    return LIBELLES_SIGNALEMENTS.get(motif, motif)


@register.simple_tag
def badge_relance(relance):
    texte = relance.get_statut_display()
    if relance.statut == StatutRelance.A_CONFIRMER and relance.validee_le:
        texte = "Validée, en attente du réseau"
    return format_html('<span class="badge {}">{}</span>',
                       CLASSES_RELANCE.get(relance.statut, ""), texte)


@register.filter
def cle(dictionnaire, cle_):
    """`{{ dict|cle:x }}` : valeur d'un dictionnaire dans un gabarit."""
    if not hasattr(dictionnaire, "get"):
        return None
    return dictionnaire.get(cle_, dictionnaire.get(str(cle_)))


@register.filter
def libelle_statut_envoi(code):
    from apps.documents.models import StatutEnvoi

    try:
        return StatutEnvoi(code).label
    except ValueError:
        return str(code)
