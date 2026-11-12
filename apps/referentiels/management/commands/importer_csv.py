"""Import initial des onglets du Google Sheet exportés en CSV (brief §6.1).

    manage.py importer_csv [--etablissements F] [--contacts F] [--patients F]
                           [--dry-run] [--rapport CHEMIN]

Au moins un fichier. Tout ou rien, dans une transaction ; `--dry-run` déroule l'import
et l'annule. Le rapport ne cite aucune valeur de cellule, seulement des numéros de
ligne. Code de retour non nul si un fichier est illisible.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.referentiels.importation import FichierIllisible, ecrire_texte_atomiquement, importer


class Command(BaseCommand):
    help = "Importe les exports CSV du Google Sheet (établissements, contacts, patients)."

    def add_arguments(self, parser):
        parser.add_argument("--etablissements", metavar="FICHIER")
        parser.add_argument("--contacts", metavar="FICHIER")
        parser.add_argument("--patients", metavar="FICHIER")
        parser.add_argument("--dry-run", action="store_true",
                            help="Simulation : affiche le rapport sans rien écrire en base.")
        parser.add_argument("--rapport", metavar="CHEMIN",
                            help="Écrit aussi le rapport dans ce fichier.")

    def handle(self, *args, etablissements, contacts, patients, dry_run, rapport, **options):
        chemins = {"etablissements": etablissements, "contacts": contacts, "patients": patients}
        if not any(chemins.values()):
            raise CommandError("Indiquez au moins un fichier : --etablissements, --contacts ou --patients.")
        contenus = {}
        for onglet, chemin in chemins.items():
            if chemin:
                try:
                    contenus[onglet] = Path(chemin).read_bytes()
                except OSError as erreur:
                    raise CommandError(f"Fichier {onglet} illisible : {erreur.strerror}") from erreur
        try:
            resultat = importer(**contenus, simulation=dry_run)
        except FichierIllisible as erreur:
            raise CommandError(f"Fichier illisible, rien n'a été écrit — {erreur}") from erreur
        texte = resultat.en_texte()
        self.stdout.write(texte, ending="")
        if rapport:
            ecrire_texte_atomiquement(rapport, texte)
            self.stdout.write(f"Rapport écrit dans {rapport}")
