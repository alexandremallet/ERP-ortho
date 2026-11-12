"""Écrit un classeur de suivi des factures FICTIF, de même forme que le classeur réel
(brief annexe F, §10 « Développement ») :

    manage.py classeur_fictif CHEMIN [--graine N]

Refuse d'écrire dans le dépôt ailleurs que dans le dossier ``sorties/``.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.facturation.classeur_fictif import generer, lignes_fictives


def _dans(chemin: Path, dossier: Path) -> bool:
    try:
        chemin.relative_to(dossier)
        return True
    except ValueError:
        return False


class Command(BaseCommand):
    help = "Écrit un classeur de suivi des factures fictif (.xlsx), sans aucune donnée réelle."

    def add_arguments(self, parser):
        parser.add_argument("chemin", metavar="CHEMIN")
        parser.add_argument("--graine", type=int, default=1,
                            help="Graine de l'ordre des lignes (1 par défaut).")

    def handle(self, *args, chemin, graine, **options):
        cible = Path(chemin).resolve()
        depot = Path(settings.BASE_DIR).resolve()
        if _dans(cible, depot) and not _dans(cible, depot / "sorties"):
            raise CommandError("Dans le dépôt, le classeur fictif s'écrit seulement sous sorties/.")
        if cible.suffix.lower() != ".xlsx":
            raise CommandError("Le classeur s'écrit au format .xlsx.")
        generer(cible, graine=graine)
        self.stdout.write(f"Classeur fictif écrit : {cible} ({len(lignes_fictives(graine))} "
                          "lignes dans « SUIVI FACTURES »)")
