"""Messagerie réelle par SMTP (brief §9 « Messagerie », §10). Aucun import de Django ici.

« Envoi depuis le compte existant après aperçu » : l'application se connecte au serveur
d'envoi du compte de messagerie du cabinet (bibliothèque standard `smtplib`).

Règles :
- e-mail ordinaire seulement : un message Apicrypt ou MSSanté n'est JAMAIS acheminé par
  SMTP ordinaire (ce serait faire sortir des données de santé hors messagerie sécurisée) ;
- TLS toujours vérifié (certificat et nom d'hôte), sans option pour le désactiver ;
  « aucune » sécurité n'est admise que vers la boucle locale (relais local) ;
- aucun retour à la ligne dans une adresse, un nom ou un objet (injection d'en-têtes) ;
- pannes classées : réseau (résolution du nom, connexion refusée, délai dépassé, coupure,
  refus temporaire 4xx) → `ErreurReseau`, l'envoi attend le retour de la connexion ;
  refus définitif (authentification, destinataire, message, 5xx) → `ErreurConnecteur` ;
- messages d'erreur en français, sans mot de passe, sans adresse, sans contenu, et sans
  le texte renvoyé par le serveur (il peut citer l'adresse du destinataire) ;
- journal technique : référence de l'envoi, hôte, issue. Jamais destinataire, objet, corps.
"""
from __future__ import annotations

import ipaddress
import logging
import mimetypes
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from .base import (
    ErreurConnecteur,
    ErreurReseau,
    MessageSortant,
    ResultatEnvoi,
    sans_retour_a_la_ligne,
    valider_adresse_electronique,
)

logger = logging.getLogger("ortho.messagerie")

SECURITE_STARTTLS = "starttls"
SECURITE_SSL = "ssl"
SECURITE_AUCUNE = "aucune"
SECURITES = (SECURITE_STARTTLS, SECURITE_SSL, SECURITE_AUCUNE)

CANAL_EMAIL = "email"
REFUS_CANAL_SECURISE = ("Apicrypt et MSSanté ne passent jamais par la messagerie ordinaire : "
                        "rien n'est parti.")

# DÉCISION PROVISOIRE : nom annoncé au serveur (EHLO). Le nom du poste (socket.getfqdn)
# n'est pas envoyé : il peut porter le nom de l'utilisatrice et sa résolution est lente.
NOM_EHLO = "localhost"

_ETIQUETTE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


# --- Contrôles ------------------------------------------------------------------------


def est_boucle_locale(hote: str) -> bool:
    """Vrai pour « localhost », 127.0.0.0/8 et ::1."""
    hote = (hote or "").strip().lower().strip("[]")
    if hote == "localhost":
        return True
    try:
        return ipaddress.ip_address(hote).is_loopback
    except ValueError:
        return False


def valider_hote(hote: str) -> str:
    """Nom d'hôte ou adresse IP du serveur ; lève ValueError."""
    hote = sans_retour_a_la_ligne(hote or "", "serveur").strip()
    if not hote or len(hote) > 253:
        raise ValueError("Nom du serveur de messagerie invalide.")
    try:
        ipaddress.ip_address(hote.strip("[]"))
        return hote
    except ValueError:
        pass
    if not all(_ETIQUETTE.match(e) for e in hote.rstrip(".").split(".")):
        raise ValueError("Nom du serveur de messagerie invalide.")
    return hote


def valider_securite(securite: str, hote: str) -> str:
    if securite not in SECURITES:
        raise ValueError("Sécurité de connexion inconnue.")
    if securite == SECURITE_AUCUNE and not est_boucle_locale(hote):
        raise ValueError("Une connexion sans chiffrement n'est admise que vers la boucle "
                         "locale (127.0.0.1) : choisissez STARTTLS ou SSL.")
    return securite


def contexte_tls(autorites: str | Path | None = None) -> ssl.SSLContext:
    """Contexte TLS vérifié : magasin de certificats du système, plus `autorites`
    (fichier PEM d'autorités supplémentaires) s'il est donné. La vérification du
    certificat et du nom d'hôte ne se désactive pas."""
    contexte = ssl.create_default_context(cafile=str(autorites) if autorites else None)
    contexte.minimum_version = ssl.TLSVersion.TLSv1_2
    if contexte.verify_mode != ssl.CERT_REQUIRED or not contexte.check_hostname:
        raise RuntimeError("Contexte TLS sans vérification : refusé.")
    return contexte


def _domaine(adresse: str) -> str:
    return adresse.rsplit("@", 1)[-1]


def _identifiant_court(reference: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "", reference or "")[:40]


# --- Construction du message ----------------------------------------------------------


def construire_courriel(message: MessageSortant, *, expediteur_adresse: str,
                        expediteur_nom: str = "", repondre_a: str = "") -> tuple[EmailMessage, str]:
    """Message complet (texte UTF-8, pièces jointes) et son Message-ID.

    Lève ValueError (adresse, objet ou nom invalide) ou ErreurConnecteur (pièce absente).
    """
    destinataire = valider_adresse_electronique(message.adresse)
    expediteur = valider_adresse_electronique(expediteur_adresse)
    nom = sans_retour_a_la_ligne(expediteur_nom or "", "nom de l'expéditeur").strip()
    objet = sans_retour_a_la_ligne(message.objet or "", "objet")
    sans_retour_a_la_ligne(repondre_a or "", "adresse de réponse")
    reponse = valider_adresse_electronique(repondre_a) if (repondre_a or "").strip() else ""
    for nom_piece, chemin in message.pieces:
        sans_retour_a_la_ligne(nom_piece, "nom de pièce jointe")
        if not Path(chemin).is_file():
            raise ErreurConnecteur("Pièce jointe introuvable : rien n'est parti.")

    message_id = make_msgid(idstring=_identifiant_court(message.reference) or None,
                            domain=_domaine(expediteur))
    courriel = EmailMessage()
    courriel["From"] = formataddr((nom, expediteur)) if nom else expediteur
    courriel["To"] = destinataire
    if reponse:
        courriel["Reply-To"] = reponse
    courriel["Subject"] = objet
    courriel["Date"] = formatdate(localtime=True)
    courriel["Message-ID"] = message_id
    # Quoted-printable : passe par tout serveur, même sans l'extension 8BITMIME.
    courriel.set_content(message.corps or "", subtype="plain", charset="utf-8",
                         cte="quoted-printable")
    for nom_piece, chemin in message.pieces:
        type_mime, _ = mimetypes.guess_type(nom_piece)
        principal, secondaire = (type_mime or "application/octet-stream").split("/", 1)
        courriel.add_attachment(Path(chemin).read_bytes(), maintype=principal,
                                subtype=secondaire, filename=nom_piece)
    return courriel, message_id


# --- Classement des pannes ------------------------------------------------------------


def _code(erreur) -> int:
    return int(getattr(erreur, "smtp_code", 0) or 0)


def _temporaire(code: int) -> bool:
    return 400 <= code < 500


def traduire(erreur: BaseException) -> ErreurReseau | ErreurConnecteur:
    """Erreur de la bibliothèque standard → erreur de connecteur, message en français.

    Aucun message ne reprend le texte du serveur, l'adresse, le mot de passe ni le contenu.
    """
    if isinstance(erreur, (ErreurReseau, ErreurConnecteur)):
        return erreur
    code = _code(erreur)
    if isinstance(erreur, smtplib.SMTPAuthenticationError):
        return ErreurConnecteur(
            f"Authentification refusée par le serveur de messagerie (code {code}) : vérifiez "
            "l'identifiant et le mot de passe ; beaucoup de comptes exigent un « mot de passe "
            "d'application ». Rien n'est parti.")
    if isinstance(erreur, smtplib.SMTPNotSupportedError):
        return ErreurConnecteur(
            "Le serveur ne propose pas la sécurité ou l'authentification demandée (STARTTLS, "
            "AUTH) : vérifiez le port et la sécurité. Rien n'est parti.")
    if isinstance(erreur, smtplib.SMTPRecipientsRefused):
        codes = [c for c, _ in erreur.recipients.values()] or [0]
        if all(_temporaire(c) for c in codes):
            return ErreurReseau(f"Destinataire momentanément refusé (code {codes[0]}) : "
                                "nouvel essai au retour de la connexion.")
        return ErreurConnecteur(f"Adresse du destinataire refusée par le serveur (code "
                                f"{codes[0]}) : vérifiez l'adresse. Rien n'est parti.")
    if isinstance(erreur, smtplib.SMTPSenderRefused):
        if _temporaire(code):
            return ErreurReseau(f"Expéditeur momentanément refusé (code {code}) : nouvel "
                                "essai au retour de la connexion.")
        return ErreurConnecteur(f"Adresse de l'expéditeur refusée par le serveur (code "
                                f"{code}) : elle doit être celle du compte. Rien n'est parti.")
    if isinstance(erreur, smtplib.SMTPDataError):
        if _temporaire(code):
            return ErreurReseau(f"Message momentanément refusé (code {code}) : nouvel essai "
                                "au retour de la connexion.")
        return ErreurConnecteur(f"Message refusé par le serveur (code {code}) : taille, "
                                "pièce jointe ou filtrage. Rien n'est parti.")
    if isinstance(erreur, smtplib.SMTPServerDisconnected):
        if isinstance(erreur.__context__, TimeoutError):
            return ErreurReseau("Délai dépassé : le serveur de messagerie ne répond pas. "
                                "L'envoi attend le retour de la connexion.")
        return ErreurReseau("Connexion au serveur de messagerie interrompue : l'envoi attend "
                            "le retour de la connexion.")
    if isinstance(erreur, smtplib.SMTPResponseException):  # accueil refusé, HELO…
        if _temporaire(code):
            return ErreurReseau(f"Serveur de messagerie momentanément indisponible (code "
                                f"{code}) : l'envoi attend le retour de la connexion.")
        return ErreurConnecteur(f"Refus du serveur de messagerie (code {code}). Rien n'est "
                                "parti.")
    if isinstance(erreur, smtplib.SMTPException):
        return ErreurConnecteur("Échange refusé par le serveur de messagerie. Rien n'est parti.")
    if isinstance(erreur, ssl.SSLCertVerificationError):
        # DÉCISION PROVISOIRE : refus définitif. Un certificat non vérifié peut venir d'une
        # interception : on ne réessaie pas en silence, l'utilisatrice doit le voir.
        return ErreurConnecteur(
            "Certificat du serveur de messagerie non vérifié : connexion refusée pour "
            "protéger les données. Vérifiez le nom du serveur. Rien n'est parti.")
    if isinstance(erreur, (ssl.SSLEOFError, ssl.SSLZeroReturnError)):
        return ErreurReseau("Connexion chiffrée interrompue : l'envoi attend le retour de la "
                            "connexion.")
    if isinstance(erreur, ssl.SSLError):
        return ErreurConnecteur("Échec de la négociation du chiffrement : vérifiez le port et "
                                "la sécurité choisis (587 avec STARTTLS, 465 avec SSL). Rien "
                                "n'est parti.")
    if isinstance(erreur, socket.gaierror):
        return ErreurReseau("Serveur de messagerie introuvable : pas de réseau, ou nom du "
                            "serveur erroné. L'envoi attend le retour de la connexion.")
    if isinstance(erreur, ConnectionRefusedError):
        return ErreurReseau("Connexion refusée par le serveur de messagerie : l'envoi attend "
                            "le retour de la connexion.")
    if isinstance(erreur, TimeoutError):
        return ErreurReseau("Délai dépassé : le serveur de messagerie ne répond pas. L'envoi "
                            "attend le retour de la connexion.")
    if isinstance(erreur, OSError):
        return ErreurReseau("Réseau indisponible : l'envoi attend le retour de la connexion.")
    if isinstance(erreur, UnicodeError):
        return ErreurConnecteur("Identifiant ou mot de passe avec des caractères non pris en "
                                "charge par le serveur. Rien n'est parti.")
    return ErreurConnecteur("Erreur inattendue de la messagerie. Rien n'est parti.")


def code_issue(erreur: BaseException) -> str:
    """Code court pour le journal technique (jamais le message)."""
    if isinstance(erreur, ErreurReseau):
        return "reseau"
    if isinstance(erreur, ErreurConnecteur):
        return "refus"
    return "erreur"


# --- Connecteur -----------------------------------------------------------------------


class MessagerieSmtp:
    """Envoi réel d'e-mails par le serveur SMTP du compte du cabinet."""

    simule = False
    interactif = False

    def __init__(self, *, hote: str, port: int, securite: str, expediteur_adresse: str,
                 expediteur_nom: str = "", repondre_a: str = "", identifiant: str = "",
                 mot_de_passe: str = "", delai_s: float = 30, copie_cachee_a_soi: bool = False,
                 autorites: str | Path | None = None):
        self.hote = valider_hote(hote)
        if not 1 <= int(port) <= 65535:
            raise ValueError("Port du serveur de messagerie invalide.")
        self.port = int(port)
        self.securite = valider_securite(securite, self.hote)
        self.expediteur_adresse = valider_adresse_electronique(expediteur_adresse)
        self.expediteur_nom = sans_retour_a_la_ligne(expediteur_nom or "", "nom de l'expéditeur")
        sans_retour_a_la_ligne(repondre_a or "", "adresse de réponse")
        self.repondre_a = (valider_adresse_electronique(repondre_a)
                           if (repondre_a or "").strip() else "")
        self.identifiant = sans_retour_a_la_ligne(identifiant or "", "identifiant")
        if self.identifiant and not mot_de_passe:
            raise ValueError("Mot de passe de la messagerie non défini.")
        self._mot_de_passe = mot_de_passe or ""
        self.delai_s = float(delai_s)
        if not 0 < self.delai_s <= 600:
            raise ValueError("Délai d'attente invalide.")
        self.copie_cachee_a_soi = bool(copie_cachee_a_soi)
        self._contexte = contexte_tls(autorites) if self.securite != SECURITE_AUCUNE else None

    def __repr__(self) -> str:  # jamais le mot de passe
        return (f"MessagerieSmtp(hote={self.hote!r}, port={self.port}, "
                f"securite={self.securite!r})")

    # -- Connexion --

    def _connecter(self) -> smtplib.SMTP:
        if self.securite == SECURITE_SSL:
            smtp = smtplib.SMTP_SSL(self.hote, self.port, local_hostname=NOM_EHLO,
                                    timeout=self.delai_s, context=self._contexte)
        else:
            smtp = smtplib.SMTP(self.hote, self.port, local_hostname=NOM_EHLO,
                                timeout=self.delai_s)
        try:
            smtp.ehlo()
            if self.securite == SECURITE_STARTTLS:
                # Sans STARTTLS annoncé : SMTPNotSupportedError, jamais de repli en clair.
                smtp.starttls(context=self._contexte)
                smtp.ehlo()
            if self.identifiant:
                smtp.login(self.identifiant, self._mot_de_passe)
        except BaseException:
            _fermer_brutalement(smtp)
            raise
        return smtp

    def tester_connexion(self) -> str:
        """Se connecte, s'authentifie et se déconnecte, SANS envoyer de message."""
        try:
            smtp = self._connecter()
        except Exception as erreur:
            traduite = traduire(erreur)
            logger.info("messagerie smtp test hote=%s issue=%s", self.hote, code_issue(traduite))
            raise traduite from None
        _fermer_poliment(smtp)
        logger.info("messagerie smtp test hote=%s issue=ok", self.hote)
        if self.identifiant:
            return "Connexion chiffrée et authentification réussies. Aucun message n'a été envoyé."
        return "Connexion réussie (sans authentification). Aucun message n'a été envoyé."

    # -- Envoi --

    def envoyer(self, message: MessageSortant) -> ResultatEnvoi:
        reference = _identifiant_court(message.reference) or "-"
        if message.canal != CANAL_EMAIL:
            logger.warning("messagerie smtp envoi reference=%s canal=%s issue=canal_refuse",
                           reference, message.canal)
            raise ErreurConnecteur(REFUS_CANAL_SECURISE)
        try:
            courriel, message_id = construire_courriel(
                message, expediteur_adresse=self.expediteur_adresse,
                expediteur_nom=self.expediteur_nom, repondre_a=self.repondre_a)
        except ValueError as erreur:
            raise ErreurConnecteur(f"{erreur} Rien n'est parti.") from None
        destinataires = [message.adresse.strip()]
        if self.copie_cachee_a_soi and self.expediteur_adresse.lower() != destinataires[0].lower():
            destinataires.append(self.expediteur_adresse)

        smtp = None
        try:
            smtp = self._connecter()
            smtp.send_message(courriel, from_addr=self.expediteur_adresse,
                              to_addrs=destinataires)
        except Exception as erreur:
            _fermer_brutalement(smtp)
            traduite = traduire(erreur)
            logger.info("messagerie smtp envoi reference=%s hote=%s issue=%s", reference,
                        self.hote, code_issue(traduite))
            raise traduite from None
        # Le serveur a accepté le message : une erreur à la déconnexion ne change rien.
        _fermer_poliment(smtp)
        logger.info("messagerie smtp envoi reference=%s hote=%s issue=ok", reference, self.hote)
        return ResultatEnvoi(identifiant_externe=message_id, simule=False,
                             detail=f"smtp:{self.hote}"[:200])


def _fermer_poliment(smtp) -> None:
    try:
        smtp.quit()
    except Exception:
        _fermer_brutalement(smtp)


def _fermer_brutalement(smtp) -> None:
    if smtp is None:
        return
    try:
        smtp.close()
    except Exception:
        pass
