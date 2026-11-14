"""Comptes rendus de bilan (CRBO) et fiches-patient (brief §6.9, §10, §12 lot 7).

Cycle d'un bilan :

    creer_pour_acte()             brouillon (titre, type et cotation lus sur l'acte,
                                  destinataire pré-rempli)
    copier_pour_renouvellement()  brouillon recopié du bilan précédent
    enregistrer_rubrique()        sauvegarde partielle, validée par le schéma
    modifier_cotation()           la cotation du bilan alimente l'acte (enregistrer_acte)
    finaliser()                   PDF rangé (type crbo), empreinte, contenu figé
    rouvrir()                     nouvelle révision explicite, tracée ; l'ancien PDF reste
    preparer_envoi() / envoyer()  aperçu puis confirmation : rien ne part sans elle
    generer_fiche()               fiche-patient A4, pictogrammes retenus entourés

Confidentialité (brief §10) : le journal d'audit, les journaux techniques et les libellés
de tâches ne reçoivent que des identifiants et des codes du schéma, jamais un texte saisi,
un nom de patient ni une valeur clinique.
"""
from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.actes import services as services_actes
from apps.actes.models import Acte, BasePriseEnCharge, Nomenclature, Realisation, TypeActe
from apps.documents import envois as service_envois
from apps.documents import stockage
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi, TypeDocument
from apps.referentiels.models import Canal, Contact, ContactLieu, TypeContact
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import ParametresCabinet, Tache

from . import fiche as fiche_mod
from . import rendu
from . import schema as sch
from .models import (
    Bilan,
    BilanDeglutition,
    ParametresBilans,
    RevisionBilan,
    StatutBilan,
    TypeBilan,
)

logger = logging.getLogger("ortho.bilans")

GenerateurPDF = Callable[[str, Path], object]

TYPES_ACTE_BILAN = (TypeActe.BILAN_INITIAL, TypeActe.BILAN_RENOUVELLEMENT)
TYPES_EQUIPE_SOIGNANTE = (TypeContact.IDEC, TypeContact.INFIRMIERE)
ENVOIS_EN_COURS = (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU)

# Moyen de contact d'une fiche (ordre propre au médecin, décision D22) → canal d'envoi.
CANAL_DU_PREFERE = {
    Canal.APICRYPT: CanalEnvoi.APICRYPT,
    Canal.MSSANTE: CanalEnvoi.MSSANTE,
    Canal.COURRIER: CanalEnvoi.COURRIER_SIMPLE,
    Canal.EMAIL: CanalEnvoi.EMAIL,
}
# Apicrypt et MSSanté ne sont pas reliés à l'application (brief §9) : le message préparé
# part depuis la messagerie de l'utilisatrice, qui le note ensuite envoyé d'un clic.
CANAUX_ENVOI_MANUEL = (CanalEnvoi.APICRYPT, CanalEnvoi.MSSANTE)


# --- Erreurs ---------------------------------------------------------------------------------


class ErreurBilan(Exception):
    """Base des refus métier du module (message lisible, sans donnée clinique)."""


class BilanFige(ErreurBilan):
    """Compte rendu finalisé : il se rouvre explicitement avant toute correction."""


class RubriqueInvalide(ErreurBilan):
    def __init__(self, erreurs):
        self.erreurs = list(erreurs)
        super().__init__(" ; ".join(self.erreurs))


class EnTeteIncomplete(ErreurBilan):
    def __init__(self, manquants: list[tuple[str, str]]):
        self.manquants = manquants
        super().__init__("À renseigner avant de finaliser : "
                         + ", ".join(libelle for _, libelle in manquants) + ".")


class CotationRefusee(ErreurBilan):
    """L'acte refuse la cotation (acte facturé, tarif absent…)."""


class PDFInvalide(ErreurBilan):
    pass


class EnvoiImpossible(ErreurBilan):
    pass


class EmailNonSecuriseNonConfirme(EnvoiImpossible):
    """Conservée pour compatibilité : n'est plus levée (décision D23, le compte rendu suit
    l'ordre de contact du médecin, sans confirmation supplémentaire pour l'e-mail)."""


# --- Clés et libellés de tâches (aucun nom de patient) ------------------------------------


def cle_tache_rediger(acte_id: int) -> str:
    return f"crbo:rediger:{acte_id}"


def cle_tache_envoyer(bilan_id: int) -> str:
    return f"crbo:envoyer:{bilan_id}"


def cle_tache_acces_direct(acte_id: int) -> str:
    """Tâche « CRBO au médecin traitant » ouverte par apps.ordonnances en accès direct."""
    from apps.ordonnances.services import cle_tache_crbo

    return cle_tache_crbo(acte_id)


def _designation(acte: Acte) -> str:
    return f"acte n°{acte.pk} du {acte.date:%d/%m/%Y}"


def url_bilan(bilan: Bilan) -> str:
    return reverse("bilans:bilan", args=[bilan.pk])


def url_acte(acte: Acte) -> str:
    return reverse("bilans:acte", args=[acte.pk])


def est_acte_de_bilan(acte: Acte) -> bool:
    return acte.type in TYPES_ACTE_BILAN


def synchroniser_taches(acte: Acte) -> None:
    """Tâches « CRBO à rédiger » (acte de bilan réalisé sans compte rendu finalisé) et
    « CRBO à envoyer » (compte rendu finalisé non envoyé). Idempotent."""
    if acte is None or acte.pk is None:
        return
    bilan = Bilan.objects.filter(acte_id=acte.pk).first()
    realise = acte.realisation == Realisation.REALISE
    cle = cle_tache_rediger(acte.pk)
    if est_acte_de_bilan(acte) and realise and (bilan is None or bilan.est_brouillon):
        derniere = Tache.objects.filter(cle=cle).order_by("-cree_le", "-id").first()
        # DÉCISION PROVISOIRE : comme pour les ordonnances, une tâche annulée
        # automatiquement (acte annulé puis de nouveau réalisé) est rouverte ; une tâche
        # close à la main ne l'est pas.
        taches.ouvrir(Tache.Type.CRBO, f"CRBO à rédiger : {_designation(acte)}", cle=cle,
                      objet=acte, url_cible=url_acte(acte),
                      rouvrir=derniere is not None and derniere.statut == Tache.Statut.ANNULEE)
    else:
        fait = bilan is not None and not bilan.est_brouillon
        taches.clore(cle, statut=Tache.Statut.FAITE if fait else Tache.Statut.ANNULEE)
    if bilan is not None:
        _synchroniser_envoi(bilan, acte)


def _synchroniser_envoi(bilan: Bilan, acte: Acte) -> None:
    cle = cle_tache_envoyer(bilan.pk)
    if bilan.statut == StatutBilan.FINALISE:
        derniere = Tache.objects.filter(cle=cle).order_by("-cree_le", "-id").first()
        taches.ouvrir(Tache.Type.CRBO,
                      f"CRBO à envoyer : bilan n°{bilan.pk} ({_designation(acte)})", cle=cle,
                      objet=bilan, url_cible=url_bilan(bilan),
                      rouvrir=derniere is not None and derniere.statut == Tache.Statut.ANNULEE)
    elif bilan.statut == StatutBilan.ENVOYE:
        taches.clore(cle, statut=Tache.Statut.FAITE)
    else:
        taches.clore(cle, statut=Tache.Statut.ANNULEE)


# --- Création ------------------------------------------------------------------------------


def _actif(contact: Contact | None) -> Contact | None:
    return contact if contact is not None and contact.archive_le is None else None


def destinataire_par_defaut(acte: Acte) -> Contact | None:
    """Prescripteur de l'acte, sinon prescripteur habituel, sinon médecin traitant.

    En accès direct, le compte rendu va au médecin traitant (brief §6.3) : il passe
    en tête.
    """
    patient = acte.patient
    ordre = [acte.prescripteur, patient.prescripteur_habituel, patient.medecin_traitant]
    if acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT:
        ordre.insert(0, patient.medecin_traitant)
    for contact in ordre:
        if _actif(contact) is not None:
            return contact
    return None


def _indications_de(acte: Acte) -> str:
    """Texte de la prescription lu sur l'ordonnance de l'acte (saisi une seule fois)."""
    try:
        from apps.ordonnances.services import ordonnance_courante
    except ImportError:  # pragma: no cover - module livré au lot 5
        return ""
    ordonnance = ordonnance_courante(acte)
    return (ordonnance.indication or "").strip() if ordonnance is not None else ""


def _exiger_utilisateur(utilisateur) -> None:
    if utilisateur is None:
        raise ValueError("Action réservée à un utilisateur identifié.")


def creer_pour_acte(acte: Acte, utilisateur) -> Bilan:
    """Bilan brouillon de l'acte (le même s'il existe déjà)."""
    _exiger_utilisateur(utilisateur)
    acte = Acte.objects.select_related("patient__prescripteur_habituel",
                                       "patient__medecin_traitant", "prescripteur").get(pk=acte.pk)
    if not est_acte_de_bilan(acte):
        raise ErreurBilan("Seul un acte de bilan (initial ou renouvellement) a un compte rendu.")
    with transaction.atomic():
        existant = Bilan.objects.filter(acte=acte).first()
        if existant is not None:
            return existant
        bilan = Bilan.objects.create(
            acte=acte,
            type_bilan=TypeBilan.DEGLUTITION,
            titre=sch.TITRE_DEGLUTITION,
            indications=_indications_de(acte),
            destinataire=destinataire_par_defaut(acte),
        )
        BilanDeglutition.objects.create(bilan=bilan, version_schema=sch.VERSION_COURANTE,
                                        donnees={})
        tracer("bilan_cree", bilan, utilisateur=utilisateur, acte=acte.pk,
               version_schema=sch.VERSION_COURANTE)
        synchroniser_taches(acte)
    logger.info("bilan cree id=%s acte=%s", bilan.pk, acte.pk)
    return bilan


def precedents_possibles(bilan: Bilan):
    """Comptes rendus finalisés du même patient, antérieurs à ce bilan, du plus récent."""
    acte = bilan.acte
    return (Bilan.objects.filter(acte__patient_id=acte.patient_id,
                                 statut__in=(StatutBilan.FINALISE, StatutBilan.ENVOYE),
                                 acte__date__lte=acte.date)
            .exclude(pk=bilan.pk).select_related("acte").order_by("-acte__date", "-pk"))


def copier_pour_renouvellement(precedent: Bilan, acte: Acte, utilisateur) -> Bilan:
    """Un renouvellement part d'une copie du bilan précédent (brief §6.9).

    Recopie les données communes (sauf titre, indications et destinataire, propres au
    nouvel acte) et les rubriques ; le nouveau bilan est rattaché par ``precedent`` et
    reste modifiable sans toucher l'original. Les rubriques que la version courante du
    schéma ne connaît plus sont laissées de côté.
    # DÉCISION PROVISOIRE : seul un compte rendu finalisé (ou envoyé) sert de modèle.
    """
    _exiger_utilisateur(utilisateur)
    precedent = Bilan.objects.select_related("acte", "deglutition").get(pk=precedent.pk)
    acte = Acte.objects.get(pk=acte.pk)
    if precedent.est_brouillon:
        raise ErreurBilan("Le bilan précédent n'est pas finalisé.")
    if precedent.acte.patient_id != acte.patient_id:
        raise ErreurBilan("Le bilan précédent concerne un autre patient.")
    if precedent.acte_id == acte.pk:
        raise ErreurBilan("Un bilan ne se copie pas sur lui-même.")
    with transaction.atomic():
        bilan = creer_pour_acte(acte, utilisateur)
        bilan = Bilan.objects.select_for_update().get(pk=bilan.pk)
        if not bilan.est_brouillon:
            raise BilanFige("Compte rendu finalisé : rouvrez-le avant de le remplacer.")
        version = sch.VERSION_COURANTE
        schema = sch.schema(version)
        copiees, ecartees = {}, 0
        for code, valeur in (precedent.deglutition.donnees or {}).items():
            try:
                rubrique = schema.rubrique(code)
            except KeyError:
                ecartees += 1
                continue
            if sch.valider_rubrique(rubrique, valeur):
                ecartees += 1
                continue
            copiees[code] = valeur
        for champ in ("observations_generales", "conclusion", "projet_therapeutique"):
            setattr(bilan, champ, getattr(precedent, champ))
        bilan.copie_equipe_soignante = precedent.copie_equipe_soignante
        bilan.precedent = precedent
        bilan.save()
        deglutition = bilan.deglutition
        deglutition.version_schema = version
        deglutition.donnees = copiees
        deglutition.save()
        tracer("bilan_copie", bilan, utilisateur=utilisateur, precedent=precedent.pk,
               rubriques=len(copiees), ecartees=ecartees)
    return bilan


# --- Saisie --------------------------------------------------------------------------------


def _brouillon(bilan: Bilan) -> Bilan:
    bilan = Bilan.objects.select_related("deglutition", "acte").get(pk=bilan.pk)
    if not bilan.est_brouillon:
        raise BilanFige("Compte rendu finalisé : rouvrez-le pour le corriger.")
    return bilan


def enregistrer_rubrique(bilan: Bilan, code: str, valeur, utilisateur) -> BilanDeglutition:
    """Sauvegarde partielle d'une rubrique, validée par le schéma du bilan."""
    with transaction.atomic():
        bilan = _brouillon(bilan)
        deglutition = BilanDeglutition.objects.select_for_update().get(bilan=bilan)
        schema = deglutition.schema
        try:
            rubrique = schema.rubrique(code)
        except KeyError:
            raise RubriqueInvalide([f"rubrique inconnue : {code}"]) from None
        erreurs = sch.valider_rubrique(rubrique, valeur)
        if erreurs:
            raise RubriqueInvalide(erreurs)
        normalisee = sch.normaliser(rubrique, valeur)
        donnees = dict(deglutition.donnees or {})
        if normalisee is None:
            donnees.pop(code, None)
        else:
            donnees[code] = normalisee
        if donnees != deglutition.donnees:
            deglutition.donnees = donnees
            deglutition.save(update_fields=["donnees", "modifie_le"])
            tracer("bilan_rubrique", bilan, utilisateur=utilisateur, rubrique=code)
    return deglutition


# Textes communs du bilan qu'un service peut écrire (assistant : propositions acceptées).
CHAMPS_TEXTE_COMMUNS = ("observations_generales", "conclusion", "projet_therapeutique",
                        "notes_dictees")


def enregistrer_texte(bilan: Bilan, champ: str, texte: str, utilisateur) -> Bilan:
    """Texte commun du bilan (conclusion, projet thérapeutique…, notes libres), comme
    l'édition en ligne : brouillon seulement, trace au journal du NOM du champ, jamais du
    texte."""
    if champ not in CHAMPS_TEXTE_COMMUNS:
        raise ErreurBilan("Ce champ ne s'écrit pas ici.")
    if not isinstance(texte, str):
        raise RubriqueInvalide([f"{champ} : texte attendu"])
    texte = texte.strip()
    if len(texte) > sch.LONGUEUR_TEXTE_MAX:
        raise RubriqueInvalide([f"{champ} : texte trop long ({sch.LONGUEUR_TEXTE_MAX} "
                                "caractères au plus)"])
    with transaction.atomic():
        bilan = _brouillon(bilan)
        bilan = Bilan.objects.select_for_update().get(pk=bilan.pk)
        if getattr(bilan, champ) != texte:
            setattr(bilan, champ, texte)
            bilan.save(update_fields=[champ, "modifie_le"])
            tracer("modification", bilan, utilisateur=utilisateur, champ=champ)
    return bilan


def oublier_propositions(bilan: Bilan, utilisateur) -> None:
    """Compte rendu figé : les demandes encore en file auprès de l'assistant sont
    annulées et ses propositions encore ouvertes deviennent périmées (rien ne
    réapparaît si le compte rendu est rouvert plus tard)."""
    try:
        from apps.assistant import services as assistant
        from apps.assistant.models import (
            STATUTS_OUVERTS,
            DemandeIA,
            Proposition,
            StatutProposition,
        )
    except ImportError:  # pragma: no cover - assistant absent
        return
    filtre = {"objet_type": Bilan._meta.label_lower, "objet_id": bilan.pk}
    for demande in DemandeIA.objects.filter(statut__in=STATUTS_OUVERTS, **filtre):
        try:
            assistant.annuler(demande, utilisateur)
        except ValidationError:
            pass
    # Le socle n'offre pas (encore) de service « périmer » : mise à jour directe, sans
    # contenu au journal.
    Proposition.objects.filter(statut=StatutProposition.PROPOSEE, **filtre).update(
        statut=StatutProposition.PERIMEE, decidee_le=horloge.maintenant())


def modifier_cotation(bilan: Bilan, utilisateur, *, nomenclature: Nomenclature | None = None,
                      type_acte: str | None = None) -> Acte:
    """La cotation saisie sur le bilan alimente l'acte : passe par ``enregistrer_acte``
    (validation, recalcul de la visite) ; un acte facturé la refuse."""
    _exiger_utilisateur(utilisateur)
    if type_acte is not None and type_acte not in TYPES_ACTE_BILAN:
        raise CotationRefusee("Un compte rendu porte sur un bilan initial ou de renouvellement.")
    with transaction.atomic():
        bilan = _brouillon(bilan)
        acte = Acte.objects.select_related("visite__lieu", "patient").get(pk=bilan.acte_id)
        if acte.est_fige:
            raise CotationRefusee(services_actes.MESSAGE_ACTE_FIGE)
        avant = (acte.nomenclature_id, acte.type)
        if nomenclature is not None:
            acte.nomenclature = nomenclature
        if type_acte is not None:
            acte.type = type_acte
        if (acte.nomenclature_id, acte.type) == avant:
            return acte
        try:
            acte = services_actes.enregistrer_acte(acte)
        except ValidationError as erreur:
            raise CotationRefusee(" ".join(erreur.messages)) from None
        except LookupError as erreur:
            raise CotationRefusee(str(erreur)) from None
        tracer("bilan_cotation", bilan, utilisateur=utilisateur, acte=acte.pk,
               nomenclature=acte.nomenclature_id, type=acte.type)
    return acte


# --- Finalisation ----------------------------------------------------------------------------


def manquants_entete(bilan: Bilan) -> list[tuple[str, str]]:
    """Rubriques obligatoires (titre, en-tête) encore vides : (code, libellé)."""
    bilan = Bilan.objects.select_related("acte__patient", "acte__nomenclature",
                                         "destinataire", "deglutition").get(pk=bilan.pk)
    manquants = []
    if not (bilan.titre or "").strip():
        manquants.append(("titre", "Titre"))
    for rubrique in bilan.deglutition.schema.rubriques:
        if rubrique.obligatoire and not rendu.lignes_rubrique(bilan, rubrique):
            manquants.append((rubrique.code, rubrique.libelle))
    return manquants


def _generateur_par_defaut() -> GenerateurPDF:
    from apps.documents.pdf import html_vers_pdf

    return html_vers_pdf


def _produire_pdf(html: str, generer_pdf: GenerateurPDF, *, type_document: str, nom: str,
                  patient):
    with tempfile.TemporaryDirectory(prefix="ortho-bilan-") as dossier:
        chemin = Path(dossier) / "piece.pdf"
        generer_pdf(html, chemin)
        if not chemin.is_file():
            raise PDFInvalide("Le générateur n'a produit aucun fichier.")
        with open(chemin, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise PDFInvalide("Le fichier produit n'est pas un PDF.")
        return stockage.ranger(chemin, type=type_document, nom=nom, patient=patient)


def _retirer_fichier(document) -> None:
    """Après l'échec d'une transaction : le Document n'existe plus en base, son fichier non plus."""
    try:
        document.chemin_absolu.unlink(missing_ok=True)
    except (OSError, ValueError):
        logger.warning("bilans fichier_orphelin document=%s", document.pk)


def nom_fichier_crbo(bilan: Bilan) -> str:
    """« CRBO-Déglutition-NOM Prénom-jj-mm-aa.pdf », comme l'Apps Script actuel (annexe D)."""
    acte = bilan.acte
    return f"CRBO-Déglutition-{acte.patient.reference}-{acte.date:%d-%m-%y}.pdf"


def nom_fichier_fiche(bilan: Bilan) -> str:
    acte = bilan.acte
    return f"Fiche-patient déglutition-{acte.patient.reference}-{acte.date:%d-%m-%y}.pdf"


def finaliser(bilan: Bilan, utilisateur, *, generer_pdf: GenerateurPDF | None = None) -> Bilan:
    """Contrôle l'en-tête, produit et range le PDF (type crbo), fige le compte rendu.

    Tout ou rien : si le PDF échoue, le bilan reste brouillon et aucun fichier ne reste.
    """
    _exiger_utilisateur(utilisateur)
    generer_pdf = generer_pdf or _generateur_par_defaut()
    document = None
    try:
        with transaction.atomic():
            bilan = Bilan.objects.select_for_update().get(pk=bilan.pk)
            if not bilan.est_brouillon:
                raise BilanFige("Ce compte rendu est déjà finalisé.")
            manquants = manquants_entete(bilan)
            if manquants:
                raise EnTeteIncomplete(manquants)
            bilan = Bilan.objects.select_related("acte__patient").get(pk=bilan.pk)
            document = _produire_pdf(rendu.html_crbo(bilan), generer_pdf,
                                     type_document=TypeDocument.CRBO,
                                     nom=nom_fichier_crbo(bilan), patient=bilan.acte.patient)
            bilan.document = document
            bilan.empreinte_pdf = document.empreinte
            bilan.statut = StatutBilan.FINALISE
            bilan.finalise_le = horloge.maintenant()
            bilan.save(update_fields=["document", "empreinte_pdf", "statut", "finalise_le",
                                      "modifie_le"])
            tracer("bilan_finalise", bilan, utilisateur=utilisateur, revision=bilan.revision,
                   document=document.pk, empreinte=document.empreinte,
                   version_schema=bilan.deglutition.version_schema)
            synchroniser_taches(bilan.acte)
            oublier_propositions(bilan, utilisateur)
    except BaseException:
        if document is not None:
            _retirer_fichier(document)
        raise
    logger.info("bilan finalise id=%s document=%s", bilan.pk, document.pk)
    return bilan


def rouvrir(bilan: Bilan, motif: str, utilisateur) -> Bilan:
    """Rouvre un compte rendu finalisé pour le corriger : nouvelle révision explicite.

    # DÉCISION PROVISOIRE : le PDF finalisé reste archivé (RevisionBilan) ; les envois
    # préparés et non partis sont annulés ; le motif est conservé sur la révision, jamais
    # recopié au journal. Un compte rendu déjà envoyé se rouvre aussi : la version
    # corrigée devra être envoyée de nouveau.
    """
    _exiger_utilisateur(utilisateur)
    motif = (motif or "").strip()
    if not motif:
        raise ErreurBilan("Indiquez le motif de la correction.")
    with transaction.atomic():
        bilan = Bilan.objects.select_for_update().select_related("acte").get(pk=bilan.pk)
        if bilan.est_brouillon:
            raise ErreurBilan("Ce compte rendu est déjà en cours de rédaction.")
        maintenant = horloge.maintenant()
        archive = RevisionBilan.objects.create(
            bilan=bilan, numero=bilan.revision, document=bilan.document,
            empreinte_pdf=bilan.empreinte_pdf, finalise_le=bilan.finalise_le,
            rouvert_le=maintenant, rouvert_par=utilisateur, motif=motif,
        )
        for envoi in envois_de(bilan).filter(statut__in=ENVOIS_EN_COURS):
            service_envois.annuler(envoi, utilisateur)
        ancien_document = bilan.document_id
        bilan.statut = StatutBilan.BROUILLON
        bilan.revision += 1
        bilan.document = None
        bilan.empreinte_pdf = ""
        bilan.finalise_le = None
        bilan.save(update_fields=["statut", "revision", "document", "empreinte_pdf",
                                  "finalise_le", "modifie_le"])
        tracer("bilan_rouvert", bilan, utilisateur=utilisateur, revision=bilan.revision,
               revision_archivee=archive.pk, document_archive=ancien_document)
        taches.ouvrir(Tache.Type.CRBO, f"CRBO à rédiger : {_designation(bilan.acte)}",
                      cle=cle_tache_rediger(bilan.acte_id), objet=bilan.acte,
                      url_cible=url_bilan(bilan), rouvrir=True, utilisateur=utilisateur)
        synchroniser_taches(bilan.acte)
    return bilan


# --- Fiche-patient -----------------------------------------------------------------------------


def generer_fiche(bilan: Bilan, utilisateur, *, generer_pdf: GenerateurPDF | None = None):
    """Fiche-patient déglutition (une page A4, pictogrammes retenus entourés)."""
    _exiger_utilisateur(utilisateur)
    generer_pdf = generer_pdf or _generateur_par_defaut()
    document = None
    try:
        with transaction.atomic():
            bilan = Bilan.objects.select_related("acte__patient", "deglutition").get(pk=bilan.pk)
            document = _produire_pdf(rendu.html_fiche(bilan), generer_pdf,
                                     type_document=TypeDocument.FICHE_PATIENT,
                                     nom=nom_fichier_fiche(bilan), patient=bilan.acte.patient)
            deglutition = bilan.deglutition
            deglutition.document_fiche = document
            deglutition.save(update_fields=["document_fiche", "modifie_le"])
            tracer("fiche_patient_generee", bilan, utilisateur=utilisateur,
                   document=document.pk, pictogrammes=len(fiche_mod.pictogrammes_retenus(bilan)))
    except BaseException:
        if document is not None:
            _retirer_fichier(document)
        raise
    return document


# --- Envoi -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CanalPossible:
    canal: str
    libelle: str
    adresse: str
    securise: bool
    prefere: bool  # premier moyen joignable dans l'ordre du médecin

    @property
    def non_securise(self) -> bool:
        # Information seulement (décision D23 : plus d'avertissement ni de confirmation).
        return not self.securise


def envois_de(bilan: Bilan):
    return Envoi.objects.filter(objet_type=Bilan._meta.label_lower, objet_id=bilan.pk)


def contacts_equipe(bilan: Bilan) -> list[Contact]:
    """IDEC et infirmières rattachés au lieu de la visite (copie à l'équipe soignante)."""
    lieu_id = Acte.objects.filter(pk=bilan.acte_id).values_list("visite__lieu_id", flat=True)[0]
    ids = ContactLieu.objects.filter(lieu_id=lieu_id, archive_le__isnull=True).values("contact_id")
    return list(Contact.objects.actifs().filter(pk__in=ids, type__in=TYPES_EQUIPE_SOIGNANTE)
                .order_by("nom", "prenom"))


def ordre_par_defaut() -> list[str]:
    """Ordre par défaut des moyens de contact : celui des demandes aux médecins
    (paramètres des ordonnances ; e-mail, Apicrypt, MSSanté, courrier)."""
    from apps.ordonnances.demandes import ordre_par_defaut as ordre_ordonnances

    return ordre_ordonnances()


def canaux_possibles(bilan: Bilan, destinataire: Contact | None = None) -> list[CanalPossible]:
    """Canaux joignables pour ce destinataire (le médecin du bilan par défaut), dans
    l'ordre de sa fiche (décision D23 : ``Contact.canaux_ordonnes``, complété par l'ordre
    par défaut). Le premier est proposé d'office. Aucun avertissement ni confirmation
    supplémentaire pour l'e-mail : l'aperçu et la confirmation de tout envoi restent."""
    contact = destinataire or Bilan.objects.select_related("destinataire").get(
        pk=bilan.pk).destinataire
    if contact is None:
        return []
    ordre = []
    for valeur in contact.canaux_ordonnes(ordre_par_defaut()):
        canal = CANAL_DU_PREFERE.get(valeur)
        if canal is not None and canal not in ordre:
            ordre.append(canal)
    possibles = []
    for canal in ordre:
        try:
            adresse = service_envois.adresse_du_contact(contact, canal)
        except service_envois.AdresseManquante:
            continue
        possibles.append(CanalPossible(
            canal=canal, libelle=CanalEnvoi(canal).label, adresse=adresse,
            securise=canal != CanalEnvoi.EMAIL, prefere=not possibles,
        ))
    return possibles


def _texte(modele: str, valeurs: dict) -> str:
    try:
        return modele.format(**valeurs)
    except (KeyError, IndexError, ValueError):
        logger.warning("bilans modele_message_invalide")
        return modele


def _message(bilan: Bilan, canal: str) -> tuple[str, str]:
    parametres = ParametresBilans.charger()
    cabinet = ParametresCabinet.charger()
    patient = bilan.acte.patient
    valeurs = {
        "date_bilan": f"{bilan.acte.date:%d/%m/%Y}",
        "patient": patient.reference,
        "naissance": f"{patient.date_naissance:%d/%m/%Y}" if patient.date_naissance else "—",
        "signature": cabinet.signature_comptes_rendus
        or " ".join(p for p in (cabinet.prenom, cabinet.nom) if p),
    }
    # Décision D23 : le même message pour tous les canaux, e-mail compris (il nomme le
    # patient). Les anciens textes « e-mail ordinaire » restent en base, inutilisés.
    return _texte(parametres.objet_envoi, valeurs), _texte(parametres.corps_envoi, valeurs)


def _destinataire_permis(bilan: Bilan, contact: Contact) -> None:
    if contact.pk == bilan.destinataire_id:
        return
    if contact.pk in {c.pk for c in contacts_equipe(bilan)}:
        if not bilan.copie_equipe_soignante:
            raise EnvoiImpossible("La copie à l'équipe soignante n'est pas prévue sur ce "
                                  "compte rendu : rouvrez-le pour la cocher.")
        return
    raise EnvoiImpossible("Destinataire hors du médecin du bilan et de l'équipe soignante.")


def preparer_envoi(bilan: Bilan, canal: str, *, destinataire: Contact | None = None,
                   email_non_securise_confirme: bool = False) -> Envoi:
    """Prépare l'envoi du compte rendu finalisé (statut ``a_confirmer`` : rien ne part).

    Chaque destinataire (médecin, puis chaque membre de l'équipe soignante choisi) a son
    propre envoi, confirmé séparément. Un envoi en cours identique est rendu tel quel.
    ``email_non_securise_confirme`` : accepté et ignoré (décision D23).
    """
    bilan = Bilan.objects.select_related("acte__patient", "destinataire", "document").get(
        pk=bilan.pk)
    if bilan.est_brouillon or bilan.document_id is None:
        raise EnvoiImpossible("Finalisez le compte rendu avant de l'envoyer.")
    contact = destinataire or bilan.destinataire
    if contact is None:
        raise EnvoiImpossible("Choisissez le médecin destinataire du compte rendu.")
    _destinataire_permis(bilan, contact)
    possibles = {c.canal: c for c in canaux_possibles(bilan, contact)}
    if canal not in possibles:
        raise EnvoiImpossible("Ce canal n'est pas disponible pour ce destinataire.")
    with transaction.atomic():
        en_cours = envois_de(bilan).filter(statut__in=ENVOIS_EN_COURS, canal=canal,
                                           destinataire=contact, pieces=bilan.document).first()
        if en_cours is not None:
            return en_cours
        objet, corps = _message(bilan, canal)
        envoi = service_envois.preparer(canal=canal, destinataire=contact, objet=objet,
                                        corps=corps, pieces=[bilan.document], objet_lie=bilan)
        tracer("crbo_envoi_prepare", bilan, envoi=envoi.pk, canal=canal,
               destinataire=contact.pk, equipe=contact.pk != bilan.destinataire_id)
    return envoi


def _envoi_du_bilan(bilan: Bilan, envoi: Envoi) -> Envoi:
    envoi = Envoi.objects.get(pk=envoi.pk)
    if envoi.objet_type != Bilan._meta.label_lower or envoi.objet_id != bilan.pk:
        raise EnvoiImpossible("Cet envoi ne concerne pas ce compte rendu.")
    return envoi


def _apres_envoi(bilan: Bilan, envoi: Envoi, utilisateur) -> None:
    """Statut du bilan et tâches après un envoi parti."""
    if envoi.statut != StatutEnvoi.ENVOYE:
        return
    with transaction.atomic():
        bilan = Bilan.objects.select_for_update().select_related("acte__patient").get(
            pk=bilan.pk)
        tracer("crbo_envoye", bilan, utilisateur=utilisateur, envoi=envoi.pk,
               canal=envoi.canal, destinataire=envoi.destinataire_id, simule=envoi.simule)
        if envoi.destinataire_id == bilan.destinataire_id and bilan.statut == StatutBilan.FINALISE:
            bilan.statut = StatutBilan.ENVOYE
            bilan.save(update_fields=["statut", "modifie_le"])
            tracer("bilan_statut", bilan, utilisateur=utilisateur, de=StatutBilan.FINALISE,
                   vers=StatutBilan.ENVOYE)
        acte = bilan.acte
        # Accès direct : le CRBO doit parvenir au médecin traitant (brief §6.3).
        if (acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT
                and envoi.destinataire_id is not None
                and envoi.destinataire_id == acte.patient.medecin_traitant_id):
            taches.clore(cle_tache_acces_direct(acte.pk), statut=Tache.Statut.FAITE,
                         utilisateur=utilisateur)
        synchroniser_taches(acte)


def rattraper_envois(bilan: Bilan) -> Bilan:
    """Un envoi confirmé hors ligne part plus tard (``expedier_en_attente``) : à
    l'ouverture du bilan, son statut et ses tâches rattrapent les envois partis depuis."""
    bilan = Bilan.objects.get(pk=bilan.pk)
    if bilan.statut != StatutBilan.FINALISE or bilan.document_id is None:
        return bilan
    parti = envois_de(bilan).filter(statut=StatutEnvoi.ENVOYE,
                                    destinataire_id=bilan.destinataire_id,
                                    pieces=bilan.document_id).first()
    if parti is not None:
        _apres_envoi(bilan, parti, None)
    return Bilan.objects.get(pk=bilan.pk)


def envoyer(bilan: Bilan, envoi: Envoi, utilisateur, *,
            email_non_securise_confirme: bool = False) -> Envoi:
    """« Confirmer et envoyer » : seule action qui fait partir le compte rendu, après
    l'aperçu (brief §1). ``email_non_securise_confirme`` : accepté et ignoré (D23).

    Lève EnvoiNonConfirme (via apps.documents) si rien n'est confirmé.
    """
    _exiger_utilisateur(utilisateur)
    bilan = Bilan.objects.get(pk=bilan.pk)
    envoi = _envoi_du_bilan(bilan, envoi)
    if envoi.statut == StatutEnvoi.A_CONFIRMER and (
            bilan.document_id is None or not envoi.pieces.filter(pk=bilan.document_id).exists()):
        raise EnvoiImpossible("Le compte rendu a été rouvert : préparez de nouveau l'envoi.")
    envoi = service_envois.confirmer(envoi, utilisateur)
    envoi = service_envois.expedier(envoi)
    _apres_envoi(bilan, envoi, utilisateur)
    return envoi


def noter_envoi_manuel(bilan: Bilan, envoi: Envoi, utilisateur) -> Envoi:
    """Envoi Apicrypt (depuis APImail) ou MSSanté (depuis la messagerie MSSanté) fait à
    la main, noté d'un clic (brief §9)."""
    _exiger_utilisateur(utilisateur)
    bilan = Bilan.objects.get(pk=bilan.pk)
    envoi = _envoi_du_bilan(bilan, envoi)
    if envoi.canal not in CANAUX_ENVOI_MANUEL:
        raise EnvoiImpossible("Seul un envoi Apicrypt ou MSSanté se note fait à la main.")
    envoi = service_envois.enregistrer_envoi_manuel(envoi, utilisateur)
    _apres_envoi(bilan, envoi, utilisateur)
    return envoi


def annuler_envoi(bilan: Bilan, envoi: Envoi, utilisateur) -> Envoi:
    _exiger_utilisateur(utilisateur)
    envoi = _envoi_du_bilan(Bilan.objects.get(pk=bilan.pk), envoi)
    return service_envois.annuler(envoi, utilisateur)
