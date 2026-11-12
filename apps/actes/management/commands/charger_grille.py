"""Charge une grille tarifaire et sa nomenclature depuis un fichier JSON d'amorçage.

    manage.py charger_grille [fichier] [--dry-run]

Idempotente (un second passage ne crée rien), transactionnelle (tout ou rien), refuse
le fichier entier si une ligne est incohérente. La grille chargée n'est pas validée :
la mise à jour des tarifs se valide à la main (brief §7 Tarifs, règle 6).
"""
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.actes.models import GrilleTarifaire, Nomenclature, TarifActe, TypeNomenclature
from regles import tarifs as regles_tarifs

FICHIER_PAR_DEFAUT = (
    Path(__file__).resolve().parents[2] / "donnees" / "grille_fno_2026-02-23.json"
)


class _Annulation(Exception):
    """Interrompt la transaction d'un --dry-run."""


@dataclass
class Decompte:
    crees: int = 0
    modifies: int = 0
    inchanges: int = 0

    def __str__(self):
        return f"{self.crees} créé(s), {self.modifies} modifié(s), {self.inchanges} inchangé(s)"


@dataclass
class Bilan:
    grille: Decompte = field(default_factory=Decompte)
    nomenclatures: Decompte = field(default_factory=Decompte)
    tarifs: Decompte = field(default_factory=Decompte)


def _dec(valeur, chemin: str) -> Decimal:
    if not isinstance(valeur, str):
        raise CommandError(f"{chemin} : nombre écrit en texte attendu (ex. \"2.60\").")
    try:
        return Decimal(valeur)
    except InvalidOperation as erreur:
        raise CommandError(f"{chemin} : « {valeur} » n'est pas un nombre.") from erreur


def lire_fichier(chemin: Path) -> dict:
    """Lit et vérifie tout le fichier avant toute écriture ; liste toutes les erreurs."""
    try:
        donnees = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as erreur:
        raise CommandError(f"Lecture impossible : {erreur}") from erreur
    try:
        indemnites = donnees["indemnites"]
        hors_grille = donnees["parametres_hors_grille"]
        grille = {
            "date_effet": date.fromisoformat(donnees["date_effet"]),
            "valeur_lettre_cle_amo": _dec(donnees["valeur_lettre_cle_amo"], "valeur_lettre_cle_amo"),
            "ifd": _dec(indemnites["ifd"], "indemnites.ifd"),
            "ifn": _dec(indemnites["ifn"], "indemnites.ifn"),
            "ifs": _dec(indemnites["ifs"], "indemnites.ifs"),
            # DÉCISION PROVISOIRE : seul le tarif kilométrique de plaine est retenu
            # (brief §4 : « 0,38 € par km en plaine ») ; montagne et pied/ski non modélisés.
            "tarif_km": _dec(indemnites["tarif_km_plaine"], "indemnites.tarif_km_plaine"),
            "abattement_km": _dec(hors_grille["abattement_km"], "abattement_km"),
            "taux_part_obligatoire": _dec(donnees["taux_part_obligatoire"], "taux_part_obligatoire"),
            "taux_part_obligatoire_indemnites": _dec(
                hors_grille["taux_part_obligatoire_indemnites"], "taux_part_obligatoire_indemnites"
            ),
            "coefficients_ifn": [str(_dec(c, "coefficients_ifn")) for c in donnees["coefficients_ifn"]],
            "duree_ifs_jours": int(donnees["duree_ifs_jours"]),
            "source": donnees.get("source", ""),
        }
        actes = donnees["actes"]
    except (KeyError, TypeError, ValueError) as erreur:
        raise CommandError(f"Fichier mal formé : {erreur!r}") from erreur

    grille_regles = regles_tarifs.GrilleTarifaire(
        **{k: v for k, v in grille.items() if k not in ("source", "coefficients_ifn")},
        coefficients_ifn=frozenset(Decimal(c) for c in grille["coefficients_ifn"]),
    )

    erreurs: list[str] = []
    lignes = []
    codes_vus: set[str] = set()
    for rang, acte in enumerate(actes, start=1):
        code = acte.get("code") or f"ligne {rang}"
        try:
            if acte.get("code") in (None, ""):
                raise CommandError("code manquant")
            if code in codes_vus:
                raise CommandError("code en double dans le fichier")
            codes_vus.add(code)
            if acte.get("type") not in TypeNomenclature.values:
                raise CommandError(f"type « {acte.get('type')} » inconnu")
            if not acte.get("libelle"):
                raise CommandError("libellé manquant")
            variantes = [(False, acte)]
            if acte.get("renouvellement"):
                if acte["type"] != TypeNomenclature.BILAN:
                    raise CommandError("seul un bilan a un tarif de renouvellement")
                variantes.append((True, acte["renouvellement"]))
            tarifs = []
            for renouvellement, valeurs in variantes:
                prefixe = f"{code}{' (renouvellement)' if renouvellement else ''}"
                coefficient = _dec(valeurs["coefficient"], f"{prefixe}.coefficient")
                tarif = _dec(valeurs["tarif"], f"{prefixe}.tarif")
                part_obligatoire = _dec(valeurs["part_obligatoire"], f"{prefixe}.part_obligatoire")
                ticket_moderateur = _dec(
                    valeurs["ticket_moderateur"], f"{prefixe}.ticket_moderateur"
                )
                try:
                    regles_tarifs.valider_parts_publiees(tarif, part_obligatoire, ticket_moderateur)
                except regles_tarifs.PartsIncoherentes as erreur:
                    raise CommandError(f"{prefixe} : {erreur}") from erreur
                attendu = regles_tarifs.montant_acte(coefficient, grille_regles)
                if attendu != tarif:
                    raise CommandError(
                        f"{prefixe} : {coefficient} × {grille['valeur_lettre_cle_amo']} = "
                        f"{attendu}, pas {tarif}"
                    )
                tarifs.append(
                    {
                        "renouvellement": renouvellement,
                        "coefficient": coefficient,
                        "tarif": tarif,
                        "part_obligatoire": part_obligatoire,
                        "ticket_moderateur": ticket_moderateur,
                    }
                )
            lignes.append(
                {"code": code, "libelle": acte["libelle"], "type": acte["type"], "tarifs": tarifs}
            )
        except CommandError as erreur:
            erreurs.append(f"{code} : {erreur}")
        except (KeyError, TypeError) as erreur:
            erreurs.append(f"{code} : champ manquant ou mal formé ({erreur!r})")
    if erreurs:
        raise CommandError(
            "Fichier refusé, rien n'a été écrit :\n  " + "\n  ".join(erreurs)
        )
    return {"grille": grille, "actes": lignes}


def _mettre_a_jour(objet, valeurs: dict) -> bool:
    """Affecte les valeurs qui diffèrent ; rend vrai si quelque chose a changé."""
    change = False
    for champ, valeur in valeurs.items():
        if getattr(objet, champ) != valeur:
            setattr(objet, champ, valeur)
            change = True
    return change


def charger(contenu: dict) -> Bilan:
    """Écrit grille, nomenclature et tarifs (à appeler dans une transaction)."""
    bilan = Bilan()
    valeurs_grille = dict(contenu["grille"])
    date_effet = valeurs_grille.pop("date_effet")
    grille = GrilleTarifaire.objects.filter(date_effet=date_effet).first()
    if grille is None:
        grille = GrilleTarifaire(date_effet=date_effet, **valeurs_grille)
        grille.save()
        bilan.grille.crees += 1
    elif _mettre_a_jour(grille, valeurs_grille):
        # DÉCISION PROVISOIRE : une grille modifiée par un nouveau chargement perd sa
        # validation et doit être revalidée à la main (brief §7 Tarifs, règle 6).
        grille.validee_le = None
        grille.save()
        bilan.grille.modifies += 1
    else:
        bilan.grille.inchanges += 1

    for ligne in contenu["actes"]:
        valeurs_nomenclature = {"libelle": ligne["libelle"], "type": ligne["type"]}
        nomenclature = Nomenclature.objects.filter(code=ligne["code"]).first()
        if nomenclature is None:
            nomenclature = Nomenclature.objects.create(code=ligne["code"], **valeurs_nomenclature)
            bilan.nomenclatures.crees += 1
        elif _mettre_a_jour(nomenclature, valeurs_nomenclature):
            nomenclature.save()
            bilan.nomenclatures.modifies += 1
        else:
            bilan.nomenclatures.inchanges += 1

        for valeurs in ligne["tarifs"]:
            valeurs = dict(valeurs)
            renouvellement = valeurs.pop("renouvellement")
            tarif = TarifActe.objects.filter(
                grille=grille, nomenclature=nomenclature, renouvellement=renouvellement
            ).first()
            if tarif is None:
                TarifActe(
                    grille=grille, nomenclature=nomenclature, renouvellement=renouvellement, **valeurs
                ).save()
                bilan.tarifs.crees += 1
            elif _mettre_a_jour(tarif, valeurs):
                tarif.save()
                bilan.tarifs.modifies += 1
            else:
                bilan.tarifs.inchanges += 1
    return bilan


class Command(BaseCommand):
    help = "Charge une grille tarifaire datée et sa nomenclature depuis un fichier JSON."

    def add_arguments(self, parser):
        parser.add_argument("fichier", nargs="?", default=str(FICHIER_PAR_DEFAUT))
        parser.add_argument(
            "--dry-run", action="store_true", help="Affiche le décompte sans rien écrire."
        )

    def handle(self, *args, fichier, dry_run, **options):
        contenu = lire_fichier(Path(fichier))
        try:
            with transaction.atomic():
                bilan = charger(contenu)
                if dry_run:
                    raise _Annulation
        except _Annulation:
            pass
        except ValidationError as erreur:
            raise CommandError(f"Fichier refusé, rien n'a été écrit : {erreur}") from erreur

        entete = "[simulation, rien n'a été écrit] " if dry_run else ""
        date_effet = contenu["grille"]["date_effet"]
        self.stdout.write(f"{entete}Grille du {date_effet:%d/%m/%Y} : {bilan.grille}")
        self.stdout.write(f"{entete}Nomenclature : {bilan.nomenclatures}")
        self.stdout.write(f"{entete}Tarifs des actes : {bilan.tarifs}")
        if not dry_run:
            self.stdout.write("Grille à valider à la main avant usage réel (validee_le vide).")
