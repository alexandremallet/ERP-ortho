"""Rapprochement bancaire : propositions à valider (brief §6.6, §7 « Rapprochement »).

Rien n'est jamais rapproché ici : chaque fonction rend des propositions que
l'utilisatrice valide. Les motifs qui désignent un virement de l'Assurance Maladie et
la borne de l'algorithme de combinaison arrivent dans ``ParametresRapprochement``.
"""

import unicodedata
from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from itertools import combinations

from regles.argent import CENTIME, ZERO, exiger_decimal


class TypeDebiteur(Enum):
    """Débiteur d'une créance (§6.6, §8 Creance)."""

    CPAM = "cpam"
    PAYEUR = "payeur"
    ETABLISSEMENT = "etablissement"


@dataclass(frozen=True)
class LigneReleve:
    """Ligne du relevé bancaire ; ``montant`` positif = encaissement."""

    identifiant: Hashable
    date: date
    libelle: str
    montant: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.date, date):
            raise TypeError("date doit être une date")
        if not isinstance(self.libelle, str):
            raise TypeError("libelle doit être un texte")
        exiger_decimal(self.montant, "montant")


@dataclass(frozen=True)
class CreanceOuverte:
    """Créance encore ouverte ; ``date`` sert à l'ancienneté.

    ``noms_etablissement`` : noms sous lesquels l'établissement débiteur peut figurer
    dans le libellé d'un virement (entité facturée, lieu…) ; vide pour une autre créance.
    """

    identifiant: Hashable
    debiteur: TypeDebiteur
    solde: Decimal
    date: date
    nom_patient: str = ""
    nom_payeur: str = ""
    numero_facture: str = ""
    noms_etablissement: tuple[str, ...] = ()
    # Qui doit payer (contact payeur ou établissement), pour regrouper plusieurs factures
    # d'un même débiteur (``candidats_ligne``) ; None si inconnu. Ajout de l'assistant.
    cle_payeur: Hashable | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.debiteur, TypeDebiteur):
            raise TypeError("debiteur doit être un TypeDebiteur")
        exiger_decimal(self.solde, "solde")
        if not isinstance(self.date, date):
            raise TypeError("date doit être une date")
        for nom in ("nom_patient", "nom_payeur", "numero_facture"):
            if not isinstance(getattr(self, nom), str):
                raise TypeError(f"{nom} doit être un texte")
        if not isinstance(self.noms_etablissement, tuple) or not all(
            isinstance(n, str) for n in self.noms_etablissement
        ):
            raise TypeError("noms_etablissement doit être un tuple de textes")


@dataclass(frozen=True)
class RemiseOuverte:
    """Remise de chèques déposée, pas encore rapprochée (§7 Rapprochement, règle 3)."""

    identifiant: Hashable
    date: date
    total: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.date, date):
            raise TypeError("date doit être une date")
        exiger_decimal(self.total, "total")


@dataclass(frozen=True)
class ParametresRapprochement:
    """``motifs_cpam`` : fragments de libellé d'un virement de l'Assurance Maladie.

    ``max_creances_combinaison`` : nombre de créances CPAM candidates, les plus
    anciennes, au-delà duquel la recherche de combinaison ne regarde pas.
    """

    motifs_cpam: tuple[str, ...]
    max_creances_combinaison: int

    def __post_init__(self) -> None:
        if not isinstance(self.motifs_cpam, tuple):
            raise TypeError("motifs_cpam doit être un tuple de textes")
        for motif in self.motifs_cpam:
            if not isinstance(motif, str) or not normaliser_libelle(motif):
                raise ValueError("chaque motif CPAM doit être un texte non vide")
        borne = self.max_creances_combinaison
        if isinstance(borne, bool) or not isinstance(borne, int):
            raise TypeError("max_creances_combinaison doit être un entier")
        if borne < 1:
            raise ValueError("max_creances_combinaison doit valoir au moins 1")


class TypeProposition(Enum):
    """Les sortes de rapprochement proposé (§7 Rapprochement, règles 1 à 3).

    ``FACTURE_ENTIERE`` : règle 1 appliquée à une facture qui porte plusieurs créances
    (une par acte) : le payeur paie la facture, pas l'acte.
    """

    DIRECTE = "directe"
    FACTURE_ENTIERE = "facture_entiere"
    CPAM_GROUPEE = "cpam_groupee"
    REMISE_CHEQUES = "remise_cheques"


@dataclass(frozen=True)
class Proposition:
    """Rapprochement proposé, à valider. Explication sans nom de patient."""

    type: TypeProposition
    creances: tuple[Hashable, ...]
    remise: Hashable | None
    explication: str


_LIGATURES = str.maketrans({"œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE"})


def normaliser_libelle(texte: str) -> str:
    """Sans accent, sans casse, ponctuation réduite à des espaces, espaces simples."""
    if not isinstance(texte, str):
        raise TypeError("texte doit être un texte")
    decompose = unicodedata.normalize("NFKD", texte.translate(_LIGATURES))
    sans_accent = "".join(c for c in decompose if not unicodedata.combining(c))
    alphanumerique = "".join(c if c.isalnum() else " " for c in sans_accent.casefold())
    return " ".join(alphanumerique.split())


def _contient_mots(libelle_normalise: str, fragment: str) -> bool:
    """Vrai si ``fragment`` figure dans le libellé en mots entiers ; vide → jamais."""
    fragment = normaliser_libelle(fragment)
    if not fragment:
        return False
    return f" {fragment} " in f" {libelle_normalise} "


def _contient_numero(libelle_normalise: str, numero: str) -> bool:
    """Numéro de facture en mots entiers, ou sous sa forme compacte (« 20260042 »)."""
    if _contient_mots(libelle_normalise, numero):
        return True
    compact = normaliser_libelle(numero).replace(" ", "")
    return bool(compact) and compact in libelle_normalise.split()


def _en_centimes(montant: Decimal, nom: str) -> int:
    montant = exiger_decimal(montant, nom)
    if montant != montant.quantize(CENTIME):
        raise ValueError(f"{nom} a plus de deux décimales")
    return int(montant * 100)


def _par_anciennete(creances: Iterable[CreanceOuverte]) -> list[CreanceOuverte]:
    """Plus anciennes d'abord ; à date égale, l'ordre reçu (tri stable)."""
    return sorted(creances, key=lambda c: c.date)


# Ordre de préférence des critères d'une correspondance directe : le numéro de
# facture est le plus sûr, le nom du payeur (ou de l'établissement débiteur) le moins.
_CRITERES_DIRECTS = (
    ("numero_facture", "numéro de facture"),
    ("nom_patient", "nom du patient"),
    ("nom_payeur", "nom du payeur"),
    ("noms_etablissement", "nom de l'établissement"),
)

# Débiteurs dont les créances se regroupent par facture ; les créances CPAM ont leur
# propre règle (combinaison, §7 Rapprochement règle 2).
_DEBITEURS_FACTURES = (TypeDebiteur.PAYEUR, TypeDebiteur.ETABLISSEMENT)


def _critere_rempli(libelle_normalise: str, creance: CreanceOuverte, champ: str) -> bool:
    valeur = getattr(creance, champ)
    if champ == "numero_facture":
        return _contient_numero(libelle_normalise, valeur)
    if champ == "noms_etablissement":
        return any(_contient_mots(libelle_normalise, nom) for nom in valeur)
    return _contient_mots(libelle_normalise, valeur)


def _meilleur_critere(
    libelle_normalise: str, creances: Iterable[CreanceOuverte]
) -> tuple[int, str] | None:
    """Rang et intitulé du meilleur critère rempli par l'une des créances, ou None."""
    creances = list(creances)
    for rang, (champ, intitule) in enumerate(_CRITERES_DIRECTS):
        if any(_critere_rempli(libelle_normalise, c, champ) for c in creances):
            return rang, intitule
    return None


def _propositions_directes(
    ligne: LigneReleve, creances: list[CreanceOuverte]
) -> list[tuple[int, int, Proposition]]:
    """Règle 1, une créance : (rang du critère, position de la créance, proposition)."""
    libelle = normaliser_libelle(ligne.libelle)
    trouvees: list[tuple[int, int, Proposition]] = []
    for position, creance in enumerate(creances):
        if creance.solde <= 0 or creance.solde != ligne.montant:
            continue
        critere = _meilleur_critere(libelle, (creance,))
        if critere is not None:
            rang, intitule = critere
            explication = f"Même montant que la créance ; {intitule} dans le libellé"
            trouvees.append(
                (
                    rang,
                    position,
                    Proposition(
                        TypeProposition.DIRECTE, (creance.identifiant,), None, explication
                    ),
                )
            )
    return trouvees


def _propositions_factures(
    ligne: LigneReleve, creances: list[CreanceOuverte]
) -> list[tuple[int, int, Proposition]]:
    """Règle 1, une facture entière : toutes les créances ouvertes (payeur ou
    établissement) d'un même numéro de facture, quand la somme de leurs soldes égale le
    montant de la ligne et que le libellé cite le numéro, ou le nom du patient, du payeur
    ou de l'établissement de l'une d'elles.

    Une facture réduite à une seule créance ouverte relève de la correspondance directe.
    Somme différente (paiement partiel) : rien, la répartition reste manuelle (règle 4).
    Rend (rang du critère, position de la première créance, proposition).
    """
    libelle = normaliser_libelle(ligne.libelle)
    groupes: dict[str, list[tuple[int, CreanceOuverte]]] = {}
    for position, creance in enumerate(creances):
        if (
            creance.debiteur in _DEBITEURS_FACTURES
            and creance.solde > 0
            and creance.numero_facture.strip()
        ):
            groupes.setdefault(creance.numero_facture, []).append((position, creance))
    trouvees: list[tuple[int, int, Proposition]] = []
    for numero, membres in groupes.items():
        if len(membres) < 2:
            continue
        if sum((c.solde for _, c in membres), ZERO) != ligne.montant:
            continue
        critere = _meilleur_critere(libelle, (c for _, c in membres))
        if critere is None:
            continue
        rang, intitule = critere
        explication = f"Même montant que la facture n° {numero} ; {intitule} dans le libellé"
        trouvees.append(
            (
                rang,
                membres[0][0],
                Proposition(
                    TypeProposition.FACTURE_ENTIERE,
                    tuple(c.identifiant for _, c in membres),
                    None,
                    explication,
                ),
            )
        )
    return trouvees


def _combinaison_la_plus_ancienne(
    montants_centimes: list[int], cible: int
) -> list[int] | None:
    """Indices d'une combinaison de somme ``cible``, la plus ancienne possible.

    Les montants sont classés du plus ancien au plus récent. Parmi toutes les
    combinaisons exactes, on retient celle qui inclut la plus ancienne créance
    possible, puis, à égalité, la suivante, etc. (ordre lexicographique sur
    l'ancienneté) : déterministe, « les plus anciennes d'abord » (§7 règle 2).

    Programmation dynamique sur la somme : ``atteignables[i]`` est un ensemble de
    bits des sommes réalisables avec les montants ``i`` et suivants, borné à ``cible``.
    """
    n = len(montants_centimes)
    masque = (1 << (cible + 1)) - 1
    atteignables = [0] * (n + 1)
    atteignables[n] = 1  # somme nulle
    for i in range(n - 1, -1, -1):
        atteignables[i] = (
            atteignables[i + 1] | (atteignables[i + 1] << montants_centimes[i])
        ) & masque
    if not (atteignables[0] >> cible) & 1:
        return None
    retenus = []
    reste = cible
    for i, montant in enumerate(montants_centimes):
        if reste == 0:
            break
        if montant <= reste and (atteignables[i + 1] >> (reste - montant)) & 1:
            retenus.append(i)
            reste -= montant
    return retenus


def _proposition_cpam(
    ligne: LigneReleve, creances: list[CreanceOuverte], parametres: ParametresRapprochement
) -> Proposition | None:
    libelle = normaliser_libelle(ligne.libelle)
    if not any(_contient_mots(libelle, motif) for motif in parametres.motifs_cpam):
        return None
    candidates = _par_anciennete(
        c for c in creances if c.debiteur is TypeDebiteur.CPAM and c.solde > 0
    )[: parametres.max_creances_combinaison]
    if not candidates:
        return None
    cible = _en_centimes(ligne.montant, "montant de la ligne")
    montants = [_en_centimes(c.solde, "solde") for c in candidates]
    indices = _combinaison_la_plus_ancienne(montants, cible)
    if not indices:
        return None
    retenues = tuple(candidates[i].identifiant for i in indices)
    explication = (
        f"Virement de l'Assurance Maladie : {len(retenues)} créance(s) CPAM dont la somme "
        "égale le montant, les plus anciennes d'abord"
    )
    return Proposition(TypeProposition.CPAM_GROUPEE, retenues, None, explication)


def proposer(
    ligne: LigneReleve,
    creances: Iterable[CreanceOuverte],
    remises: Iterable[RemiseOuverte],
    parametres: ParametresRapprochement,
) -> tuple[Proposition, ...]:
    """Propositions de rapprochement d'une ligne du relevé, la meilleure d'abord (§7).

    1. Correspondances directes : même montant qu'une créance, ou que la somme des
       créances d'une même facture (facture entière), et libellé citant le numéro de
       facture, le nom du patient, celui du payeur ou de l'établissement, en mots
       entiers. Classées par critère (numéro d'abord, puis noms), puis dans l'ordre des
       créances reçues.
    2. Virement CPAM : combinaison de créances CPAM ouvertes de même somme.
    3. Remise de chèques : même montant que le total d'une remise ouverte.
    Une même liste de créances n'est proposée qu'une fois. Tuple vide : la ligne va
    dans la file « à expliquer » (règle 5). Un montant négatif ou nul ne produit
    jamais de proposition.
    """
    creances = list(creances)
    remises = list(remises)
    if exiger_decimal(ligne.montant, "montant") <= 0:
        return ()

    classees = _propositions_directes(ligne, creances) + _propositions_factures(ligne, creances)
    classees.sort(key=lambda t: (t[0], t[1]))
    propositions: list[Proposition] = []
    for _, _, proposition in classees:
        if all(p.creances != proposition.creances for p in propositions):
            propositions.append(proposition)

    cpam = _proposition_cpam(ligne, creances, parametres)
    if cpam is not None and all(p.creances != cpam.creances for p in propositions):
        propositions.append(cpam)

    for remise in sorted(remises, key=lambda r: r.date):
        if remise.total > 0 and remise.total == ligne.montant:
            propositions.append(
                Proposition(
                    TypeProposition.REMISE_CHEQUES,
                    (),
                    remise.identifiant,
                    "Même montant que le total de la remise de chèques",
                )
            )
    return tuple(propositions)


@dataclass(frozen=True)
class Repartition:
    """Imputation d'un paiement : montant affecté à chaque créance, et trop-perçu."""

    allocations: tuple[tuple[Hashable, Decimal], ...]
    trop_percu: Decimal


def repartir_paiement(
    montant: Decimal, creances_ordonnees: Iterable[CreanceOuverte]
) -> Repartition:
    """Impute ``montant`` sur les créances dans l'ordre donné (§7 Rapprochement, règle 4).

    Chaque créance reçoit au plus son solde ; une créance partiellement payée garde le
    reste ouvert ; l'excédent devient un trop-perçu à traiter.
    """
    reste = exiger_decimal(montant, "montant")
    if reste < 0:
        raise ValueError("montant ne peut pas être négatif")
    allocations = []
    for creance in creances_ordonnees:
        if reste <= 0:
            break
        if creance.solde <= 0:
            continue
        impute = min(reste, creance.solde)
        allocations.append((creance.identifiant, impute))
        reste -= impute
    return Repartition(tuple(allocations), reste if reste > 0 else ZERO)


# --- Candidats d'une ligne sans proposition (assistant) -----------------------------------
#
# Une ligne du relevé restée sans proposition des règles ci-dessus tombe dans la file « à
# expliquer ». Pour aider l'utilisatrice, l'assistant (un modèle de langage) lit son
# libellé et choisit parmi une COURTE liste de factures plausibles, préparée ici sans
# aucune intelligence : montant égal, somme de deux ou trois factures d'un même débiteur,
# ou montant inférieur au reste dû (paiement partiel). Rien n'est rapproché ici.


class SorteCandidat(Enum):
    MONTANT_EGAL = "montant_egal"
    SOMME = "somme"
    PARTIEL = "partiel"


_RANG_SORTE = {SorteCandidat.MONTANT_EGAL: 0, SorteCandidat.SOMME: 1, SorteCandidat.PARTIEL: 2}


@dataclass(frozen=True)
class Candidat:
    """Facture (ou créance sans facture) que la ligne pourrait payer.

    ``creances`` : identifiants des créances visées (toutes les créances ouvertes d'une
    facture, ou de deux ou trois factures pour une somme), plus anciennes d'abord.
    ``total`` : reste dû de ces créances ; ``ecart`` : total moins montant de la ligne
    (zéro, ou positif pour un paiement partiel). ``indices`` : nombre de noms ou de numéros
    de facture des créances qui figurent dans le libellé (en mots entiers).
    """

    sorte: SorteCandidat
    creances: tuple[Hashable, ...]
    total: Decimal
    ecart: Decimal
    indices: int


@dataclass(frozen=True)
class _Unite:
    """Une facture (ses créances ouvertes) ou une créance sans facture."""

    creances: tuple[CreanceOuverte, ...]
    solde: Decimal
    date: date
    position: int
    cle_payeur: Hashable | None


def _unites(creances: list[CreanceOuverte]) -> list[_Unite]:
    """Créances payeur ou établissement à solde positif, regroupées par facture. Les
    créances CPAM sont exclues : un virement de l'Assurance Maladie relève de la règle de
    combinaison (§7 Rapprochement, règle 2) et son libellé ne cite pas les patients."""
    groupes: dict[str, list[tuple[int, CreanceOuverte]]] = {}
    seules: list[tuple[int, CreanceOuverte]] = []
    for position, creance in enumerate(creances):
        if creance.debiteur not in _DEBITEURS_FACTURES or creance.solde <= 0:
            continue
        if creance.numero_facture.strip():
            groupes.setdefault(creance.numero_facture, []).append((position, creance))
        else:
            seules.append((position, creance))
    unites = []
    for membres in [*groupes.values(), *([s] for s in seules)]:
        liste = tuple(c for _, c in sorted(membres, key=lambda m: (m[1].date, m[0])))
        payeurs = {c.cle_payeur for c in liste}
        unites.append(_Unite(
            creances=liste,
            solde=sum((c.solde for c in liste), ZERO),
            date=min(c.date for c in liste),
            position=min(p for p, _ in membres),
            cle_payeur=payeurs.pop() if len(payeurs) == 1 else None,
        ))
    return unites


def _indices(libelle_normalise: str, creances: Iterable[CreanceOuverte]) -> int:
    """Nombre de noms (patient, payeur, établissement) et de numéros de facture distincts
    des créances qui figurent en mots entiers dans le libellé."""
    trouves = set()
    for creance in creances:
        for nom in (creance.nom_patient, creance.nom_payeur, *creance.noms_etablissement):
            if _contient_mots(libelle_normalise, nom):
                trouves.add(("nom", normaliser_libelle(nom)))
        if creance.numero_facture and _contient_numero(libelle_normalise, creance.numero_facture):
            trouves.add(("facture", creance.numero_facture))
    return len(trouves)


def contient_mots(texte: str, fragment: str) -> bool:
    """Vrai si ``fragment`` figure dans ``texte`` en mots entiers, sans tenir compte des
    accents, de la casse ni de la ponctuation (« Dupond-J.P. » contient « dupond j p »)."""
    return _contient_mots(normaliser_libelle(texte), fragment)


def contient_numero(texte: str, numero: str) -> bool:
    """Numéro de facture en mots entiers dans ``texte``, ou sous sa forme compacte
    (« 20260012 » pour « 2026-0012 »)."""
    return _contient_numero(normaliser_libelle(texte), numero)


def candidats_ligne(
    ligne: LigneReleve,
    creances: Iterable[CreanceOuverte],
    *,
    maximum: int = 8,
    taille_somme_max: int = 3,
    factures_par_payeur_max: int = 12,
) -> tuple[Candidat, ...]:
    """Liste courte de factures plausibles pour une ligne d'encaissement, la plus
    vraisemblable d'abord ; vide pour un débit ou si rien ne s'en approche.

    1. Montant égal au reste dû d'une facture (ou d'une créance sans facture).
    2. Somme : deux à ``taille_somme_max`` factures d'un même débiteur (``cle_payeur``)
       dont les restes dus font le montant (les ``factures_par_payeur_max`` plus
       anciennes de chaque débiteur sont examinées).
    3. Paiement partiel : montant de la ligne inférieur au reste dû.
       # DÉCISION PROVISOIRE : aucun plancher (un virement de 10 € sur une facture de
       # 88,37 € reste un candidat) ; l'écart le plus faible passe d'abord.

    Classement : d'abord les candidats dont un nom ou un numéro figure dans le libellé,
    puis par sorte (égal, somme, partiel), par écart, par ancienneté. Au plus ``maximum``.
    """
    if maximum < 1 or taille_somme_max < 2 or factures_par_payeur_max < 2:
        raise ValueError("maximum ≥ 1, taille_somme_max ≥ 2, factures_par_payeur_max ≥ 2")
    montant = exiger_decimal(ligne.montant, "montant")
    if montant <= 0:
        return ()
    libelle = normaliser_libelle(ligne.libelle)
    unites = _unites(list(creances))
    trouves: list[tuple[tuple, Candidat]] = []

    def ajouter(sorte: SorteCandidat, membres: tuple[_Unite, ...]) -> None:
        toutes = tuple(c for u in membres for c in u.creances)
        total = sum((u.solde for u in membres), ZERO)
        candidat = Candidat(sorte, tuple(c.identifiant for c in toutes), total,
                            total - montant, _indices(libelle, toutes))
        cle_tri = (candidat.indices == 0, _RANG_SORTE[sorte], candidat.ecart,
                   min(u.date for u in membres), min(u.position for u in membres))
        trouves.append((cle_tri, candidat))

    for unite in unites:
        if unite.solde == montant:
            ajouter(SorteCandidat.MONTANT_EGAL, (unite,))
        elif unite.solde > montant:
            ajouter(SorteCandidat.PARTIEL, (unite,))

    par_payeur: dict[Hashable, list[_Unite]] = {}
    for unite in unites:
        if unite.cle_payeur is not None and unite.solde < montant:
            par_payeur.setdefault(unite.cle_payeur, []).append(unite)
    for membres in par_payeur.values():
        membres = sorted(membres, key=lambda u: (u.date, u.position))[:factures_par_payeur_max]
        for taille in range(2, taille_somme_max + 1):
            for combinaison in combinations(membres, taille):
                if sum((u.solde for u in combinaison), ZERO) == montant:
                    ajouter(SorteCandidat.SOMME, combinaison)

    trouves.sort(key=lambda t: t[0])
    return tuple(c for _, c in trouves[:maximum])
