"""manage.py sauvegarder [--destination DOSSIER] [--definir-phrase] [--dry-run]

Sauvegarde chiffrée de la base, des documents (ordonnances comprises) et des journaux
vers le dossier choisi (un dossier Google Drive, une clé USB…) : une archive ZIP chiffrée
AES-256 que 7-Zip ouvre avec le mot de passe (décision D96). Le mot de passe est lu dans
le gestionnaire d'identifiants de Windows ; s'il n'y est pas (ou avec --definir-phrase),
il est demandé au clavier sans écho, jamais en argument.
"""
from __future__ import annotations

import getpass
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.sauvegarde.chiffrement import ErreurChiffrement
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, ErreurCoffre, coffre_par_defaut
from apps.sauvegarde.disque import avertissement_disque, est_dans_google_drive
from apps.sauvegarde.service import (
    DOSSIER_JOURNAUX,
    ErreurSauvegarde,
    EtatSauvegarde,
    ecrire_etat,
    lire_etat,
    nom_sauvegarde,
    sauvegarde_due,
    sauvegarder,
)
from apps.sauvegarde.zip_aes import mot_de_passe_portable

# Longueur minimale d'un NOUVEAU mot de passe tapé à la main (décision D113 du 22/11/2026 :
# 16, au lieu de 12). Un mot de passe déjà enregistré plus court continue de fonctionner :
# la règle n'est vérifiée qu'à la saisie d'un nouveau mot de passe.
LONGUEUR_MIN_PHRASE = 16

MESSAGE_CARACTERES = (
    "Utilisez seulement des lettres sans accent, des chiffres, des espaces et les signes "
    "du clavier (par exemple ! ? - _ # @) : certains logiciels lisent mal les lettres "
    "accentuées, et la sauvegarde ne s'ouvrirait pas avec eux."
)


def chemins() -> tuple[Path, Path, Path]:
    """(base SQLite, dossier des documents, dossier des données)."""
    return (
        Path(settings.DATABASES["default"]["NAME"]),
        Path(settings.DOCUMENTS_DIR),
        Path(settings.DATA_DIR),
    )


def journaux_de(dossier_donnees: Path) -> Path:
    """Dossier des journaux du logiciel (D78) : sauvegardé s'il existe."""
    return Path(dossier_donnees) / DOSSIER_JOURNAUX


def demander_nouvelle_phrase() -> str:
    phrase = getpass.getpass("Nouveau mot de passe de la sauvegarde : ")
    if len(phrase) < LONGUEUR_MIN_PHRASE:
        raise CommandError(
            f"Mot de passe trop court : {LONGUEUR_MIN_PHRASE} caractères au moins.", returncode=2
        )
    if not mot_de_passe_portable(phrase):
        raise CommandError(MESSAGE_CARACTERES, returncode=2)
    if getpass.getpass("Confirmez le mot de passe : ") != phrase:
        raise CommandError("Les deux saisies diffèrent : rien n'a été enregistré.", returncode=2)
    return phrase


def _meme_lecteur(a: Path, b: Path) -> bool:
    try:
        return a.resolve().drive.upper() == b.resolve().drive.upper()
    except OSError:
        return False


def alerte_meme_disque(destination: Path, dossier_donnees: Path) -> bool:
    """Vrai si la sauvegarde resterait sur le disque des données sans en sortir.

    Un dossier Google Drive est sur le disque du poste en mode « miroir », mais son
    contenu part sur Google Drive : pas d'alerte dans ce cas.
    """
    return _meme_lecteur(destination, dossier_donnees) and not est_dans_google_drive(destination)


class Command(BaseCommand):
    help = ("Sauvegarde chiffrée (ZIP AES-256, mot de passe) de la base, des documents et "
            "des journaux vers le dossier choisi.")

    def add_arguments(self, parser):
        parser.add_argument("--destination", help="Dossier de destination (mémorisé).")
        parser.add_argument(
            "--definir-phrase",
            action="store_true",
            help="Saisir un nouveau mot de passe et l'enregistrer dans le coffre Windows.",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Dire ce qui serait fait, sans rien écrire."
        )

    def handle(self, *args, destination=None, definir_phrase=False, dry_run=False, **options):
        base, documents, dossier_donnees = chemins()
        etat = lire_etat(dossier_donnees)
        cible = Path(destination) if destination else etat.destination
        if cible is None:
            raise CommandError(
                "Aucun dossier de destination : indiquez --destination DOSSIER "
                "(il sera mémorisé).",
                returncode=2,
            )
        if not cible.is_dir():
            raise CommandError(
                f"Dossier de destination introuvable : {cible}. La clé ou le disque est-il "
                "branché ? Google Drive est-il ouvert ?",
                returncode=2,
            )
        if not base.is_file():
            raise CommandError(f"Base introuvable : {base}", returncode=2)

        coffre = coffre_par_defaut()
        maintenant = timezone.localtime()
        if alerte_meme_disque(cible, dossier_donnees):
            self.stderr.write(
                "Attention : la destination est sur le même disque que les données ; "
                "choisissez un dossier Google Drive ou un support externe."
            )

        if dry_run:
            self._dry_run(base, documents, dossier_donnees, cible, coffre, etat, maintenant,
                          definir_phrase, memoriser=bool(destination))
            return

        try:
            phrase = None if definir_phrase else coffre.lire(NOM_PHRASE_SAUVEGARDE)
            if phrase is None:
                if not definir_phrase:
                    self.stdout.write("Aucun mot de passe dans le coffre : définissez-le.")
                else:
                    self.stdout.write(
                        "Les sauvegardes existantes restent lisibles avec l'ancien mot de "
                        "passe seulement."
                    )
                phrase = demander_nouvelle_phrase()
                coffre.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
                self.stdout.write("Mot de passe enregistré dans le gestionnaire d'identifiants "
                                  "de Windows.")
        except ErreurCoffre as erreur:
            raise CommandError(str(erreur), returncode=3) from None

        avertissement = avertissement_disque(dossier_donnees)
        if avertissement:
            self.stderr.write(avertissement)

        try:
            fichier = sauvegarder(
                base=base, documents=documents, destination=cible, phrase=phrase,
                maintenant=maintenant, journaux=journaux_de(dossier_donnees),
            )
        except (ErreurSauvegarde, ErreurChiffrement, OSError, ValueError) as erreur:
            raise CommandError(f"Échec de la sauvegarde : {erreur}", returncode=1) from None

        ecrire_etat(
            dossier_donnees,
            EtatSauvegarde(derniere_reussie=maintenant, destination=cible, dernier_fichier=fichier.name),
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Sauvegarde réussie et relue : {fichier} ({fichier.stat().st_size} octets)."
            )
        )

    def _dry_run(self, base, documents, dossier_donnees, cible, coffre, etat, maintenant,
                 definir_phrase, memoriser):
        def compter(dossier: Path) -> int:
            return sum(1 for p in dossier.rglob("*") if p.is_file()) if dossier.is_dir() else 0

        try:
            presente = coffre.lire(NOM_PHRASE_SAUVEGARDE) is not None
        except ErreurCoffre:
            presente = False
        if definir_phrase:
            phrase = "un nouveau mot de passe serait demandé et enregistré dans le coffre"
        elif presente:
            phrase = "lu dans le coffre"
        else:
            phrase = "absent du coffre : il serait demandé et enregistré"
        derniere = "aucune"
        if etat.derniere_reussie is not None:
            moment = etat.derniere_reussie
            if timezone.is_aware(moment):
                moment = timezone.localtime(moment)
            derniere = moment.strftime("%d/%m/%Y %H:%M")
        lignes = [
            "Simulation (--dry-run) : rien ne sera écrit.",
            f"  Base : {base} ({base.stat().st_size} octets)",
            f"  Documents : {compter(documents)} fichier(s) dans {documents}",
            f"  Journaux : {compter(journaux_de(dossier_donnees))} fichier(s)",
            f"  Fichier prévu : {cible / nom_sauvegarde(maintenant)} (ZIP chiffré AES-256)",
            f"  Mot de passe : {phrase}",
            f"  Dernière sauvegarde réussie : {derniere}"
            f" ({'due' if sauvegarde_due(etat.derniere_reussie, maintenant) else 'déjà faite aujourd’hui'})",
        ]
        if memoriser:
            lignes.append(f"  La destination {cible} serait mémorisée.")
        self.stdout.write("\n".join(lignes))
