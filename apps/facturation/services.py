"""Facturation des patients (brief §6.5, §7 « Factures », « Référence de paiement »).

Cycle d'une facture :

    preparer_brouillons()  → brouillon   sans numéro ; aperçu possible (apercu())
    emettre()              → emise       numéro, PDF archivé avec son empreinte, figée
    preparer_envoi()       → Envoi a_confirmer (rien ne part)
    envoyer()              → envoyee     après confirmation ; J0 des relances (lot 4)
    facture_payee()        → payee       appelée par le rapprochement (lot 4)
    annuler_facture()      → annulee     seule correction d'une facture émise (décision
                                         D30) : elle garde son numéro, ses actes se
                                         refacturent sous un NOUVEAU numéro

``emettre_avoir`` est hérité (D30 : jamais d'avoir) : plus aucun écran ni service ne
l'appelle ; il reste pour les jeux de démonstration qui en émettent encore.

Ce module ne contient aucune règle de calcul : les montants viennent des actes
(``apps.actes``, ``regles/``) ; seule la répartition du déplacement entre les lignes IF
et IK est faite ici, avec la méthode de ``regles.circuits.repartir``.
"""
from __future__ import annotations

import logging
import tempfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.db import transaction
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse

from apps.actes import services as services_actes
from apps.actes.models import Acte, CircuitFacturation, Visite
from apps.documents import envois as service_envois
from apps.documents import stockage
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi, TypeDocument
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import ParametresCabinet, Tache
from regles.argent import ZERO, arrondir
from regles.relances import reference_paiement

from . import numerotation
from .creances import (
    abandonner_brouillon,
    cle_tache_facturer,
    creances_payeur_a_facturer,
    synchroniser_creances,
)
from .messages import (date_fr, euros, iban_lisible, lieu_de_facture, message_envoi_facture,
                       nombre_fr)
from .models import (
    Avoir,
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    LigneFacture,
    NatureLigne,
    ParametresFacturation,
    SerieNumero,
    StatutAttestation,
    StatutCreance,
    StatutFacture,
    StatutFeuilleSoins,
    TypeFacture,
)

logger = logging.getLogger("ortho.facturation")

GenerateurPDF = Callable[[str, Path], object]

TYPE_FACTURE_DU_CIRCUIT = {
    CircuitFacturation.D: TypeFacture.TICKET_MODERATEUR,
    CircuitFacturation.F: TypeFacture.TOTAL,
}


# --- Erreurs -----------------------------------------------------------------------


class ErreurFacturation(Exception):
    """Base des erreurs de la facturation."""


class DestinataireManquant(ErreurFacturation):
    """Aucun payeur ni représentant légal : la facture ne peut pas être émise."""


class BrouillonPerime(ErreurFacturation):
    """Le brouillon ne correspond plus aux actes : il faut le préparer de nouveau."""


class TransitionInterdite(ErreurFacturation):
    pass


class IncoherenceMontants(ErreurFacturation):
    """Les lignes calculées ne retombent pas sur la part du payeur de l'acte."""


class PDFInvalide(ErreurFacturation):
    """Le générateur n'a pas produit de PDF."""


# --- Lignes ------------------------------------------------------------------------


@dataclass(frozen=True)
class LignePrevue:
    acte_id: int | None
    nature: str
    date_acte: date
    libelle: str
    cotation: str
    prescripteur: str
    tarif: Decimal
    part_cpam: Decimal
    montant_du: Decimal

    @classmethod
    def depuis(cls, ligne: LigneFacture) -> "LignePrevue":
        return cls(
            acte_id=ligne.acte_id, nature=ligne.nature, date_acte=ligne.date_acte,
            libelle=ligne.libelle, cotation=ligne.cotation, prescripteur=ligne.prescripteur,
            tarif=Decimal(ligne.tarif), part_cpam=Decimal(ligne.part_cpam),
            montant_du=Decimal(ligne.montant_du),
        )


def _texte_prescripteur(acte: Acte) -> str:
    contact = acte.prescripteur
    if contact is None:
        return ""
    return " ".join(p for p in (contact.civilite, contact.prenom, contact.nom.upper()) if p)


def _km_factures(acte: Acte) -> Decimal | None:
    if acte.km_aller_retour is None or acte.grille is None:
        return None
    return max(Decimal(0), Decimal(acte.km_aller_retour) - Decimal(acte.grille.abattement_km))


def lignes_de_l_acte(acte: Acte) -> list[LignePrevue]:
    """Lignes d'un acte en circuit D ou F : l'acte, puis l'IF et l'IK s'il porte le
    déplacement. Invariant : somme des montants dus = ``acte.part_payeur``."""
    circuit = acte.circuit
    if circuit not in TYPE_FACTURE_DU_CIRCUIT:
        raise IncoherenceMontants(f"L'acte n°{acte.pk} n'est pas facturable au payeur.")
    prescripteur = _texte_prescripteur(acte)
    montant_acte = Decimal(acte.montant_acte)
    if circuit == CircuitFacturation.D:
        part_cpam_acte, du_acte = Decimal(acte.part_obligatoire), Decimal(acte.ticket_moderateur)
    else:
        part_cpam_acte, du_acte = ZERO, montant_acte
    lignes = [LignePrevue(
        acte_id=acte.pk, nature=NatureLigne.ACTE, date_acte=acte.date,
        libelle=acte.nomenclature.libelle,
        cotation=f"AMO {nombre_fr(acte.coefficient)}" if acte.coefficient is not None else "",
        prescripteur=prescripteur, tarif=montant_acte, part_cpam=part_cpam_acte,
        montant_du=du_acte,
    )]

    if acte.porte_deplacement:
        indemnite_f = Decimal(acte.indemnite_forfaitaire)
        indemnite_k = Decimal(acte.indemnite_kilometrique)
        if circuit == CircuitFacturation.D:
            # Même méthode que regles.circuits.repartir : part CPAM du déplacement arrondie,
            # reste au payeur ; la part CPAM se répartit entre IF et IK sans écart d'un centime.
            taux = Decimal(acte.grille.taux_part_obligatoire_indemnites)
            cpam_total = arrondir((indemnite_f + indemnite_k) * taux)
            cpam_f = arrondir(indemnite_f * taux) if indemnite_k > 0 else cpam_total
            cpam_k = cpam_total - cpam_f
        else:
            cpam_f = cpam_k = ZERO
        if indemnite_f > 0:
            lignes.append(LignePrevue(
                acte_id=acte.pk, nature=NatureLigne.INDEMNITE_FORFAITAIRE, date_acte=acte.date,
                libelle=f"Indemnité forfaitaire de déplacement ({acte.type_if})",
                cotation=acte.type_if, prescripteur="", tarif=indemnite_f, part_cpam=cpam_f,
                montant_du=indemnite_f - cpam_f,
            ))
        if indemnite_k > 0:
            km = _km_factures(acte)
            libelle = "Indemnité kilométrique"
            if km is not None:
                libelle += f" ({nombre_fr(km)} km)"
            lignes.append(LignePrevue(
                acte_id=acte.pk, nature=NatureLigne.INDEMNITE_KILOMETRIQUE, date_acte=acte.date,
                libelle=libelle, cotation="IK", prescripteur="", tarif=indemnite_k,
                part_cpam=cpam_k, montant_du=indemnite_k - cpam_k,
            ))

    if any(l.montant_du < 0 or l.part_cpam < 0 for l in lignes):
        raise IncoherenceMontants(f"Montant négatif sur les lignes de l'acte n°{acte.pk}.")
    if sum((l.montant_du for l in lignes), ZERO) != Decimal(acte.part_payeur):
        raise IncoherenceMontants(
            f"Les lignes de l'acte n°{acte.pk} ne font pas la part du payeur."
        )
    return lignes


def _actes_de(creances) -> list[Acte]:
    ids = [c.acte_id for c in creances]
    return list(
        Acte.objects.filter(pk__in=ids)
        .select_related("nomenclature", "prescripteur", "grille")
        .order_by("date", "pk")
    )


def lignes_prevues(creances) -> list[LignePrevue]:
    lignes = []
    for acte in _actes_de(creances):
        lignes.extend(lignes_de_l_acte(acte))
    return lignes


# --- Brouillons ----------------------------------------------------------------------


def _grouper(creances: list[Creance], regroupement_jours: int) -> list[list[Creance]]:
    """Une facture par patient, payeur et type ; les actes se regroupent tant qu'ils sont
    à au plus ``regroupement_jours`` du premier acte du groupe.

    # DÉCISION PROVISOIRE : fenêtre comptée depuis le premier acte du groupe, pour que
    # deux actes d'une même facture soient toujours distants d'au plus N jours.
    """
    familles: dict[tuple, list[Creance]] = defaultdict(list)
    for creance in creances:
        type_facture = TYPE_FACTURE_DU_CIRCUIT.get(creance.acte.circuit)
        if type_facture is None:
            continue
        familles[(creance.patient_id, creance.payeur_id, type_facture)].append(creance)
    groupes = []
    for cle in sorted(familles, key=lambda k: (k[0], k[1] or 0, k[2])):
        membres = sorted(familles[cle], key=lambda c: (c.acte.date, c.acte_id))
        courant: list[Creance] = []
        for creance in membres:
            if courant and (creance.acte.date - courant[0].acte.date).days > regroupement_jours:
                groupes.append(courant)
                courant = []
            courant.append(creance)
        if courant:
            groupes.append(courant)
    return groupes


def _rafraichir_payeurs(creances: list[Creance]) -> None:
    """Payeur de chaque créance = destinataire actuel de la facture du patient."""
    destinataires: dict[int, int | None] = {}
    for creance in creances:
        if creance.patient_id not in destinataires:
            contact = creance.patient.destinataire_facture()
            destinataires[creance.patient_id] = contact.pk if contact else None
        attendu = destinataires[creance.patient_id]
        if creance.payeur_id != attendu:
            if creance.facture_id is not None:
                abandonner_brouillon(creance.facture)
            Creance.objects.filter(pk=creance.pk).update(payeur_id=attendu, facture=None)


def _creer_brouillon(groupe: list[Creance], lignes: list[LignePrevue]) -> Facture:
    premiere = groupe[0]
    facture = Facture.objects.create(
        type=TYPE_FACTURE_DU_CIRCUIT[premiere.acte.circuit],
        patient_id=premiere.patient_id,
        destinataire_id=premiere.payeur_id,
        total=sum((l.montant_du for l in lignes), ZERO),
    )
    for ordre, ligne in enumerate(lignes, start=1):
        LigneFacture.objects.create(
            facture=facture, acte_id=ligne.acte_id, ordre=ordre, nature=ligne.nature,
            date_acte=ligne.date_acte, libelle=ligne.libelle, cotation=ligne.cotation,
            prescripteur=ligne.prescripteur, tarif=ligne.tarif, part_cpam=ligne.part_cpam,
            montant_du=ligne.montant_du,
        )
    for creance in groupe:
        creance.facture = facture
        creance.save(update_fields=["facture", "modifie_le"])
    tracer("brouillon_prepare", facture, type=facture.type, total=facture.total,
           actes=[c.acte_id for c in groupe])
    return facture


def _brouillon_a_jour(facture: Facture, groupe: list[Creance], lignes: list[LignePrevue]) -> bool:
    premiere = groupe[0]
    if facture.type != TYPE_FACTURE_DU_CIRCUIT[premiere.acte.circuit]:
        return False
    if facture.destinataire_id != premiere.payeur_id:
        return False
    if set(facture.creances.values_list("pk", flat=True)) != {c.pk for c in groupe}:
        return False
    existantes = [LignePrevue.depuis(l) for l in facture.lignes.order_by("ordre")]
    return existantes == lignes and Decimal(facture.total) == sum(
        (l.montant_du for l in lignes), ZERO)


def preparer_brouillons(patient=None) -> list[Facture]:
    """Regroupe les créances payeur ouvertes non facturées en factures brouillon (sans
    numéro). Idempotente : un brouillon à jour est gardé tel quel ; un brouillon devenu
    faux est abandonné et refait. Rend les brouillons à jour (du patient, s'il est donné)."""
    parametres = ParametresFacturation.charger()
    with transaction.atomic():
        candidates = list(creances_payeur_a_facturer(patient).select_related("patient", "facture"))
        _rafraichir_payeurs(candidates)
        candidates = list(
            creances_payeur_a_facturer(patient).select_related("acte", "facture")
        )
        groupes = _grouper(candidates, parametres.regroupement_jours)

        gardes: list[Facture] = []
        a_creer: list[tuple[list[Creance], list[LignePrevue]]] = []
        garde_ids: set[int] = set()
        for groupe in groupes:
            lignes = lignes_prevues(groupe)
            brouillons = {c.facture_id for c in groupe}
            if len(brouillons) == 1 and None not in brouillons:
                facture = Facture.objects.get(pk=brouillons.pop())
                if facture.statut == StatutFacture.BROUILLON \
                        and _brouillon_a_jour(facture, groupe, lignes):
                    gardes.append(facture)
                    garde_ids.add(facture.pk)
                    continue
            a_creer.append((groupe, lignes))

        perimes = Facture.objects.brouillons().filter(
            type__in=TYPE_FACTURE_DU_CIRCUIT.values()).exclude(pk__in=garde_ids)
        if patient is not None:
            perimes = perimes.filter(patient=patient)
        for facture in perimes:
            abandonner_brouillon(facture)

        crees = []
        for groupe, _lignes in a_creer:
            ids = [c.pk for c in groupe]
            groupe = list(Creance.objects.select_related("acte").filter(pk__in=ids)
                          .order_by("acte__date", "acte_id"))
            crees.append(_creer_brouillon(groupe, lignes_prevues(groupe)))
    return sorted(gardes + crees, key=lambda f: f.pk)


def periode_close(facture: Facture, aujourd_hui: date | None = None) -> bool:
    """Vrai si aucun acte ne peut plus rejoindre ce brouillon : la période de regroupement
    comptée depuis son premier acte est écoulée (le jour même si regroupement = 0). Pour
    une facture d'établissement : la période facturée est finie."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    if facture.est_etablissement and facture.periode_fin is not None:
        return facture.periode_fin < aujourd_hui
    premiere = facture.lignes.order_by("date_acte").values_list("date_acte", flat=True).first()
    if premiere is None:
        return True
    jours = ParametresFacturation.charger().regroupement_jours
    return premiere + timedelta(days=jours) <= aujourd_hui


def brouillons_a_preparer(aujourd_hui: date | None = None) -> list[Facture]:
    """Prépare les brouillons, puis rend ceux dont la période de regroupement est close
    à ``aujourd_hui`` : prêts à émettre sans qu'un acte à venir doive s'y ajouter.

    # DÉCISION PROVISOIRE : un brouillon encore ouvert au regroupement n'est pas proposé
    # (il l'est par ``preparer_brouillons``, qui les rend tous).
    """
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    return [f for f in preparer_brouillons() if periode_close(f, aujourd_hui)]


# --- Aperçu et rendu -------------------------------------------------------------------


def _copies_destinataire(contact) -> tuple[str, str]:
    if contact is None:
        return "", ""
    nom = " ".join(p for p in (contact.civilite, contact.prenom, contact.nom.upper()) if p)
    adresse = service_envois.adresse_postale_du_contact(contact)
    lignes = adresse.en_texte().splitlines()[1:] if adresse else []
    return nom, "\n".join(lignes)


def _cabinet(cabinet: ParametresCabinet) -> dict:
    identite = " ".join(p for p in (cabinet.civilite, cabinet.prenom, cabinet.nom) if p)
    ville = " ".join(p for p in (cabinet.code_postal, cabinet.ville) if p)
    return {
        "identite": identite,
        "adresse": [l for l in (cabinet.adresse_ligne1, cabinet.adresse_ligne2, ville) if l],
        "telephone": cabinet.telephone,
        "email": cabinet.email,
        "adeli": cabinet.numero_adeli,
        "rpps": cabinet.numero_rpps,
        "numero_assurance_maladie": cabinet.numero_assurance_maladie,
    }


def apercu(facture: Facture) -> dict:
    """Tout ce que montre la facture, tel qu'il sera imprimé. Un brouillon n'a ni numéro
    ni référence définitive : toute facture numérotée passe par cet aperçu."""
    return _contexte(Facture.objects.select_related(
        "patient", "destinataire", "lieu", "entite").get(pk=facture.pk))


def _contexte(facture: Facture) -> dict:
    """Contenu affiché de ``facture`` telle qu'elle est en mémoire (lignes lues en base)."""
    cabinet = ParametresCabinet.charger()
    parametres = ParametresFacturation.charger()
    brouillon = facture.est_brouillon
    patient = facture.patient  # None sur une facture d'établissement mensuelle (lot 6)
    if brouillon and facture.est_etablissement:
        from .etablissements import coordonnees_destinataire

        nom, adresse, _email = coordonnees_destinataire(facture)
    elif brouillon:
        nom, adresse = _copies_destinataire(facture.destinataire)
    else:
        nom, adresse = facture.destinataire_nom, facture.destinataire_adresse
    lignes = [
        {
            "date": date_fr(l.date_acte), "libelle": l.libelle, "cotation": l.cotation,
            "prescripteur": l.prescripteur, "nature": l.nature,
            "tarif": l.tarif, "part_cpam": l.part_cpam, "montant_du": l.montant_du,
            "tarif_texte": euros(l.tarif), "part_cpam_texte": euros(l.part_cpam),
            "montant_du_texte": euros(l.montant_du),
        }
        for l in facture.lignes.order_by("ordre")
    ]
    contexte = {
        "id": facture.pk,
        "est_brouillon": brouillon,
        "statut": facture.statut,
        "type": facture.type,
        "type_libelle": facture.get_type_display(),
        "numero": None if brouillon else facture.numero,
        "date_emission": None if brouillon else facture.date_emission,
        "date_emission_texte": "" if brouillon else date_fr(facture.date_emission),
        "echeance": None if brouillon else facture.echeance,
        "echeance_texte": "" if brouillon else date_fr(facture.echeance),
        "echeance_jours": parametres.echeance_jours,
        "reference_paiement": None if brouillon else facture.reference_paiement,
        "reference_patient": patient.reference if patient is not None else "",
        "patient": {
            "reference": patient.reference,
            "date_naissance": patient.date_naissance,
            "date_naissance_texte": date_fr(patient.date_naissance),
        } if patient is not None else None,
        "destinataire": {
            "id": facture.destinataire_id,
            "nom": nom,
            "adresse": adresse.splitlines() if adresse else [],
        },
        "lignes": lignes,
        "total": Decimal(facture.total),
        "total_texte": euros(facture.total),
        "cabinet": _cabinet(cabinet),
        "paiement": {
            "iban": iban_lisible(cabinet.iban),
            "bic": (cabinet.bic or "").upper(),
            "ordre_cheques": cabinet.ordre_cheques,
            "banque": parametres.banque,
        },
        "mention_legale": parametres.mention_legale_facture,
        "pied_de_page": cabinet.pied_de_page_factures,
        "est_etablissement": facture.est_etablissement,
    }
    if facture.est_etablissement:
        from .etablissements import complement_contexte

        contexte.update(complement_contexte(facture))
    return contexte


def _gabarit(facture: Facture) -> str:
    if facture.est_etablissement:
        return "facturation/pdf/facture_etablissement.html"
    return "facturation/pdf/facture.html"


def rendre_html(facture: Facture) -> str:
    """HTML autonome (A4, aucune ressource externe) de la facture enregistrée."""
    return render_to_string(_gabarit(facture), {"f": apercu(facture)})


def _html_de(facture: Facture) -> str:
    return render_to_string(_gabarit(facture), {"f": _contexte(facture)})


def _generateur_par_defaut() -> GenerateurPDF:
    from apps.documents.pdf import html_vers_pdf

    return html_vers_pdf


def _produire_pdf(html: str, generer_pdf: GenerateurPDF, *, type_document: str, nom: str,
                  patient, lieu=None) -> "stockage.Document":
    with tempfile.TemporaryDirectory(prefix="ortho-facture-") as dossier:
        chemin = Path(dossier) / "piece.pdf"
        generer_pdf(html, chemin)
        if not chemin.is_file():
            raise PDFInvalide("Le générateur n'a produit aucun fichier.")
        with open(chemin, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise PDFInvalide("Le fichier produit n'est pas un PDF.")
        return stockage.ranger(chemin, type=type_document, nom=nom, patient=patient, lieu=lieu)


def _rangement(facture: Facture) -> dict:
    """Dossier du PDF : celui du patient, ou celui du lieu pour une facture
    d'établissement (lot 6).

    # DÉCISION PROVISOIRE : même une facture d'établissement par patient se range dans
    # le dossier du lieu (le destinataire est l'établissement).
    """
    if facture.est_etablissement:
        return {"patient": None, "lieu": facture.lieu}
    return {"patient": facture.patient}


def _retirer_fichier(document) -> None:
    """Après l'échec d'une transaction : le Document n'existe plus en base, son fichier non plus."""
    try:
        document.chemin_absolu.unlink(missing_ok=True)
    except (OSError, ValueError):
        logger.warning("facturation fichier_orphelin document=%s", document.pk)


# --- Émission ------------------------------------------------------------------------


def _verifier_brouillon(facture: Facture) -> list[Creance]:
    creances = list(facture.creances.select_related("acte"))
    if not creances:
        raise BrouillonPerime("Ce brouillon ne porte plus aucun acte.")
    for creance in creances:
        if creance.statut != StatutCreance.OUVERTE or creance.debiteur != Debiteur.PAYEUR:
            raise BrouillonPerime("Une créance de ce brouillon n'est plus ouverte.")
        if creance.payeur_id != facture.destinataire_id:
            raise BrouillonPerime("Le payeur a changé : préparez de nouveau la facture.")
        if creance.acte.est_fige:
            raise BrouillonPerime("Un acte de ce brouillon est déjà facturé.")
        if TYPE_FACTURE_DU_CIRCUIT.get(creance.acte.circuit) != facture.type:
            raise BrouillonPerime("Le circuit d'un acte a changé.")
        if Decimal(creance.montant) != Decimal(creance.acte.part_payeur):
            raise BrouillonPerime("Le montant d'un acte a changé.")
    if not _brouillon_a_jour(facture, creances, lignes_prevues(creances)):
        raise BrouillonPerime("Les lignes ne correspondent plus aux actes.")
    return creances


def emettre(facture: Facture, utilisateur, *, generer_pdf: GenerateurPDF | None = None) -> Facture:
    """Numérote, fige et archive un brouillon, dans une seule transaction.

    Si quoi que ce soit échoue (PDF compris), rien n'est enregistré et le numéro n'est
    pas consommé.
    """
    if utilisateur is None:
        raise ValueError("Une facture s'émet par un utilisateur identifié.")
    generer_pdf = generer_pdf or _generateur_par_defaut()
    parametres = ParametresFacturation.charger()
    document = None
    try:
        with transaction.atomic():
            facture = Facture.objects.select_for_update().select_related(
                "patient", "destinataire", "lieu", "entite").get(pk=facture.pk)
            if facture.statut != StatutFacture.BROUILLON:
                raise TransitionInterdite("Seul un brouillon s'émet.")
            etablissement = facture.est_etablissement
            if etablissement:
                # Lot 6 : le destinataire est l'établissement (ou son entité), pas un contact.
                from . import etablissements

                creances = etablissements.verifier_brouillon(facture)
            else:
                if facture.destinataire_id is None:
                    raise DestinataireManquant(
                        "Aucun payeur ni représentant légal pour ce patient : renseignez-le, "
                        "puis préparez de nouveau la facture."
                    )
                creances = _verifier_brouillon(facture)
            aujourd_hui = horloge.aujourdhui()
            instant = horloge.maintenant()
            patient = facture.patient

            numero = numerotation.suivant(SerieNumero.FACTURE, aujourd_hui)
            facture.numero = numero
            facture.date_emission = aujourd_hui
            facture.echeance = aujourd_hui + timedelta(days=parametres.echeance_jours)
            if etablissement:
                facture.reference_paiement = etablissements.reference(facture, numero)
                (facture.destinataire_nom, facture.destinataire_adresse,
                 facture.destinataire_email) = etablissements.coordonnees_destinataire(facture)
            else:
                facture.reference_paiement = reference_paiement(patient.nom, patient.prenom,
                                                                numero)
                facture.destinataire_nom, facture.destinataire_adresse = _copies_destinataire(
                    facture.destinataire)
            facture.statut = StatutFacture.EMISE
            facture.emise_le = instant
            facture.emise_par = utilisateur

            # Rendu depuis l'objet en mémoire, enregistré une seule fois ensuite
            # (en base, la facture est encore un brouillon : l'enregistrement est permis).
            document = _produire_pdf(_html_de(facture), generer_pdf,
                                     type_document=TypeDocument.FACTURE,
                                     nom=f"Facture {numero}.pdf", **_rangement(facture))
            facture.document = document
            facture.empreinte_pdf = document.empreinte
            facture.save()

            for creance in creances:
                creance.echeance = facture.echeance
                creance.save(update_fields=["echeance", "modifie_le"])
            ids_actes = [c.acte_id for c in creances]
            Acte.objects.filter(pk__in=ids_actes).update(fige_le=instant)
            for acte_id in ids_actes:
                taches.clore(cle_tache_facturer(acte_id), utilisateur=utilisateur)
            tracer("emission_facture", facture, utilisateur=utilisateur, numero=numero,
                   type=facture.type, total=facture.total, actes=ids_actes,
                   empreinte=document.empreinte)
    except BaseException:
        if document is not None:
            _retirer_fichier(document)
        raise
    logger.info("facture emise id=%s", facture.pk)
    return facture


# --- Envoi ---------------------------------------------------------------------------

_ENVOIS_EN_COURS = (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU)


def envois_de(facture: Facture):
    return Envoi.objects.filter(objet_type=Facture._meta.label_lower, objet_id=facture.pk)


def _url_contact(contact) -> str:
    try:
        return reverse("referentiels:contact", args=[contact.pk])
    except NoReverseMatch:
        return ""


def preparer_envoi(facture: Facture) -> Envoi | None:
    """Prépare l'envoi de la facture émise (rien ne part : statut ``a_confirmer``).

    E-mail au destinataire, PDF joint, référence dans l'objet et dans le corps ; sans
    e-mail, courrier simple à son adresse postale ; sans aucune coordonnée, ouvre la tâche
    « obtenir les coordonnées du payeur » et rend None. Un envoi déjà en cours pour la
    facture est rendu tel quel.
    """
    facture = Facture.objects.select_related("destinataire", "document").get(pk=facture.pk)
    if facture.est_etablissement:
        # Lot 6 : e-mail à l'adresse de facturation de l'entité, à défaut du lieu.
        from .etablissements import preparer_envoi_etablissement

        return preparer_envoi_etablissement(facture)
    if facture.statut not in (StatutFacture.EMISE, StatutFacture.ENVOYEE):
        raise TransitionInterdite("Seule une facture émise s'envoie.")
    en_cours = envois_de(facture).filter(statut__in=_ENVOIS_EN_COURS).order_by("pk").first()
    if en_cours is not None:
        return en_cours
    contact = facture.destinataire
    if contact.email:
        canal = CanalEnvoi.EMAIL
    elif contact.a_adresse_postale:
        canal = CanalEnvoi.COURRIER_SIMPLE
    else:
        from apps.referentiels.coordonnees import cle_payeur

        taches.ouvrir(
            Tache.Type.COORDONNEES_MANQUANTES,
            # Sans le nom du payeur : il porte souvent celui du patient.
            f"Obtenir auprès de l'établissement l'e-mail ou l'adresse postale d'un payeur "
            f"({facture})",
            cle=cle_payeur(contact.pk), objet=contact, url_cible=_url_contact(contact),
            rouvrir=True,
        )
        tracer("facture_envoi_impossible", facture, motif="coordonnees_manquantes")
        return None
    message = message_envoi_facture(facture, contact=contact, lieu=lieu_de_facture(facture))
    return service_envois.preparer(
        canal=canal, destinataire=contact, objet=message.objet, corps=message.corps,
        pieces=[facture.document], objet_lie=facture, texte_personnalise=message.personnalise,
    )


def message_previsionnel(facture: Facture):
    """Message qui accompagnera la facture encore en brouillon, avec le numéro et les dates
    qu'elle recevrait aujourd'hui (rien n'est réservé ni enregistré) : décision D150, la
    facture se relit et s'envoie d'un seul geste depuis le bilan."""
    from . import etablissements

    facture = Facture.objects.select_related("patient", "destinataire", "lieu", "entite").get(
        pk=facture.pk)
    aujourd_hui = horloge.aujourdhui()
    numero = numerotation.apercu_suivant(SerieNumero.FACTURE, aujourd_hui)
    facture.numero = numero
    facture.date_emission = aujourd_hui
    facture.echeance = aujourd_hui + timedelta(
        days=ParametresFacturation.charger().echeance_jours)
    if facture.est_etablissement:
        facture.reference_paiement = etablissements.reference(facture, numero)
        facture.destinataire_nom = etablissements.coordonnees_destinataire(facture)[0]
        return etablissements.message_envoi_facture_etablissement(facture, lieu=facture.lieu)
    facture.reference_paiement = reference_paiement(facture.patient.nom, facture.patient.prenom,
                                                    numero)
    return message_envoi_facture(facture, contact=facture.destinataire,
                                 lieu=lieu_de_facture(facture))


def _marquer_envoyee(facture: Facture, envoi: Envoi, utilisateur=None) -> Facture:
    if facture.statut != StatutFacture.EMISE:
        return facture
    facture.statut = StatutFacture.ENVOYEE
    facture.envoyee_le = envoi.envoye_le or horloge.maintenant()
    facture.save(update_fields=["statut", "envoyee_le", "modifie_le"])
    tracer("facture_envoyee", facture, utilisateur=utilisateur, envoi=envoi.pk, canal=envoi.canal)
    return facture


def noter_remise_papier(facture: Facture, utilisateur) -> Facture:
    """Facture d'établissement imprimée et remise (ou postée) par l'orthophoniste : elle
    passe à « envoyée », les relances comptent à partir de ce jour (décision D155). Un
    e-mail préparé mais pas parti est annulé."""
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        if not facture.est_etablissement or facture.statut != StatutFacture.EMISE:
            raise TransitionInterdite("Seule une facture d'établissement émise et pas encore "
                                      "envoyée se note remise sur papier.")
        for envoi in envois_de(facture).filter(statut__in=_ENVOIS_EN_COURS):
            service_envois.annuler(envoi, utilisateur)
        facture.statut = StatutFacture.ENVOYEE
        facture.envoyee_le = facture.remise_papier_le = horloge.maintenant()
        facture.save(update_fields=["statut", "envoyee_le", "remise_papier_le", "modifie_le"])
        tracer("facture_remise_papier", facture, utilisateur=utilisateur)
    return facture


def envoyer(facture: Facture, envoi: Envoi, utilisateur) -> Facture:
    """Confirme puis expédie l'envoi préparé de la facture. Hors ligne, la facture reste
    « émise » et ``synchroniser_envois`` la passera à « envoyée » au départ de l'envoi."""
    if envoi.objet_type != Facture._meta.label_lower or envoi.objet_id != facture.pk:
        raise ValueError("Cet envoi ne porte pas cette facture.")
    envoi = service_envois.expedier(service_envois.confirmer(envoi, utilisateur))
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        if envoi.statut == StatutEnvoi.ENVOYE:
            facture = _marquer_envoyee(facture, envoi, utilisateur)
    return facture


def synchroniser_envois() -> int:
    """Passe à « envoyée » les factures émises dont un envoi est parti depuis (après le
    retour du réseau). Ne réexpédie rien : c'est le rôle de
    ``apps.documents.envois.expedier_en_attente``. Rend le nombre de factures passées."""
    n = 0
    for facture in Facture.objects.filter(statut=StatutFacture.EMISE):
        envoi = envois_de(facture).filter(statut=StatutEnvoi.ENVOYE).order_by("envoye_le", "pk").first()
        if envoi is not None:
            with transaction.atomic():
                _marquer_envoyee(Facture.objects.select_for_update().get(pk=facture.pk), envoi)
            n += 1
    return n


# --- Annulation (décision D30) et avoir hérité -------------------------------------------


def rendre_html_avoir(avoir: Avoir) -> str:
    return render_to_string("facturation/pdf/avoir.html", {
        "f": apercu(avoir.facture),
        "avoir": {
            "numero": avoir.numero,
            "date_emission_texte": date_fr(avoir.date_emission),
            "montant_texte": euros(avoir.montant),
            "motif": avoir.motif,
        },
    })


def _recalculer_et_resynchroniser(ids_actes: list[int]) -> None:
    visites = Visite.objects.filter(actes__pk__in=ids_actes).distinct()
    for visite in visites:
        services_actes.recalculer_visite(visite)
    for acte in Acte.objects.filter(pk__in=ids_actes):
        synchroniser_creances(acte)


def emettre_avoir(facture: Facture, motif: str, utilisateur, *,
                  generer_pdf: GenerateurPDF | None = None) -> Avoir:
    """HÉRITÉ (décision D30 : jamais d'avoir) : n'est plus appelé par aucun écran ni
    service ; conservé pour les jeux de démonstration qui en émettent encore. Utiliser
    ``annuler_facture``.

    Avoir du montant total : la facture est annulée, ses créances aussi, ses actes
    sont dé-figés, recalculés et peuvent être refacturés. Une seule transaction."""
    if utilisateur is None:
        raise ValueError("Un avoir s'émet par un utilisateur identifié.")
    motif = (motif or "").strip()
    if not motif:
        raise ValueError("Un avoir porte un motif.")
    generer_pdf = generer_pdf or _generateur_par_defaut()
    document = None
    try:
        with transaction.atomic():
            facture = Facture.objects.select_for_update().select_related("patient").get(
                pk=facture.pk)
            # DÉCISION PROVISOIRE : pas d'avoir sur une facture payée (il faudrait
            # rembourser : trop-perçu à traiter au lot 4) ; à confirmer.
            if facture.statut not in (StatutFacture.EMISE, StatutFacture.ENVOYEE):
                raise TransitionInterdite(
                    "Un avoir ne s'émet que sur une facture émise ou envoyée, non payée."
                )
            aujourd_hui = horloge.aujourdhui()
            instant = horloge.maintenant()
            numero = numerotation.suivant(SerieNumero.AVOIR, aujourd_hui)
            avoir = Avoir(numero=numero, facture=facture, montant=facture.total, motif=motif,
                          date_emission=aujourd_hui, emis_le=instant, emis_par=utilisateur)
            document = _produire_pdf(rendre_html_avoir(avoir), generer_pdf,
                                     type_document=TypeDocument.AVOIR,
                                     nom=f"Avoir {numero}.pdf", **_rangement(facture))
            avoir.document = document
            avoir.empreinte_pdf = document.empreinte
            avoir.save()

            facture.statut = StatutFacture.ANNULEE
            facture.annulee_le = instant
            facture.save(update_fields=["statut", "annulee_le", "modifie_le"])
            ids_actes = []
            for creance in facture.creances.all():
                ids_actes.append(creance.acte_id)
                if creance.statut == StatutCreance.OUVERTE:
                    creance.statut = StatutCreance.ANNULEE
                    creance.motif = f"Avoir {numero}"
                    creance.close_le = instant
                    creance.save(update_fields=["statut", "motif", "close_le", "modifie_le"])
            taches.clore(cle_tache_feuille_soins(facture.pk), statut=Tache.Statut.ANNULEE,
                         utilisateur=utilisateur)
            Acte.objects.filter(pk__in=ids_actes).update(fige_le=None)
            tracer("emission_avoir", avoir, utilisateur=utilisateur, numero=numero,
                   facture=facture.pk, montant=avoir.montant, empreinte=document.empreinte)
            _recalculer_et_resynchroniser(ids_actes)
    except BaseException:
        if document is not None:
            _retirer_fichier(document)
        raise
    return avoir


MESSAGE_FACTURE_PAYEE = "Cette facture est payée : il faudrait d'abord annuler le paiement."
MESSAGE_PAIEMENT_RECU = ("Un paiement est déjà enregistré sur cette facture : il faudrait "
                         "d'abord annuler ce paiement.")


def _arreter_envois_de_la_facture(facture: Facture, utilisateur) -> int:
    """Envois de la facture pas encore partis : annulés (rien ne part plus)."""
    n = 0
    for envoi in envois_de(facture).filter(statut__in=_ENVOIS_EN_COURS):
        try:
            service_envois.annuler(envoi, utilisateur)
        except service_envois.TransitionInterdite:
            continue  # parti ou en échec entre-temps
        n += 1
    return n


def annuler_facture(facture: Facture, motif: str, utilisateur) -> Facture:
    """Annule une facture fausse, pour la refaire (décision D30 : jamais d'avoir).

    La facture garde son numéro, qui ne resservira jamais (aucun trou dans la série) ;
    elle passe « annulée », avec la date, l'auteur et le motif. Ses créances passent
    « annulées » avec le motif ; ses actes sont dé-figés, recalculés, et leurs créances
    renaissent : ils se refacturent sous un nouveau numéro. Les envois non partis de la
    facture sont annulés et le signal ``facture_annulee`` arrête ses relances. Aucune
    pièce n'est produite, aucun numéro consommé, rien n'est envoyé. Une seule transaction.

    Refusée sur une facture payée, ou qui a reçu un paiement (il faudrait d'abord annuler
    le paiement), et sur un brouillon (il s'abandonne).
    """
    from .signals import facture_annulee

    if utilisateur is None:
        raise ValueError("Une facture s'annule par un utilisateur identifié.")
    motif = (motif or "").strip()
    if not motif:
        raise ValueError("Le motif de l'annulation est obligatoire.")
    with transaction.atomic():
        facture = Facture.objects.select_for_update().select_related("patient").get(
            pk=facture.pk)
        if facture.statut == StatutFacture.PAYEE:
            raise TransitionInterdite(MESSAGE_FACTURE_PAYEE)
        if facture.statut == StatutFacture.ANNULEE:
            raise TransitionInterdite("Cette facture est déjà annulée.")
        if facture.statut not in (StatutFacture.EMISE, StatutFacture.ENVOYEE):
            raise TransitionInterdite("Seule une facture émise s'annule ; un brouillon "
                                      "s'abandonne.")
        if Creance.objects.filter(facture_id=facture.pk, allocations__isnull=False,
                                  allocations__paiement__annule_le__isnull=True).exists():
            raise TransitionInterdite(MESSAGE_PAIEMENT_RECU)
        instant = horloge.maintenant()
        facture.statut = StatutFacture.ANNULEE
        facture.annulee_le = instant
        facture.annulee_par = utilisateur
        facture.motif_annulation = motif
        facture.save(update_fields=["statut", "annulee_le", "annulee_par", "motif_annulation",
                                    "modifie_le"])
        ids_actes = []
        for creance in facture.creances.all():
            if creance.acte_id is not None:
                ids_actes.append(creance.acte_id)
            if creance.statut == StatutCreance.OUVERTE:
                creance.statut = StatutCreance.ANNULEE
                creance.motif = f"Facture {facture.numero} annulée : {motif}"[:300]
                creance.close_le = instant
                creance.save(update_fields=["statut", "motif", "close_le", "modifie_le"])
        taches.clore(cle_tache_feuille_soins(facture.pk), statut=Tache.Statut.ANNULEE,
                     utilisateur=utilisateur)
        envois_annules = _arreter_envois_de_la_facture(facture, utilisateur)
        Acte.objects.filter(pk__in=ids_actes).update(fige_le=None)
        # Journal : identifiants et montants, jamais le texte du motif.
        tracer("facture_annulee", facture, utilisateur=utilisateur, numero=facture.numero,
               total=facture.total, actes=ids_actes, envois_annules=envois_annules)
        _recalculer_et_resynchroniser(ids_actes)
        facture_annulee.send(sender=Facture, facture=facture, utilisateur=utilisateur)
    logger.info("facture annulee id=%s", facture.pk)
    return facture


# --- Attestation de droits (§6.5) -------------------------------------------------------


@dataclass(frozen=True)
class ResultatBascule:
    """Issue de la réception d'une attestation de droits.

    ``bascule_possible`` : l'acte est sur une facture totale émise non payée ; la bascule
    vers l'Assurance Maladie (annulation de la facture, puis nouvelle facturation) attend
    une confirmation
    (``basculer_apres_attestation``). ``circuit`` : circuit actuel de l'acte.
    """

    demande: DemandeAttestation
    acte_facture: bool
    bascule_possible: bool
    facture: Facture | None
    circuit: str


def _facture_emise_de(acte: Acte) -> Facture | None:
    creance = (
        Creance.objects.filter(acte=acte, debiteur=Debiteur.PAYEUR, facture__isnull=False)
        .exclude(facture__statut__in=(StatutFacture.BROUILLON, StatutFacture.ANNULEE))
        .select_related("facture").order_by("-pk").first()
    )
    return creance.facture if creance else None


def _changer_statut_attestation(demande: DemandeAttestation, statut: str, utilisateur=None,
                                **champs) -> DemandeAttestation:
    demande = DemandeAttestation.objects.select_for_update().get(pk=demande.pk)
    ancien = demande.statut
    demande.statut = statut
    for nom, valeur in champs.items():
        setattr(demande, nom, valeur)
    demande.save()
    tracer("attestation_statut", demande, utilisateur=utilisateur, de=ancien, vers=statut)
    return demande


def relancer_attestation(demande: DemandeAttestation, utilisateur=None) -> DemandeAttestation:
    """Note une relance de la demande d'attestation (demandée ou déjà relancée)."""
    with transaction.atomic():
        actuelle = DemandeAttestation.objects.get(pk=demande.pk)
        if not actuelle.en_cours:
            raise TransitionInterdite("Cette demande d'attestation est close.")
        return _changer_statut_attestation(
            demande, StatutAttestation.RELANCEE, utilisateur,
            nombre_relances=actuelle.nombre_relances + 1,
            derniere_relance_le=horloge.maintenant(),
        )


def attestation_non_obtenue(demande: DemandeAttestation, utilisateur=None) -> DemandeAttestation:
    with transaction.atomic():
        if not DemandeAttestation.objects.get(pk=demande.pk).en_cours:
            raise TransitionInterdite("Cette demande d'attestation est close.")
        return _changer_statut_attestation(demande, StatutAttestation.NON_OBTENUE, utilisateur,
                                           close_le=horloge.maintenant())


def attestation_obtenue(demande: DemandeAttestation, utilisateur) -> ResultatBascule:
    """Enregistre l'attestation sur l'acte.

    - acte pas encore facturé : la visite est recalculée (l'acte passe en C, D ou E) et
      ses créances suivent ;
    - acte facturé non payé : rien d'automatique ; la bascule est proposée ;
    - acte facturé et payé : rien, pas de bascule proposée.

    # DÉCISION PROVISOIRE : règle « à confirmer » du brief §14 (bascule par annulation de
    # la facture totale, décision D30).
    """
    with transaction.atomic():
        demande = DemandeAttestation.objects.select_for_update().get(pk=demande.pk)
        if demande.statut in (StatutAttestation.DEMANDEE, StatutAttestation.RELANCEE,
                              StatutAttestation.NON_OBTENUE):
            demande = _changer_statut_attestation(demande, StatutAttestation.OBTENUE,
                                                  utilisateur, close_le=horloge.maintenant())
        acte = Acte.objects.get(pk=demande.acte_id)
        if not acte.attestation_droits:
            acte.attestation_droits = True
            acte.save(update_fields=["attestation_droits", "modifie_le"])
            tracer("acte_attestation", acte, utilisateur=utilisateur)
        facture = _facture_emise_de(acte)
        if facture is None and not acte.est_fige:
            services_actes.recalculer_visite(acte.visite)
            synchroniser_creances(acte)
        acte.refresh_from_db()
        possible = facture is not None and facture.statut in (StatutFacture.EMISE,
                                                              StatutFacture.ENVOYEE)
        return ResultatBascule(demande=demande, acte_facture=facture is not None,
                               bascule_possible=possible, facture=facture,
                               circuit=acte.circuit)


def basculer_apres_attestation(demande: DemandeAttestation, utilisateur, *,
                               generer_pdf: GenerateurPDF | None = None) -> Facture:
    """Exécute la bascule proposée : la facture totale est annulée (décision D30, jamais
    d'avoir), l'acte recalculé (attestation présente), ses nouvelles créances créées. Rend
    la facture annulée. ``generer_pdf`` n'est plus utilisé (aucune pièce produite), gardé
    pour les appels existants. # DÉCISION PROVISOIRE (brief §14)."""
    demande = DemandeAttestation.objects.get(pk=demande.pk)
    if demande.statut != StatutAttestation.OBTENUE:
        raise TransitionInterdite("L'attestation n'est pas notée comme obtenue.")
    acte = Acte.objects.get(pk=demande.acte_id)
    facture = _facture_emise_de(acte)
    if facture is None or facture.statut not in (StatutFacture.EMISE, StatutFacture.ENVOYEE):
        raise TransitionInterdite("Aucune facture totale non payée à basculer.")
    if facture.type != TypeFacture.TOTAL:
        raise TransitionInterdite("Seule une facture du montant total se bascule.")
    if not acte.attestation_droits:
        raise TransitionInterdite("L'attestation n'est pas enregistrée sur l'acte.")
    return annuler_facture(facture, "Attestation de droits obtenue : bascule vers "
                           "l'Assurance Maladie", utilisateur)


# --- Paiement et feuille de soins papier ------------------------------------------------


def cle_tache_feuille_soins(facture_id: int) -> str:
    return f"feuille_soins:facture:{facture_id}"


def facture_payee(facture: Facture, utilisateur=None) -> Facture:
    """Passe la facture à « payée » (appelée par le rapprochement du lot 4). Pour une
    facture du montant total, la feuille de soins papier devient « à faire » (§6.5)."""
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        if facture.statut == StatutFacture.PAYEE:
            return facture
        if facture.statut not in (StatutFacture.EMISE, StatutFacture.ENVOYEE):
            raise TransitionInterdite("Seule une facture émise ou envoyée se paie.")
        facture.statut = StatutFacture.PAYEE
        facture.payee_le = horloge.maintenant()
        champs = ["statut", "payee_le", "modifie_le"]
        if facture.type == TypeFacture.TOTAL and not facture.statut_feuille_soins:
            facture.statut_feuille_soins = StatutFeuilleSoins.A_FAIRE
            champs.append("statut_feuille_soins")
        facture.save(update_fields=champs)
        if facture.statut_feuille_soins == StatutFeuilleSoins.A_FAIRE:
            # DÉCISION PROVISOIRE : le socle n'a pas de type de tâche « feuille de soins » ;
            # type « libre » avec une clé, en attendant.
            taches.ouvrir(Tache.Type.LIBRE,
                          f"Remplir et envoyer la feuille de soins de la {facture}",
                          cle=cle_tache_feuille_soins(facture.pk), objet=facture,
                          utilisateur=utilisateur)
        tracer("facture_payee", facture, utilisateur=utilisateur, total=facture.total)
    return facture


def facture_non_payee(facture: Facture, utilisateur=None) -> Facture:
    """Retour en arrière de ``facture_payee`` : le paiement a été annulé (rapprochement
    défait, chèque saisi par erreur). La facture redevient « envoyée » (ou « émise » si
    elle n'était jamais partie) et sa feuille de soins « à faire » n'a plus lieu d'être.
    Une feuille de soins déjà envoyée n'est pas touchée."""
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        if facture.statut != StatutFacture.PAYEE:
            return facture
        facture.statut = StatutFacture.ENVOYEE if facture.envoyee_le else StatutFacture.EMISE
        facture.payee_le = None
        champs = ["statut", "payee_le", "modifie_le"]
        if facture.statut_feuille_soins == StatutFeuilleSoins.A_FAIRE:
            facture.statut_feuille_soins = ""
            champs.append("statut_feuille_soins")
            taches.clore(cle_tache_feuille_soins(facture.pk), statut=Tache.Statut.ANNULEE,
                         utilisateur=utilisateur)
        facture.save(update_fields=champs)
        tracer("facture_non_payee", facture, utilisateur=utilisateur, total=facture.total)
    return facture


def marquer_feuille_soins(facture: Facture, statut: str, utilisateur) -> Facture:
    """Statut de la feuille de soins papier : à faire, envoyée, pas besoin."""
    if statut not in (StatutFeuilleSoins.A_FAIRE, StatutFeuilleSoins.ENVOYEE,
                      StatutFeuilleSoins.PAS_BESOIN):
        raise ValueError(f"Statut de feuille de soins inconnu : {statut!r}")
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        if not facture.est_emise:
            raise TransitionInterdite("Feuille de soins d'une facture émise seulement.")
        if facture.statut_feuille_soins == statut:
            return facture
        ancien = facture.statut_feuille_soins
        facture.statut_feuille_soins = statut
        facture.save(update_fields=["statut_feuille_soins", "modifie_le"])
        if statut == StatutFeuilleSoins.A_FAIRE:
            taches.ouvrir(Tache.Type.LIBRE,
                          f"Remplir et envoyer la feuille de soins de la {facture}",
                          cle=cle_tache_feuille_soins(facture.pk), objet=facture,
                          rouvrir=True, utilisateur=utilisateur)
        else:
            taches.clore(cle_tache_feuille_soins(facture.pk), utilisateur=utilisateur)
        tracer("feuille_soins_statut", facture, utilisateur=utilisateur, de=ancien, vers=statut)
    return facture
