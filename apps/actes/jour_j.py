"""Le jour J de la visite (décisions D75 et D88 du 15/11/2026) : services de « Ma journée ».

Décisions de l'utilisateur : « Le jour J, dans le tableau de bord, il y a noté : Ehpad XXX
puis des bilans vides ont été créés à partir du modèle puisque la demande en mentionnait 3 ;
comme il est possible qu'un 4e s'ajoute on doit pouvoir en créer un rapidement.
L'utilisateur clique sur le bilan 1 : scanne l'ordonnance si elle n'a pas été envoyée,
l'IA lit l'ordonnance et crée la fiche patient, la fiche acte, la fiche médecin si besoin et
rapproche tout. L'utilisateur fait son bilan. » — « "Bilan fait" n'est pas un bouton : cela
découle du bilan rempli dans le logiciel. La carte Vitale se note à tout moment. Le type de
bilan se choisit à chaque ajout. »

- Un « bilan vide » est une demande de bilan planifiée dont le patient n'est pas nommé
  (``Demande.sans_nom``) ; « + Ajouter un bilan » en crée un de plus (``ajouter_bilan``).
- Carte Vitale notée avant l'acte : ``Demande.carte_vitale_lue`` (``noter_vitale``),
  reportée sur l'acte à sa création (``demandes.creer_acte``). Décision D137 (23/11/2026) :
  l'attestation de droits aussi (``Demande.attestation_droits_lue``, ``noter_attestation``).
- Décision D136 (23/11/2026) : « premier bilan » ou « renouvellement » choisi à chaque
  ajout (``ajouter_bilan``, ``type_bilan_choisi``), gardé sur la demande
  (``Demande.type_bilan_prevu``, changeable par ``fixer_type_bilan``) et reporté sur le
  type de l'acte à sa création. Les demandes créées d'office gardent « premier bilan ».
- Ordonnance scannée d'un bilan vide : rangée telle quelle dans le dossier du lieu
  (``garder_photo``), lue par l'assistant quand il est joignable
  (``lecture_bilan_vide``), qui dépose les fiches à relire.
- Patient identifié (fiche relue, ou saisi à la main) : ``apres_identification`` range la
  photo comme ordonnance du patient (import habituel : contrôle et lecture), passe la
  fiche du médecin sur l'ordonnance, et prépare le bilan (acte + compte rendu).
- « Commencer le bilan » : ``commencer`` crée l'acte (réalisé) et le compte rendu.

Rien ne se supprime ; journal d'audit : identifiants et codes seulement.
"""
from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.socle import horloge
from apps.socle.journal import tracer
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

from . import demandes as dem
from . import lecture_bilan_vide as lecture
from .models import (
    NOM_A_IDENTIFIER,
    TYPES_BILAN,
    Acte,
    CanalDemande,
    Demande,
    GrilleTarifaire,
    Nomenclature,
    StatutDemande,
    TarifActe,
    TypeActe,
    TypeNomenclature,
    Visite,
)

logger = logging.getLogger("ortho.actes")

ERREURS_METIER = (dem.DemandeInvalide, ValidationError, FaitsIncoherents,
                  AucuneGrilleEnVigueur, LookupError)
MESSAGE_TYPE = "Choisissez le type de bilan."
# Décision D136 : demandé à chaque ajout d'un bilan, rien n'est coché d'office.
MESSAGE_TYPE_BILAN = "Choisissez « Premier bilan » ou « Renouvellement »."
MESSAGE_SANS_RENOUVELLEMENT = ("Ce type de bilan n'a pas de tarif de renouvellement : "
                               "choisissez « Premier bilan ».")
TYPES_DE_BILAN_PREVUS = frozenset(valeur for valeur, _ in TYPES_BILAN)


def message_erreur(erreur) -> str:
    if isinstance(erreur, ValidationError):
        return " ".join(erreur.messages)
    return str(erreur)


def types_de_bilan():
    """Types de bilan proposés à chaque ajout (D88 : rien n'est choisi d'office)."""
    return Nomenclature.objects.actives().filter(type=TypeNomenclature.BILAN).order_by("libelle")


def type_de_bilan(pk) -> Nomenclature:
    try:
        pk = int(pk)
    except (TypeError, ValueError):
        raise dem.DemandeInvalide(MESSAGE_TYPE) from None
    nomenclature = types_de_bilan().filter(pk=pk).first()
    if nomenclature is None:
        raise dem.DemandeInvalide(MESSAGE_TYPE)
    return nomenclature


def type_bilan_choisi(valeur) -> str:
    """« Premier bilan » ou « Renouvellement » envoyé par l'écran (D136) ; rien de choisi,
    ou une valeur inconnue : refusé avec un message simple."""
    if valeur not in TYPES_DE_BILAN_PREVUS:
        raise dem.DemandeInvalide(MESSAGE_TYPE_BILAN)
    return valeur


def renouvellement_possible(nomenclature: Nomenclature | None, jour) -> bool:
    """Le type de bilan a-t-il un tarif de renouvellement dans la grille en vigueur à cette
    date ? Sans type ou sans grille, on ne refuse rien ici : l'acte le dira à sa création
    (``Acte.clean``)."""
    if nomenclature is None:
        return True
    try:
        grille = GrilleTarifaire.objects.en_vigueur(jour)
    except AucuneGrilleEnVigueur:
        return True
    return TarifActe.objects.filter(grille=grille, nomenclature=nomenclature,
                                    renouvellement=True).exists()


def _verifier_type_bilan(nomenclature, type_bilan: str, jour) -> None:
    type_bilan_choisi(type_bilan)
    if (type_bilan == TypeActe.BILAN_RENOUVELLEMENT
            and not renouvellement_possible(nomenclature, jour)):
        raise dem.DemandeInvalide(MESSAGE_SANS_RENOUVELLEMENT)


def fixer_type_bilan(demande: Demande, type_bilan: str, utilisateur=None) -> Demande:
    """« Premier bilan » ou « Renouvellement » d'une demande pas encore commencée (D136 :
    changeable d'un toucher sur la carte). Une fois l'acte créé, c'est le type de l'acte
    qui se change (``services.enregistrer_acte``)."""
    with transaction.atomic():
        demande = (Demande.objects.select_for_update().select_related("visite")
                   .get(pk=demande.pk))
        if demande.acte_id is not None:
            raise dem.DemandeInvalide("Le bilan est commencé : son type se change sur l'acte.")
        if not demande.ouverte:
            raise dem.DemandeInvalide("Cette demande n'est plus ouverte.")
        jour = demande.visite.date if demande.visite_id else horloge.aujourdhui()
        nomenclature = (Nomenclature.objects.filter(pk=demande.nomenclature_prevue_id).first()
                        if demande.nomenclature_prevue_id else None)
        _verifier_type_bilan(nomenclature, type_bilan, jour)
        if demande.type_bilan_prevu != type_bilan:
            avant = demande.type_bilan_prevu
            demande.type_bilan_prevu = type_bilan
            demande.save(update_fields=["type_bilan_prevu", "modifie_le"])
            tracer("demande_type_bilan_prevu", demande, utilisateur=utilisateur, de=avant,
                   vers=type_bilan)
    return demande


# --- Pièces notées avant le bilan (carte Vitale D88, attestation de droits D137) ------------

# Pièce → (champ de la demande, champ de l'acte, action du journal, nom pour les messages).
PIECES = {
    "carte_vitale": ("carte_vitale_lue", "carte_vitale", "demande_vitale", "la carte Vitale"),
    "attestation": ("attestation_droits_lue", "attestation_droits", "demande_attestation",
                    "l'attestation de droits"),
}


def noter_piece(demande: Demande, piece: str, valeur: bool, utilisateur=None) -> Demande:
    """Carte Vitale (D88) ou attestation de droits (D137) notée sur une demande sans acte :
    à tout moment, même avant le bilan. Une fois l'acte créé, c'est l'acte qui porte
    l'information (``services.enregistrer_acte``)."""
    champ, _, action, nom = PIECES[piece]
    with transaction.atomic():
        demande = Demande.objects.select_for_update().get(pk=demande.pk)
        if demande.acte_id is not None:
            raise dem.DemandeInvalide(f"Le bilan est commencé : {nom} se note sur son acte.")
        if not demande.ouverte:
            raise dem.DemandeInvalide("Cette demande n'est plus ouverte.")
        if getattr(demande, champ) != valeur:
            setattr(demande, champ, valeur)
            demande.save(update_fields=[champ, "modifie_le"])
            tracer(action, demande, utilisateur=utilisateur, valeur=valeur)
    return demande


def noter_vitale(demande: Demande, valeur: bool, utilisateur=None) -> Demande:
    """« Carte Vitale lue » sur une demande sans acte (D88 : à tout moment)."""
    return noter_piece(demande, "carte_vitale", valeur, utilisateur)


def noter_attestation(demande: Demande, valeur: bool, utilisateur=None) -> Demande:
    """« Attestation de droits » sur une demande sans acte (D137 : comme la carte Vitale)."""
    return noter_piece(demande, "attestation", valeur, utilisateur)


# --- Ajouter un bilan -------------------------------------------------------------------------


def ajouter_bilan(visite: Visite, nomenclature: Nomenclature, *, patient=None,
                  type_bilan: str = TypeActe.BILAN_INITIAL, utilisateur=None) -> Demande:
    """Un bilan de plus dans la visite : une demande « sur place », planifiée sur cette
    visite, pour ce patient ou « patient à identifier » (bilan vide). Le type de bilan est
    obligatoire (D88) ; « premier bilan » ou « renouvellement » aussi, à l'écran (D136 :
    la vue ``journee.ajouter_bilan`` refuse l'ajout tant qu'il n'est pas choisi). Appelée
    par programme sans ce choix, « premier bilan » d'office."""
    if nomenclature is None:
        raise dem.DemandeInvalide(MESSAGE_TYPE)
    _verifier_type_bilan(nomenclature, type_bilan, visite.date)
    with transaction.atomic():
        demande = dem.creer_demande(
            date=horloge.aujourdhui(), canal=CanalDemande.SUR_PLACE,
            motif=dem.parametres().motif_par_defaut, patient=patient,
            nom_patient_libre="" if patient is not None else NOM_A_IDENTIFIER,
            lieu=visite.lieu, nomenclature_prevue=nomenclature, type_bilan_prevu=type_bilan,
            utilisateur=utilisateur)
        dem.planifier([demande], visite.date, visite.lieu, utilisateur)
    logger.info("journee_bilan_ajoute visite=%s demande=%s type=%s", visite.pk, demande.pk,
                type_bilan)
    return Demande.objects.get(pk=demande.pk)


def fixer_type(demande: Demande, nomenclature: Nomenclature, utilisateur=None) -> Demande:
    """Type de bilan d'une demande qui n'en a pas encore (ou à corriger avant l'acte)."""
    with transaction.atomic():
        demande = Demande.objects.select_for_update().get(pk=demande.pk)
        if demande.acte_id is not None or not demande.ouverte:
            raise dem.DemandeInvalide("Le bilan est commencé : son type se corrige sur l'acte.")
        if demande.nomenclature_prevue_id != nomenclature.pk:
            demande.nomenclature_prevue = nomenclature
            demande.save(update_fields=["nomenclature_prevue", "modifie_le"])
            tracer("demande_type_bilan", demande, utilisateur=utilisateur,
                   nomenclature=nomenclature.pk)
    return demande


# --- Ordonnance scannée d'un bilan vide -----------------------------------------------------


def garder_photo(demande: Demande, contenu: bytes, *, extension: str, utilisateur=None):
    """Ordonnance scannée d'un bilan dont le patient n'est pas encore identifié : rangée
    telle quelle dans le dossier du lieu et gardée sur la demande ; l'assistant est invité
    à la lire (s'il est allumé). Une nouvelle photo remplace le lien vers la précédente,
    qui reste rangée. Patient déjà identifié : import habituel dans son dossier."""
    from apps.documents.models import TypeDocument
    from apps.documents.stockage import ranger

    demande = Demande.objects.select_related("lieu").get(pk=demande.pk)
    if demande.patient_id is not None:
        return dem.importer_ordonnance(demande, contenu, extension=extension,
                                       utilisateur=utilisateur)
    if not demande.ouverte:
        raise dem.DemandeInvalide("Cette demande n'est plus ouverte.")
    if demande.lieu is None:
        raise dem.DemandeInvalide("Précisez d'abord le lieu de cette demande.")
    nom = f"ordonnance-a-identifier-{horloge.aujourdhui():%Y-%m-%d}{extension}"
    document = ranger(contenu, type=TypeDocument.ORDONNANCE, nom=nom, lieu=demande.lieu)
    with transaction.atomic():
        demande = Demande.objects.select_for_update().get(pk=demande.pk)
        ancien = demande.photo_ordonnance_id
        demande.photo_ordonnance = document
        demande.save(update_fields=["photo_ordonnance", "modifie_le"])
        tracer("demande_photo_ordonnance", demande, utilisateur=utilisateur,
               document=document.pk, remplace=ancien)
        try:
            with transaction.atomic():
                lecture.demander(demande, utilisateur)
        except Exception as erreur:  # l'assistant ne doit jamais empêcher le scan
            logger.warning("bilan_vide lecture non demandee demande=%s (%s)", demande.pk,
                           type(erreur).__name__)
    return document


# --- Patient identifié : la suite -------------------------------------------------------------


def _importer_photo(demande: Demande, utilisateur):
    from apps.documents.stockage import ouvrir
    from apps.ordonnances.forms import type_de_fichier

    contenu = ouvrir(demande.photo_ordonnance).read_bytes()
    trouve = type_de_fichier(contenu[:16])
    if trouve is None:
        raise dem.DemandeInvalide("La photo de l'ordonnance n'est ni une image ni un PDF.")
    return dem.importer_ordonnance(demande, contenu, extension=trouve[0],
                                   utilisateur=utilisateur)


def _fiche_medecin_vers_ordonnance(demande: Demande, ordonnance, utilisateur) -> None:
    """La fiche à relire du médecin lu sur la photo passe sur l'ordonnance : relue, elle en
    deviendra le prescripteur (et le médecin du patient, s'il n'en a pas)."""
    from apps.assistant.models import DemandeIA
    from apps.referentiels import fiches_proposees as fiches

    for proposition in fiches.ouvertes(objet=demande):
        try:
            fiche = fiches.lire(proposition)
        except LookupError:
            continue
        if fiche.role != lecture.ROLE_MEDECIN or fiche.genre.code != "contact":
            continue
        origine_pk = (proposition.demande.entree or {}).get("origine")
        origine = DemandeIA.objects.filter(pk=origine_pk).first() if origine_pk else None
        patient = ordonnance.patient
        fiches.proposer(
            "contact", fiche.valeurs, objet=ordonnance,
            cibles={"ordonnance": ordonnance.pk, "patient": patient.pk,
                    "lieu": patient.lieu_de_vie_id},
            role=lecture.ROLE_MEDECIN, libelle=proposition.libelle,
            explication=lecture.EXPLICATION_MEDECIN, origine=origine, utilisateur=utilisateur)
    fiches.retirer(demande, lecture.ROLE_MEDECIN, utilisateur=utilisateur)


def bilan_a_preparer(demande: Demande) -> bool:
    """La photo d'un bilan vide a été scannée le jour de la visite (ou avant) : une fois le
    patient identifié, l'acte et le compte rendu se préparent d'office. Pas si un choix
    reste à faire (type de bilan, partie de l'établissement : D12)."""
    from apps.referentiels.forms import entites_a_choisir

    if (demande.photo_ordonnance_id is None or demande.patient_id is None
            or demande.acte_id is not None or demande.statut != StatutDemande.PLANIFIEE
            or demande.visite_id is None or demande.nomenclature_prevue_id is None):
        return False
    if demande.visite.date > horloge.aujourdhui():
        return False
    return not entites_a_choisir(demande.patient, demande.visite.lieu)


def apres_identification(demande: Demande, utilisateur=None) -> None:
    """Appelée par ``demandes.identifier_patient`` (fiche relue, ou choix à la main).

    Les fiches « patient » encore ouvertes de la demande et sa lecture en file n'ont plus
    d'objet. Bilan vide scanné : la photo devient l'ordonnance du patient (import
    habituel : verdict « à contrôler », lecture par l'assistant), la fiche du médecin
    passe sur l'ordonnance, puis l'acte et le compte rendu sont préparés. Jamais
    bloquant : un refus du métier laisse la carte « Commencer le bilan » (journal
    technique sans contenu)."""
    from apps.referentiels import fiches_proposees as fiches

    demande = Demande.objects.select_related("patient", "visite__lieu").get(pk=demande.pk)
    fiches.retirer(demande, lecture.ROLE_PATIENT, utilisateur=utilisateur)
    lecture.abandonner(demande, utilisateur)
    if demande.photo_ordonnance_id is None:
        return
    if demande.ordonnance_id is None and demande.ouverte:
        from apps.documents.stockage import DocumentAltere
        from apps.ordonnances.services import OrdonnanceInvalide

        try:
            with transaction.atomic():
                ordonnance = _importer_photo(demande, utilisateur)
                _fiche_medecin_vers_ordonnance(demande, ordonnance, utilisateur)
        except ERREURS_METIER + (OSError, DocumentAltere, OrdonnanceInvalide) as erreur:
            logger.warning("bilan_vide ordonnance non rangee demande=%s (%s)", demande.pk,
                           type(erreur).__name__)
            return
        demande.refresh_from_db()
    if bilan_a_preparer(demande) and utilisateur is not None:
        try:
            with transaction.atomic():
                commencer(demande, utilisateur)
        except ERREURS_METIER as erreur:
            logger.warning("bilan_vide bilan non prepare demande=%s (%s)", demande.pk,
                           type(erreur).__name__)


# --- Commencer le bilan --------------------------------------------------------------------------


def commencer(demande: Demande, utilisateur) -> Acte:
    """« Commencer le bilan » : l'acte (réalisé, carte Vitale reportée, ordonnance déjà
    reçue rattachée) puis le compte rendu brouillon, prêt à remplir. Déjà commencé :
    l'acte existant. Lève ``DemandeInvalide``, ``ValidationError``…"""
    from apps.bilans import services as bilans

    demande = Demande.objects.select_related("acte").get(pk=demande.pk)
    if demande.acte_id is not None:
        acte = demande.acte
    else:
        acte = dem.creer_acte(demande, utilisateur)
    if bilans.est_acte_de_bilan(acte) and utilisateur is not None:
        try:
            bilans.creer_pour_acte(acte, utilisateur)
        except bilans.ErreurBilan as erreur:
            raise dem.DemandeInvalide(str(erreur)) from None
    return acte
