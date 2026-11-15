"""Relances des factures (brief §6.7, §7 « Calendrier de relance », « Règles de relance »,
« Référence de paiement »).

Étapes, jours, canaux, délais et seuils arrivent dans un ``CalendrierRelance`` passé en
argument : aucune constante métier ici. La date du jour est toujours un argument.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum, nonmember

from regles.argent import ZERO, exiger_decimal


class Canal(Enum):
    """Canaux d'une étape de relance (§6.7 Canaux, §7 Calendrier)."""

    EMAIL = "email"
    SMS = "sms"
    COURRIER_SIMPLE = "courrier_simple"
    RECOMMANDE_AR = "recommande_ar"
    TACHE_APPEL = "tache_appel"
    TACHE_DECISION = "tache_decision"


class CodeRappel(Enum):
    """Rappel périodique, répétable, après les étapes du calendrier (décision Q9)."""

    RAPPEL = "rappel"


class CodeEtape(Enum):
    """Étapes du calendrier de relance qui suivent l'envoi de la facture (§7).

    ``CodeEtape.RAPPEL`` désigne ``CodeRappel.RAPPEL`` : il ne figure jamais dans le
    calendrier et n'apparaît pas quand on parcourt ``CodeEtape`` (les écrans qui listent
    les étapes du calendrier restent inchangés). Pour relire un code enregistré, rappel
    compris : ``code_etape(valeur)``.
    """

    RELANCE_1 = "relance_1"
    RELANCE_2 = "relance_2"
    RELANCE_3 = "relance_3"
    MISE_EN_DEMEURE = "mise_en_demeure"
    FIN_AMIABLE = "fin_amiable"
    RAPPEL = nonmember(CodeRappel.RAPPEL)


def code_etape(valeur: str | CodeEtape | CodeRappel) -> CodeEtape | CodeRappel:
    """Code d'étape depuis sa valeur enregistrée (``"relance_1"``…, ``"rappel"``)."""
    if isinstance(valeur, (CodeEtape, CodeRappel)):
        return valeur
    if valeur == CodeRappel.RAPPEL.value:
        return CodeRappel.RAPPEL
    return CodeEtape(valeur)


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
    """Une étape : ``jour`` = nombre de jours après l'envoi de la facture (pour le
    rappel périodique : période depuis la dernière étape faite)."""

    code: CodeEtape | CodeRappel
    jour: int
    canaux: tuple[Canal, ...]
    ton: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.code, (CodeEtape, CodeRappel)):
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
    """Calendrier de relance paramétré (§7 Calendrier, Règles de relance, décisions Q9).

    ``seuil_mise_en_demeure`` : seuil de la règle 5. Sous ce solde (strictement) :
      - si ``canaux_gratuits`` vaut ``None`` (ancien comportement), la procédure s'arrête
        à la relance qui précède la mise en demeure et propose l'abandon de créance ;
      - sinon (décision Q9), elle continue uniquement par les canaux gratuits : la mise
        en demeure et toute étape sans canal gratuit ne sont jamais proposées, les
        autres étapes et les rappels voient leurs canaux réduits aux canaux gratuits.
    ``ecart_minimal_jours`` : écart minimal entre deux étapes, au moins un jour, pour
    qu'une revue en retard n'envoie jamais deux étapes le même jour.
    ``jours_sans_envoi`` : jours de la semaine (lundi = 0, dimanche = 6) où aucune étape
    n'est due ; une date due qui y tombe est reportée au premier jour autorisé suivant.
    ``rappel_periode_jours`` : si renseigné, un rappel (``CodeEtape.RAPPEL``) est dû
    cette période après la dernière étape faite, sans fin, une fois les étapes du
    calendrier épuisées ; ``None`` : pas de rappel (ancien comportement).
    ``rappel_canaux`` : canaux du rappel périodique.
    ``succession`` : calendrier propre au notaire chargé de la succession (décision D91 du
    15/11/2026) ; ses jours se comptent depuis l'envoi de la déclaration de créance à la
    succession. ``None`` : le notaire suit ce même calendrier, repris lui aussi de zéro
    depuis la déclaration.
    """

    echeance_jours: int
    etapes: tuple[EtapeCalendrier, ...]
    delai_mise_en_demeure_jours: int
    seuil_mise_en_demeure: Decimal
    ecart_minimal_jours: int
    jours_sans_envoi: frozenset[int] = frozenset()
    canaux_gratuits: frozenset[Canal] | None = None
    rappel_periode_jours: int | None = None
    rappel_canaux: tuple[Canal, ...] = ()
    succession: "CalendrierRelance | None" = None

    def __post_init__(self) -> None:
        if self.succession is not None:
            if not isinstance(self.succession, CalendrierRelance):
                raise TypeError("succession doit être None ou un CalendrierRelance")
            if self.succession.succession is not None:
                raise CalendrierInvalide("le calendrier du notaire n'a pas lui-même de "
                                         "calendrier de succession")
        _exiger_entier(self.echeance_jours, "echeance_jours")
        _exiger_entier(self.delai_mise_en_demeure_jours, "delai_mise_en_demeure_jours")
        _exiger_entier(self.ecart_minimal_jours, "ecart_minimal_jours", minimum=1)
        if exiger_decimal(self.seuil_mise_en_demeure, "seuil_mise_en_demeure") < 0:
            raise ValueError("seuil_mise_en_demeure ne peut pas être négatif")
        if not isinstance(self.jours_sans_envoi, frozenset):
            raise TypeError("jours_sans_envoi doit être un frozenset de jours (lundi = 0)")
        for jour in self.jours_sans_envoi:
            _exiger_entier(jour, "jours_sans_envoi")
            if jour > 6:
                raise ValueError("jours_sans_envoi : un jour de la semaine va de 0 à 6")
        if len(self.jours_sans_envoi) >= 7:
            raise CalendrierInvalide("jours_sans_envoi ne peut pas couvrir toute la semaine")
        if self.canaux_gratuits is not None:
            if not isinstance(self.canaux_gratuits, frozenset) or not all(
                isinstance(c, Canal) for c in self.canaux_gratuits
            ):
                raise TypeError("canaux_gratuits doit être None ou un frozenset de Canal")
        if self.rappel_periode_jours is not None:
            _exiger_entier(self.rappel_periode_jours, "rappel_periode_jours", minimum=1)
        if not isinstance(self.rappel_canaux, tuple) or not all(
            isinstance(c, Canal) for c in self.rappel_canaux
        ):
            raise TypeError("rappel_canaux doit être un tuple de Canal")
        if self.rappel_periode_jours is not None and not self.rappel_canaux:
            raise CalendrierInvalide("un rappel périodique demande au moins un canal")
        if not isinstance(self.etapes, tuple) or not self.etapes:
            raise CalendrierInvalide("etapes doit être un tuple non vide d'EtapeCalendrier")
        for etape in self.etapes:
            if not isinstance(etape, EtapeCalendrier):
                raise CalendrierInvalide("etapes doit être un tuple d'EtapeCalendrier")
            if etape.code is CodeEtape.RAPPEL:
                raise CalendrierInvalide(
                    "le rappel périodique se règle par rappel_periode_jours, pas comme étape"
                )
        codes = [e.code for e in self.etapes]
        if len(set(codes)) != len(codes):
            raise CalendrierInvalide("un code d'étape figure deux fois dans le calendrier")
        jours = [e.jour for e in self.etapes]
        if any(suivant <= precedent for precedent, suivant in zip(jours, jours[1:])):
            raise CalendrierInvalide("les jours des étapes doivent être strictement croissants")

    @property
    def etape_rappel(self) -> EtapeCalendrier | None:
        """Étape du rappel périodique, ou ``None`` sans rappel.

        Pour le rappel, ``jour`` est la période comptée depuis la dernière étape faite,
        et non depuis l'envoi de la facture.
        """
        if self.rappel_periode_jours is None:
            return None
        return EtapeCalendrier(CodeEtape.RAPPEL, self.rappel_periode_jours, self.rappel_canaux)


@dataclass(frozen=True)
class FaitsFacture:
    """État d'une facture vu par la règle de relance.

    ``solde`` : reste dû après les paiements rapprochés. ``etapes_faites`` : étapes déjà
    envoyées, dans l'ordre, avec leur date d'envoi (``RAPPEL`` peut y figurer plusieurs
    fois). ``abandonnee`` : l'utilisatrice a décidé d'arrêter, seul arrêt volontaire.
    ``destinataire_succession_connu`` : patient décédé, le notaire chargé de la
    succession est renseigné ; les relances reprennent vers lui (décision Q9).
    ``declaration_succession_le`` : date d'envoi de la déclaration de créance à la
    succession qui couvre cette facture (décision du 14/11/2026) ; ``None`` tant qu'elle
    n'est pas partie. Patient décédé et notaire connu : la déclaration passe avant toute
    relance ; ensuite (décision D91 du 15/11/2026), les relances reprennent de zéro pour
    le notaire, selon son propre calendrier, depuis cette date.
    ``etapes_succession`` : étapes déjà envoyées au notaire après la déclaration (même
    forme que ``etapes_faites``, qui ne garde que les étapes d'avant, vers la famille).
    """

    date_envoi: date | None
    montant: Decimal
    solde: Decimal
    etapes_faites: tuple[tuple[CodeEtape | CodeRappel, date], ...]
    contestee: bool
    patient_decede: bool
    basculee_assurance_maladie: bool
    abandonnee: bool = False
    destinataire_succession_connu: bool = False
    declaration_succession_le: date | None = None
    etapes_succession: tuple[tuple[CodeEtape | CodeRappel, date], ...] = ()

    def __post_init__(self) -> None:
        if self.date_envoi is not None:
            _exiger_date(self.date_envoi, "date_envoi")
        if self.declaration_succession_le is not None:
            _exiger_date(self.declaration_succession_le, "declaration_succession_le")
        if exiger_decimal(self.montant, "montant") < 0:
            raise ValueError("montant ne peut pas être négatif")
        if exiger_decimal(self.solde, "solde") > self.montant:
            raise ValueError("le solde ne peut pas dépasser le montant de la facture")
        for nom in ("etapes_faites", "etapes_succession"):
            etapes = getattr(self, nom)
            if not isinstance(etapes, tuple):
                raise TypeError(f"{nom} doit être un tuple de (CodeEtape, date)")
            for element in etapes:
                if (
                    not isinstance(element, tuple)
                    or len(element) != 2
                    or not isinstance(element[0], (CodeEtape, CodeRappel))
                    or not isinstance(element[1], date)
                ):
                    raise TypeError(f"{nom} doit être un tuple de (CodeEtape, date)")
        for nom in (
            "contestee",
            "patient_decede",
            "basculee_assurance_maladie",
            "abandonnee",
            "destinataire_succession_connu",
        ):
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
    # Rendue seulement quand ``CalendrierRelance.canaux_gratuits`` vaut None (ancien
    # comportement) ; avec les canaux gratuits renseignés (décision Q9), plus jamais :
    # l'abandon reste une décision de l'utilisatrice (``FaitsFacture.abandonnee``).
    PROPOSER_ABANDON = "proposer_abandon"
    NON_ENVOYEE = "non_envoyee"
    # Décision du 14/11/2026 : patient décédé, notaire connu, déclaration de créance à la
    # succession pas encore partie ; elle passe avant toute relance au notaire.
    DECLARATION_DUE = "declaration_due"


@dataclass(frozen=True)
class ResultatRelance:
    """Décision, étape concernée, date à laquelle elle est (ou sera) due, solde à relancer.

    ``canaux`` : canaux autorisés pour l'étape, égaux à ceux de l'étape sauf sous le
    seuil où ils sont réduits aux canaux gratuits ; vide quand aucune étape n'est
    concernée. ``vers_succession`` : patient décédé, les relances vont au notaire.
    """

    decision: Decision
    etape: EtapeCalendrier | None
    date_due: date | None
    montant_a_relancer: Decimal
    canaux: tuple[Canal, ...] = ()
    vers_succession: bool = False


def date_echeance(date_envoi: date, calendrier: CalendrierRelance) -> date:
    """Échéance de la facture : envoi + ``echeance_jours`` (§7 Calendrier, J0)."""
    return _exiger_date(date_envoi, "date_envoi") + timedelta(days=calendrier.echeance_jours)


def date_limite_mise_en_demeure(
    date_mise_en_demeure: date, calendrier: CalendrierRelance
) -> date:
    """Fin du délai laissé par la mise en demeure (§7 Calendrier, Règles de relance 6).

    Le délai court depuis la date passée en argument, qui doit être celle où
    l'utilisatrice valide l'envoi (appui sur le bouton d'envoi), pas celle où la lettre
    a été préparée (décision Q9). C'est aussi cette date que l'application inscrit
    dans ``FaitsFacture.etapes_faites`` pour la mise en demeure.
    """
    return _exiger_date(date_mise_en_demeure, "date_mise_en_demeure") + timedelta(
        days=calendrier.delai_mise_en_demeure_jours
    )


def est_jour_d_envoi(jour: date, calendrier: CalendrierRelance) -> bool:
    """Vrai si une relance peut partir ce jour-là (``jours_sans_envoi``, décision Q9).

    À utiliser aussi pour refuser un envoi manuel un jour sans envoi.
    """
    return _exiger_date(jour, "jour").weekday() not in calendrier.jours_sans_envoi


def prochain_jour_d_envoi(jour: date, calendrier: CalendrierRelance) -> date:
    """Premier jour autorisé à partir de ``jour`` inclus."""
    _exiger_date(jour, "jour")
    while not est_jour_d_envoi(jour, calendrier):  # au plus six tours : semaine non couverte
        jour += timedelta(days=1)
    return jour


def _canaux_autorises(
    canaux: tuple[Canal, ...], calendrier: CalendrierRelance, restreint: bool
) -> tuple[Canal, ...]:
    """Canaux de l'étape, réduits aux canaux gratuits sous le seuil."""
    if not restreint or calendrier.canaux_gratuits is None:
        return canaux
    return tuple(c for c in canaux if c in calendrier.canaux_gratuits)


def _jamais_proposee_sous_le_seuil(etape: EtapeCalendrier, calendrier: CalendrierRelance) -> bool:
    """Étape écartée sous le seuil quand les canaux gratuits sont renseignés : la mise en
    demeure (règle 5, l'objet même du seuil) et toute étape sans canal gratuit."""
    if calendrier.canaux_gratuits is None:
        return False
    return etape.code is CodeEtape.MISE_EN_DEMEURE or not _canaux_autorises(
        etape.canaux, calendrier, True
    )


def _verifier_historique(faits: FaitsFacture, calendrier: CalendrierRelance) -> None:
    """Les étapes faites suivent le calendrier, dans l'ordre, sans doublon ni saut.

    ``RAPPEL`` est répétable et n'entre pas dans l'ordre du calendrier. Un saut n'est
    admis que sur une étape jamais proposée sous le seuil (canaux gratuits renseignés) :
    la mise en demeure ou une étape sans canal gratuit. Les dates ne reculent jamais.
    Les étapes envoyées au notaire (``etapes_succession``) suivent son calendrier depuis
    la déclaration de créance.
    """
    _verifier_etapes(faits.etapes_faites, faits.date_envoi, calendrier,
                     "étapes de relance faites sur une facture non envoyée")
    if faits.etapes_succession:
        _verifier_etapes(faits.etapes_succession, faits.declaration_succession_le,
                         calendrier.succession or calendrier,
                         "étapes envoyées au notaire sans déclaration de créance")


def _verifier_etapes(etapes_faites, depart: date | None, calendrier: CalendrierRelance,
                     sans_depart: str) -> None:
    codes_calendrier = [e.code for e in calendrier.etapes]
    attendu = 0
    for code, _ in etapes_faites:
        if code is CodeEtape.RAPPEL:
            continue
        if code not in codes_calendrier:
            raise HistoriqueIncoherent("une étape faite ne figure pas dans le calendrier")
        position = codes_calendrier.index(code)
        if position < attendu:
            raise HistoriqueIncoherent(
                "les étapes faites ne suivent pas l'ordre du calendrier (désordre ou doublon)"
            )
        for sautee in calendrier.etapes[attendu:position]:
            if not _jamais_proposee_sous_le_seuil(sautee, calendrier):
                raise HistoriqueIncoherent(
                    "les étapes faites sautent une étape du calendrier"
                )
        attendu = position + 1
    if etapes_faites and depart is None:
        raise HistoriqueIncoherent(sans_depart)
    precedente = depart
    for _, faite_le in etapes_faites:
        if faite_le < precedente:
            raise HistoriqueIncoherent("une étape est datée avant l'étape qui la précède")
        precedente = faite_le


def prochaine_action(
    faits: FaitsFacture, calendrier: CalendrierRelance, aujourd_hui: date
) -> ResultatRelance:
    """Prochaine action de relance d'une facture à la date ``aujourd_hui`` (§6.7, §7).

    Arrêts et suspensions, dans cet ordre de priorité : facture non envoyée, solde
    soldé (règle 2), bascule vers l'Assurance Maladie, abandon décidé par l'utilisatrice,
    contestation (règle 3), décès sans notaire connu (règle 3 ; avec notaire connu, les
    relances reprennent vers lui, ``vers_succession``, après la déclaration de créance à
    la succession : ``DECLARATION_DUE`` tant qu'elle n'est pas partie ; ensuite, le
    calendrier du notaire repart de zéro depuis la déclaration). Sinon, la prochaine étape est la
    première du calendrier non faite et proposable : une seule à la fois, jamais de
    saut. Calendrier épuisé : rappel périodique sans fin si ``rappel_periode_jours`` est
    renseigné, sinon rien. Un paiement partiel ne relance que le solde. Jamais
    ``ETAPE_DUE`` un jour sans envoi.
    """
    _exiger_date(aujourd_hui, "aujourd_hui")
    _verifier_historique(faits, calendrier)
    montant = faits.solde if faits.solde > 0 else ZERO

    def resultat(
        decision: Decision,
        etape: EtapeCalendrier | None = None,
        date_due: date | None = None,
        canaux: tuple[Canal, ...] = (),
        vers_succession: bool = False,
    ) -> ResultatRelance:
        return ResultatRelance(decision, etape, date_due, montant, canaux, vers_succession)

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
    if faits.patient_decede and not faits.destinataire_succession_connu:
        return resultat(Decision.SUSPENDUE_DECES)
    vers_succession = faits.patient_decede
    declaration = faits.declaration_succession_le if vers_succession else None
    if vers_succession and declaration is None:
        # Décision du 14/11/2026 : le premier message au notaire est la déclaration de
        # créance à la succession ; jamais un jour sans envoi.
        if not est_jour_d_envoi(aujourd_hui, calendrier):
            return resultat(Decision.RIEN, None, prochain_jour_d_envoi(aujourd_hui, calendrier),
                            (), True)
        return resultat(Decision.DECLARATION_DUE, None, aujourd_hui, (), True)
    # Décision D91 (15/11/2026) : après la déclaration, les relances reprennent de zéro
    # pour le notaire (relance 1, 2, 3, puis une nouvelle mise en demeure, même si la
    # famille en avait reçu une), selon son propre calendrier, compté depuis la
    # déclaration. Les étapes faites vers la famille avant le décès ne comptent plus,
    # sauf pour l'écart minimal entre deux relances.
    etapes_famille = faits.etapes_faites
    if declaration is not None:
        calendrier = calendrier.succession or calendrier
        etapes_faites = faits.etapes_succession
        depart = declaration
    else:
        etapes_faites = faits.etapes_faites
        depart = faits.date_envoi

    sous_seuil = faits.solde < calendrier.seuil_mise_en_demeure
    restreint = sous_seuil and calendrier.canaux_gratuits is not None

    # Prochaine étape du calendrier : après la dernière étape du calendrier faite, en
    # passant, sous le seuil, celles qui ne sont jamais proposées.
    codes_calendrier = [e.code for e in calendrier.etapes]
    faites_calendrier = [c for c, _ in etapes_faites if c is not CodeEtape.RAPPEL]
    rang = codes_calendrier.index(faites_calendrier[-1]) + 1 if faites_calendrier else 0
    etape: EtapeCalendrier | None = None
    for candidate in calendrier.etapes[rang:]:
        if restreint and _jamais_proposee_sous_le_seuil(candidate, calendrier):
            continue
        etape = candidate
        break

    if etape is not None:
        # DÉCISION PROVISOIRE : le brief donne le calendrier théorique (J+30, J+45…) mais
        # pas le rattrapage quand une étape part en retard. Date due = la plus tardive de
        # (envoi + jour de l'étape) et (dernière étape faite + écart minimal) ; après une
        # mise en demeure, pas avant la fin de son délai (§6.7 Fin de procédure).
        date_due = depart + timedelta(days=etape.jour)
    else:
        etape = calendrier.etape_rappel
        if etape is None:
            return resultat(Decision.RIEN)  # procédure terminée, pas de rappel périodique
        if not _canaux_autorises(etape.canaux, calendrier, restreint):
            return resultat(Decision.RIEN)  # aucun canal gratuit pour le rappel
        # Rappel dû une période après la dernière étape faite, rappels compris.
        # DÉCISION PROVISOIRE : sans aucune étape faite (toutes écartées sous le seuil),
        # la période court depuis l'envoi, et pas avant l'échéance de la facture.
        if etapes_faites:
            date_due = etapes_faites[-1][1] + timedelta(days=etape.jour)
        else:
            date_due = max(
                depart + timedelta(days=etape.jour),
                date_echeance(depart, calendrier),
            )
    canaux = _canaux_autorises(etape.canaux, calendrier, restreint)

    dernieres = ([d for _, d in etapes_famille[-1:]] + [d for _, d in etapes_faites[-1:]]
                 + ([declaration] if declaration else []))
    if dernieres:
        derniere_date = max(dernieres)
        date_due = max(date_due, derniere_date + timedelta(days=calendrier.ecart_minimal_jours))
    mises_en_demeure = [d for c, d in etapes_faites if c is CodeEtape.MISE_EN_DEMEURE]
    if mises_en_demeure:
        date_due = max(date_due, date_limite_mise_en_demeure(mises_en_demeure[-1], calendrier))
    date_due = prochain_jour_d_envoi(date_due, calendrier)

    def suite(decision: Decision, due: date) -> ResultatRelance:
        return resultat(decision, etape, due, canaux, vers_succession)

    if aujourd_hui < date_due:
        return suite(Decision.RIEN, date_due)
    # Règle 5, ancien comportement (canaux gratuits non renseignés) : sous le seuil, pas
    # de mise en demeure ; l'abandon est proposé à la date où elle aurait été due
    # (DÉCISION PROVISOIRE : le brief ne fixe pas ce moment).
    if (
        calendrier.canaux_gratuits is None
        and etape.code is CodeEtape.MISE_EN_DEMEURE
        and sous_seuil
    ):
        return suite(Decision.PROPOSER_ABANDON, date_due)
    if not est_jour_d_envoi(aujourd_hui, calendrier):
        return suite(Decision.RIEN, prochain_jour_d_envoi(aujourd_hui, calendrier))
    return suite(Decision.ETAPE_DUE, date_due)


def alerte_prescription(
    date_facture: date,
    aujourd_hui: date,
    *,
    duree_prescription_jours: int,
    preavis_jours: int,
) -> bool:
    """Vrai à partir de ``preavis_jours`` avant la prescription de la créance (règle 7).

    La durée de prescription est un paramètre : à confirmer pour des soins (§7, §14).
    Conservée pour compatibilité : depuis la décision Q9 (relances « indéfiniment tant
    que l'utilisatrice n'a pas décidé de stopper »), elle n'est plus appelée par défaut
    et n'arrête jamais les relances.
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
