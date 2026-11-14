"""« Demander à l'assistant » depuis la recherche unique (compétence `socle.question`).

Principe strict : **le modèle ne répond jamais lui-même à une question sur les données**
(il se tromperait). Il choisit seulement OÙ ALLER, parmi une liste fermée de destinations
que le logiciel connaît ; le logiciel ouvre l'écran avec les vraies données, et seulement
quand l'utilisateur touche le lien proposé.

Garde-fous (appris des essais sur le modèle de l'utilisateur) : la destination est un
`enum` (ou « aucune ») ; `mots` (ce qui justifie le choix) et `terme` (le nom ou le numéro
à chercher) doivent figurer dans la phrase, mots entiers, sans accents ni casse ; sinon la
réponse est écartée. Consigne courte, réponse courte (80 jetons), raisonnement coupé.

Journal et journaux techniques : jamais la question (seulement le code de la compétence et
des identifiants, par le socle de l'assistant).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from django.urls import NoReverseMatch, reverse

from apps.assistant.registre import Competence, ProjetProposition, enregistrer
from connecteurs.ia import RequeteIA

from . import recherche

CODE = "socle.question"
AUCUNE = "aucune"
LONGUEUR_QUESTION_MAX = recherche.LONGUEUR_MAX
JETONS_REPONSE = 80

MESSAGE_AUCUNE = ("L'assistant ne sait pas où aller pour cette demande : essayez la "
                  "recherche par mots.")
MESSAGE_SANS_TERME = ("L'assistant n'a pas trouvé de nom ou de numéro dans votre demande : "
                      "tapez-le dans la recherche.")


@dataclass(frozen=True)
class Destination:
    code: str
    titre: str           # affiché : « Ouvrir : <titre> »
    description: str     # envoyée au modèle (six mots environ)
    nom_url: str = ""    # écran fixe ; vide pour une destination « avec terme »
    requete: str = ""    # paramètres d'adresse de l'écran fixe
    groupe: str = ""     # destination « avec terme » : groupe de la recherche par mots
    mots_cles: tuple[str, ...] = ()  # mode simulé seulement

    @property
    def avec_terme(self) -> bool:
        return bool(self.groupe)


#: Liste fermée (25 au plus : chaque jeton lu coûte 0,15 s sur le serveur de la maison).
DESTINATIONS: tuple[Destination, ...] = (
    Destination("taches", "Tâches à faire", "tâches à faire, rappels, choses en attente",
                "socle:taches", mots_cles=("tache", "taches", "faire")),
    Destination("journee", "Ma journée", "programme du jour, visites d'aujourd'hui",
                "actes:journee", mots_cles=("journee", "aujourd", "jour")),
    Destination("visites", "Visites", "visites prévues ou passées, par lieu",
                "actes:visites", mots_cles=("visite", "visites")),
    Destination("demandes", "Demandes de bilan", "demandes de bilan reçues, à planifier",
                "actes:demandes", mots_cles=("demande", "demandes", "bilan", "bilans")),
    Destination("ordonnances", "Ordonnances à contrôler",
                "ordonnances reçues à vérifier ou corriger", "ordonnances:liste",
                mots_cles=("ordonnance", "ordonnances")),
    Destination("demandes_medecins", "Demandes aux médecins",
                "courriers aux médecins pour corriger ordonnances", "ordonnances:demandes",
                mots_cles=("courrier", "courriers", "correction", "regularisation")),
    Destination("medecins_a_appeler", "Médecins à appeler",
                "médecins sans e-mail à appeler", "referentiels:medecins_a_appeler",
                mots_cles=("appeler", "appel", "telephoner")),
    Destination("comptes_rendus", "Comptes rendus de bilan",
                "comptes rendus de bilan à rédiger, envoyer", "bilans:liste",
                mots_cles=("compte", "rendu", "comptes", "rendus", "crbo")),
    Destination("factures", "Factures", "toutes les factures, émises ou brouillons",
                "facturation:tableau", mots_cles=("factures", "facture", "facturer")),
    # DÉCISION PROVISOIRE : « factures impayées » et « créances et encaissements » mènent au
    # même écran (Créances par ancienneté), pour tenir en 25 destinations ; de même
    # « Assistant » et « À vérifier » (destination a_verifier).
    Destination("impayes", "Factures en attente de paiement",
                "impayés, créances, qui doit payer, encaissements", "paiements:creances",
                mots_cles=("impaye", "impayes", "impayee", "impayees", "paye", "payee",
                           "payees", "doit", "creance", "creances", "encaissement",
                           "encaissements", "argent")),
    Destination("revue", "Revue de la semaine",
                "revue hebdomadaire, relevé bancaire, rapprochement", "relances:revue",
                mots_cles=("revue", "releve", "rapprochement", "banque", "virement")),
    Destination("cheques", "Chèques à remettre", "chèques reçus à déposer en banque",
                "relances:revue", requete="etape=3", mots_cles=("cheque", "cheques", "remise")),
    Destination("relances", "Relances dues", "relances de factures à envoyer",
                "relances:revue", requete="etape=4", mots_cles=("relance", "relances", "relancer")),
    Destination("soins2000", "Soins 2000 : liste du soir",
                "actes à saisir dans Soins 2000", "soins2000:liste",
                mots_cles=("soins", "2000", "soir", "saisir")),
    Destination("tableau_de_bord", "Tableau de bord du mois",
                "chiffres du mois, résumé de l'activité", "socle:accueil",
                mots_cles=("mois", "chiffre", "chiffres", "activite", "gagne", "combien")),
    Destination("parametres", "Paramètres du cabinet",
                "coordonnées du cabinet, IBAN, adresse, signature", "socle:parametres",
                mots_cles=("parametre", "parametres", "iban", "cabinet", "reglage", "reglages")),
    Destination("tarifs", "Tarifs et nomenclature", "tarifs des actes, prix, nomenclature",
                "actes:tarifs", mots_cles=("tarif", "tarifs", "prix", "nomenclature", "ngap")),
    Destination("sauvegarde", "Sauvegarde", "sauvegarde des données, copie de sécurité",
                "sauvegarde:ecran", mots_cles=("sauvegarde", "sauvegarder", "copie")),
    Destination("messagerie", "Messagerie", "réglage de l'envoi des e-mails",
                "documents:messagerie", mots_cles=("messagerie", "mail", "email", "gmail")),
    Destination("a_verifier", "À vérifier", "propositions de l'assistant à vérifier",
                "assistant:a_verifier", mots_cles=("verifier", "assistant", "propositions")),
    Destination("lexique", "Lexique", "explication d'un mot du métier",
                "socle:lexique", mots_cles=("lexique", "veut", "signifie", "definition", "mot")),
    Destination("patient", "Fiche du patient", "fiche d'un patient précis, par nom",
                groupe=recherche.GROUPE_PATIENTS, mots_cles=("patient", "patiente", "dossier")),
    Destination("contact", "Fiche du contact", "fiche d'un médecin ou contact, par nom",
                groupe=recherche.GROUPE_CONTACTS,
                mots_cles=("docteur", "medecin", "dr", "infirmiere", "contact")),
    Destination("lieu", "Fiche du lieu", "fiche d'un EHPAD ou lieu, par nom",
                groupe=recherche.GROUPE_LIEUX, mots_cles=("ehpad", "residence", "lieu", "maison")),
    Destination("facture", "Facture", "une facture précise, par son numéro",
                groupe=recherche.GROUPE_FACTURES, mots_cles=("numero",)),
)
PAR_CODE = {d.code: d for d in DESTINATIONS}
CODES = tuple(d.code for d in DESTINATIONS)

SYSTEME = (
    "Tu aides à trouver un écran dans un logiciel de cabinet. "
    "Tu reçois une demande et la liste des écrans (code : description). "
    "Choisis le code de l'écran qui répond à la demande ; tu ne réponds jamais "
    "toi-même. terme : le nom ou le numéro cherché, recopié de la demande, sinon null. "
    "mots : les mots de la demande qui justifient ton choix. "
    "Si rien ne correspond, réponds aucune."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "destination": {"type": "string", "enum": [*CODES, AUCUNE]},
        "terme": {"type": ["string", "null"], "maxLength": 60},
        "mots": {"type": "array", "items": {"type": "string", "maxLength": 40},
                 "maxItems": 6},
    },
    "required": ["destination", "terme", "mots"],
    "additionalProperties": False,
}


def liste_destinations() -> str:
    return "\n".join(f"{d.code} : {d.description}" for d in DESTINATIONS)


# --- Préparation et interprétation ------------------------------------------------------------


def question_de(demande) -> str:
    return str((demande.entree or {}).get("question") or "")[:LONGUEUR_QUESTION_MAX].strip()


def preparer(demande) -> RequeteIA:
    return RequeteIA(systeme=SYSTEME,
                     utilisateur=f"Demande : {question_de(demande)}\nÉcrans :\n"
                                 f"{liste_destinations()}",
                     schema=SCHEMA, max_jetons=JETONS_REPONSE)


def figure_dans(extrait, phrase: str) -> bool:
    """Vrai si `extrait` (un ou plusieurs mots) figure dans la phrase, mots entiers, sans
    accents ni casse."""
    if not isinstance(extrait, str):
        return False
    mots = recherche.jetons(extrait)
    if not mots:
        return False
    return f" {' '.join(mots)} " in f" {' '.join(recherche.jetons(phrase))} "


def _information(libelle: str, valeur: dict, explication: str = "") -> ProjetProposition:
    return ProjetProposition(champ="destination", libelle=libelle, valeur=valeur,
                             explication=explication, information=True)


def projets(donnees, phrase: str) -> list[ProjetProposition]:
    """Garde-fous de la réponse ; une seule proposition, toujours « information » (un lien
    à toucher, rien n'est écrit)."""
    aucune = [_information(MESSAGE_AUCUNE, {"destination": AUCUNE})]
    if not isinstance(donnees, dict):
        return aucune
    destination = PAR_CODE.get(donnees.get("destination"))
    mots = donnees.get("mots")
    if destination is None or not isinstance(mots, list) or not mots \
            or not all(figure_dans(m, phrase) for m in mots):
        return aucune
    terme = donnees.get("terme")
    terme = terme.strip() if isinstance(terme, str) and figure_dans(terme, phrase) else None
    if destination.avec_terme and not terme:
        return [_information(MESSAGE_SANS_TERME, {"destination": AUCUNE})]
    justification = ", ".join(f"« {m.strip()} »" for m in mots)
    libelle = f"Ouvrir : {destination.titre}"
    if destination.avec_terme:
        libelle += f" « {terme} »"
    return [_information(libelle, {"destination": destination.code,
                                   "terme": terme if destination.avec_terme else None},
                         explication=f"d'après les mots {justification}")]


def interpreter(demande, reponse) -> list[ProjetProposition]:
    return projets(reponse.donnees, question_de(demande))


def exemple(demande) -> dict:
    """Mode simulé : choix d'une destination par mots-clés simples (aucun appel au
    modèle). Un numéro (« 2026-0012 ») mène à la facture ; un mot à majuscule après un
    mot-clé de fiche (« patient », « docteur »…) devient le terme."""
    phrase = question_de(demande)
    mots = recherche.jetons(phrase)
    numero = re.search(r"\b\d{4}-\d+\b", phrase)
    if numero is None and ("facture" in mots or "numero" in mots):
        numero = re.search(r"\b\d{3,}\b", phrase)
    if numero:
        return {"destination": "facture", "terme": numero.group(0), "mots": [numero.group(0)]}
    meilleure, trouves = None, []
    for destination in DESTINATIONS:
        communs = [m for m in mots if m in destination.mots_cles]
        # À égalité, la destination la plus précise (plus bas dans la liste) l'emporte :
        # « factures impayées » mène aux impayés plutôt qu'à toutes les factures.
        if communs and len(communs) >= len(trouves):
            meilleure, trouves = destination, communs
    if meilleure is None:
        return {"destination": AUCUNE, "terme": None, "mots": []}
    terme = None
    if meilleure.avec_terme:
        originaux = phrase.split()
        majuscules = [m.strip("?,.;:!«»\"'") for m in originaux[1:] if m[:1].isupper()]
        terme = majuscules[-1] if majuscules and majuscules[-1] else None
    return {"destination": meilleure.code, "terme": terme, "mots": trouves[:1]}


# --- Destination → adresse ---------------------------------------------------------------------


def adresse(valeur) -> str | None:
    """Adresse où mène une proposition acceptée d'un geste : écran fixe ; ou, pour une
    destination « avec terme », la recherche par mots sur ce terme — la fiche si un seul
    résultat, sinon la page de résultats. None si la proposition ne mène nulle part."""
    if not isinstance(valeur, dict):
        return None
    destination = PAR_CODE.get(valeur.get("destination"))
    if destination is None:
        return None
    if not destination.avec_terme:
        try:
            url = reverse(destination.nom_url)
        except NoReverseMatch:
            return None
        return f"{url}?{destination.requete}" if destination.requete else url
    terme = valeur.get("terme")
    if not isinstance(terme, str) or not recherche.requete_suffisante(terme):
        return None
    code_groupe = recherche.code_groupe(destination.groupe)
    groupes = recherche.chercher(terme, limite=1, groupe=code_groupe)
    if len(groupes) == 1 and len(groupes[0].resultats) == 1 and not groupes[0].plus:
        return groupes[0].resultats[0].url
    from urllib.parse import urlencode

    return f"{reverse('socle:recherche')}?{urlencode({'q': terme, 'groupe': code_groupe})}"


def demander(question: str, utilisateur):
    """Met la question en file ; None si l'assistant est éteint ou si le texte ne ressemble
    pas à une question (au moins quatre mots, ou un point d'interrogation)."""
    from apps.assistant import services

    question = (question or "").strip()[:LONGUEUR_QUESTION_MAX]
    if not recherche.ressemble_a_une_question(question):
        return None
    empreinte = hashlib.sha256(question.encode("utf-8")).hexdigest()[:24]
    return services.demander(CODE, entree={"question": question}, utilisateur=utilisateur,
                             cle=f"{CODE}:{empreinte}")


def brancher() -> None:
    """Déclare la compétence (appelé par SocleConfig.ready)."""
    enregistrer(Competence(
        code=CODE, libelle="Trouver l'écran qui répond à une question",
        preparer=preparer, interpreter=interpreter, exemple=exemple,
        presentation="propre",
        url_objet=lambda objet: reverse("socle:recherche"),
        description=("Comprend une question tapée dans la recherche et propose l'écran où "
                     "trouver la réponse ; il ne répond jamais lui-même, vous ouvrez le "
                     "lien si c'est le bon.")))
