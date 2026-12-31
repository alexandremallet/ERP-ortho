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

from . import plage, services
from .models import (
    DemandeIA,
    ParametresIA,
    Proposition,
    StatutDemande,
    StatutProposition,
    objet_depuis,
)

SEL_OBJET = "assistant.objet"
SEL_BOUTON = "assistant.bouton"
TITRE_DEFAUT = "L'assistant propose"
LIBELLE_BOUTON = "Demander à l'assistant"
EVENEMENT = "assistant-change"  # en-tête HX-Trigger des réponses (voir docs/ARCHITECTURE.md)
EVENEMENT_REGLAGES = "assistant-reglages"
# L'assistant est lent (une lecture d'image : 1 à 5 minutes) : on le dit, sans alarmer.
PATIENCE = "Cela peut prendre quelques minutes ; vous pouvez continuer à travailler."


# --- Jetons -----------------------------------------------------------------------------


def jeton_objet(objet_type: str, objet_id, titre: str = TITRE_DEFAUT, *,
                competences=None, groupe: bool = False, actions: str = "") -> str:
    """Jeton signé d'un bloc. `competences` : filtre (codes ou préfixes) gardé d'un geste à
    l'autre ; `actions` : gabarit d'actions de l'application ; `groupe` : bloc de l'écran
    « À vérifier » (titre recalculé à chaque rendu, jamais transporté)."""
    donnees = {"t": objet_type, "i": objet_id, "ti": titre[:200]}
    codes = services.normaliser_competences(competences)
    if codes is not None:
        donnees["c"] = list(codes)
    if actions:
        donnees["a"] = str(actions)[:200]
    if groupe:
        donnees["g"] = 1
        donnees["ti"] = ""
    return signing.dumps(donnees, salt=SEL_OBJET)


def lire_jeton_objet(jeton: str) -> dict:
    """{"t", "i", "ti"} (+ "c" : filtre des compétences, "g" : bloc de l'écran « À
    vérifier ») ; lève signing.BadSignature."""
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
        attente = services.attente_payant()
        if attente:  # modèle payant sans clé (D132) : la demande attend, rien ne part
            return f"« {libelle} » : en attente. {attente}"
        reprise = "" if demande.essai_force else plage.texte_reprise()
        if reprise:  # hors des heures de travail (D76) : on attend, sans alerte
            return f"« {libelle} » : en attente. {reprise}."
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


def acceptable_groupe(proposition: Proposition) -> bool:
    """La proposition entre dans « Tout accepter » : ni information, ni fiche à relire, ni
    valeur à choisir (voir services.tout_accepter)."""
    return not (proposition.information or proposition.a_relire or proposition.choix)


def id_bloc(objet_type: str, objet_id, competences=None) -> str:
    """Identifiant HTML du bloc d'un objet ; un bloc filtré par compétence a le sien (deux
    blocs filtrés différemment peuvent cohabiter sur une page)."""
    base = f"{objet_type}-{objet_id}"
    codes = services.normaliser_competences(competences)
    if codes is not None:
        base += "-" + "-".join(codes)
    return "assistant-" + re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")


def _rendre_actions(gabarit: str, objet_type: str, objet_id, *, jeton: str, bloc: str,
                    propositions) -> str:
    """Gabarit d'actions de l'application, inclus à côté de « Tout accepter », avec
    `objet` (l'objet métier), `jeton`, `id_bloc` et `propositions` dans son contexte. Le
    chemin vient du gabarit de l'application (jamais de la requête : il voyage dans le
    jeton signé)."""
    if not gabarit:
        return ""
    objet = objet_depuis(objet_type, objet_id)
    if objet is None:
        return ""
    return mark_safe(render_to_string(gabarit, {"objet": objet, "jeton": jeton,
                                                 "id_bloc": bloc,
                                                 "propositions": propositions}))


def rendre_bloc(objet_type: str, objet_id, titre: str = TITRE_DEFAUT, *,
                erreurs: dict | None = None, message: str = "", competences=None,
                actions: str = "") -> str:
    """Bloc des propositions d'un objet. Chaîne vide si l'assistant est éteint.
    `competences` : seulement les propositions et demandes de ces compétences (codes, ou
    préfixes terminés par un point). `actions` : chemin d'un gabarit de l'application
    inclus à côté de « Tout accepter » (avec `objet` dans son contexte)."""
    if not services.actif():
        return ""
    filtre = {"objet_type": objet_type, "objet_id": objet_id}
    filtre_p = services.filtre_competences(competences, "demande__competence")
    filtre_d = services.filtre_competences(competences, "competence")
    propositions = list(Proposition.objects.filter(statut=StatutProposition.PROPOSEE, **filtre)
                        .filter(filtre_p).select_related("demande").order_by("id"))
    ouverte = (DemandeIA.objects.filter(statut__in=[StatutDemande.EN_ATTENTE,
                                                    StatutDemande.EN_COURS], **filtre)
               .filter(filtre_d).order_by("-cree_le", "-id").first())
    derniere = (DemandeIA.objects.filter(**filtre).filter(filtre_d)
                .exclude(statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id").first())
    echec = derniere if derniere is not None and derniere.statut == StatutDemande.ECHEC else None
    erreurs = erreurs or {}
    for proposition in propositions:
        proposition.erreurs = erreurs.get(proposition.pk, [])
    jeton = jeton_objet(objet_type, objet_id, titre, competences=competences, actions=actions)
    bloc = id_bloc(objet_type, objet_id, competences)
    contexte = {
        "id_bloc": bloc,
        "titre": titre,
        "jeton": jeton,
        "propositions": propositions,
        "acceptables": sum(1 for p in propositions if acceptable_groupe(p)),
        "actions_html": _rendre_actions(actions, objet_type, objet_id, jeton=jeton, bloc=bloc,
                                        propositions=propositions) if propositions else "",
        "ouverte": ouverte,
        "phrase_ouverte": phrase_etat(ouverte) if ouverte else "",
        "echec": echec,
        "phrase_echec": phrase_etat(echec) if echec else "",
        "message": message,
        "url_etat": reverse("assistant:etat"),
    }
    return mark_safe(render_to_string("assistant/_propositions.html", contexte))


# --- Écran « À vérifier » ------------------------------------------------------------------------


def id_groupe(objet_type: str, objet_id) -> str:
    return "a-verifier-" + re.sub(r"[^a-z0-9]+", "-", f"{objet_type}-{objet_id}".lower())


def rendre_groupe(objet_type: str, objet_id, *, groupe=None, erreurs: dict | None = None,
                  message: str = "", verifier_actif: bool = True) -> str:
    """Un objet de l'écran « À vérifier » : titre, nombre, « Ouvrir », et — pour les
    compétences de présentation standard — les propositions avec « Accepter »,
    « Ignorer », « Tout accepter ». Les gestes répondent par ce même groupe (jeton
    « groupe ») ; vide, il est rendu masqué. Chaîne vide si l'assistant est éteint."""
    from . import a_verifier

    if verifier_actif and not services.actif():
        return ""
    if groupe is None:
        groupe = a_verifier.groupe(objet_type, objet_id)
    standard = [] if groupe.introuvable else groupe.standard
    erreurs = erreurs or {}
    for proposition in standard:
        proposition.erreurs = erreurs.get(proposition.pk, [])
    return mark_safe(render_to_string("assistant/_groupe.html", {
        "g": groupe,
        "id_bloc": id_groupe(objet_type, objet_id),
        "jeton": jeton_objet(objet_type, objet_id, groupe=True),
        "propositions": standard,
        "acceptables": sum(1 for p in standard if acceptable_groupe(p)),
        "relectures": [] if groupe.introuvable else groupe.relectures,
        "suite_relecture": reverse("assistant:a_verifier"),
        "autres": groupe.autres,
        "vide": groupe.nombre == 0,
        "message": message,
    }))


def rendre_pastille(chemin: str = "") -> str:
    """Lien « À vérifier » du menu, avec le nombre d'objets à vérifier. Rien si
    l'assistant est éteint et que rien n'attend. Deux requêtes : réglages et compte."""
    from . import a_verifier

    nombre = a_verifier.nombre_groupes()
    if not nombre and not services.actif():
        return ""
    url = reverse("assistant:a_verifier")
    return mark_safe(render_to_string("assistant/_pastille.html", {
        "nombre": nombre, "url": url, "url_compte": reverse("assistant:compte"),
        "actuel": bool(chemin) and chemin.startswith(url),
    }))


def rendre_resume(nombre_titres: int = 3) -> str:
    """Bloc compact de la page d'accueil. Rien si rien à vérifier, sauf quand l'assistant
    allumé attend la clé du modèle payant (décision D132) : une phrase dit alors quoi faire."""
    from . import a_verifier

    courant = services.etat()
    attente = courant.attente if courant.actif else ""
    groupes, total = a_verifier.groupes(nombre_titres, avec_propositions=False)
    if not total and not attente:
        return ""
    return mark_safe(render_to_string("assistant/_resume.html", {
        "groupes": groupes, "total": total, "reste": total - len(groupes),
        "actif": courant.actif, "attente": attente,
        "url": reverse("assistant:a_verifier"),
        "url_cle": reverse("assistant:ecran") + "#assistant-cle",
    }))


# --- Bouton « Demander à l'assistant » ------------------------------------------------------


def id_bouton(objet_type: str, objet_id, code: str) -> str:
    return "assistant-bouton-" + re.sub(r"[^a-z0-9]+", "-",
                                        f"{objet_type}-{objet_id}-{code}".lower())


def rendre_bouton(objet_type: str, objet_id, code: str, libelle: str = LIBELLE_BOUTON,
                  cle: str = "", *, demande: DemandeIA | None = None, message: str = "") -> str:
    """Bouton qui met une demande en file, ou l'état de la demande à sa place.

    Décision D74 : c'est une aide « à la demande ». Réglage `aides_a_la_demande` éteint :
    le bouton n'est pas proposé ; seul l'état d'une demande en cours (lancée seule par le
    logiciel, une lecture à l'import par exemple) s'affiche encore à sa place."""
    if not services.actif():
        return ""
    aides = services.aides_a_la_demande()
    cle = cle or f"{code}:{objet_type}:{objet_id}"
    if demande is None:
        demande = (DemandeIA.objects.filter(statut__in=[StatutDemande.EN_ATTENTE,
                                                        StatutDemande.EN_COURS],
                                            competence=code, objet_type=objet_type,
                                            objet_id=objet_id)
                   .order_by("-cree_le", "-id").first())
    if not aides and demande is None:
        return ""
    contexte = {
        "aides": aides,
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
                   "raisonnement", "essais_max", "conservation_jours", "releve_active",
                   "releve_intervalle_minutes", "heure_debut", "heure_fin", "heure_debut_2",
                   "heure_fin_2", "a_toute_heure", "aides_a_la_demande")
# Seconde plage facultative (D121) : le choix vide se lit « aucune ».
CHAMPS_FACULTATIFS = {"heure_debut_2": "aucune", "heure_fin_2": "aucune"}
IMPORTANTS_REGLAGES = ("url", "modele")
AIDES_REGLAGES = {
    "url": "Exemple : http://192.168.1.134:1234 — l'adresse de l'ordinateur de la maison où "
           "tourne l'assistant. Seules les adresses de votre réseau sont acceptées.",
    "modele": "Le plus simple : bouton « Tester la connexion », puis choisir dans la liste.",
    "conservation_jours": "Au bout de 30 jours, ce que l'assistant a lu est rangé dans les "
                          "archives du journal ; rien n'est effacé. Vos décisions (accepté, "
                          "corrigé, ignoré) restent dans le logiciel. Au moins 1 jour.",
    "releve_active": "Le logiciel regarde la boîte mail du cabinet sans rien effacer ni marquer "
                     "comme lu, et dépose sur l'accueil les demandes de bilan reçues. Tant "
                     "qu'aucune boîte réelle n'est branchée, il lit la boîte d'essai.",
    "releve_intervalle_minutes": "120 minutes = toutes les 2 heures (15 au moins), tant que le "
                                 "logiciel est ouvert.",
    # Heures (D121) : une phrase commune sous les deux lignes suffit.
    "heure_debut": "", "heure_fin": "", "heure_debut_2": "", "heure_fin_2": "",
}


def rendre_reglage(parametres: ParametresIA, champ: str, *, form=None, etat: str = "",
                   erreurs=(), persistant: ParametresIA | None = None) -> str:
    """Un réglage éditable en ligne, avec l'habillage de l'édition en ligne du socle,
    enregistré par la vue `assistant:parametre`."""
    form = form or edition.formulaire(parametres, champ)
    if champ in CHAMPS_FACULTATIFS:
        champ_form = form.fields[champ]
        champ_form.choices = [("", CHAMPS_FACULTATIFS[champ])] + [
            c for c in champ_form.choices if c[0] not in ("", None)]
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
