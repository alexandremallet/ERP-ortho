"""Classeur de suivi des factures FICTIF, de même forme que « Comptes Factures Cab Ortho »
(brief annexe F, §10 « Développement », §12 lot 4).

Le vrai classeur contient des données réelles : il n'est jamais lu ni copié. Ce module
écrit un classeur ``.xlsx`` inventé, avec les deux onglets, toutes les couleurs de ligne
de l'annexe F (y compris les deux sans légende), une ligne sans couleur, une couleur
inattendue et chaque irrégularité citée : montants nombres ou texte (« 35,35 »,
« 35,35 € », « a / b »), dates Excel ou texte (« jj/mm/aaaa », « jj/mm/aa », « jj/mm »),
e-mail du payeur absent sur la plupart des lignes, suffixe « 1 » / « 2 », valeurs libres
« Relance faite (jj/mm) » et « PAYE SS ».

Noms visiblement inventés (« FICTIF-… »), e-mails en ``@exemple.invalid``.

``lignes_fictives(graine)`` décrit ce que contient le classeur et ce que la reprise doit
en faire : les tests s'y comparent.

# DÉCISION PROVISOIRE : libellés des en-têtes inventés d'après l'annexe F ; les vrais
# libellés sont à confirmer (la reprise les lit par synonymes).
"""
from __future__ import annotations

import os
import random
import tempfile
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

ONGLET_SUIVI = "SUIVI FACTURES"
ONGLET_COMPTES = "COMPTES"
EN_TETES = (
    "Patient", "Résidence", "Montant", "Date", "Mail payeur", "Attestation",
    "Facture envoyée", "Facture payée", "Feuille de soins envoyée",
)
# Date de référence du classeur fictif : les dates « jj/mm » se lisent par rapport à elle.
REFERENCE = date(2026, 11, 12)

TILLEULS = "Résidence Fictive des Tilleuls"
LAC = "EHPAD Imaginaire du Lac"
_GOLF = "FICTIF-GOLF Gérard"  # deux lignes identiques : la seconde est un doublon
D = Decimal


@dataclass(frozen=True)
class LigneFictive:
    """Une ligne du classeur fictif et ce que la reprise doit en faire.

    ``couleur`` : remplissage écrit tel quel (« FFD9EAD3 », « d9ead3 »…), None sans
    remplissage. ``statut`` : couleur interprétée. ``attendu`` : « terminee » (verte, non
    reprise), « reprise », « payee » (non reprise : payée selon la colonne « payée »),
    « ecartee ». ``etiquettes`` : irrégularités portées par la ligne.
    """

    patient: str
    residence: str
    montant: object
    date: object
    email: str = ""
    attestation: str = ""
    envoyee: str = "oui"
    payee: object = ""
    feuille: str = ""
    couleur: str | None = None
    statut: str = ""
    attendu: str = "reprise"
    total: Decimal | None = None
    date_facture: date | None = None
    date_relance: date | None = None
    etiquettes: frozenset[str] = field(default_factory=frozenset)
    numero: int = 0  # numéro de ligne dans l'onglet (en-tête = 1), fixé à l'écriture


def _l(*args, etiquettes=(), **kwargs) -> LigneFictive:
    return LigneFictive(*args, etiquettes=frozenset(etiquettes), **kwargs)


def _modeles() -> list[LigneFictive]:
    vert, rouge, orange, violet = "FFD9EAD3", "FFFF0000", "FFFF9900", "FFD9D2E9"
    return [
        # --- Terminées (vert) : non reprises -------------------------------------------
        _l("FICTIF-ALPHA Albertine", TILLEULS, 35.35, datetime(2026, 6, 2),
           "aidant.alpha@exemple.invalid", "oui", "oui", "12/07/2026", "oui",
           couleur=vert, statut="termine", attendu="terminee"),
        _l("FICTIF-BRAVO Bernard", TILLEULS, "88,37", "03/06/2026", "", "non", "oui",
           "PAYE SS", "pas besoin", couleur="d9ead3", statut="termine", attendu="terminee",
           etiquettes={"couleur_minuscules"}),
        _l("FICTIF-CHARLIE Colette", LAC, 61.85, datetime(2026, 5, 10), "", "", "oui",
           datetime(2026, 6, 20), "non", couleur="00D9EAD3", statut="termine",
           attendu="terminee", etiquettes={"couleur_alpha_00"}),
        _l("FICTIF-DELTA Denise", LAC, "35,35 €", "15/05/26", couleur=vert, statut="termine",
           attendu="terminee"),
        _l("FICTIF-UNIFORM Ursule", LAC, 35.35, datetime(2026, 4, 3), payee="oui",
           couleur=vert, statut="termine", attendu="terminee"),
        # --- À relancer (rouge) -------------------------------------------------------
        _l("FICTIF-ECHO Édouard 1", TILLEULS, "35,35", "02/09/2026",
           "famille.echo@exemple.invalid", "demandée", "oui", "", "non", couleur=rouge,
           statut="a_relancer", total=D("35.35"), date_facture=date(2026, 9, 2),
           etiquettes={"suffixe", "montant_virgule", "date_texte", "email"}),
        _l("FICTIF-FOXTROT Fernande", LAC, "35,35 / 53,02", "21/08/26", "", "non", "oui",
           couleur="ff0000", statut="a_relancer", total=D("88.37"),
           date_facture=date(2026, 8, 21),
           etiquettes={"montant_barre", "date_aa", "couleur_minuscules", "sans_email"}),
        _l(_GOLF, LAC, 35.35, "18/09", couleur=rouge, statut="a_relancer",
           total=D("35.35"), date_facture=date(2026, 9, 18), etiquettes={"jj_mm", "sans_email"}),
        _l("FICTIF-HOTEL Huguette", "Domicile", "35.35", datetime(2026, 8, 4),
           "aidante.hotel@exemple.invalid", "oui", "oui", "", "pas besoin",
           couleur="FF0000", statut="a_relancer", total=D("35.35"),
           date_facture=date(2026, 8, 4), etiquettes={"montant_point", "email", "lieu_inconnu"}),
        _l("FICTIF-TANGO Thérèse", "Nouvelle Résidence Inventée", 61.85, datetime(2026, 10, 1),
           couleur=rouge, statut="a_relancer", total=D("61.85"),
           date_facture=date(2026, 10, 1), etiquettes={"lieu_inconnu", "sans_email"}),
        _l("FICTIF-VICTOR Valentin", TILLEULS, 88.37, datetime(2026, 10, 20),
           "famille.victor@exemple.invalid", couleur=rouge, statut="a_relancer",
           total=D("88.37"), date_facture=date(2026, 10, 20), etiquettes={"email"}),
        # --- Relance faite, en attente (orange) ---------------------------------------
        _l("FICTIF-ECHO Édouard 2", TILLEULS, "88,37", "07/07/2026",
           "famille.echo@exemple.invalid", "", "oui", "Relance faite (10/08)", "",
           couleur=orange, statut="relance_faite", total=D("88.37"),
           date_facture=date(2026, 7, 7), date_relance=date(2026, 8, 10),
           etiquettes={"suffixe", "relance_faite", "email"}),
        _l("FICTIF-INDIA Irène", TILLEULS, 61.85, datetime(2026, 7, 1), "", "", "oui",
           "Relance faite (01/08)", couleur=orange, statut="relance_faite",
           total=D("61.85"), date_facture=date(2026, 7, 1), date_relance=date(2026, 8, 1),
           etiquettes={"relance_faite", "sans_email"}),
        _l("FICTIF-JULIETT Jules", TILLEULS, "61,85", "20/06/2026", couleur=orange,
           statut="relance_faite", total=D("61.85"), date_facture=date(2026, 6, 20),
           date_relance=date(2026, 7, 20), etiquettes={"relance_sans_date", "sans_email"}),
        _l("FICTIF-WHISKEY Wanda", LAC, 35.35, datetime(2026, 9, 1),
           "aidant.whiskey@exemple.invalid", "", "oui — Relance faite (05/10)", "", "à faire",
           couleur="FFFF9900", statut="relance_faite", total=D("35.35"),
           date_facture=date(2026, 9, 1), date_relance=date(2026, 10, 5),
           etiquettes={"relance_faite", "relance_autre_colonne", "email", "feuille_a_faire"}),
        # --- Décédé (violet) -------------------------------------------------------------
        _l("FICTIF-KILO Kléber", LAC, 88.37, "01/09/2026", couleur=violet, statut="decede",
           total=D("88.37"), date_facture=date(2026, 9, 1), etiquettes={"sans_email"}),
        _l("FICTIF-XRAY Xavier", TILLEULS, "35,35", datetime(2026, 8, 30), couleur="D9D2E9",
           statut="decede", total=D("35.35"), date_facture=date(2026, 8, 30),
           etiquettes={"sans_email"}),
        # --- Sans légende (rose pâle, gris clair) ---------------------------------------
        _l("FICTIF-LIMA Lucienne", TILLEULS, "35,35", "11/08/2026", couleur="FFF4CCCC",
           statut="sans_legende", total=D("35.35"), date_facture=date(2026, 8, 11),
           etiquettes={"sans_email"}),
        _l("FICTIF-ZULU Zoé", LAC, 61.85, datetime(2026, 7, 12), couleur="f4cccc",
           statut="sans_legende", total=D("61.85"), date_facture=date(2026, 7, 12),
           etiquettes={"sans_email"}),
        _l("FICTIF-MIKE Marcel", LAC, "35,35", "13/08/2026", couleur="FFF3F4F6",
           statut="sans_legende", total=D("35.35"), date_facture=date(2026, 8, 13),
           etiquettes={"sans_email"}),
        _l("FICTIF-YANKEE Yvette", TILLEULS, 88.37, datetime(2026, 6, 28), couleur="F3F4F6",
           statut="sans_legende", total=D("88.37"), date_facture=date(2026, 6, 28),
           etiquettes={"sans_email"}),
        # --- Sans couleur, couleur inattendue : statut inconnu, signalé ----------------
        _l("FICTIF-NOVEMBER Nadine", LAC, "35,35", "25/08/2026", couleur=None,
           statut="inconnu", total=D("35.35"), date_facture=date(2026, 8, 25),
           etiquettes={"sans_couleur", "sans_email"}),
        _l("FICTIF-OSCAR Odette", TILLEULS, 61.85, datetime(2026, 9, 9), couleur="FFC9DAF8",
           statut="inconnu", total=D("61.85"), date_facture=date(2026, 9, 9),
           etiquettes={"couleur_inattendue", "sans_email"}),
        # --- Payée selon la colonne « payée » malgré la couleur : non reprise ----------
        _l("FICTIF-SIERRA Simone", LAC, 35.35, "14/09/2026", payee="PAYE SS",
           couleur=rouge, statut="a_relancer", attendu="payee", etiquettes={"paye_ss"}),
        # --- Écartées, jamais devinées ---------------------------------------------------
        _l("FICTIF-PAPA Paulette", TILLEULS, "à voir", "03/09/2026", couleur=rouge,
           statut="a_relancer", attendu="ecartee", etiquettes={"montant_illisible"}),
        _l("FICTIF-QUEBEC Quentin", LAC, "35,35 / ?", "04/09/2026", couleur=rouge,
           statut="a_relancer", attendu="ecartee", etiquettes={"montant_barre_illisible"}),
        _l("FICTIF-ROMEO Roger", LAC, 35.35, "début juin", couleur=rouge, statut="a_relancer",
           attendu="ecartee", etiquettes={"date_illisible"}),
        _l("", LAC, 35.35, "05/09/2026", couleur=rouge, statut="a_relancer",
           attendu="ecartee", etiquettes={"patient_vide"}),
        _l("FICTIFMONONYME", TILLEULS, 35.35, "06/09/2026", couleur=rouge,
           statut="a_relancer", attendu="ecartee", etiquettes={"prenom_absent"}),
        # Copie exacte de la ligne de FICTIF-GOLF : la seconde occurrence est écartée.
        _l(_GOLF, LAC, 35.35, "18/09", couleur=rouge, statut="a_relancer",
           total=D("35.35"), date_facture=date(2026, 9, 18), etiquettes={"doublon"}),
    ]


def lignes_fictives(graine: int = 1) -> list[LigneFictive]:
    """Lignes du classeur fictif dans l'ordre où ``generer`` les écrit (même graine), avec
    leur numéro de ligne et ce que la reprise doit en faire."""
    lignes = _modeles()
    random.Random(graine).shuffle(lignes)
    resultat, golf_vu = [], False
    for numero, ligne in enumerate(lignes, start=2):
        if ligne.patient == _GOLF:
            # Des deux lignes identiques, la première est reprise, la seconde écartée.
            if golf_vu:
                ligne = replace(ligne, attendu="ecartee", etiquettes=frozenset({"doublon"}))
            else:
                ligne = replace(ligne, attendu="reprise",
                                etiquettes=frozenset({"jj_mm", "sans_email"}))
            golf_vu = True
        resultat.append(replace(ligne, numero=numero))
    return resultat


def _ecrire_suivi(feuille, lignes: list[LigneFictive]) -> None:
    from openpyxl.styles import Font, PatternFill

    feuille.append(list(EN_TETES))
    for cellule in feuille[1]:
        cellule.font = Font(bold=True)
    for ligne in lignes:
        valeurs = [ligne.patient, ligne.residence, ligne.montant, ligne.date, ligne.email,
                   ligne.attestation, ligne.envoyee, ligne.payee, ligne.feuille]
        feuille.append([None if v == "" else v for v in valeurs])
        for cellule in feuille[ligne.numero]:
            if isinstance(cellule.value, datetime):
                cellule.number_format = "DD/MM/YYYY"
            if ligne.couleur is not None:
                cellule.fill = PatternFill("solid", fgColor=ligne.couleur)
    for colonne, largeur in zip("ABCDEFGHI", (28, 30, 14, 12, 30, 12, 22, 24, 22)):
        feuille.column_dimensions[colonne].width = largeur


def _ecrire_comptes(feuille) -> None:
    """Onglet COMPTES : une colonne par mois, une cellule par encaissement, colorée selon
    le payeur, en gras si attendu. La reprise l'ignore (remplacé par la vue des
    encaissements)."""
    from openpyxl.styles import Font, PatternFill

    mois = ["Juin 2026", "Juillet 2026", "Août 2026", "Septembre 2026", "Octobre 2026"]
    feuille.append(mois)
    montants = [[35.35, 88.37, None, 61.85, 35.35], [53.02, None, 35.35, 88.37, None],
                [None, 61.85, 88.37, None, 53.02]]
    couleurs = ["FFFCE5CD", "FFCFE2F3", "FFD9EAD3"]
    for rang, rangee in enumerate(montants):
        feuille.append(rangee)
        for cellule in feuille[rang + 2]:
            if cellule.value is not None:
                cellule.fill = PatternFill("solid", fgColor=couleurs[rang])
                cellule.font = Font(bold=(rang == 1))


def generer(chemin, *, graine: int = 1) -> None:
    """Écrit le classeur fictif ``chemin`` (.xlsx), atomiquement (fichier temporaire du
    même dossier puis ``os.replace``)."""
    from openpyxl import Workbook

    chemin = Path(chemin)
    classeur = Workbook()
    suivi = classeur.active
    suivi.title = ONGLET_SUIVI
    _ecrire_suivi(suivi, lignes_fictives(graine))
    _ecrire_comptes(classeur.create_sheet(ONGLET_COMPTES))

    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=chemin.parent, prefix=f".{chemin.name}.",
                                      suffix=".partiel")
    os.close(fd)
    try:
        classeur.save(temporaire)
        os.replace(temporaire, chemin)
    except BaseException:
        try:
            os.unlink(temporaire)
        except FileNotFoundError:
            pass
        raise
