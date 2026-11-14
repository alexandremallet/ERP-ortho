"""Balises des écrans des relances : `{% load relances_ecrans %}`.

- `{{ code|libelle_canal }}` : « E-mail », « Courrier simple », « Tâche d'appel »… ;
- `{{ code|libelle_role }}` : rôle d'un contact auprès du patient ;
- `{{ code|libelle_etape }}` : « Relance 1 »… « Mise en demeure », « Rappel » ;
- `{{ motif|libelle_decision }}` : motif d'une décision due, en clair ;
- `{{ motif|libelle_signalement }}` : pourquoi un envoi n'a pas pu être préparé ;
- `{% badge_relance relance %}` ;
- `{% bloc_relances facture %}` : état des relances d'une facture, sur sa fiche, avec
  « Arrêter les relances de cette facture » ou « Reprendre les relances ».
"""
from django import template
from django.utils.html import format_html

from apps.documents.models import CanalEnvoi
from apps.referentiels.models import RoleContact
from regles.relances import code_etape

from ..models import StatutRelance
from ..services import LIBELLES_ETAPES

register = template.Library()

LIBELLES_CANAUX = {
    **{c.value: c.label for c in CanalEnvoi},
    "tache_appel": "Tâche d'appel",
    "tache_decision": "Tâche de décision",
}
LIBELLES_DECISIONS = {
    "suspendue_contestation": "Relances en pause : le payeur conteste la facture",
    "suspendue_deces": ("Relances en pause : décès enregistré. Renseignez le notaire chargé "
                        "de la succession, les relances reprendront vers lui"),
    # Motifs d'avant les décisions D42 et D43, gardés pour les tâches déjà ouvertes.
    "abandon_a_proposer": "Ancienne tâche : décider d'arrêter ou non les relances",
    "fin_procedure": "Fin de la procédure amiable : arrêter les relances ou agir en justice",
    "historique_incoherent": ("Le calendrier des relances a changé depuis les premières "
                              "relances de cette facture : à regarder de près"),
    "decision_a_prendre": "Décider de la suite : arrêter les relances ou agir en justice",
    "contestation": "Contestation à traiter",
}
LIBELLES_SIGNALEMENTS = {
    "coordonnee_manquante": "coordonnée manquante",
    "aucun_canal": "aucun canal retenu",
    "sms_inactif": "SMS désactivés dans les paramètres",
    "telephone_manquant": "aucun numéro de téléphone connu",
    "payant_petite_somme": "moyen payant écarté : petite somme, relances gratuites seulement",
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
        return LIBELLES_ETAPES[code_etape(code)]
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


@register.inclusion_tag("relances/_bloc_facture.html")
def bloc_relances(facture):
    """État des relances d'une facture émise : relances faites, prochaine relance prévue,
    ou pourquoi il n'y en a pas ; boutons « Arrêter » / « Reprendre » (D43)."""
    from apps.facturation.models import StatutFacture
    from apps.paiements.soldes import solde_facture
    from regles.relances import Decision, HistoriqueIncoherent

    from .. import services
    from ..models import DecisionFinale, Relance, SuiviRecouvrement

    if not facture.numero or facture.statut not in (StatutFacture.ENVOYEE,
                                                     StatutFacture.PAYEE,
                                                     StatutFacture.EMISE):
        return {"afficher": False}
    relances = list(Relance.objects.filter(facture_id=facture.pk)
                    .exclude(statut=StatutRelance.ANNULEE).order_by("date_due", "pk"))
    suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()
    decision = suivi.decision_finale if suivi else ""
    solde = solde_facture(facture)
    prochaine, raison = None, ""
    if facture.statut == StatutFacture.EMISE:
        raison = "Les relances commenceront quand la facture sera envoyée."
    elif decision == DecisionFinale.ABANDON:
        raison = "Relances arrêtées."
    elif decision == DecisionFinale.ACTION_EN_JUSTICE:
        raison = "Action en justice décidée : plus de relance."
    elif facture.statut == StatutFacture.PAYEE or solde <= 0:
        raison = "Facture payée : plus de relance."
    else:
        try:
            resultat = services.prochaine_action(facture)
        except HistoriqueIncoherent:
            resultat = None
            raison = "Le calendrier des relances a changé : à regarder dans la revue."
        if resultat is not None:
            if resultat.decision is Decision.SUSPENDUE_CONTESTATION:
                raison = "Relances en pause : le payeur conteste la facture."
            elif resultat.decision is Decision.SUSPENDUE_DECES:
                raison = ("Relances en pause : décès enregistré. Renseignez le notaire chargé "
                          "de la succession sur la fiche du patient.")
            elif resultat.decision is Decision.DECLARATION_DUE or (
                    resultat.vers_succession and resultat.etape is None
                    and resultat.decision is Decision.RIEN):
                raison = ("Décès enregistré : la déclaration de créance à la succession est à "
                          "envoyer au notaire (revue hebdomadaire, étape 4). Les relances "
                          "suivront ensuite.")
            elif resultat.etape is not None and resultat.date_due is not None:
                prochaine = {"libelle": LIBELLES_ETAPES[resultat.etape.code],
                             "date": resultat.date_due,
                             "notaire": resultat.vers_succession}
    return {
        "afficher": True,
        "facture": facture,
        "relances": relances,
        "solde": solde,
        "prochaine": prochaine,
        "raison": raison,
        "suivi": suivi,
        "peut_arreter": (facture.statut == StatutFacture.ENVOYEE and solde > 0
                         and not decision),
        "peut_reprendre": (facture.statut == StatutFacture.ENVOYEE
                           and decision == DecisionFinale.ABANDON),
    }
