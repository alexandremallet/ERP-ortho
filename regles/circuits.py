"""Circuit de facturation d'un acte et répartition des montants (brief §6.5, §7 circuits).

Le circuit se déduit de quatre faits : mode de facturation du lieu, présence de la
carte Vitale ou de l'attestation, état de la base de prise en charge, concordance ALD
entre l'ordonnance et la fiche patient.
"""

from dataclasses import dataclass, fields
from decimal import Decimal
from enum import Enum

from regles.argent import ZERO, arrondir, exiger_decimal
from regles.tarifs import GrilleTarifaire, PartsActe


class Circuit(Enum):
    """Les six circuits du tableau du §7."""

    A = "A"  # Établissement, par patient
    B = "B"  # Établissement, mensuel
    C = "C"  # Assurance Maladie, ALD
    D = "D"  # Assurance Maladie, hors ALD
    E = "E"  # En attente
    F = "F"  # Payeur, montant total


class ModeFacturationLieu(Enum):
    """Mode de facturation du lieu (§6.1)."""

    ASSURANCE_MALADIE = "assurance_maladie"
    ETABLISSEMENT_PAR_PATIENT = "etablissement_par_patient"
    ETABLISSEMENT_MENSUEL = "etablissement_mensuel"


def est_dotation_globale(mode: ModeFacturationLieu) -> bool:
    """Le lieu facture l'établissement (circuits A et B) : dotation globale (§4, §7)."""
    return ModeFacturationLieu(mode) is not ModeFacturationLieu.ASSURANCE_MALADIE


def ald_et_prescripteur_exiges(mode: ModeFacturationLieu) -> bool:
    """Décision D102 (22/11/2026) : la zone ALD de l'ordonnance et le prescripteur ne
    comptent que pour l'Assurance Maladie. Dans un établissement en facture par patient ou
    mensuelle (dotation globale, circuits A et B), l'établissement paie lui-même : ils
    deviennent facultatifs, ne bloquent rien et ne sont plus signalés comme manquants.
    Écart voulu avec le brief §6.4 et §7."""
    return not est_dotation_globale(mode)


class EtatBase(Enum):
    """État de la base de prise en charge de l'acte (§6.3, §6.4)."""

    ORDONNANCE_CONFORME = "ordonnance_conforme"
    ACCES_DIRECT = "acces_direct"
    ORDONNANCE_ABSENTE = "ordonnance_absente"
    ORDONNANCE_NON_CONFORME = "ordonnance_non_conforme"


class ZoneALD(Enum):
    """Zone de l'ordonnance où figure l'acte (§7 contrôle des ordonnances, règle 3)."""

    ALD = "ald"
    HORS_ALD = "hors_ald"


class ALDPatient(Enum):
    """ALD portée par la fiche patient (§6.1)."""

    OUI = "oui"
    NON = "non"
    INCONNUE = "inconnue"


class FaitsIncoherents(ValueError):
    """Les faits fournis se contredisent (ex. ordonnance conforme sans zone ALD)."""


# Motifs stables : ils alimenteront les tâches (§6.11). Ne pas reformuler sans migrer.
MOTIF_DOTATION_GLOBALE = "Lieu en dotation globale : facture à l'établissement"
MOTIF_SANS_VITALE_NI_ATTESTATION = "Ni carte Vitale ni attestation de droits"
MOTIF_ORDONNANCE_ABSENTE = "Ordonnance absente"
MOTIF_ORDONNANCE_NON_CONFORME = "Ordonnance non conforme"
MOTIF_ALD_A_PRECISER = "ALD à préciser"
MOTIF_BASCULE_PAYEUR = "Facturation totale au payeur décidée après le délai"


def concordance_ald(zone_ordonnance: ZoneALD, ald_patient: ALDPatient) -> bool:
    """Tableau de concordance du §7 : seuls ALD/oui et hors ALD/non concordent."""
    return (ZoneALD(zone_ordonnance), ALDPatient(ald_patient)) in {
        (ZoneALD.ALD, ALDPatient.OUI),
        (ZoneALD.HORS_ALD, ALDPatient.NON),
    }


def zone_ald_exigee(mode: ModeFacturationLieu, etat_base: EtatBase) -> bool:
    """La zone ALD de l'ordonnance doit-elle être renseignée ? Oui pour une ordonnance
    conforme (sinon le circuit C ou D ne peut pas se décider), sauf en dotation globale
    (décision D102 : l'ALD n'y change rien à la facture)."""
    return (EtatBase(etat_base) is EtatBase.ORDONNANCE_CONFORME
            and ald_et_prescripteur_exiges(mode))


@dataclass(frozen=True)
class FaitsActe:
    """Faits d'un acte qui décident de son circuit (§7).

    ``zone_ald_ordonnance`` : None s'il n'y a pas d'ordonnance.
    ``ald_en_rapport_declare`` : en accès direct seulement, déclaration de l'orthophoniste.
    ``bascule_payeur_decidee`` : l'utilisatrice a validé la facture totale après le délai ;
    l'application le propose, elle ne bascule jamais seule (§6.3 Suivi).
    """

    mode_facturation_lieu: ModeFacturationLieu
    vitale_ou_attestation: bool
    etat_base: EtatBase
    zone_ald_ordonnance: ZoneALD | None
    ald_patient: ALDPatient
    ald_en_rapport_declare: bool | None = None
    bascule_payeur_decidee: bool = False


@dataclass(frozen=True)
class ResultatCircuit:
    """Circuit retenu. ``ald_en_rapport`` : vrai en C, faux en D, None ailleurs."""

    circuit: Circuit
    ald_en_rapport: bool | None
    motifs: tuple[str, ...]


def _en_attente(faits: FaitsActe, motifs: tuple[str, ...]) -> ResultatCircuit:
    """Circuit E, ou F si l'utilisatrice a décidé la bascule (§7 : E bascule vers F)."""
    if faits.bascule_payeur_decidee:
        return ResultatCircuit(Circuit.F, None, motifs + (MOTIF_BASCULE_PAYEUR,))
    return ResultatCircuit(Circuit.E, None, motifs)


def determiner_circuit(faits: FaitsActe) -> ResultatCircuit:
    """Déduit le circuit de facturation d'un acte (tableau des circuits du §7).

    Ordre d'évaluation : dotation globale (A, B), absence de Vitale et d'attestation (F),
    ordonnance absente ou non conforme (E), ordonnance conforme (C, D ou E selon la
    concordance ALD), accès direct.
    """
    mode = ModeFacturationLieu(faits.mode_facturation_lieu)
    etat = EtatBase(faits.etat_base)
    ald_patient = ALDPatient(faits.ald_patient)

    # 1. Dotation globale : l'établissement paie, quoi que disent les autres faits. Une
    # ordonnance conforme sans zone ALD, une ALD patient inconnue ne bloquent rien (D102).
    if mode is ModeFacturationLieu.ETABLISSEMENT_PAR_PATIENT:
        return ResultatCircuit(Circuit.A, None, (MOTIF_DOTATION_GLOBALE,))
    if mode is ModeFacturationLieu.ETABLISSEMENT_MENSUEL:
        return ResultatCircuit(Circuit.B, None, (MOTIF_DOTATION_GLOBALE,))

    # 2. Ni Vitale ni attestation : montant total au payeur, ALD ou non.
    if not faits.vitale_ou_attestation:
        return ResultatCircuit(Circuit.F, None, (MOTIF_SANS_VITALE_NI_ATTESTATION,))

    # 3. Ordonnance absente ou non conforme : en attente du médecin.
    if etat is EtatBase.ORDONNANCE_ABSENTE:
        return _en_attente(faits, (MOTIF_ORDONNANCE_ABSENTE,))
    if etat is EtatBase.ORDONNANCE_NON_CONFORME:
        motifs: tuple[str, ...] = (MOTIF_ORDONNANCE_NON_CONFORME,)
        # §6.3 : toutes les non-conformités sont listées ensemble, la question ALD comprise.
        if faits.zone_ald_ordonnance is not None and not concordance_ald(
            faits.zone_ald_ordonnance, ald_patient
        ):
            motifs += (MOTIF_ALD_A_PRECISER,)
        return _en_attente(faits, motifs)

    # 4. Ordonnance conforme : la concordance ALD décide entre C, D et E.
    if etat is EtatBase.ORDONNANCE_CONFORME:
        if faits.zone_ald_ordonnance is None:
            # Possible depuis D102 si le lieu quitte la dotation globale : message lisible.
            raise FaitsIncoherents(
                "Ordonnance conforme sans zone ALD : indiquez sur l'acte si le soin figure "
                "en partie ALD ou hors ALD de l'ordonnance.")
        zone = ZoneALD(faits.zone_ald_ordonnance)
        if concordance_ald(zone, ald_patient):
            if zone is ZoneALD.ALD:
                return ResultatCircuit(Circuit.C, True, ())
            return ResultatCircuit(Circuit.D, False, ())
        return _en_attente(faits, (MOTIF_ALD_A_PRECISER,))

    # 5. Accès direct.
    # DÉCISION PROVISOIRE : le brief ne détaille pas l'ALD en accès direct (§6.3, §14).
    # Fiche OUI + soin déclaré en rapport → C ; fiche NON, ou OUI sans rapport → D ;
    # fiche INCONNUE, ou OUI sans déclaration → E « ALD à préciser » (F si bascule décidée).
    if ald_patient is ALDPatient.NON:
        return ResultatCircuit(Circuit.D, False, ())
    if ald_patient is ALDPatient.OUI and faits.ald_en_rapport_declare is True:
        return ResultatCircuit(Circuit.C, True, ())
    if ald_patient is ALDPatient.OUI and faits.ald_en_rapport_declare is False:
        return ResultatCircuit(Circuit.D, False, ())
    return _en_attente(faits, (MOTIF_ALD_A_PRECISER,))


@dataclass(frozen=True)
class Repartition:
    """Ce que doivent la CPAM, le payeur et l'établissement pour un acte."""

    part_cpam: Decimal = ZERO
    part_payeur: Decimal = ZERO
    part_etablissement: Decimal = ZERO

    def __post_init__(self) -> None:
        for champ in fields(self):
            exiger_decimal(getattr(self, champ.name), champ.name)

    @property
    def total(self) -> Decimal:
        return self.part_cpam + self.part_payeur + self.part_etablissement


def repartir(
    circuit: Circuit,
    parts: PartsActe,
    deplacement_total: Decimal,
    grille: GrilleTarifaire,
) -> Repartition:
    """Répartit tarif et déplacement selon le circuit (§6.5, tableau des circuits du §7).

    ``parts`` est calculé hors ALD. En D, la part obligatoire du déplacement suit
    ``grille.taux_part_obligatoire_indemnites`` (§7 Tarifs, règle 4) ; le payeur prend
    le reste, par soustraction, pour que la somme tombe juste. En E, rien n'est dû
    tant que le circuit n'est pas tranché.
    """
    circuit = Circuit(circuit)
    deplacement = exiger_decimal(deplacement_total, "deplacement_total")
    if deplacement < 0:
        raise ValueError("deplacement_total ne peut pas être négatif")
    total = parts.tarif + deplacement

    if circuit in (Circuit.A, Circuit.B):
        return Repartition(part_etablissement=total)
    if circuit is Circuit.C:
        return Repartition(part_cpam=total)
    if circuit is Circuit.D:
        deplacement_cpam = arrondir(deplacement * grille.taux_part_obligatoire_indemnites)
        return Repartition(
            part_cpam=parts.part_obligatoire + deplacement_cpam,
            part_payeur=parts.ticket_moderateur + (deplacement - deplacement_cpam),
        )
    if circuit is Circuit.F:
        return Repartition(part_payeur=total)
    return Repartition()
