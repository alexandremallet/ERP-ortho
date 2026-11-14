"""Balises des écrans des paiements et de la revue : `{% load paiements_ecrans %}`.

- `{{ montant|euros }}` : « 35,35 € » (format des factures) ;
- `{{ montant|montant_court }}` : « 1 234,56 », sans symbole, pour les tableaux serrés ;
- `{{ numero|tel }}` : numéro pour un lien `tel:` (chiffres et « + » seulement) ;
- `{% badge_ligne ligne %}` : statut d'une ligne du relevé ;
- `{{ type|libelle_proposition }}` : « Correspondance directe », « Virement CPAM groupé »…
- `{% assistant_ligne ligne %}` : ce que l'assistant propose pour une ligne du relevé
  (ou « Demander à l'assistant ») ; rien si l'assistant est éteint ;
- `{% zone_assistant_releve lignes %}` : UNE fois par page, la zone qui rafraîchit les
  propositions de ces lignes (événement « assistant-change », suivi des demandes).
"""
from decimal import Decimal, InvalidOperation

from django import template
from django.utils.html import format_html

from apps.facturation.messages import euros as euros_fr

from ..models import StatutLigne, StatutTropPercu

register = template.Library()

LIBELLES_PROPOSITION = {
    "directe": "Correspondance directe",
    "facture_entiere": "Facture entière",
    "cpam_groupee": "Virement CPAM groupé",
    "remise_cheques": "Remise de chèques",
}
CLASSES_LIGNE = {
    StatutLigne.A_RAPPROCHER: "badge-attention",
    StatutLigne.RAPPROCHEE: "badge-ok",
    StatutLigne.A_EXPLIQUER: "badge-alerte",
    StatutLigne.IGNOREE: "badge-annulee",
}
CLASSES_TROP_PERCU = {
    StatutTropPercu.A_TRAITER: "badge-alerte",
    StatutTropPercu.REMBOURSE: "badge-ok",
    StatutTropPercu.IMPUTE: "badge-ok",
}


@register.filter
def euros(valeur):
    if valeur is None or valeur == "":
        return "—"
    try:
        return euros_fr(Decimal(valeur))
    except (InvalidOperation, TypeError, ValueError):
        return "—"


@register.filter
def montant_court(valeur):
    """Montant sans symbole ; zéro rendu par un tiret discret."""
    try:
        montant = Decimal(valeur)
    except (InvalidOperation, TypeError, ValueError):
        return ""
    if montant == 0:
        return "–"
    return euros_fr(montant).replace(" €", "").replace("\xa0€", "").replace("€", "").strip()


@register.filter
def tel(numero):
    numero = str(numero or "")
    return "".join(c for c in numero if c.isdigit() or c == "+")


@register.filter
def libelle_proposition(type_):
    return LIBELLES_PROPOSITION.get(type_, type_)


@register.simple_tag
def badge_ligne(ligne):
    return format_html('<span class="badge {}">{}</span>', CLASSES_LIGNE.get(ligne.statut, ""),
                       ligne.get_statut_display())


@register.simple_tag
def badge_trop_percu(trop_percu):
    return format_html('<span class="badge {}">{}</span>',
                       CLASSES_TROP_PERCU.get(trop_percu.statut, ""),
                       trop_percu.get_statut_display())


@register.filter
def valeur_de(dictionnaire, cle):
    """`{{ valeurs|valeur_de:creance.pk }}` : valeur saisie (clé texte) ou vide."""
    if not hasattr(dictionnaire, "get"):
        return ""
    if cle in dictionnaire:
        return dictionnaire[cle]
    return dictionnaire.get(str(cle), "")


@register.filter
def montant_saisi(valeur):
    """Valeur d'un champ de montant pré-rempli : « 35,35 »."""
    try:
        return f"{Decimal(valeur):.2f}".replace(".", ",")
    except (InvalidOperation, TypeError, ValueError):
        return ""


def _page(context) -> str:
    request = context.get("request")
    return request.get_full_path() if request is not None else ""


@register.simple_tag(takes_context=True)
def assistant_ligne(context, ligne):
    from .. import ia

    if ligne is None or getattr(ligne, "pk", None) is None:
        return ""
    return ia.rendre_ligne(ligne, context.get("request"), suite=_page(context))


@register.simple_tag(takes_context=True)
def zone_assistant_releve(context, lignes):
    from .. import ia

    ids = [l.pk for l in (lignes or []) if getattr(l, "pk", None) is not None]
    return ia.rendre_zone(ids, context.get("request"))
