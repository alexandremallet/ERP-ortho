"""`manage.py installer_demarrage [--retirer] [--dry-run] [--dossier-demarrage DOSSIER]`

Lance l'application à l'ouverture de session Windows (brief §11 « Lancement ») : script
sans console dans le dossier des données, raccourci vers lui dans le dossier
« Démarrage » de l'utilisateur. Sans droits administrateur, sans registre ; réversible
par `--retirer` ; idempotent. Voir apps/socle/demarrage.py.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.socle import demarrage


class Command(BaseCommand):
    help = ("Installe (ou retire avec --retirer) le lancement de l'application à "
            "l'ouverture de session Windows.")

    def add_arguments(self, parser):
        parser.add_argument("--retirer", action="store_true",
                            help="Retire le raccourci du dossier « Démarrage » et le script.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Montre ce qui serait fait, sans rien écrire.")
        parser.add_argument("--scripts-seulement", action="store_true",
                            help="Écrit (ou met à jour) les scripts de lancement et de "
                                 "relance sans créer le raccourci du dossier « Démarrage ».")
        parser.add_argument("--dossier-demarrage", default=None,
                            help="Dossier « Démarrage » à utiliser (défaut : celui de "
                                 "l'utilisateur, %%APPDATA%%\\Microsoft\\Windows\\Start Menu\\"
                                 "Programs\\Startup).")

    def handle(self, *args, retirer=False, dry_run=False, dossier_demarrage=None,
               scripts_seulement=False, **options):
        if retirer and scripts_seulement:
            raise CommandError("--retirer et --scripts-seulement ne vont pas ensemble.")
        try:
            # Le dossier « Démarrage » n'est pas utilisé avec --scripts-seulement : une
            # valeur fictive évite d'exiger APPDATA.
            inst = demarrage.preparer(
                dossier_demarrage=Path(dossier_demarrage) if dossier_demarrage
                else (Path(settings.DATA_DIR) if scripts_seulement else None),
                dossier_donnees=Path(settings.DATA_DIR),
                manage=Path(settings.BASE_DIR) / "manage.py",
            )
            rapport = (demarrage.retirer(inst, dry_run=dry_run) if retirer
                       else demarrage.installer(inst, dry_run=dry_run,
                                                creer_raccourci=self.createur_raccourci(),
                                                raccourci_demarrage=not scripts_seulement))
        except (OSError, RuntimeError, ValueError) as erreur:
            raise CommandError(f"Démarrage automatique : {erreur}") from None

        if dry_run:
            self.stdout.write("Simulation (--dry-run) : rien n'a été écrit.")
        for ligne in rapport.actions:
            self.stdout.write(f"  {ligne}")
        if retirer:
            self.stdout.write("L'application ne se lancera plus à l'ouverture de session."
                              if not rapport.rien_a_faire else
                              "Le démarrage automatique n'était pas installé.")
            return
        if scripts_seulement:
            self.stdout.write("Scripts de lancement et de relance prêts (aucun raccourci "
                              "dans le dossier Démarrage).")
            return
        if inst.variables:
            self.stdout.write("Variables retenues : " + ", ".join(
                f"{n}={v}" for n, v in inst.variables.items()))
        self.stdout.write(
            "L'application se lancera sans fenêtre à chaque ouverture de session, puis "
            "ouvrira sa fenêtre.\nPour retirer ce démarrage : « manage.py installer_demarrage "
            "--retirer », ou supprimez le raccourci « " + demarrage.NOM_RACCOURCI + " » du "
            "dossier Démarrage (touches Windows + R, puis shell:startup).")

    def createur_raccourci(self):
        """Point d'injection des tests : jamais de vrai raccourci pendant les tests."""
        return demarrage.creer_raccourci_windows
