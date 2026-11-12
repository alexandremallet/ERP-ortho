"""manage.py sauvegarder [--destination DOSSIER] [--definir-phrase] [--dry-run]

Sauvegarde chiffrée de la base et des documents vers un support externe (brief §10).
La phrase secrète est lue dans le gestionnaire d'identifiants de Windows ; si elle
n'y est pas (ou avec --definir-phrase), elle est demandée au clavier sans écho,
jamais en argument.
"""
from __future__ import annotations

import getpass
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.sauvegarde.chiffrement import ErreurChiffrement
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, ErreurCoffre, coffre_par_defaut
from apps.sauvegarde.disque import avertissement_disque
from apps.sauvegarde.service import (
    ErreurSauvegarde,
    EtatSauvegarde,
    ecrire_etat,
    lire_etat,
    nom_sauvegarde,
    sauvegarde_due,
    sauvegarder,
)

# DÉCISION PROVISOIRE : longueur minimale de la phrase secrète de sauvegarde.
LONGUEUR_MIN_PHRASE = 12


def chemins() -> tuple[Path, Path, Path]:
    """(base SQLite, dossier des documents, dossier des données)."""
    return (
        Path(settings.DATABASES["default"]["NAME"]),
        Path(settings.DOCUMENTS_DIR),
        Path(settings.DATA_DIR),
    )


def demander_nouvelle_phrase() -> str:
    phrase = getpass.getpass("Nouvelle phrase secrète de sauvegarde : ")
    if len(phrase) < LONGUEUR_MIN_PHRASE:
        raise CommandError(
            f"Phrase trop courte : {LONGUEUR_MIN_PHRASE} caractères au moins.", returncode=2
        )
    if getpass.getpass("Confirmez la phrase : ") != phrase:
        raise CommandError("Les deux saisies diffèrent : rien n'a été enregistré.", returncode=2)
    return phrase


def _meme_lecteur(a: Path, b: Path) -> bool:
    try:
        return a.resolve().drive.upper() == b.resolve().drive.upper()
    except OSError:
        return False


class Command(BaseCommand):
    help = "Sauvegarde chiffrée de la base et des documents vers un dossier externe."

    def add_arguments(self, parser):
        parser.add_argument("--destination", help="Dossier de destination (mémorisé).")
        parser.add_argument(
            "--definir-phrase",
            action="store_true",
            help="Saisir une nouvelle phrase secrète et l'enregistrer dans le coffre Windows.",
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
                f"Dossier de destination introuvable : {cible}. Le support externe est-il branché ?",
                returncode=2,
            )
        if not base.is_file():
            raise CommandError(f"Base introuvable : {base}", returncode=2)

        coffre = coffre_par_defaut()
        maintenant = timezone.localtime()
        if _meme_lecteur(cible, dossier_donnees):
            self.stderr.write(
                "Attention : la destination est sur le même disque que les données ; "
                "choisissez un support externe."
            )

        if dry_run:
            self._dry_run(base, documents, cible, coffre, etat, maintenant, definir_phrase,
                          memoriser=bool(destination))
            return

        try:
            phrase = None if definir_phrase else coffre.lire(NOM_PHRASE_SAUVEGARDE)
            if phrase is None:
                if not definir_phrase:
                    self.stdout.write("Aucune phrase secrète dans le coffre : définissez-la.")
                else:
                    self.stdout.write(
                        "Les sauvegardes existantes restent lisibles avec l'ancienne phrase seulement."
                    )
                phrase = demander_nouvelle_phrase()
                coffre.ecrire(NOM_PHRASE_SAUVEGARDE, phrase)
                self.stdout.write("Phrase enregistrée dans le gestionnaire d'identifiants de Windows.")
        except ErreurCoffre as erreur:
            raise CommandError(str(erreur), returncode=3) from None

        avertissement = avertissement_disque(dossier_donnees)
        if avertissement:
            self.stderr.write(avertissement)

        try:
            fichier = sauvegarder(
                base=base, documents=documents, destination=cible, phrase=phrase,
                maintenant=maintenant,
            )
        except (ErreurSauvegarde, ErreurChiffrement, OSError) as erreur:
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

    def _dry_run(self, base, documents, cible, coffre, etat, maintenant, definir_phrase, memoriser):
        nb_documents = sum(1 for p in documents.rglob("*") if p.is_file()) if documents.is_dir() else 0
        try:
            presente = coffre.lire(NOM_PHRASE_SAUVEGARDE) is not None
        except ErreurCoffre:
            presente = False
        if definir_phrase:
            phrase = "une nouvelle phrase serait demandée et enregistrée dans le coffre"
        elif presente:
            phrase = "lue dans le coffre"
        else:
            phrase = "absente du coffre : elle serait demandée et enregistrée"
        derniere = "aucune"
        if etat.derniere_reussie is not None:
            moment = etat.derniere_reussie
            if timezone.is_aware(moment):
                moment = timezone.localtime(moment)
            derniere = moment.strftime("%d/%m/%Y %H:%M")
        lignes = [
            "Simulation (--dry-run) : rien ne sera écrit.",
            f"  Base : {base} ({base.stat().st_size} octets)",
            f"  Documents : {nb_documents} fichier(s) dans {documents}",
            f"  Fichier prévu : {cible / nom_sauvegarde(maintenant)}",
            f"  Phrase secrète : {phrase}",
            f"  Dernière sauvegarde réussie : {derniere}"
            f" ({'due' if sauvegarde_due(etat.derniere_reussie, maintenant) else 'déjà faite aujourd’hui'})",
        ]
        if memoriser:
            lignes.append(f"  La destination {cible} serait mémorisée.")
        self.stdout.write("\n".join(lignes))
