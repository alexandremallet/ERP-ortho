"""`manage.py relancer` : relance propre du logiciel bloqué (D98).

Lancé par l'icône « Relancer Gestion orthophonique » du bureau (script
`relancer-ortho.vbs`, sans console), dans cet ordre :

1. arrête l'ancien serveur de l'application, reconnu par son fichier témoin vérifié
   (ligne de commande et date de création réelles) : proprement d'abord, de force
   seulement après un délai. Un programme étranger qui tient le port n'est jamais
   arrêté : message « port occupé » ;
2. ferme les fenêtres Chrome du profil dédié de l'application, et seulement celles-là
   (jamais le Chrome personnel) ;
3. redémarre le serveur en arrière-plan, attend qu'il réponde, puis rouvre la fenêtre,
   agrandie.

Aucune donnée n'est touchée, rien n'est réinstallé. Les codes de sortie sont lus par le
script, qui affiche une phrase simple (voir apps/socle/demarrage.py).
"""
import os
import subprocess
import sys

from django.core.management.base import BaseCommand, CommandError

from apps.socle import demarrage

from . import lancer

DELAI_PORT_LIBRE_S = 10.0


def demarrer_serveur_detache(port: int) -> subprocess.Popen:
    """Démarre `manage.py lancer` en arrière-plan, sans fenêtre, détaché de cette
    commande (il continue de tourner quand elle se termine)."""
    dossier = lancer.dossier_donnees()
    dossier.mkdir(parents=True, exist_ok=True)
    commande = [sys.executable, str(lancer.chemin_manage()), "lancer", "--port", str(port),
                "--sans-navigateur"]
    environ = dict(os.environ)
    environ["ORTHO_DATA_DIR"] = str(dossier)
    drapeaux = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    hors_du_groupe = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    for supplement in ((hors_du_groupe, 0) if hors_du_groupe else (0,)):
        try:
            return subprocess.Popen(  # noqa: S603 - liste fixe
                commande, cwd=str(dossier), env=environ, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=drapeaux | supplement, close_fds=True)
        except OSError:
            if supplement == 0:
                raise
    raise RuntimeError("inaccessible")  # pragma: no cover


class Command(BaseCommand):
    help = ("Relance proprement l'application : arrête l'ancienne si elle est bloquée, "
            "ferme ses fenêtres, la redémarre et rouvre sa fenêtre.")

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=None, help="Port local.")
        parser.add_argument("--sans-navigateur", action="store_true",
                            help="Ne rouvre pas la fenêtre.")
        parser.add_argument("--delai-arret", type=float, default=lancer.DELAI_ARRET_S,
                            help="Secondes laissées pour un arrêt propre avant l'arrêt "
                                 f"forcé (défaut : {lancer.DELAI_ARRET_S:g}).")
        parser.add_argument("--delai-demarrage", type=float, default=lancer.DELAI_DEMARRAGE_S,
                            help="Secondes d'attente du redémarrage (défaut : "
                                 f"{lancer.DELAI_DEMARRAGE_S:g}).")

    def handle(self, *args, port=None, sans_navigateur=False,
               delai_arret=lancer.DELAI_ARRET_S, delai_demarrage=lancer.DELAI_DEMARRAGE_S,
               **options):
        arguments = lancer.arguments_serveur(port)
        url = lancer.url_application(arguments)

        # 1. L'ancien serveur.
        diagnostic = lancer.identifier(arguments)
        if diagnostic is None:
            if lancer.deja_en_service(arguments):
                raise CommandError(
                    "Impossible de vérifier quel programme tourne : rien n'a été arrêté. "
                    + lancer.message_arret_impossible(),
                    returncode=demarrage.CODE_ARRET_IMPOSSIBLE)
        elif diagnostic.serveur is None and diagnostic.etranger:
            raise CommandError(lancer.message_port_pris(arguments["port"]),
                               returncode=demarrage.CODE_PORT_PRIS)
        elif diagnostic.serveur is not None:
            self.stdout.write("Arrêt de l'application…")
            resultat = lancer.arreter_serveur(diagnostic, delai_arret)
            if resultat == "echec":
                raise CommandError(lancer.message_arret_impossible(),
                                   returncode=demarrage.CODE_ARRET_IMPOSSIBLE)
            self.stdout.write("Application arrêtée"
                              + (" proprement." if resultat == "propre" else " de force."))

        # 2. Les fenêtres de son profil Chrome (et seulement celles-là).
        fermees = lancer.fermer_navigateur()
        if fermees:
            self.stdout.write("Fenêtres de l'application fermées.")

        if not lancer.attendre(lambda: not lancer.deja_en_service(arguments),
                               DELAI_PORT_LIBRE_S):
            raise CommandError(lancer.message_port_pris(arguments["port"]),
                               returncode=demarrage.CODE_PORT_PRIS)

        # 3. Redémarrage, puis fenêtre.
        self.stdout.write("Redémarrage…")
        processus = demarrer_serveur_detache(arguments["port"])
        pret = lancer.attendre(
            lambda: processus.poll() is not None or (
                lancer.deja_en_service(arguments) and lancer.etat_sonde(arguments) == "oui"),
            delai_demarrage)
        if not pret or processus.poll() is not None:
            raise CommandError(
                "Le logiciel n'a pas pu redémarrer. Redémarrez l'ordinateur ; vos données "
                "ne risquent rien.", returncode=demarrage.CODE_DEMARRAGE_IMPOSSIBLE)
        if not sans_navigateur and lancer.ouvrir_fenetre(url) is False:
            raise CommandError(lancer.message_fenetre_impossible(),
                               returncode=demarrage.CODE_FENETRE_IMPOSSIBLE)
        self.stdout.write(f"Le logiciel a été relancé ({url}).")
