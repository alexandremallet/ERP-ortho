"""Fiche de saisie Soins 2000 d'un acte (brief §6.10, annexe A).

``etapes(acte)`` rend les quatorze étapes de l'annexe A, dans l'ordre des écrans de
Soins 2000, chacune avec le geste à faire et les valeurs à saisir. Sans ordonnance
conforme le jour de l'acte, la fiche s'arrête après l'étape 3 (dernier paragraphe de
l'annexe A).

``ce_qui_manque(acte)`` liste ce qui empêche une saisie complète.

Lecture seule : rien n'est écrit, ni en base ni sur le disque. L'image de l'ordonnance
n'est jamais modifiée, la fiche en donne seulement le chemin. Le code porteur de la
carte CPS n'apparaît nulle part : l'étape 2 dit qu'il n'est jamais stocké.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from apps.actes.models import Acte, BasePriseEnCharge, CircuitFacturation, EtatOrdonnance
from apps.documents.models import CheminHorsDocuments, Document
from apps.documents.stockage import DocumentAltere, ouvrir
from apps.facturation.messages import date_fr, euros, nombre_fr
from apps.ordonnances.services import ordonnance_courante
from regles.circuits import MOTIF_ALD_A_PRECISER
from regles.ordonnances import NonConformite

logger = logging.getLogger("ortho.soins2000")

# Circuits facturés à l'Assurance Maladie (brief §7) : la saisie peut aller au bout.
CIRCUITS_ASSURANCE_MALADIE = (CircuitFacturation.C, CircuitFacturation.D)

# Lettre-clé des actes d'orthophonie (brief §4) : un libellé, pas un tarif.
LETTRE_CLE = "AMO"

A_RENSEIGNER = "à renseigner"
OUI, NON = "oui", "non"

MENTION_BROUILLON = (
    "Acte en brouillon dans Soins 2000, lié à la carte Vitale ; les étapes 4 à 14 se "
    "feront à réception de l'ordonnance."
)
# Décision D90 (« je passe la carte Vitale mais je ne télétransmets pas de suite ») :
# l'acte attend son ordonnance ; rien ne part vers l'Assurance Maladie avant son retour.
MENTION_NE_PAS_TELETRANSMETTRE = (
    "Carte Vitale lue : la facture se prépare dans Soins 2000, mais ne la télétransmettez "
    "pas. Attendez le retour de l'ordonnance en règle."
)
MENTION_DEPLACEMENT_EN_ATTENTE = (
    "Le déplacement (forfait et kilomètres) sera facturé avec cet acte, au retour de "
    "l'ordonnance portant la mention « à domicile »."
)
MANQUE_MENTION_A_DOMICILE = "Mention « à domicile » demandée au médecin"
MENTION_CODE_CPS = "Aucune : le code n'est jamais stocké"
MENTION_IMAGE_NON_REDRESSEE = "image non redressée"
MENTION_IMAGE_INVALIDE = "fichier introuvable ou modifié depuis son rangement"
MENTION_ACCES_DIRECT = "Accès direct : sans ordonnance"
MENTION_SANS_DEPLACEMENT = "Sans objet : le déplacement n'est pas facturé sur cet acte"
CONSIGNE_SCOR = "Cocher « SCOR -> le patient ne peut pas signer »"
CONSIGNE_CARTE = "Cocher « carte Vitale »"

# Gestes de l'annexe A, repris mot pour mot, dans l'ordre des écrans de Soins 2000.
GESTES = {
    1: "Brancher le lecteur, carte CPS déjà en place ; insérer la carte Vitale",
    2: "« + ordo », puis « lire la carte Vitale » ; saisir le code porteur CPS ; OK",
    3: "Choisir le bénéficiaire si la carte en porte plusieurs ; accepter la création du "
       "patient s'il est inconnu",
    4: "Onglet « Prescription », chevron « prescripteur » ; sélectionner le médecin par la "
       "flèche à gauche de son nom",
    5: "S'il est absent : « + prescripteur », saisir nom, prénom, identification ADELI ou "
       "RPPS, « accès annuaire », puis le sélectionner",
    6: "Champ « prescrite le »",
    7: "Champ « début des actes »",
    8: "Sous-onglet « scanner », « importer/exporter », « importer une image » ; choisir le "
       "fichier ; « valider »",
    9: "Encart « maladie » : cocher « (4) Soins conformes au protocole ALD »",
    10: "Premier patient de la visite dont l'ordonnance mentionne « à domicile » : cocher "
        "« domicile » et « facturer déplacement »",
    11: "« > pas d'IK » ; champ « Plaine total A/R » ; cliquer « facturation moins de 4 km » ; OK",
    12: "« + nomenclature » : choisir l'acte par la flèche à gauche de son libellé",
    13: "« planifier les séances »",
    14: "« facturer » ; cocher « carte Vitale » si elle est dans le lecteur, sinon « SCOR -> "
        "le patient ne peut pas signer » ; OK",
}


@dataclass(frozen=True)
class Valeur:
    """Une valeur de la colonne de droite de l'annexe A.

    ``copiable`` : la fiche propose un bouton « Copier ». ``manquante`` : valeur absente
    de l'application, signalée « à renseigner ».
    """

    libelle: str
    texte: str
    copiable: bool = False
    manquante: bool = False


@dataclass(frozen=True)
class Etape:
    numero: int
    geste: str
    valeurs: list[Valeur] = field(default_factory=list)
    note: str = ""


@dataclass(frozen=True)
class ImageOrdonnance:
    """Image à importer dans Soins 2000 (étape 8) : l'export redressé s'il existe."""

    document: Document
    chemin: Path | None
    redressee: bool
    intacte: bool


# --- Lectures ------------------------------------------------------------------------


def _acte(acte: Acte) -> Acte:
    return Acte.objects.select_related(
        "patient", "prescripteur", "nomenclature", "grille", "visite__lieu",
    ).get(pk=acte.pk)


def saisie_complete_possible(acte: Acte) -> bool:
    """Vrai si les quatorze étapes peuvent se faire : circuit C ou D (brief §7)."""
    return acte.circuit in CIRCUITS_ASSURANCE_MALADIE


def sur_ordonnance(acte: Acte) -> bool:
    return acte.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE


def prescripteur(acte: Acte, ordonnance=None):
    """Prescripteur de l'acte, sinon celui de son ordonnance courante.

    # DÉCISION PROVISOIRE : repli sur le prescripteur de l'ordonnance quand l'acte n'en
    # porte pas (information saisie une fois, jamais ressaisie : brief §2).
    """
    if acte.prescripteur_id is not None:
        return acte.prescripteur
    if ordonnance is not None and ordonnance.prescripteur_id is not None:
        return ordonnance.prescripteur
    return None


def image_ordonnance(acte: Acte, ordonnance=None) -> ImageOrdonnance | None:
    """Image de l'ordonnance courante : l'export orienté pour l'import SCOR s'il existe,
    sinon le scan d'origine. Le fichier est seulement lu (empreinte vérifiée)."""
    if ordonnance is None:
        ordonnance = ordonnance_courante(acte)
    if ordonnance is None:
        return None
    redressee = ordonnance.document_export_id is not None
    document = ordonnance.document_export if redressee else ordonnance.document
    try:
        chemin = ouvrir(document)
        intacte = True
    except DocumentAltere:
        intacte = False
        try:
            chemin = document.chemin_absolu
        except CheminHorsDocuments:
            chemin = None
    if not intacte:
        logger.warning("soins2000 image_invalide acte=%s document=%s", acte.pk, document.pk)
    return ImageOrdonnance(document=document, chemin=chemin, redressee=redressee, intacte=intacte)


def km_factures(acte: Acte) -> Decimal | None:
    """Km facturés attendus : km aller-retour − abattement de la grille de l'acte, jamais
    négatif (brief §7 Déplacement, règle 3). None si un des deux manque."""
    if acte.km_aller_retour is None or acte.grille_id is None:
        return None
    return max(Decimal(acte.km_aller_retour) - Decimal(acte.grille.abattement_km), Decimal(0))


def km_lieu(acte: Acte) -> Decimal | None:
    if acte.km_aller_retour is not None:
        return Decimal(acte.km_aller_retour)
    km = acte.visite.lieu.km_aller_retour
    return Decimal(km) if km is not None else None


def total_attendu(acte: Acte) -> Decimal:
    """Acte + déplacement : le montant que Soins 2000 doit afficher."""
    return Decimal(acte.montant_acte) + Decimal(acte.indemnite_forfaitaire) + Decimal(
        acte.indemnite_kilometrique
    )


def mention_a_domicile_demandee(acte: Acte, ordonnance=None) -> bool:
    """Le dernier contrôle de l'ordonnance courante de l'acte lui trouve la mention « à
    domicile » absente : elle est demandée au médecin (décision D90 ; à domicile, pour
    chaque ordonnance qui ne la porte pas, décision D126)."""
    if ordonnance is None:
        ordonnance = ordonnance_courante(acte)
    if ordonnance is None:
        return False
    resultat = (ordonnance.controles or {}).get(str(acte.pk)) or {}
    return NonConformite.MENTION_A_DOMICILE_ABSENTE.value in (
        resultat.get("non_conformites") or ())


def note_attente(acte: Acte) -> str:
    """Note de l'étape 3 quand la saisie s'arrête là (annexe A, décision D90) : la carte
    Vitale est lue, la facture attend dans Soins 2000 et ne se télétransmet pas avant le
    retour de l'ordonnance ; le déplacement suit l'acte qui le porte."""
    morceaux = []
    if acte.carte_vitale:
        morceaux.append(MENTION_NE_PAS_TELETRANSMETTRE)
    morceaux.append(MENTION_BROUILLON)
    if acte.porte_deplacement and acte.circuit == CircuitFacturation.E:
        morceaux.append(MENTION_DEPLACEMENT_EN_ATTENTE)
    return " ".join(morceaux)


def cotation(acte: Acte) -> str:
    if acte.coefficient is None:
        return ""
    return f"{LETTRE_CLE} {nombre_fr(acte.coefficient)}"


# --- Ce qui manque ---------------------------------------------------------------------


def ce_qui_manque(acte: Acte) -> list[str]:
    """Ce qui manque à l'acte pour une saisie complète dans Soins 2000, dans l'ordre des
    étapes de l'annexe A."""
    acte = _acte(acte)
    manques: list[str] = []
    if acte.patient.date_naissance is None:
        manques.append("Date de naissance du patient")
    ordonnance = ordonnance_courante(acte) if sur_ordonnance(acte) else None
    if sur_ordonnance(acte):
        medecin = prescripteur(acte, ordonnance)
        if medecin is None:
            manques.append("Prescripteur absent")
        elif not (medecin.adeli or medecin.rpps):
            # L'un des deux suffit à identifier le prescripteur (brief §4).
            manques.append("ADELI ou RPPS du prescripteur")
        if acte.etat_ordonnance == EtatOrdonnance.ABSENTE:
            manques.append("Ordonnance absente")
        elif acte.etat_ordonnance == EtatOrdonnance.NON_CONFORME:
            manques.append("Ordonnance non conforme")
            if mention_a_domicile_demandee(acte, ordonnance):
                manques.append(MANQUE_MENTION_A_DOMICILE)
        image = image_ordonnance(acte, ordonnance)
        if acte.etat_ordonnance != EtatOrdonnance.ABSENTE:
            if image is None:
                manques.append("Image de l'ordonnance non rangée")
            elif not image.intacte:
                manques.append("Image de l'ordonnance introuvable ou modifiée")
            elif not image.redressee:
                manques.append("Image non redressée pour l'import SCOR")
    # DÉCISION PROVISOIRE : l'ALD à préciser (motif du circuit E) est signalée ici,
    # puisqu'elle bloque l'étape 9 tant que le médecin n'a pas répondu.
    if MOTIF_ALD_A_PRECISER in (acte.motifs_circuit or []):
        manques.append("ALD à préciser")
    # DÉCISION PROVISOIRE : les km du lieu ne manquent qu'à l'acte qui porte le
    # déplacement (seul à les saisir, étape 11).
    if acte.porte_deplacement and km_lieu(acte) is None:
        manques.append("Km aller-retour du lieu inconnus")
    return manques


# --- Étapes --------------------------------------------------------------------------


def _valeur_ou_manque(libelle: str, texte: str, copiable: bool = True) -> Valeur:
    if texte:
        return Valeur(libelle, texte, copiable=copiable)
    return Valeur(libelle, A_RENSEIGNER, copiable=False, manquante=True)


def _etapes_patient(acte: Acte) -> list[Etape]:
    patient = acte.patient
    return [
        Etape(1, GESTES[1], []),
        Etape(2, GESTES[2], [Valeur("Code porteur", MENTION_CODE_CPS)]),
        Etape(3, GESTES[3], [
            _valeur_ou_manque("Nom", patient.nom),
            _valeur_ou_manque("Prénom", patient.prenom),
            _valeur_ou_manque("Date de naissance", date_fr(patient.date_naissance)),
        ]),
    ]


def _etapes_prescription(acte: Acte, ordonnance) -> list[Etape]:
    if not sur_ordonnance(acte):
        # Question ouverte : l'annexe A ne décrit pas la saisie d'un acte en accès direct.
        sans = [Valeur("Prescription", MENTION_ACCES_DIRECT)]
        return [
            Etape(4, GESTES[4], sans),
            Etape(5, GESTES[5], sans),
            Etape(6, GESTES[6], sans),
            Etape(7, GESTES[7], [_valeur_ou_manque("Début des actes", date_fr(acte.date))]),
            Etape(8, GESTES[8], sans),
        ]
    medecin = prescripteur(acte, ordonnance)
    if medecin is None:
        etape4 = [Valeur("Prescripteur", A_RENSEIGNER, manquante=True)]
        etape5 = [Valeur(libelle, A_RENSEIGNER, manquante=True)
                  for libelle in ("Nom", "Prénom", "ADELI", "RPPS")]
    else:
        etape4 = [_valeur_ou_manque("Prescripteur", medecin.nom)]
        etape5 = [
            _valeur_ou_manque("Nom", medecin.nom),
            _valeur_ou_manque("Prénom", medecin.prenom),
            _valeur_ou_manque("ADELI", medecin.adeli),
            _valeur_ou_manque("RPPS", medecin.rpps),
        ]
    date_ordonnance = ordonnance.date_ordonnance if ordonnance is not None else None
    image = image_ordonnance(acte, ordonnance)
    if image is None:
        etape8 = [Valeur("Image de l'ordonnance", A_RENSEIGNER, manquante=True)]
    else:
        etape8 = [_valeur_ou_manque("Image de l'ordonnance",
                                    str(image.chemin) if image.chemin else "")]
        if not image.redressee:
            etape8.append(Valeur("Attention", MENTION_IMAGE_NON_REDRESSEE, manquante=True))
        if not image.intacte:
            etape8.append(Valeur("Attention", MENTION_IMAGE_INVALIDE, manquante=True))
    return [
        Etape(4, GESTES[4], etape4),
        Etape(5, GESTES[5], etape5),
        Etape(6, GESTES[6], [_valeur_ou_manque("Prescrite le", date_fr(date_ordonnance))]),
        Etape(7, GESTES[7], [_valeur_ou_manque("Début des actes", date_fr(acte.date))]),
        Etape(8, GESTES[8], etape8),
    ]


def _etapes_facturation(acte: Acte) -> list[Etape]:
    if acte.ald_en_rapport is None:
        ald = Valeur("Soins conformes au protocole ALD", A_RENSEIGNER, manquante=True)
    else:
        ald = Valeur("Soins conformes au protocole ALD", OUI if acte.ald_en_rapport else NON)

    if acte.porte_deplacement:
        km = km_lieu(acte)
        factures = km_factures(acte)
        etape11 = [
            _valeur_ou_manque("Plaine total A/R (km)", nombre_fr(km) if km is not None else ""),
            _valeur_ou_manque("Km facturés attendus",
                              nombre_fr(factures) if factures is not None else "", copiable=False),
        ]
    else:
        etape11 = [Valeur("Indemnités kilométriques", MENTION_SANS_DEPLACEMENT)]

    carte = bool(acte.carte_vitale)
    etape14 = [
        Valeur("Carte Vitale présente", OUI if carte else NON),
        Valeur("Consigne", CONSIGNE_CARTE if carte else CONSIGNE_SCOR),
        Valeur("Part CPAM attendue", euros(acte.part_cpam)),
        Valeur("Total acte + déplacement", euros(total_attendu(acte))),
    ]
    return [
        Etape(9, GESTES[9], [ald]),
        Etape(10, GESTES[10], [
            Valeur("Domicile et facturer déplacement", OUI if acte.porte_deplacement else NON),
        ]),
        Etape(11, GESTES[11], etape11),
        Etape(12, GESTES[12], [
            _valeur_ou_manque("Cotation", cotation(acte)),
            _valeur_ou_manque("Libellé", acte.nomenclature.libelle),
        ]),
        Etape(13, GESTES[13], [_valeur_ou_manque("Date de la séance", date_fr(acte.date))]),
        Etape(14, GESTES[14], etape14),
    ]


def etapes(acte: Acte) -> list[Etape]:
    """Les étapes de l'annexe A pour cet acte, dans l'ordre des écrans de Soins 2000.

    Les quatorze si l'acte est en circuit C ou D ; sinon (ordonnance absente ou non
    conforme, ALD à préciser) les trois premières, la troisième portant la note
    ``note_attente`` (carte lue, ne pas télétransmettre, ``MENTION_BROUILLON``).
    """
    acte = _acte(acte)
    debut = _etapes_patient(acte)
    if not saisie_complete_possible(acte):
        troisieme = debut[-1]
        debut[-1] = Etape(troisieme.numero, troisieme.geste, troisieme.valeurs,
                          note=note_attente(acte))
        return debut
    ordonnance = ordonnance_courante(acte) if sur_ordonnance(acte) else None
    return [*debut, *_etapes_prescription(acte, ordonnance), *_etapes_facturation(acte)]
