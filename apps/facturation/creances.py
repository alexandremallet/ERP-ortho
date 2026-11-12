"""Créances nées des actes (brief §6.4, §6.5, §6.6 « Créances », §7 circuits).

``synchroniser_creances(acte)`` est appelée après chaque enregistrement d'un acte
(signal ``post_save``, voir ``signals.py``). Elle est idempotente :

- circuit C : une créance CPAM de ``part_cpam`` ;
- circuit D : une créance CPAM de ``part_cpam`` et une créance payeur de ``part_payeur`` ;
- circuit F : une créance payeur de ``part_payeur`` et une demande d'attestation ;
- circuits A et B (lieu en dotation globale) : une créance établissement de
  ``part_etablissement`` (acte + déplacement s'il le porte), facturée par
  ``etablissements.preparer_brouillons_etablissement`` (lot 6) ;
- circuit E, non calculé, acte annulé ou manqué, montant nul : rien.

Une créance encore « libre » (ouverte, non rattachée à une facture émise) suit l'acte :
montant et payeur mis à jour, ou annulation (« circuit modifié ») ; si elle figurait dans
un brouillon, ce brouillon est abandonné et sera refait par ``preparer_brouillons``. Une
créance rattachée à une facture émise, soldée ou abandonnée n'est jamais touchée ici.
"""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from apps.actes.models import Acte, CircuitFacturation, Realisation
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache

from .models import (
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    StatutCreance,
    StatutFacture,
)

MOTIF_CIRCUIT_MODIFIE = "circuit modifié"


def cle_tache_facturer(acte_id: int) -> str:
    return f"facturer:acte:{acte_id}"


def libelle_tache_facturer(acte: Acte) -> str:
    # Aucun nom de patient : la liste « à faire » s'affiche à l'accueil.
    return f"Facturer l'acte n°{acte.pk} du {acte.date:%d/%m/%Y}"


def creances_attendues(acte: Acte) -> dict[str, Decimal]:
    """Débiteur → montant attendu pour l'acte, selon son circuit (montants > 0 seulement)."""
    if acte.realisation != Realisation.REALISE:
        return {}
    circuit = acte.circuit
    if circuit == CircuitFacturation.C:
        attendues = {Debiteur.CPAM: acte.part_cpam}
    elif circuit == CircuitFacturation.D:
        attendues = {Debiteur.CPAM: acte.part_cpam, Debiteur.PAYEUR: acte.part_payeur}
    elif circuit == CircuitFacturation.F:
        attendues = {Debiteur.PAYEUR: acte.part_payeur}
    elif circuit in (CircuitFacturation.A, CircuitFacturation.B):
        attendues = {Debiteur.ETABLISSEMENT: acte.part_etablissement}
    else:
        return {}
    return {d: Decimal(m) for d, m in attendues.items() if m and Decimal(m) > 0}


def est_libre(creance: Creance) -> bool:
    """Ouverte et non rattachée à une facture émise : elle suit encore l'acte."""
    if creance.statut != StatutCreance.OUVERTE:
        return False
    return creance.facture_id is None or creance.facture.statut == StatutFacture.BROUILLON


def abandonner_brouillon(facture: Facture | None) -> None:
    """Abandonne un brouillon devenu faux (sans numéro : aucun trou dans la série) et
    libère ses créances, qui seront regroupées de nouveau."""
    if facture is None:
        return
    facture = Facture.objects.select_for_update().get(pk=facture.pk)
    if facture.statut != StatutFacture.BROUILLON:
        return
    for creance in Creance.objects.filter(facture=facture):
        creance.facture = None
        creance.save(update_fields=["facture", "modifie_le"])
    facture.statut = StatutFacture.ANNULEE
    facture.annulee_le = horloge.maintenant()
    facture.save(update_fields=["statut", "annulee_le", "modifie_le"])


def _annuler(creance: Creance, motif: str) -> None:
    if creance.facture_id is not None:
        abandonner_brouillon(creance.facture)
        creance.refresh_from_db()
    creance.statut = StatutCreance.ANNULEE
    creance.motif = motif
    creance.close_le = horloge.maintenant()
    creance.save(update_fields=["statut", "motif", "close_le", "modifie_le"])
    tracer("creance_annulee", creance, debiteur=creance.debiteur, montant=creance.montant)


# Créances qui donnent lieu à une facture émise par l'application (la part CPAM, non).
DEBITEURS_FACTURES = (Debiteur.PAYEUR, Debiteur.ETABLISSEMENT)


def _synchroniser_tache(acte: Acte, creances: list[Creance]) -> None:
    a_facturer = any(
        c.debiteur in DEBITEURS_FACTURES and c.statut == StatutCreance.OUVERTE
        and (c.facture_id is None or c.facture.statut == StatutFacture.BROUILLON)
        for c in creances
    )
    cle = cle_tache_facturer(acte.pk)
    if a_facturer:
        taches.ouvrir(Tache.Type.ACTE_A_FACTURER, libelle_tache_facturer(acte), cle=cle,
                      objet=acte, rouvrir=True)
    else:
        facturee = any(
            c.debiteur in DEBITEURS_FACTURES and c.facture_id is not None
            and c.facture.statut != StatutFacture.BROUILLON for c in creances
        )
        taches.clore(cle, statut=Tache.Statut.FAITE if facturee else Tache.Statut.ANNULEE)


def _demande_attestation(acte: Acte, payeur) -> None:
    """Circuit F : demande d'attestation suivie en parallèle (brief §6.5).

    # DÉCISION PROVISOIRE : pas de demande quand la carte Vitale ou l'attestation est
    # présente (acte passé en F faute d'ordonnance obtenue) : l'attestation n'y manque pas.
    """
    if acte.carte_vitale or acte.attestation_droits:
        return
    demande, creee = DemandeAttestation.objects.get_or_create(
        acte=acte, defaults={"payeur": payeur, "demandee_le": horloge.maintenant()}
    )
    if creee:
        tracer("attestation_demandee", demande, acte=acte.pk)


def synchroniser_creances(acte: Acte) -> list[Creance]:
    """Met les créances de l'acte en accord avec son circuit et ses montants. Idempotente.

    Rend les créances non annulées de l'acte après synchronisation.
    """
    with transaction.atomic():
        acte = (
            Acte.objects.select_related("patient").filter(pk=acte.pk).first()
            if acte.pk else None
        )
        if acte is None:
            return []
        attendues = creances_attendues(acte)
        payeur = acte.patient.destinataire_facture() if Debiteur.PAYEUR in attendues else None
        existantes = list(
            Creance.objects.select_related("facture")
            .filter(acte=acte).exclude(statut=StatutCreance.ANNULEE)
        )
        presentes = set()
        for creance in existantes:
            presentes.add(creance.debiteur)
            if not est_libre(creance):
                continue
            montant = attendues.get(creance.debiteur)
            if montant is None:
                _annuler(creance, MOTIF_CIRCUIT_MODIFIE)
                presentes.discard(creance.debiteur)
                continue
            payeur_attendu = payeur if creance.debiteur == Debiteur.PAYEUR else None
            payeur_id = payeur_attendu.pk if payeur_attendu else None
            if creance.montant != montant or creance.payeur_id != payeur_id \
                    or creance.patient_id != acte.patient_id:
                if creance.facture_id is not None:
                    abandonner_brouillon(creance.facture)
                    creance.refresh_from_db()
                ancien = creance.montant
                creance.montant = montant
                creance.payeur = payeur_attendu
                creance.patient_id = acte.patient_id
                creance.save(update_fields=["montant", "payeur", "patient", "modifie_le"])
                tracer("creance_modifiee", creance, debiteur=creance.debiteur,
                       ancien_montant=ancien, montant=montant)
        for debiteur, montant in attendues.items():
            if debiteur in presentes:
                continue
            creance = Creance.objects.create(
                debiteur=debiteur, patient=acte.patient, acte=acte, montant=montant,
                payeur=payeur if debiteur == Debiteur.PAYEUR else None,
            )
            tracer("creance_creee", creance, debiteur=debiteur, montant=montant, acte=acte.pk)
        if acte.circuit == CircuitFacturation.F and Debiteur.PAYEUR in attendues:
            _demande_attestation(acte, payeur)
        resultat = list(
            Creance.objects.select_related("facture")
            .filter(acte=acte).exclude(statut=StatutCreance.ANNULEE).order_by("pk")
        )
        _synchroniser_tache(acte, resultat)
        if any(c.debiteur == Debiteur.ETABLISSEMENT for c in resultat):
            from .etablissements import signaler_rattachement

            signaler_rattachement(acte)
    return resultat


def creances_payeur_a_facturer(patient=None):
    """Créances payeur ouvertes, pas encore rattachées à une facture émise."""
    qs = Creance.objects.filter(debiteur=Debiteur.PAYEUR, statut=StatutCreance.OUVERTE).filter(
        Q(facture__isnull=True) | Q(facture__statut=StatutFacture.BROUILLON)
    )
    if patient is not None:
        qs = qs.filter(patient=patient)
    return qs


def creances_etablissement_a_facturer(lieu=None):
    """Créances établissement ouvertes, pas encore rattachées à une facture émise (lot 6)."""
    qs = Creance.objects.filter(
        debiteur=Debiteur.ETABLISSEMENT, statut=StatutCreance.OUVERTE,
    ).filter(Q(facture__isnull=True) | Q(facture__statut=StatutFacture.BROUILLON))
    if lieu is not None:
        qs = qs.filter(acte__visite__lieu=lieu)
    return qs
