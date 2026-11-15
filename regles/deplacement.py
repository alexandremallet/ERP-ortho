"""Déplacement d'une visite : IF, IK et acte porteur (brief §4 IF/IK, §7 « Déplacement »)."""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum

from regles.argent import arrondir, exiger_decimal
from regles.tarifs import GrilleTarifaire


class TypeIF(Enum):
    """Indemnité forfaitaire de déplacement (§4 glossaire, IF)."""

    IFD = "IFD"
    IFN = "IFN"
    IFS = "IFS"


def indemnite_kilometrique(km_aller_retour: Decimal | int, grille: GrilleTarifaire) -> Decimal:
    """IK = max(0, km aller-retour − abattement) × tarif kilométrique (§7 Déplacement, règle 3)."""
    km = exiger_decimal(km_aller_retour, "km_aller_retour")
    if km < 0:
        raise ValueError("km_aller_retour ne peut pas être négatif")
    km_factures = max(km - grille.abattement_km, Decimal(0))
    return arrondir(km_factures * grille.tarif_km)


def type_indemnite_forfaitaire(
    coefficient_acte: Decimal,
    date_acte: date,
    grille: GrilleTarifaire,
    *,
    date_sortie_hospitalisation: date | None = None,
) -> TypeIF:
    """IFD par défaut ; IFN ou IFS quand leurs conditions sont remplies (§7 Déplacement, règle 4).

    IFN : coefficient de l'acte parmi ``grille.coefficients_ifn`` (§4 : AMO 15,6 et 15,7).
    IFS : acte du jour de sortie au ``grille.duree_ifs_jours``-ième jour inclus après
    l'hospitalisation (§4 : jusqu'au 35e jour).
    """
    coefficient = exiger_decimal(coefficient_acte, "coefficient_acte")
    ifn_possible = coefficient in grille.coefficients_ifn
    ifs_possible = False
    if date_sortie_hospitalisation is not None:
        # DÉCISION PROVISOIRE : le jour de sortie compte comme J0 ; le 35e jour après
        # est sortie + 35 jours (inclus). Le brief ne fixe pas le mode de décompte.
        fin_ifs = date_sortie_hospitalisation + timedelta(days=grille.duree_ifs_jours)
        ifs_possible = date_sortie_hospitalisation <= date_acte <= fin_ifs
    # DÉCISION PROVISOIRE : si IFN et IFS sont tous deux possibles, IFN l'emporte.
    # Le brief ne fixe pas la priorité ; les deux montants sont identiques aujourd'hui.
    if ifn_possible:
        return TypeIF.IFN
    if ifs_possible:
        return TypeIF.IFS
    return TypeIF.IFD


def montant_indemnite_forfaitaire(type_if: TypeIF, grille: GrilleTarifaire) -> Decimal:
    """Montant de l'indemnité forfaitaire lu dans la grille en vigueur."""
    montants = {TypeIF.IFD: grille.ifd, TypeIF.IFN: grille.ifn, TypeIF.IFS: grille.ifs}
    return arrondir(montants[TypeIF(type_if)])


@dataclass(frozen=True)
class ActeDeVisite:
    """Acte d'une visite vu par la règle du porteur du déplacement.

    ``en_attente`` : l'acte est en circuit E (ordonnance absente ou non conforme, ALD à
    préciser) ; il ne porte pas le déplacement (décision D10), sauf quand c'est à son
    médecin qu'on demande la mention « à domicile » (décision D90, voir
    ``choisir_acte_porteur``). ``choisi`` : l'utilisatrice a coché « Facturer les IK/IF
    sur ce patient » sur cet acte (décision D11).
    """

    identifiant: Hashable
    realise: bool
    mention_a_domicile: bool
    ordre: int
    en_attente: bool = False
    choisi: bool = False

    def __post_init__(self) -> None:
        for nom in ("en_attente", "choisi"):
            if not isinstance(getattr(self, nom), bool):
                raise TypeError(f"{nom} doit être un booléen")


@dataclass(frozen=True)
class ChoixPorteur:
    """Acte qui porte le déplacement de la visite, et besoin de demander « à domicile ».

    ``manuel`` : le porteur vient de la case cochée. ``choix_refuse`` : l'acte coché est
    en attente (circuit E), le choix automatique s'est appliqué à sa place.
    ``choix_multiple`` : plusieurs actes réalisés sont cochés ; le premier saisi a été
    retenu. ``tous_en_attente`` : tous les actes réalisés sont en attente, aucun ne porte
    le déplacement tant que l'un d'eux n'en sort pas. ``attend_ordonnance`` (décision
    D90) : le porteur est en attente parce qu'on demande à son médecin la mention « à
    domicile » ; le déplacement est porté par lui et sera facturé avec lui au retour de
    l'ordonnance.
    """

    identifiant: Hashable | None
    mention_a_demander: bool
    manuel: bool = False
    choix_refuse: bool = False
    choix_multiple: bool = False
    tous_en_attente: bool = False
    attend_ordonnance: bool = False


def choisir_acte_porteur(
    actes: Iterable[ActeDeVisite], *, dotation_globale: bool = False
) -> ChoixPorteur:
    """Choisit l'unique acte porteur du déplacement d'une visite (date + lieu).

    §7 Déplacement, règles 1 et 2, et §7 contrôle des ordonnances, règle 4 : un seul
    déplacement par visite ; seuls les actes réalisés peuvent le porter.

    ``dotation_globale`` : le lieu facture l'établissement (circuits A et B).

    Décision D90 (mention « à domicile » absente de toutes les ordonnances réalisées de
    la visite) :
    - lieu en dotation globale : la mention n'est jamais demandée
      (``mention_a_demander`` faux) ; le choix ordinaire s'applique ;
    - ailleurs (établissement hors dotation globale, domicile) : la mention est demandée
      au médecin d'UN SEUL patient, celui de l'acte coché (D11), sinon du premier saisi.
      Cet acte attend son ordonnance ET porte le déplacement, même en attente : les
      autres actes sont facturés tout de suite, sans déplacement. Si l'ordonnance revient
      avec la mention, il reste porteur (mention préférée) ; s'il bascule vers une
      facture totale au payeur, le déplacement le suit. Remplace D10 dans ce cas précis.

    Dans tous les autres cas, décisions D10 et D11 : l'acte coché « Facturer les IK/IF
    sur ce patient » l'emporte s'il n'est pas en attente ; sinon, parmi les actes
    réalisés qui ne sont pas en attente (circuit E), de préférence un acte dont
    l'ordonnance porte « à domicile », sinon le premier saisi.
    """
    if not isinstance(dotation_globale, bool):
        raise TypeError("dotation_globale doit être un booléen")
    realises = sorted((a for a in actes if a.realise), key=lambda a: a.ordre)
    if not realises:
        return ChoixPorteur(identifiant=None, mention_a_demander=False)
    aucune_mention = not any(a.mention_a_domicile for a in realises)
    mention_a_demander = aucune_mention and not dotation_globale

    coches = [a for a in realises if a.choisi]
    choix_multiple = len(coches) > 1
    choix_refuse = False
    if coches:
        coche = coches[0]
        # D11 garde la priorité ; D90 : l'acte coché dont on demande la mention porte le
        # déplacement même s'il attend son ordonnance.
        if not coche.en_attente or mention_a_demander:
            return ChoixPorteur(
                identifiant=coche.identifiant,
                mention_a_demander=mention_a_demander,
                manuel=True,
                choix_multiple=choix_multiple,
                attend_ordonnance=coche.en_attente,
            )
        choix_refuse = True

    if mention_a_demander:
        # D90 : la mention est demandée pour le premier acte saisi, qui porte le
        # déplacement et le facturera au retour de son ordonnance.
        porteur = realises[0]
        return ChoixPorteur(
            identifiant=porteur.identifiant,
            mention_a_demander=True,
            choix_multiple=choix_multiple,
            attend_ordonnance=porteur.en_attente,
        )

    eligibles = [a for a in realises if not a.en_attente]
    if not eligibles:
        return ChoixPorteur(
            identifiant=None,
            mention_a_demander=mention_a_demander,
            choix_refuse=choix_refuse,
            choix_multiple=choix_multiple,
            tous_en_attente=True,
        )
    avec_mention = [a for a in eligibles if a.mention_a_domicile]
    porteur = avec_mention[0] if avec_mention else eligibles[0]
    return ChoixPorteur(
        identifiant=porteur.identifiant,
        mention_a_demander=mention_a_demander,
        choix_refuse=choix_refuse,
        choix_multiple=choix_multiple,
    )


@dataclass(frozen=True)
class Deplacement:
    """Déplacement facturé d'une visite : une indemnité forfaitaire et une IK."""

    type_if: TypeIF
    indemnite_forfaitaire: Decimal
    indemnite_kilometrique: Decimal

    @property
    def total(self) -> Decimal:
        return self.indemnite_forfaitaire + self.indemnite_kilometrique


def calculer_deplacement(
    km_aller_retour: Decimal | int, type_if: TypeIF, grille: GrilleTarifaire
) -> Deplacement:
    """Déplacement d'une visite : IF du type donné + IK du lieu (§7 Déplacement)."""
    return Deplacement(
        type_if=TypeIF(type_if),
        indemnite_forfaitaire=montant_indemnite_forfaitaire(type_if, grille),
        indemnite_kilometrique=indemnite_kilometrique(km_aller_retour, grille),
    )
