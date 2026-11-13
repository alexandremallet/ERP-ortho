"""Reprise du classeur de suivi des factures « Comptes Factures Cab Ortho » (brief §5,
§6.6 « Reprise de l'existant », §12 lot 4, annexe F).

    lire(chemin)          → list[LigneClasseur]   lecture tolérante, rien n'est écrit
    reprendre(chemin)     → RapportReprise        une transaction ; annulée en simulation

Onglet « SUIVI FACTURES » : une ligne par facture, statut porté par la couleur de fond de
la ligne (annexe F). L'onglet « COMPTES » n'est pas repris : il est remplacé par la vue
des encaissements (§6.6) ; le rapport le dit.

Traitement par couleur :

- vert (terminé) : non reprise (« factures non soldées importées ») ;
- rouge (à relancer au bout d'un mois) : facture reprise « envoyée » à la date de la
  facture, le calendrier de relance du logiciel la propose de lui-même ;
- orange (relance faite, en attente) : idem, plus la relance 1 notée « envoyée » ;
- violet (décédé) : facture reprise, relances suspendues, tâche de décision ;
- rose pâle, gris clair (sans légende) et toute autre couleur ou absence de couleur :
  facture reprise, relances suspendues, tâche ; ligne listée « à faire préciser »
  (question ouverte du brief §14).

Une facture reprise est une ``Facture`` d'origine « classeur », de type « reprise »,
numérotée dans une série à part (« REPRISE-0001 »…), hors de la série légale des
factures émises par l'application : aucun trou, aucun doublon dans celle-ci. Ni PDF ni
ligne d'acte : le montant seul, et sa créance payeur ouverte du même montant.

Idempotence : la clé d'origine (empreinte de « patient normalisé | date | montant |
rang ») est stockée sur la facture ; une seconde reprise du même classeur ne crée rien.

Confidentialité (brief §10) : ni le rapport, ni les journaux techniques, ni le journal
d'audit ne citent un nom de patient, un e-mail ou le texte d'une cellule ; les lignes
sont désignées par leur numéro dans l'onglet, les fiches par leur numéro interne.
"""
from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from apps.referentiels.models import (
    Contact,
    ContactPatient,
    Lieu,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.referentiels.normalisation import cle
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from regles.relances import CodeEtape, reference_paiement

from .messages import euros
from .models import (
    Compteur,
    Creance,
    Debiteur,
    Facture,
    OrigineFacture,
    ParametresFacturation,
    SerieNumero,
    StatutFacture,
    StatutFeuilleSoins,
    TypeFacture,
)

logger = logging.getLogger("ortho.facturation.reprise")

ONGLET_SUIVI = "SUIVI FACTURES"
ONGLET_COMPTES = "COMPTES"

# DÉCISION PROVISOIRE : numérotation des factures reprises, hors série légale.
FORMAT_NUMERO_REPRISE = "REPRISE-{sequence:04d}"

# --- Statuts lus dans la couleur de ligne (annexe F) ------------------------------------

TERMINE = "termine"
A_RELANCER = "a_relancer"
RELANCE_FAITE = "relance_faite"
DECEDE = "decede"
SANS_LEGENDE = "sans_legende"
INCONNU = "inconnu"

LIBELLES_STATUT = {
    TERMINE: "terminé (vert)",
    A_RELANCER: "à relancer (rouge)",
    RELANCE_FAITE: "relance faite, en attente (orange)",
    DECEDE: "décédé (violet)",
    SANS_LEGENDE: "sans légende (rose pâle ou gris clair)",
    INCONNU: "couleur absente ou inattendue",
}

COULEURS = {
    "D9EAD3": TERMINE,
    "FF0000": A_RELANCER,
    "FF9900": RELANCE_FAITE,
    "D9D2E9": DECEDE,
    "F4CCCC": SANS_LEGENDE,
    "F3F4F6": SANS_LEGENDE,
}
STATUTS_REPRIS = (A_RELANCER, RELANCE_FAITE, DECEDE, SANS_LEGENDE, INCONNU)
STATUTS_A_PRECISER = (SANS_LEGENDE, INCONNU)

# DÉCISION PROVISOIRE : textes des motifs de suspension (consigne du lot 4).
MOTIF_DECES = ("décès signalé dans le classeur de suivi : date à renseigner sur la fiche "
               "patient")
MOTIF_A_PRECISER = "statut à préciser (couleur sans légende)"
MOTIF_INCONNU = "statut à préciser (couleur absente ou inattendue)"

# Niveaux des lignes du rapport.
ECARTEE = "ecartee"
AVERTISSEMENT = "avertissement"
INFO = "info"


# --- Erreurs ---------------------------------------------------------------------------


class ClasseurIllisible(Exception):
    """Fichier impossible à lire, onglet « SUIVI FACTURES » absent ou colonnes
    indispensables manquantes : rien n'est écrit."""


# --- Lecture tolérante ------------------------------------------------------------------


def _synonymes(table: dict[str, list[str]]) -> dict[str, str]:
    index = {}
    for champ, libelles in table.items():
        for libelle in libelles:
            k = cle(libelle)
            index.setdefault(k, champ)
            index.setdefault(k.replace(" ", ""), champ)
    return index


# DÉCISION PROVISOIRE : libellés exacts des en-têtes à confirmer sur le vrai classeur ;
# lus par leur nom, avec des synonymes (annexe F : patient, résidence, montant, date,
# e-mail du payeur, attestation, facture envoyée, facture payée et sa date, feuille de
# soins envoyée).
COLONNES = _synonymes({
    "patient": ["Patient", "Patiente", "Patient(e)", "Nom", "Nom du patient", "Nom patient",
                "Nom prénom", "Nom et prénom"],
    "residence": ["Résidence", "Residence", "Établissement", "Etablissement", "Lieu",
                  "EHPAD", "Lieu de vie"],
    "montant": ["Montant", "Montant facture", "Montant de la facture", "Somme", "Total",
                "Montant €", "Montant (€)"],
    "date": ["Date", "Date facture", "Date de facture", "Date de la facture",
             "Date d'émission"],
    "email": ["E-mail du payeur", "Email du payeur", "Mail du payeur", "Mail payeur",
              "Email payeur", "E-mail payeur", "Mail", "E-mail", "Email", "Adresse mail",
              "Mail famille", "Courriel"],
    "attestation": ["Attestation", "Attestation de droits", "Attestation droits"],
    "envoyee": ["Facture envoyée", "Facture envoyee", "Envoyée", "Envoyee", "Envoi",
                "Envoyée le"],
    "payee": ["Facture payée", "Facture payee", "Payée", "Payee", "Payé", "Paiement",
              "Date de paiement", "Date paiement", "Facture payée et date", "Payée le",
              "Réglée", "Règlement"],
    "feuille": ["Feuille de soins envoyée", "Feuille de soins envoyee", "Feuille de soins",
                "Feuille soins", "FS envoyée", "FDS", "FDS envoyée"],
})
CHAMPS = ("patient", "residence", "montant", "date", "email", "attestation", "envoyee",
          "payee", "feuille")
INDISPENSABLES = ("patient", "montant", "date")
LIBELLES_COLONNES = {
    "patient": "patient", "residence": "résidence", "montant": "montant", "date": "date",
    "email": "e-mail du payeur", "attestation": "attestation",
    "envoyee": "facture envoyée", "payee": "facture payée",
    "feuille": "feuille de soins envoyée",
}


@dataclass
class LigneClasseur:
    """Une ligne de l'onglet « SUIVI FACTURES », interprétée sans rien deviner.

    Un champ illisible vaut None et son motif est dans ``erreurs`` (champ → motif) ;
    ``remarques`` porte les avertissements de lecture. Aucun motif ne cite une valeur.
    """

    numero: int
    statut: str  # termine, a_relancer, relance_faite, decede, sans_legende, inconnu
    couleur: str  # « RRGGBB », « theme », « indexed », « aucune »
    patient: str = ""  # nom tel qu'écrit, sans le suffixe de rang
    nom: str = ""
    prenom: str = ""
    rang: int = 0  # suffixe « 1 », « 2 »… du nom ; 0 sans suffixe
    residence: str = ""
    montant: Decimal | None = None
    montant_en_deux: bool = False  # forme « a / b »
    date: date | None = None
    email: str = ""
    attestation: str = ""  # demandée, relancée, obtenue, non obtenue, non reconnue, ""
    envoyee: str = ""  # oui, non, non reconnue, ""
    payee: str = ""  # paye, paye_assurance_maladie, non reconnue, ""
    date_paiement: date | None = None
    date_relance: date | None = None
    feuille: str = ""  # valeur de StatutFeuilleSoins, ou « non reconnue »
    erreurs: dict[str, str] = field(default_factory=dict)
    remarques: list[str] = field(default_factory=list)


@dataclass
class _Lecture:
    lignes: list[LigneClasseur]
    colonnes: dict[str, str]
    ignorees: list[str]
    onglets: list[str]


def _sans_accent(texte: str) -> str:
    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c)).casefold()


def _texte(valeur) -> str:
    if valeur is None:
        return ""
    if isinstance(valeur, float) and valeur.is_integer():
        valeur = int(valeur)
    return re.sub(r"\s+", " ", str(valeur)).strip()


def couleur_de(cellule) -> tuple[str, str]:
    """(statut, couleur) d'une cellule d'après son remplissage.

    Variantes d'une même couleur acceptées : préfixe alpha (« FF… », « 00… »), casse.
    Couleur de thème ou indexée : statut « inconnu » (sa teinte dépend du thème)."""
    remplissage = getattr(cellule, "fill", None)
    if remplissage is None or not remplissage.patternType or remplissage.patternType == "none":
        return INCONNU, "aucune"
    couleur = remplissage.fgColor
    if couleur is None:
        return INCONNU, "aucune"
    if couleur.type == "theme":
        return INCONNU, "theme"
    if couleur.type == "indexed":
        return INCONNU, "indexed"
    if couleur.type != "rgb" or not isinstance(couleur.rgb, str):
        return INCONNU, "inconnue"
    hexa = couleur.rgb.strip().lstrip("#").upper()
    if not re.fullmatch(r"[0-9A-F]{6}|[0-9A-F]{8}", hexa):
        return INCONNU, "inconnue"
    hexa = hexa[-6:]
    return COULEURS.get(hexa, INCONNU), hexa


_MONTANT = re.compile(r"-?\d+(?:[.,]\d{1,2})?")


def _un_montant(texte: str) -> Decimal | None:
    t = texte.replace(" ", "").replace(" ", "").replace(" ", "")
    t = re.sub(r"(?i)(€|eur(os?)?)$", "", t)
    if not _MONTANT.fullmatch(t):
        return None
    return Decimal(t.replace(",", ".")).quantize(Decimal("0.01"))


def lire_montant(valeur) -> tuple[Decimal | None, bool, str]:
    """(montant, forme « a / b », motif d'échec). Nombre, « 35,35 », « 35.35 »,
    « 35,35 € » ; « a / b » : deux montants dont la somme fait le total.

    # DÉCISION PROVISOIRE : « a / b » est lu comme deux montants dont la somme fait le
    # total de la facture ; si ce n'est pas lisible ainsi, la ligne est écartée.
    """
    if valeur is None or valeur == "":
        return None, False, "montant absent"
    if isinstance(valeur, bool):
        return None, False, "montant illisible"
    if isinstance(valeur, (int, float, Decimal)):
        try:
            exact = Decimal(str(valeur))
            montant = exact.quantize(Decimal("0.01"))
        except InvalidOperation:
            return None, False, "montant illisible"
        if abs(exact - montant) >= Decimal("0.005"):  # plus de deux décimales : non deviné
            return None, False, "montant illisible : non deviné"
        return montant, False, ""
    texte = _texte(valeur)
    if "/" in texte:
        morceaux = [m.strip() for m in texte.split("/")]
        valeurs = [_un_montant(m) for m in morceaux]
        if len(valeurs) < 2 or any(v is None for v in valeurs):
            return None, True, "montant avec « / » illisible : non deviné"
        return sum(valeurs, Decimal("0.00")), True, ""
    montant = _un_montant(texte)
    if montant is None:
        return None, False, "montant illisible : non deviné"
    return montant, False, ""


def _annee_recente(jour: int, mois: int, aujourd_hui: date) -> date:
    """Date « jj/mm » : l'année la plus récente qui ne la place pas dans le futur."""
    resultat = date(aujourd_hui.year, mois, jour) if not (mois == 2 and jour == 29) else None
    if resultat is None or resultat > aujourd_hui:
        for annee in range(aujourd_hui.year - 1, aujourd_hui.year - 9, -1):
            try:
                resultat = date(annee, mois, jour)
            except ValueError:
                continue
            if resultat <= aujourd_hui:
                break
    return resultat


def _date_texte(texte: str, aujourd_hui: date) -> date:
    """« jj/mm/aaaa », « jj/mm/aa », « jj/mm » (séparateurs / . -), « aaaa-mm-jj ».
    Lève ValueError (motif sans valeur) si la date n'est pas lisible."""
    t = texte.strip()
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        a, mo, j = map(int, m.groups())
        return date(a, mo, j)
    if m := re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})(?:[/.\-](\d{2}|\d{4}))?", t):
        j, mo = int(m.group(1)), int(m.group(2))
        annee = m.group(3)
        if annee is None:
            date(2000, mo, j if not (mo == 2 and j == 29) else 28)  # valide jour et mois
            return _annee_recente(j, mo, aujourd_hui)
        a = int(annee)
        if len(annee) == 2:
            # DÉCISION PROVISOIRE : « aa » → 20aa (factures du cabinet, toutes après 2000).
            a += 2000
        return date(a, mo, j)
    raise ValueError("format non reconnu")


def lire_date(valeur, aujourd_hui: date) -> tuple[date | None, str]:
    """(date, motif d'échec). Date Excel (date, ou nombre de jours), ou texte ; jamais
    devinée ; une date dans le futur est refusée."""
    if valeur is None or valeur == "":
        return None, "date absente"
    if isinstance(valeur, datetime):
        resultat = valeur.date()
    elif isinstance(valeur, date):
        resultat = valeur
    elif isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        if not 20000 <= valeur <= 80000:
            return None, "date illisible : non devinée"
        from openpyxl.utils.datetime import from_excel

        resultat = from_excel(valeur).date()
    else:
        try:
            resultat = _date_texte(_texte(valeur), aujourd_hui)
        except ValueError:
            return None, "date illisible : non devinée"
    if resultat > aujourd_hui:
        return None, "date dans le futur : non devinée"
    return resultat, ""


_RELANCE_FAITE = re.compile(
    r"relance\s+faite\s*\(?\s*(\d{1,2})\s*[/.\-]\s*(\d{1,2})(?:\s*[/.\-]\s*(\d{2}|\d{4}))?")


def lire_relance_faite(texte: str, aujourd_hui: date) -> tuple[date | None, bool]:
    """« Relance faite (jj/mm) » → (date de la relance, mention présente)."""
    t = _sans_accent(texte)
    if "relance" not in t or "faite" not in t:
        return None, False
    m = _RELANCE_FAITE.search(t)
    if not m:
        return None, True
    j, mo, annee = int(m.group(1)), int(m.group(2)), m.group(3)
    try:
        if annee is None:
            date(2000, mo, j if not (mo == 2 and j == 29) else 28)
            resultat = _annee_recente(j, mo, aujourd_hui)
        else:
            a = int(annee) + (2000 if len(annee) == 2 else 0)
            resultat = date(a, mo, j)
    except ValueError:
        return None, True
    if resultat > aujourd_hui:
        return None, True
    return resultat, True


_OUI = {"oui", "o", "x", "ok", "fait", "faite", "envoye", "envoyee", "yes"}
_NON = {"non", "n", "no", "pas encore", "a envoyer", "en attente", "attente"}


def _lire_payee(valeur, aujourd_hui: date) -> tuple[str, date | None]:
    """Colonne « facture payée » : (« paye », « paye_assurance_maladie », « non reconnue »
    ou « »), date du paiement. « PAYE SS » : payée par l'Assurance Maladie."""
    if valeur is None or valeur == "":
        return "", None
    if isinstance(valeur, (datetime, date)):
        jour, _ = lire_date(valeur, aujourd_hui)
        return "paye", jour
    texte = _texte(valeur)
    k = cle(texte)
    if not k:
        return "", None
    if re.search(r"\b(paye|payee|regle|reglee)\s+(par\s+)?(la\s+)?(ss|secu|securite sociale|cpam|am|"
                 r"assurance maladie)\b", k):
        return "paye_assurance_maladie", None
    if "relance" in k and "faite" in k:
        return "", None  # mention de relance, pas de paiement
    if k in _NON or k in {"impaye", "impayee", "non paye", "non payee"}:
        return "", None
    jour, motif = lire_date(texte, aujourd_hui)
    if jour is not None:
        return "paye", jour
    if k in _OUI | {"paye", "payee", "regle", "reglee", "solde", "soldee"}:
        return "paye", None
    if m := re.fullmatch(r"(?:paye|payee|regle|reglee)(?: le)? (.+)", k):
        jour, _ = lire_date(m.group(1).replace(" ", "/"), aujourd_hui)
        return "paye", jour
    return "non reconnue", None


def _lire_attestation(valeur) -> str:
    k = cle(_texte(valeur))
    if not k:
        return ""
    if k in {"oui", "o", "x", "ok", "recue", "recu", "obtenue", "fournie", "presente"}:
        return "obtenue"
    if k in {"non", "n", "non obtenue", "absente", "refusee"}:
        return "non obtenue"
    if k.startswith("relancee") or k.startswith("relance"):
        return "relancée"
    if k.startswith("demande") or k in {"en attente", "attente", "en cours"}:
        return "demandée"
    return "non reconnue"


def _lire_envoyee(valeur) -> str:
    texte = _texte(valeur)
    k = cle(re.sub(r"(?i)relance\s+faite.*$", "", texte))
    if not k:
        return "oui" if texte else ""
    if k in _NON:
        return "non"
    if k in _OUI or re.fullmatch(r"(oui )?(le )?\d{1,2} \d{1,2}( \d{2,4})?", k):
        return "oui"
    return "non reconnue"


def _lire_feuille(valeur) -> str:
    k = cle(_texte(valeur))
    if not k:
        return StatutFeuilleSoins.VIDE
    if k in _OUI or re.fullmatch(r"(oui )?(le )?\d{1,2} \d{1,2}( \d{2,4})?", k):
        return StatutFeuilleSoins.ENVOYEE
    if k in {"pas besoin", "inutile", "sans objet", "non necessaire", "pas necessaire"}:
        return StatutFeuilleSoins.PAS_BESOIN
    if k in {"a faire", "a envoyer", "a remplir"}:
        return StatutFeuilleSoins.A_FAIRE
    if k in {"non", "n", "pas encore"}:
        # DÉCISION PROVISOIRE : « non » = pas encore envoyée ; la feuille de soins suit le
        # paiement (§6.5) : rien à faire tant que la facture n'est pas payée.
        return StatutFeuilleSoins.VIDE
    return "non reconnue"


_SUFFIXE = re.compile(r"^(.*?\S)\s*[-_]?\s*(\d{1,2})$")


def separer_nom(texte: str) -> tuple[str, str, str, int]:
    """« NOM Prénom 2 » → (« NOM Prénom », « NOM », « Prénom », 2).

    # DÉCISION PROVISOIRE : comme l'import des référentiels, les mots en capitales du
    # début forment le nom ; à défaut, le premier mot. Le suffixe « 1 », « 2 »… est
    # retiré et gardé comme rang.
    """
    texte = _texte(texte)
    rang = 0
    if m := _SUFFIXE.match(texte):
        texte, rang = m.group(1).strip(), int(m.group(2))
    mots = texte.split()
    if not mots:
        return "", "", "", rang
    en_capitales = []
    for mot in mots:
        if mot.isupper() and any(ch.isalpha() for ch in mot):
            en_capitales.append(mot)
        else:
            break
    if not en_capitales or len(en_capitales) == len(mots):
        en_capitales = mots[:1]
    nom = " ".join(en_capitales)
    prenom = " ".join(mots[len(en_capitales):])
    return texte, nom, prenom, rang


def _charger(chemin) -> object:
    try:
        from openpyxl import load_workbook

        return load_workbook(Path(chemin), data_only=True)
    except FileNotFoundError as erreur:
        raise ClasseurIllisible("fichier introuvable") from erreur
    except Exception as erreur:  # zip invalide, format inconnu…
        raise ClasseurIllisible(f"fichier illisible ({type(erreur).__name__})") from erreur


def _lire(chemin, aujourd_hui: date) -> _Lecture:
    classeur = _charger(chemin)
    feuille = next((f for f in classeur.worksheets if cle(f.title) == cle(ONGLET_SUIVI)), None)
    onglets = [f.title for f in classeur.worksheets]
    if feuille is None:
        raise ClasseurIllisible(f"onglet « {ONGLET_SUIVI} » absent")

    rangees = feuille.iter_rows()
    en_tetes = None
    for rangee in rangees:
        if any(_texte(c.value) for c in rangee):
            en_tetes = rangee
            break
    if en_tetes is None:
        raise ClasseurIllisible(f"onglet « {ONGLET_SUIVI} » vide")
    colonnes: dict[str, str] = {}
    positions: dict[int, str] = {}
    ignorees: list[str] = []
    for position, cellule in enumerate(en_tetes):
        libelle = _texte(cellule.value)
        k = cle(libelle)
        champ = COLONNES.get(k) or COLONNES.get(k.replace(" ", ""))
        if champ and champ not in colonnes:
            colonnes[champ] = libelle
            positions[position] = champ
        elif libelle:
            ignorees.append(libelle)
    manquantes = [LIBELLES_COLONNES[c] for c in INDISPENSABLES if c not in colonnes]
    if manquantes:
        raise ClasseurIllisible("colonne(s) indispensable(s) absente(s) : "
                                + ", ".join(manquantes))

    lignes = []
    for rangee in rangees:
        cellules = [c for c in rangee]
        valeurs = {champ: None for champ in CHAMPS}
        for position, champ in positions.items():
            if position < len(cellules):
                valeurs[champ] = cellules[position].value
        textes = [_texte(c.value) for c in cellules]
        if not any(textes):
            continue
        premiere = next(c for c, t in zip(cellules, textes) if t)
        statut, couleur = couleur_de(premiere)
        lignes.append(_interpreter(premiere.row, statut, couleur, valeurs, textes, aujourd_hui))
    return _Lecture(lignes, colonnes, ignorees, onglets)


def _interpreter(numero, statut, couleur, valeurs, textes, aujourd_hui) -> LigneClasseur:
    ligne = LigneClasseur(numero=numero, statut=statut, couleur=couleur)
    ligne.patient, ligne.nom, ligne.prenom, ligne.rang = separer_nom(valeurs["patient"] or "")
    if not ligne.patient:
        ligne.erreurs["patient"] = "nom du patient absent"
    elif not ligne.prenom:
        ligne.erreurs["patient"] = "prénom introuvable dans le nom du patient : non deviné"
    ligne.residence = _texte(valeurs["residence"])
    ligne.montant, ligne.montant_en_deux, motif = lire_montant(valeurs["montant"])
    if motif:
        ligne.erreurs["montant"] = motif
    elif ligne.montant <= 0:
        ligne.montant = None
        ligne.erreurs["montant"] = "montant nul ou négatif"
    ligne.date, motif = lire_date(valeurs["date"], aujourd_hui)
    if motif:
        ligne.erreurs["date"] = motif

    email = _texte(valeurs["email"])
    if email:
        try:
            validate_email(email)
            ligne.email = email
        except ValidationError:
            ligne.remarques.append("e-mail du payeur mal formé : ignoré")
    ligne.attestation = _lire_attestation(valeurs["attestation"])
    ligne.envoyee = _lire_envoyee(valeurs["envoyee"])
    ligne.payee, ligne.date_paiement = _lire_payee(valeurs["payee"], aujourd_hui)
    ligne.feuille = _lire_feuille(valeurs["feuille"])

    # DÉCISION PROVISOIRE : « Relance faite (jj/mm) » est cherchée dans toutes les
    # cellules de la ligne (le classeur ne lui réserve pas de colonne).
    mention = False
    for texte in textes:
        jour, trouvee = lire_relance_faite(texte, aujourd_hui)
        if trouvee:
            mention = True
            if jour is not None:
                ligne.date_relance = jour
                break
    if mention and ligne.date_relance is None:
        ligne.remarques.append("« relance faite » sans date lisible")
    return ligne


def lire(chemin, *, aujourd_hui: date | None = None) -> list[LigneClasseur]:
    """Lignes de l'onglet « SUIVI FACTURES » (rien n'est écrit). Lève
    ``ClasseurIllisible`` si le fichier ou l'onglet ne se lit pas."""
    return _lire(chemin, aujourd_hui or horloge.aujourdhui()).lignes


# --- Rapport ------------------------------------------------------------------------------


@dataclass(frozen=True)
class LigneRapport:
    numero_ligne: int | None  # numéro de ligne dans l'onglet ; None : tout le classeur
    niveau: str  # ecartee | avertissement | info
    motif: str


@dataclass
class RapportReprise:
    """Compte rendu de la reprise. ``lues = reprises + deja_reprises + terminees +
    payees + ecartees`` ; ``a_preciser`` compte, parmi les reprises et déjà reprises,
    les lignes de couleur sans légende, absente ou inattendue."""

    simulation: bool = False
    lues: int = 0
    reprises: int = 0
    deja_reprises: int = 0
    terminees: int = 0
    payees: int = 0
    ecartees: int = 0
    a_preciser: int = 0
    total_repris: Decimal = Decimal("0.00")
    par_statut: Counter = field(default_factory=Counter)  # statut → factures reprises
    patients_crees: int = 0
    lieux_crees: int = 0
    payeurs_crees: int = 0
    factures: list[int] = field(default_factory=list)  # identifiants des factures reprises
    lignes: list[LigneRapport] = field(default_factory=list)
    colonnes_ignorees: list[str] = field(default_factory=list)
    onglets_ignores: list[str] = field(default_factory=list)

    def ajouter(self, numero, niveau, motif):
        self.lignes.append(LigneRapport(numero, niveau, motif))

    def filtrer(self, niveau: str | None = None, numero: int | None = None) -> list[LigneRapport]:
        return [l for l in self.lignes if (niveau is None or l.niveau == niveau)
                and (numero is None or l.numero_ligne == numero)]

    def en_texte(self) -> str:
        sortie = ["Reprise du classeur de suivi des factures"]
        if self.simulation:
            sortie[0] += " — SIMULATION : rien n'a été écrit"
        sortie += [
            "",
            f"Onglet « {ONGLET_SUIVI} » : {self.lues} ligne(s) lue(s)",
            f"  {self.reprises} facture(s) reprise(s), total {euros(self.total_repris)}",
        ]
        for statut in STATUTS_REPRIS:
            if self.par_statut.get(statut):
                sortie.append(f"    dont {LIBELLES_STATUT[statut]} : {self.par_statut[statut]}")
        sortie += [
            f"  {self.deja_reprises} déjà reprise(s) lors d'une reprise précédente",
            f"  {self.terminees} non reprise(s) : terminée(s) (vert)",
            f"  {self.payees} non reprise(s) : payée(s) selon la colonne « facture payée »",
            f"  {self.ecartees} écartée(s)",
            f"  {self.a_preciser} à faire préciser (couleur sans légende, absente ou "
            "inattendue : question ouverte du brief §14)",
            f"  Fiches créées : {self.patients_crees} patient(s), {self.lieux_crees} lieu(x), "
            f"{self.payeurs_crees} contact(s) payeur(s)",
        ]
        for onglet in self.onglets_ignores:
            if cle(onglet) == cle(ONGLET_COMPTES):
                sortie.append(f"Onglet « {onglet} » : non repris (remplacé par la vue des "
                              "encaissements)")
            else:
                sortie.append(f"Onglet « {onglet} » : ignoré")
        if self.colonnes_ignorees:
            sortie.append("Colonne(s) inconnue(s) ignorée(s) : " + ", ".join(self.colonnes_ignorees))
        for titre, niveau in (("Lignes écartées", ECARTEE), ("Avertissements", AVERTISSEMENT),
                              ("Informations", INFO)):
            lignes = self.filtrer(niveau)
            if not lignes:
                continue
            sortie += ["", f"{titre} ({len(lignes)}) :"]
            for l in lignes:
                position = f"ligne {l.numero_ligne}" if l.numero_ligne else "classeur"
                sortie.append(f"  {position} : {l.motif}")
        return "\n".join(sortie) + "\n"


# --- Reprise -------------------------------------------------------------------------------


class _Annulation(Exception):
    """Annule la transaction d'une simulation."""


class _Ecartee(Exception):
    """La ligne est écartée ; le message est le motif (sans valeur de cellule)."""


def cle_origine(ligne: LigneClasseur) -> str:
    """Empreinte de « patient normalisé | date | montant | rang » : aucun nom en clair."""
    brut = f"classeur|{cle(ligne.patient)}|{ligne.date.isoformat()}|{ligne.montant}|{ligne.rang}"
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()


def _instant(jour: date) -> datetime:
    # DÉCISION PROVISOIRE : midi, heure du cabinet, pour que le jour lu ne change pas.
    return timezone.make_aware(datetime.combine(jour, time(12, 0)))


def _url(nom: str, pk: int) -> str:
    try:
        return reverse(nom, args=[pk])
    except NoReverseMatch:
        return ""


def cle_tache_preciser(facture_id: int) -> str:
    return f"reprise:preciser:facture:{facture_id}"


def cle_tache_payeur(patient_id: int) -> str:
    return f"reprise:payeur:patient:{patient_id}"


class _Repreneur:
    def __init__(self, rapport: RapportReprise, utilisateur, aujourd_hui: date):
        from apps.relances.models import ParametresRelances, etapes_depuis_json

        self.rapport = rapport
        self.utilisateur = utilisateur
        self.aujourd_hui = aujourd_hui
        self.echeance_jours = int(ParametresFacturation.charger().echeance_jours)
        etapes = etapes_depuis_json(ParametresRelances.charger().calendrier)
        self.jour_relance_1 = next((e.jour for e in etapes if e.code is CodeEtape.RELANCE_1),
                                   None)
        self.premiere_etape = etapes[0].code if etapes else None
        self.vues: dict[str, int] = {}  # clé d'origine → 1re ligne du fichier
        self._lieux: dict[str, set[int]] | None = None
        self._patients: dict[str, set[int]] | None = None

    # -- Référentiels ---------------------------------------------------------------------

    def _index_lieux(self) -> dict[str, set[int]]:
        if self._lieux is None:
            self._lieux = {}
            for pk, affichage, simple in Lieu.objects.values_list("pk", "nom_affichage",
                                                                  "nom_simple"):
                for nom in {cle(affichage), cle(simple)} - {""}:
                    self._lieux.setdefault(nom, set()).add(pk)
        return self._lieux

    def _lieu(self, ligne: LigneClasseur) -> Lieu:
        if not ligne.residence:
            raise _Ecartee("résidence absente : lieu de vie obligatoire pour créer le patient")
        trouves = self._index_lieux().get(cle(ligne.residence), set())
        if len(trouves) > 1:
            raise _Ecartee("résidence ambiguë (plusieurs lieux de ce nom) : non devinée")
        if trouves:
            return Lieu.objects.get(pk=next(iter(trouves)))
        # DÉCISION PROVISOIRE : lieu inconnu créé avec le seul nom, type « autre ».
        lieu = Lieu.objects.create(nom_affichage=ligne.residence[:200], type=TypeLieu.AUTRE)
        self._index_lieux().setdefault(cle(ligne.residence), set()).add(lieu.pk)
        self.rapport.lieux_crees += 1
        self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                             f"résidence inconnue : lieu n°{lieu.pk} créé (type, adresse et "
                             "distance à compléter)")
        return lieu

    def _index_patients(self) -> dict[str, set[int]]:
        if self._patients is None:
            self._patients = {}
            for pk, nom, prenom in Patient.objects.values_list("pk", "nom", "prenom"):
                self._indexer_patient(pk, nom, prenom)
        return self._patients

    def _indexer_patient(self, pk, nom, prenom) -> None:
        index = self._patients if self._patients is not None else self._index_patients()
        for variante in {cle(f"{nom} {prenom}"), cle(f"{prenom} {nom}")} - {""}:
            index.setdefault(variante, set()).add(pk)

    def _patient(self, ligne: LigneClasseur) -> Patient:
        trouves = self._index_patients().get(cle(ligne.patient), set())
        if len(trouves) > 1:
            raise _Ecartee("plusieurs patients de ce nom : rapprochement non deviné")
        if trouves:
            patient = Patient.objects.get(pk=next(iter(trouves)))
            if patient.est_archive:
                self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                     f"patient n°{patient.pk} rapproché : fiche archivée")
            return patient
        lieu = self._lieu(ligne)
        patient = Patient.objects.create(nom=ligne.nom[:120], prenom=ligne.prenom[:120],
                                         lieu_de_vie=lieu)
        self._indexer_patient(patient.pk, patient.nom, patient.prenom)
        self.rapport.patients_crees += 1
        self.rapport.ajouter(ligne.numero, INFO,
                             f"patient n°{patient.pk} créé (date de naissance, ALD et "
                             "médecins à compléter)")
        return patient

    def _payeur(self, ligne: LigneClasseur, patient: Patient) -> Contact | None:
        """Payeur de la facture : contact rapproché par l'e-mail, ou créé, lié comme payeur
        (et payeur par défaut si le patient n'en a pas) ; sinon le destinataire actuel des
        factures du patient."""
        if ligne.email:
            contacts = list(Contact.objects.filter(email__iexact=ligne.email).order_by("pk")[:2])
            if len(contacts) > 1:
                self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                     "plusieurs contacts portent l'e-mail du payeur : payeur "
                                     "non rattaché, à choisir sur la fiche patient")
            else:
                if contacts:
                    contact = contacts[0]
                else:
                    # DÉCISION PROVISOIRE : le classeur ne donne que l'e-mail du payeur ;
                    # contact « aidant » créé, nom à compléter.
                    contact = Contact.objects.create(type=TypeContact.AIDANT,
                                                     nom="PAYEUR À COMPLÉTER",
                                                     email=ligne.email)
                    self.rapport.payeurs_crees += 1
                    self.rapport.ajouter(ligne.numero, INFO,
                                         f"contact payeur n°{contact.pk} créé depuis l'e-mail "
                                         "(nom à compléter)")
                lien, _ = ContactPatient.objects.get_or_create(
                    patient=patient, contact=contact, role=RoleContact.PAYEUR)
                if patient.payeur_par_defaut() is None:
                    lien.definir_payeur_par_defaut()
        destinataire = patient.destinataire_facture()
        if destinataire is None:
            # DÉCISION PROVISOIRE : sans payeur connu, une tâche « coordonnées manquantes »
            # par patient (aucun nom dans le libellé).
            taches.ouvrir(
                Tache.Type.COORDONNEES_MANQUANTES,
                f"Reprise du classeur : renseigner le payeur du patient n°{patient.pk}",
                cle=cle_tache_payeur(patient.pk), objet=patient,
                url_cible=_url("referentiels:patient", patient.pk),
                utilisateur=self._utilisateur_trace,
            )
            self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                 "aucun payeur connu (e-mail absent) : tâche « renseigner le "
                                 "payeur » ouverte")
        return destinataire

    @property
    def _utilisateur_trace(self):
        return self.utilisateur if getattr(self.utilisateur, "is_authenticated", False) else None

    # -- Facture --------------------------------------------------------------------------

    def _numero(self) -> str:
        compteur, _ = Compteur.objects.select_for_update().get_or_create(serie=SerieNumero.REPRISE)
        compteur.dernier_numero += 1
        compteur.save(update_fields=["dernier_numero", "modifie_le"])
        return FORMAT_NUMERO_REPRISE.format(sequence=compteur.dernier_numero)

    def _note(self, ligne: LigneClasseur) -> str:
        morceaux = [f"Reprise du classeur de suivi, ligne {ligne.numero} : "
                    f"{LIBELLES_STATUT[ligne.statut]}."]
        if ligne.montant_en_deux:
            morceaux.append("Montant écrit en deux parties (« a / b ») : total = somme.")
        if ligne.attestation:
            morceaux.append(f"Attestation de droits selon le classeur : {ligne.attestation}.")
        if ligne.feuille == "non reconnue":
            morceaux.append("Feuille de soins : valeur du classeur non reconnue.")
        return " ".join(morceaux)

    def _creer_facture(self, ligne: LigneClasseur, patient: Patient,
                       payeur: Contact | None, cle_facture: str) -> Facture:
        from .services import _copies_destinataire

        numero = self._numero()
        instant = _instant(ligne.date)
        nom, adresse = _copies_destinataire(payeur)
        feuille = ligne.feuille if ligne.feuille != "non reconnue" else StatutFeuilleSoins.VIDE
        a_faire = feuille == StatutFeuilleSoins.A_FAIRE
        facture = Facture.objects.create(
            numero=numero, type=TypeFacture.REPRISE, origine=OrigineFacture.CLASSEUR,
            cle_origine=cle_facture, patient=patient, destinataire=payeur,
            destinataire_nom=nom, destinataire_adresse=adresse,
            reference_paiement=reference_paiement(patient.nom, patient.prenom, numero),
            date_emission=ligne.date, echeance=ligne.date + timedelta(days=self.echeance_jours),
            total=ligne.montant, statut=StatutFacture.ENVOYEE,
            statut_feuille_soins=StatutFeuilleSoins.VIDE if a_faire else feuille,
            emise_le=instant, envoyee_le=instant, note_reprise=self._note(ligne),
        )
        Creance.objects.create(
            debiteur=Debiteur.PAYEUR, patient=patient, payeur=payeur, acte=None,
            facture=facture, montant=ligne.montant, echeance=facture.echeance,
            origine=OrigineFacture.CLASSEUR,
        )
        tracer("facture_reprise", facture, utilisateur=self._utilisateur_trace, numero=numero,
               total=facture.total, statut_classeur=ligne.statut, ligne=ligne.numero)
        if a_faire:
            from .services import marquer_feuille_soins

            marquer_feuille_soins(facture, StatutFeuilleSoins.A_FAIRE, self._utilisateur_trace)
            facture.refresh_from_db()
        return facture

    def _relance_faite(self, ligne: LigneClasseur, facture: Facture) -> None:
        from apps.relances.models import Relance, StatutRelance

        if self.jour_relance_1 is None or self.premiere_etape is not CodeEtape.RELANCE_1:
            self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                 "le calendrier de relance ne commence pas par la relance 1 : "
                                 "relance faite non reportée, à saisir à la main")
            return
        jour = ligne.date_relance
        if jour is not None and jour < ligne.date:
            self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                 "date de « relance faite » antérieure à la facture : ignorée")
            jour = None
        if jour is None:
            # DÉCISION PROVISOIRE : sans date lisible, la relance 1 est datée du jour où le
            # calendrier la prévoyait (date de la facture + jours de la relance 1).
            jour = min(ligne.date + timedelta(days=self.jour_relance_1), self.aujourd_hui)
            self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                 "relance faite sans date : relance 1 datée de la facture "
                                 f"+ {self.jour_relance_1} jours, à vérifier")
        relance = Relance.objects.create(
            facture=facture, etape=CodeEtape.RELANCE_1.value, statut=StatutRelance.ENVOYEE,
            date_due=ligne.date + timedelta(days=self.jour_relance_1), montant=facture.total,
            envoyee_le=_instant(jour), motif_annulation="",
        )
        tracer("relance_reprise", relance, utilisateur=self._utilisateur_trace,
               facture=facture.pk, etape=relance.etape)

    def _suspendre(self, ligne: LigneClasseur, facture: Facture) -> None:
        from apps.relances import services as relances

        motif = {DECEDE: MOTIF_DECES, SANS_LEGENDE: MOTIF_A_PRECISER}.get(ligne.statut,
                                                                         MOTIF_INCONNU)
        relances.contester(facture, motif, self.utilisateur or AnonymousUser())
        # La tâche générique « contestée » de ``contester`` ne dit pas la vraie raison :
        # elle est remplacée par une tâche explicite (la suspension, elle, demeure).
        taches.clore(relances.cle_contestation(facture.pk), statut=Tache.Statut.ANNULEE,
                     utilisateur=self._utilisateur_trace)
        url = _url("facturation:facture", facture.pk)
        if ligne.statut == DECEDE:
            # Même clé que la tâche de décès des relances : la date de décès saisie
            # ensuite ne la double pas, la décision finale la clôt.
            taches.ouvrir(
                Tache.Type.RELANCE,
                f"Décès signalé dans le classeur (facture {facture.numero}) : renseigner la "
                f"date et le notaire chargé de la succession sur la fiche du patient "
                f"n°{facture.patient_id}, puis lever la suspension des relances",
                cle=relances.cle_deces(facture.pk), objet=facture, url_cible=url,
                echeance=self.aujourd_hui, utilisateur=self._utilisateur_trace,
            )
            self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                 "décès signalé : relances suspendues, date de décès à "
                                 "renseigner, tâche de décision ouverte")
        else:
            raison = ("couleur sans légende" if ligne.statut == SANS_LEGENDE
                      else "couleur absente ou inattendue")
            taches.ouvrir(
                Tache.Type.RELANCE,
                f"Reprise du classeur : préciser le statut de la facture {facture.numero} "
                f"(ligne {ligne.numero}, {raison}), puis lever la suspension des relances",
                cle=cle_tache_preciser(facture.pk), objet=facture, url_cible=url,
                echeance=self.aujourd_hui, utilisateur=self._utilisateur_trace,
            )
            self.rapport.ajouter(ligne.numero, AVERTISSEMENT,
                                 f"statut à faire préciser ({raison}, couleur "
                                 f"{ligne.couleur}) : relances suspendues, tâche ouverte")

    # -- Ligne ------------------------------------------------------------------------------

    def traiter(self, ligne: LigneClasseur) -> None:
        rapport = self.rapport
        rapport.lues += 1
        for remarque in ligne.remarques:
            rapport.ajouter(ligne.numero, AVERTISSEMENT, remarque)
        if ligne.statut == TERMINE:
            rapport.terminees += 1
            return
        if ligne.payee == "paye_assurance_maladie":
            # Payée par l'Assurance Maladie : rien n'est attendu du payeur.
            rapport.payees += 1
            rapport.ajouter(ligne.numero, AVERTISSEMENT,
                            "« PAYE SS » : payée par l'Assurance Maladie selon le classeur, "
                            f"non reprise (couleur : {LIBELLES_STATUT[ligne.statut]}, à vérifier)")
            return
        if ligne.payee == "paye":
            # DÉCISION PROVISOIRE : une facture notée payée n'est jamais relancée, même si
            # la couleur dit le contraire.
            rapport.payees += 1
            rapport.ajouter(ligne.numero, AVERTISSEMENT,
                            "notée payée dans la colonne « facture payée » malgré la couleur "
                            f"« {LIBELLES_STATUT[ligne.statut]} » : non reprise, à vérifier")
            return
        if ligne.payee == "non reconnue":
            rapport.ajouter(ligne.numero, AVERTISSEMENT,
                            "colonne « facture payée » : valeur non reconnue, ignorée (paiement "
                            "partiel ? à vérifier)")
        try:
            self._reprendre(ligne)
        except _Ecartee as motif:
            rapport.ecartees += 1
            rapport.ajouter(ligne.numero, ECARTEE, str(motif))

    def _reprendre(self, ligne: LigneClasseur) -> None:
        rapport = self.rapport
        for champ in ("patient", "montant", "date"):
            if champ in ligne.erreurs:
                raise _Ecartee(ligne.erreurs[champ])
        cle_facture = cle_origine(ligne)
        if cle_facture in self.vues:
            raise _Ecartee(f"doublon de la ligne {self.vues[cle_facture]} (même patient, date, "
                           "montant et rang)")
        self.vues[cle_facture] = ligne.numero
        existante = Facture.objects.filter(cle_origine=cle_facture).first()
        if existante is not None:
            rapport.deja_reprises += 1
            if ligne.statut in STATUTS_A_PRECISER:
                rapport.a_preciser += 1
            rapport.ajouter(ligne.numero, INFO,
                            f"déjà reprise (facture {existante.numero}) : rien n'est créé")
            return

        patient = self._patient(ligne)
        payeur = self._payeur(ligne, patient)
        facture = self._creer_facture(ligne, patient, payeur, cle_facture)
        rapport.reprises += 1
        rapport.total_repris += facture.total
        rapport.par_statut[ligne.statut] += 1
        rapport.factures.append(facture.pk)
        if ligne.montant_en_deux:
            rapport.ajouter(ligne.numero, INFO,
                            "montant écrit « a / b » : total = somme des deux montants")
        if ligne.envoyee == "non":
            rapport.ajouter(ligne.numero, AVERTISSEMENT,
                            "colonne « facture envoyée » : non ; reprise comme envoyée à la "
                            "date de la facture, à vérifier")
        if ligne.attestation:
            rapport.ajouter(ligne.numero, INFO,
                            "attestation notée sur la facture (le suivi des demandes "
                            "d'attestation exige un acte)")
        if ligne.feuille == "non reconnue":
            rapport.ajouter(ligne.numero, AVERTISSEMENT,
                            "colonne « feuille de soins » : valeur non reconnue, ignorée")
        if ligne.statut == RELANCE_FAITE:
            self._relance_faite(ligne, facture)
        elif ligne.date_relance is not None:
            rapport.ajouter(ligne.numero, AVERTISSEMENT,
                            "« relance faite » sur une ligne qui n'est pas orange : non "
                            "reportée, à vérifier")
        if ligne.statut in (DECEDE, SANS_LEGENDE, INCONNU):
            self._suspendre(ligne, facture)
            if ligne.statut in STATUTS_A_PRECISER:
                rapport.a_preciser += 1


def reprendre(chemin, *, simulation: bool = False, utilisateur=None,
              aujourd_hui: date | None = None) -> RapportReprise:
    """Reprend les factures non soldées du classeur ``chemin``, dans une seule
    transaction. ``simulation=True`` déroule tout puis annule : le rapport décrit ce qui
    serait fait, rien n'est écrit. Lève ``ClasseurIllisible`` avant toute écriture."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    lecture = _lire(chemin, aujourd_hui)
    rapport = RapportReprise(simulation=simulation)
    rapport.colonnes_ignorees = list(lecture.ignorees)
    rapport.onglets_ignores = [o for o in lecture.onglets if cle(o) != cle(ONGLET_SUIVI)]
    try:
        with transaction.atomic():
            repreneur = _Repreneur(rapport, utilisateur, aujourd_hui)
            for ligne in lecture.lignes:
                repreneur.traiter(ligne)
            if simulation:
                raise _Annulation
            # Journal d'audit : nombres et montants seulement (brief §10).
            tracer("reprise_classeur", None, utilisateur=repreneur._utilisateur_trace,
                   lignes=rapport.lues, factures=rapport.reprises, total=rapport.total_repris,
                   deja_reprises=rapport.deja_reprises, terminees=rapport.terminees,
                   payees=rapport.payees, ecartees=rapport.ecartees,
                   a_preciser=rapport.a_preciser)
    except _Annulation:
        rapport.factures = []
    # Journal technique : compteurs seulement, jamais de nom ni de valeur (brief §10).
    logger.info(
        "reprise classeur simulation=%s lues=%d reprises=%d deja=%d terminees=%d payees=%d "
        "ecartees=%d a_preciser=%d", simulation, rapport.lues, rapport.reprises,
        rapport.deja_reprises, rapport.terminees, rapport.payees, rapport.ecartees,
        rapport.a_preciser,
    )
    return rapport


__all__ = [
    "ClasseurIllisible", "LigneClasseur", "RapportReprise", "LigneRapport", "lire",
    "reprendre", "couleur_de", "lire_montant", "lire_date", "lire_relance_faite",
    "separer_nom", "cle_origine", "FORMAT_NUMERO_REPRISE",
]
