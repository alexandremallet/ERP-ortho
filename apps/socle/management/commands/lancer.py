"""`manage.py lancer` : migrations, entretien périodique, serveur waitress sur la boucle
locale, fenêtre applicative.

L'adresse d'écoute n'est pas une option : c'est settings.ADRESSE_ECOUTE, et toute
valeur autre que la boucle locale est refusée (brief §10).

Réparation automatique (D98) : si le port est tenu par CETTE application mais qu'elle
ne répond plus, `lancer` l'arrête (proprement, puis de force après un délai), ferme les
fenêtres de son profil Chrome dédié, et la redémarre, au lieu de dire « port occupé ».
L'application est reconnue par son fichier témoin, vérifié contre la ligne de commande
et la date de création réelles du processus (voir _processus.py) ; un programme
réellement étranger garde le message « port occupé ».

Fenêtre agrandie à chaque ouverture (D99) : `--start-maximized` (pas le plein écran :
la barre des tâches reste visible), puis vérification que la fenêtre est apparue et
agrandie ; un Chrome du profil resté figé est fermé avant l'ouverture.
"""
import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from apps.socle import demarrage, mise_a_jour

from . import _processus

logger = logging.getLogger("ortho.lancer")

# Patience avant de juger que l'application ne répond plus, puis avant l'arrêt forcé.
DELAI_SONDE_S = 3.0
ESSAIS_SONDE = 2
DELAI_ARRET_S = 15.0
DELAI_DEMARRAGE_S = 90.0


def adresse_locale(adresse: str) -> str:
    """Renvoie `adresse` si c'est une adresse IP de boucle locale, sinon lève CommandError."""
    try:
        ip = ipaddress.ip_address(str(adresse).strip("[]"))
    except ValueError as exc:
        raise CommandError(
            f"Adresse d'écoute refusée : {adresse!r} n'est pas une adresse IP de boucle "
            "locale (attendu : 127.0.0.1).") from exc
    if not ip.is_loopback:
        raise CommandError(f"Adresse d'écoute refusée : {adresse} n'est pas la boucle locale. "
                           "L'application n'écoute que sur 127.0.0.1 (brief §10).")
    return str(ip)


def arguments_serveur(port: int | None = None) -> dict:
    """Arguments passés à waitress.serve ; testable sans démarrer de serveur."""
    port = int(port if port is not None else settings.PORT_ECOUTE)
    if not 1024 <= port <= 65535:
        raise CommandError(f"Port refusé : {port} (attendu : 1024 à 65535).")
    return {
        "host": adresse_locale(settings.ADRESSE_ECOUTE),
        "port": port,
        "ipv6": False,
        "threads": 4,
        "ident": "",  # pas d'en-tête Server
    }


def url_application(arguments: dict) -> str:
    return f"http://{arguments['host']}:{arguments['port']}/"


def candidats_navigateur(environ=None) -> list[Path]:
    """Chrome d'abord (« on fait avec Chrome partout », décision du 13/11/2026), Edge en
    repli ; chemins absolus des installations habituelles."""
    environ = os.environ if environ is None else environ
    candidats = []
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        racine = environ.get(variable)
        if racine:
            candidats.append(Path(racine) / "Google/Chrome/Application/chrome.exe")
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        racine = environ.get(variable)
        if racine:
            candidats.append(Path(racine) / "Microsoft/Edge/Application/msedge.exe")
    return candidats


def trouver_navigateur() -> str | None:
    """Chrome d'abord, Edge à défaut ; None si aucun n'est trouvé."""
    for chemin in candidats_navigateur():
        if chemin.is_file():
            return str(chemin)
    return shutil.which("chrome") or shutil.which("msedge")


def commande_fenetre(navigateur: str, url: str, profil: Path) -> list[str]:
    """Fenêtre applicative, dans un profil dédié (hors dépôt, dans le dossier des données).

    `--start-maximized` (D99) : fenêtre agrandie, barre des tâches visible, même quand le
    profil a mémorisé une fenêtre plus petite ou réduite (vérifié sur Chrome 157). Jamais
    `--start-fullscreen` ni `--kiosk`, qui cacheraient la barre des tâches.

    # DÉCISION PROVISOIRE : profil de navigateur séparé, pour isoler cookies et
    # historique de l'application de la navigation ordinaire.
    """
    return [navigateur, f"--app={url}", f"--user-data-dir={profil}", "--start-maximized",
            "--no-first-run", "--no-default-browser-check"]


def dossier_donnees() -> Path:
    return Path(settings.DATA_DIR)


def chemin_manage() -> Path:
    return Path(settings.BASE_DIR) / "manage.py"


def profil_navigateur() -> Path:
    return dossier_donnees() / "navigateur"


def ouvrir_fenetre(url: str) -> bool:
    """Ouvre la fenêtre de l'application ; rend False si elle n'a pas pu apparaître."""
    navigateur = trouver_navigateur()
    if not navigateur:
        webbrowser.open(url)
        return True
    profil = profil_navigateur()
    profil.mkdir(parents=True, exist_ok=True)
    commande = commande_fenetre(navigateur, url, profil)
    if os.name != "nt":
        subprocess.Popen(commande)  # noqa: S603 - liste fixe
        return True
    try:
        return _processus.ouvrir_fenetre_verifiee(commande, profil)
    except _processus.ProcessusIllisibles:
        logger.warning("fenêtre ouverte sans vérification (processus illisibles)")
        subprocess.Popen(commande)  # noqa: S603 - liste fixe
        return True


def fermer_navigateur() -> int:
    """Ferme les fenêtres du profil Chrome de l'application (jamais le Chrome personnel)."""
    if os.name != "nt":
        return 0
    try:
        return _processus.fermer_navigateur_du_profil(profil_navigateur())
    except _processus.ProcessusIllisibles:
        return 0


def fenetre_ouverte() -> bool:
    """Vrai si une fenêtre du logiciel est ouverte ; vrai aussi dans le doute (une saisie est
    peut-être en cours)."""
    if os.name != "nt":
        return True
    try:
        return bool(_processus.processus_du_profil(profil_navigateur()))
    except _processus.ProcessusIllisibles:
        return True


def arreter_pour_mise_a_jour(delai_s: float = 1.5) -> threading.Thread:
    """Depuis le serveur : laisse partir la page en cours, ferme les fenêtres du logiciel
    puis s'arrête proprement. Le script de mise à jour attend cette fermeture."""
    def _arreter():
        time.sleep(delai_s)
        try:
            fermer_navigateur()
        except Exception as erreur:  # noqa: BLE001 - l'arrêt doit suivre
            logger.warning("fenêtres non fermées (%s)", type(erreur).__name__)
        temoin = _processus.lire_temoin(dossier_donnees())
        if temoin is not None:
            _processus.demander_arret(dossier_donnees(), temoin)

    fil = threading.Thread(target=_arreter, name="ortho-mise-a-jour", daemon=True)
    fil.start()
    return fil


def deja_en_service(arguments: dict) -> bool:
    """Vrai si quelque chose écoute déjà sur le port (cette application ou une autre)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((arguments["host"], arguments["port"])) == 0


# Codes de sortie lus par les scripts de lancement et de relance (demarrage.py).
CODE_PORT_PRIS = demarrage.CODE_PORT_PRIS
CODE_FENETRE_IMPOSSIBLE = demarrage.CODE_FENETRE_IMPOSSIBLE
CODE_ARRET_IMPOSSIBLE = demarrage.CODE_ARRET_IMPOSSIBLE


def etat_sonde(arguments: dict, *, delai_s: float = 2.0) -> str:
    """Interroge la sonde `/sante/` : « oui » (cette application), « autre » (un autre
    programme a répondu), « muet » (pas de réponse dans le délai).

    Requête directe sur la boucle locale, sans mandataire (un proxy système ne doit pas
    s'interposer), sans cookie ; toute réponse inattendue vaut « autre ».
    """
    import json
    import urllib.error
    import urllib.request

    from apps.socle.middleware import CHEMIN_SANTE, IDENTIFIANT_APPLICATION

    url = url_application(arguments).rstrip("/") + CHEMIN_SANTE
    ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with ouvreur.open(url, timeout=delai_s) as reponse:  # noqa: S310 - boucle locale
            if reponse.status != 200:
                return "autre"
            donnees = json.loads(reponse.read(4096).decode("utf-8"))
    except urllib.error.HTTPError:
        return "autre"
    except (urllib.error.URLError, OSError):
        return "muet"
    except (ValueError, UnicodeDecodeError):
        return "autre"
    if isinstance(donnees, dict) and donnees.get("application") == IDENTIFIANT_APPLICATION:
        return "oui"
    return "autre"


def est_cette_application(arguments: dict, *, delai_s: float = 2.0) -> bool:
    """Vrai seulement si la sonde `/sante/` répond comme cette application."""
    return etat_sonde(arguments, delai_s=delai_s) == "oui"


def repond(arguments: dict, *, essais: int = ESSAIS_SONDE, delai_s: float = DELAI_SONDE_S) -> str:
    """Comme `etat_sonde`, avec de la patience : une application seulement occupée a
    plusieurs chances de répondre avant d'être jugée bloquée."""
    etat = "muet"
    for _ in range(max(1, essais)):
        etat = etat_sonde(arguments, delai_s=delai_s)
        if etat != "muet":
            break
    return etat


def identifier(arguments: dict) -> "_processus.Diagnostic | None":
    """Reconnaît notre serveur (fichier témoin vérifié) ; None si Windows ne permet pas
    de lire les processus : on ne touche alors à rien."""
    try:
        return _processus.identifier_serveur(dossier_donnees(), arguments["port"],
                                             chemin_manage())
    except _processus.ProcessusIllisibles:
        return None


def temoin_present() -> bool:
    return _processus.chemin_temoin(dossier_donnees()).is_file()


def arreter_serveur(diagnostic, delai_arret_s: float) -> str:
    return _processus.arreter_serveur(dossier_donnees(), diagnostic,
                                      delai_propre_s=delai_arret_s)


def serveur_toujours_vivant(diagnostic) -> bool:
    serveur = diagnostic.serveur if diagnostic else None
    if serveur is None:
        return False
    try:
        return _processus.processus_vivant(serveur.pid, serveur.creation)
    except _processus.ProcessusIllisibles:
        return False


def attendre(condition, delai_s: float, pas_s: float = 0.5) -> bool:
    limite = time.monotonic() + delai_s
    while True:
        if condition():
            return True
        if time.monotonic() >= limite:
            return False
        time.sleep(pas_s)


def message_arret_impossible() -> str:
    return ("L'application est bloquée et ne s'arrête pas, même de force. Redémarrez "
            "l'ordinateur : vos données ne risquent rien.")


def message_fenetre_impossible() -> str:
    return ("L'application tourne, mais sa fenêtre ne s'ouvre pas. Double-cliquez sur "
            "l'icône « Relancer Gestion orthophonique » du bureau.")


def message_port_pris(port: int) -> str:
    suivant = port + 1 if port < 65535 else 8766
    return (f"Le port {port} est déjà occupé par un autre programme que cette application : "
            "la fenêtre n'est pas ouverte, pour ne pas afficher ce programme à sa place.\n"
            f"Choisissez un autre port, par exemple : définissez la variable "
            f"d'environnement ORTHO_PORT={suivant} (ou lancez « manage.py lancer --port "
            f"{suivant} »), puis relancez. Si l'application démarre à l'ouverture de session, "
            "relancez ensuite « manage.py installer_demarrage » pour retenir ce port.")


def appliquer_migrations() -> None:
    call_command("migrate", interactive=False, verbosity=1)


def demarrer_entretien() -> None:
    """Planificateur de l'entretien périodique (brief §11) : un passage tout de suite,
    puis toutes les settings.ENTRETIEN_INTERVALLE_MINUTES, tant que le serveur tourne."""
    from apps.socle import entretien

    entretien.demarrer()


def arreter_entretien() -> None:
    from apps.socle import entretien

    entretien.arreter()


def demarrer_assistant() -> None:
    """Travailleur de l'assistant (file traitée en arrière-plan, un fil unique). Ne fait
    rien si settings.ASSISTANT_TRAVAILLEUR_AUTO est faux (tests) ; ne traite rien tant
    que l'assistant est éteint."""
    from apps.assistant import travailleur

    travailleur.demarrer()


def arreter_assistant() -> None:
    from apps.assistant import travailleur

    travailleur.arreter()


def servir(arguments: dict) -> None:
    from waitress import serve

    from config.wsgi import application

    serve(application, **arguments)


def ecrire_temoin(port: int):
    """Témoin du serveur (voir _processus.py) ; None si impossible : le serveur tourne
    alors sans, et ne pourra pas être relancé automatiquement."""
    try:
        return _processus.ecrire_temoin(dossier_donnees(), port)
    except (OSError, _processus.ProcessusIllisibles) as erreur:
        logger.warning("témoin du serveur non écrit (%s)", type(erreur).__name__)
        return None


def demarrer_surveillance(temoin):
    """Fil qui arrête le serveur, comme un Ctrl+C, sur demande de `relancer`."""
    if temoin is None:
        return None
    _processus.effacer_demande_arret(dossier_donnees())
    return _processus.SurveillanceArret(dossier_donnees(), temoin.jeton).demarrer()


class Command(BaseCommand):
    help = "Applique les migrations et démarre l'application sur 127.0.0.1."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=None,
                            help=f"Port local (défaut : {settings.PORT_ECOUTE}).")
        parser.add_argument("--sans-navigateur", action="store_true",
                            help="N'ouvre pas la fenêtre de l'application.")
        parser.add_argument("--sans-entretien", action="store_true",
                            help="Ne lance pas l'entretien périodique (envois en attente, "
                                 "tâches, sauvegarde quotidienne).")
        parser.add_argument("--delai-arret", type=float, default=DELAI_ARRET_S,
                            help="Secondes laissées à une application bloquée pour "
                                 "s'arrêter proprement avant l'arrêt forcé "
                                 f"(défaut : {DELAI_ARRET_S:g}).")

    def handle(self, *args, port=None, sans_navigateur=False, sans_entretien=False,
               delai_arret=DELAI_ARRET_S, **options):
        arguments = arguments_serveur(port)
        url = url_application(arguments)
        if deja_en_service(arguments):
            if repond(arguments) == "oui":
                if not sans_navigateur and self.mettre_a_jour_en_service(arguments, delai_arret):
                    return
                self.stdout.write(f"L'application tourne déjà sur {url}")
                if not sans_navigateur:
                    self.ouvrir(url)
                return
            diagnostic = identifier(arguments)
            if diagnostic is None or diagnostic.serveur is None or diagnostic.etranger:
                raise CommandError(message_port_pris(arguments["port"]),
                                   returncode=CODE_PORT_PRIS)
            self.stdout.write("L'application ne répond plus : je l'arrête, puis je la "
                              "redémarre. Vos données ne risquent rien.")
            self.arreter(diagnostic, delai_arret)
            fermer_navigateur()
            if not attendre(lambda: not deja_en_service(arguments), 10.0):
                raise CommandError(message_port_pris(arguments["port"]),
                                   returncode=CODE_PORT_PRIS)
        elif temoin_present():
            diagnostic = identifier(arguments)
            if (diagnostic is not None and diagnostic.serveur is not None
                    and diagnostic.temoin is not None
                    and diagnostic.temoin.port != arguments["port"]):
                # Notre serveur tourne sur un autre port (réglage changé) : même base, on
                # l'arrête avant d'en démarrer un sur le nouveau port.
                self.arreter(diagnostic, delai_arret)
            elif diagnostic is not None and diagnostic.serveur is not None:
                # Un autre lancement est en cours (migrations…) : on l'attend.
                self.stdout.write("L'application est en train de démarrer : j'attends.")
                pret = attendre(lambda: (deja_en_service(arguments)
                                         and etat_sonde(arguments) == "oui")
                                or not serveur_toujours_vivant(diagnostic), DELAI_DEMARRAGE_S)
                if pret and serveur_toujours_vivant(diagnostic):
                    if not sans_navigateur:
                        self.ouvrir(url)
                    return
                if serveur_toujours_vivant(diagnostic):
                    self.stdout.write("Le démarrage précédent est resté bloqué : je l'arrête.")
                    self.arreter(diagnostic, delai_arret)
        if not sans_navigateur and mise_a_jour.installer_a_l_ouverture():
            self.stdout.write("Nouvelle version : installation, puis réouverture.")
            return
        self.servir(arguments, url, sans_navigateur=sans_navigateur,
                    sans_entretien=sans_entretien)

    def mettre_a_jour_en_service(self, arguments: dict, delai_arret_s: float) -> bool:
        """Icône double-cliquée alors que le logiciel tourne en arrière-plan, fenêtre fermée :
        bon moment pour installer une version déjà téléchargée (D140). Jamais si une fenêtre
        est ouverte ni si notre serveur n'est pas reconnu."""
        if not mise_a_jour.active() or fenetre_ouverte():
            return False
        diagnostic = identifier(arguments)
        if diagnostic is None or diagnostic.serveur is None:
            return False
        if not mise_a_jour.lancer_installation():
            return False
        self.stdout.write("Nouvelle version : installation, puis réouverture.")
        self.arreter(diagnostic, delai_arret_s)
        return True

    def ouvrir(self, url: str) -> None:
        if ouvrir_fenetre(url) is False:
            raise CommandError(message_fenetre_impossible(),
                               returncode=CODE_FENETRE_IMPOSSIBLE)

    def arreter(self, diagnostic, delai_arret_s: float) -> None:
        resultat = arreter_serveur(diagnostic, delai_arret_s)
        if resultat == "echec":
            raise CommandError(message_arret_impossible(), returncode=CODE_ARRET_IMPOSSIBLE)
        self.stdout.write("Ancienne application arrêtée"
                          + (" proprement." if resultat == "propre" else " de force."))

    def servir(self, arguments: dict, url: str, *, sans_navigateur: bool,
               sans_entretien: bool) -> None:
        temoin = ecrire_temoin(arguments["port"])
        surveillance = None
        try:
            appliquer_migrations()
            if sans_entretien:
                self.stdout.write("Entretien périodique désactivé (--sans-entretien).")
            else:
                demarrer_entretien()
            demarrer_assistant()
            surveillance = demarrer_surveillance(temoin)
            if not sans_navigateur:
                minuterie = threading.Timer(1.0, ouvrir_fenetre, args=(url,))
                minuterie.daemon = True
                minuterie.start()
            self.stdout.write(f"Application servie sur {url} (Ctrl+C pour arrêter)")
            try:
                servir(arguments)
            except KeyboardInterrupt:
                if surveillance is None or not surveillance.declenchee:
                    raise
            finally:
                arreter_assistant()
                if not sans_entretien:
                    arreter_entretien()
            if surveillance is not None and surveillance.declenchee:
                self.stdout.write("Application arrêtée pour être relancée.")
        finally:
            if surveillance is not None:
                surveillance.arreter()
            if temoin is not None:
                _processus.effacer_temoin(dossier_donnees(), temoin.jeton)
