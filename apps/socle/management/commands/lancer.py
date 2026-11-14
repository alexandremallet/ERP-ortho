"""`manage.py lancer` : migrations, entretien périodique, serveur waitress sur la boucle
locale, fenêtre applicative.

L'adresse d'écoute n'est pas une option : c'est settings.ADRESSE_ECOUTE, et toute
valeur autre que la boucle locale est refusée (brief §10).
"""
import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import threading
import webbrowser
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger("ortho.lancer")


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

    # DÉCISION PROVISOIRE : profil de navigateur séparé, pour isoler cookies et
    # historique de l'application de la navigation ordinaire.
    """
    return [navigateur, f"--app={url}", f"--user-data-dir={profil}", "--no-first-run",
            "--no-default-browser-check"]


def ouvrir_fenetre(url: str) -> None:
    navigateur = trouver_navigateur()
    if navigateur:
        profil = Path(settings.DATA_DIR) / "navigateur"
        profil.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(commande_fenetre(navigateur, url, profil))  # noqa: S603 - liste fixe
    else:
        webbrowser.open(url)


def deja_en_service(arguments: dict) -> bool:
    """Vrai si quelque chose écoute déjà sur le port (cette application ou une autre)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((arguments["host"], arguments["port"])) == 0


# Code de sortie quand le port est pris par un autre programme (lu par le script de
# démarrage à l'ouverture de session, qui affiche alors un message).
CODE_PORT_PRIS = 3


def est_cette_application(arguments: dict, *, delai_s: float = 2.0) -> bool:
    """Interroge la sonde `/sante/` : vrai seulement si c'est bien cette application.

    Requête directe sur la boucle locale, sans mandataire (un proxy système ne doit pas
    s'interposer), sans cookie ; toute réponse inattendue vaut « autre programme ».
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
                return False
            donnees = json.loads(reponse.read(4096).decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, UnicodeDecodeError):
        return False
    return isinstance(donnees, dict) and donnees.get("application") == IDENTIFIANT_APPLICATION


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

    def handle(self, *args, port=None, sans_navigateur=False, sans_entretien=False, **options):
        arguments = arguments_serveur(port)
        url = url_application(arguments)
        if deja_en_service(arguments):
            if not est_cette_application(arguments):
                raise CommandError(message_port_pris(arguments["port"]),
                                   returncode=CODE_PORT_PRIS)
            self.stdout.write(f"L'application tourne déjà sur {url}")
            if not sans_navigateur:
                ouvrir_fenetre(url)
            return
        appliquer_migrations()
        if sans_entretien:
            self.stdout.write("Entretien périodique désactivé (--sans-entretien).")
        else:
            demarrer_entretien()
        demarrer_assistant()
        if not sans_navigateur:
            threading.Timer(1.0, ouvrir_fenetre, args=(url,)).start()
        self.stdout.write(f"Application servie sur {url} (Ctrl+C pour arrêter)")
        try:
            servir(arguments)
        finally:
            arreter_assistant()
            if not sans_entretien:
                arreter_entretien()
