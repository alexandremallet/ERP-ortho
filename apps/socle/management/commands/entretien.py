"""manage.py entretien [--dry-run]

Un passage unique de l'entretien périodique (settings.ENTRETIEN_FONCTIONS), puis le
rapport : utile pour vérifier à la main ce que le planificateur de `lancer` exécute.
Avec --dry-run : liste les fonctions et dit si elles s'importent, sans en lancer aucune.
"""
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils.module_loading import import_string

from apps.socle import entretien


class Command(BaseCommand):
    help = "Lance une fois les fonctions d'entretien périodique et affiche le rapport."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Liste les fonctions sans en exécuter aucune.")

    def handle(self, *args, dry_run=False, **options):
        if dry_run:
            self.stdout.write("Simulation (--dry-run) : aucune fonction n'est exécutée.")
            for chemin in settings.ENTRETIEN_FONCTIONS:
                try:
                    import_string(chemin)
                    etat = "importable"
                except ImportError as erreur:
                    etat = f"introuvable ({type(erreur).__name__})"
                self.stdout.write(f"  {chemin} : {etat}")
            return
        rapport = entretien.executer_tout()
        self.stdout.write("\n".join(rapport.lignes()))
        if rapport.reussi:
            self.stdout.write(self.style.SUCCESS("Entretien terminé sans erreur."))
        else:
            self.stderr.write(f"{len(rapport.en_echec)} fonction(s) en échec : "
                              "voir le journal technique.")
