"""Connecteur du modèle payant de l'assistant : Claude, d'Anthropic (décision D108 du
22/11/2026, question 28).

Même contrat que `connecteurs.ia.ClientIALocal` : une `RequeteIA` en entrée, une
`ReponseIA` en sortie, une `ErreurIA` (ou une de ses sous-classes) en cas de problème.
Mêmes garanties :

- les messages d'erreur sont en français simple et ne reprennent jamais ni le texte
  envoyé, ni la réponse, ni le message d'erreur du service ;
- rien de ce qui est envoyé ou reçu n'est journalisé (les journaux de la bibliothèque et
  de sa couche réseau sont ramenés au niveau « avertissement ») ;
- la réponse est revalidée par `connecteurs.ia.valider_schema` contre le schéma de la
  compétence, comme celle du modèle de la maison.

**Ce qui sort du poste** : la consigne, le texte et les images de la demande partent chez
Anthropic (https://api.anthropic.com), hors de ce poste. C'est l'utilisateur qui choisit ce
fournisseur (écran Assistant) ; par défaut seul le modèle de la maison est utilisé.

La bibliothèque officielle `anthropic` est importée tardivement, au premier appel : tant
qu'elle n'est pas installée, le reste du logiciel fonctionne et l'écran le dit
(« Le modèle payant n'est pas encore installé sur ce poste. »). Aucun appel HTTP n'est
écrit à la main.

La clé (décision D120 du 22/11/2026) se colle sur l'écran Assistant et se range dans le
coffre de Windows (voir apps.assistant.cle) ; à défaut, elle se lit dans un fichier (dossier
« secrets » du dossier des données), ancienne façon gardée pour l'essai sur un poste. Ce
module la reçoit en argument (`ClientIAClaude(cle)`), contrôle la forme d'une clé collée
(`controler_forme_cle`) et sait lire le fichier. Elle n'est jamais affichée, journalisée,
copiée dans la base ni dans une sauvegarde.

Aucun import de Django ici.
"""
from __future__ import annotations

import base64
import importlib
import importlib.util
import logging
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .ia import (
    TAILLE_MAX_IMAGE,
    ErreurIA,
    ErreurIADefinitive,
    IAInjoignable,
    ReponseIA,
    ReponseIAInvalide,
    RequeteIA,
    _interpreter_contenu,
)

logger = logging.getLogger("ortho.assistant.connecteur")

NOM_BIBLIOTHEQUE = "anthropic"
# Adresse du service, passée explicitement : une variable d'environnement ne peut pas
# détourner les données vers une autre adresse.
ADRESSE_API = "https://api.anthropic.com"
MODELE_PAYANT_DEFAUT = "claude-haiku-5-5"
NOM_DOSSIER_SECRETS = "secrets"
NOM_FICHIER_CLE = "anthropic.key"
NOM_LISEZ_MOI = "LISEZ-MOI.txt"
TAILLE_MAX_CLE = 1024
# La réflexion du modèle (toujours possible, réglée par « effort ») consomme des jetons de
# sortie avant la réponse : marge ajoutée au nombre de jetons prévu par la compétence.
MARGE_REFLEXION = 2048
EFFORT_EXTRACTION = "low"
EFFORT_REFLEXION = "medium"
NOUVEAUX_ESSAIS_BIBLIOTHEQUE = 1  # la file de l'assistant réessaie elle-même plus tard
JOURNAUX_BIBLIOTHEQUE = ("anthropic", "httpx", "httpx2", "httpcore")

MESSAGE_BIBLIOTHEQUE_ABSENTE = "Le modèle payant n'est pas encore installé sur ce poste."
MESSAGE_CLE_ABSENTE = ("La clé du modèle payant est absente : collez-la sur l'écran Plus → "
                       "Assistant, bouton « Enregistrer la clé ».")
MESSAGE_CLE_ILLISIBLE = ("Le fichier de la clé du modèle payant est illisible : il doit "
                         "contenir la clé seule, sur une ligne.")
MESSAGE_MODELE_ABSENT = ("Indiquez le nom du modèle payant (écran Assistant, par défaut "
                         f"{MODELE_PAYANT_DEFAUT}).")

# Contrôle de forme d'une clé collée (sans appel : il serait payant). Les clés d'Anthropic
# font une centaine de caractères ; on reste large.
LONGUEUR_MIN_CLE = 20
LONGUEUR_MAX_CLE = 500
MESSAGE_CLE_VIDE = "Collez la clé avant de toucher « Enregistrer la clé »."
MESSAGE_CLE_ESPACE = ("La clé ne doit contenir ni espace ni retour à la ligne : recopiez-la "
                      "d'un seul morceau.")
MESSAGE_CLE_CARACTERES = ("La clé contient des caractères inattendus (lettres accentuées, "
                          "guillemets…) : recopiez-la telle qu'Anthropic la donne.")
MESSAGE_CLE_COURTE = ("Cette clé est trop courte : elle a sans doute été coupée en la copiant. "
                      "Recopiez-la en entier.")
MESSAGE_CLE_LONGUE = ("Ce texte est trop long pour être une clé : vérifiez que vous n'avez "
                      "copié que la clé.")

TEXTE_LISEZ_MOI = (
    "Le plus sûr : collez la clé du modèle payant sur l'écran Plus > Assistant ; elle est "
    "alors rangée, chiffrée, dans le coffre de Windows.\n"
    f"Ancienne façon, pour un essai : un fichier nommé {NOM_FICHIER_CLE} dans ce dossier, qui "
    "ne contient que la clé ; l'écran Assistant propose ensuite de le ranger dans le coffre.\n"
    "Ce dossier n'est ni sauvegardé ni copié ailleurs par le logiciel : ne l'envoyez à "
    "personne.\n"
)


class BibliothequeAbsente(IAInjoignable):
    """La bibliothèque `anthropic` n'est pas installée : les demandes attendent."""


class CleAbsente(IAInjoignable):
    """Clé absente (ni dans le coffre ni dans un fichier), ou fichier vide ou illisible :
    les demandes attendent."""


# --- Bibliothèque -------------------------------------------------------------------------


def bibliotheque_presente() -> bool:
    """Vrai si la bibliothèque `anthropic` peut être importée (sans l'importer)."""
    if NOM_BIBLIOTHEQUE in sys.modules:
        return sys.modules[NOM_BIBLIOTHEQUE] is not None
    try:
        return importlib.util.find_spec(NOM_BIBLIOTHEQUE) is not None
    except (ImportError, ValueError):
        return False


def _calmer_journaux() -> None:
    """Les journaux de la bibliothèque et de sa couche réseau ne descendent jamais sous le
    niveau « avertissement » : ni requête, ni réponse, ni en-tête dans nos journaux."""
    for nom in JOURNAUX_BIBLIOTHEQUE:
        journal = logging.getLogger(nom)
        if journal.level < logging.WARNING:
            journal.setLevel(logging.WARNING)


def importer_bibliotheque():
    """Le module `anthropic`, importé au premier besoin ; BibliothequeAbsente sinon."""
    try:
        module = importlib.import_module(NOM_BIBLIOTHEQUE)
    except ImportError:
        raise BibliothequeAbsente(MESSAGE_BIBLIOTHEQUE_ABSENTE) from None
    _calmer_journaux()
    return module


# --- Clé -------------------------------------------------------------------------------------


def etat_cle(chemin: Path) -> str:
    """« presente », « absente » ou « illisible », sans lire le contenu du fichier."""
    try:
        infos = Path(chemin).stat()
    except OSError:
        return "absente"
    if not stat.S_ISREG(infos.st_mode) or infos.st_size > TAILLE_MAX_CLE:
        return "illisible"
    return "presente" if infos.st_size else "absente"


def lire_cle(chemin: Path) -> str:
    """La clé, lue dans `chemin` (une ligne). CleAbsente si le fichier manque, est vide ou
    illisible. Le message ne cite jamais le contenu du fichier."""
    try:
        with open(chemin, "rb") as fichier:
            brut = fichier.read(TAILLE_MAX_CLE + 1)
    except FileNotFoundError:
        raise CleAbsente(MESSAGE_CLE_ABSENTE) from None
    except OSError:
        raise CleAbsente(MESSAGE_CLE_ILLISIBLE) from None
    if len(brut) > TAILLE_MAX_CLE:
        raise CleAbsente(MESSAGE_CLE_ILLISIBLE)
    try:
        texte = brut.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        raise CleAbsente(MESSAGE_CLE_ILLISIBLE) from None
    if not texte:
        raise CleAbsente(MESSAGE_CLE_ABSENTE)
    if any(not 33 <= ord(c) < 127 for c in texte):  # une seule ligne, sans espace
        raise CleAbsente(MESSAGE_CLE_ILLISIBLE)
    return texte


def controler_forme_cle(texte) -> str:
    """Contrôle de forme d'une clé collée : rend la clé sans les blancs du début et de la
    fin, ou lève ValueError avec un message simple qui ne cite jamais la clé. Ne vérifie pas
    la clé auprès du service (ce serait un appel payant)."""
    texte = texte if isinstance(texte, str) else ""
    texte = texte.strip().lstrip("﻿").strip()
    if not texte:
        raise ValueError(MESSAGE_CLE_VIDE)
    if any(c.isspace() for c in texte):
        raise ValueError(MESSAGE_CLE_ESPACE)
    if any(not 33 <= ord(c) < 127 for c in texte):
        raise ValueError(MESSAGE_CLE_CARACTERES)
    if len(texte) < LONGUEUR_MIN_CLE:
        raise ValueError(MESSAGE_CLE_COURTE)
    if len(texte) > LONGUEUR_MAX_CLE:
        raise ValueError(MESSAGE_CLE_LONGUE)
    return texte


def preparer_dossier_secrets(dossier: Path) -> Path:
    """Crée le dossier « secrets » au besoin, avec un LISEZ-MOI.txt (jamais écrasé)."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    lisez_moi = dossier / NOM_LISEZ_MOI
    if not lisez_moi.exists():
        lisez_moi.write_bytes("﻿".encode("utf-8")
                              + TEXTE_LISEZ_MOI.replace("\n", "\r\n").encode("utf-8"))
    return dossier


# --- Schéma des sorties structurées -------------------------------------------------------------

# D'après la documentation des sorties structurées : types de base, enum, const, anyOf,
# allOf, $ref/$defs, quelques formats de texte ; `additionalProperties: false` exigé sur
# chaque objet. Non accepté : schémas récursifs, contraintes numériques, contraintes de
# longueur de texte, contraintes de liste complexes, `additionalProperties` autre que false.
FORMATS_ACCEPTES = frozenset({"date-time", "time", "date", "duration", "email", "hostname",
                              "uri", "ipv4", "ipv6", "uuid"})
# Contraintes retirées du schéma envoyé ; elles restent contrôlées ici par valider_schema
# sur le schéma d'origine (une réponse qui ne les respecte pas est refusée).
CONTRAINTES_RETIREES = frozenset({
    "minLength", "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
    "exclusiveMaximum", "multipleOf", "minItems", "maxItems", "uniqueItems", "minProperties",
    "maxProperties", "contains", "minContains", "maxContains",
})
ANNOTATIONS_RETIREES = frozenset({"default", "examples", "$schema", "$id", "$comment",
                                  "readOnly", "writeOnly", "deprecated"})
MOTS_CONNUS = frozenset({"type", "properties", "required", "additionalProperties", "items",
                         "enum", "const", "anyOf", "allOf", "$ref", "$defs", "definitions",
                         "format", "description", "title"})
_ABSENT = object()


@dataclass(frozen=True)
class AdaptationSchema:
    """Schéma envoyé au service (None si une construction n'est pas acceptée : la réponse
    est alors demandée sans sortie structurée et seulement contrôlée ici)."""

    schema: dict | None
    ecarts: tuple[str, ...] = ()     # constructions refusées par les sorties structurées
    retraits: tuple[str, ...] = ()   # contraintes retirées, contrôlées ici


def _adapter(noeud, chemin: str, ecarts: list, retraits: list) -> dict:
    if not isinstance(noeud, dict):
        ecarts.append(f"{chemin} : schéma illisible")
        return {}
    if not noeud:
        ecarts.append(f"{chemin} : valeur libre (schéma vide)")
        return {}
    for cle in noeud:
        if cle in CONTRAINTES_RETIREES:
            retraits.append(f"{chemin} : {cle}")
        elif cle not in MOTS_CONNUS and cle not in ANNOTATIONS_RETIREES:
            ecarts.append(f"{chemin} : « {cle} » non accepté")
    resultat: dict = {}
    for cle in ("description", "title"):
        if isinstance(noeud.get(cle), str):
            resultat[cle] = noeud[cle]
    if "enum" in noeud or "const" in noeud:
        # Une liste de valeurs permises suffit (le type est redondant).
        for cle in ("enum", "const"):
            if cle in noeud:
                resultat[cle] = noeud[cle]
        return resultat
    types = noeud.get("type")
    if isinstance(types, list):
        if len(types) == 1:
            types = types[0]
        else:
            # Liste de types → « anyOf » d'un type chacun (constructions documentées).
            branches = []
            for nom_type in types:
                branche = {"type": nom_type}
                cles = {"object": ("properties", "required", "additionalProperties"),
                        "array": ("items",), "string": ("format",)}.get(nom_type, ())
                branche.update({c: noeud[c] for c in cles if c in noeud})
                branches.append(_adapter(branche, chemin, ecarts, retraits))
            resultat["anyOf"] = branches
            return resultat
    if types is not None:
        resultat["type"] = types
    if types == "object" or "properties" in noeud:
        proprietes = noeud.get("properties") or {}
        if not isinstance(proprietes, dict):
            ecarts.append(f"{chemin} : liste de champs illisible")
            proprietes = {}
        resultat["properties"] = {nom: _adapter(sous, f"{chemin}.{nom}", ecarts, retraits)
                                  for nom, sous in proprietes.items()}
        if "required" in noeud:
            resultat["required"] = list(noeud["required"])
        supplementaires = noeud.get("additionalProperties", _ABSENT)
        if supplementaires is _ABSENT:
            if not proprietes:
                ecarts.append(f"{chemin} : objet sans liste de champs")
            else:
                retraits.append(f"{chemin} : champs non prévus refusés")
        elif supplementaires is not False:
            ecarts.append(f"{chemin} : champs libres (additionalProperties)")
        resultat["additionalProperties"] = False
    if "items" in noeud:
        if isinstance(noeud["items"], dict):
            resultat["items"] = _adapter(noeud["items"], f"{chemin}[]", ecarts, retraits)
        else:
            ecarts.append(f"{chemin} : liste d'éléments de formes différentes")
    for cle in ("anyOf", "allOf"):
        if cle in noeud:
            if isinstance(noeud[cle], list):
                resultat[cle] = [_adapter(b, f"{chemin}|{rang}", ecarts, retraits)
                                 for rang, b in enumerate(noeud[cle])]
            else:
                ecarts.append(f"{chemin} : « {cle} » illisible")
    if "$ref" in noeud:
        resultat["$ref"] = noeud["$ref"]
    for cle in ("$defs", "definitions"):
        if isinstance(noeud.get(cle), dict):
            resultat[cle] = {nom: _adapter(sous, f"{chemin}#{nom}", ecarts, retraits)
                             for nom, sous in noeud[cle].items()}
    if "format" in noeud:
        if noeud["format"] in FORMATS_ACCEPTES:
            resultat["format"] = noeud["format"]
        else:
            retraits.append(f"{chemin} : format")
    return resultat


def schema_pour_api(schema: dict) -> AdaptationSchema:
    """Copie du schéma de la compétence acceptable par les sorties structurées : contraintes
    non acceptées retirées (contrôlées ici ensuite), `additionalProperties: false` posé sur
    chaque objet qui liste ses champs, liste de types changée en « anyOf ». Le schéma de la
    compétence n'est jamais modifié."""
    ecarts: list[str] = []
    retraits: list[str] = []
    adapte = _adapter(schema, "réponse", ecarts, retraits)
    return AdaptationSchema(None if ecarts else adapte, tuple(ecarts), tuple(retraits))


# --- Client ------------------------------------------------------------------------------------


def _entier(valeur) -> int | None:
    return valeur if isinstance(valeur, int) and not isinstance(valeur, bool) \
        and valeur >= 0 else None


def _avec_jetons(erreur: ErreurIA, entree=None, sortie=None) -> ErreurIA:
    """Marque l'erreur comme venant du modèle payant, avec les jetons déjà facturés
    (suivi du coût, apps.assistant.services)."""
    erreur.payant = True
    erreur.jetons_entree = _entier(entree)
    erreur.jetons_sortie = _entier(sortie)
    return erreur


class _JamaisLevee(Exception):
    """Remplace une classe d'erreur absente de la bibliothèque : ne correspond à rien."""


def _classe(module, nom: str):
    classe = getattr(module, nom, None)
    return classe if isinstance(classe, type) and issubclass(classe, BaseException) \
        else _JamaisLevee


def traduire_erreur(module, exc: BaseException) -> ErreurIA:
    """Erreur de la bibliothèque → ErreurIA au message simple, du cas le plus précis au plus
    général. Jamais le message d'origine (il pourrait citer la demande ou la réponse).

    Réessayer plus tard (IAInjoignable) : délai dépassé, réseau coupé, trop de demandes ou
    plafond de dépense, service surchargé. Échec définitif (ErreurIADefinitive) : clé
    refusée, accès refusé, modèle inconnu, demande refusée, problème de facturation."""
    statut = getattr(exc, "status_code", None)
    if isinstance(exc, _classe(module, "APITimeoutError")):
        erreur = IAInjoignable("Le modèle payant n'a pas répondu à temps : nouvel essai plus "
                               "tard.")
    elif isinstance(exc, _classe(module, "APIConnectionError")):
        # Décision D132 : la 5G coupée est courante ; on le dit sans alarmer.
        erreur = IAInjoignable("Pas d'Internet pour l'instant : l'assistant réessaiera tout "
                               "seul, rien n'est perdu.")
    elif isinstance(exc, _classe(module, "AuthenticationError")):
        erreur = ErreurIADefinitive("Clé du modèle payant refusée : vérifiez la clé "
                                    "enregistrée (écran Plus → Assistant).")
    elif isinstance(exc, _classe(module, "PermissionDeniedError")):
        erreur = ErreurIADefinitive("Le compte du modèle payant n'a pas accès à ce service "
                                    "(erreur 403).")
    elif isinstance(exc, _classe(module, "NotFoundError")):
        erreur = ErreurIADefinitive("Le modèle payant choisi est inconnu : vérifiez son nom "
                                    "(écran Assistant).")
    elif isinstance(exc, _classe(module, "RateLimitError")):
        erreur = IAInjoignable("Le modèle payant demande de patienter (trop de demandes, ou "
                               "plafond de dépense du compte atteint) : nouvel essai plus "
                               "tard.")
    elif isinstance(exc, _classe(module, "BadRequestError")):
        erreur = ErreurIADefinitive("Le modèle payant a refusé la forme de la demande "
                                    "(erreur 400).")
    elif isinstance(exc, _classe(module, "APIStatusError")) or isinstance(statut, int):
        if isinstance(statut, int) and (statut >= 500):
            erreur = IAInjoignable("Le service du modèle payant est surchargé ou en panne : "
                                   "nouvel essai plus tard.")
        elif statut == 402:
            erreur = ErreurIADefinitive("Le compte du modèle payant a un problème de "
                                        "facturation (erreur 402).")
        elif statut == 413:
            erreur = ErreurIADefinitive("Demande trop lourde pour le modèle payant : "
                                        "réduisez ou recadrez l'image.")
        else:
            erreur = ErreurIADefinitive(f"Le modèle payant a refusé la demande (erreur "
                                        f"{statut if isinstance(statut, int) else '?'}).")
    elif isinstance(exc, _classe(module, "APIError")):
        erreur = ErreurIA("Le modèle payant a rencontré un problème.")
    else:
        erreur = ErreurIA("Le modèle payant a rencontré un problème inattendu.")
    return _avec_jetons(erreur)


class ClientIAClaude:
    """Client du modèle payant (Claude), même contrat que ClientIALocal.

    `bibliotheque` : module à utiliser à la place de `anthropic` (tests : faux module).
    """

    simule = False
    payant = True

    def __init__(self, cle: str, modele: str = MODELE_PAYANT_DEFAUT, delai_s: float = 120,
                 *, bibliotheque=None):
        if not cle:
            raise CleAbsente(MESSAGE_CLE_ABSENTE)
        self.modele = (modele or "").strip()
        if not self.modele:
            raise ErreurIA(MESSAGE_MODELE_ABSENT)
        self.delai_s = float(delai_s)
        self.__cle = cle  # jamais affichée (voir __repr__), jamais journalisée
        self._bibliotheque = bibliotheque
        self._sdk = None

    def __repr__(self) -> str:
        return f"ClientIAClaude(modele={self.modele!r})"

    def _module(self):
        return self._bibliotheque if self._bibliotheque is not None else importer_bibliotheque()

    def _client(self, module):
        if self._sdk is None:
            try:
                self._sdk = module.Anthropic(api_key=self.__cle, base_url=ADRESSE_API,
                                             timeout=self.delai_s,
                                             max_retries=NOUVEAUX_ESSAIS_BIBLIOTHEQUE)
            except Exception:
                raise _avec_jetons(ErreurIA("Le modèle payant n'a pas pu être préparé "
                                            "sur ce poste.")) from None
        return self._sdk

    def modeles(self) -> list[str]:
        """Le modèle réglé, sans appel au service (le lister serait un appel réseau)."""
        return [self.modele]

    def parametres(self, requete: RequeteIA) -> dict:
        """Paramètres de `messages.create` (sans rien envoyer) ; testable.

        Pas de température ni de budget de réflexion (refusés par les modèles récents) ;
        profondeur de réflexion réglée par `output_config.effort` ; jamais de début de
        réponse imposé. Images en base64, avant le texte."""
        for image in requete.images:
            if len(image.contenu) > TAILLE_MAX_IMAGE:
                raise ErreurIA("Image trop lourde pour l'assistant (8 Mo au plus) : "
                               "réduisez-la ou recadrez-la.")
        if requete.images:
            contenu: str | list = [
                {"type": "image",
                 "source": {"type": "base64", "media_type": image.type_mime,
                            "data": base64.standard_b64encode(image.contenu).decode("ascii")}}
                for image in requete.images]
            if requete.utilisateur:
                contenu.append({"type": "text", "text": requete.utilisateur})
        else:
            contenu = requete.utilisateur
        reglages: dict = {"effort": EFFORT_REFLEXION if requete.raisonnement
                          else EFFORT_EXTRACTION}
        if requete.schema is not None:
            adaptation = schema_pour_api(requete.schema)
            if adaptation.schema is not None:
                reglages["format"] = {"type": "json_schema", "schema": adaptation.schema}
        corps = {
            "model": self.modele,
            "max_tokens": max(1, int(requete.max_jetons)) + MARGE_REFLEXION,
            "messages": [{"role": "user", "content": contenu}],
            "output_config": reglages,
        }
        if requete.systeme:
            corps["system"] = requete.systeme
        return corps

    def completer(self, requete: RequeteIA) -> ReponseIA:
        corps = self.parametres(requete)
        module = self._module()
        client = self._client(module)
        debut = time.monotonic()
        try:
            message = client.messages.create(**corps)
        except Exception as exc:  # erreurs typées de la bibliothèque : voir traduire_erreur
            erreur = traduire_erreur(module, exc)
            logger.info("assistant modèle payant : échec (%s, statut %s)", type(exc).__name__,
                        getattr(exc, "status_code", "-"))
            raise erreur from None
        duree_ms = int((time.monotonic() - debut) * 1000)
        return self._lire(message, requete, duree_ms)

    def _lire(self, message, requete: RequeteIA, duree_ms: int) -> ReponseIA:
        usage = getattr(message, "usage", None)
        entree = _entier(getattr(usage, "input_tokens", None))
        sortie = _entier(getattr(usage, "output_tokens", None))
        # La raison de l'arrêt se lit AVANT le contenu.
        arret = getattr(message, "stop_reason", None)
        if arret == "refusal":
            raise _avec_jetons(ErreurIADefinitive(
                "Le modèle payant a refusé de traiter cette demande."), entree, sortie)
        if arret == "max_tokens":
            raise _avec_jetons(ReponseIAInvalide(
                "La réponse du modèle payant a été coupée avant la fin."), entree, sortie)
        if arret not in ("end_turn", "stop_sequence"):
            raise _avec_jetons(ReponseIAInvalide(
                "Le modèle payant n'a pas terminé sa réponse."), entree, sortie)
        # Le contenu est une liste de blocs : seuls les blocs de texte comptent.
        morceaux = [getattr(bloc, "text", None) for bloc in (getattr(message, "content", None)
                                                              or ())
                    if getattr(bloc, "type", None) == "text"]
        texte = "".join(m for m in morceaux if isinstance(m, str))
        try:
            donnees = _interpreter_contenu(texte, requete.schema)
        except ReponseIAInvalide as exc:
            raise _avec_jetons(exc, entree, sortie)
        modele = getattr(message, "model", None)
        return ReponseIA(texte=texte, donnees=donnees, duree_ms=duree_ms,
                         jetons_entree=entree, jetons_sortie=sortie,
                         modele=modele if isinstance(modele, str) and modele else self.modele,
                         simule=False, payant=True)


@dataclass
class ClientIARepli:
    """« Maison d'abord, payant si l'ordinateur de la maison ne répond pas. »

    Seul un ordinateur injoignable (IAInjoignable) fait passer au modèle payant ; une
    réponse de travers du modèle de la maison suit les règles habituelles (nouvel essai).
    `payant` vaut None quand le modèle payant n'est pas prêt (bibliothèque ou clé absente) :
    la demande attend alors comme d'habitude. `essayer_maison` faux : directement le payant
    (ordinateur de la maison hors de ses heures, ou injoignable il y a peu).
    Après un appel, `maison_injoignable` dit si la maison n'a pas répondu."""

    maison: object
    payant: ClientIAClaude | None
    essayer_maison: bool = True
    maison_injoignable: bool = field(default=False, init=False)

    simule = False

    def modeles(self) -> list[str]:
        return self.maison.modeles()

    def completer(self, requete: RequeteIA) -> ReponseIA:
        self.maison_injoignable = False
        if self.essayer_maison or self.payant is None:
            try:
                return self.maison.completer(requete)
            except IAInjoignable:
                self.maison_injoignable = True
                if self.payant is None:
                    raise
        return self.payant.completer(requete)
