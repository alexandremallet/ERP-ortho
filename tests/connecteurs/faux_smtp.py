"""Faux serveur SMTP local pour les tests (bibliothèque standard seulement).

Écoute sur 127.0.0.1, sur un port libre choisi par le système. Il parle assez de SMTP
pour recevoir un message : EHLO/HELO, STARTTLS, AUTH PLAIN et LOGIN, MAIL, RCPT, DATA,
RSET, NOOP, QUIT ; et simule les pannes : authentification refusée, destinataire refusé
(4xx ou 5xx), message refusé (4xx ou 5xx), coupure pendant DATA, serveur muet (délai).

Aucun message ne quitte le poste : le serveur garde ce qu'il reçoit en mémoire.
Le certificat de test (autorité + certificat du serveur pour 127.0.0.1 et localhost)
est fabriqué à la volée avec `cryptography`.
"""
from __future__ import annotations

import base64
import datetime
import ipaddress
import socket
import socketserver
import ssl
import threading
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class MessageRecu:
    expediteur: str
    destinataires: list[str]
    donnees: bytes
    tls: bool
    identifiant: str | None


@dataclass
class Certificats:
    autorite: Path      # à donner au client (fichier PEM de l'autorité)
    certificat: Path    # certificat du serveur
    cle: Path           # clé privée du serveur


def fabriquer_certificats(dossier: Path) -> Certificats:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    dossier.mkdir(parents=True, exist_ok=True)
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    debut, fin = maintenant - datetime.timedelta(days=1), maintenant + datetime.timedelta(days=30)

    cle_ac = ec.generate_private_key(ec.SECP256R1())
    nom_ac = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Autorite de test fictive")])
    ski_ac = x509.SubjectKeyIdentifier.from_public_key(cle_ac.public_key())
    ac = (x509.CertificateBuilder().subject_name(nom_ac).issuer_name(nom_ac)
          .public_key(cle_ac.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(debut).not_valid_after(fin)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False,
                                       key_agreement=False, key_cert_sign=True, crl_sign=True,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(ski_ac, critical=False)
          .sign(cle_ac, hashes.SHA256()))

    cle = ec.generate_private_key(ec.SECP256R1())
    serveur = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
               .issuer_name(nom_ac).public_key(cle.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(debut).not_valid_after(fin)
               .add_extension(x509.SubjectAlternativeName([
                   x509.DNSName("localhost"),
                   x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                            key_encipherment=False, data_encipherment=False,
                                            key_agreement=True, key_cert_sign=False,
                                            crl_sign=False, encipher_only=False,
                                            decipher_only=False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                              critical=False)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(cle.public_key()),
                              critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(
                   ski_ac), critical=False)
               .sign(cle_ac, hashes.SHA256()))

    chemins = Certificats(dossier / "autorite.pem", dossier / "serveur.pem", dossier / "cle.pem")
    chemins.autorite.write_bytes(ac.public_bytes(serialization.Encoding.PEM))
    chemins.certificat.write_bytes(serveur.public_bytes(serialization.Encoding.PEM))
    chemins.cle.write_bytes(cle.private_bytes(serialization.Encoding.PEM,
                                              serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
    return chemins


@dataclass
class Reglages:
    tls: str = "starttls"            # starttls, ssl ou aucune
    identifiant: str = "cabinet@exemple.invalid"
    mot_de_passe: str = "mdp-fictif"
    exiger_auth: bool = True
    refuser_auth: bool = False
    code_mail: int | None = None
    code_rcpt: int | None = None
    code_data: int | None = None
    couper_pendant_data: bool = False
    muet: bool = False
    annoncer_starttls: bool = True


class _Gestionnaire(socketserver.BaseRequestHandler):
    def handle(self):  # noqa: C901 — un petit automate SMTP
        faux: FauxServeurSmtp = self.server.faux
        r = faux.reglages
        sock = self.request
        sock.settimeout(10)
        if r.muet:
            faux._fin.wait(10)
            return
        tls = False
        try:
            if r.tls == "ssl":
                sock = faux._contexte.wrap_socket(sock, server_side=True)
                tls = True
            fichier = sock.makefile("rb")

            def dire(ligne: str):
                sock.sendall(ligne.encode("ascii") + b"\r\n")

            dire("220 faux.smtp.invalid ESMTP pret")
            identifiant = None
            expediteur, destinataires = "", []
            while True:
                brut = fichier.readline()
                if not brut:
                    return
                ligne = brut.decode("utf-8", "replace").rstrip("\r\n")
                faux.commandes.append(_masquer(ligne))
                verbe = ligne.split(" ", 1)[0].upper()
                if verbe in ("EHLO", "HELO"):
                    faux.ehlo.append(ligne.split(" ", 1)[1] if " " in ligne else "")
                    options = ["250-faux.smtp.invalid"]
                    if r.tls == "starttls" and not tls and r.annoncer_starttls:
                        options.append("250-STARTTLS")
                    if tls or r.tls == "aucune":
                        options.append("250-AUTH PLAIN LOGIN")
                    options.append("250 8BITMIME")
                    for o in options:
                        dire(o)
                elif verbe == "STARTTLS":
                    if tls or r.tls != "starttls":
                        dire("503 deja chiffre")
                        continue
                    dire("220 pret pour TLS")
                    sock = faux._contexte.wrap_socket(sock, server_side=True)
                    fichier = sock.makefile("rb")
                    tls = True
                elif verbe == "AUTH":
                    morceaux = ligne.split(" ")
                    mecanisme = morceaux[1].upper() if len(morceaux) > 1 else ""
                    if mecanisme == "PLAIN":
                        if len(morceaux) > 2:
                            charge = morceaux[2]
                        else:
                            dire("334 ")
                            charge = fichier.readline().decode().strip()
                        _, ident, mdp = base64.b64decode(charge).decode("utf-8").split("\0")
                    elif mecanisme == "LOGIN":
                        dire("334 VXNlcm5hbWU6")
                        ident = base64.b64decode(fichier.readline().strip()).decode()
                        dire("334 UGFzc3dvcmQ6")
                        mdp = base64.b64decode(fichier.readline().strip()).decode()
                    else:
                        dire("504 mecanisme inconnu")
                        continue
                    faux.authentifications.append((ident, mdp))
                    if r.refuser_auth or ident != r.identifiant or mdp != r.mot_de_passe:
                        dire("535 5.7.8 Authentication credentials invalid")
                    else:
                        identifiant = ident
                        dire("235 2.7.0 Authentication successful")
                elif verbe == "MAIL":
                    if r.exiger_auth and identifiant is None:
                        dire("530 5.7.0 Authentication required")
                        continue
                    if r.code_mail:
                        dire(f"{r.code_mail} TEXTE-SERVEUR expediteur")
                        continue
                    expediteur, destinataires = _adresse(ligne), []
                    dire("250 2.1.0 Ok")
                elif verbe == "RCPT":
                    if r.code_rcpt:
                        dire(f"{r.code_rcpt} 5.1.1 TEXTE-SERVEUR destinataire")
                        continue
                    destinataires.append(_adresse(ligne))
                    dire("250 2.1.5 Ok")
                elif verbe == "DATA":
                    dire("354 fin par <CRLF>.<CRLF>")
                    lignes = []
                    while True:
                        l = fichier.readline()
                        if not l or l == b".\r\n":
                            break
                        lignes.append(l[1:] if l.startswith(b"..") else l)
                    if r.couper_pendant_data:
                        sock.close()
                        return
                    if r.code_data:
                        dire(f"{r.code_data} TEXTE-SERVEUR message")
                        continue
                    faux.messages.append(MessageRecu(expediteur, destinataires,
                                                     b"".join(lignes), tls, identifiant))
                    dire("250 2.0.0 Ok: queued")
                elif verbe == "RSET":
                    expediteur, destinataires = "", []
                    dire("250 Ok")
                elif verbe == "NOOP":
                    dire("250 Ok")
                elif verbe == "QUIT":
                    faux.deconnexions_propres += 1
                    dire("221 Bye")
                    return
                else:
                    dire("502 commande inconnue")
        except (OSError, ssl.SSLError, ValueError):
            faux.erreurs_serveur += 1
            return


def _adresse(ligne: str) -> str:
    debut, fin = ligne.find("<"), ligne.find(">")
    return ligne[debut + 1:fin] if debut >= 0 and fin > debut else ""


def _masquer(ligne: str) -> str:
    return "AUTH ***" if ligne.upper().startswith("AUTH") else ligne


class _Serveur(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False


@dataclass
class FauxServeurSmtp:
    certificats: Certificats | None = None
    reglages: Reglages = field(default_factory=Reglages)
    messages: list[MessageRecu] = field(default_factory=list)
    commandes: list[str] = field(default_factory=list)
    ehlo: list[str] = field(default_factory=list)
    authentifications: list[tuple[str, str]] = field(default_factory=list)
    deconnexions_propres: int = 0
    erreurs_serveur: int = 0

    def __post_init__(self):
        self._fin = threading.Event()
        self._contexte = None
        if self.certificats is not None:
            self._contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._contexte.load_cert_chain(self.certificats.certificat, self.certificats.cle)
        self._serveur = _Serveur(("127.0.0.1", 0), _Gestionnaire)
        self._serveur.faux = self
        self.port = self._serveur.server_address[1]
        self._fil = threading.Thread(target=self._serveur.serve_forever,
                                     kwargs={"poll_interval": 0.05}, daemon=True)
        self._fil.start()

    def arreter(self):
        self._fin.set()
        self._serveur.shutdown()
        self._serveur.server_close()


def port_ferme() -> int:
    """Port de 127.0.0.1 sur lequel personne n'écoute (connexion refusée)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
