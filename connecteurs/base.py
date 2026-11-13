"""Interfaces des connecteurs sortants (brief §9). Aucun import de Django ici.

Les objets sortants sont des dataclasses gelées : ce qui part est exactement ce qui a
été montré dans l'aperçu et confirmé. Le champ `reference` est une clé d'idempotence
technique (« envoi-<id> ») transmise au prestataire quand il en accepte une ; il ne
contient jamais de donnée de patient.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

CANAUX_MESSAGERIE = ("email", "apicrypt", "mssante")
CANAUX_COURRIER = ("courrier_simple", "recommande_ar")
CANAL_SMS = "sms"

_CODE_POSTAL = re.compile(r"^(\d{5})\s+(\S.*)$")

# Adresse électronique « nue » (addr-spec), ASCII seulement : ni nom affiché, ni virgule,
# ni espace, ni chevron, ni retour à la ligne. # DÉCISION PROVISOIRE : les adresses
# internationalisées (SMTPUTF8) sont refusées ; aucun correspondant du cabinet n'en a.
_PARTIE_LOCALE = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
_ETIQUETTE_DOMAINE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")


def sans_retour_a_la_ligne(valeur: str, libelle: str = "valeur") -> str:
    """Refuse tout retour à la ligne ou caractère de contrôle (injection d'en-têtes)."""
    valeur = valeur or ""
    if _CONTROLE.search(valeur):
        raise ValueError(f"{libelle.capitalize()} : retour à la ligne ou caractère de contrôle "
                         "refusé.")
    return valeur


def valider_adresse_electronique(adresse: str) -> str:
    """Contrôle strict d'une adresse électronique ; la rend, ou lève ValueError.

    Le message d'erreur ne reprend jamais l'adresse (elle peut identifier un patient).
    """
    sans_retour_a_la_ligne(adresse or "", "adresse électronique")  # avant tout strip()
    adresse = (adresse or "").strip()
    if not adresse or len(adresse) > 254 or adresse.count("@") != 1:
        raise ValueError("Adresse électronique invalide.")
    locale, domaine = adresse.split("@")
    if not (1 <= len(locale) <= 64) or not _PARTIE_LOCALE.match(locale):
        raise ValueError("Adresse électronique invalide.")
    etiquettes = domaine.split(".")
    if len(etiquettes) < 2 or not all(_ETIQUETTE_DOMAINE.match(e) for e in etiquettes) \
            or etiquettes[-1].isdigit():
        raise ValueError("Adresse électronique invalide.")
    return adresse


# --- Exceptions -------------------------------------------------------------


class ErreurReseau(Exception):
    """Service injoignable (hors ligne, délai dépassé) : l'envoi attend le retour de la
    connexion et sera réessayé ; il n'est jamais perdu (brief §3)."""


class ErreurConnecteur(Exception):
    """Refus définitif du service (adresse rejetée, document refusé…)."""


class ConnecteurReelIndisponible(Exception):
    """Le mode réel est demandé mais aucun connecteur réel n'existe encore (brief §14)."""


# --- Objets sortants -------------------------------------------------------------


@dataclass(frozen=True)
class AdressePostale:
    """Adresse postale française structurée : destinataire, 1 à 4 lignes, code postal, ville.

    # DÉCISION PROVISOIRE : France seulement (code postal à 5 chiffres) ; l'étranger
    # n'est pas prévu par le brief.
    """

    destinataire: str
    lignes: tuple[str, ...]
    code_postal: str
    ville: str
    pays: str = "FR"

    def __post_init__(self):
        if not self.destinataire.strip():
            raise ValueError("Adresse postale sans destinataire.")
        if not 1 <= len(self.lignes) <= 4 or not all(l.strip() for l in self.lignes):
            raise ValueError("Une adresse postale compte 1 à 4 lignes non vides.")
        if not re.fullmatch(r"\d{5}", self.code_postal):
            raise ValueError("Le code postal compte 5 chiffres.")
        if not self.ville.strip():
            raise ValueError("Adresse postale sans ville.")

    def en_texte(self) -> str:
        return "\n".join((self.destinataire, *self.lignes, f"{self.code_postal} {self.ville}"))

    @classmethod
    def depuis_texte(cls, texte: str) -> "AdressePostale":
        """Relit une adresse écrite par `en_texte` (ou saisie sous la même forme)."""
        lignes = [l.strip() for l in (texte or "").splitlines() if l.strip()]
        if len(lignes) < 3:
            raise ValueError("Adresse postale incomplète : destinataire, voie, code postal et ville.")
        correspondance = _CODE_POSTAL.match(lignes[-1])
        if not correspondance:
            raise ValueError("La dernière ligne doit commencer par le code postal.")
        return cls(
            destinataire=lignes[0],
            lignes=tuple(lignes[1:-1]),
            code_postal=correspondance.group(1),
            ville=correspondance.group(2).strip(),
        )


@dataclass(frozen=True)
class MessageSortant:
    """E-mail, ou message Apicrypt / MSSanté. `pieces` : (nom affiché, chemin du fichier)."""

    canal: str
    adresse: str
    objet: str
    corps: str
    pieces: tuple[tuple[str, Path], ...] = ()
    reference: str = ""

    def __post_init__(self):
        if self.canal not in CANAUX_MESSAGERIE:
            raise ValueError(f"Canal de messagerie inconnu : {self.canal}")


@dataclass(frozen=True)
class CourrierSortant:
    """Courrier postal d'un seul PDF, simple ou recommandé (avec ou sans avis de réception)."""

    adresse: AdressePostale
    pdf: Path
    recommande: bool = False
    avis_de_reception: bool = False
    reference: str = ""

    def __post_init__(self):
        if self.avis_de_reception and not self.recommande:
            raise ValueError("Un avis de réception n'existe que pour un recommandé.")


@dataclass(frozen=True)
class SmsSortant:
    numero: str
    texte: str
    reference: str = ""


@dataclass(frozen=True)
class ResultatEnvoi:
    identifiant_externe: str
    simule: bool
    detail: str = ""


# --- Protocoles -----------------------------------------------------------------


@runtime_checkable
class ConnecteurMessagerie(Protocol):
    simule: bool

    def envoyer(self, message: MessageSortant) -> ResultatEnvoi:
        """Envoie le message ; lève ErreurReseau ou ErreurConnecteur."""
        ...


@runtime_checkable
class ConnecteurCourrier(Protocol):
    simule: bool

    def envoyer(self, courrier: CourrierSortant) -> ResultatEnvoi:
        """Dépose le courrier ; lève ErreurReseau ou ErreurConnecteur."""
        ...

    def suivre(self, identifiant_externe: str) -> str:
        """État du courrier chez le prestataire (code court, sans donnée personnelle)."""
        ...


@runtime_checkable
class ConnecteurSms(Protocol):
    simule: bool

    def envoyer(self, sms: SmsSortant) -> ResultatEnvoi:
        """Envoie le SMS ; lève ErreurReseau ou ErreurConnecteur."""
        ...


__all__ = [
    "CANAUX_MESSAGERIE", "CANAUX_COURRIER", "CANAL_SMS",
    "ErreurReseau", "ErreurConnecteur", "ConnecteurReelIndisponible",
    "AdressePostale", "MessageSortant", "CourrierSortant", "SmsSortant", "ResultatEnvoi",
    "ConnecteurMessagerie", "ConnecteurCourrier", "ConnecteurSms",
    "sans_retour_a_la_ligne", "valider_adresse_electronique",
]
