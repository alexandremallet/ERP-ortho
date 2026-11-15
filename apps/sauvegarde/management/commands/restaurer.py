"""manage.py restaurer FICHIER --vers DOSSIER

Restaure une sauvegarde chiffrée (ZIP chiffré `.zip`, ou ancien format `.orthosav`) dans
un dossier vide ou inexistant : on n'écrase jamais des données en place. Le mot de passe
est demandé au clavier sans écho.
"""
from __future__ import annotations

import getpass
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.sauvegarde.chiffrement import FichierCorrompu, PhraseIncorrecte
from apps.sauvegarde.service import ErreurSauvegarde, RestaurationRefusee, restaurer


class Command(BaseCommand):
    help = "Restaure une sauvegarde chiffrée dans un dossier vide ou inexistant."

    def add_arguments(self, parser):
        parser.add_argument("fichier", help="Fichier ortho-sauvegarde-….zip (ou .orthosav) à restaurer.")
        parser.add_argument("--vers", required=True, help="Dossier cible, vide ou inexistant.")

    def handle(self, *args, fichier, vers, **options):
        fichier, vers = Path(fichier), Path(vers)
        if not fichier.is_file():
            raise CommandError(f"Sauvegarde introuvable : {fichier}", returncode=2)
        phrase = getpass.getpass("Mot de passe de la sauvegarde : ")
        if not phrase:
            raise CommandError("Mot de passe vide : restauration abandonnée.", returncode=2)
        try:
            rapport = restaurer(fichier=fichier, phrase=phrase, vers=vers)
        except PhraseIncorrecte:
            raise CommandError("Mot de passe incorrect : rien n'a été restauré.", returncode=4) from None
        except RestaurationRefusee as erreur:
            raise CommandError(str(erreur), returncode=2) from None
        except (FichierCorrompu, ErreurSauvegarde, OSError) as erreur:
            raise CommandError(
                f"Restauration impossible : {erreur} Rien n'a été restauré.", returncode=1
            ) from None

        self.stdout.write(
            self.style.SUCCESS(
                "Restauration réussie et vérifiée.\n"
                f"  Dossier : {rapport.dossier}\n"
                f"  Base : {rapport.base} (intégrité : {rapport.integrite_base})\n"
                f"  Documents (ordonnances comprises) : {rapport.nombre_documents}\n"
                f"  Journaux : {rapport.nombre_journaux}\n"
                f"  Sauvegarde du : {rapport.date_sauvegarde}\n"
                f"  Taille totale : {rapport.taille_totale} octets\n"
                "Pour l'utiliser, faites pointer ORTHO_DATA_DIR vers ce dossier."
            )
        )
