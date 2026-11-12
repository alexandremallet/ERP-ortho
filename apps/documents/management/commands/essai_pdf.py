"""manage.py essai_pdf [--sortie CHEMIN] [--dry-run]

Essai du lot 0 (brief §12) : imprime une facture FICTIVE en PDF avec le navigateur
du poste et affiche le navigateur utilisé, le chemin, la taille et l'empreinte.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.documents.navigateur import trouver_navigateur
from apps.documents.pdf import ErreurPDF, empreinte_fichier, gabarit_vers_pdf


def euros(montant: Decimal) -> str:
    """88.37 -> « 88,37 € » (espaces insécables)."""
    montant = montant.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    entier, _, decimales = f"{montant:,.2f}".partition(".")
    return f"{entier.replace(',', ' ')},{decimales} €"


def contexte_essai(maintenant) -> dict:
    """Données entièrement inventées et visiblement fictives."""
    lignes_brutes = [
        ("02/03/2026", "Bilan fictif des fonctions oro-myo-faciales", "ESSAI 33,99",
         Decimal("88.37"), Decimal("53.02")),
        ("02/03/2026", "Indemnité forfaitaire de déplacement (essai)", "IFD", Decimal("2.50"),
         Decimal("1.50")),
        ("02/03/2026", "Indemnités kilométriques, 26 km (essai)", "IK", Decimal("9.88"),
         Decimal("5.93")),
    ]
    lignes = [
        {"date": d, "libelle": l, "cotation": c, "tarif": euros(t), "part_cpam": euros(p),
         "du": euros(t - p)}
        for d, l, c, t, p in lignes_brutes
    ]
    total = sum((t - p for *_, t, p in lignes_brutes), Decimal("0"))
    return {
        "cabinet": {
            "nom": "Cabinet FICTIF d'orthophonie",
            "adresse": "1 rue de l'Exemple",
            "ville": "00000 Villefictive",
            "identifiant": "00-ESSAI-000",
            "iban": "FR00 0000 0000 0000 0000 0000 000",
        },
        "numero": "ESSAI-0001",
        "date_emission": date(2026, 3, 2).strftime("%d/%m/%Y"),
        "echeance": date(2026, 4, 1).strftime("%d/%m/%Y"),
        "payeur": {"nom": "M. FICTIF Dominique (aidant d'essai)", "adresse": "2 allée Imaginaire",
                   "ville": "00000 Villefictive"},
        "patient": {"nom": "FICTIF Camille", "naissance": "01/01/1930"},
        "reference": "FICTIF Camille – ESSAI-0001",
        "lignes": lignes,
        "total": euros(total),
        "genere_le": maintenant.strftime("%d/%m/%Y à %H:%M"),
    }


class Command(BaseCommand):
    help = "Produit un PDF d'essai (facture fictive) avec Edge ou Chrome sans interface."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sortie",
            default=str(Path(settings.BASE_DIR) / "sorties" / "essai.pdf"),
            help="Chemin du PDF produit (défaut : sorties/essai.pdf).",
        )
        parser.add_argument("--dry-run", action="store_true", help="Dire ce qui serait fait.")

    def handle(self, *args, sortie, dry_run=False, **options):
        sortie = Path(sortie)
        navigateur = trouver_navigateur()
        if navigateur is None:
            raise CommandError(
                "Aucun navigateur Edge ou Chrome trouvé (variable ORTHO_NAVIGATEUR_PDF possible).",
                returncode=2,
            )
        self.stdout.write(f"Navigateur : {navigateur}")
        if dry_run:
            self.stdout.write(f"Simulation (--dry-run) : le PDF serait écrit dans {sortie}.")
            return
        try:
            gabarit_vers_pdf(
                "documents/essai.html", contexte_essai(timezone.localtime()), sortie,
                navigateur=navigateur,
            )
        except ErreurPDF as erreur:
            raise CommandError(f"Échec de l'essai PDF : {erreur}", returncode=1) from None
        self.stdout.write(f"PDF : {sortie.resolve()}")
        self.stdout.write(f"Taille : {sortie.stat().st_size} octets")
        self.stdout.write(f"Empreinte SHA-256 : {empreinte_fichier(sortie)}")
        self.stdout.write(self.style.SUCCESS("Essai PDF réussi."))
