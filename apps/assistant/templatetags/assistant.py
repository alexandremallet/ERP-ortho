"""Balises de l'assistant.

    {% load assistant %}
    {% propositions objet %}                       bloc « L'assistant propose »
    {% propositions objet titre="Lecture de l'ordonnance" %}
    {% propositions objet competences="bilans.dictee." %}   filtre (codes, ou préfixes
                                                            terminés par un point)
    {% propositions objet actions="app/_actions_assistant.html" %}  gabarit de l'application
                                     inclus à côté de « Tout accepter » (`objet` dans son contexte)
    {% bouton_assistant objet "ordonnances.lecture" libelle="Lire l'ordonnance" %}
    {% pastille_assistant %}       lien « À vérifier » du menu, avec le nombre en attente
    {% resume_assistant %}         bloc compact de la page d'accueil
    {% demandes_recues %}          bloc « Demandes reçues » de l'accueil (boîte de réception)
    {% message_d_origine demande %}  lien vers le message reçu d'où vient une demande
    {% aides_a_la_demande as aides %}  vrai si les aides « à la demande » sont proposées

Aides « à la demande » (décision D74 : « l'assistant ne dois pas etre appelé par le user,
il est masqué ») : toute entrée où l'utilisateur APPELLE l'assistant (coller un texte,
photo de l'agenda, reformuler, « Demander à l'assistant ») s'affiche seulement si
`aides` est vrai (réglage de l'écran Assistant, éteint par défaut ; faux aussi quand
l'assistant est éteint). Ce que l'assistant fait seul (lecture à l'import, boîte mail,
propositions déjà déposées, « À vérifier ») ne dépend pas de ce réglage. Exemple :

    {% load assistant %}{% aides_a_la_demande as aides %}
    {% if aides %}<form …>Coller un e-mail…</form>{% endif %}

`bouton_assistant` applique déjà cette règle (il n'affiche plus que l'état d'une demande
en cours quand les aides sont masquées).

`propositions` et `bouton_assistant` ne rendent rien du tout quand l'assistant est éteint ;
`pastille_assistant` ne rend rien quand il est éteint ET que rien n'attend ;
`resume_assistant` ne rend rien quand rien n'attend.
Quand un résultat arrive ou qu'une proposition est acceptée, la réponse déclenche
l'événement `assistant-change` sur la page (en-tête `HX-Trigger-After-Swap`) : une zone
de la page hôte se recharge avec `hx-trigger="assistant-change from:body"`.
"""
from django import template

from .. import rendu

register = template.Library()


@register.simple_tag
def propositions(objet, titre=rendu.TITRE_DEFAUT, competences=None, actions=""):
    if objet is None or getattr(objet, "pk", None) is None:
        return ""
    return rendu.rendre_bloc(objet._meta.label_lower, objet.pk, titre, competences=competences,
                             actions=actions or "")


@register.simple_tag
def bouton_assistant(objet, code, libelle=rendu.LIBELLE_BOUTON, cle=""):
    if objet is None or getattr(objet, "pk", None) is None:
        return ""
    return rendu.rendre_bouton(objet._meta.label_lower, objet.pk, code, libelle, cle)


@register.simple_tag
def aides_a_la_demande():
    """``{% aides_a_la_demande as aides %}`` : les aides « à la demande » sont-elles
    proposées (décision D74) ? Faux par défaut, et toujours faux assistant éteint."""
    from .. import services

    return services.aides_a_la_demande()


@register.simple_tag(takes_context=True)
def pastille_assistant(context):
    request = context.get("request")
    return rendu.rendre_pastille(getattr(request, "path", "") or "")


@register.simple_tag
def resume_assistant():
    return rendu.rendre_resume()


@register.simple_tag(takes_context=True)
def demandes_recues(context):
    """Bloc « Demandes reçues » de l'accueil (boîte de réception, D74 et D75) ; rien s'il
    n'y a rien. Fonctionne assistant éteint : un message relevé attend alors sa lecture."""
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils.safestring import mark_safe

    from .. import boite

    lignes = [boite.ligne_accueil(m) for m in boite.messages_utiles()]
    a_trier = boite.nombre_a_trier()
    if not lignes and not a_trier:
        return ""
    # Décision D110 : les messages à trier un par un (une dizaine), puis « Voir les N autres ».
    a_trier_liste = boite.messages_a_trier() if a_trier else []
    request = context.get("request")
    return mark_safe(render_to_string("assistant/_demandes_recues.html", {
        "lignes": lignes, "a_trier": a_trier, "a_trier_liste": a_trier_liste,
        "a_trier_autres": max(0, a_trier - len(a_trier_liste)),
        "url_boite": reverse("assistant:boite"),
        "url_a_trier": reverse("assistant:boite") + "?a_trier=1",
        "request_path": getattr(request, "path", "") or "/",
    }))


@register.simple_tag
def message_d_origine(demande):
    """Lien « Message d'origine » d'une demande de bilan créée par la boîte de réception ;
    rien sinon. À poser sur la fiche d'une demande : ``{% message_d_origine demande %}``."""
    from django.urls import reverse
    from django.utils.html import format_html

    from .. import boite

    if demande is None or getattr(demande, "pk", None) is None:
        return ""
    message = boite.message_d_origine(demande)
    if message is None:
        return ""
    libelle = "Écouter / lire le message vocal d'origine" if message.est_vocal \
        else "Lire l'e-mail d'origine"
    return format_html('<a class="bouton" href="{}">{}</a> <span class="aide">Demande reçue '
                       "par l'assistant.</span>",
                       reverse("assistant:message", args=[message.pk]), libelle)
