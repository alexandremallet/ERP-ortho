"""`manage.py assistant_traiter [--limite N]` : vide à la main la file de l'assistant."""
from django.core.management.base import BaseCommand

from apps.assistant import services


class Command(BaseCommand):
    help = "Traite les demandes en file de l'assistant (toutes, ou les N premières)."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, default=None,
                            help="Nombre maximal de demandes à traiter.")

    def handle(self, *args, limite=None, **options):
        courant = services.etat()
        if not courant.actif:
            self.stdout.write(f"Assistant non actif : {courant.raison}")
        services.reprendre_demandes_interrompues()
        n = services.traiter_file(limite=limite)
        self.stdout.write(f"{n} demande(s) traitée(s).")
