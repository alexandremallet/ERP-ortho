"""Rapprochement bancaire : propositions, validation, rapprochement manuel (brief §6.6,
§7 « Rapprochement »).

Rien n'est rapproché sans validation : ``propositions`` et ``propositions_en_attente``
ne font que lire ; seules ``valider``, ``rapprocher_manuellement`` et
``rapprocher_remise`` écrivent, à la demande de l'utilisatrice. Les règles de
proposition et de répartition sont dans ``regles.rapprochement`` : ce module leur
fournit les faits (créances ouvertes, remises non rapprochées) et stocke le résultat.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction

from apps.facturation.models import Creance, Debiteur, StatutFacture
from apps.socle.journal import tracer
from regles import rapprochement as regles

from . import operations, soldes
from .models import (
    LigneReleve,
    ModePaiement,
    Paiement,
    ParametresPaiements,
    RemiseCheques,
    StatutLigne,
)
from .operations import EtatInvalide, MontantInvalide

ZERO = Decimal("0.00")
STATUTS_RAPPROCHABLES = (StatutLigne.A_RAPPROCHER, StatutLigne.A_EXPLIQUER)
TYPE_DIRECTE = regles.TypeProposition.DIRECTE.value
TYPE_FACTURE = regles.TypeProposition.FACTURE_ENTIERE.value
TYPE_CPAM = regles.TypeProposition.CPAM_GROUPEE.value
TYPE_REMISE = regles.TypeProposition.REMISE_CHEQUES.value


@dataclass(frozen=True)
class PropositionAffichable:
    """Proposition prête à afficher et à valider.

    ``type`` : « directe », « facture_entiere » (toutes les créances ouvertes d'une
    facture qui porte plusieurs actes), « cpam_groupee » ou « remise_cheques ».
    ``creances`` : objets ``Creance`` dans l'ordre de la règle ; ``remise`` :
    ``RemiseCheques`` ou None. ``explication`` ne cite aucun nom (seulement, pour une
    facture entière, son numéro). ``total`` : somme rapprochée (= montant de la ligne).
    ``factures`` : factures émises concernées, sans doublon.
    """

    ligne: LigneReleve
    type: str
    creances: tuple[Creance, ...]
    remise: RemiseCheques | None
    explication: str
    total: Decimal
    factures: tuple = field(default=())

    @property
    def facture(self):
        """La facture d'une proposition « facture entière » (ou de toute proposition qui
        n'en concerne qu'une), sinon None."""
        return self.factures[0] if len(self.factures) == 1 else None

    @property
    def identifiant(self) -> str:
        """Jeton stable pour un formulaire : « directe:12 », « cpam_groupee:3,4 », « remise_cheques:7 »."""
        if self.remise is not None:
            return f"{self.type}:{self.remise.pk}"
        return f"{self.type}:{','.join(str(c.pk) for c in self.creances)}"


# --- Faits ---------------------------------------------------------------------------


def _numero_facture(creance: Creance) -> str:
    facture = creance.facture
    if facture is None or facture.statut in (StatutFacture.BROUILLON, StatutFacture.ANNULEE):
        return ""
    return facture.numero


def _noms_etablissement(creance: Creance) -> tuple[str, ...]:
    """Noms sous lesquels l'établissement débiteur peut signer son virement.

    # DÉCISION PROVISOIRE : nom de l'entité facturée, puis nom d'affichage et nom simple
    # du lieu (celui de la facture, sinon celui de la visite de l'acte), chacun cherché
    # en mots entiers ; la règle exige en plus le même montant.
    """
    if creance.debiteur != Debiteur.ETABLISSEMENT:
        return ()
    facture = creance.facture if creance.facture_id else None
    entite = facture.entite if facture is not None and facture.entite_id else None
    lieu = facture.lieu if facture is not None and facture.lieu_id else None
    if lieu is None and entite is not None:
        lieu = entite.lieu
    if lieu is None and creance.acte_id and creance.acte.visite_id:
        lieu = creance.acte.visite.lieu
    noms = [entite.nom if entite is not None else ""]
    if lieu is not None:
        noms += [lieu.nom_affichage, lieu.nom_simple]
    return tuple(dict.fromkeys(n.strip() for n in noms if n and n.strip()))


def _fait_creance(creance: Creance) -> regles.CreanceOuverte:
    # DÉCISION PROVISOIRE : on cherche dans le libellé le NOM de famille du patient et
    # celui du payeur (sans le prénom), l'ordre « nom prénom » des libellés bancaires
    # variant d'une banque à l'autre ; la règle exige en plus le même montant.
    return regles.CreanceOuverte(
        identifiant=creance.pk,
        debiteur=regles.TypeDebiteur(creance.debiteur),
        solde=Decimal(creance.solde),
        date=creance.date_origine,
        nom_patient=creance.patient.nom if creance.patient_id else "",
        nom_payeur=creance.payeur.nom if creance.payeur_id else "",
        numero_facture=_numero_facture(creance),
        noms_etablissement=_noms_etablissement(creance),
        cle_payeur=_cle_payeur(creance),
    )


def _cle_payeur(creance: Creance) -> str | None:
    """Qui doit payer : « c<contact> » pour un payeur, « e<entité> » ou « l<lieu> » pour un
    établissement (regroupement de plusieurs factures d'un même débiteur, assistant)."""
    if creance.debiteur == Debiteur.PAYEUR:
        return f"c{creance.payeur_id}" if creance.payeur_id else None
    if creance.debiteur == Debiteur.ETABLISSEMENT:
        facture = creance.facture if creance.facture_id else None
        if facture is not None and facture.entite_id:
            return f"e{facture.entite_id}"
        if facture is not None and facture.lieu_id:
            return f"l{facture.lieu_id}"
        if creance.acte_id and creance.acte.visite_id:
            return f"l{creance.acte.visite.lieu_id}"
    return None


@dataclass
class _Faits:
    creances: dict[int, Creance]
    faits: list[regles.CreanceOuverte]
    remises: dict[int, RemiseCheques]
    faits_remises: list[regles.RemiseOuverte]
    parametres: regles.ParametresRapprochement


def remises_ouvertes():
    """Remises de chèques pas encore rapprochées d'une ligne du relevé."""
    return RemiseCheques.objects.filter(ligne_releve__isnull=True).order_by("date", "pk")


def _faits() -> _Faits:
    ouvertes = soldes.creances_ouvertes().select_related(
        "facture__entite__lieu", "facture__lieu", "acte__visite__lieu")
    creances = {c.pk: c for c in ouvertes if Decimal(c.solde) > 0}
    remises = {}
    faits_remises = []
    for remise in remises_ouvertes():
        total = remise.total
        if total > 0:
            remises[remise.pk] = remise
            faits_remises.append(regles.RemiseOuverte(remise.pk, remise.date, total))
    return _Faits(
        creances=creances,
        faits=[_fait_creance(c) for c in creances.values()],
        remises=remises,
        faits_remises=faits_remises,
        parametres=ParametresPaiements.charger().vers_parametres_rapprochement(),
    )


def _fait_ligne(ligne: LigneReleve) -> regles.LigneReleve:
    return regles.LigneReleve(ligne.pk, ligne.date, ligne.libelle, Decimal(ligne.montant))


def _affichables(ligne: LigneReleve, faits: _Faits) -> list[PropositionAffichable]:
    resultat = []
    for proposition in regles.proposer(_fait_ligne(ligne), faits.faits, faits.faits_remises,
                                       faits.parametres):
        creances = tuple(faits.creances[pk] for pk in proposition.creances)
        remise = faits.remises.get(proposition.remise) if proposition.remise is not None else None
        if remise is not None:
            total = remise.total
        else:
            total = sum((Decimal(c.solde) for c in creances), ZERO)
        factures = tuple(dict.fromkeys(c.facture for c in creances if _numero_facture(c)))
        resultat.append(PropositionAffichable(
            ligne=ligne, type=proposition.type.value, creances=creances, remise=remise,
            explication=proposition.explication, total=total, factures=factures,
        ))
    return resultat


def propositions(ligne: LigneReleve) -> list[PropositionAffichable]:
    """Propositions pour une ligne du relevé, la meilleure d'abord. Ne modifie rien."""
    ligne = LigneReleve.objects.get(pk=ligne.pk)
    if ligne.statut not in STATUTS_RAPPROCHABLES:
        return []
    return _affichables(ligne, _faits())


def lignes_a_rapprocher():
    return LigneReleve.objects.filter(statut=StatutLigne.A_RAPPROCHER).order_by("date", "pk")


def propositions_en_attente() -> dict[LigneReleve, list[PropositionAffichable]]:
    """Chaque ligne « à rapprocher » et ses propositions (liste vide : à expliquer)."""
    faits = _faits()
    return {ligne: _affichables(ligne, faits) for ligne in lignes_a_rapprocher()}


def lignes_a_expliquer() -> list[LigneReleve]:
    """File « à expliquer » (§7 Rapprochement, règle 5) : lignes classées à expliquer, et
    lignes à rapprocher pour lesquelles aucune correspondance n'est proposée."""
    sans_proposition = [ligne for ligne, props in propositions_en_attente().items() if not props]
    classees = list(LigneReleve.objects.filter(statut=StatutLigne.A_EXPLIQUER))
    return sorted(sans_proposition + classees, key=lambda l: (l.date, l.pk))


# --- Validation ------------------------------------------------------------------------


def _verrouiller_ligne(ligne: LigneReleve) -> LigneReleve:
    ligne = LigneReleve.objects.select_for_update().get(pk=ligne.pk)
    if ligne.statut not in STATUTS_RAPPROCHABLES:
        raise EtatInvalide(f"La ligne n°{ligne.pk} n'est pas à rapprocher.")
    if Decimal(ligne.montant) <= 0:
        raise EtatInvalide("Un débit ne se rapproche pas d'une créance.")
    return ligne


def _perimer_assistant(ligne: LigneReleve, utilisateur=None) -> None:
    """La ligne n'est plus à rapprocher : ce que l'assistant proposait pour elle est
    périmé, sa demande éventuelle annulée. Ne fait jamais échouer le rapprochement."""
    from . import ia

    ia.perimer(ligne, utilisateur)


def _marquer_rapprochee(ligne: LigneReleve, note: str = "", utilisateur=None) -> None:
    ligne.statut = StatutLigne.RAPPROCHEE
    if note:
        ligne.note = note
    ligne.save(update_fields=["statut", "note", "modifie_le"])
    _perimer_assistant(ligne, utilisateur)


def valider(ligne: LigneReleve, proposition: PropositionAffichable | list,
            utilisateur, *, origine: str = "manuelle") -> Paiement | RemiseCheques:
    """Valide un rapprochement complet : la ligne solde exactement les créances choisies.

    ``proposition`` : une ``PropositionAffichable`` (rendue par ``propositions``) ou une
    liste de créances (``origine`` : « manuelle », ou « assistant » pour une proposition
    de l'assistant acceptée, noté au journal). Les soldes sont relus : une proposition
    périmée est refusée. Rend
    le ``Paiement`` créé ; pour une proposition de remise de chèques, délègue à
    ``rapprocher_remise`` et rend la remise. Pour un paiement partiel ou un trop-perçu,
    utiliser ``rapprocher_manuellement``.
    """
    if isinstance(proposition, PropositionAffichable):
        if proposition.ligne.pk != ligne.pk:
            raise EtatInvalide("Cette proposition concerne une autre ligne du relevé.")
        if proposition.remise is not None:
            return rapprocher_remise(ligne, proposition.remise, utilisateur)
        creances, type_ = list(proposition.creances), proposition.type
    else:
        creances, type_ = list(proposition), origine
    if not creances:
        raise EtatInvalide("Choisissez au moins une créance.")
    with transaction.atomic():
        ligne = _verrouiller_ligne(ligne)
        creances = operations.verrouiller_creances(creances)
        repartition = [(c, soldes.solde_creance(c)) for c in creances]
        if any(solde <= 0 for _, solde in repartition):
            raise EtatInvalide("Une créance choisie n'a plus de solde à encaisser.")
        total = sum((s for _, s in repartition), ZERO)
        if total != Decimal(ligne.montant):
            raise MontantInvalide(
                "La somme des soldes ne fait pas le montant de la ligne : rapprochez-la "
                "manuellement (paiement partiel ou trop-perçu)."
            )
        mode = operations.mode_selon_creances(creances)
        paiement = operations.enregistrer_paiement(
            date=ligne.date, montant=Decimal(ligne.montant), mode=mode, repartition=repartition,
            utilisateur=utilisateur, payeur_id=operations.payeur_commun(creances),
            ligne_releve=ligne, action="rapprochement_valide",
        )
        _marquer_rapprochee(ligne, utilisateur=utilisateur)
        tracer("ligne_rapprochee", ligne, utilisateur=utilisateur, paiement=paiement.pk,
               type=type_, montant=ligne.montant)
    return paiement


def rapprocher_manuellement(ligne: LigneReleve, repartition, utilisateur, *, note: str = "",
                            payeur=None) -> Paiement:
    """Rapprochement réparti à la main (§7 Rapprochement, règle 4).

    ``repartition`` : liste ``(creance, montant)``. Chaque montant est > 0 et ≤ solde de
    sa créance ; le total ≤ montant de la ligne. Une créance partiellement payée reste
    ouverte pour son solde ; l'excédent de la ligne devient un trop-perçu avec une tâche
    (une répartition vide fait de toute la ligne un trop-perçu).
    """
    with transaction.atomic():
        ligne = _verrouiller_ligne(ligne)
        montant = Decimal(ligne.montant)
        paires = operations.controler_repartition(list(repartition), montant)
        creances = [c for c, _ in paires]
        payeur_id = payeur.pk if payeur is not None else operations.payeur_commun(creances)
        paiement = operations.enregistrer_paiement(
            date=ligne.date, montant=montant, mode=operations.mode_selon_creances(creances),
            repartition=paires, utilisateur=utilisateur, payeur_id=payeur_id,
            ligne_releve=ligne, note=note, action="rapprochement_manuel",
        )
        _marquer_rapprochee(ligne, utilisateur=utilisateur)
        tracer("ligne_rapprochee", ligne, utilisateur=utilisateur, paiement=paiement.pk,
               type="manuelle", montant=ligne.montant)
    return paiement


def rapprocher_remise(ligne: LigneReleve, remise: RemiseCheques, utilisateur) -> RemiseCheques:
    """Rapproche la ligne du relevé de la remise de chèques de même total (§7 règle 3)."""
    with transaction.atomic():
        ligne = _verrouiller_ligne(ligne)
        remise = RemiseCheques.objects.select_for_update().get(pk=remise.pk)
        if remise.ligne_releve_id is not None:
            raise EtatInvalide("Cette remise est déjà rapprochée.")
        total = remise.total
        if total <= 0:
            raise EtatInvalide("Cette remise ne contient aucun chèque.")
        if total != Decimal(ligne.montant):
            raise MontantInvalide("Le total de la remise ne fait pas le montant de la ligne.")
        remise.ligne_releve = ligne
        remise.save(update_fields=["ligne_releve", "modifie_le"])
        _marquer_rapprochee(ligne, utilisateur=utilisateur)
        tracer("remise_rapprochee", remise, utilisateur=utilisateur, ligne=ligne.pk, total=total)
    return remise


def _changer_statut(ligne: LigneReleve, statut: str, note: str, utilisateur, depuis) -> LigneReleve:
    with transaction.atomic():
        ligne = LigneReleve.objects.select_for_update().get(pk=ligne.pk)
        if ligne.statut not in depuis:
            raise EtatInvalide(f"La ligne n°{ligne.pk} ne peut pas passer à cet état.")
        ancien = ligne.statut
        ligne.statut = statut
        ligne.note = (note or "").strip()
        ligne.save(update_fields=["statut", "note", "modifie_le"])
        tracer("ligne_releve_statut", ligne, utilisateur=utilisateur, de=ancien, vers=statut)
        if statut not in STATUTS_RAPPROCHABLES:
            _perimer_assistant(ligne, utilisateur)
    return ligne


def classer_a_expliquer(ligne: LigneReleve, note: str = "", utilisateur=None) -> LigneReleve:
    """Range la ligne dans la file « à expliquer » (§7 Rapprochement, règle 5)."""
    return _changer_statut(ligne, StatutLigne.A_EXPLIQUER, note, utilisateur,
                           (StatutLigne.A_RAPPROCHER, StatutLigne.A_EXPLIQUER))


def ignorer(ligne: LigneReleve, note: str, utilisateur=None) -> LigneReleve:
    """Écarte la ligne du rapprochement (encaissement sans lien avec une créance), avec une note."""
    if not (note or "").strip():
        raise EtatInvalide("Une ligne ignorée porte une note qui explique pourquoi.")
    return _changer_statut(ligne, StatutLigne.IGNOREE, note, utilisateur,
                           (StatutLigne.A_RAPPROCHER, StatutLigne.A_EXPLIQUER))


def remettre_a_rapprocher(ligne: LigneReleve, utilisateur=None) -> LigneReleve:
    """Remet dans la file une ligne classée à expliquer ou ignorée (jamais un débit)."""
    ligne_lue = LigneReleve.objects.get(pk=ligne.pk)
    if Decimal(ligne_lue.montant) <= 0:
        raise EtatInvalide("Un débit reste ignoré.")
    return _changer_statut(ligne, StatutLigne.A_RAPPROCHER, "", utilisateur,
                           (StatutLigne.A_EXPLIQUER, StatutLigne.IGNOREE))


def annuler_rapprochement(paiement: Paiement, motif: str, utilisateur) -> Paiement:
    """Annule le paiement né d'une ligne du relevé : la ligne redevient « à rapprocher »,
    les créances qu'il soldait sont rouvertes. Rien n'est supprimé.

    # La facture déjà passée « payée » le reste (pas de retour en arrière dans
    # ``apps.facturation.services``) : ``solde_facture`` donne le reste dû.
    """
    with transaction.atomic():
        paiement_lu = Paiement.objects.select_for_update().get(pk=paiement.pk)
        if paiement_lu.ligne_releve_id is None:
            raise EtatInvalide("Ce paiement ne vient pas d'une ligne du relevé.")
        paiement = operations.annuler_paiement(paiement_lu, motif, utilisateur)
        ligne = LigneReleve.objects.select_for_update().get(pk=paiement.ligne_releve_id)
        ligne.statut = StatutLigne.A_RAPPROCHER
        ligne.save(update_fields=["statut", "modifie_le"])
        tracer("rapprochement_annule", ligne, utilisateur=utilisateur, paiement=paiement.pk,
               montant=paiement.montant)
    return paiement


def annuler_rapprochement_remise(remise: RemiseCheques, motif: str, utilisateur) -> RemiseCheques:
    """Détache la remise de sa ligne du relevé, qui redevient « à rapprocher ». Les
    chèques restent saisis."""
    if not (motif or "").strip():
        raise EtatInvalide("Une annulation porte un motif.")
    with transaction.atomic():
        remise = RemiseCheques.objects.select_for_update().get(pk=remise.pk)
        if remise.ligne_releve_id is None:
            raise EtatInvalide("Cette remise n'est pas rapprochée.")
        ligne = LigneReleve.objects.select_for_update().get(pk=remise.ligne_releve_id)
        remise.ligne_releve = None
        remise.save(update_fields=["ligne_releve", "modifie_le"])
        ligne.statut = StatutLigne.A_RAPPROCHER
        ligne.save(update_fields=["statut", "modifie_le"])
        tracer("rapprochement_remise_annule", remise, utilisateur=utilisateur, ligne=ligne.pk)
    return remise


__all__ = [
    "PropositionAffichable", "propositions", "propositions_en_attente", "lignes_a_rapprocher",
    "lignes_a_expliquer", "remises_ouvertes", "valider", "rapprocher_manuellement",
    "rapprocher_remise", "classer_a_expliquer", "ignorer", "remettre_a_rapprocher",
    "annuler_rapprochement", "annuler_rapprochement_remise", "ModePaiement",
]
