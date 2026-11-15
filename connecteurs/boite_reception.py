"""Relève de la boîte de réception du cabinet (décisions D74 et D75 du 15/11/2026).

« L'IA parcourt la boîte mail toutes les 2 h, extrait le vocal et le transcrit. » Ce module
ne fait que LIRE des messages ; il n'envoie rien. Aucun import de Django ici.

- ``MessageRecu`` / ``PieceRecue`` : un message relevé (identifiant stable, expéditeur,
  objet, date, texte, pièces jointes).
- ``ConnecteurBoiteReception.relever(depuis, deja_vus)`` : les messages reçus depuis la
  date ``depuis`` (au jour près, comme la recherche IMAP « SINCE »), sauf ceux dont
  l'identifiant est dans ``deja_vus``.
- ``BoiteReceptionSimulee`` : lit les fichiers ``.eml`` déposés dans
  ``<dossier des données>/boite-reception-simulee/`` (tests, démonstration).
- ``BoiteReceptionImap`` : IMAP sur TLS, en LECTURE SEULE (dossier ouvert par EXAMINE,
  ``BODY.PEEK`` : rien n'est marqué comme lu, supprimé ni déplacé), hôte validé comme pour
  l'envoi (``connecteurs.smtp``), mot de passe fourni par une fonction (lu dans le coffre de
  Windows par l'appelant ; jamais gardé, jamais journalisé), taille des messages et des
  pièces bornée. Aucun fournisseur réel n'est encore branché (voir ``registre``).
- Recherche des renseignements d'un établissement (« elle crée la fiche de l'EHPAD,
  cherche les renseignements ») : interface ``rechercher_etablissement(nom, commune)``,
  simulée seulement ; hors simulation, rien n'est cherché (aucun appel réseau).

Journal technique : nombres et codes seulement ; jamais une adresse, un objet, un texte.
"""
from __future__ import annotations

import hashlib
import html
import imaplib
import logging
import re
import socket
import ssl
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from .base import ErreurConnecteur, ErreurReseau

logger = logging.getLogger("ortho.boite")

SOUS_DOSSIER_SIMULE = "boite-reception-simulee"
SOUS_DOSSIER_TRANSCRIPTIONS = "transcriptions"

# DÉCISION PROVISOIRE : bornes de taille. Un message vocal de quelques minutes en MP3 pèse
# moins de 5 Mo ; une photo d'ordonnance moins de 10 Mo.
TAILLE_PIECE_MAX = 15 * 1024 * 1024
TAILLE_MESSAGE_MAX = 40 * 1024 * 1024
PIECES_MAX = 10
LONGUEUR_TEXTE_MAX = 20000
LONGUEUR_IDENTIFIANT_MAX = 200
MESSAGES_PAR_RELEVE_MAX = 200

_CONTROLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BALISES = re.compile(r"<[^>]+>")
_BLOCS_INVISIBLES = re.compile(r"<(script|style|head)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_SAUTS = re.compile(r"<\s*(br|/p|/div|/li|/tr|/h\d)\b[^>]*>", re.IGNORECASE)


# --- Types ------------------------------------------------------------------------------


@dataclass(frozen=True)
class PieceRecue:
    nom: str
    type_mime: str
    contenu: bytes

    @property
    def taille(self) -> int:
        return len(self.contenu)

    def __repr__(self) -> str:  # jamais le contenu
        return f"PieceRecue(type={self.type_mime!r}, taille={self.taille})"


@dataclass(frozen=True)
class MessageRecu:
    """Un message relevé. ``identifiant`` : stable d'une relève à l'autre (Message-ID, ou
    empreinte du message entier) ; sert à ne jamais l'enregistrer deux fois."""

    identifiant: str
    expediteur_nom: str
    expediteur_adresse: str
    objet: str
    date: datetime | None
    texte: str
    pieces: tuple[PieceRecue, ...] = ()
    # Pièces écartées (trop lourdes, trop nombreuses) : leur nom seulement.
    pieces_ecartees: tuple[str, ...] = ()

    def __repr__(self) -> str:  # jamais l'expéditeur, l'objet ni le texte
        return (f"MessageRecu(identifiant={self.identifiant[:12]!r}…, "
                f"pieces={len(self.pieces)})")


@runtime_checkable
class ConnecteurBoiteReception(Protocol):
    simule: bool

    def relever(self, depuis: datetime | None,
                deja_vus: Collection[str]) -> list[MessageRecu]:
        """Messages reçus depuis ``depuis`` (au jour près), sauf ``deja_vus``. Ne modifie
        rien dans la boîte. Lève ErreurReseau (injoignable) ou ErreurConnecteur (refus)."""
        ...


# --- Lecture d'un message ---------------------------------------------------------------


def _propre(texte: str, longueur: int) -> str:
    """Une ligne, sans caractère de contrôle (rien ne doit pouvoir injecter un en-tête ni
    casser l'affichage)."""
    texte = _CONTROLE.sub("", str(texte or ""))
    return " ".join(texte.split())[:longueur]


def _texte_multiligne(texte: str) -> str:
    texte = _CONTROLE.sub("", str(texte or "")).replace("\r\n", "\n").replace("\r", "\n")
    lignes = [l.rstrip() for l in texte.split("\n")]
    propre = "\n".join(lignes)
    propre = re.sub(r"\n{3,}", "\n\n", propre).strip()
    return propre[:LONGUEUR_TEXTE_MAX]


def html_en_texte(contenu: str) -> str:
    """Texte lisible d'un corps HTML (sans script ni style)."""
    contenu = _BLOCS_INVISIBLES.sub(" ", contenu or "")
    contenu = _SAUTS.sub("\n", contenu)
    contenu = _BALISES.sub(" ", contenu)
    return html.unescape(contenu)


def _identifiant(message: EmailMessage, octets: bytes) -> str:
    brut = str(message.get("Message-ID") or "").strip().strip("<>").strip()
    brut = _propre(brut, 1000)
    if brut and len(brut) <= LONGUEUR_IDENTIFIANT_MAX:
        return f"mid:{brut}"
    if brut:
        return "mid-sha:" + hashlib.sha256(brut.encode("utf-8", "replace")).hexdigest()
    return "sha:" + hashlib.sha256(octets).hexdigest()


def _date(message: EmailMessage) -> datetime | None:
    valeur = message.get("Date")
    if not valeur:
        return None
    try:
        lue = parsedate_to_datetime(str(valeur))
    except (TypeError, ValueError, IndexError):
        return None
    if lue is None:
        return None
    if lue.tzinfo is None:
        lue = lue.replace(tzinfo=timezone.utc)
    return lue


def _expediteur(message: EmailMessage) -> tuple[str, str]:
    try:
        adresses = getaddresses([str(message.get("From") or "")])
    except Exception:  # en-tête mal formé : expéditeur inconnu
        return "", ""
    for nom, adresse in adresses:
        adresse = _propre(adresse, 254).lower()
        if "@" in adresse:
            return _propre(nom, 200), adresse
    return "", ""


def _corps(message: EmailMessage) -> str:
    try:
        partie = message.get_body(preferencelist=("plain", "html"))
    except Exception:
        partie = None
    if partie is None:
        return ""
    try:
        contenu = partie.get_content()
    except Exception:  # jeu de caractères inconnu, encodage cassé
        charge = partie.get_payload(decode=True) or b""
        contenu = charge.decode("utf-8", errors="replace")
    if not isinstance(contenu, str):
        return ""
    if partie.get_content_subtype() == "html":
        contenu = html_en_texte(contenu)
    return _texte_multiligne(contenu)


def _decoration(partie) -> bool:
    """Image de mise en page d'un e-mail (logo de signature, affichée dans le corps) : ce
    n'est pas une pièce jointe."""
    disposition = (partie.get_content_disposition() or "").lower()
    return (disposition == "inline" and partie.get_content_maintype() == "image"
            and bool(partie.get("Content-ID")) and not partie.get_filename())


def _pieces(message: EmailMessage) -> tuple[tuple[PieceRecue, ...], tuple[str, ...]]:
    pieces, ecartees = [], []
    try:
        candidates = list(message.iter_attachments())
    except Exception:
        candidates = []
    for rang, partie in enumerate(candidates, start=1):
        if partie.is_multipart() or _decoration(partie):
            continue
        nom = _propre(partie.get_filename() or f"piece-{rang}", 150) or f"piece-{rang}"
        nom = nom.replace("/", "_").replace("\\", "_")
        try:
            contenu = partie.get_payload(decode=True) or b""
        except Exception:
            contenu = b""
        if not contenu:
            continue
        if len(contenu) > TAILLE_PIECE_MAX or len(pieces) >= PIECES_MAX:
            ecartees.append(nom)
            continue
        type_mime = _propre(partie.get_content_type(), 100).lower() or "application/octet-stream"
        pieces.append(PieceRecue(nom=nom, type_mime=type_mime, contenu=bytes(contenu)))
    return tuple(pieces), tuple(ecartees)


def lire_message(octets: bytes) -> MessageRecu:
    """Un message au format .eml (RFC 5322) → MessageRecu. Ne lève pas : un message mal
    formé donne un message presque vide (son identifiant reste stable)."""
    message = BytesParser(policy=policy.default).parsebytes(octets)
    nom, adresse = _expediteur(message)
    try:
        objet = _propre(str(message.get("Subject") or ""), 300)
    except Exception:
        objet = ""
    pieces, ecartees = _pieces(message)
    return MessageRecu(identifiant=_identifiant(message, octets), expediteur_nom=nom,
                       expediteur_adresse=adresse, objet=objet, date=_date(message),
                       texte=_corps(message), pieces=pieces, pieces_ecartees=ecartees)


def _avant(date_message: datetime | None, depuis: datetime | None) -> bool:
    """Vrai si le message est d'un jour antérieur à ``depuis`` (comparaison au jour près,
    comme « SINCE » en IMAP). Un message sans date n'est jamais écarté."""
    if depuis is None or date_message is None:
        return False
    return date_message.astimezone(timezone.utc).date() < depuis.astimezone(timezone.utc).date()


# --- Simulation -------------------------------------------------------------------------


def dossier_simule(dossier_donnees: Path) -> Path:
    return Path(dossier_donnees) / SOUS_DOSSIER_SIMULE


class BoiteReceptionSimulee:
    """Lit les ``.eml`` déposés dans ``<dossier des données>/boite-reception-simulee/``
    (ordre des noms de fichier). Ne modifie ni ne supprime rien. ``hors_ligne = True``
    simule une boîte injoignable, ``refuser = True`` un refus (mot de passe…)."""

    simule = True

    def __init__(self, dossier_donnees: Path):
        self.dossier = dossier_simule(dossier_donnees)
        self.hors_ligne = False
        self.refuser = False
        self.releves = 0

    def relever(self, depuis: datetime | None,
                deja_vus: Collection[str]) -> list[MessageRecu]:
        if self.hors_ligne:
            raise ErreurReseau("Simulation : boîte de réception injoignable.")
        if self.refuser:
            raise ErreurConnecteur("Simulation : connexion à la boîte refusée.")
        self.releves += 1
        if not self.dossier.is_dir():
            return []
        vus = set(deja_vus)
        messages = []
        for chemin in sorted(self.dossier.glob("*.eml")):
            if not chemin.is_file() or chemin.stat().st_size > TAILLE_MESSAGE_MAX:
                continue
            message = lire_message(chemin.read_bytes())
            if message.identifiant in vus or _avant(message.date, depuis):
                continue
            vus.add(message.identifiant)
            messages.append(message)
            if len(messages) >= MESSAGES_PAR_RELEVE_MAX:
                break
        logger.info("boite simulee releve messages=%d", len(messages))
        return messages


# --- IMAP réel, en lecture seule ---------------------------------------------------------

# Seules commandes IMAP permises (avec LOGIN, EXAMINE et LOGOUT, passées à part).
COMMANDES_UID_PERMISES = ("SEARCH", "FETCH")
_MOIS_IMAP = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
              "Dec")
_TAILLE = re.compile(rb"RFC822\.SIZE (\d+)")


class LectureSeuleViolee(ErreurConnecteur):
    """Une commande qui modifierait la boîte a été refusée avant d'être émise."""


def _date_imap(depuis: datetime) -> str:
    jour = depuis.astimezone(timezone.utc).date()
    return f"{jour.day:02d}-{_MOIS_IMAP[jour.month - 1]}-{jour.year}"


def controler_commande(commande: str, articles: str = "") -> None:
    """Refuse toute commande qui pourrait modifier la boîte : seulement SEARCH et FETCH, et
    un FETCH ne lit le contenu que par BODY.PEEK (RFC822 et BODY[…] marquent « lu »)."""
    commande = (commande or "").upper()
    if commande not in COMMANDES_UID_PERMISES:
        raise LectureSeuleViolee(f"Commande IMAP refusée (lecture seule) : {commande}.")
    if commande == "FETCH":
        sans_peek = re.sub(r"BODY\.PEEK\[", "", articles.upper())
        if "BODY[" in sans_peek or re.search(r"\bRFC822(?!\.SIZE|\.HEADER)\b", sans_peek) \
                or "RFC822.TEXT" in sans_peek:
            raise LectureSeuleViolee("Lecture IMAP refusée : elle marquerait le message comme lu.")


def _traduire_imap(erreur: BaseException) -> ErreurReseau | ErreurConnecteur:
    """Erreur IMAP → erreur de connecteur, en français, sans le texte du serveur."""
    if isinstance(erreur, (ErreurReseau, ErreurConnecteur)):
        return erreur
    if isinstance(erreur, ssl.SSLCertVerificationError):
        return ErreurConnecteur("Certificat du serveur de messagerie non vérifié : connexion "
                                "refusée pour protéger les données.")
    if isinstance(erreur, (socket.gaierror, ConnectionError, TimeoutError, ssl.SSLEOFError)):
        return ErreurReseau("Boîte de réception injoignable : nouvel essai à la prochaine "
                            "relève.")
    if isinstance(erreur, imaplib.IMAP4.abort):
        return ErreurReseau("Connexion à la boîte de réception interrompue : nouvel essai à "
                            "la prochaine relève.")
    if isinstance(erreur, imaplib.IMAP4.error):
        return ErreurConnecteur("La boîte de réception a refusé la connexion : vérifiez "
                                "l'identifiant et le mot de passe d'application.")
    if isinstance(erreur, OSError):
        return ErreurReseau("Réseau indisponible : nouvel essai à la prochaine relève.")
    return ErreurConnecteur("Erreur inattendue pendant la relève de la boîte.")


class BoiteReceptionImap:
    """Relève IMAP sur TLS (port 993), en lecture seule. ``ouvrir`` : fabrique de la
    connexion (``imaplib.IMAP4_SSL`` par défaut ; les tests injectent un faux objet).
    ``mot_de_passe`` : fonction sans argument appelée au moment de la connexion."""

    simule = False

    def __init__(self, *, hote: str, identifiant: str, mot_de_passe: Callable[[], str],
                 port: int = 993, dossier: str = "INBOX", delai_s: float = 60,
                 autorites: str | Path | None = None,
                 ouvrir: Callable | None = None):
        from .smtp import contexte_tls, valider_hote
        from .base import sans_retour_a_la_ligne

        self.hote = valider_hote(hote)
        if not 1 <= int(port) <= 65535:
            raise ValueError("Port du serveur de messagerie invalide.")
        self.port = int(port)
        self.identifiant = sans_retour_a_la_ligne(identifiant or "", "identifiant").strip()
        if not self.identifiant:
            raise ValueError("Identifiant de la boîte de réception manquant.")
        if not callable(mot_de_passe):
            raise ValueError("Le mot de passe se fournit par une fonction (coffre de Windows).")
        self._mot_de_passe = mot_de_passe
        self.dossier = sans_retour_a_la_ligne(dossier or "INBOX", "dossier").strip() or "INBOX"
        self.delai_s = float(delai_s)
        self._contexte = contexte_tls(autorites)
        self._ouvrir = ouvrir

    def __repr__(self) -> str:  # jamais le mot de passe ni l'identifiant
        return f"BoiteReceptionImap(hote={self.hote!r}, port={self.port})"

    def _connecter(self):
        if self._ouvrir is not None:
            return self._ouvrir(self.hote, self.port, self._contexte, self.delai_s)
        return imaplib.IMAP4_SSL(self.hote, self.port, ssl_context=self._contexte,
                                 timeout=self.delai_s)

    @staticmethod
    def _uid(imap, commande: str, *arguments: str):
        controler_commande(commande, " ".join(a for a in arguments if isinstance(a, str)))
        statut, donnees = imap.uid(commande, *arguments)
        if statut != "OK":
            raise ErreurConnecteur("La boîte de réception a refusé la lecture.")
        return donnees

    @staticmethod
    def _octets(donnees) -> bytes | None:
        for element in donnees or ():
            if isinstance(element, tuple) and len(element) >= 2 and isinstance(element[1], bytes):
                return element[1]
        return None

    @staticmethod
    def _entete(donnees) -> bytes:
        for element in donnees or ():
            if isinstance(element, tuple) and element and isinstance(element[0], bytes):
                return element[0]
        return b""

    def relever(self, depuis: datetime | None,
                deja_vus: Collection[str]) -> list[MessageRecu]:
        vus = set(deja_vus)
        imap = None
        messages: list[MessageRecu] = []
        try:
            imap = self._connecter()
            imap.login(self.identifiant, self._mot_de_passe())
            statut, _ = imap.select(self.dossier, readonly=True)  # EXAMINE : lecture seule
            if statut != "OK":
                raise ErreurConnecteur("Dossier de la boîte de réception introuvable.")
            criteres = ("SINCE", _date_imap(depuis)) if depuis is not None else ("ALL",)
            donnees = self._uid(imap, "SEARCH", *criteres)
            uids = [u for u in (donnees[0] or b"").split() if u.isdigit()] if donnees else []
            for uid in uids[-MESSAGES_PAR_RELEVE_MAX:]:
                uid_texte = uid.decode("ascii")
                entete = self._uid(imap, "FETCH", uid_texte,
                                   "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                taille = _TAILLE.search(self._entete(entete))
                octets_entete = self._octets(entete) or b""
                identifiant = _identifiant(
                    BytesParser(policy=policy.default).parsebytes(octets_entete), octets_entete)
                if identifiant.startswith("sha:"):  # pas de Message-ID : identifiant IMAP
                    identifiant = f"imap:{self.dossier}:{uid_texte}"
                if identifiant in vus:
                    continue
                if taille is not None and int(taille.group(1)) > TAILLE_MESSAGE_MAX:
                    corps = self._uid(imap, "FETCH", uid_texte, "(BODY.PEEK[HEADER])")
                    lu = lire_message(self._octets(corps) or b"")
                    lu = MessageRecu(identifiant=identifiant, expediteur_nom=lu.expediteur_nom,
                                     expediteur_adresse=lu.expediteur_adresse, objet=lu.objet,
                                     date=lu.date, texte="", pieces=(),
                                     pieces_ecartees=("message trop volumineux",))
                else:
                    corps = self._uid(imap, "FETCH", uid_texte, "(BODY.PEEK[])")
                    lu = lire_message(self._octets(corps) or b"")
                    if not lu.identifiant.startswith("mid"):
                        lu = replace(lu, identifiant=identifiant)
                if lu.identifiant in vus:
                    continue
                vus.add(lu.identifiant)
                messages.append(lu)
        except Exception as erreur:
            traduite = _traduire_imap(erreur)
            logger.info("boite imap releve hote=%s issue=%s", self.hote,
                        "reseau" if isinstance(traduite, ErreurReseau) else "refus")
            raise traduite from None
        finally:
            if imap is not None:
                try:
                    imap.logout()  # ni CLOSE ni EXPUNGE : rien n'est effacé
                except Exception:
                    pass
        logger.info("boite imap releve hote=%s messages=%d", self.hote, len(messages))
        return messages


# --- Renseignements d'un établissement (D75 « cherche les renseignements ») --------------


@dataclass(frozen=True)
class RenseignementsEtablissement:
    """Ce qu'une recherche a trouvé ; tout est PROPOSÉ à l'utilisateur, jamais écrit
    d'office dans la fiche."""

    adresse: str = ""
    code_postal: str = ""
    ville: str = ""
    telephone: str = ""
    email: str = ""
    source: str = ""

    @property
    def vide(self) -> bool:
        return not any((self.adresse, self.code_postal, self.ville, self.telephone, self.email))


@runtime_checkable
class ConnecteurRechercheEtablissement(Protocol):
    simule: bool

    def rechercher_etablissement(self, nom: str,
                                 commune: str = "") -> RenseignementsEtablissement | None:
        ...


@dataclass
class RechercheEtablissementSimulee:
    """Rend la réponse donnée par le test (dictionnaire nom normalisé → renseignements,
    ou une seule réponse pour tous) ; None sinon. Aucun appel réseau."""

    reponses: dict = field(default_factory=dict)
    reponse: RenseignementsEtablissement | None = None
    demandes: list = field(default_factory=list)
    simule = True

    def rechercher_etablissement(self, nom: str,
                                 commune: str = "") -> RenseignementsEtablissement | None:
        self.demandes.append((nom, commune))
        cle = " ".join(re.sub(r"[^\w]+", " ", (nom or "").casefold()).split())
        return self.reponses.get(cle, self.reponse)


class RechercheEtablissementIndisponible:
    """Hors simulation : aucune recherche (aucune source choisie ; aucun téléchargement)."""

    simule = False

    def rechercher_etablissement(self, nom: str, commune: str = ""):
        return None


__all__ = [
    "PieceRecue", "MessageRecu", "ConnecteurBoiteReception", "lire_message", "html_en_texte",
    "BoiteReceptionSimulee", "BoiteReceptionImap", "LectureSeuleViolee", "controler_commande",
    "dossier_simule", "SOUS_DOSSIER_SIMULE", "SOUS_DOSSIER_TRANSCRIPTIONS",
    "TAILLE_PIECE_MAX", "TAILLE_MESSAGE_MAX",
    "RenseignementsEtablissement", "ConnecteurRechercheEtablissement",
    "RechercheEtablissementSimulee", "RechercheEtablissementIndisponible",
]
