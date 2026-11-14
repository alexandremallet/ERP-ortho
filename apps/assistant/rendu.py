"""Fragments HTML de l'assistant : bloc « L'assistant propose », bouton, état d'une demande,
réglages éditables en ligne.

Les objets métier sont désignés dans les pages par un jeton signé (type, identifiant,
options d'affichage) : une requête modifiée à la main ne peut pas viser un autre objet.
"""
from __future__ import annotations

import re

from django.core import signing
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe

from apps.socle import edition, horloge

from . import services
from .models import DemandeIA, ParametresIA, Proposition, StatutDemande, StatutProposition

SEL_OBJET = "assistant.objet"
SEL_BOUTON = "assistant.bouton"
TITRE_DEFAUT = "L'assistant propose"
LIBELLE_BOUTON = "Demander à l'assistant"
EVENEMENT = "assistant-change"  # en-tête HX-Trigger des réponses (voir docs/ARCHITECTURE.md)
EVENEMENT_REGLAGES = "assistant-reglages"
# L'assistant est lent (une lecture d'image : 1 à 5 minutes) : on le dit, sans alarmer.
PATIENCE = "Cela peut prendre quelques minutes ; vous pouvez continuer à travailler."


# --- Jetons -----------------------------------------------------------------------------


def jeton_objet(objet_type: str, objet_id, titre: str = TITRE_DEFAUT) -> str:
    return signing.dumps({"t": objet_type, "i": objet_id, "ti": titre[:200]}, salt=SEL_OBJET)


def lire_jeton_objet(jeton: str) -> dict:
    """{"t", "i", "ti"} ; lève signing.BadSignature."""
    donnees = signing.loads(jeton or "", salt=SEL_OBJET)
    if not isinstance(donnees, dict) or "t" not in donnees or "i" not in donnees:
        raise signing.BadSignature("jeton incomplet")
    return donnees


def jeton_bouton(objet_type: str, objet_id, code: str, libelle: str, cle: str) -> str:
    return signing.dumps({"t": objet_type, "i": objet_id, "c": code, "l": libelle[:100],
                          "k": cle[:200]}, salt=SEL_BOUTON)


def lire_jeton_bouton(jeton: str) -> dict:
    donnees = signing.loads(jeton or "", salt=SEL_BOUTON)
    if not isinstance(donnees, dict) or not {"t", "i", "c", "l", "k"} <= set(donnees):
        raise signing.BadSignature("jeton incomplet")
    return donnees


# --- Textes ------------------------------------------------------------------------------


def depuis(instant) -> str:
    """« 12 s », « 3 min », « 2 h »."""
    if instant is None:
        return ""
    secondes = max(0, int((horloge.maintenant() - instant).total_seconds()))
    if secondes < 60:
        return f"{secondes} s"
    if secondes < 3600:
        return f"{secondes // 60} min"
    return f"{secondes // 3600} h"


def duree(ms) -> str:
    if ms is None:
        return ""
    secondes = ms / 1000
    if secondes < 60:
        return f"{secondes:.1f} s".replace(".", ",")
    return f"{int(secondes // 60)} min {int(secondes % 60)} s"


def phrase_etat(demande: DemandeIA) -> str:
    """Ligne d'état d'une demande, en mots simples (jamais son contenu)."""
    libelle = demande.libelle_competence
    if demande.statut == StatutDemande.EN_COURS:
        return (f"« {libelle} » : l'assistant travaille… depuis {depuis(demande.debut_le)}. "
                f"{PATIENCE}")
    if demande.statut == StatutDemande.EN_ATTENTE:
        if demande.message_erreur and demande.prochain_essai_le \
                and demande.prochain_essai_le > horloge.maintenant():
            return f"« {libelle} » : {demande.message_erreur}"
        return f"« {libelle} » : en file depuis {depuis(demande.cree_le)}. {PATIENCE}"
    if demande.statut == StatutDemande.TERMINEE:
        return f"« {libelle} » : terminé en {duree(demande.duree_ms)}"
    if demande.statut == StatutDemande.ECHEC:
        return f"« {libelle} » : {demande.message_erreur or 'échec'}"
    return f"« {libelle} » : annulé"


# --- Bloc « L'assistant propose » -----------------------------------------------------------


def id_bloc(objet_type: str, objet_id) -> str:
    return "assistant-" + re.sub(r"[^a-z0-9]+", "-", f"{objet_type}-{objet_id}".lower())


def rendre_bloc(objet_type: str, objet_id, titre: str = TITRE_DEFAUT, *,
                erreurs: dict | None = None, message: str = "") -> str:
    """Bloc des propositions d'un objet. Chaîne vide si l'assistant est éteint."""
    if not services.actif():
        return ""
    filtre = {"objet_type": objet_type, "objet_id": objet_id}
    propositions = list(Proposition.objects.filter(statut=StatutProposition.PROPOSEE, **filtre)
                        .select_related("demande").order_by("id"))
    ouverte = (DemandeIA.objects.filter(statut__in=[StatutDemande.EN_ATTENTE,
                                                    StatutDemande.EN_COURS], **filtre)
               .order_by("-cree_le", "-id").first())
    derniere = (DemandeIA.objects.filter(**filtre).exclude(statut=StatutDemande.ANNULEE)
                .order_by("-cree_le", "-id").first())
    echec = derniere if derniere is not None and derniere.statut == StatutDemande.ECHEC else None
    erreurs = erreurs or {}
    for proposition in propositions:
        proposition.erreurs = erreurs.get(proposition.pk, [])
    jeton = jeton_objet(objet_type, objet_id, titre)
    contexte = {
        "id_bloc": id_bloc(objet_type, objet_id),
        "titre": titre,
        "jeton": jeton,
        "propositions": propositions,
        "ouverte": ouverte,
        "phrase_ouverte": phrase_etat(ouverte) if ouverte else "",
        "echec": echec,
        "phrase_echec": phrase_etat(echec) if echec else "",
        "message": message,
        "url_etat": reverse("assistant:etat"),
    }
    return mark_safe(render_to_string("assistant/_propositions.html", contexte))


# --- Bouton « Demander à l'assistant » ------------------------------------------------------


def id_bouton(objet_type: str, objet_id, code: str) -> str:
    return "assistant-bouton-" + re.sub(r"[^a-z0-9]+", "-",
                                        f"{objet_type}-{objet_id}-{code}".lower())


def rendre_bouton(objet_type: str, objet_id, code: str, libelle: str = LIBELLE_BOUTON,
                  cle: str = "", *, demande: DemandeIA | None = None, message: str = "") -> str:
    """Bouton qui met une demande en file, ou l'état de la demande à sa place."""
    if not services.actif():
        return ""
    cle = cle or f"{code}:{objet_type}:{objet_id}"
    if demande is None:
        demande = (DemandeIA.objects.filter(statut__in=[StatutDemande.EN_ATTENTE,
                                                        StatutDemande.EN_COURS],
                                            competence=code, objet_type=objet_type,
                                            objet_id=objet_id)
                   .order_by("-cree_le", "-id").first())
    contexte = {
        "id_bouton": id_bouton(objet_type, objet_id, code),
        "jeton": jeton_bouton(objet_type, objet_id, code, libelle, cle),
        "libelle": libelle,
        "demande": demande,
        "phrase": phrase_etat(demande) if demande else "",
        "message": message,
    }
    return mark_safe(render_to_string("assistant/_bouton.html", contexte))


# --- État d'une demande (écran Assistant, essai de connexion) ---------------------------------


def rendre_demande(demande: DemandeIA) -> str:
    texte = ""
    if demande.statut == StatutDemande.TERMINEE and isinstance(demande.resultat, dict) \
            and demande.competence == "assistant.essai":
        texte = str(demande.resultat.get("texte", ""))[:100]
    return mark_safe(render_to_string("assistant/_demande.html", {
        "demande": demande, "phrase": phrase_etat(demande), "texte_essai": texte,
    }))


# --- Réglages éditables en ligne ---------------------------------------------------------------

CHAMPS_REGLAGES = ("active", "url", "modele", "modele_images", "delai_secondes",
                   "raisonnement", "essais_max")
IMPORTANTS_REGLAGES = ("url", "modele")
AIDES_REGLAGES = {
    "url": "Exemple : http://192.168.1.134:1234 — l'adresse de l'ordinateur de la maison où "
           "tourne l'assistant. Seules les adresses de votre réseau sont acceptées.",
    "modele": "Le plus simple : bouton « Tester la connexion », puis choisir dans la liste.",
}


def rendre_reglage(parametres: ParametresIA, champ: str, *, form=None, etat: str = "",
                   erreurs=(), persistant: ParametresIA | None = None) -> str:
    """Un réglage éditable en ligne, avec l'habillage de l'édition en ligne du socle,
    enregistré par la vue `assistant:parametre`."""
    form = form or edition.formulaire(parametres, champ)
    lie = form[champ]
    id_bloc_champ = f"champ-assistant-parametresia-{parametres.pk}-{champ}"
    erreurs = list(erreurs) + list(lie.errors)
    attrs = {
        "hx-post": reverse("assistant:parametre", kwargs={"champ": champ}),
        "hx-trigger": "change",
        "hx-target": f"#{id_bloc_champ}",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{id_bloc_champ}-etat",
    }
    if erreurs:
        attrs["aria-invalid"] = "true"
    reference = persistant or parametres
    important = champ in IMPORTANTS_REGLAGES
    champ_modele = ParametresIA._meta.get_field(champ)
    from django import forms

    return mark_safe(render_to_string("socle/_champ.html", {
        "id_bloc": id_bloc_champ,
        "id_controle": lie.id_for_label,
        "libelle": lie.label or champ,
        "aide": AIDES_REGLAGES.get(champ, champ_modele.help_text or ""),
        "controle": lie.as_widget(attrs=attrs),
        "est_case": isinstance(lie.field.widget, forms.CheckboxInput),
        "important": important,
        "vide_important": important and edition.est_vide(champ_modele.value_from_object(reference)),
        "etat": etat,
        "erreurs": erreurs,
    }))
