"""Contrôle d'une ordonnance (brief §6.3 « Contrôle dès réception », §7 « Contrôle des
ordonnances », règles 1 à 4, et tableau de concordance ALD).

Toutes les non-conformités trouvées sont rendues ensemble. La discordance ALD n'est pas
un défaut de l'ordonnance : c'est une question posée au médecin. Les trois questions
ouvertes du §14 (ordonnance du jour même, régularisation a posteriori, ALD inconnue)
arrivent dans des ``ParametresControle`` passés en argument.
"""

from dataclasses import dataclass
from datetime import date
from enum import Enum

from regles.circuits import ALDPatient, EtatBase, ZoneALD, concordance_ald


class NonConformite(Enum):
    """Défauts d'une ordonnance, dans l'ordre où ils sont listés (§6.3, §7 règles 1 à 4)."""

    SIGNATURE_ABSENTE = "signature_absente"
    DATE_ABSENTE = "date_absente"
    DATE_POSTERIEURE_A_L_ACTE = "date_posterieure_a_l_acte"
    DATE_DU_JOUR_DE_L_ACTE = "date_du_jour_de_l_acte"
    PRESCRIPTEUR_NON_IDENTIFIE = "prescripteur_non_identifie"
    PATIENT_NON_IDENTIFIE = "patient_non_identifie"
    LIBELLE_ABSENT_OU_INEXACT = "libelle_absent_ou_inexact"
    MENTION_A_DOMICILE_ABSENTE = "mention_a_domicile_absente"


# Libellés stables : ils sont repris dans le courrier et les tâches (§6.11).
# Ne pas reformuler sans vérifier les courriers et tâches déjà produits.
_LIBELLES = {
    NonConformite.SIGNATURE_ABSENTE: "signature du prescripteur absente",
    NonConformite.DATE_ABSENTE: "date de l'ordonnance absente",
    NonConformite.DATE_POSTERIEURE_A_L_ACTE: "ordonnance datée après l'acte",
    NonConformite.DATE_DU_JOUR_DE_L_ACTE: "ordonnance datée du jour de l'acte",
    NonConformite.PRESCRIPTEUR_NON_IDENTIFIE: "prescripteur non identifié",
    NonConformite.PATIENT_NON_IDENTIFIE: "patient non identifié",
    NonConformite.LIBELLE_ABSENT_OU_INEXACT: "libellé de la prescription absent ou inexact",
    NonConformite.MENTION_A_DOMICILE_ABSENTE: "mention « à domicile » absente",
}


def libelle(non_conformite: NonConformite) -> str:
    """Libellé français stable d'une non-conformité."""
    return _LIBELLES[NonConformite(non_conformite)]


def _exiger_booleen(valeur: bool, nom: str) -> bool:
    if not isinstance(valeur, bool):
        raise TypeError(f"{nom} doit être un booléen")
    return valeur


def _exiger_date_ou_rien(valeur: date | None, nom: str) -> date | None:
    if valeur is not None and not isinstance(valeur, date):
        raise TypeError(f"{nom} doit être une date ou None")
    return valeur


@dataclass(frozen=True)
class ParametresControle:
    """Réponses aux questions ouvertes du §14 sur l'ordonnance, sous forme de paramètres.

    ``ordonnance_du_jour_acceptee`` : une ordonnance datée du jour même de l'acte le couvre.
    ``regularisation_posterieure_acceptee`` : la CPAM accepte une ordonnance datée après
    l'acte (régularisation a posteriori, §6.3 « Point de vigilance sur la date »).
    ``ald_inconnue_suit_ordonnance`` : fiche patient ALD inconnue → on reprend ce que dit
    l'ordonnance au lieu de poser la question au médecin.
    """

    ordonnance_du_jour_acceptee: bool
    regularisation_posterieure_acceptee: bool
    ald_inconnue_suit_ordonnance: bool

    def __post_init__(self) -> None:
        for nom in (
            "ordonnance_du_jour_acceptee",
            "regularisation_posterieure_acceptee",
            "ald_inconnue_suit_ordonnance",
        ):
            _exiger_booleen(getattr(self, nom), nom)


@dataclass(frozen=True)
class FaitsOrdonnance:
    """Ce que l'orthophoniste a relevé sur l'ordonnance (§6.3 Contrôle, §8 Ordonnance).

    ``date_acte`` : None si l'acte n'est pas encore réalisé (ordonnance reçue avant la
    visite, contrôlée aussitôt) ; la date relative n'est alors pas contrôlée.
    ``mention_a_domicile_exigee`` : vrai seulement pour l'acte qui porte le déplacement
    quand aucun acte de la visite n'a la mention (§7 règle 4), et jamais dans un lieu en
    dotation globale (décision D90) ; à domicile, pour chaque acte de la visite dont
    l'ordonnance ne porte pas la mention, même si une autre l'a (décisions D115 et D126,
    ``ChoixPorteur.mention_demandee_pour``) ; calculé par l'appelant avec
    ``regles.deplacement.choisir_acte_porteur``.
    ``ald_exigee`` (décision D102) : faux quand l'établissement paie lui-même (facture par
    patient ou mensuelle) ; l'appelant le calcule avec
    ``regles.circuits.ald_et_prescripteur_exiges``. La zone ALD peut alors rester vide
    (None) et aucune question ALD n'est posée au médecin : elle ne change rien à la
    facture.
    """

    signature_presente: bool
    date_ordonnance: date | None
    date_acte: date | None
    prescripteur_identifie: bool
    patient_identifie: bool
    libelle_conforme: bool
    zone_ald: ZoneALD | None
    ald_patient: ALDPatient
    mention_a_domicile: bool
    mention_a_domicile_exigee: bool
    ald_exigee: bool = True

    def __post_init__(self) -> None:
        for nom in (
            "signature_presente",
            "prescripteur_identifie",
            "patient_identifie",
            "libelle_conforme",
            "mention_a_domicile",
            "mention_a_domicile_exigee",
            "ald_exigee",
        ):
            _exiger_booleen(getattr(self, nom), nom)
        _exiger_date_ou_rien(self.date_ordonnance, "date_ordonnance")
        _exiger_date_ou_rien(self.date_acte, "date_acte")
        if self.zone_ald is None:
            if self.ald_exigee:
                raise TypeError("zone_ald doit être une ZoneALD")
        elif not isinstance(self.zone_ald, ZoneALD):
            raise TypeError("zone_ald doit être une ZoneALD ou None")
        if not isinstance(self.ald_patient, ALDPatient):
            raise TypeError("ald_patient doit être un ALDPatient")


@dataclass(frozen=True)
class ResultatControle:
    """Verdict du contrôle.

    ``non_conformites`` : toutes celles trouvées, dans l'ordre de l'Enum.
    ``question_ald`` : la concordance ALD est à demander au médecin ; elle ne rend pas
    l'ordonnance non conforme (l'acte reste en E « ALD à préciser » via ``regles.circuits``).
    ``ald_patient_deduite`` : ALD reprise de l'ordonnance, seulement si la fiche dit
    INCONNUE et que ``ald_inconnue_suit_ordonnance`` est vrai ; l'appelant la passe alors
    à ``regles.circuits`` à la place de la valeur de la fiche.
    """

    non_conformites: tuple[NonConformite, ...]
    question_ald: bool
    conforme: bool
    etat_base: EtatBase
    ald_patient_deduite: ALDPatient | None


def controler(faits: FaitsOrdonnance, parametres: ParametresControle) -> ResultatControle:
    """Contrôle une ordonnance (§7 « Contrôle des ordonnances », règles 1 à 4)."""
    if not isinstance(faits, FaitsOrdonnance):
        raise TypeError("faits doit être un FaitsOrdonnance")
    if not isinstance(parametres, ParametresControle):
        raise TypeError("parametres doit être un ParametresControle")

    trouvees: set[NonConformite] = set()

    # Règle 1 : signature obligatoire.
    if not faits.signature_presente:
        trouvees.add(NonConformite.SIGNATURE_ABSENTE)

    # Règle 2 : date de l'ordonnance, antérieure à l'acte.
    if faits.date_ordonnance is None:
        trouvees.add(NonConformite.DATE_ABSENTE)
    elif faits.date_acte is not None:
        if faits.date_ordonnance > faits.date_acte:
            if not parametres.regularisation_posterieure_acceptee:
                trouvees.add(NonConformite.DATE_POSTERIEURE_A_L_ACTE)
        elif faits.date_ordonnance == faits.date_acte:
            if not parametres.ordonnance_du_jour_acceptee:
                trouvees.add(NonConformite.DATE_DU_JOUR_DE_L_ACTE)

    # §6.3 : identification du prescripteur et du patient, libellé de la prescription.
    if not faits.prescripteur_identifie:
        trouvees.add(NonConformite.PRESCRIPTEUR_NON_IDENTIFIE)
    if not faits.patient_identifie:
        trouvees.add(NonConformite.PATIENT_NON_IDENTIFIE)
    if not faits.libelle_conforme:
        trouvees.add(NonConformite.LIBELLE_ABSENT_OU_INEXACT)

    # Règle 4 : « à domicile », seulement pour l'acte qui porte le déplacement (jamais en
    # dotation globale, décision D90 : l'appelant ne l'exige pas).
    if faits.mention_a_domicile_exigee and not faits.mention_a_domicile:
        trouvees.add(NonConformite.MENTION_A_DOMICILE_ABSENTE)

    # Règle 3 : concordance ALD → question au médecin, pas une non-conformité. Décision
    # D102 : jamais quand l'établissement paie lui-même (l'ALD n'y change rien).
    ald_deduite: ALDPatient | None = None
    if not faits.ald_exigee or faits.zone_ald is None:
        question_ald = False
    elif faits.ald_patient is ALDPatient.INCONNUE and parametres.ald_inconnue_suit_ordonnance:
        ald_deduite = ALDPatient.OUI if faits.zone_ald is ZoneALD.ALD else ALDPatient.NON
        question_ald = False
    else:
        question_ald = not concordance_ald(faits.zone_ald, faits.ald_patient)

    non_conformites = tuple(nc for nc in NonConformite if nc in trouvees)
    conforme = not non_conformites
    return ResultatControle(
        non_conformites=non_conformites,
        question_ald=question_ald,
        conforme=conforme,
        etat_base=EtatBase.ORDONNANCE_CONFORME if conforme else EtatBase.ORDONNANCE_NON_CONFORME,
        ald_patient_deduite=ald_deduite,
    )
