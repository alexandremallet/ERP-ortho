"""Jeu de données fictives des référentiels (brief §10 « Développement »).

    manage.py donnees_fictives [--graine N] [--exporter-csv DOSSIER] [--sans-doublons]
                               [--dry-run] [--forcer]

Sans `--exporter-csv` : écrit le jeu en base (idempotent). Refuse si la base contient
des patients qui ne viennent pas du jeu fictif, sauf `--forcer`.
Avec `--exporter-csv` : écrit seulement les trois CSV de même forme que le Google
Sheet, doublons compris sauf `--sans-doublons` ; la base n'est pas touchée.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.referentiels import fictif


class _Annulation(Exception):
    """Annule la transaction d'un --dry-run."""


class Command(BaseCommand):
    help = "Génère un jeu de données fictives (base ou CSV de forme Google Sheet)."

    def add_arguments(self, parser):
        parser.add_argument("--graine", type=int, default=1)
        parser.add_argument("--exporter-csv", metavar="DOSSIER",
                            help="Écrit les CSV dans ce dossier au lieu de remplir la base.")
        parser.add_argument("--sans-doublons", action="store_true",
                            help="CSV sans les doublons et anomalies de test.")
        parser.add_argument("--dry-run", action="store_true", help="Simulation : rien n'est écrit.")
        parser.add_argument("--forcer", action="store_true",
                            help="Écrit même si la base contient des patients non fictifs.")

    def handle(self, *args, graine, exporter_csv, sans_doublons, dry_run, forcer, **options):
        jeu = fictif.generer(graine)
        entete = "[simulation, rien n'a été écrit] " if dry_run else ""
        if exporter_csv:
            if dry_run:
                contenus = fictif.lignes_csv(jeu, avec_doublons=not sans_doublons)
                for nom, texte in contenus.items():
                    lignes = texte.count("\n") - 1
                    self.stdout.write(f"{entete}{exporter_csv}/{nom} : {lignes} ligne(s)")
                return
            for chemin in fictif.exporter_csv(jeu, exporter_csv, avec_doublons=not sans_doublons):
                self.stdout.write(f"Écrit : {chemin}")
            return

        try:
            with transaction.atomic():
                crees = fictif.enregistrer(jeu, forcer=forcer)
                if dry_run:
                    raise _Annulation
        except _Annulation:
            pass
        except fictif.BaseNonFictive as erreur:
            raise CommandError(f"{erreur} Utilisez --forcer pour passer outre.") from erreur
        detail = ", ".join(f"{nombre} {quoi}" for quoi, nombre in crees.items())
        self.stdout.write(f"{entete}Jeu fictif (graine {graine}) : créés {detail}.")
