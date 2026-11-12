"""Lecture d'un relevé bancaire exporté, OFX ou CSV (brief §6.6, §9 Relevé bancaire).

Simples fonctions texte → données : aucun accès fichier, l'appelant décode le fichier.
Le format définitif se fixera sur un relevé anonymisé (§14) : le CSV est décrit par un
``ProfilCSV`` paramétrable. Une ligne illisible arrête la lecture : jamais d'import
partiel silencieux. Les messages d'erreur ne citent jamais le contenu d'un libellé.
"""

import csv
import html
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


class ReleveIllisible(ValueError):
    """Relevé impossible à lire ; ``numero_ligne`` situe la ligne fautive si connue."""

    def __init__(self, message: str, numero_ligne: int | None = None) -> None:
        self.numero_ligne = numero_ligne
        if numero_ligne is not None:
            message = f"ligne {numero_ligne} : {message}"
        super().__init__(message)


@dataclass(frozen=True)
class OperationReleve:
    """Une opération du relevé ; ``montant`` positif = encaissement."""

    date: date
    libelle: str
    montant: Decimal
    identifiant_banque: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.date, date):
            raise TypeError("date doit être une date")
        if not isinstance(self.libelle, str):
            raise TypeError("libelle doit être un texte")
        if isinstance(self.montant, bool) or not isinstance(self.montant, Decimal):
            raise TypeError("montant doit être un Decimal")
        if not isinstance(self.identifiant_banque, str):
            raise TypeError("identifiant_banque doit être un texte")


_ESPACES = (" ", " ", " ", " ")
_MONTANT_VALIDE = re.compile(r"[+-]?\d+(\.\d+)?")


def _lire_montant(texte: str, separateur_decimal: str) -> Decimal | None:
    """Montant écrit avec ``separateur_decimal`` ; None s'il est illisible.

    L'autre signe (« . » si la décimale est « , ») n'est admis que comme séparateur de
    milliers bien placé (« 1.234,56 ») : « 12.50 » lu avec la virgule décimale est
    refusé, jamais converti en 1250.
    """
    valeur = texte.strip().replace("−", "-").replace("€", "")
    for espace in _ESPACES:
        valeur = valeur.replace(espace, "")
    milliers = "." if separateur_decimal == "," else ","
    if milliers in valeur:
        groupes = re.escape(milliers)
        decimale = re.escape(separateur_decimal)
        if not re.fullmatch(rf"[+-]?\d{{1,3}}({groupes}\d{{3}})+({decimale}\d+)?", valeur):
            return None
        valeur = valeur.replace(milliers, "")
    valeur = valeur.replace(separateur_decimal, ".")
    if not _MONTANT_VALIDE.fullmatch(valeur):
        return None
    try:
        return Decimal(valeur)
    except InvalidOperation:
        return None


# --- OFX -----------------------------------------------------------------------------

_BLOC_TRANSACTION = re.compile(
    r"<STMTTRN>(.*?)(?=</STMTTRN>|<STMTTRN>|</BANKTRANLIST>|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_ELEMENT = re.compile(r"<([A-Za-z0-9.]+)>([^<\r\n]*)")
_DATE_OFX = re.compile(r"(\d{4})(\d{2})(\d{2})")


def _elements(bloc: str) -> dict[str, str]:
    """Éléments feuilles d'un bloc : ``<NOM>valeur`` (OFX 1.x) ou ``<NOM>valeur</NOM>``."""
    elements: dict[str, str] = {}
    for nom, valeur in _ELEMENT.findall(bloc):
        elements.setdefault(nom.upper(), html.unescape(valeur).strip())
    return elements


def lire_ofx(texte: str) -> tuple[OperationReleve, ...]:
    """Opérations d'un relevé OFX 1.x (SGML, balises non fermées) ou 2.x (XML).

    Chaque bloc ``<STMTTRN>`` donne une opération : ``DTPOSTED`` (8 premiers chiffres),
    ``TRNAMT`` (point ou virgule décimale), libellé = ``NAME`` + ``MEMO``, ``FITID``.
    ``numero_ligne`` d'une erreur = rang de la transaction dans le fichier, à partir de 1.
    """
    if not isinstance(texte, str):
        raise TypeError("texte doit être un texte")
    blocs = _BLOC_TRANSACTION.findall(texte.lstrip("﻿"))
    if not blocs:
        raise ReleveIllisible("aucun bloc de transactions <STMTTRN> trouvé")
    operations = []
    for rang, bloc in enumerate(blocs, start=1):
        elements = _elements(bloc)
        correspondance = _DATE_OFX.match(elements.get("DTPOSTED", ""))
        if correspondance is None:
            raise ReleveIllisible("transaction sans date DTPOSTED lisible", rang)
        try:
            date_operation = date(*(int(partie) for partie in correspondance.groups()))
        except ValueError:
            raise ReleveIllisible("date DTPOSTED impossible", rang) from None
        brut = elements.get("TRNAMT", "")
        # OFX : pas de séparateur de milliers ; la décimale est « . » ou « , ».
        montant = None
        if not ("," in brut and "." in brut):
            montant = _lire_montant(brut.replace(",", "."), ".")
        if montant is None:
            raise ReleveIllisible("transaction sans montant TRNAMT lisible", rang)
        nom = elements.get("NAME", "")
        memo = elements.get("MEMO", "")
        libelle = " ".join(p for p in (nom, memo if memo != nom else "") if p)
        operations.append(
            OperationReleve(date_operation, libelle, montant, elements.get("FITID", ""))
        )
    return tuple(operations)


# --- CSV -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ProfilCSV:
    """Description d'un export CSV de la banque ; colonnes numérotées à partir de 0.

    Soit ``colonne_montant`` (montant signé), soit ``colonne_debit`` et
    ``colonne_credit``. ``colonne_libelle`` peut réunir plusieurs colonnes.
    ``lignes_entete_a_ignorer`` : nombre de lignes du fichier à sauter en tête.
    ``format_date`` : format ``strptime``, par exemple ``%d/%m/%Y``.
    """

    separateur: str
    colonne_date: int
    format_date: str
    colonne_libelle: int | tuple[int, ...]
    colonne_montant: int | None = None
    colonne_debit: int | None = None
    colonne_credit: int | None = None
    separateur_decimal: str = ","
    lignes_entete_a_ignorer: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.separateur, str) or len(self.separateur) != 1:
            raise ValueError("separateur doit être un seul caractère")
        if self.separateur_decimal not in (",", "."):
            raise ValueError("separateur_decimal doit être « , » ou « . »")
        if not isinstance(self.format_date, str) or not self.format_date:
            raise ValueError("format_date doit être un format strptime non vide")
        colonnes = [self.colonne_date, *self._colonnes_libelle()]
        if self.colonne_montant is not None:
            if self.colonne_debit is not None or self.colonne_credit is not None:
                raise ValueError("colonne_montant exclut colonne_debit et colonne_credit")
            colonnes.append(self.colonne_montant)
        elif self.colonne_debit is not None and self.colonne_credit is not None:
            colonnes += [self.colonne_debit, self.colonne_credit]
        else:
            raise ValueError("il faut colonne_montant, ou colonne_debit et colonne_credit")
        for colonne in colonnes + [self.lignes_entete_a_ignorer]:
            if isinstance(colonne, bool) or not isinstance(colonne, int) or colonne < 0:
                raise ValueError("colonnes et lignes à ignorer sont des entiers positifs")

    def _colonnes_libelle(self) -> tuple[int, ...]:
        if isinstance(self.colonne_libelle, tuple):
            if not self.colonne_libelle:
                raise ValueError("colonne_libelle ne peut pas être vide")
            return self.colonne_libelle
        return (self.colonne_libelle,)


def _cellule(ligne: list[str], colonne: int, numero: int) -> str:
    if colonne >= len(ligne):
        raise ReleveIllisible(f"colonne {colonne} absente", numero)
    return ligne[colonne].strip()


def lire_csv(texte: str, profil: ProfilCSV) -> tuple[OperationReleve, ...]:
    """Opérations d'un export CSV décrit par ``profil``.

    Tolère le BOM, les espaces (insécables comprises) dans les montants et les lignes
    vides. Une ligne illisible lève ``ReleveIllisible`` avec son numéro de ligne.
    """
    if not isinstance(texte, str):
        raise TypeError("texte doit être un texte")
    lecteur = csv.reader(io.StringIO(texte.lstrip("﻿")), delimiter=profil.separateur)
    operations = []
    for ligne in lecteur:
        numero = lecteur.line_num
        if numero <= profil.lignes_entete_a_ignorer:
            continue
        if not any(cellule.strip() for cellule in ligne):
            continue  # ligne vide
        try:
            date_operation = datetime.strptime(
                _cellule(ligne, profil.colonne_date, numero), profil.format_date
            ).date()
        except ValueError as erreur:
            if isinstance(erreur, ReleveIllisible):
                raise
            raise ReleveIllisible("date illisible", numero) from None
        libelle = " ".join(
            texte_cellule
            for colonne in profil._colonnes_libelle()
            if (texte_cellule := _cellule(ligne, colonne, numero))
        )
        if profil.colonne_montant is not None:
            montant = _lire_montant(
                _cellule(ligne, profil.colonne_montant, numero), profil.separateur_decimal
            )
            if montant is None:
                raise ReleveIllisible("montant illisible", numero)
        else:
            montant = _montant_debit_credit(ligne, profil, numero)
        operations.append(OperationReleve(date_operation, libelle, montant))
    return tuple(operations)


def _montant_debit_credit(ligne: list[str], profil: ProfilCSV, numero: int) -> Decimal:
    """Crédit − |débit| ; une seule des deux colonnes doit porter un montant non nul."""
    valeurs = []
    for colonne in (profil.colonne_debit, profil.colonne_credit):
        cellule = _cellule(ligne, colonne, numero)
        if not cellule:
            valeurs.append(None)
            continue
        montant = _lire_montant(cellule, profil.separateur_decimal)
        if montant is None:
            raise ReleveIllisible("montant illisible", numero)
        valeurs.append(montant if montant != 0 else None)
    debit, credit = valeurs
    if debit is not None and credit is not None:
        raise ReleveIllisible("débit et crédit renseignés sur la même ligne", numero)
    if debit is None and credit is None:
        # DÉCISION PROVISOIRE : une ligne sans débit ni crédit (ou à zéro) est refusée,
        # plutôt qu'importée à zéro ; à revoir sur un vrai relevé anonymisé (§14).
        raise ReleveIllisible("ni débit ni crédit", numero)
    return credit if credit is not None else -abs(debit)
