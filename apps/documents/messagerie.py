"""Messagerie réelle : diagnostic, mot de passe dans le coffre, connecteur réel (brief §9
« Messagerie », §10).

Règle d'activation : un e-mail ne part pour de vrai que si TOUT est vrai —
1. le garde-fou global est coupé (`settings.CONNECTEURS_MODE_SIMULATION` faux, c'est-à-dire
   ORTHO_CONNECTEURS_REELS=1) ;
2. `ParametresMessagerie.mode` vaut « smtp » ou « brouillon » ;
3. la configuration de ce mode est complète (adresse de l'expéditeur, serveur, port,
   sécurité admise, identifiant et mot de passe rangé dans le coffre…).
Sinon : simulation, et `diagnostiquer()` dit pourquoi.

Le mot de passe vit dans le gestionnaire d'identifiants de Windows sous le nom
``messagerie-smtp`` : jamais en base, jamais journalisé, jamais renvoyé dans une page.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from apps.sauvegarde.coffre import CoffreMemoire, CoffreWindows, ErreurCoffre, coffre_par_defaut
from connecteurs import registre
from connecteurs.brouillon import MessagerieBrouillon
from connecteurs.smtp import MessagerieSmtp, est_boucle_locale

from .models import ModeMessagerie, ParametresMessagerie, SecuriteSmtp

logger = logging.getLogger("ortho.messagerie")

NOM_MOT_DE_PASSE = "messagerie-smtp"

RAISON_GARDE_FOU = ("Garde-fou global actif : l'application tourne en simulation tant que "
                    "la variable ORTHO_CONNECTEURS_REELS ne vaut pas 1.")
RAISON_MODE = "Mode « Simulation » choisi dans les réglages de la messagerie."

ETAT_DEFINI = "defini"
ETAT_ABSENT = "absent"
ETAT_INDISPONIBLE = "indisponible"


def _coffre():
    """Point d'injection des tests (CoffreMemoire) : jamais le vrai coffre dans un test."""
    return coffre_par_defaut()


# --- Mot de passe ---------------------------------------------------------------------


def etat_mot_de_passe(coffre=None) -> str:
    """« defini », « absent » ou « indisponible » ; jamais le mot de passe lui-même."""
    coffre = coffre or _coffre()
    try:
        return ETAT_DEFINI if coffre.lire(NOM_MOT_DE_PASSE) else ETAT_ABSENT
    except ErreurCoffre:
        return ETAT_INDISPONIBLE


def definir_mot_de_passe(mot_de_passe: str, coffre=None) -> None:
    """Range le mot de passe dans le coffre. Lève ValueError (vide) ou ErreurCoffre."""
    if not mot_de_passe:
        raise ValueError("Mot de passe vide refusé.")
    (coffre or _coffre()).ecrire(NOM_MOT_DE_PASSE, mot_de_passe)


def oublier_mot_de_passe(coffre=None) -> bool:
    """Efface le mot de passe du coffre ; rend False s'il n'y était pas.

    Le protocole `Coffre` (apps.sauvegarde) n'a pas d'effacement : on utilise
    `coffre.effacer` s'il existe, sinon l'effacement propre à chaque implémentation.
    """
    coffre = coffre or _coffre()
    effacer = getattr(coffre, "effacer", None)
    if callable(effacer):
        return bool(effacer(NOM_MOT_DE_PASSE))
    if isinstance(coffre, CoffreMemoire):
        return coffre._valeurs.pop(NOM_MOT_DE_PASSE, None) is not None
    if isinstance(coffre, CoffreWindows):
        import keyring
        from keyring.errors import KeyringError, PasswordDeleteError

        try:
            keyring.delete_password(coffre.service, NOM_MOT_DE_PASSE)
        except PasswordDeleteError:
            return False
        except KeyringError as erreur:
            raise ErreurCoffre(f"Effacement refusé par le gestionnaire d'identifiants "
                               f"({erreur.__class__.__name__}).") from None
        return True
    raise ErreurCoffre("Ce coffre ne sait pas effacer un secret.")


def _lire_mot_de_passe(coffre) -> str | None:
    return coffre.lire(NOM_MOT_DE_PASSE)


# --- Diagnostic -----------------------------------------------------------------------


@dataclass(frozen=True)
class Diagnostic:
    """État de la messagerie. `reel` : les e-mails confirmés partent pour de vrai
    (« smtp ») ou s'ouvrent en brouillon (« brouillon »). `raisons` : pourquoi c'est
    encore la simulation (vide si réel). `manques` : configuration à compléter."""

    reel: bool
    mode: str
    garde_fou: bool
    raisons: tuple[str, ...] = ()
    manques: tuple[str, ...] = ()
    mot_de_passe: str = ETAT_ABSENT
    connecteur: object | None = field(default=None, repr=False, compare=False)

    @property
    def simulation(self) -> bool:
        return not self.reel


def dossier_brouillons(parametres: ParametresMessagerie) -> Path:
    if parametres.dossier_brouillons:
        return Path(parametres.dossier_brouillons)
    return Path(settings.DATA_DIR) / "brouillons"


def autorites_supplementaires():
    """Fichier PEM d'autorités de certification à ajouter au magasin du système (réglage
    facultatif `MESSAGERIE_SMTP_AUTORITES`) ; la vérification reste obligatoire."""
    return getattr(settings, "MESSAGERIE_SMTP_AUTORITES", None)


def _manques(parametres: ParametresMessagerie, etat_mdp: str) -> list[str]:
    manques = []
    if not parametres.expediteur_adresse:
        manques.append("adresse de l'expéditeur")
    if parametres.mode == ModeMessagerie.SMTP:
        if not parametres.smtp_hote:
            manques.append("serveur d'envoi (SMTP)")
        if not parametres.smtp_port:
            manques.append("port")
        boucle = bool(parametres.smtp_hote) and est_boucle_locale(parametres.smtp_hote)
        if parametres.smtp_securite == SecuriteSmtp.AUCUNE and parametres.smtp_hote and not boucle:
            manques.append("sécurité : « aucune » n'est admise que vers 127.0.0.1")
        # DÉCISION PROVISOIRE : identifiant et mot de passe obligatoires, sauf pour un
        # relais sur la boucle locale (aucun serveur public n'accepte un envoi anonyme).
        if not parametres.smtp_identifiant and not boucle:
            manques.append("identifiant du compte")
        if parametres.smtp_identifiant:
            if etat_mdp == ETAT_ABSENT:
                manques.append("mot de passe (non défini)")
            elif etat_mdp == ETAT_INDISPONIBLE:
                manques.append("mot de passe : gestionnaire d'identifiants de Windows "
                               "indisponible")
    try:
        parametres.full_clean()
    except Exception as erreur:  # ValidationError : noms des champs seulement
        noms = sorted(getattr(erreur, "error_dict", {}) or ["paramètres"])
        champs = {f.name for f in ParametresMessagerie._meta.fields}
        libelles = [str(ParametresMessagerie._meta.get_field(n).verbose_name).lower()
                    if n in champs else "paramètres" for n in noms]
        manques.append("valeurs invalides : " + ", ".join(libelles))
    return manques


def construire_connecteur(parametres: ParametresMessagerie, coffre=None):
    """Connecteur réel du mode choisi, sans contrôle du garde-fou. Lève ValueError si la
    configuration ne permet pas de le construire, ErreurCoffre si le coffre ne répond pas."""
    if parametres.mode == ModeMessagerie.BROUILLON:
        return MessagerieBrouillon(
            dossier_brouillons(parametres), expediteur_adresse=parametres.expediteur_adresse,
            expediteur_nom=parametres.expediteur_nom, repondre_a=parametres.repondre_a)
    mot_de_passe = ""
    if parametres.smtp_identifiant:
        mot_de_passe = _lire_mot_de_passe(coffre or _coffre()) or ""
    return MessagerieSmtp(
        hote=parametres.smtp_hote, port=parametres.smtp_port,
        securite=parametres.smtp_securite, expediteur_adresse=parametres.expediteur_adresse,
        expediteur_nom=parametres.expediteur_nom, repondre_a=parametres.repondre_a,
        identifiant=parametres.smtp_identifiant, mot_de_passe=mot_de_passe,
        delai_s=parametres.smtp_delai_s, copie_cachee_a_soi=parametres.copie_cachee_a_soi,
        autorites=autorites_supplementaires())


def diagnostiquer(parametres: ParametresMessagerie | None = None, coffre=None) -> Diagnostic:
    """État complet de la messagerie, pour l'écran et pour le registre."""
    parametres = parametres or ParametresMessagerie.lire()
    coffre = coffre or _coffre()
    garde_fou = registre.mode_simulation()
    etat_mdp = etat_mot_de_passe(coffre)
    raisons = []
    if garde_fou:
        raisons.append(RAISON_GARDE_FOU)
    manques: list[str] = []
    if parametres.mode == ModeMessagerie.SIMULATION:
        raisons.append(RAISON_MODE)
    else:
        manques = _manques(parametres, etat_mdp)
        if manques:
            raisons.append("Configuration incomplète : " + " ; ".join(manques) + ".")
    connecteur = None
    if not raisons:
        try:
            connecteur = construire_connecteur(parametres, coffre)
        except (ValueError, ErreurCoffre) as erreur:
            raisons.append(f"Configuration inutilisable : {erreur}")
    return Diagnostic(reel=not raisons, mode=parametres.mode, garde_fou=garde_fou,
                      raisons=tuple(raisons), manques=tuple(manques), mot_de_passe=etat_mdp,
                      connecteur=connecteur)


def connecteur_reel():
    """Fournisseur déclaré au registre : connecteur réel, ou None (simulation)."""
    try:
        diagnostic = diagnostiquer()
    except Exception as erreur:  # base indisponible… : on reste en simulation
        logger.error("messagerie diagnostic en échec (%s)", type(erreur).__name__)
        return None
    return diagnostic.connecteur if diagnostic.reel else None


def chemin_brouillon(envoi) -> Path:
    from connecteurs.brouillon import nom_de_fichier

    return dossier_brouillons(ParametresMessagerie.lire()) / nom_de_fichier(f"envoi-{envoi.pk}")


def rouvrir_brouillon(envoi) -> bool:
    """Rouvre dans le logiciel de messagerie le brouillon déjà créé pour cet envoi."""
    parametres = ParametresMessagerie.lire()
    connecteur = MessagerieBrouillon(dossier_brouillons(parametres),
                                     expediteur_adresse=parametres.expediteur_adresse)
    return connecteur.ouvrir(chemin_brouillon(envoi))


# --- Avertissement d'accueil ----------------------------------------------------------


def avertissement_messagerie():
    """« Messagerie réelle active » quand c'est le cas ; « e-mails en simulation » quand le
    garde-fou global est coupé mais que la messagerie n'est pas prête. Sous le garde-fou,
    rien : le socle affiche déjà « Mode simulation : aucun envoi ne quitte le poste »."""
    from django.urls import reverse

    from apps.socle.avertissements import Avertissement

    if registre.mode_simulation():
        return None
    diagnostic = diagnostiquer()
    url = reverse("documents:messagerie")
    if diagnostic.reel and diagnostic.mode == ModeMessagerie.SMTP:
        return Avertissement("attention", "Messagerie réelle active : les messages confirmés "
                                          "partent vraiment.", url)
    if diagnostic.reel:
        return Avertissement("attention", "Messagerie réelle active (brouillons) : les "
                                          "messages confirmés s'ouvrent dans votre logiciel de "
                                          "messagerie, prêts à partir.", url)
    return Avertissement("attention", "Messagerie en simulation : les e-mails confirmés ne "
                                      "quittent pas le poste. " + " ".join(diagnostic.raisons),
                         url)
