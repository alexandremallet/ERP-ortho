"""Connecteur de l'assistant (modèle de langage servi sur le réseau privé de la maison).

Aucun import de Django ici : ce module ne connaît ni la base ni les réglages.

Le serveur visé expose une API compatible OpenAI (LM Studio, par exemple) :
`GET /v1/models` et `POST /v1/chat/completions`.

Règles tenues par ce module (décision de l'utilisateur du 14/11/2026, brief §1 et §10) :

- **Les données ne quittent jamais le réseau privé.** L'adresse du serveur doit être en
  `http` ou `https`, sans identifiants, et son hôte une adresse de bouclage, privée
  (10/8, 172.16/12, 192.168/16, fc00::/7) ou de lien local. Un nom d'hôte est résolu
  et TOUTES ses adresses doivent être autorisées. Le contrôle est refait à CHAQUE
  connexion, sur les adresses réellement utilisées (un nom qui changerait d'adresse
  entre le réglage et l'appel est refusé). Aucun réglage ne le contourne.
- Pas de redirection suivie (on parle à `http.client` directement), pas de proxy du
  système (idem).
- Les messages d'erreur sont en français simple et ne reprennent jamais ni le texte
  envoyé, ni la réponse du serveur. Rien de ce qui est envoyé ou reçu n'est journalisé.
"""
from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

logger = logging.getLogger("ortho.assistant.connecteur")

TYPES_IMAGES = ("image/png", "image/jpeg", "image/webp")
TAILLE_MAX_IMAGE = 8 * 1024 * 1024  # 8 Mo
TAILLE_MAX_REPONSE = 16 * 1024 * 1024
DELAI_CONNEXION_MAX_S = 10.0  # un ordinateur absent du réseau ne bloque pas 3 minutes

MESSAGE_ADRESSE_REFUSEE = ("Adresse refusée : l'assistant ne parle qu'à un ordinateur de "
                           "votre réseau (maison ou cabinet).")


# --- Objets échangés ---------------------------------------------------------------


@dataclass(frozen=True)
class ImageIA:
    contenu: bytes
    type_mime: str  # image/png, image/jpeg, image/webp

    def __post_init__(self):
        if self.type_mime not in TYPES_IMAGES:
            raise ErreurIA("Format d'image non pris en charge par l'assistant "
                           "(PNG, JPEG ou WebP seulement).")

    def url_de_donnees(self) -> str:
        return f"data:{self.type_mime};base64," + base64.b64encode(self.contenu).decode("ascii")


@dataclass(frozen=True)
class RequeteIA:
    systeme: str
    utilisateur: str
    images: tuple[ImageIA, ...] = ()
    schema: dict | None = None  # schéma JSON de la réponse attendue (objet) ; None = texte libre
    max_jetons: int = 800
    raisonnement: bool = False  # False → "reasoning_effort": "none"
    # Remplis par apps.assistant.services avant l'appel (ne partent pas vers le serveur) :
    # code de la compétence et identifiant de la demande, utiles aux clients simulés.
    competence: str = ""
    demande_id: int | None = None


@dataclass(frozen=True)
class ReponseIA:
    texte: str
    donnees: dict | None
    duree_ms: int
    jetons_entree: int | None
    jetons_sortie: int | None
    modele: str
    simule: bool
    # Vrai si la réponse vient du modèle payant (connecteurs.ia_claude) : ses jetons sont
    # comptés pour le suivi du coût (apps.assistant.services).
    payant: bool = False


class ErreurIA(Exception):
    """Erreur de l'assistant ; le message est en français simple et peut s'afficher."""


class IAInjoignable(ErreurIA):
    """Réseau absent, délai dépassé, serveur éteint : on réessaiera plus tard."""


class ErreurIADefinitive(ErreurIA):
    """Refaire la même demande ne changerait rien (refus du modèle, clé refusée, modèle
    inconnu…) : la demande passe tout de suite « en échec », sans nouvel essai."""


class ReponseIAInvalide(ErreurIA):
    """Réponse illisible, vide, ou qui ne respecte pas le schéma demandé."""


class AdresseIARefusee(ErreurIA):
    """Adresse du serveur hors du réseau privé, ou mal formée."""


@runtime_checkable
class ClientIA(Protocol):
    def completer(self, requete: RequeteIA) -> ReponseIA: ...

    def modeles(self) -> list[str]: ...


# --- Contrôle de l'adresse -----------------------------------------------------------

_RESEAUX_AUTORISES = tuple(ipaddress.ip_network(r) for r in (
    "127.0.0.0/8",      # bouclage
    "10.0.0.0/8",       # privé
    "172.16.0.0/12",    # privé
    "192.168.0.0/16",   # privé
    "169.254.0.0/16",   # lien local
    "::1/128",          # bouclage
    "fc00::/7",         # privé (adresses locales uniques)
    "fe80::/10",        # lien local
))


def adresse_ip_autorisee(adresse: str | ipaddress._BaseAddress) -> bool:
    """Vrai si l'adresse IP est de bouclage, privée ou de lien local."""
    try:
        ip = ipaddress.ip_address(str(adresse).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip.version == reseau.version and ip in reseau for reseau in _RESEAUX_AUTORISES)


def _resoudre(hote: str, port: int) -> list[str]:
    """Adresses IP d'un nom d'hôte (les tests remplacent cette fonction : aucune
    résolution de nom réelle vers l'extérieur pendant les tests)."""
    infos = socket.getaddrinfo(hote, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def adresses_verifiees(hote: str, port: int) -> list[str]:
    """Adresses IP à utiliser pour joindre `hote`, toutes autorisées.

    Lève AdresseIARefusee si une seule adresse est hors du réseau privé ;
    `socket.gaierror` (OSError) si le nom ne se résout pas (hors du réseau de la maison).
    """
    hote = hote.strip("[]")
    try:
        ipaddress.ip_address(hote.split("%", 1)[0])
        adresses = [hote]
    except ValueError:
        adresses = _resoudre(hote, port)
    if not adresses:
        raise socket.gaierror("aucune adresse")
    for adresse in adresses:
        if not adresse_ip_autorisee(adresse):
            raise AdresseIARefusee(MESSAGE_ADRESSE_REFUSEE)
    # Sans doublon, ordre conservé.
    return list(dict.fromkeys(adresses))


@dataclass(frozen=True)
class _Adresse:
    schema: str
    hote: str
    port: int
    chemin: str

    @property
    def url(self) -> str:
        hote = f"[{self.hote}]" if ":" in self.hote else self.hote
        defaut = 443 if self.schema == "https" else 80
        port = "" if self.port == defaut else f":{self.port}"
        return f"{self.schema}://{hote}{port}{self.chemin}"


def _analyser(url: str) -> _Adresse:
    texte = (url or "").strip()
    if not texte:
        raise AdresseIARefusee("Indiquez l'adresse de l'ordinateur où tourne l'assistant "
                               "(exemple : http://192.168.1.134:1234).")
    if any(ord(c) < 33 for c in texte) or "\\" in texte:
        raise AdresseIARefusee("Adresse mal écrite : espaces et caractères spéciaux refusés.")
    morceaux = urlsplit(texte)
    schema = morceaux.scheme.lower()
    if schema not in ("http", "https"):
        raise AdresseIARefusee("Adresse refusée : elle doit commencer par http:// ou https:// "
                               "(exemple : http://192.168.1.134:1234).")
    if "@" in morceaux.netloc or morceaux.username is not None or morceaux.password is not None:
        raise AdresseIARefusee("Adresse refusée : elle ne doit contenir ni nom d'utilisateur "
                               "ni mot de passe.")
    if morceaux.query or morceaux.fragment:
        raise AdresseIARefusee("Adresse refusée : retirez ce qui suit « ? » ou « # ».")
    hote = (morceaux.hostname or "").lower()
    if not hote:
        raise AdresseIARefusee("Adresse mal écrite : le nom ou le numéro de l'ordinateur manque.")
    try:
        port = morceaux.port
    except ValueError as exc:
        raise AdresseIARefusee("Adresse mal écrite : le numéro de port est invalide.") from exc
    if port is None:
        port = 443 if schema == "https" else 80
    if port == 0:
        raise AdresseIARefusee("Adresse mal écrite : le numéro de port est invalide.")
    if not re.fullmatch(r"[a-z0-9.\-:%]+", hote):
        raise AdresseIARefusee("Adresse mal écrite : le nom de l'ordinateur contient des "
                               "caractères refusés.")
    chemin = morceaux.path.rstrip("/")
    if chemin.endswith("/v1"):
        chemin = chemin[: -len("/v1")]
    return _Adresse(schema, hote, port, chemin)


def verifier_adresse(url: str, *, resoudre: bool = True) -> str:
    """Rend l'URL normalisée du serveur, ou lève AdresseIARefusee.

    `resoudre=False` : contrôle de forme seulement (sans résolution de nom) ; le contrôle
    complet est refait à chaque connexion par ClientIALocal.
    """
    adresse = _analyser(url)
    hote = adresse.hote
    try:
        ipaddress.ip_address(hote.split("%", 1)[0])
        est_ip = True
    except ValueError:
        est_ip = False
    if est_ip:
        if not adresse_ip_autorisee(hote):
            raise AdresseIARefusee(MESSAGE_ADRESSE_REFUSEE)
    elif resoudre:
        try:
            adresses_verifiees(hote, adresse.port)
        except OSError as exc:
            raise AdresseIARefusee(
                "Adresse refusée : ce nom d'ordinateur est introuvable sur le réseau. "
                "Essayez plutôt son numéro (exemple : http://192.168.1.134:1234).") from exc
    return adresse.url


# --- Validation d'un schéma JSON (sous-ensemble) --------------------------------------

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool))
    or (isinstance(v, float) and v.is_integer()),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def valider_schema(donnees, schema: dict, chemin: str = "réponse") -> list[str]:
    """Rend la liste des écarts entre `donnees` et `schema` (vide si conforme).

    Sous-ensemble pris en charge : type (un nom ou une liste), required, properties,
    additionalProperties (false ou un schéma), items, enum, minItems, maxItems,
    minLength, maxLength. Les autres mots-clés sont ignorés.
    """
    ecarts: list[str] = []
    if not isinstance(schema, dict):
        return ecarts
    types = schema.get("type")
    if types is not None:
        liste = [types] if isinstance(types, str) else list(types)
        inconnus = [t for t in liste if t not in _TYPES]
        if inconnus:
            return [f"{chemin} : type inconnu dans le schéma ({', '.join(map(str, inconnus))})"]
        if not any(_TYPES[t](donnees) for t in liste):
            return [f"{chemin} : type attendu {' ou '.join(liste)}"]
    if "enum" in schema and donnees not in schema["enum"]:
        ecarts.append(f"{chemin} : valeur hors de la liste permise")
    if isinstance(donnees, str):
        if "minLength" in schema and len(donnees) < schema["minLength"]:
            ecarts.append(f"{chemin} : texte trop court")
        if "maxLength" in schema and len(donnees) > schema["maxLength"]:
            ecarts.append(f"{chemin} : texte trop long")
    if isinstance(donnees, list):
        if "minItems" in schema and len(donnees) < schema["minItems"]:
            ecarts.append(f"{chemin} : trop peu d'éléments")
        if "maxItems" in schema and len(donnees) > schema["maxItems"]:
            ecarts.append(f"{chemin} : trop d'éléments")
        if isinstance(schema.get("items"), dict):
            for rang, element in enumerate(donnees):
                ecarts += valider_schema(element, schema["items"], f"{chemin}[{rang}]")
    if isinstance(donnees, dict):
        proprietes = schema.get("properties") or {}
        for nom in schema.get("required") or ():
            if nom not in donnees:
                ecarts.append(f"{chemin}.{nom} : valeur manquante")
        supplementaires = schema.get("additionalProperties", True)
        for nom, valeur in donnees.items():
            if nom in proprietes:
                ecarts += valider_schema(valeur, proprietes[nom], f"{chemin}.{nom}")
            elif supplementaires is False:
                ecarts.append(f"{chemin}.{nom} : champ non prévu")
            elif isinstance(supplementaires, dict):
                ecarts += valider_schema(valeur, supplementaires, f"{chemin}.{nom}")
    return ecarts


_BARRIERE = re.compile(r"```(?:json|JSON)?\s*(.*?)\s*```", re.DOTALL)


def extraire_json(texte: str):
    """Objet JSON contenu dans la réponse, barrières ```json … ``` tolérées.

    Lève ReponseIAInvalide si rien de lisible.
    """
    texte = (texte or "").strip()
    candidats = [texte]
    trouve = _BARRIERE.search(texte)
    if trouve:
        candidats.insert(0, trouve.group(1))
    debut, fin = texte.find("{"), texte.rfind("}")
    if 0 <= debut < fin:
        candidats.append(texte[debut:fin + 1])
    for candidat in candidats:
        try:
            return json.loads(candidat)
        except (ValueError, RecursionError):
            continue
    raise ReponseIAInvalide("La réponse de l'assistant est illisible.")


def _interpreter_contenu(texte: str, schema: dict | None) -> dict | None:
    if not (texte or "").strip():
        raise ReponseIAInvalide("L'assistant n'a rien répondu.")
    if schema is None:
        return None
    donnees = extraire_json(texte)
    ecarts = valider_schema(donnees, schema)
    if ecarts:
        # Les écarts ne citent que des noms de champs du schéma, jamais de valeur.
        raise ReponseIAInvalide("La réponse de l'assistant ne suit pas la forme attendue ("
                                + "; ".join(ecarts[:5]) + ").")
    return donnees


# --- Client réel ---------------------------------------------------------------------


class _ConnexionHttp(http.client.HTTPConnection):
    """Connexion qui vérifie, au moment même de se connecter, chaque adresse utilisée."""

    def __init__(self, *args, delai_connexion: float, **kwargs):
        super().__init__(*args, **kwargs)
        self._delai_connexion = delai_connexion
        self._create_connection = self._connecter_verifie

    def _connecter_verifie(self, adresse, timeout=None, source_address=None):
        hote, port = adresse
        derniere = None
        for ip in adresses_verifiees(hote, port):
            try:
                sock = socket.create_connection(
                    (ip, port), timeout=min(self._delai_connexion, timeout or self._delai_connexion))
            except OSError as erreur:
                derniere = erreur
                continue
            sock.settimeout(timeout)
            return sock
        raise derniere or OSError("connexion impossible")


class _ConnexionHttps(http.client.HTTPSConnection):
    def __init__(self, *args, delai_connexion: float, **kwargs):
        super().__init__(*args, **kwargs)
        self._delai_connexion = delai_connexion
        self._create_connection = self._connecter_verifie

    _connecter_verifie = _ConnexionHttp._connecter_verifie


def _message_http(statut: int) -> ErreurIA:
    if statut in (502, 503, 504):
        return IAInjoignable(f"Le serveur de l'assistant n'est pas prêt (erreur {statut}) : "
                             "nouvel essai plus tard.")
    if statut == 404:
        return ErreurIA("Le serveur de l'assistant ne connaît pas cette demande (erreur 404) : "
                        "vérifiez l'adresse et le modèle choisis.")
    if 400 <= statut < 500:
        return ErreurIA(f"Le serveur de l'assistant a refusé la demande (erreur {statut}).")
    return ErreurIA(f"Le serveur de l'assistant a rencontré un problème (erreur {statut}).")


class ClientIALocal:
    """Client du serveur de l'assistant sur le réseau privé (API compatible OpenAI)."""

    simule = False

    def __init__(self, url: str, modele: str, delai_s: float = 600, modele_images: str = ""):
        self._adresse = _analyser(verifier_adresse(url, resoudre=False))
        self.url = self._adresse.url
        self.modele = (modele or "").strip()
        self.modele_images = (modele_images or "").strip()
        self.delai_s = float(delai_s)

    # --- Transport ---
    def _requete_http(self, methode: str, chemin: str, corps: bytes | None = None) -> dict:
        classe = _ConnexionHttps if self._adresse.schema == "https" else _ConnexionHttp
        options = {"timeout": self.delai_s,
                   "delai_connexion": min(DELAI_CONNEXION_MAX_S, self.delai_s)}
        if classe is _ConnexionHttps:
            options["context"] = ssl.create_default_context()
        connexion = classe(self._adresse.hote, self._adresse.port, **options)
        entetes = {"Accept": "application/json", "User-Agent": "assistant-local"}
        if corps is not None:
            entetes["Content-Type"] = "application/json"
        try:
            connexion.request(methode, self._adresse.chemin + chemin, body=corps, headers=entetes)
            reponse = connexion.getresponse()
            statut = reponse.status
            if 300 <= statut < 400:
                raise ErreurIA("Le serveur de l'assistant a demandé une redirection : refusée "
                               "par sécurité. Vérifiez l'adresse.")
            if statut >= 400:
                raise _message_http(statut)
            brut = reponse.read(TAILLE_MAX_REPONSE + 1)
        except ErreurIA:
            raise
        except ssl.SSLError as exc:
            raise ErreurIA("La connexion sécurisée avec le serveur de l'assistant a échoué "
                           "(certificat refusé).") from exc
        except TimeoutError as exc:
            raise IAInjoignable("L'assistant n'a pas répondu à temps : nouvel essai plus "
                                "tard.") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise IAInjoignable("L'assistant est injoignable : il reprendra au retour sur le "
                                "réseau de la maison.") from exc
        finally:
            connexion.close()
        if len(brut) > TAILLE_MAX_REPONSE:
            raise ReponseIAInvalide("La réponse de l'assistant est trop longue.")
        try:
            donnees = json.loads(brut.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ReponseIAInvalide("La réponse du serveur de l'assistant est illisible.") from exc
        if not isinstance(donnees, dict):
            raise ReponseIAInvalide("La réponse du serveur de l'assistant est illisible.")
        return donnees

    # --- API ---
    def modeles(self) -> list[str]:
        donnees = self._requete_http("GET", "/v1/models")
        liste = donnees.get("data")
        if not isinstance(liste, list):
            raise ReponseIAInvalide("Le serveur n'a pas donné la liste de ses modèles.")
        return [str(m["id"]) for m in liste if isinstance(m, dict) and m.get("id")]

    def corps(self, requete: RequeteIA) -> dict:
        """Corps JSON envoyé au serveur (sans l'envoyer) ; testable."""
        for image in requete.images:
            if len(image.contenu) > TAILLE_MAX_IMAGE:
                raise ErreurIA("Image trop lourde pour l'assistant (8 Mo au plus) : "
                               "réduisez-la ou recadrez-la.")
        modele = self.modele_images if (requete.images and self.modele_images) else self.modele
        if not modele:
            raise ErreurIA("Aucun modèle choisi : ouvrez l'écran Assistant et testez la "
                           "connexion pour en choisir un.")
        if requete.images:
            contenu = [{"type": "text", "text": requete.utilisateur}] + [
                {"type": "image_url", "image_url": {"url": image.url_de_donnees()}}
                for image in requete.images]
        else:
            contenu = requete.utilisateur
        corps = {
            "model": modele,
            "messages": [{"role": "system", "content": requete.systeme},
                         {"role": "user", "content": contenu}],
            "temperature": 0,
            "max_tokens": int(requete.max_jetons),
            "stream": False,
        }
        if not requete.raisonnement:
            corps["reasoning_effort"] = "none"
        if requete.schema is not None:
            corps["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "reponse", "strict": True, "schema": requete.schema},
            }
        return corps

    def completer(self, requete: RequeteIA) -> ReponseIA:
        corps = json.dumps(self.corps(requete), ensure_ascii=False).encode("utf-8")
        debut = time.monotonic()
        donnees = self._requete_http("POST", "/v1/chat/completions", corps)
        duree_ms = int((time.monotonic() - debut) * 1000)
        try:
            message = donnees["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ReponseIAInvalide("L'assistant n'a rien répondu.") from exc
        texte = message.get("content") if isinstance(message, dict) else None
        if not isinstance(texte, str):
            texte = ""
        resultat = _interpreter_contenu(texte, requete.schema)
        usage = donnees.get("usage") if isinstance(donnees.get("usage"), dict) else {}
        return ReponseIA(
            texte=texte,
            donnees=resultat,
            duree_ms=duree_ms,
            jetons_entree=usage.get("prompt_tokens"),
            jetons_sortie=usage.get("completion_tokens"),
            modele=str(donnees.get("model") or self.modele),
            simule=False,
        )


# --- Client simulé (tests, démonstration) ------------------------------------------------


@dataclass
class ClientIASimule:
    """Client sans réseau : rend la réponse donnée (texte, dictionnaire ou fonction de la
    requête). Garde les requêtes reçues dans `requetes` pour les tests.

    Une réponse dictionnaire est vérifiée contre le schéma de la requête, comme une vraie.
    Une fonction peut lever une ErreurIA (IAInjoignable…) pour simuler une panne.
    """

    reponses: Callable[[RequeteIA], dict | str] | dict | str = ""
    liste_modeles: list[str] = field(default_factory=lambda: ["modele-simule"])
    requetes: list[RequeteIA] = field(default_factory=list)

    simule = True

    def modeles(self) -> list[str]:
        return list(self.liste_modeles)

    def completer(self, requete: RequeteIA) -> ReponseIA:
        self.requetes.append(requete)
        debut = time.monotonic()
        reponse = self.reponses(requete) if callable(self.reponses) else self.reponses
        if isinstance(reponse, ReponseIA):
            return reponse
        if isinstance(reponse, dict):
            texte = json.dumps(reponse, ensure_ascii=False)
        else:
            texte = str(reponse if reponse is not None else "")
        donnees = _interpreter_contenu(texte, requete.schema)
        return ReponseIA(texte=texte, donnees=donnees,
                         duree_ms=int((time.monotonic() - debut) * 1000),
                         jetons_entree=None, jetons_sortie=None, modele="simulé", simule=True)
