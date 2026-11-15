"""Choix de l'implémentation des connecteurs (brief §9, §11 « Connecteurs »).

- Garde-fou global (`settings.CONNECTEURS_MODE_SIMULATION`, vrai par défaut et dans les
  tests) : tout part dans la boîte d'envoi locale sous `settings.DATA_DIR`.
- Garde-fou coupé, service par service :
  - e-mail : messagerie réelle (SMTP ou brouillon) SEULEMENT si le fournisseur déclaré
    par `apps.documents` (paramètres de la messagerie : mode « smtp » ou « brouillon »
    et configuration complète) rend un connecteur ; sinon simulation ;
  - Apicrypt, MSSanté : jamais par la messagerie ordinaire. Hors simulation, aucun
    connecteur (`ConnecteurReelIndisponible`) : l'envoi se fait à la main et se note
    d'un clic (`enregistrer_envoi_manuel`), en attendant les décisions du brief §14 ;
  - courrier, SMS : aucun connecteur réel encore (`ConnecteurReelIndisponible`).
- Entrées (D74, D75) : boîte de réception (IMAP en lecture seule seulement si un
  fournisseur est déclaré ; aucun pour l'instant, donc boîte simulée), transcription des
  messages vocaux (aucun moteur hors simulation), recherche des renseignements d'un
  établissement (aucune hors simulation).

Les tests injectent leur propre connecteur avec `remplacer(...)`.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from .base import (
    CANAL_SMS,
    CANAUX_COURRIER,
    CANAUX_MESSAGERIE,
    ConnecteurCourrier,
    ConnecteurMessagerie,
    ConnecteurReelIndisponible,
    ConnecteurSms,
)
from .annuaire import NOM_FICHIER_MSSANTE, NOM_FICHIER_PERSONNES, SOURCE_MSSANTE, \
    SOURCE_PERSONNES, AnnuaireSimule, ConnecteurAnnuaire
from .boite_reception import (
    BoiteReceptionSimulee,
    ConnecteurBoiteReception,
    ConnecteurRechercheEtablissement,
    RechercheEtablissementIndisponible,
    RechercheEtablissementSimulee,
)
from .simulation import CourrierSimule, MessagerieSimulee, SmsSimule, boite_envoi
from .transcription import (
    ConnecteurTranscription,
    TranscriptionIndisponible,
    TranscriptionSimulee,
)

_remplacements: dict[str, object] = {}

CANAL_EMAIL = "email"
CANAUX_SECURISES = ("apicrypt", "mssante")

# Fournisseur du connecteur réel de l'e-mail : fonction sans argument qui rend le
# connecteur (SMTP ou brouillon) quand la messagerie réelle est active, sinon None.
# Déclaré par apps.documents au démarrage ; le registre ne lit pas la base lui-même.
_fournisseur_messagerie: Callable[[], ConnecteurMessagerie | None] | None = None


def mode_simulation() -> bool:
    """Garde-fou global : vrai tant que ORTHO_CONNECTEURS_REELS n'est pas à 1."""
    return bool(getattr(settings, "CONNECTEURS_MODE_SIMULATION", True))


def definir_fournisseur_messagerie(
        fournisseur: Callable[[], ConnecteurMessagerie | None] | None) -> None:
    global _fournisseur_messagerie
    _fournisseur_messagerie = fournisseur


def messagerie_reelle() -> ConnecteurMessagerie | None:
    """Connecteur réel de l'e-mail, ou None : garde-fou actif, aucun fournisseur, mode
    « simulation » ou configuration incomplète. Ne lit la base qu'hors garde-fou."""
    if mode_simulation() or _fournisseur_messagerie is None:
        return None
    return _fournisseur_messagerie()


def dossier_boite_envoi() -> Path:
    return boite_envoi(Path(settings.DATA_DIR))


def _indisponible(service: str):
    raise ConnecteurReelIndisponible(
        f"Aucun connecteur réel pour le service « {service} » : les envois restent en "
        "attente tant que le mode simulation est coupé (brief §14)."
    )


def messagerie(canal: str = CANAL_EMAIL) -> ConnecteurMessagerie:
    """Connecteur du canal de messagerie (« email » par défaut, « apicrypt », « mssante »)."""
    if canal not in CANAUX_MESSAGERIE:
        raise ValueError(f"Canal de messagerie inconnu : {canal}")
    if "messagerie" in _remplacements:
        return _remplacements["messagerie"]
    if mode_simulation():
        return MessagerieSimulee(Path(settings.DATA_DIR))
    if canal in CANAUX_SECURISES:
        # Jamais par SMTP ordinaire : envoi manuel depuis la messagerie sécurisée.
        _indisponible(canal)
    reelle = messagerie_reelle()
    return reelle if reelle is not None else MessagerieSimulee(Path(settings.DATA_DIR))


def courrier() -> ConnecteurCourrier:
    if "courrier" in _remplacements:
        return _remplacements["courrier"]
    if mode_simulation():
        return CourrierSimule(Path(settings.DATA_DIR))
    _indisponible("courrier")


def sms() -> ConnecteurSms:
    if "sms" in _remplacements:
        return _remplacements["sms"]
    if mode_simulation():
        return SmsSimule(Path(settings.DATA_DIR))
    _indisponible("sms")


def annuaire() -> ConnecteurAnnuaire:
    """Téléchargement de l'Annuaire Santé (brief §9) : fichiers fictifs en simulation.

    Mode réel : pas encore de téléchargement automatique ; les deux fichiers se
    téléchargent à la main depuis data.gouv.fr (``manage.py importer_annuaire --help``).
    Les tests injectent le leur par ``_remplacements["annuaire"]``.
    """
    if "annuaire" in _remplacements:
        return _remplacements["annuaire"]
    if mode_simulation():
        return AnnuaireSimule()
    raise ConnecteurReelIndisponible(
        "Aucun téléchargement automatique de l'Annuaire Santé : téléchargez à la main "
        f"« {NOM_FICHIER_PERSONNES} » ({SOURCE_PERSONNES}) et « {NOM_FICHIER_MSSANTE} » "
        f"({SOURCE_MSSANTE}), puis lancez manage.py importer_annuaire --personnes … --mssante …"
    )


# --- Entrées : boîte de réception, transcription, renseignements d'un établissement ---------
# (décisions D74 et D75 du 15/11/2026). Rien n'en sort du poste en simulation.

# Fournisseurs réels, déclarés au démarrage par l'application qui en a la configuration
# (aucun pour l'instant : l'utilisateur n'a pas encore réglé Gmail ni choisi de moteur de
# transcription). Chacun : fonction sans argument → connecteur, ou None si non réglé.
_fournisseur_boite: Callable[[], ConnecteurBoiteReception | None] | None = None
_fournisseur_transcription: Callable[[], ConnecteurTranscription | None] | None = None


def definir_fournisseur_boite(
        fournisseur: Callable[[], ConnecteurBoiteReception | None] | None) -> None:
    global _fournisseur_boite
    _fournisseur_boite = fournisseur


def definir_fournisseur_transcription(
        fournisseur: Callable[[], ConnecteurTranscription | None] | None) -> None:
    global _fournisseur_transcription
    _fournisseur_transcription = fournisseur


def boite_reception() -> ConnecteurBoiteReception:
    """Boîte de réception du cabinet. Réelle (IMAP en lecture seule) SEULEMENT si le
    garde-fou global est coupé ET qu'un fournisseur rend un connecteur ; sinon la boîte
    simulée (dossier ``boite-reception-simulee`` des données)."""
    if "boite_reception" in _remplacements:
        return _remplacements["boite_reception"]
    if not mode_simulation() and _fournisseur_boite is not None:
        reelle = _fournisseur_boite()
        if reelle is not None:
            return reelle
    return BoiteReceptionSimulee(Path(settings.DATA_DIR))


def transcription() -> ConnecteurTranscription:
    """Transcription des messages vocaux : simulée en simulation ; hors simulation, celle
    du fournisseur s'il y en a un, sinon ``TranscriptionIndisponible`` (aucun moteur)."""
    if "transcription" in _remplacements:
        return _remplacements["transcription"]
    if mode_simulation():
        return TranscriptionSimulee(Path(settings.DATA_DIR))
    if _fournisseur_transcription is not None:
        reelle = _fournisseur_transcription()
        if reelle is not None:
            return reelle
    return TranscriptionIndisponible()


def recherche_etablissement() -> ConnecteurRechercheEtablissement:
    """Recherche des renseignements d'un établissement : simulée (aucune réponse sauf celles
    données par les tests) ; hors simulation, aucune recherche (aucun appel réseau)."""
    if "recherche_etablissement" in _remplacements:
        return _remplacements["recherche_etablissement"]
    if mode_simulation():
        return RechercheEtablissementSimulee()
    return RechercheEtablissementIndisponible()


def service_du_canal(canal: str) -> str:
    """« messagerie », « courrier » ou « sms » pour un canal d'envoi."""
    if canal in CANAUX_MESSAGERIE:
        return "messagerie"
    if canal in CANAUX_COURRIER:
        return "courrier"
    if canal == CANAL_SMS:
        return "sms"
    raise ValueError(f"Canal d'envoi inconnu : {canal}")


def pour_canal(canal: str):
    """Connecteur qui porte le canal (email, apicrypt, mssante → messagerie, etc.)."""
    service = service_du_canal(canal)
    if service == "messagerie":
        return messagerie(canal)
    return {"courrier": courrier, "sms": sms}[service]()


def simulation_active(canal: str) -> bool:
    """Vrai si un envoi sur ce canal partirait vers une simulation (drapeau de l'aperçu)."""
    service = service_du_canal(canal)
    if service in _remplacements:
        return bool(getattr(_remplacements[service], "simule", False))
    if mode_simulation():
        return True
    if canal == CANAL_EMAIL:
        return messagerie_reelle() is None
    return False  # aucun connecteur : rien ne part (ConnecteurReelIndisponible)


@contextmanager
def remplacer(*, messagerie=None, courrier=None, sms=None, boite_reception=None,
              transcription=None, recherche_etablissement=None):
    """Injecte des connecteurs le temps d'un bloc `with` (tests), puis restaure."""
    nouveaux = {
        nom: connecteur
        for nom, connecteur in (("messagerie", messagerie), ("courrier", courrier), ("sms", sms),
                                ("boite_reception", boite_reception),
                                ("transcription", transcription),
                                ("recherche_etablissement", recherche_etablissement))
        if connecteur is not None
    }
    anciens = {nom: _remplacements[nom] for nom in nouveaux if nom in _remplacements}
    _remplacements.update(nouveaux)
    try:
        yield
    finally:
        for nom in nouveaux:
            _remplacements.pop(nom, None)
        _remplacements.update(anciens)
