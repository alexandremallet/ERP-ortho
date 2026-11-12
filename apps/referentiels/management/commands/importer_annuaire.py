"""Import local de l'Annuaire Santé (brief §9) : voir l'aide de la commande.

    manage.py importer_annuaire --personnes FICHIER [--mssante FICHIER] [--dry-run]
    manage.py importer_annuaire --telecharger [--dry-run]

Aucun appel réseau ici : les fichiers sont lus sur le disque. ``--telecharger`` passe
par ``connecteurs.registre.annuaire()`` : fichiers fictifs en simulation ; hors
simulation, aucun téléchargement automatique n'existe encore.
"""
import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.referentiels import annuaire
from connecteurs import registre
from connecteurs.annuaire import (NOM_FICHIER_MSSANTE, NOM_FICHIER_PERSONNES, SOURCE_MSSANTE,
                                  SOURCE_PERSONNES)
from connecteurs.base import ConnecteurReelIndisponible, ErreurReseau

MODE_D_EMPLOI = f"""\
Importe l'Annuaire Santé (fichiers publics de l'Agence du numérique en santé) dans un
fichier local séparé, interrogé sans réseau (dossier des données, sous-dossier
« annuaire », hors sauvegardes : données publiques, retéléchargeables).

Mode d'emploi :
  1. Téléchargez à la main, depuis data.gouv.fr, les deux fichiers :
       - « {NOM_FICHIER_PERSONNES} » (~830 Mo, professionnels et activités)
         {SOURCE_PERSONNES}
       - « {NOM_FICHIER_MSSANTE} » (~95 Mo, boîtes aux lettres MSSanté)
         {SOURCE_MSSANTE}
     (décompressez-les s'ils sont livrés en archive zip).
  2. Lancez :
       manage.py importer_annuaire --personnes {NOM_FICHIER_PERSONNES} --mssante {NOM_FICHIER_MSSANTE}
     Ajoutez --dry-run pour lire et compter sans rien écrire.
  3. Les fichiers téléchargés peuvent ensuite être supprimés.

Seuls les médecins (code profession 10) et leurs boîtes MSSanté sont gardés. L'import
remplace l'annuaire en place d'un bloc ; s'il échoue, l'ancien reste intact.
"""


class Command(BaseCommand):
    help = MODE_D_EMPLOI

    def create_parser(self, prog_name, subcommand, **kwargs):
        from argparse import RawDescriptionHelpFormatter

        parser = super().create_parser(prog_name, subcommand, **kwargs)
        parser.formatter_class = RawDescriptionHelpFormatter
        return parser

    def add_arguments(self, parser):
        parser.add_argument("--personnes", metavar="FICHIER",
                            help=f"Fichier « {NOM_FICHIER_PERSONNES} ».")
        parser.add_argument("--mssante", metavar="FICHIER",
                            help=f"Fichier « {NOM_FICHIER_MSSANTE} » (facultatif ; s'il est "
                                 "omis, les boîtes de l'annuaire en place sont reprises).")
        parser.add_argument("--profession", action="append", dest="professions",
                            metavar="CODE", help="Code profession à garder (10 = médecin, "
                                                 "par défaut). Répétable.")
        parser.add_argument("--telecharger", action="store_true",
                            help="Télécharge les fichiers par le connecteur (simulation : "
                                 "fichiers fictifs) puis les importe.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Lit et compte sans rien écrire.")

    def handle(self, *args, personnes, mssante, professions, telecharger, dry_run, **options):
        professions = tuple(professions or annuaire.PROFESSIONS_PAR_DEFAUT)
        if telecharger:
            if personnes or mssante:
                raise CommandError("--telecharger s'utilise sans --personnes ni --mssante.")
            self._telecharger_puis_importer(professions, dry_run)
            return
        if not personnes:
            raise CommandError("Indiquez le fichier des professionnels : --personnes FICHIER "
                               "(voir --help pour le mode d'emploi).")
        self._importer(Path(personnes), Path(mssante) if mssante else None, professions, dry_run)

    def _importer(self, personnes, mssante, professions, dry_run):
        try:
            rapport = annuaire.importer(personnes=personnes, mssante=mssante,
                                        professions=professions, dry_run=dry_run)
        except annuaire.ErreurAnnuaire as erreur:
            raise CommandError(f"{erreur} L'annuaire en place n'a pas été modifié.") from erreur
        except OSError as erreur:
            raise CommandError(f"Fichier illisible ({erreur.strerror or erreur}). L'annuaire "
                               "en place n'a pas été modifié.") from erreur
        self.stdout.write(rapport.en_texte(), ending="")
        if not dry_run:
            self.stdout.write(annuaire.etat().en_texte())

    def _telecharger_puis_importer(self, professions, dry_run):
        try:
            connecteur = registre.annuaire()
        except ConnecteurReelIndisponible as erreur:
            raise CommandError(str(erreur)) from erreur
        racine = annuaire.dossier().parent  # dossier des données, hors dépôt
        racine.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=racine, prefix=".annuaire-telechargement-") as dossier:
            try:
                fichiers = connecteur.telecharger(Path(dossier))
            except ErreurReseau as erreur:
                raise CommandError(f"Téléchargement impossible : {erreur}") from erreur
            if fichiers.simule:
                self.stdout.write("Simulation : fichiers fictifs, aucun appel réseau.")
            self._importer(fichiers.personnes, fichiers.mssante, professions, dry_run)
