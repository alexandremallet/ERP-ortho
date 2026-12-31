"""Import d'un relevé bancaire, export OFX ou CSV (brief §6.6 « Revue hebdomadaire » étape 1).

    importer_releve(contenu, *, nom, format=None, utilisateur=None, simulation=False)
        -> RapportImport

Lecture par ``regles.releves`` (aucune règle de lecture ici). Tout ou rien : un relevé
illisible n'écrit rien ; un fichier déjà importé (même empreinte) est refusé. Le fichier
est archivé dans les documents (type « relevé »). Une opération déjà connue (relevés qui
se chevauchent) n'est jamais créée deux fois. Les débits sont enregistrés « ignorés ».
Rien n'est rapproché ici.
"""
from __future__ import annotations

import dataclasses
import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.documents import stockage
from apps.documents.models import TypeDocument
from apps.socle import horloge
from apps.socle.journal import tracer
from regles.argent import CENTIME
from regles.releves import OperationReleve, ReleveIllisible, lire_csv, lire_ofx

from .models import FormatReleve, LigneReleve, ParametresPaiements, ReleveBancaire, StatutLigne

logger = logging.getLogger("ortho.paiements")

# Plus grand montant d'un DecimalField(max_digits=9, decimal_places=2).
_MONTANT_MAX = Decimal("9999999.99")
_MARQUEURS_OFX = re.compile(r"OFXHEADER|<OFX>|<STMTTRN>", re.IGNORECASE)


class ReleveDejaImporte(ValueError):
    """Ce fichier (même empreinte) a déjà été importé."""

    def __init__(self, releve: ReleveBancaire):
        self.releve = releve
        super().__init__(
            f"Ce fichier a déjà été importé le {releve.importe_le:%d/%m/%Y} "
            f"(relevé n°{releve.pk}) : rien n'a été écrit."
        )


@dataclass(frozen=True)
class RapportImport:
    """Compteurs de l'import ; aucun libellé d'opération (ils contiennent des noms)."""

    format: str
    lues: int
    nouvelles: int
    deja_connues: int
    ignorees: int
    date_debut: date
    date_fin: date
    releve: ReleveBancaire | None = None
    simulation: bool = False
    # Virements non reconnus mis d'office dans la file de l'assistant (décision D123).
    assistant: int = 0

    @property
    def a_rapprocher(self) -> int:
        return self.nouvelles - self.ignorees

    def en_texte(self) -> str:
        entete = "Simulation : rien n'a été écrit.\n" if self.simulation else ""
        return (
            f"{entete}Relevé {self.format.upper()} du {self.date_debut:%d/%m/%Y} au "
            f"{self.date_fin:%d/%m/%Y}\n"
            f"  opérations lues        : {self.lues}\n"
            f"  nouvelles              : {self.nouvelles}\n"
            f"  déjà connues           : {self.deja_connues}\n"
            f"  débits ignorés         : {self.ignorees}\n"
            f"  à rapprocher           : {self.a_rapprocher}\n"
            + (f"  confiés à l'assistant  : {self.assistant}\n" if self.assistant else "")
        )


def empreinte(contenu: bytes) -> str:
    return hashlib.sha256(contenu).hexdigest()


def _octets(contenu: bytes | str) -> bytes:
    if isinstance(contenu, str):
        return contenu.encode("utf-8")
    if isinstance(contenu, (bytes, bytearray, memoryview)):
        return bytes(contenu)
    raise TypeError("contenu doit être des octets ou un texte")


def decoder(octets: bytes) -> str:
    """UTF-8 (BOM toléré), sinon Windows-1252, l'encodage courant des exports bancaires."""
    for encodage in ("utf-8-sig", "cp1252"):
        try:
            return octets.decode(encodage)
        except UnicodeDecodeError:
            continue
    raise ReleveIllisible("encodage du fichier non reconnu (ni UTF-8 ni Windows-1252)")


def detecter_format(texte: str, nom: str = "") -> str:
    """OFX si le contenu en porte les marqueurs ou si le nom finit par .ofx/.qfx ; sinon CSV."""
    if _MARQUEURS_OFX.search(texte[:20000]) or nom.lower().endswith((".ofx", ".qfx")):
        return FormatReleve.OFX
    return FormatReleve.CSV


def lire(texte: str, format: str, parametres: ParametresPaiements) -> tuple[OperationReleve, ...]:
    if format == FormatReleve.OFX:
        operations = lire_ofx(texte)
    elif format == FormatReleve.CSV:
        try:
            profil = parametres.vers_profil_csv()
        except (TypeError, ValueError) as erreur:
            raise ReleveIllisible(f"profil CSV des paramètres incohérent : {erreur}") from None
        operations = lire_csv(texte, profil)
    else:
        raise ValueError(f"Format de relevé inconnu : {format!r}")
    if not operations:
        raise ReleveIllisible("aucune opération dans le relevé")
    for rang, operation in enumerate(operations, start=1):
        montant = operation.montant
        if montant != montant.quantize(CENTIME) or abs(montant) > _MONTANT_MAX:
            raise ReleveIllisible("montant hors format (au centime, moins de 10 millions)", rang)
        if len(operation.libelle) > 500 or len(operation.identifiant_banque) > 200:
            raise ReleveIllisible("libellé ou identifiant trop long", rang)
    return operations


def cles_des_operations(operations: tuple[OperationReleve, ...]) -> list[str]:
    """Clé de dédoublonnage de chaque opération, dans l'ordre du fichier.

    Identifiant de la banque s'il existe (``id:…``) ; sinon empreinte de la date, du
    montant, du libellé (espaces réduits) et du rang parmi les opérations identiques du
    même jour dans ce fichier (``h:…``). L'empreinte évite de copier le libellé.
    """
    rangs: Counter = Counter()
    cles = []
    for operation in operations:
        if operation.identifiant_banque:
            cles.append(f"id:{operation.identifiant_banque}")
            continue
        libelle = " ".join(operation.libelle.split())
        signature = (operation.date.isoformat(), str(operation.montant.quantize(CENTIME)), libelle)
        rangs[signature] += 1
        brut = "|".join((*signature, str(rangs[signature])))
        cles.append("h:" + hashlib.sha256(brut.encode("utf-8")).hexdigest())
    return cles


def importer_releve(contenu: bytes | str, *, nom: str, format: str | None = None,
                    utilisateur=None, simulation: bool = False) -> RapportImport:
    """Importe un relevé ; ``simulation`` déroule la lecture et les comptes sans rien écrire.

    Lève ``ReleveIllisible`` (rien n'est écrit) ou ``ReleveDejaImporte``.
    """
    octets = _octets(contenu)
    signature = empreinte(octets)
    existant = ReleveBancaire.objects.filter(empreinte=signature).first()
    if existant is not None:
        raise ReleveDejaImporte(existant)
    texte = decoder(octets)
    format = (format or detecter_format(texte, nom)).lower()
    if format not in FormatReleve.values:
        raise ValueError(f"Format de relevé inconnu : {format!r}")
    parametres = ParametresPaiements.charger()
    operations = lire(texte, format, parametres)
    cles = cles_des_operations(operations)
    if len(set(cles)) != len(cles):
        raise ReleveIllisible("deux opérations portent le même identifiant de la banque")
    date_debut = min(o.date for o in operations)
    date_fin = max(o.date for o in operations)

    connues = set(LigneReleve.objects.filter(cle__in=cles).values_list("cle", flat=True))
    nouvelles = [(o, c) for o, c in zip(operations, cles) if c not in connues]
    ignorees = sum(1 for o, _ in nouvelles if o.montant <= 0)
    if simulation:
        return RapportImport(format=format, lues=len(operations), nouvelles=len(nouvelles),
                             deja_connues=len(operations) - len(nouvelles), ignorees=ignorees,
                             date_debut=date_debut, date_fin=date_fin, simulation=True)

    document = None
    try:
        with transaction.atomic():
            document = stockage.ranger(
                octets, type=TypeDocument.RELEVE,
                nom=f"Relevé {date_debut:%Y-%m-%d} au {date_fin:%Y-%m-%d}.{format}",
            )
            releve = ReleveBancaire.objects.create(
                document=document, format=format, date_debut=date_debut, date_fin=date_fin,
                importe_le=horloge.maintenant(),
                importe_par=utilisateur if getattr(utilisateur, "is_authenticated", False) else None,
                empreinte=signature,
            )
            for operation, cle in nouvelles:
                LigneReleve.objects.create(
                    releve=releve, date=operation.date, libelle=operation.libelle,
                    montant=operation.montant, identifiant_banque=operation.identifiant_banque,
                    cle=cle,
                    statut=StatutLigne.A_RAPPROCHER if operation.montant > 0 else StatutLigne.IGNOREE,
                    note="" if operation.montant > 0 else "Débit : hors rapprochement.",
                )
            rapport = RapportImport(
                format=format, lues=len(operations), nouvelles=len(nouvelles),
                deja_connues=len(operations) - len(nouvelles), ignorees=ignorees,
                date_debut=date_debut, date_fin=date_fin, releve=releve,
            )
            tracer("releve_importe", releve, utilisateur=utilisateur, format=format,
                   document=document.pk, lues=rapport.lues, nouvelles=rapport.nouvelles,
                   deja_connues=rapport.deja_connues, ignorees=rapport.ignorees)
    except BaseException:
        if document is not None:
            try:
                document.chemin_absolu.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
        raise
    nombre = demander_a_l_assistant(rapport.releve, utilisateur)
    return dataclasses.replace(rapport, assistant=nombre)


def demander_a_l_assistant(releve, utilisateur=None) -> int:
    """Après l'import, d'office et sans bouton (décision D123 : « oui tant que tu
    proposes ») : l'assistant cherche la facture des lignes restées sans proposition des
    règles (seulement s'il est allumé ; une fois par ligne). Il PROPOSE : rien n'est
    rapproché sans la validation de l'utilisateur. L'import est déjà enregistré : il
    n'échoue jamais ici. Rend le nombre de virements confiés à l'assistant."""
    try:
        from . import ia

        return ia.demander_pour_releve(releve, utilisateur)
    except Exception as exc:
        logger.warning("assistant mise en file impossible releve=%s (%s)",
                       getattr(releve, "pk", None), type(exc).__name__)
        return 0
