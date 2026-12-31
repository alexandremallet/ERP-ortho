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
    l'ordonnance. ``autres_mentions_a_demander`` (décisions D115 et D126) : visite au
    domicile, la mention est demandée AUSSI pour ces actes-là, chacun dont l'ordonnance
    ne la porte pas (ils ne portent pas le déplacement) ; vide partout ailleurs.
    ``porteur_a_la_mention`` (D126) : à domicile, le porteur a déjà la mention, on ne la
    lui demande pas ; les autres actes sans la mention la demandent quand même.
    """

    identifiant: Hashable | None
    mention_a_demander: bool
    manuel: bool = False
    choix_refuse: bool = False
    choix_multiple: bool = False
    tous_en_attente: bool = False
    attend_ordonnance: bool = False
    autres_mentions_a_demander: tuple[Hashable, ...] = ()
    porteur_a_la_mention: bool = False

    @property
    def mention_demandee_pour(self) -> tuple[Hashable, ...]:
        """Tous les actes pour lesquels la mention « à domicile » est demandée : le porteur
        s'il ne l'a pas (D90), plus, à domicile, chaque autre acte dont l'ordonnance ne la
        porte pas (D115, D126)."""
        if not self.mention_a_demander:
            return ()
        porteur = ()
        if self.identifiant is not None and not self.porteur_a_la_mention:
            porteur = (self.identifiant,)
        return (*porteur, *self.autres_mentions_a_demander)


def mentions_exigees_a_domicile(actes: Iterable[ActeDeVisite]) -> tuple[Hashable, ...]:
    """Décision D126 (22/11/2026, question 46, point 6) : visite dans un lieu de type
    domicile, hors dotation globale. La mention « à domicile » est exigée sur l'ordonnance
    de CHAQUE acte réalisé, tant que cette ordonnance-là ne la porte pas, même si une
    autre ordonnance de la visite la porte déjà. Rend ces actes, dans l'ordre de saisie.
    """
    realises = sorted((a for a in actes if a.realise), key=lambda a: a.ordre)
    return tuple(a.identifiant for a in realises if not a.mention_a_domicile)


def choisir_acte_porteur(
    actes: Iterable[ActeDeVisite], *, dotation_globale: bool = False, domicile: bool = False
) -> ChoixPorteur:
    """Choisit l'unique acte porteur du déplacement d'une visite (date + lieu).

    §7 Déplacement, règles 1 et 2, et §7 contrôle des ordonnances, règle 4 : un seul
    déplacement par visite ; seuls les actes réalisés peuvent le porter.

    ``dotation_globale`` : le lieu facture l'établissement (circuits A et B).
    ``domicile`` : le lieu est un domicile (pas un établissement).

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

    Décision D115 (22/11/2026, question 33, réponse « b ») : visite à DOMICILE (hors
    dotation globale) avec plusieurs patients, un couple par exemple, sans mention sur
    aucune ordonnance : la mention est demandée pour CHACUN des patients
    (``autres_mentions_a_demander``), pas pour un seul. Le déplacement reste facturé une
    seule fois : le porteur est choisi comme ci-dessus (D90, D11). En établissement hors
    dotation globale, rien ne change (un seul patient, D90).

    Décision D126 (22/11/2026, question 46, point 6, « il faut que les 2 ordo aient la
    mention ») : à DOMICILE (hors dotation globale), la mention reste demandée pour chaque
    acte dont l'ordonnance ne la porte pas, MÊME si une autre ordonnance de la visite la
    porte déjà (``mentions_exigees_a_domicile``). Ces actes attendent (circuit E) ; le
    porteur est alors choisi comme d'habitude (D10, D11) : un acte qui n'est pas en
    attente, de préférence avec la mention. L'exception D90 (porteur en attente) ne vaut
    que si AUCUNE ordonnance réalisée de la visite n'a la mention.

    Dans tous les autres cas, décisions D10 et D11 : l'acte coché « Facturer les IK/IF
    sur ce patient » l'emporte s'il n'est pas en attente ; sinon, parmi les actes
    réalisés qui ne sont pas en attente (circuit E), de préférence un acte dont
    l'ordonnance porte « à domicile », sinon le premier saisi.
    """
    for nom, valeur in (("dotation_globale", dotation_globale), ("domicile", domicile)):
        if not isinstance(valeur, bool):
            raise TypeError(f"{nom} doit être un booléen")
    realises = sorted((a for a in actes if a.realise), key=lambda a: a.ordre)
    if not realises:
        return ChoixPorteur(identifiant=None, mention_a_demander=False)
    aucune_mention = not any(a.mention_a_domicile for a in realises)
    # D90 : aucune mention dans la visite, hors dotation globale ; le porteur peut attendre.
    porteur_peut_attendre = aucune_mention and not dotation_globale
    # D115, D126 : à domicile, chaque acte dont l'ordonnance n'a pas la mention.
    exigees = (mentions_exigees_a_domicile(realises)
               if domicile and not dotation_globale else ())
    mention_a_demander = porteur_peut_attendre or bool(exigees)

    def choix(porteur: ActeDeVisite | None, **options) -> ChoixPorteur:
        identifiant = porteur.identifiant if porteur is not None else None
        return ChoixPorteur(
            identifiant=identifiant,
            mention_a_demander=mention_a_demander,
            choix_multiple=choix_multiple,
            autres_mentions_a_demander=tuple(i for i in exigees if i != identifiant),
            porteur_a_la_mention=bool(mention_a_demander and porteur is not None
                                      and porteur.mention_a_domicile),
            **options,
        )

    coches = [a for a in realises if a.choisi]
    choix_multiple = len(coches) > 1
    choix_refuse = False
    if coches:
        coche = coches[0]
        # D11 garde la priorité ; D90 : l'acte coché dont on demande la mention porte le
        # déplacement même s'il attend son ordonnance.
        if not coche.en_attente or porteur_peut_attendre:
            return choix(coche, manuel=True, attend_ordonnance=coche.en_attente)
        choix_refuse = True

    if porteur_peut_attendre:
        # D90 : la mention est demandée pour le premier acte saisi, qui porte le
        # déplacement et le facturera au retour de son ordonnance (D115 : à domicile,
        # elle l'est aussi pour les autres patients, qui ne portent pas le déplacement).
        porteur = realises[0]
        return choix(porteur, attend_ordonnance=porteur.en_attente)

    eligibles = [a for a in realises if not a.en_attente]
    if not eligibles:
        return choix(None, choix_refuse=choix_refuse, tous_en_attente=True)
    avec_mention = [a for a in eligibles if a.mention_a_domicile]
    porteur = avec_mention[0] if avec_mention else eligibles[0]
    return choix(porteur, choix_refuse=choix_refuse)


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
