"""Tarifs et parts d'un acte (brief §4 glossaire, §7 « Tarifs et parts »).

Toutes les valeurs viennent d'une ``GrilleTarifaire`` datée : aucune constante ici.
"""

from collections.abc import Iterable
from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal

from regles.argent import ZERO, arrondir, exiger_decimal


class AucuneGrilleEnVigueur(LookupError):
    """Aucune grille n'a de date d'effet antérieure ou égale à la date demandée."""


class GrillesEnConflit(ValueError):
    """Plusieurs grilles portent la même date d'effet : impossible de choisir."""


class PartsIncoherentes(ValueError):
    """Part obligatoire + ticket modérateur ≠ tarif : ligne refusée (§7 Tarifs, règle 3)."""


_CHAMPS_MONTANTS = (
    "valeur_lettre_cle_amo",
    "ifd",
    "ifn",
    "ifs",
    "tarif_km",
    "abattement_km",
)
_CHAMPS_TAUX = ("taux_part_obligatoire", "taux_part_obligatoire_indemnites")


@dataclass(frozen=True)
class GrilleTarifaire:
    """Paramètres tarifaires valables à partir de ``date_effet`` (§7 Tarifs, règle 5).

    ``taux_part_obligatoire_indemnites`` est distinct du taux des actes : la grille FNO
    ne répartit ni l'IFD ni les IK (§7 Tarifs, règle 4, à confirmer en §14).
    """

    date_effet: date
    valeur_lettre_cle_amo: Decimal
    ifd: Decimal
    ifn: Decimal
    ifs: Decimal
    tarif_km: Decimal
    abattement_km: Decimal
    taux_part_obligatoire: Decimal
    taux_part_obligatoire_indemnites: Decimal
    coefficients_ifn: frozenset[Decimal]
    duree_ifs_jours: int

    def __post_init__(self) -> None:
        if not isinstance(self.date_effet, date):
            raise TypeError("date_effet doit être une date")
        for nom in _CHAMPS_MONTANTS + _CHAMPS_TAUX:
            valeur = exiger_decimal(getattr(self, nom), nom)
            if valeur < 0:
                raise ValueError(f"{nom} ne peut pas être négatif")
        for nom in _CHAMPS_TAUX:
            if getattr(self, nom) > 1:
                raise ValueError(f"{nom} est un taux entre 0 et 1")
        if not isinstance(self.coefficients_ifn, frozenset):
            raise TypeError("coefficients_ifn doit être un frozenset de Decimal")
        for coefficient in self.coefficients_ifn:
            exiger_decimal(coefficient, "coefficients_ifn")
        if isinstance(self.duree_ifs_jours, bool) or not isinstance(self.duree_ifs_jours, int):
            raise TypeError("duree_ifs_jours doit être un entier")
        if self.duree_ifs_jours < 0:
            raise ValueError("duree_ifs_jours ne peut pas être négatif")


def grille_en_vigueur(grilles: Iterable[GrilleTarifaire], le: date) -> GrilleTarifaire:
    """Grille de plus grande ``date_effet <= le`` (§7 Tarifs, règle 5).

    Lue à la date de l'acte : un changement de tarif ne modifie jamais un acte passé.
    """
    candidates = [g for g in grilles if g.date_effet <= le]
    if not candidates:
        raise AucuneGrilleEnVigueur(f"aucune grille tarifaire en vigueur le {le.isoformat()}")
    plus_recente = max(g.date_effet for g in candidates)
    retenues = [g for g in candidates if g.date_effet == plus_recente]
    if len(retenues) > 1:
        raise GrillesEnConflit(
            f"{len(retenues)} grilles tarifaires prennent effet le {plus_recente.isoformat()}"
        )
    return retenues[0]


def montant_acte(coefficient: Decimal, grille: GrilleTarifaire) -> Decimal:
    """Coefficient × valeur de la lettre-clé AMO, arrondi au centime (§7 Tarifs, règle 1)."""
    return arrondir(exiger_decimal(coefficient, "coefficient") * grille.valeur_lettre_cle_amo)


def valider_parts_publiees(
    tarif: Decimal, part_obligatoire: Decimal, ticket_moderateur: Decimal
) -> None:
    """Refuse une ligne dont les deux parts ne font pas le tarif (§7 Tarifs, règle 3)."""
    tarif = exiger_decimal(tarif, "tarif")
    part_obligatoire = exiger_decimal(part_obligatoire, "part_obligatoire")
    ticket_moderateur = exiger_decimal(ticket_moderateur, "ticket_moderateur")
    if part_obligatoire < 0 or ticket_moderateur < 0:
        raise PartsIncoherentes("une part ne peut pas être négative")
    if part_obligatoire + ticket_moderateur != tarif:
        raise PartsIncoherentes(
            f"{part_obligatoire} + {ticket_moderateur} ≠ {tarif} : ligne refusée"
        )


@dataclass(frozen=True)
class PartsActe:
    """Tarif d'un acte et sa répartition (§4 : part CPAM, ticket modérateur).

    Toujours cohérente : ``part_obligatoire + ticket_moderateur == tarif``.
    """

    tarif: Decimal
    part_obligatoire: Decimal
    ticket_moderateur: Decimal

    def __post_init__(self) -> None:
        for champ in fields(self):
            exiger_decimal(getattr(self, champ.name), champ.name)
        valider_parts_publiees(self.tarif, self.part_obligatoire, self.ticket_moderateur)


def parts_acte(
    tarif: Decimal,
    grille: GrilleTarifaire,
    *,
    ald_en_rapport: bool,
    parts_publiees: PartsActe | None = None,
) -> PartsActe:
    """Répartit le tarif entre part obligatoire et ticket modérateur (§4, §7 Tarifs).

    Soin en rapport avec l'ALD : 100 % part obligatoire. Hors ALD : parts publiées par
    la grille FNO si fournies (règle 3), sinon part obligatoire = tarif × taux, arrondie,
    et ticket modérateur = le reste.
    """
    tarif = exiger_decimal(tarif, "tarif")
    if ald_en_rapport:
        return PartsActe(tarif=tarif, part_obligatoire=tarif, ticket_moderateur=ZERO)
    if parts_publiees is not None:
        if parts_publiees.tarif != tarif:
            raise PartsIncoherentes(
                f"parts publiées pour un tarif de {parts_publiees.tarif}, acte à {tarif}"
            )
        return parts_publiees
    part_obligatoire = arrondir(tarif * grille.taux_part_obligatoire)
    return PartsActe(
        tarif=tarif,
        part_obligatoire=part_obligatoire,
        ticket_moderateur=tarif - part_obligatoire,
    )
