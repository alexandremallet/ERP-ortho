"""Reprise du classeur de suivi des factures (brief §6.6 « Reprise de l'existant »,
annexe F) :

    manage.py reprendre_classeur FICHIER [--dry-run] [--rapport CHEMIN] [--utilisateur NOM]

Tout ou rien, dans une transaction ; ``--dry-run`` déroule la reprise et l'annule. Le
rapport ne cite aucun nom de patient ni e-mail, seulement des numéros de ligne et de
fiche. Code de retour non nul si le classeur est illisible.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.facturation.reprise import ClasseurIllisible, reprendre
from apps.referentiels.importation import ecrire_texte_atomiquement


class Command(BaseCommand):
    help = "Reprend les factures non soldées du classeur de suivi (.xlsx)."

    def add_arguments(self, parser):
        parser.add_argument("fichier", metavar="FICHIER")
        parser.add_argument("--dry-run", action="store_true",
                            help="Simulation : affiche le rapport sans rien écrire en base.")
        parser.add_argument("--rapport", metavar="CHEMIN",
                            help="Écrit aussi le rapport dans ce fichier.")
        parser.add_argument("--utilisateur", metavar="NOM",
                            help="Identifiant de l'utilisateur inscrit au journal d'audit.")

    def handle(self, *args, fichier, dry_run, rapport, utilisateur, **options):
        compte = None
        if utilisateur:
            try:
                compte = get_user_model().objects.get(username=utilisateur)
            except get_user_model().DoesNotExist as erreur:
                raise CommandError("Utilisateur inconnu.") from erreur
        try:
            resultat = reprendre(fichier, simulation=dry_run, utilisateur=compte)
        except ClasseurIllisible as erreur:
            raise CommandError(f"Classeur illisible, rien n'a été écrit — {erreur}") from erreur
        texte = resultat.en_texte()
        if rapport:
            # Écrit d'abord : une console qui ne sait pas afficher un caractère (espace
            # insécable des montants sous Windows) ne fait pas perdre le rapport.
            ecrire_texte_atomiquement(rapport, texte)
        self.stdout.write(texte, ending="")
        if rapport:
            self.stdout.write(f"Rapport écrit dans {rapport}")
