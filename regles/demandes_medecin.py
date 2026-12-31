"""Demande au médecin : un seul courrier par médecin, son canal et son suivi (brief §6.3
« Un seul courrier par médecin », « Contenu du courrier », « Date de la nouvelle
ordonnance », « Libellé paramétrable », « Envoi », « Numéro ADELI manquant », « Suivi » ;
§7 contrôle des ordonnances, règle 5 ; annexe G « Demande au médecin »).

Règle sans exception (§1, §6.3) : aucun texte ne demande au médecin de dater une
ordonnance d'un autre jour que celui où il la rédige. Elle est tenue de trois façons :
- la phrase de régularisation du modèle n'accepte aucun champ variable, donc aucune date ;
- les seules dates insérées sont la naissance, l'acte et l'ordonnance initiale ;
- les défauts de date relative (ordonnance datée après l'acte ou le jour même) ne sont
  jamais demandés au médecin : leur seul remède serait d'antidater.

Toutes les formules arrivent dans un ``ModeleCourrier`` ; les délais dans des
``DelaisMedecin`` ; l'ordre des canaux en argument. La date du jour est un argument.
"""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum
from string import Formatter

from regles.ordonnances import NonConformite, libelle


class ModeLibelle(Enum):
    """Libellé demandé sur la nouvelle ordonnance (§6.3 « Libellé paramétrable », §14)."""

    INTITULE_ACTE = "intitule_acte"
    LIBELLE_NGAP = "libelle_ngap"
    LES_DEUX = "les_deux"


# Défauts jamais demandés au médecin : une ordonnance de régularisation est forcément
# datée après l'acte, seul un antidatage les corrigerait (§1, §6.3 « Date de la nouvelle
# ordonnance »). Leur usage se règle avec la CPAM (§14) ; l'acte reste en attente.
NON_CONFORMITES_NON_DEMANDABLES = frozenset(
    {NonConformite.DATE_POSTERIEURE_A_L_ACTE, NonConformite.DATE_DU_JOUR_DE_L_ACTE}
)
NON_CONFORMITES_DEMANDABLES = tuple(
    nc for nc in NonConformite if nc not in NON_CONFORMITES_NON_DEMANDABLES
)


class ModeleInvalide(ValueError):
    """Modèle de courrier incohérent : champ variable inattendu ou manquant, texte vide…"""


class RienADemander(ValueError):
    """Aucun point à demander au médecin et numéro ADELI connu : pas de courrier."""


def _exiger_texte(valeur: str, nom: str) -> str:
    if not isinstance(valeur, str):
        raise TypeError(f"{nom} doit être un texte")
    if not valeur.strip():
        raise ValueError(f"{nom} est vide")
    return valeur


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


def _exiger_date_ou_rien(valeur: date | None, nom: str) -> date | None:
    if valeur is not None and not isinstance(valeur, date):
        raise TypeError(f"{nom} doit être une date ou None")
    return valeur


def _exiger_booleen(valeur: bool, nom: str) -> bool:
    if not isinstance(valeur, bool):
        raise TypeError(f"{nom} doit être un booléen")
    return valeur


# --- Points par patient ------------------------------------------------------------------


@dataclass(frozen=True)
class PointPatient:
    """Ce qui est à demander au médecin pour un patient (§6.3, annexe G).

    ``reference_patient`` : « NOM Prénom ». ``date_acte`` : None si l'acte n'est pas
    encore réalisé (ordonnance contrôlée avant la visite). ``intitule_acte`` : intitulé
    officiel de la nomenclature, lu sur la cotation saisie sur le bilan.
    """

    reference_patient: str
    date_naissance: date | None
    date_acte: date | None
    date_ordonnance_initiale: date | None
    intitule_acte: str
    non_conformites: tuple[NonConformite, ...]
    question_ald: bool
    ordonnance_absente: bool = False

    def __post_init__(self) -> None:
        _exiger_texte(self.reference_patient, "reference_patient")
        _exiger_texte(self.intitule_acte, "intitule_acte")
        _exiger_date_ou_rien(self.date_naissance, "date_naissance")
        _exiger_date_ou_rien(self.date_acte, "date_acte")
        _exiger_date_ou_rien(self.date_ordonnance_initiale, "date_ordonnance_initiale")
        _exiger_booleen(self.question_ald, "question_ald")
        _exiger_booleen(self.ordonnance_absente, "ordonnance_absente")
        if not isinstance(self.non_conformites, tuple) or not all(
            isinstance(nc, NonConformite) for nc in self.non_conformites
        ):
            raise TypeError("non_conformites doit être un tuple de NonConformite")
        if len(set(self.non_conformites)) != len(self.non_conformites):
            raise ValueError("une non-conformité figure deux fois")
        if self.ordonnance_absente and self.date_ordonnance_initiale is not None:
            raise ValueError("ordonnance absente mais date d'ordonnance initiale fournie")


def _demandables(point: PointPatient) -> tuple[NonConformite, ...]:
    return tuple(nc for nc in point.non_conformites if nc not in NON_CONFORMITES_NON_DEMANDABLES)


def demande_nouvelle_ordonnance(point: PointPatient) -> bool:
    """Le médecin doit établir une ordonnance pour ce patient (absente ou à corriger)."""
    return point.ordonnance_absente or bool(_demandables(point))


def a_demander(point: PointPatient) -> bool:
    """Le point figure dans le courrier : ordonnance à établir ou question ALD.

    Un point dont les seuls défauts sont de date relative n'a rien à demander au médecin.
    """
    return demande_nouvelle_ordonnance(point) or point.question_ald


# --- Modèle de courrier ------------------------------------------------------------------

# Champs variables admis dans chaque formule : ensemble EXACT (ni plus, ni moins). La
# phrase de régularisation n'en admet aucun : aucune date ne peut y être imposée.
_CHAMPS_DES_FORMULES: dict[str, frozenset[str]] = {
    "objet": frozenset(),
    "objet_adeli_seul": frozenset(),
    "appel": frozenset(),
    "introduction_actes_realises": frozenset({"etablissement"}),
    "phrase_regularisation": frozenset(),
    "introduction_actes_a_venir": frozenset({"etablissement"}),
    "phrase_nouvelle_ordonnance": frozenset(),
    "gabarit_identite": frozenset({"patient", "date_naissance"}),
    "gabarit_identite_sans_naissance": frozenset({"patient"}),
    "gabarit_acte_realise": frozenset({"date_acte"}),
    "gabarit_acte_a_venir": frozenset(),
    "gabarit_ordonnance_initiale": frozenset({"date_ordonnance"}),
    "gabarit_sans_ordonnance": frozenset(),
    "gabarit_defauts": frozenset({"defauts"}),
    "gabarit_corrections": frozenset({"corrections"}),
    "question_ald": frozenset(),
    "demande_adeli": frozenset(),
    "demande_adeli_seule": frozenset(),
    "gabarit_reponse": frozenset({"canal"}),
    "remerciements": frozenset(),
    "gabarit_signature": frozenset({"signature"}),
    "gabarit_les_deux": frozenset({"intitule", "libelle_ngap"}),
}


def _champs_variables(texte: str, nom: str) -> frozenset[str]:
    try:
        morceaux = list(Formatter().parse(texte))
    except ValueError as erreur:
        raise ModeleInvalide(f"{nom} : accolade mal formée ({erreur})") from None
    champs = set()
    for _, champ, specification, conversion in morceaux:
        if champ is None:
            continue
        if specification or conversion:
            raise ModeleInvalide(f"{nom} : format ou conversion interdits dans {{{champ}}}")
        champs.add(champ)
    return frozenset(champs)


def _verifier_formule(texte: str, nom: str, attendus: frozenset[str]) -> None:
    try:
        _exiger_texte(texte, nom)
    except (TypeError, ValueError) as erreur:
        raise ModeleInvalide(str(erreur)) from None
    trouves = _champs_variables(texte, nom)
    if trouves != attendus:
        raise ModeleInvalide(
            f"{nom} : champs variables attendus {sorted(attendus)}, trouvés {sorted(trouves)}"
        )


@dataclass(frozen=True)
class ModeleCourrier:
    """Formules du courrier au médecin (annexe G), libellé NGAP et mode de libellé.

    ``corrections`` : pour chaque non-conformité demandable, la correction demandée ;
    celle du libellé contient ``{intitule}``, remplacé par le libellé exact entre
    guillemets selon ``mode_libelle``. Aucune correction n'est admise pour les défauts
    de date relative (``NON_CONFORMITES_NON_DEMANDABLES``).
    ``format_date`` : format ``strftime`` des dates citées.
    ``separateur_liste`` et ``dernier_separateur`` : « a, b et c ».
    """

    objet: str
    objet_adeli_seul: str
    appel: str
    introduction_actes_realises: str
    phrase_regularisation: str
    introduction_actes_a_venir: str
    phrase_nouvelle_ordonnance: str
    gabarit_identite: str
    gabarit_identite_sans_naissance: str
    gabarit_acte_realise: str
    gabarit_acte_a_venir: str
    gabarit_ordonnance_initiale: str
    gabarit_sans_ordonnance: str
    gabarit_defauts: str
    gabarit_corrections: str
    question_ald: str
    demande_adeli: str
    demande_adeli_seule: str
    gabarit_reponse: str
    remerciements: str
    gabarit_signature: str
    gabarit_les_deux: str
    corrections: tuple[tuple[NonConformite, str], ...]
    libelle_ngap: str
    mode_libelle: ModeLibelle
    format_date: str
    separateur_liste: str
    dernier_separateur: str

    def __post_init__(self) -> None:
        for nom, attendus in _CHAMPS_DES_FORMULES.items():
            _verifier_formule(getattr(self, nom), nom, attendus)
        if not isinstance(self.mode_libelle, ModeLibelle):
            raise ModeleInvalide("mode_libelle doit être un ModeLibelle")
        if not isinstance(self.libelle_ngap, str):
            raise ModeleInvalide("libelle_ngap doit être un texte")
        if self.mode_libelle is not ModeLibelle.INTITULE_ACTE and not self.libelle_ngap.strip():
            raise ModeleInvalide("libelle_ngap est vide alors que le mode de libellé l'utilise")
        for nom in ("format_date", "separateur_liste", "dernier_separateur"):
            if not isinstance(getattr(self, nom), str) or not getattr(self, nom):
                raise ModeleInvalide(f"{nom} doit être un texte non vide")
        self._verifier_corrections()

    def _verifier_corrections(self) -> None:
        if not isinstance(self.corrections, tuple):
            raise ModeleInvalide("corrections doit être un tuple de (NonConformite, texte)")
        vues: list[NonConformite] = []
        for element in self.corrections:
            if (
                not isinstance(element, tuple)
                or len(element) != 2
                or not isinstance(element[0], NonConformite)
            ):
                raise ModeleInvalide("corrections doit être un tuple de (NonConformite, texte)")
            nc, texte = element
            if nc in NON_CONFORMITES_NON_DEMANDABLES:
                raise ModeleInvalide(
                    f"aucune correction ne peut être demandée pour « {libelle(nc)} » : "
                    "seul un antidatage la corrigerait"
                )
            attendus = (
                frozenset({"intitule"})
                if nc is NonConformite.LIBELLE_ABSENT_OU_INEXACT
                else frozenset()
            )
            _verifier_formule(texte, f"corrections[{nc.name}]", attendus)
            vues.append(nc)
        if len(set(vues)) != len(vues):
            raise ModeleInvalide("une non-conformité a deux corrections")
        manquantes = [nc.name for nc in NON_CONFORMITES_DEMANDABLES if nc not in vues]
        if manquantes:
            raise ModeleInvalide(f"corrections manquantes : {manquantes}")

    def correction(self, non_conformite: NonConformite) -> str:
        return dict(self.corrections)[NonConformite(non_conformite)]


# --- Composition du courrier -------------------------------------------------------------


@dataclass(frozen=True)
class Courrier:
    """Courrier unique à un médecin. ``patients`` : références citées, dans l'ordre."""

    objet: str
    corps: str
    patients: tuple[str, ...]


def _liste(elements: list[str], modele: ModeleCourrier) -> str:
    if len(elements) <= 1:
        return "".join(elements)
    return (
        modele.separateur_liste.join(elements[:-1]) + modele.dernier_separateur + elements[-1]
    )


def _date(valeur: date, modele: ModeleCourrier) -> str:
    return valeur.strftime(modele.format_date)


def libelle_demande(intitule_acte: str, modele: ModeleCourrier) -> str:
    """Libellé exact à recopier sur l'ordonnance, entre guillemets (§6.3, §14)."""
    if modele.mode_libelle is ModeLibelle.INTITULE_ACTE:
        texte = intitule_acte
    elif modele.mode_libelle is ModeLibelle.LIBELLE_NGAP:
        texte = modele.libelle_ngap
    else:
        texte = modele.gabarit_les_deux.format(
            intitule=intitule_acte, libelle_ngap=modele.libelle_ngap
        )
    return f"« {texte} »"


def _ligne_patient(point: PointPatient, modele: ModeleCourrier) -> str:
    """Bloc d'un patient : identité, acte, ordonnance initiale, défauts, corrections, ALD."""
    if point.date_naissance is not None:
        identite = modele.gabarit_identite.format(
            patient=point.reference_patient, date_naissance=_date(point.date_naissance, modele)
        )
    else:
        identite = modele.gabarit_identite_sans_naissance.format(patient=point.reference_patient)

    circonstances = [
        modele.gabarit_acte_realise.format(date_acte=_date(point.date_acte, modele))
        if point.date_acte is not None
        else modele.gabarit_acte_a_venir
    ]
    if point.ordonnance_absente:
        circonstances.append(modele.gabarit_sans_ordonnance)
    elif point.date_ordonnance_initiale is not None:
        circonstances.append(
            modele.gabarit_ordonnance_initiale.format(
                date_ordonnance=_date(point.date_ordonnance_initiale, modele)
            )
        )
    phrases = [f"- {identite} : {modele.separateur_liste.join(circonstances)}."]

    demandables = set(_demandables(point))
    if demandables and not point.ordonnance_absente:
        defauts = [libelle(nc) for nc in NonConformite if nc in demandables]
        phrases.append(modele.gabarit_defauts.format(defauts=_liste(defauts, modele)))
    if point.ordonnance_absente:
        # Une ordonnance à établir porte toujours l'intitulé de l'acte (§6.3 Contenu).
        demandables.add(NonConformite.LIBELLE_ABSENT_OU_INEXACT)
    if demandables:
        corrections = []
        for nc in NonConformite:
            if nc not in demandables:
                continue
            texte = modele.correction(nc)
            if nc is NonConformite.LIBELLE_ABSENT_OU_INEXACT:
                texte = texte.format(intitule=libelle_demande(point.intitule_acte, modele))
            corrections.append(texte)
        phrases.append(modele.gabarit_corrections.format(corrections=_liste(corrections, modele)))
    if point.question_ald:
        phrases.append(modele.question_ald)
    return " ".join(phrases)


def _section(
    introduction: str,
    phrase_ordonnance: str,
    etablissement: str,
    points: list[PointPatient],
    modele: ModeleCourrier,
) -> list[str]:
    tete = introduction.format(etablissement=etablissement)
    if any(demande_nouvelle_ordonnance(p) for p in points):
        tete = f"{tete} {phrase_ordonnance}"
    return [tete, "\n".join(_ligne_patient(p, modele) for p in points)]


def composer_courrier(
    *,
    etablissements: tuple[str, ...],
    points: tuple[PointPatient, ...],
    adeli_manquant: bool,
    canal_reponse: str,
    modele: ModeleCourrier,
    signature: str,
) -> Courrier:
    """Compose LE courrier d'un médecin : tous ses patients en attente, tous leurs points,
    et la demande de numéro ADELI s'il manque (§6.3, §7 règle 5, annexe G).

    ``etablissements`` : à la demande de qui les bilans sont faits (« à la demande de… »).
    Les patients sont triés par référence (« NOM Prénom »), ordre stable ; les actes
    réalisés d'abord (``phrase_regularisation``, ordonnance datée du jour où le médecin la
    rédige), puis ceux à venir (``phrase_nouvelle_ordonnance`` ; par défaut, elle aussi
    « une ordonnance de régularisation », décision D114, sans aucune date imposée).
    Un point sans rien à demander (``a_demander`` faux) est écarté.
    Lève ``RienADemander`` s'il ne reste ni point ni ADELI à demander.
    """
    if not isinstance(modele, ModeleCourrier):
        raise TypeError("modele doit être un ModeleCourrier")
    _exiger_booleen(adeli_manquant, "adeli_manquant")
    _exiger_texte(canal_reponse, "canal_reponse")
    _exiger_texte(signature, "signature")
    if not isinstance(points, tuple) or not all(isinstance(p, PointPatient) for p in points):
        raise TypeError("points doit être un tuple de PointPatient")
    if not isinstance(etablissements, tuple):
        raise TypeError("etablissements doit être un tuple de textes")
    for etablissement in etablissements:
        _exiger_texte(etablissement, "etablissements")

    retenus = sorted((p for p in points if a_demander(p)), key=lambda p: p.reference_patient.casefold())
    if not retenus and not adeli_manquant:
        raise RienADemander("aucun point à demander et numéro ADELI connu")
    if retenus and not etablissements:
        raise ValueError("etablissements est vide : le courrier doit dire à la demande de qui")

    noms_etablissements = _liste(list(dict.fromkeys(e.strip() for e in etablissements)), modele)
    realises = [p for p in retenus if p.date_acte is not None]
    a_venir = [p for p in retenus if p.date_acte is None]

    paragraphes = [modele.appel]
    if realises:
        paragraphes += _section(
            modele.introduction_actes_realises,
            modele.phrase_regularisation,
            noms_etablissements,
            realises,
            modele,
        )
    if a_venir:
        paragraphes += _section(
            modele.introduction_actes_a_venir,
            modele.phrase_nouvelle_ordonnance,
            noms_etablissements,
            a_venir,
            modele,
        )
    if adeli_manquant:
        paragraphes.append(modele.demande_adeli if retenus else modele.demande_adeli_seule)
    paragraphes.append(modele.gabarit_reponse.format(canal=canal_reponse))
    paragraphes.append(modele.remerciements)
    paragraphes.append(modele.gabarit_signature.format(signature=signature))

    return Courrier(
        objet=modele.objet if retenus else modele.objet_adeli_seul,
        corps="\n\n".join(paragraphes),
        patients=tuple(p.reference_patient for p in realises + a_venir),
    )


def regrouper_par_medecin(
    elements: Iterable[tuple[Hashable, PointPatient]],
) -> dict[Hashable, tuple[PointPatient, ...]]:
    """Regroupe les points par médecin : un seul courrier par médecin (§7 règle 5).

    L'ordre d'arrivée est conservé, médecins comme points.
    """
    groupes: dict[Hashable, list[PointPatient]] = {}
    for element in elements:
        if not isinstance(element, tuple) or len(element) != 2:
            raise TypeError("chaque élément doit être un couple (médecin, PointPatient)")
        medecin, point = element
        if not isinstance(point, PointPatient):
            raise TypeError("chaque élément doit être un couple (médecin, PointPatient)")
        groupes.setdefault(medecin, []).append(point)
    return {medecin: tuple(liste) for medecin, liste in groupes.items()}


# --- Canal d'envoi -----------------------------------------------------------------------


class CanalMedecin(Enum):
    """Canaux vers un médecin (§6.1 Contact, §6.3 Envoi)."""

    APICRYPT = "apicrypt"
    EMAIL = "email"
    MSSANTE = "mssante"
    COURRIER = "courrier"


def choisir_canal(
    *,
    canal_prefere: CanalMedecin | None,
    adresses_disponibles: frozenset[CanalMedecin],
    ordre_par_defaut: tuple[CanalMedecin, ...],
) -> CanalMedecin | None:
    """Canal du courrier (§6.3 Envoi) : le canal préféré s'il est joignable, sinon le
    premier canal disponible de ``ordre_par_defaut``.

    None : aucun canal ; l'application cherche alors une adresse dans l'Annuaire Santé,
    puis crée une tâche d'appel au secrétariat (§6.3, §6.11).
    """
    if canal_prefere is not None and not isinstance(canal_prefere, CanalMedecin):
        raise TypeError("canal_prefere doit être un CanalMedecin ou None")
    if not isinstance(adresses_disponibles, frozenset) or not all(
        isinstance(c, CanalMedecin) for c in adresses_disponibles
    ):
        raise TypeError("adresses_disponibles doit être un frozenset de CanalMedecin")
    if not isinstance(ordre_par_defaut, tuple) or not all(
        isinstance(c, CanalMedecin) for c in ordre_par_defaut
    ):
        raise TypeError("ordre_par_defaut doit être un tuple de CanalMedecin")
    if len(set(ordre_par_defaut)) != len(ordre_par_defaut):
        raise ValueError("un canal figure deux fois dans ordre_par_defaut")
    if canal_prefere is not None and canal_prefere in adresses_disponibles:
        return canal_prefere
    for canal in ordre_par_defaut:
        if canal in adresses_disponibles:
            return canal
    return None


# --- Suivi de la demande -----------------------------------------------------------------


class StatutDemande(Enum):
    """Statuts d'une demande au médecin (§6.3 Suivi)."""

    A_ENVOYER = "a_envoyer"
    ENVOYEE = "envoyee"
    RELANCEE = "relancee"
    ORDONNANCE_RECUE = "ordonnance_recue"
    SANS_REPONSE = "sans_reponse"


class ActionDemande(Enum):
    """Ce que l'application propose pour une demande à une date donnée."""

    RIEN = "rien"
    ENVOYER = "envoyer"
    RELANCER = "relancer"
    PROPOSER_FACTURE_TOTALE = "proposer_facture_totale"


@dataclass(frozen=True)
class DelaisMedecin:
    """Délais d'attente du médecin, en jours depuis le premier envoi (§6.3 Suivi, §14)."""

    relance_jours: int
    bascule_jours: int

    def __post_init__(self) -> None:
        _exiger_entier(self.relance_jours, "relance_jours", minimum=1)
        _exiger_entier(self.bascule_jours, "bascule_jours", minimum=1)
        if self.bascule_jours <= self.relance_jours:
            raise ValueError("bascule_jours doit être strictement supérieur à relance_jours")


@dataclass(frozen=True)
class FaitsDemande:
    """État d'une demande : premier envoi, relance éventuelle, réponse reçue."""

    date_envoi: date | None
    date_relance: date | None
    reponse_recue: bool

    def __post_init__(self) -> None:
        _exiger_date_ou_rien(self.date_envoi, "date_envoi")
        _exiger_date_ou_rien(self.date_relance, "date_relance")
        _exiger_booleen(self.reponse_recue, "reponse_recue")
        if self.date_relance is not None:
            if self.date_envoi is None:
                raise ValueError("demande relancée sans avoir été envoyée")
            if self.date_relance < self.date_envoi:
                raise ValueError("la relance est datée avant l'envoi")
        if self.reponse_recue and self.date_envoi is None:
            raise ValueError("réponse reçue à une demande non envoyée")


@dataclass(frozen=True)
class ResultatSuivi:
    """Statut, action proposée, et date à laquelle l'action est (ou sera) due."""

    statut: StatutDemande
    action: ActionDemande
    date_due: date | None


def suivi(faits: FaitsDemande, delais: DelaisMedecin, aujourd_hui: date) -> ResultatSuivi:
    """Suivi d'une demande au médecin à la date ``aujourd_hui`` (§6.3 Suivi).

    Réponse reçue → ORDONNANCE_RECUE. Non envoyée → A_ENVOYER. Sinon, à partir de
    envoi + ``bascule_jours`` → SANS_REPONSE et proposition de facture totale au payeur
    (l'application propose, elle ne bascule jamais seule) ; à partir de envoi +
    ``relance_jours`` sans relance → RELANCER.
    """
    if not isinstance(faits, FaitsDemande):
        raise TypeError("faits doit être un FaitsDemande")
    if not isinstance(delais, DelaisMedecin):
        raise TypeError("delais doit être un DelaisMedecin")
    _exiger_date(aujourd_hui, "aujourd_hui")

    if faits.reponse_recue:
        return ResultatSuivi(StatutDemande.ORDONNANCE_RECUE, ActionDemande.RIEN, None)
    if faits.date_envoi is None:
        return ResultatSuivi(StatutDemande.A_ENVOYER, ActionDemande.ENVOYER, None)
    if aujourd_hui < faits.date_envoi:
        raise ValueError("aujourd_hui est antérieur à l'envoi de la demande")

    date_bascule = faits.date_envoi + timedelta(days=delais.bascule_jours)
    # DÉCISION PROVISOIRE : la facture totale est proposée au second délai même si la
    # relance n'a pas été faite ; le brief ne lie pas les deux (§6.3 Suivi, §14).
    if aujourd_hui >= date_bascule:
        return ResultatSuivi(
            StatutDemande.SANS_REPONSE, ActionDemande.PROPOSER_FACTURE_TOTALE, date_bascule
        )
    if faits.date_relance is not None:
        return ResultatSuivi(StatutDemande.RELANCEE, ActionDemande.RIEN, date_bascule)
    date_relance = faits.date_envoi + timedelta(days=delais.relance_jours)
    if aujourd_hui >= date_relance:
        return ResultatSuivi(StatutDemande.ENVOYEE, ActionDemande.RELANCER, date_relance)
    return ResultatSuivi(StatutDemande.ENVOYEE, ActionDemande.RIEN, date_relance)

