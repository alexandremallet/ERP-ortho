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
    lignes_envoi() / choisir_envoi()   cases « envoyer le compte rendu » sous le bilan
                                  (décision D83) : elles ne font que CHOISIR
    preparer_envois_choisis() / confirmer_envois_choisis()
                                  un seul aperçu de tous les envois cochés, une seule
                                  confirmation (on peut en décocher au dernier moment)
    generer_fiche()               fiche-patient A4, pictogrammes retenus entourés

Confidentialité (brief §10) : le journal d'audit, les journaux techniques et les libellés
de tâches ne reçoivent que des identifiants et des codes du schéma, jamais un texte saisi,
un nom de patient ni une valeur clinique.
"""
from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.actes import services as services_actes
from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    Nomenclature,
    Realisation,
    TypeActe,
    Visite,
)
from apps.documents import envois as service_envois
from apps.documents import stockage
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi, TypeDocument
from apps.referentiels.models import (
    Canal,
    Contact,
    ContactLieu,
    ContactPatient,
    RoleContact,
    TypeContact,
)
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import ParametresCabinet, Tache
from connecteurs.base import ConnecteurReelIndisponible
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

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


class CotationRefusee(ErreurBilan):
    """L'acte refuse la cotation (acte facturé, tarif absent…)."""


class DateRefusee(ErreurBilan):
    """La date du bilan (celle de l'acte) n'a pas pu être changée : message en clair."""


class PDFInvalide(ErreurBilan):
    pass


class CompteRenduTropLong(ErreurBilan):
    """Décision D133 : même au plus petit texte permis, le compte rendu dépasse deux pages."""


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
    """Texte de la prescription lu sur l'ordonnance de l'acte (saisi une seule fois) ; à
    défaut, le motif de la demande de bilan qui a mené à l'acte (décision D82 : l'en-tête
    est pré-rempli avec ce que le logiciel sait déjà, et reste modifiable).

    # DÉCISION PROVISOIRE : le motif court de la demande (« Bilan de déglutition ») sert
    # d'indication quand l'ordonnance n'en donne pas ; l'orthophoniste le corrige au besoin.
    """
    try:
        from apps.ordonnances.services import ordonnance_courante
    except ImportError:  # pragma: no cover - module livré au lot 5
        ordonnance = None
    else:
        ordonnance = ordonnance_courante(acte)
    texte = (ordonnance.indication or "").strip() if ordonnance is not None else ""
    if texte:
        return texte
    demandes = getattr(acte, "demandes", None)
    if demandes is None:
        return ""
    demande = demandes.exclude(motif="").order_by("-date", "-pk").first()
    return (demande.motif or "").strip() if demande is not None else ""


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
            # Noté « fait hors du logiciel » (D153) : trame vide, rien à recopier.
            .exclude(statut=StatutBilan.ENVOYE, document__isnull=True)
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
        # Décision D134 : un précédent « presbyphagie » avec un degré (version 4) perd son
        # degré ; un degré sans trouble reste, le trouble sera demandé.
        copiees = sch.accorder_diagnostic(schema, copiees)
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
    """Sauvegarde partielle d'une rubrique, validée par le schéma du bilan.

    Décision D134 (version 5) : un degré est refusé quand le trouble coché est la
    presbyphagie ; cocher « presbyphagie » efface le degré déjà coché (le commentaire du
    diagnostic reste)."""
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
        if code == sch.SEVERITE and sch.degre_interdit(schema, donnees):
            raise RubriqueInvalide([sch.MESSAGE_PRESBYPHAGIE_SANS_DEGRE])
        accordees = sch.accorder_diagnostic(schema, donnees)
        degre_efface = accordees != donnees
        donnees = accordees
        if donnees != deglutition.donnees:
            deglutition.donnees = donnees
            deglutition.save(update_fields=["donnees", "modifie_le"])
            tracer("bilan_rubrique", bilan, utilisateur=utilisateur, rubrique=code)
            if degre_efface:
                tracer("bilan_rubrique", bilan, utilisateur=utilisateur, rubrique=sch.SEVERITE)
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
    except ImportError:  # pragma: no cover - assistant absent
        return
    assistant.perimer(bilan, utilisateur=utilisateur)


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


# Décision D116 (22/11/2026) : la date du bilan se change directement sur le compte rendu.
# Il n'y a qu'UNE date, celle de l'acte : elle passe par ``enregistrer_acte`` (tarif en
# vigueur à la date, visite, déplacement, circuit), exactement comme depuis l'acte.
MESSAGE_DATE_ACTE_FIGE = (
    "Ce bilan est déjà facturé : sa date figure sur la facture et ne se change plus ici. "
    "Pour la corriger, annulez d'abord la facture, changez la date, puis refaites la "
    "facture.")
MESSAGE_DATE_BILAN_FINALISE = (
    "Compte rendu finalisé : sa date ne se change plus. Pour la corriger, rouvrez le "
    "compte rendu (en bas de page), puis changez la date.")
MESSAGE_DATE_VIDE = "Indiquez la date du bilan."
# Décision D127 (22/11/2026, question 46, point 4, « non on n'empêche rien ») : une date
# après aujourd'hui est acceptée sur le compte rendu, comme sur l'acte.


@dataclass
class ChangementDate:
    """Résultat d'un changement de date : l'acte relu, et s'il a changé de visite."""
    acte: Acte
    change: bool = False
    visite_changee: bool = False
    visite_creee: bool = False


def modifier_date(bilan: Bilan, nouvelle_date, utilisateur) -> ChangementDate:
    """Change la date du bilan, c'est-à-dire celle de son acte.

    Comme depuis l'écran de l'acte : l'acte passe à la visite du même lieu à la nouvelle
    date (créée au besoin), les deux visites sont recalculées (déplacement, circuit, tarif
    en vigueur à la date) et le journal reçoit les mêmes traces (« modification » du champ
    ``date`` de l'acte, « circuit_acte » si le circuit change). Refus en clair
    (``DateRefusee`` ou ``BilanFige``) : compte rendu finalisé, acte facturé, date vide,
    ou refus du calcul (aucun tarif à cette date…). Une date après aujourd'hui est
    acceptée (décision D127)."""
    _exiger_utilisateur(utilisateur)
    if nouvelle_date is None:
        raise DateRefusee(MESSAGE_DATE_VIDE)
    with transaction.atomic():
        bilan = Bilan.objects.select_related("acte").get(pk=bilan.pk)
        if not bilan.est_brouillon:
            raise BilanFige(MESSAGE_DATE_BILAN_FINALISE)
        acte = Acte.objects.select_related("visite__lieu", "patient").get(pk=bilan.acte_id)
        if acte.est_fige:
            raise DateRefusee(MESSAGE_DATE_ACTE_FIGE)
        if nouvelle_date == acte.date:
            return ChangementDate(acte=acte)
        circuit_avant, visite_avant = acte.circuit, acte.visite_id
        porteur_avant = acte.visite.acte_porteur_id
        visite_existait = Visite.objects.filter(date=nouvelle_date,
                                                lieu_id=acte.visite.lieu_id).exists()
        acte.date = nouvelle_date
        try:
            acte = services_actes.enregistrer_acte(acte)
        except ValidationError as erreur:
            raise DateRefusee(" ".join(erreur.messages)) from None
        except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
            raise DateRefusee(str(erreur)) from None
        # Mêmes traces que l'écran de l'acte (apps.actes.views.champ_acte).
        tracer("modification", acte, utilisateur=utilisateur, champ="date")
        if acte.circuit != circuit_avant:
            tracer("circuit_acte", acte, utilisateur=utilisateur,
                   de=circuit_avant, vers=acte.circuit)
        visite_apres = Visite.objects.get(pk=acte.visite_id)
        if acte.visite_id == visite_avant and visite_apres.acte_porteur_id != porteur_avant:
            tracer("deplacement_porteur", visite_apres, utilisateur=utilisateur,
                   de=porteur_avant, vers=visite_apres.acte_porteur_id,
                   en_attente=visite_apres.deplacement_en_attente)
        tracer("bilan_date", bilan, utilisateur=utilisateur, acte=acte.pk)
    logger.info("bilan date bilan=%s acte=%s", bilan.pk, acte.pk)
    acte = Acte.objects.select_related("visite__lieu", "patient").get(pk=acte.pk)
    return ChangementDate(acte=acte, change=True,
                          visite_changee=acte.visite_id != visite_avant,
                          visite_creee=not visite_existait)


# --- Finalisation ----------------------------------------------------------------------------


def manquants_entete(bilan: Bilan) -> list[tuple[str, str]]:
    """Ce qui est laissé vide dans l'en-tête et le diagnostic : (code, libellé). Simple
    rappel avant de terminer (décision D152, qui remplace l'exigence de D134) : aucun champ
    de la trame n'est obligatoire. Le trouble laissé vide n'est toujours pas déduit."""
    bilan = Bilan.objects.select_related("acte__patient", "acte__nomenclature",
                                         "destinataire", "deglutition").get(pk=bilan.pk)
    manquants = []
    if not (bilan.titre or "").strip():
        manquants.append(("titre", "Titre"))
    schema = bilan.deglutition.schema
    for rubrique in schema.rubriques:
        if rubrique.obligatoire and not rendu.lignes_rubrique(bilan, rubrique):
            manquants.append((rubrique.code, rubrique.libelle))
    manquants += sch.manques_diagnostic(schema, bilan.deglutition.donnees)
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
    """Produit et range le PDF (type crbo), fige le compte rendu.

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
            bilan = Bilan.objects.select_related("acte__patient").get(pk=bilan.pk)
            document = _produire_pdf(rendu.html_crbo(bilan), generer_pdf,
                                     type_document=TypeDocument.CRBO,
                                     nom=nom_fichier_crbo(bilan), patient=bilan.acte.patient)
            # Décision D133 : jamais plus de deux pages. Le texte est déjà réduit au besoin
            # (jusqu'au plancher de lisibilité) ; au-delà, rien n'est finalisé.
            if rendu.nombre_de_pages(document.chemin_absolu.read_bytes()) > rendu.PAGES_MAX:
                raise CompteRenduTropLong(rendu.MESSAGE_DEPASSEMENT)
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


# Décision D134 : un compte rendu de la version 4 rouvert pour correction passe à la
# version 5 (mêmes rubriques ; règles du trouble exigé et de la presbyphagie sans degré),
# comme les brouillons l'ont fait à la migration. Les versions plus anciennes restent lues
# avec leur version, comme avant.
MISES_A_JOUR_A_LA_REOUVERTURE = {4: 5}


def _mettre_a_jour_a_la_reouverture(bilan: Bilan) -> tuple[int, int] | None:
    """Passe le bilan rouvert (déjà brouillon) à la version suivante prévue ; rend
    (version d'avant, version d'après) si elle a changé, sinon None."""
    deglutition = BilanDeglutition.objects.select_for_update().get(bilan=bilan)
    vers = MISES_A_JOUR_A_LA_REOUVERTURE.get(deglutition.version_schema)
    if vers is None:
        return None
    donnees = sch.accorder_diagnostic(sch.schema(vers), deglutition.donnees)
    if sch.valider(donnees, vers):
        return None
    avant = deglutition.version_schema
    deglutition.version_schema = vers
    deglutition.donnees = donnees
    deglutition.save(update_fields=["version_schema", "donnees", "modifie_le"])
    return avant, vers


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
        bilan.telecharge_le = None
        bilan.save(update_fields=["statut", "revision", "document", "empreinte_pdf",
                                  "finalise_le", "telecharge_le", "modifie_le"])
        version = _mettre_a_jour_a_la_reouverture(bilan)
        tracer("bilan_rouvert", bilan, utilisateur=utilisateur, revision=bilan.revision,
               revision_archivee=archive.pk, document_archive=ancien_document,
               **({"version_avant": version[0], "version_schema": version[1]}
                  if version else {}))
        taches.ouvrir(Tache.Type.CRBO, f"CRBO à rédiger : {_designation(bilan.acte)}",
                      cle=cle_tache_rediger(bilan.acte_id), objet=bilan.acte,
                      url_cible=url_bilan(bilan), rouvrir=True, utilisateur=utilisateur)
        synchroniser_taches(bilan.acte)
    return bilan


def noter_fait_hors_logiciel(bilan: Bilan, utilisateur) -> Bilan:
    """Décision D153 : bilan réalisé, rédigé et envoyé avant ou sans le logiciel. La trame
    reste telle quelle, aucun PDF n'est produit ; le patient passe dans « réalisé et
    envoyé » et les tâches du compte rendu se closent. « Rouvrir » revient en arrière."""
    _exiger_utilisateur(utilisateur)
    with transaction.atomic():
        bilan = Bilan.objects.select_for_update().select_related("acte").get(pk=bilan.pk)
        if not bilan.est_brouillon:
            raise BilanFige("Ce compte rendu est déjà terminé.")
        bilan.statut = StatutBilan.ENVOYE
        bilan.finalise_le = horloge.maintenant()
        bilan.save(update_fields=["statut", "finalise_le", "modifie_le"])
        tracer("bilan_fait_hors_logiciel", bilan, utilisateur=utilisateur,
               revision=bilan.revision)
        taches.clore(cle_tache_acces_direct(bilan.acte_id), statut=Tache.Statut.FAITE,
                     utilisateur=utilisateur)
        synchroniser_taches(bilan.acte)
        oublier_propositions(bilan, utilisateur)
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


FORMULE_MEDECIN = "Docteur,"
FORMULE_AUTRE = "Madame, Monsieur,"


def textes_envoi(bilan: Bilan, contact: Contact | None = None) -> ParametresBilans:
    """Texte d'envoi du compte rendu, personnalisé pour le destinataire et l'établissement
    (décision D100 : contact, sinon établissement, sinon modèle par défaut).
    # DÉCISION PROVISOIRE : l'établissement est le lieu de la visite du bilan, à défaut le
    # lieu de vie du patient."""
    from apps.documents.personnalisation import personnaliser

    acte = bilan.acte
    visite = getattr(acte, "visite", None)
    lieu = getattr(visite, "lieu", None) or getattr(acte.patient, "lieu_de_vie", None)
    return personnaliser(ParametresBilans.charger(), ("bilans.envoi_compte_rendu",),
                         contact=contact, lieu=lieu)


def _message(bilan: Bilan, canal: str, contact: Contact | None = None) -> tuple[str, str]:
    parametres = textes_envoi(bilan, contact)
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
    corps = _texte(parametres.corps_envoi, valeurs)
    # DÉCISION PROVISOIRE : un destinataire qui n'est pas médecin (IDEC, « autre
    # destinataire ») n'est pas appelé « Docteur » : « Madame, Monsieur, » à la place.
    if contact is not None and contact.type != TypeContact.MEDECIN             and corps.startswith(FORMULE_MEDECIN):
        corps = FORMULE_AUTRE + corps[len(FORMULE_MEDECIN):]
    return _texte(parametres.objet_envoi, valeurs), corps


def _destinataire_permis(bilan: Bilan, contact: Contact) -> None:
    """Médecin du compte rendu, médecin prescripteur ou traitant du patient, équipe
    soignante du lieu (si la copie est prévue), contact ajouté au patient par « Autre
    destinataire » (décision D83). Personne d'autre."""
    if contact.pk == bilan.destinataire_id:
        return
    acte = bilan.acte
    prescripteur = _prescripteur(acte)
    if contact.pk in {getattr(prescripteur, "pk", None), acte.patient.medecin_traitant_id}:
        return
    if contact.pk in {c.pk for c in contacts_equipe(bilan)}:
        if not bilan.copie_equipe_soignante:
            raise EnvoiImpossible("La copie à l'équipe soignante n'est pas prévue sur ce "
                                  "compte rendu : rouvrez-le pour la cocher.")
        return
    if contact.pk in {c.pk for c in contacts_ajoutes(bilan)}:
        return
    raise EnvoiImpossible("Destinataire hors des médecins du patient, de l'équipe soignante "
                          "et des destinataires ajoutés au compte rendu.")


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
        objet, corps = _message(bilan, canal, contact)
        from apps.documents.personnalisation import mention

        envoi = service_envois.preparer(canal=canal, destinataire=contact, objet=objet,
                                        corps=corps, pieces=[bilan.document], objet_lie=bilan,
                                        texte_personnalise=mention(textes_envoi(bilan, contact)))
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
        # Sans médecin destinataire (champ facultatif, D152), tout envoi parti compte.
        if bilan.statut == StatutBilan.FINALISE and (
                bilan.destinataire_id is None or envoi.destinataire_id == bilan.destinataire_id):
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
    partis = envois_de(bilan).filter(statut=StatutEnvoi.ENVOYE, pieces=bilan.document_id)
    if bilan.destinataire_id is not None:
        partis = partis.filter(destinataire_id=bilan.destinataire_id)
    parti = partis.first()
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


# --- Envoi choisi sous le bilan (décision D83) ---------------------------------------------
#
# « Sous le bilan : des cases à cocher : envoi du CRBO vers le médecin en mail, médecin en
# courrier, IDEC… permet de sélectionner le mode d'envoi et les destinataires, ils sont
# grisés si non renseignés dans la base. On doit pouvoir ajouter un contact facilement pour
# qu'une case grisée passe en disponible sans quitter le bilan, il faut aussi un champ
# « personnalisé » en cas d'envoi exceptionnel et cela rentre le contact en lien avec le
# patient. »
#
# Les cases ne font que CHOISIR (brief §1 : aucun envoi sans aperçu ni confirmation). Une
# fois le compte rendu finalisé, ``preparer_envois_choisis`` prépare un envoi « à
# confirmer » par case cochée (``preparer_envoi``) ; ``confirmer_envois_choisis`` les fait
# partir ensemble (``envoyer``), ou annule ceux décochés au dernier moment.

LIBELLES_MOYEN = {
    CanalEnvoi.EMAIL: "E-mail",
    CanalEnvoi.APICRYPT: "Apicrypt",
    CanalEnvoi.MSSANTE: "MSSanté",
    CanalEnvoi.COURRIER_SIMPLE: "Courrier postal",
}
# Pour un destinataire qui n'est pas médecin : e-mail et courrier seulement.
CANAUX_NON_MEDECIN = (CanalEnvoi.EMAIL, CanalEnvoi.COURRIER_SIMPLE)
# Coordonnée(s) à saisir pour rendre un moyen disponible (« + Ajouter »).
CHAMPS_DU_CANAL = {
    CanalEnvoi.EMAIL: ("email",),
    CanalEnvoi.APICRYPT: ("adresse_apicrypt",),
    CanalEnvoi.MSSANTE: ("adresse_mssante",),
    CanalEnvoi.COURRIER_SIMPLE: ("adresse_numero", "adresse_rue", "adresse_complement",
                                 "code_postal", "ville"),
}
CHAMPS_OBLIGATOIRES_DU_CANAL = {
    CanalEnvoi.EMAIL: ("email",),
    CanalEnvoi.APICRYPT: ("adresse_apicrypt",),
    CanalEnvoi.MSSANTE: ("adresse_mssante",),
    CanalEnvoi.COURRIER_SIMPLE: ("adresse_rue", "code_postal", "ville"),
}
MANQUE_DU_CANAL = {
    CanalEnvoi.EMAIL: "pas d'e-mail",
    CanalEnvoi.APICRYPT: "pas d'adresse Apicrypt",
    CanalEnvoi.MSSANTE: "pas d'adresse MSSanté",
    CanalEnvoi.COURRIER_SIMPLE: "adresse postale incomplète",
}
RAISON_COPIE_NON_PREVUE = ("Le compte rendu indique « pas de copie à l'équipe soignante » : "
                           "rouvrez-le pour l'ajouter.")
ROLE_AUTRE = "Autre destinataire"


class CoordonneeInvalide(ErreurBilan):
    """Saisie refusée (« + Ajouter » ou « Autre destinataire ») : ``form`` porte les
    messages, champ par champ."""

    def __init__(self, form):
        self.form = form
        super().__init__("Vérifiez les champs signalés.")


@dataclass
class MoyenEnvoi:
    canal: str
    libelle: str
    adresse: str
    disponible: bool
    coche: bool
    raison: str = ""         # pourquoi la case est grisée
    ajoutable: bool = False  # « + Ajouter » ouvre les champs manquants
    envoi: Envoi | None = None  # dernier envoi de ce PDF par ce moyen (hors annulés)

    @property
    def parti(self) -> bool:
        return self.envoi is not None and self.envoi.statut == StatutEnvoi.ENVOYE

    @property
    def champs(self) -> tuple[str, ...]:
        return CHAMPS_DU_CANAL.get(self.canal, ())


@dataclass
class LigneEnvoi:
    contact: Contact
    role: str
    equipe: bool = False
    moyens: list[MoyenEnvoi] = field(default_factory=list)


def _prescripteur(acte: Acte) -> Contact | None:
    return _actif(acte.prescripteur) or _actif(acte.patient.prescripteur_habituel)


def contacts_ajoutes(bilan: Bilan) -> list[Contact]:
    """Contacts ajoutés par « Autre destinataire » sur un compte rendu de ce patient,
    toujours actifs et toujours liés au patient."""
    patient_id = Acte.objects.filter(pk=bilan.acte_id).values_list("patient_id", flat=True)[0]
    ids = set()
    for liste in Bilan.objects.filter(acte__patient_id=patient_id).values_list(
            "destinataires_ajoutes", flat=True):
        ids |= {i for i in (liste or []) if isinstance(i, int)}
    lies = ContactPatient.objects.filter(patient_id=patient_id, archive_le__isnull=True,
                                         contact_id__in=ids).values("contact_id")
    return list(Contact.objects.actifs().filter(pk__in=lies).order_by("nom", "prenom", "pk"))


def destinataires_possibles(bilan: Bilan) -> list[tuple[Contact, str, bool]]:
    """(contact, rôle affiché, membre de l'équipe soignante) : médecin prescripteur,
    médecin destinataire du compte rendu, médecin traitant, IDEC et infirmières du lieu,
    contacts ajoutés. Un contact n'apparaît qu'une fois (ses rôles réunis)."""
    bilan = Bilan.objects.select_related(
        "destinataire", "acte__prescripteur", "acte__patient__medecin_traitant",
        "acte__patient__prescripteur_habituel").get(pk=bilan.pk)
    acte = bilan.acte
    roles: dict[int, list[str]] = {}
    lignes: list[list] = []

    def ajouter(contact, role, equipe=False):
        if _actif(contact) is None:
            return
        if contact.pk in roles:
            if role not in roles[contact.pk]:
                roles[contact.pk].append(role)
            return
        roles[contact.pk] = [role]
        lignes.append([contact, equipe])

    ajouter(_prescripteur(acte), "Médecin prescripteur")
    if bilan.destinataire_id not in roles:  # changé à la main : ce n'est plus le prescripteur
        ajouter(bilan.destinataire, "Médecin destinataire du compte rendu")
    ajouter(acte.patient.medecin_traitant, "Médecin traitant")
    for contact in contacts_equipe(bilan):
        ajouter(contact, contact.get_type_display(), True)
    for contact in contacts_ajoutes(bilan):
        ajouter(contact, ROLE_AUTRE)
    def joindre(liste):
        # « Médecin prescripteur et médecin traitant » (un sigle comme IDEC reste tel quel).
        suite = [r[0].lower() + r[1:] if r[1:2].islower() else r for r in liste[1:]]
        return " et ".join([liste[0], *suite])

    return [(contact, joindre(roles[contact.pk]), equipe) for contact, equipe in lignes]


def canaux_pertinents(contact: Contact) -> list[str]:
    """Moyens proposés pour ce contact, dans son ordre de contact (décision D22) : pour un
    médecin e-mail, Apicrypt, MSSanté et courrier ; pour les autres, e-mail et courrier."""
    ordre = []
    for valeur in contact.canaux_ordonnes(ordre_par_defaut()):
        canal = CANAL_DU_PREFERE.get(valeur)
        if canal is not None and canal not in ordre:
            ordre.append(canal)
    if contact.type != TypeContact.MEDECIN:
        ordre = [c for c in ordre if c in CANAUX_NON_MEDECIN]
    return ordre


def _adresse(contact: Contact, canal: str) -> str:
    try:
        return service_envois.adresse_du_contact(contact, canal)
    except service_envois.AdresseManquante:
        return ""


def _permis(bilan: Bilan, lignes) -> set[tuple[int, str]]:
    """Couples (contact, moyen) qui peuvent être cochés : coordonnée connue ; pour
    l'équipe soignante, copie prévue sur le compte rendu."""
    permis = set()
    for contact, _role, equipe in lignes:
        if equipe and not bilan.copie_equipe_soignante:
            continue
        for canal in canaux_pertinents(contact):
            if _adresse(contact, canal):
                permis.add((contact.pk, canal))
    return permis


def _choix_par_defaut(bilan: Bilan, lignes) -> set[tuple[int, str]]:
    """Le médecin du compte rendu (par défaut le prescripteur), sur le premier moyen
    joignable de son ordre de contact ; rien d'autre.

    # DÉCISION PROVISOIRE : quand le médecin destinataire du compte rendu a été changé
    # (ce n'est plus le prescripteur), c'est lui qui est coché par défaut : c'est son nom
    # qui figure dans le bloc destinataire du compte rendu.
    """
    medecin = _actif(bilan.destinataire) or _prescripteur(bilan.acte)
    if medecin is None or medecin.pk not in {c.pk for c, _r, _e in lignes}:
        return set()
    for canal in canaux_pertinents(medecin):
        if _adresse(medecin, canal):
            return {(medecin.pk, canal)}
    return set()


def envois_choisis(bilan: Bilan, lignes=None) -> set[tuple[int, str]]:
    """Cases effectivement cochées : celles mémorisées (ou le choix par défaut si le bloc
    n'a jamais été touché), limitées à ce qui est possible aujourd'hui."""
    lignes = destinataires_possibles(bilan) if lignes is None else lignes
    if bilan.envois_choisis is None:
        choisis = _choix_par_defaut(bilan, lignes)
    else:
        choisis = {(e.get("contact"), e.get("canal")) for e in bilan.envois_choisis
                   if isinstance(e, dict)}
    return choisis & _permis(bilan, lignes)


def _serialiser(choisis) -> list[dict]:
    return [{"contact": contact, "canal": canal} for contact, canal in sorted(choisis)]


def _derniers_envois(bilan: Bilan) -> dict[tuple[int, str], Envoi]:
    """Dernier envoi (hors annulés) du PDF actuel, par destinataire et moyen."""
    if bilan.document_id is None:
        return {}
    derniers = {}
    for envoi in (envois_de(bilan).filter(pieces=bilan.document_id)
                  .exclude(statut=StatutEnvoi.ANNULE).order_by("cree_le", "pk")):
        derniers[(envoi.destinataire_id, envoi.canal)] = envoi
    return derniers


def lignes_envoi(bilan: Bilan) -> list[LigneEnvoi]:
    """Le bloc « Envoyer le compte rendu » : une ligne par destinataire possible, une case
    par moyen pertinent (grisée quand la coordonnée manque)."""
    bilan = Bilan.objects.select_related("acte__patient").get(pk=bilan.pk)
    lignes = destinataires_possibles(bilan)
    choisis = envois_choisis(bilan, lignes)
    derniers = _derniers_envois(bilan)
    resultat = []
    for contact, role, equipe in lignes:
        ligne = LigneEnvoi(contact=contact, role=role, equipe=equipe)
        for canal in canaux_pertinents(contact):
            adresse = _adresse(contact, canal)
            moyen = MoyenEnvoi(canal=canal, libelle=LIBELLES_MOYEN.get(canal, canal),
                               adresse=adresse, disponible=bool(adresse),
                               coche=(contact.pk, canal) in choisis,
                               envoi=derniers.get((contact.pk, canal)))
            if not adresse:
                moyen.raison = MANQUE_DU_CANAL.get(canal, "coordonnée manquante")
                moyen.ajoutable = True
            elif equipe and not bilan.copie_equipe_soignante and not bilan.est_brouillon:
                moyen.disponible = False
                moyen.raison = RAISON_COPIE_NON_PREVUE
            ligne.moyens.append(moyen)
        resultat.append(ligne)
    return resultat


def _ligne_de(bilan: Bilan, contact_id) -> tuple[Contact, str, bool]:
    for contact, role, equipe in destinataires_possibles(bilan):
        if str(contact.pk) == str(contact_id):
            return contact, role, equipe
    raise EnvoiImpossible("Ce destinataire n'est pas proposé pour ce compte rendu.")


def choisir_envoi(bilan: Bilan, contact_id, canal: str, coche: bool, utilisateur) -> bool:
    """Coche ou décoche une case du bloc. Rien ne part. Rend True si la case « copie
    remise à l'équipe soignante » du compte rendu vient d'être cochée par la même occasion
    (une IDEC cochée sur un brouillon).

    # DÉCISION PROVISOIRE : cocher une IDEC ou une infirmière sur un compte rendu en cours
    # coche aussi « copie remise à l'équipe soignante » (le texte imprimé doit le dire).
    # Sur un compte rendu finalisé sans cette mention, la case reste grisée : il faut le
    # rouvrir.
    """
    _exiger_utilisateur(utilisateur)
    with transaction.atomic():
        bilan = Bilan.objects.select_for_update().get(pk=bilan.pk)
        contact, _role, equipe = _ligne_de(bilan, contact_id)
        if canal not in canaux_pertinents(contact):
            raise EnvoiImpossible("Ce moyen d'envoi n'est pas proposé pour ce destinataire.")
        choisis = envois_choisis(bilan)
        champs = ["envois_choisis", "modifie_le"]
        copie = False
        if coche:
            if not _adresse(contact, canal):
                raise EnvoiImpossible("Coordonnée manquante : ajoutez-la d'abord "
                                      "(« + Ajouter »).")
            if equipe and not bilan.copie_equipe_soignante:
                if not bilan.est_brouillon:
                    raise EnvoiImpossible(RAISON_COPIE_NON_PREVUE)
                bilan.copie_equipe_soignante = True
                champs.append("copie_equipe_soignante")
                copie = True
            choisis.add((contact.pk, canal))
        else:
            choisis.discard((contact.pk, canal))
        bilan.envois_choisis = _serialiser(choisis)
        bilan.save(update_fields=champs)
        tracer("crbo_choix_envoi", bilan, utilisateur=utilisateur, contact=contact.pk,
               canal=canal, coche=bool(coche))
        if copie:
            tracer("modification", bilan, utilisateur=utilisateur,
                   champ="copie_equipe_soignante")
    return copie


def formulaire_coordonnee(contact: Contact, canal: str, donnees=None):
    """Formulaire des seuls champs d'un moyen (« + Ajouter »), pré-rempli."""
    champs = CHAMPS_DU_CANAL.get(canal)
    if not champs:
        raise EnvoiImpossible("Ce moyen d'envoi n'a pas de coordonnée à saisir ici.")
    classe = forms.modelform_factory(Contact, fields=champs)
    form = classe(donnees, instance=contact, prefix=f"c{contact.pk}-{canal}")
    for nom in CHAMPS_OBLIGATOIRES_DU_CANAL.get(canal, ()):
        form.fields[nom].required = True
    for champ in form.fields.values():
        champ.widget.attrs.setdefault("autocomplete", "off")
    return form


def ajouter_coordonnee(bilan: Bilan, contact_id, canal: str, donnees, utilisateur) -> Contact:
    """Écrit sur la fiche du contact la coordonnée manquante d'un moyen d'envoi, sans
    quitter le bilan. La case devient disponible (elle n'est pas cochée pour autant)."""
    _exiger_utilisateur(utilisateur)
    contact, _role, _equipe = _ligne_de(bilan, contact_id)
    if canal not in canaux_pertinents(contact):
        raise EnvoiImpossible("Ce moyen d'envoi n'est pas proposé pour ce destinataire.")
    form = formulaire_coordonnee(contact, canal, donnees)
    if not form.is_valid():
        raise CoordonneeInvalide(form)
    with transaction.atomic():
        contact = form.save()
        for champ in form.changed_data:
            tracer("modification", contact, utilisateur=utilisateur, champ=champ)
        tracer("crbo_coordonnee_ajoutee", bilan, utilisateur=utilisateur, contact=contact.pk,
               canal=canal)
    return contact


class AutreDestinataireForm(forms.ModelForm):
    """« Autre destinataire » (envoi exceptionnel) : le contact est créé et lié au patient."""

    qualite = forms.CharField(label="Qualité", max_length=120, required=False,
                              help_text="Facultatif. Par exemple : kinésithérapeute, fille "
                                        "de la patiente.")

    class Meta:
        model = Contact
        fields = ("nom", "prenom", "email", "adresse_numero", "adresse_rue",
                  "adresse_complement", "code_postal", "ville")

    field_order = ("nom", "prenom", "qualite", "email", "adresse_numero", "adresse_rue",
                   "adresse_complement", "code_postal", "ville")

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("prefix", "autre")
        super().__init__(*args, **kwargs)
        self.fields["prenom"].required = False
        for champ in self.fields.values():
            champ.widget.attrs.setdefault("autocomplete", "off")

    def clean(self):
        donnees = super().clean()
        adresse = [donnees.get(c) for c in ("adresse_rue", "code_postal", "ville")]
        if any(adresse) and not all(adresse):
            raise ValidationError("Adresse postale incomplète : rue, code postal et ville.")
        if not donnees.get("email") and not all(adresse):
            raise ValidationError("Indiquez un e-mail ou une adresse postale complète.")
        return donnees


def ajouter_destinataire(bilan: Bilan, donnees, utilisateur) -> Contact:
    """Envoi exceptionnel : crée le contact, le lie au patient (rôle « autre ») et coche
    son premier moyen joignable (e-mail, sinon courrier)."""
    _exiger_utilisateur(utilisateur)
    form = AutreDestinataireForm(donnees)
    if not form.is_valid():
        raise CoordonneeInvalide(form)
    with transaction.atomic():
        bilan = Bilan.objects.select_for_update().select_related("acte__patient").get(
            pk=bilan.pk)
        patient = bilan.acte.patient
        choisis = envois_choisis(bilan)
        contact = form.save(commit=False)
        contact.type = TypeContact.AUTRE
        qualite = (form.cleaned_data.get("qualite") or "").strip()
        if qualite:
            # DÉCISION PROVISOIRE : la fiche contact n'a pas de champ « qualité » ; elle est
            # écrite dans ses notes.
            contact.notes = f"Qualité : {qualite}"
        contact.save()
        tracer("creation", contact, utilisateur=utilisateur, origine="compte_rendu")
        lien, cree = ContactPatient.objects.get_or_create(patient=patient, contact=contact,
                                                         role=RoleContact.AUTRE)
        if not cree and lien.archive_le is not None:
            lien.archive_le = None
            lien.save(update_fields=["archive_le"])
        tracer("lien_contact", patient, utilisateur=utilisateur, lien_id=lien.pk,
               role=RoleContact.AUTRE)
        bilan.destinataires_ajoutes = [*(bilan.destinataires_ajoutes or []), contact.pk]
        for canal in canaux_pertinents(contact):
            if _adresse(contact, canal):
                choisis.add((contact.pk, canal))
                break
        bilan.envois_choisis = _serialiser(choisis)
        bilan.save(update_fields=["destinataires_ajoutes", "envois_choisis", "modifie_le"])
        tracer("crbo_destinataire_ajoute", bilan, utilisateur=utilisateur, contact=contact.pk)
    return contact


def preparer_envois_choisis(bilan: Bilan, utilisateur) -> tuple[list[Envoi], list[str]]:
    """Prépare (statut « à confirmer » : rien ne part) un envoi par case cochée qui n'est
    pas déjà partie. Rend (envois préparés, erreurs lisibles)."""
    _exiger_utilisateur(utilisateur)
    bilan = Bilan.objects.get(pk=bilan.pk)
    if bilan.est_brouillon or bilan.document_id is None:
        raise EnvoiImpossible("Finalisez le compte rendu avant de l'envoyer.")
    envois, erreurs = [], []
    for ligne in lignes_envoi(bilan):
        for moyen in ligne.moyens:
            if not moyen.coche or moyen.parti:
                continue
            try:
                envois.append(preparer_envoi(bilan, moyen.canal, destinataire=ligne.contact))
            except (ErreurBilan, service_envois.ErreurEnvoi, stockage.DocumentAltere,
                    ValueError) as erreur:
                erreurs.append(f"{ligne.contact} ({moyen.libelle}) : {erreur}")
    return envois, erreurs


def envois_a_confirmer(bilan: Bilan) -> list[Envoi]:
    """Envois préparés et pas encore confirmés du PDF actuel, pour les cases cochées."""
    bilan = Bilan.objects.get(pk=bilan.pk)
    if bilan.document_id is None:
        return []
    choisis = envois_choisis(bilan)
    return [e for e in (envois_de(bilan).filter(statut=StatutEnvoi.A_CONFIRMER,
                                                pieces=bilan.document_id)
                        .select_related("destinataire").order_by("pk"))
            if (e.destinataire_id, e.canal) in choisis]


@dataclass
class RapportEnvoiGroupe:
    envoyes: list[Envoi] = field(default_factory=list)
    en_attente: list[Envoi] = field(default_factory=list)
    annules: list[Envoi] = field(default_factory=list)
    erreurs: list[str] = field(default_factory=list)


def confirmer_envois_choisis(bilan: Bilan, confirmes, utilisateur) -> RapportEnvoiGroupe:
    """Un seul bouton pour tous les envois de l'aperçu : ceux gardés cochés partent
    (``envoyer``, chacun tracé), ceux décochés au dernier moment sont annulés (rien ne
    part) et leur case est décochée sous le bilan."""
    _exiger_utilisateur(utilisateur)
    confirmes = {str(i) for i in confirmes}
    rapport = RapportEnvoiGroupe()
    for envoi in envois_a_confirmer(bilan):
        nom = f"{envoi.destinataire} ({LIBELLES_MOYEN.get(envoi.canal, envoi.canal)})"
        if str(envoi.pk) not in confirmes:
            annuler_envoi(bilan, envoi, utilisateur)
            choisir_envoi(bilan, envoi.destinataire_id, envoi.canal, False, utilisateur)
            rapport.annules.append(envoi)
            continue
        try:
            envoi = envoyer(bilan, envoi, utilisateur)
        except ConnecteurReelIndisponible:
            rapport.erreurs.append(f"{nom} : le service d'envoi réel n'est pas configuré, "
                                   "rien n'est parti.")
            continue
        except (ErreurBilan, service_envois.ErreurEnvoi, ValueError) as erreur:
            rapport.erreurs.append(f"{nom} : {erreur}")
            continue
        if envoi.statut == StatutEnvoi.ENVOYE:
            rapport.envoyes.append(envoi)
        elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
            rapport.en_attente.append(envoi)
        else:
            rapport.erreurs.append(f"{nom} : {envoi.erreur or 'échec de l’envoi'}")
    return rapport
