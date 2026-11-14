"""L'assistant aide à reformuler un modèle de message (compétence ``documents.reformuler``,
décision D60 : « de l'IA partout, pour que le travail de l'utilisateur soit uniquement de
la vérification »).

- Seulement à la demande (« Plus courtois », « Plus ferme », « Plus court », « Corriger
  les fautes ») : la demande part en file, l'écran n'attend pas.
- La proposition s'affiche sous le champ ; « Utiliser ce texte » la place dans le champ
  SANS enregistrer : l'utilisatrice relit, puis « Enregistrer ».
- Garde-fous vérifiés par le code (``motif_ecart``) : mêmes variables exactement, mêmes
  nombres, longueur raisonnable, aucun mot médical ajouté, aucune date demandée au
  médecin, texte accepté par la validation de l'application. Sinon la proposition est
  écartée avec un message simple.
- Journal : identifiants et codes seulement (socle de l'assistant), jamais le texte.
"""
from __future__ import annotations

import re
from collections import namedtuple

from django.urls import reverse

from apps.assistant.registre import Competence, ErreurDefinitive, ProjetProposition
from connecteurs.ia import RequeteIA

from . import modeles_messages as registre_messages

CODE = "documents.reformuler"

Style = namedtuple("Style", "libelle consigne")

STYLES = {
    "courtois": Style("Plus courtois",
                      "plus courtois : ton plus aimable et chaleureux, toujours professionnel"),
    "ferme": Style("Plus ferme",
                   "plus ferme : ton plus net et direct, toujours poli, sans menace ni "
                   "mot blessant"),
    "court": Style("Plus court",
                   "plus court : supprime les répétitions et les phrases inutiles, garde "
                   "toutes les informations"),
    "fautes": Style("Corriger les fautes",
                    "corrige seulement l'orthographe, la grammaire et la ponctuation, sans "
                    "rien reformuler"),
}

# Longueur permise de la proposition, en part de la longueur d'origine.
BORNES_LONGUEUR = (0.40, 1.60)
BORNES_LONGUEUR_COURT = (0.30, 1.00)

CONSIGNE = (
    "Tu réécris un modèle de message d'une orthophoniste. Garde exactement les variables "
    "entre accolades, comme {{reference}}, sans en ajouter, en retirer ni en renommer. "
    "Garde le sens, les montants, les nombres, les délais et les mentions obligatoires. "
    "N'ajoute aucune information médicale ni aucune date.{complement} "
    "Style demandé : {style}. "
    'Réponds en JSON : {{"texte": "le message réécrit"}}.'
)
COMPLEMENT_MEDECIN = (" Ne demande jamais au médecin une date particulière pour "
                      "l'ordonnance.")


def cle(code: str, champ: str, style: str) -> str:
    return f"{CODE}:{code}:{champ}:{style}"[:200]


def prefixe_cle(code: str, champ: str) -> str:
    return f"{CODE}:{code}:{champ}:"


def jetons_max(texte: str) -> int:
    """Plafond de jetons proportionné au texte : environ 3,5 caractères par jeton en
    français, proposition jusqu'à 1,6 fois l'origine, enveloppe JSON comprise."""
    return max(120, min(1600, int(len(texte or "") * 1.6 / 3.5) + 60))


def schema(texte: str) -> dict:
    return {
        "type": "object",
        "properties": {"texte": {"type": "string", "minLength": 1,
                                 "maxLength": max(400, int(len(texte or "") * 2))}},
        "required": ["texte"],
        "additionalProperties": False,
    }


# --- Garde-fous ------------------------------------------------------------------------------

_VARIABLE = re.compile(r"\{[^{}]*\}")
_NOMBRE = re.compile(r"\d+(?:[.,]\d+)*")


def nombres(texte: str) -> set[str]:
    """Nombres d'un texte (hors variables), virgule et point confondus."""
    sans_variables = _VARIABLE.sub(" ", texte or "")
    return {n.replace(",", ".") for n in _NOMBRE.findall(sans_variables)}


def _liste(noms) -> str:
    return ", ".join("{" + n + "}" for n in sorted(noms))


def motif_ecart(message, champ, style: str, origine: str, propose: str,
                valeurs: dict | None = None) -> str:
    """Raison d'écarter la proposition (texte simple), ou "" si elle est recevable.

    ``valeurs`` : les autres textes du message (valeurs enregistrées par défaut), pour la
    validation de l'application."""
    origine = origine or ""
    propose = propose or ""
    if not propose.strip():
        return "L'assistant n'a rien proposé."
    if propose.strip() == origine.strip():
        return "L'assistant n'a rien changé au texte."
    try:
        variables_propose = registre_messages.variables_du_texte(propose)
    except ValueError:
        return "L'assistant a abîmé une variable (accolade mal fermée) : proposition écartée."
    try:
        variables_origine = registre_messages.variables_du_texte(origine)
    except ValueError:
        variables_origine = set()
    retirees = variables_origine - variables_propose
    ajoutees = variables_propose - variables_origine
    if retirees and ajoutees:
        return (f"L'assistant a modifié une variable ({_liste(retirees)} remplacée par "
                f"{_liste(ajoutees)}) : proposition écartée.")
    if retirees:
        return f"L'assistant a retiré une variable ({_liste(retirees)}) : proposition écartée."
    if ajoutees:
        return f"L'assistant a ajouté une variable ({_liste(ajoutees)}) : proposition écartée."
    if nombres(origine) != nombres(propose):
        return ("L'assistant a changé un nombre (montant, délai ou date) : proposition "
                "écartée.")
    ajoutes = [m for m in registre_messages.mots_cliniques(propose)
               if m not in registre_messages.mots_cliniques(origine)]
    if ajoutes:
        mots = ", ".join(f"« {m} »" for m in ajoutes)
        return f"L'assistant a ajouté un mot médical ({mots}) : proposition écartée."
    if (message.controle_date_ordonnance and registre_messages.demande_une_date(propose)
            and not registre_messages.demande_une_date(origine)):
        return ("L'assistant a ajouté une demande de date pour l'ordonnance : proposition "
                "écartée.")
    bas, haut = BORNES_LONGUEUR_COURT if style == "court" else BORNES_LONGUEUR
    longueur = len(origine.strip()) or 1
    rapport = len(propose.strip()) / longueur
    if rapport > haut:
        return ("La proposition de l'assistant est plus longue que le texte d'origine : "
                "proposition écartée." if style == "court" else
                "La proposition de l'assistant est beaucoup trop longue : proposition "
                "écartée.")
    if rapport < bas:
        return "La proposition de l'assistant est beaucoup trop courte : proposition écartée."
    valeurs = dict(valeurs if valeurs is not None
                   else registre_messages.valeurs_enregistrees(message))
    valeurs[champ.nom] = propose
    verification = registre_messages.verifier(message, valeurs)
    erreurs = verification.erreurs.get(champ.nom, []) + verification.erreurs.get("", [])
    if erreurs:
        return (f"La proposition ne respecte pas les règles de ce message ({erreurs[0]}) : "
                "proposition écartée.")
    return ""


# --- Compétence ---------------------------------------------------------------------------------


def _contexte(entree: dict):
    """(message, champ, style, texte) d'une demande ; ErreurDefinitive sinon."""
    entree = entree if isinstance(entree, dict) else {}
    try:
        message = registre_messages.modele(str(entree.get("code", "")))
        champ = message.champ(str(entree.get("champ", "")))
    except (LookupError, KeyError):
        raise ErreurDefinitive("Ce message n'existe plus dans le logiciel.") from None
    style = entree.get("style")
    if style not in STYLES:
        raise ErreurDefinitive("Style de reformulation inconnu.")
    texte = entree.get("texte")
    if not isinstance(texte, str) or not texte.strip():
        raise ErreurDefinitive("Le texte à reformuler est vide.")
    return message, champ, style, texte


def preparer(demande) -> RequeteIA:
    message, champ, style, texte = _contexte(demande.entree)
    complement = COMPLEMENT_MEDECIN if message.controle_date_ordonnance else ""
    systeme = CONSIGNE.format(complement=complement, style=STYLES[style].consigne)
    utilisateur = (f"Message : {message.libelle} ({champ.libelle.lower()}), destiné à "
                   f"{message.destinataire}.\nTexte :\n{texte}")
    return RequeteIA(systeme=systeme, utilisateur=utilisateur, schema=schema(texte),
                     max_jetons=jetons_max(texte))


def interpreter(demande, reponse) -> list[ProjetProposition]:
    message, champ, style, texte = _contexte(demande.entree)
    donnees = reponse.donnees if isinstance(reponse.donnees, dict) else {}
    propose = donnees.get("texte")
    if not isinstance(propose, str):
        raise ErreurDefinitive("L'assistant n'a pas rendu de texte.")
    propose = registre_messages._normaliser(propose, champ.multiligne).strip()
    motif = motif_ecart(message, champ, style, texte, propose)
    if motif:
        raise ErreurDefinitive(motif)
    return [ProjetProposition(
        champ=champ.nom, libelle=f"{STYLES[style].libelle} : {champ.libelle}",
        valeur=propose, valeur_affichee=propose[:500], explication=STYLES[style].libelle)]


# Mode simulé : le texte d'origine avec une formule de politesse modifiée.
_REMPLACEMENTS = (
    ("Avec mes remerciements,", "Avec mes sincères remerciements,"),
    ("Merci par avance,", "Avec mes remerciements anticipés,"),
    ("Madame, Monsieur,", "Chère Madame, cher Monsieur,"),
    ("Docteur,", "Cher Docteur,"),
    ("Maître,", "Cher Maître,"),
    ("Bonjour,", "Bonjour à vous,"),
)
_REMPLACEMENTS_COURT = (
    ("Avec mes remerciements,", "Merci,"),
    ("Merci par avance,", "Merci,"),
    ("Madame, Monsieur,", "Bonjour,"),
)


def exemple(demande) -> dict:
    entree = demande.entree if isinstance(demande.entree, dict) else {}
    texte = str(entree.get("texte") or "")
    remplacements = _REMPLACEMENTS_COURT if entree.get("style") == "court" else _REMPLACEMENTS
    for avant, apres in remplacements:
        if avant in texte:
            return {"texte": texte.replace(avant, apres, 1)}
    if "\n" in texte:
        return {"texte": texte.rstrip() + "\n\nMerci."}
    return {"texte": texte.rstrip() + " – merci"}


def titre_objet(repere) -> str:
    try:
        return f"Message « {registre_messages.modele(repere.code).libelle} »"
    except LookupError:
        return f"Message {repere.code}"


def url_objet(repere) -> str:
    return reverse("documents:message", args=[repere.code])


COMPETENCE = Competence(
    code=CODE, libelle="Reformuler un message", preparer=preparer, interpreter=interpreter,
    accepter=None, exemple=exemple, titre_objet=titre_objet, url_objet=url_objet,
    presentation="propre",
    description=("Propose une autre formulation d'un modèle de message (plus courtois, plus "
                 "ferme, plus court ou sans faute) ; vous la relisez, puis vous "
                 "l'enregistrez."),
)


# --- Mise en file et lecture (appelées par les vues) --------------------------------------------


def demander(code: str, nom_champ: str, style: str, texte: str, utilisateur=None):
    """Met la demande en file ; None si l'assistant est éteint. Lève LookupError ou
    ValueError pour un message, un champ ou un style inconnu, ou un texte vide."""
    from apps.assistant import services as assistant

    from .models import MessageType

    message = registre_messages.modele(code)
    message.champ(nom_champ)
    if style not in STYLES:
        raise ValueError("Style de reformulation inconnu.")
    if not (texte or "").strip():
        raise ValueError("Le texte est vide : rien à reformuler.")
    if not assistant.actif():
        return None
    return assistant.demander(
        CODE, objet=MessageType.pour(code), utilisateur=utilisateur,
        entree={"code": code, "champ": nom_champ, "style": style, "texte": texte},
        cle=cle(code, nom_champ, style))


def repere(code: str):
    from .models import MessageType

    return MessageType.objects.filter(code=code).first()


def propositions(code: str, nom_champ: str):
    from apps.assistant import services as assistant

    objet = repere(code)
    if objet is None:
        return []
    return list(assistant.propositions_de(objet, competences=CODE).filter(champ=nom_champ))


def demandes_en_cours(code: str, nom_champ: str):
    from apps.assistant.models import STATUTS_OUVERTS, DemandeIA

    return list(DemandeIA.objects.filter(cle__startswith=prefixe_cle(code, nom_champ),
                                         statut__in=STATUTS_OUVERTS).order_by("cree_le", "id"))


def dernier_echec(code: str, nom_champ: str):
    """La dernière demande du champ si elle est en échec (son message s'affiche)."""
    from apps.assistant.models import DemandeIA, StatutDemande

    derniere = (DemandeIA.objects.filter(cle__startswith=prefixe_cle(code, nom_champ))
                .exclude(statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id").first())
    if derniere is not None and derniere.statut == StatutDemande.ECHEC:
        return derniere
    return None


def style_de(demande) -> str:
    entree = demande.entree if isinstance(demande.entree, dict) else {}
    style = STYLES.get(entree.get("style"))
    return style.libelle if style else "Reformulation"
