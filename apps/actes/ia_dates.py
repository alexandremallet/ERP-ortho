"""Dates écrites à la main ou dans un e-mail → dates du calendrier (assistant, décision D60).

Le modèle rend les dates comme il les lit (« mardi 17 », « 17/11 », « 17 novembre »,
« demain ») ; ce module les transforme en dates, par rapport à une date de référence (jour
de la photo de l'agenda, jour où l'e-mail a été collé). Fonctions pures : ni base, ni
horloge.

- ``sens="avenir"`` (agenda) : année et mois sous-entendus pris pour la prochaine date
  vraisemblable ; un jour de semaine seul = le prochain à venir (aujourd'hui compris).
- ``sens="passe"`` (date d'un e-mail) : la date la plus récente qui ne dépasse pas la
  référence.

Rien n'est deviné : ce qui ne se lit pas rend ``date=None``. Une date lue mais douteuse
(jour de semaine qui ne correspond pas, mois non écrit, date passée ou lointaine) rend
``sure=False`` avec une explication en mots simples.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

AVENIR = "avenir"
PASSE = "passe"

# Un agenda photographié après coup : une date jusqu'à 7 jours en arrière reste sûre.
TOLERANCE_PASSE_JOURS = 7
# Au-delà, une date sans année est prise l'année suivante (sens « avenir »).
FENETRE_PASSE_JOURS = 31
HORIZON_JOURS = 366

JOURS = {
    "lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5,
    "dimanche": 6, "lun": 0, "mar": 1, "mer": 2, "jeu": 3, "ven": 4, "sam": 5, "dim": 6,
}
NOMS_JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MOIS = {
    "janv": 1, "janvier": 1, "jan": 1, "fev": 2, "fevr": 2, "fevrier": 2, "mars": 3,
    "avr": 4, "avril": 4, "mai": 5, "juin": 6, "juil": 7, "juillet": 7, "aout": 8,
    "sept": 9, "sep": 9, "septembre": 9, "oct": 10, "octobre": 10, "nov": 11,
    "novembre": 11, "dec": 12, "decembre": 12,
}

_NUMERIQUE = re.compile(r"(?<!\d)(\d{1,2})\s*[/.\-]\s*(\d{1,2})(?:\s*[/.\-]\s*(\d{4}|\d{2}))?(?!\d)")
_TEXTE_MOIS = re.compile(
    r"(?<!\d)(\d{1,2})(?:er)?\s+(" + "|".join(sorted(MOIS, key=len, reverse=True))
    + r")\b\.?(?:\s+(\d{4}))?")
_JOUR_SEMAINE = re.compile(r"\b(" + "|".join(sorted(JOURS, key=len, reverse=True)) + r")\b")
_NOMBRE = re.compile(r"(?<![\d:h])(\d{1,2})(?:er)?(?![\d:h])")


@dataclass(frozen=True)
class DateLue:
    date: date | None
    sure: bool
    explication: str = ""
    # Jour ET mois écrits (« 17/11 », « 17 novembre ») : seule une date complète permet de
    # cocher d'office une ligne d'agenda.
    complete: bool = False


def _simplifier(texte: str) -> str:
    texte = unicodedata.normalize("NFKD", str(texte or "")).lower().replace("’", "'")
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texte).strip()


def _construire(annee: int, mois: int, jour: int) -> date | None:
    try:
        return date(annee, mois, jour)
    except ValueError:
        return None


def _annee_sous_entendue(mois: int, jour: int, reference: date, sens: str) -> date | None:
    candidats = [d for a in (reference.year - 1, reference.year, reference.year + 1)
                 if (d := _construire(a, mois, jour)) is not None]
    if not candidats:
        return None
    if sens == PASSE:
        passes = [d for d in candidats if d <= reference + timedelta(days=1)]
        return max(passes) if passes else None
    a_venir = [d for d in candidats if d >= reference - timedelta(days=FENETRE_PASSE_JOURS)]
    return min(a_venir) if a_venir else None


def _mois_voisins(reference: date, avant: int, apres: int):
    for decalage in range(-avant, apres + 1):
        mois = reference.month - 1 + decalage
        yield reference.year + mois // 12, mois % 12 + 1


def _jour_et_semaine(jour: int, jour_semaine: int, reference: date, sens: str) -> date | None:
    """« mardi 17 » : le 17 d'un mois voisin qui tombe un mardi, le plus proche dans le
    bon sens."""
    candidats = [d for a, m in _mois_voisins(reference, 2, 3)
                 if (d := _construire(a, m, jour)) is not None and d.weekday() == jour_semaine]
    if sens == PASSE:
        passes = [d for d in candidats if d <= reference]
        return max(passes) if passes else None
    a_venir = [d for d in candidats if d >= reference - timedelta(days=TOLERANCE_PASSE_JOURS)]
    return min(a_venir) if a_venir else None


def _jour_seul(jour: int, reference: date, sens: str) -> date | None:
    candidats = [d for a, m in _mois_voisins(reference, 1, 1)
                 if (d := _construire(a, m, jour)) is not None]
    if sens == PASSE:
        passes = [d for d in candidats if d <= reference]
        return max(passes) if passes else None
    a_venir = [d for d in candidats if d >= reference - timedelta(days=TOLERANCE_PASSE_JOURS)]
    return min(a_venir) if a_venir else None


def _semaine_seule(jour_semaine: int, reference: date, sens: str) -> date:
    if sens == PASSE:
        return reference - timedelta(days=(reference.weekday() - jour_semaine) % 7)
    return reference + timedelta(days=(jour_semaine - reference.weekday()) % 7)


def _annee_ecrite(texte: str | None) -> int | None:
    if not texte:
        return None
    annee = int(texte)
    return annee + 2000 if annee < 100 else annee


def _controler(trouvee: date, reference: date, sens: str, *, sure: bool,
               explication: str = "") -> DateLue:
    """Date lue → sûre ou douteuse selon sa distance à la référence."""
    if sens == PASSE:
        if trouvee > reference + timedelta(days=1):
            return DateLue(trouvee, False, "date dans le futur")
        return DateLue(trouvee, sure, explication)
    if trouvee < reference - timedelta(days=TOLERANCE_PASSE_JOURS):
        motif = ("date passée (l'an dernier)" if trouvee.year < reference.year
                 else "date passée")
        return DateLue(trouvee, False, motif)
    if trouvee > reference + timedelta(days=HORIZON_JOURS):
        return DateLue(trouvee, False, "date lointaine")
    return DateLue(trouvee, sure, explication)


def lire_date(texte: str | None, reference: date, sens: str = AVENIR) -> DateLue:
    """Date écrite → ``DateLue`` (voir l'en-tête du module)."""
    t = _simplifier(texte or "")
    if not t:
        return DateLue(None, False, "aucune date écrite")

    # Mots relatifs.
    for mots, decalage in (("apres-demain", 2), ("apres demain", 2), ("avant-hier", -2),
                           ("avant hier", -2), ("aujourd'hui", 0), ("aujourd hui", 0),
                           ("ce jour", 0), ("demain", 1), ("hier", -1)):
        if mots in t:
            return _controler(reference + timedelta(days=decalage), reference, sens, sure=True)

    semaine = _JOUR_SEMAINE.search(t)
    jour_semaine = JOURS[semaine.group(1)] if semaine else None

    def avec_semaine(trouvee: date, explication: str = "") -> DateLue:
        if jour_semaine is not None and trouvee.weekday() != jour_semaine:
            return DateLue(trouvee, False, f"le {trouvee:%d/%m} n'est pas un "
                                           f"{NOMS_JOURS[jour_semaine]}", complete=True)
        lue = _controler(trouvee, reference, sens, sure=True, explication=explication)
        return DateLue(lue.date, lue.sure, lue.explication, complete=True)

    # « 17 novembre », « 17 nov. 2026 ».
    for m in _TEXTE_MOIS.finditer(t):
        jour, mois, annee = int(m.group(1)), MOIS[m.group(2)], _annee_ecrite(m.group(3))
        trouvee = (_construire(annee, mois, jour) if annee
                   else _annee_sous_entendue(mois, jour, reference, sens))
        if trouvee is not None:
            return avec_semaine(trouvee)

    # « 17/11 », « 17-11-26 », « 17.11.2026 ».
    for m in _NUMERIQUE.finditer(t):
        jour, mois, annee = int(m.group(1)), int(m.group(2)), _annee_ecrite(m.group(3))
        if not (1 <= mois <= 12):
            continue
        trouvee = (_construire(annee, mois, jour) if annee
                   else _annee_sous_entendue(mois, jour, reference, sens))
        if trouvee is not None:
            return avec_semaine(trouvee)

    # Sans mois : le reste de la ligne ne doit contenir qu'un nombre plausible.
    nombres = [int(n) for n in _NOMBRE.findall(t) if 1 <= int(n) <= 31]
    if jour_semaine is not None and nombres:
        trouvee = _jour_et_semaine(nombres[0], jour_semaine, reference, sens)
        if trouvee is None:
            return DateLue(None, False, "jour de la semaine et numéro incompatibles")
        return _controler(trouvee, reference, sens, sure=True)
    if jour_semaine is not None:
        return _controler(_semaine_seule(jour_semaine, reference, sens), reference, sens,
                          sure=True)
    if len(nombres) == 1 and re.fullmatch(r"(le )?\d{1,2}(er)?", t):
        trouvee = _jour_seul(nombres[0], reference, sens)
        if trouvee is not None:
            lue = _controler(trouvee, reference, sens, sure=False)
            return DateLue(lue.date, False, lue.explication or "mois non écrit")
    return DateLue(None, False, "date illisible")


def annee_valide(jour: date) -> bool:
    """Garde-fou des dates corrigées à la main (année entre 2000 et 2100)."""
    return 2000 <= jour.year <= 2100
