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


def trouver_navigateur() -> str | None:
    """Edge d'abord (brief §11), Chrome à défaut ; None si aucun n'est trouvé."""
    candidats = []
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        racine = os.environ.get(variable)
        if racine:
            candidats.append(Path(racine) / "Microsoft/Edge/Application/msedge.exe")
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        racine = os.environ.get(variable)
        if racine:
            candidats.append(Path(racine) / "Google/Chrome/Application/chrome.exe")
    for chemin in candidats:
        if chemin.is_file():
            return str(chemin)
    return shutil.which("msedge") or shutil.which("chrome")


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
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((arguments["host"], arguments["port"])) == 0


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
            self.stdout.write(f"L'application tourne déjà sur {url}")
            if not sans_navigateur:
                ouvrir_fenetre(url)
            return
        appliquer_migrations()
        if sans_entretien:
            self.stdout.write("Entretien périodique désactivé (--sans-entretien).")
        else:
            demarrer_entretien()
        if not sans_navigateur:
            threading.Timer(1.0, ouvrir_fenetre, args=(url,)).start()
        self.stdout.write(f"Application servie sur {url} (Ctrl+C pour arrêter)")
        try:
            servir(arguments)
        finally:
            if not sans_entretien:
                arreter_entretien()
