"""Jeu de démonstration complet et fictif, pour essayer l'application à la main.

    manage.py demonstration [--graine N] [--date AAAA-MM-JJ] [--forcer]
                            [--sans-navigateur] [--dry-run]

Garde-fous (la base réelle n'est jamais peuplée par mégarde) :
- ``ORTHO_DATA_DIR`` doit être défini explicitement, et pas sur le dossier de données
  par défaut (%LOCALAPPDATA%\\OrthoGestion) ;
  # DÉCISION PROVISOIRE : second garde-fou demandé par l'orchestration, en plus du
  # premier ; il n'a pas d'option pour être levé.
- refus si la base contient des patients qui ne viennent pas du jeu fictif
  (reconnaissance de ``apps.referentiels.fictif`` : lieu de vie marqué fictif), sauf
  ``--forcer`` ; # DÉCISION PROVISOIRE : ``--forcer`` ne lève que ce garde-fou, comme
  ``donnees_fictives --forcer`` ;
- refus si les migrations ne sont pas appliquées.

Idempotente pour une graine donnée. ``--dry-run`` construit le jeu dans une transaction
annulée, avec des documents écrits dans un dossier temporaire supprimé ensuite : rien
ne reste. Sans navigateur Edge ou Chrome (ou avec ``--sans-navigateur``), les PDF sont
des PDF minimaux.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import override_settings

from apps.referentiels import fictif
from apps.socle import demonstration


class _Annulation(Exception):
    """Annule la transaction d'un --dry-run."""


def dossier_par_defaut() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "OrthoGestion"


def _meme_dossier(a: Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class Command(BaseCommand):
    help = "Construit un jeu de démonstration complet et fictif (jamais dans la base réelle)."

    def add_arguments(self, parser):
        parser.add_argument("--graine", type=int, default=1)
        parser.add_argument("--date", dest="jour", type=date.fromisoformat, default=None,
                            help="Date du jour de la démonstration (AAAA-MM-JJ) ; "
                                 "aujourd'hui par défaut.")
        parser.add_argument("--forcer", action="store_true",
                            help="Construit même si la base contient des patients non fictifs.")
        parser.add_argument("--sans-navigateur", action="store_true",
                            help="PDF minimaux, sans lancer Edge ou Chrome.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Simulation : construit puis annule tout, rien n'est écrit.")

    def _garde_fous(self, forcer: bool) -> None:
        explicite = (os.environ.get("ORTHO_DATA_DIR") or "").strip()
        if not explicite:
            raise CommandError(
                "ORTHO_DATA_DIR n'est pas défini : la démonstration ne peuple jamais le "
                "dossier de données par défaut. Exemple : set ORTHO_DATA_DIR=C:\\OrthoDemo")
        if _meme_dossier(Path(explicite), dossier_par_defaut()) or _meme_dossier(
                Path(settings.DATA_DIR), dossier_par_defaut()):
            raise CommandError(
                "ORTHO_DATA_DIR désigne le dossier de données par défaut : choisissez un "
                "dossier réservé à la démonstration.")
        if not _meme_dossier(Path(settings.DATA_DIR), Path(explicite)):
            raise CommandError("Le dossier de données chargé ne correspond pas à ORTHO_DATA_DIR.")
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Base non migrée : lancez d'abord « manage.py migrate ».")
        deja = demonstration.marqueur() is not None  # base déjà construite par ce jeu
        if not forcer and not deja and fictif.base_contient_des_donnees_non_fictives():
            raise CommandError(
                "La base contient des patients qui ne viennent pas du jeu fictif : rien n'a "
                "été écrit. Utilisez --forcer pour passer outre (base d'essai seulement).")

    def handle(self, *args, graine, jour, forcer, sans_navigateur, dry_run, **options):
        self._garde_fous(forcer)
        generer_pdf = demonstration.pdf_minimal if sans_navigateur else None
        try:
            if dry_run:
                resume = self._simulation(graine, jour, generer_pdf, forcer)
            else:
                resume = demonstration.peupler(graine=graine, aujourd_hui=jour,
                                               generer_pdf=generer_pdf, forcer=forcer)
        except (demonstration.DemonstrationImpossible, fictif.BaseNonFictive) as erreur:
            raise CommandError(str(erreur)) from erreur

        entete = "[simulation, rien n'a été écrit] " if dry_run else ""
        lignes = resume.lignes()
        self.stdout.write(entete + lignes[0])
        for ligne in lignes[1:]:
            self.stdout.write(ligne)
        if dry_run:
            return
        if sans_navigateur and not resume.deja_present:
            self.stdout.write("  PDF : minimaux (--sans-navigateur).")
        if resume.mot_de_passe:
            self.stdout.write(f"Compte de démonstration créé : « {resume.utilisateur} », mot de "
                              f"passe « {resume.mot_de_passe} » (affiché une seule fois).")
        dossier = os.environ.get("ORTHO_DATA_DIR")
        self.stdout.write("Marche à suivre :")
        self.stdout.write(f"  set ORTHO_DATA_DIR={dossier}")
        self.stdout.write("  .venv\\Scripts\\python.exe manage.py lancer")

    def _simulation(self, graine, jour, generer_pdf, forcer):
        """Construit le jeu puis annule la transaction ; les fichiers (documents, boîte
        d'envoi simulée) vont dans un dossier temporaire, supprimé ensuite."""
        temporaire = Path(tempfile.mkdtemp(prefix="ortho-demo-simulation-"))
        try:
            with override_settings(DATA_DIR=temporaire, DOCUMENTS_DIR=temporaire / "documents"):
                (temporaire / "documents").mkdir()
                try:
                    with transaction.atomic():
                        resume = demonstration.peupler(graine=graine, aujourd_hui=jour,
                                                       generer_pdf=generer_pdf or
                                                       demonstration.pdf_minimal,
                                                       forcer=forcer)
                        raise _Annulation
                except _Annulation:
                    pass
        finally:
            shutil.rmtree(temporaire, ignore_errors=True)
        return resume
