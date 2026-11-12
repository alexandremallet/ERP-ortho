"""Relances des factures (brief §6.7, §7 « Calendrier de relance », « Règles de relance »,
« Référence de paiement »).

Étapes, jours, canaux, délais et seuils arrivent dans un ``CalendrierRelance`` passé en
argument : aucune constante métier ici. La date du jour est toujours un argument.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum

from regles.argent import ZERO, exiger_decimal


class Canal(Enum):
    """Canaux d'une étape de relance (§6.7 Canaux, §7 Calendrier)."""

    EMAIL = "email"
    SMS = "sms"
    COURRIER_SIMPLE = "courrier_simple"
    RECOMMANDE_AR = "recommande_ar"
    TACHE_APPEL = "tache_appel"
    TACHE_DECISION = "tache_decision"


class CodeEtape(Enum):
    """Étapes du calendrier de relance qui suivent l'envoi de la facture (§7)."""

    RELANCE_1 = "relance_1"
    RELANCE_2 = "relance_2"
    RELANCE_3 = "relance_3"
    MISE_EN_DEMEURE = "mise_en_demeure"
    FIN_AMIABLE = "fin_amiable"


class CalendrierInvalide(ValueError):
    """Calendrier de relance incohérent : jours non croissants, code en double…"""


class HistoriqueIncoherent(ValueError):
    """Étapes déjà faites incompatibles avec le calendrier (saut, désordre, dates)."""


def _exiger_entier(valeur: int, nom: str, *, minimum: int = 0) -> int:
    if isinstance(valeur, bool) or not isinstance(valeur, int):
        raise TypeError(f"{nom} doit être un entier")
    if valeur < minimum:
        raise ValueError(f"{nom} doit être supérieur ou égal à {minimum}")
    return valeur


def _exiger_date(valeur: date, nom: str) -> date:
    if not isinstance(valeur, date):
        raise TypeError(f"{nom} doit être une date")
    return valeur


@dataclass(frozen=True)
class EtapeCalendrier:
    """Une étape : ``jour`` = nombre de jours après l'envoi de la facture."""

    code: CodeEtape
    jour: int
    canaux: tuple[Canal, ...]
    ton: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.code, CodeEtape):
            raise TypeError("code doit être un CodeEtape")
        _exiger_entier(self.jour, "jour")
        if not isinstance(self.canaux, tuple) or not self.canaux:
            raise TypeError("canaux doit être un tuple non vide de Canal")
        for canal in self.canaux:
            if not isinstance(canal, Canal):
                raise TypeError("canaux doit être un tuple non vide de Canal")
        if not isinstance(self.ton, str):
            raise TypeError("ton doit être un texte")


@dataclass(frozen=True)
class CalendrierRelance:
    """Calendrier de relance paramétré (§7 Calendrier, Règles de relance).

    ``seuil_mise_en_demeure`` : sous ce solde, la procédure s'arrête à la relance qui
    précède la mise en demeure et propose l'abandon de créance (règle 5).
    ``ecart_minimal_jours`` : écart minimal entre deux étapes, au moins un jour, pour
    qu'une revue en retard n'envoie jamais deux étapes le même jour.
    """

    echeance_jours: int
    etapes: tuple[EtapeCalendrier, ...]
    delai_mise_en_demeure_jours: int
    seuil_mise_en_demeure: Decimal
    ecart_minimal_jours: int

    def __post_init__(self) -> None:
        _exiger_entier(self.echeance_jours, "echeance_jours")
        _exiger_entier(self.delai_mise_en_demeure_jours, "delai_mise_en_demeure_jours")
        _exiger_entier(self.ecart_minimal_jours, "ecart_minimal_jours", minimum=1)
        if exiger_decimal(self.seuil_mise_en_demeure, "seuil_mise_en_demeure") < 0:
            raise ValueError("seuil_mise_en_demeure ne peut pas être négatif")
        if not isinstance(self.etapes, tuple) or not self.etapes:
            raise CalendrierInvalide("etapes doit être un tuple non vide d'EtapeCalendrier")
        for etape in self.etapes:
            if not isinstance(etape, EtapeCalendrier):
                raise CalendrierInvalide("etapes doit être un tuple d'EtapeCalendrier")
        codes = [e.code for e in self.etapes]
        if len(set(codes)) != len(codes):
            raise CalendrierInvalide("un code d'étape figure deux fois dans le calendrier")
        jours = [e.jour for e in self.etapes]
        if any(suivant <= precedent for precedent, suivant in zip(jours, jours[1:])):
            raise CalendrierInvalide("les jours des étapes doivent être strictement croissants")


@dataclass(frozen=True)
class FaitsFacture:
    """État d'une facture vu par la règle de relance.

    ``solde`` : reste dû après les paiements rapprochés. ``etapes_faites`` : étapes déjà
    envoyées, dans l'ordre, avec leur date d'envoi.
    """

    date_envoi: date | None
    montant: Decimal
    solde: Decimal
    etapes_faites: tuple[tuple[CodeEtape, date], ...]
    contestee: bool
    patient_decede: bool
    basculee_assurance_maladie: bool
    abandonnee: bool = False

    def __post_init__(self) -> None:
        if self.date_envoi is not None:
            _exiger_date(self.date_envoi, "date_envoi")
        if exiger_decimal(self.montant, "montant") < 0:
            raise ValueError("montant ne peut pas être négatif")
        if exiger_decimal(self.solde, "solde") > self.montant:
            raise ValueError("le solde ne peut pas dépasser le montant de la facture")
        if not isinstance(self.etapes_faites, tuple):
            raise TypeError("etapes_faites doit être un tuple de (CodeEtape, date)")
        for element in self.etapes_faites:
            if (
                not isinstance(element, tuple)
                or len(element) != 2
                or not isinstance(element[0], CodeEtape)
                or not isinstance(element[1], date)
            ):
                raise TypeError("etapes_faites doit être un tuple de (CodeEtape, date)")
        for nom in ("contestee", "patient_decede", "basculee_assurance_maladie", "abandonnee"):
            if not isinstance(getattr(self, nom), bool):
                raise TypeError(f"{nom} doit être un booléen")


class Decision(Enum):
    """Ce que la règle propose pour une facture à une date donnée."""

    RIEN = "rien"
    ETAPE_DUE = "etape_due"
    ARRETEE_PAYEE = "arretee_payee"
    ARRETEE_BASCULE = "arretee_bascule"
    ARRETEE_ABANDON = "arretee_abandon"
    SUSPENDUE_CONTESTATION = "suspendue_contestation"
    SUSPENDUE_DECES = "suspendue_deces"
    PROPOSER_ABANDON = "proposer_abandon"
    NON_ENVOYEE = "non_envoyee"


@dataclass(frozen=True)
class ResultatRelance:
    """Décision, étape concernée, date à laquelle elle est (ou sera) due, solde à relancer."""

    decision: Decision
    etape: EtapeCalendrier | None
    date_due: date | None
    montant_a_relancer: Decimal


def date_echeance(date_envoi: date, calendrier: CalendrierRelance) -> date:
    """Échéance de la facture : envoi + ``echeance_jours`` (§7 Calendrier, J0)."""
    return _exiger_date(date_envoi, "date_envoi") + timedelta(days=calendrier.echeance_jours)


def date_limite_mise_en_demeure(
    date_mise_en_demeure: date, calendrier: CalendrierRelance
) -> date:
    """Fin du délai laissé par la mise en demeure (§7 Calendrier, Règles de relance 6)."""
    return _exiger_date(date_mise_en_demeure, "date_mise_en_demeure") + timedelta(
        days=calendrier.delai_mise_en_demeure_jours
    )


def _verifier_historique(faits: FaitsFacture, calendrier: CalendrierRelance) -> None:
    """Les étapes faites doivent être le début du calendrier, dans l'ordre, sans saut."""
    codes_calendrier = [e.code for e in calendrier.etapes]
    codes_faits = [code for code, _ in faits.etapes_faites]
    if codes_faits != codes_calendrier[: len(codes_faits)]:
        raise HistoriqueIncoherent(
            "les étapes faites ne suivent pas l'ordre du calendrier (saut ou désordre)"
        )
    if faits.etapes_faites and faits.date_envoi is None:
        raise HistoriqueIncoherent("étapes de relance faites sur une facture non envoyée")
    precedente = faits.date_envoi
    for _, faite_le in faits.etapes_faites:
        if faite_le < precedente:
            raise HistoriqueIncoherent("une étape est datée avant l'étape qui la précède")
        precedente = faite_le


def prochaine_action(
    faits: FaitsFacture, calendrier: CalendrierRelance, aujourd_hui: date
) -> ResultatRelance:
    """Prochaine action de relance d'une facture à la date ``aujourd_hui`` (§6.7, §7).

    Arrêts et suspensions, dans cet ordre de priorité : facture non envoyée, solde
    soldé (règle 2), bascule vers l'Assurance Maladie, abandon, contestation (règle 3),
    décès (règle 3). Sinon, la prochaine étape est la première du calendrier non faite :
    une seule à la fois, jamais de saut. Un paiement partiel ne relance que le solde.
    """
    _exiger_date(aujourd_hui, "aujourd_hui")
    _verifier_historique(faits, calendrier)
    montant = faits.solde if faits.solde > 0 else ZERO

    def resultat(
        decision: Decision,
        etape: EtapeCalendrier | None = None,
        date_due: date | None = None,
    ) -> ResultatRelance:
        return ResultatRelance(decision, etape, date_due, montant)

    if faits.date_envoi is None:
        return resultat(Decision.NON_ENVOYEE)
    if faits.solde <= 0:
        return resultat(Decision.ARRETEE_PAYEE)
    if faits.basculee_assurance_maladie:
        return resultat(Decision.ARRETEE_BASCULE)
    if faits.abandonnee:
        return resultat(Decision.ARRETEE_ABANDON)
    if faits.contestee:
        return resultat(Decision.SUSPENDUE_CONTESTATION)
    if faits.patient_decede:
        return resultat(Decision.SUSPENDUE_DECES)

    rang = len(faits.etapes_faites)
    if rang >= len(calendrier.etapes):
        return resultat(Decision.RIEN)  # procédure amiable terminée
    etape = calendrier.etapes[rang]

    # DÉCISION PROVISOIRE : le brief donne le calendrier théorique (J+30, J+45…) mais
    # pas le rattrapage quand une étape part en retard. Date due = la plus tardive de
    # (envoi + jour de l'étape) et (dernière étape faite + écart minimal) ; après une
    # mise en demeure, pas avant la fin de son délai (§6.7 Fin de procédure).
    date_due = faits.date_envoi + timedelta(days=etape.jour)
    if faits.etapes_faites:
        dernier_code, derniere_date = faits.etapes_faites[-1]
        date_due = max(date_due, derniere_date + timedelta(days=calendrier.ecart_minimal_jours))
        if dernier_code is CodeEtape.MISE_EN_DEMEURE:
            date_due = max(date_due, date_limite_mise_en_demeure(derniere_date, calendrier))

    if aujourd_hui < date_due:
        return resultat(Decision.RIEN, etape, date_due)
    # Règle 5 : sous le seuil, pas de mise en demeure ; l'abandon est proposé à la date
    # où elle aurait été due (DÉCISION PROVISOIRE : le brief ne fixe pas ce moment).
    if (
        etape.code is CodeEtape.MISE_EN_DEMEURE
        and faits.solde < calendrier.seuil_mise_en_demeure
    ):
        return resultat(Decision.PROPOSER_ABANDON, etape, date_due)
    return resultat(Decision.ETAPE_DUE, etape, date_due)


def alerte_prescription(
    date_facture: date,
    aujourd_hui: date,
    *,
    duree_prescription_jours: int,
    preavis_jours: int,
) -> bool:
    """Vrai à partir de ``preavis_jours`` avant la prescription de la créance (règle 7).

    La durée de prescription est un paramètre : à confirmer pour des soins (§7, §14).
    """
    _exiger_date(date_facture, "date_facture")
    _exiger_date(aujourd_hui, "aujourd_hui")
    _exiger_entier(duree_prescription_jours, "duree_prescription_jours")
    _exiger_entier(preavis_jours, "preavis_jours")
    if preavis_jours > duree_prescription_jours:
        raise ValueError("le préavis ne peut pas dépasser la durée de prescription")
    debut_alerte = date_facture + timedelta(days=duree_prescription_jours - preavis_jours)
    return aujourd_hui >= debut_alerte


def reference_paiement(nom_patient: str, prenom_patient: str, numero_facture: str) -> str:
    """Référence « NOM Prénom – n° de facture » (§7 Référence de paiement, règle 1)."""
    morceaux = []
    for nom, valeur in (
        ("nom_patient", nom_patient),
        ("prenom_patient", prenom_patient),
        ("numero_facture", numero_facture),
    ):
        if not isinstance(valeur, str):
            raise TypeError(f"{nom} doit être un texte")
        valeur = " ".join(valeur.split())
        if not valeur:
            raise ValueError(f"{nom} est vide")
        morceaux.append(valeur)
    nom, prenom, numero = morceaux
    return f"{nom.upper()} {prenom} – {numero}"
