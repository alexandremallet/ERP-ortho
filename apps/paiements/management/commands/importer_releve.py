"""Import d'un relevé bancaire exporté (brief §6.6, revue hebdomadaire, étape 1).

    manage.py importer_releve FICHIER [--format ofx|csv] [--dry-run]

Tout ou rien ; `--dry-run` lit le fichier et affiche les compteurs sans rien écrire.
Le rapport ne cite aucun libellé d'opération. Rien n'est rapproché : les propositions
se valident dans la revue hebdomadaire.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.paiements.releves import ReleveDejaImporte, importer_releve
from regles.releves import ReleveIllisible


class Command(BaseCommand):
    help = "Importe un relevé bancaire OFX ou CSV (sans rien rapprocher)."

    def add_arguments(self, parser):
        parser.add_argument("fichier", metavar="FICHIER")
        parser.add_argument("--format", choices=["ofx", "csv"],
                            help="Format du fichier ; détecté s'il est absent.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Simulation : affiche le rapport sans rien écrire.")

    def handle(self, *args, fichier, format, dry_run, **options):
        chemin = Path(fichier)
        try:
            contenu = chemin.read_bytes()
        except OSError as erreur:
            raise CommandError(f"Fichier illisible : {erreur.strerror}") from erreur
        try:
            rapport = importer_releve(contenu, nom=chemin.name, format=format,
                                      simulation=dry_run)
        except ReleveIllisible as erreur:
            raise CommandError(f"Relevé illisible, rien n'a été écrit — {erreur}") from erreur
        except ReleveDejaImporte as erreur:
            raise CommandError(str(erreur)) from erreur
        self.stdout.write(rapport.en_texte(), ending="")
