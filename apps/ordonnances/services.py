"""Ordonnances : capture, contrôle, rattachement aux actes (brief §6.3 « Capture »,
« Contrôle dès réception », « Réception », « Accès direct » ; §7 « Contrôle des
ordonnances », règles 1 à 4).

Aucune règle ici : les faits sont lus en base, ``regles.ordonnances.controler`` rend le
verdict, et les actes sont recalculés par ``apps.actes.services``.

Le scan d'origine n'est jamais modifié : ``importer_ordonnance`` le range tel quel
(empreinte gardée) ; l'image redressée pour Soins 2000 est un AUTRE document
(``enregistrer_export``) ; une ordonnance corrigée est une AUTRE ordonnance qui
``remplace`` la première.
"""
from __future__ import annotations

import dataclasses
import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.actes import services as services_actes
from apps.actes.reglages import acces_direct_propose
from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    CircuitFacturation,
    EtatOrdonnance,
    Realisation,
    Visite,
)
from apps.documents.models import Document, TypeDocument
from apps.documents.stockage import ranger
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from regles import circuits as regles_circuits
from regles import ordonnances as regles_ordonnances
from regles.demandes_medecin import NON_CONFORMITES_NON_DEMANDABLES
from regles.ordonnances import NonConformite

from .models import Ordonnance, ParametresOrdonnances, Verdict

logger = logging.getLogger("ortho.ordonnances")

# Clé du résultat d'un contrôle sans acte (ordonnance reçue avant la visite).
CLE_SANS_ACTE = "-"

# Paramètres dont dépend le verdict du contrôle (brief §7 règle 2, §14) : les changer
# recontrôle les ordonnances concernées (``recontroler_apres_changement_de_parametre``).
CHAMPS_PARAMETRES_CONTROLE = (
    "ordonnance_du_jour_acceptee",
    "regularisation_posterieure_acceptee",
    "ald_inconnue_suit_ordonnance",
)

LIBELLE_TACHE_REGULARISATION = (
    "Ordonnance de régularisation reçue : en attente de la décision de la CPAM"
)

# Actes dont les tâches sont resynchronisées à la fin d'un contrôle en cours : pendant le
# contrôle, le résultat enregistré sur l'ordonnance n'est pas encore à jour.
_SYNCHRO_DIFFEREE: ContextVar[frozenset] = ContextVar("ordonnances_synchro_differee",
                                                      default=frozenset())

SIGNAL_ACTE_FIGE = "acte_fige_non_modifie"
SIGNAL_ALD_DEDUITE = "ald_deduite_fiche_non_modifiee"


class ControleIncomplet(ValueError):
    """Les cases du contrôle (signature, identifications, libellé, zone ALD) ne sont pas
    toutes renseignées."""


class OrdonnanceInvalide(ValueError):
    """Rattachement incohérent (autre patient, ordonnance remplacée d'un autre patient…)."""


@dataclass(frozen=True)
class ResultatControle:
    """Résultat du contrôle d'une ordonnance, pour tous ses actes.

    ``par_acte`` : identifiant de l'acte (None sans acte) → résultat de
    ``regles.ordonnances.controler``. ``ald_deduite`` : ALD reprise de l'ordonnance quand
    ``ald_inconnue_suit_ordonnance`` est actif ; la fiche patient N'EST PAS modifiée.
    """

    ordonnance: Ordonnance
    verdict: str
    non_conformites: tuple[NonConformite, ...]
    question_ald: bool
    par_acte: dict = field(default_factory=dict)
    actes_figes: tuple[int, ...] = ()
    ald_deduite: regles_circuits.ALDPatient | None = None
    signalements: tuple[str, ...] = ()

    @property
    def conforme(self) -> bool:
        return self.verdict == Verdict.CONFORME


# --- Clés et libellés des tâches (aucun nom de patient) ---------------------------------


def cle_tache_ordonnance(acte_id: int) -> str:
    return f"ordonnance:acte:{acte_id}"


def cle_tache_regularisation(acte_id: int) -> str:
    return f"ordonnance:acte:{acte_id}:regularisation"


def cle_tache_crbo(acte_id: int) -> str:
    return f"crbo:acte:{acte_id}"


def cle_tache_dmp(acte_id: int) -> str:
    return f"dmp:acte:{acte_id}"


def _designation(acte: Acte) -> str:
    return f"acte n°{acte.pk} du {acte.date:%d/%m/%Y}"


# --- Capture ------------------------------------------------------------------------------


def importer_ordonnance(contenu: bytes | Path, *, nom: str, patient, prescripteur=None,
                        actes=(), remplace: Ordonnance | None = None, date_ordonnance=None,
                        utilisateur=None) -> Ordonnance:
    """Range le fichier d'origine tel quel (type ordonnance, dossier du patient) et crée
    l'ordonnance « à contrôler ». Sert à la photo prise sur place comme à la pièce jointe
    reçue par e-mail avant la visite (brief §6.2, §6.3 « Capture »)."""
    actes = list(actes)
    if patient is None or patient.pk is None:
        raise OrdonnanceInvalide("Le patient doit être enregistré.")
    for acte in actes:
        if acte.patient_id != patient.pk:
            raise OrdonnanceInvalide(f"L'acte n°{acte.pk} est d'un autre patient.")
    if remplace is not None and remplace.patient_id != patient.pk:
        raise OrdonnanceInvalide("L'ordonnance remplacée est d'un autre patient.")
    document = ranger(contenu, type=TypeDocument.ORDONNANCE, nom=nom, patient=patient)
    with transaction.atomic():
        ordonnance = Ordonnance(
            patient=patient,
            prescripteur=prescripteur,
            date_ordonnance=date_ordonnance,
            document=document,
            remplace=remplace,
            recue_le=horloge.maintenant(),
        )
        ordonnance.full_clean()
        ordonnance.save()
        if actes:
            ordonnance.actes.set(actes)
        tracer(
            "ordonnance_importee", ordonnance, utilisateur=utilisateur,
            document=document.pk, actes=[a.pk for a in actes],
            remplace=remplace.pk if remplace is not None else None,
        )
        _demander_lecture(ordonnance, utilisateur)
    return ordonnance


def _demander_lecture(ordonnance: Ordonnance, utilisateur=None) -> None:
    """Décision D60 : dès qu'une ordonnance arrive (photo, pièce jointe, ordonnance
    corrigée), l'assistant est invité à la lire, si il est allumé. Point commun de tous
    les chemins d'import. Jamais bloquant : si la mise en file échoue, l'import réussit
    quand même (point de sauvegarde, journal technique sans contenu)."""
    try:
        with transaction.atomic():
            from . import ia

            ia.demander_lecture(ordonnance, utilisateur)
    except Exception as erreur:  # l'assistant ne doit jamais empêcher un import
        logger.warning("assistant lecture non demandee ordonnance=%s (%s)", ordonnance.pk,
                       type(erreur).__name__)


def enregistrer_export(ordonnance: Ordonnance, contenu: bytes | Path, *, nom: str,
                       utilisateur=None) -> Document:
    """Range l'image redressée ou recadrée pour l'import SCOR de Soins 2000 comme un
    document DÉRIVÉ ; le scan d'origine n'est pas touché (brief §1, §6.3 « Capture »).

    La rotation et le recadrage se font à l'écran ; ce service reçoit l'image produite.
    Un nouvel export remplace le lien vers le précédent, qui reste rangé.
    """
    ordonnance = Ordonnance.objects.select_related("patient").get(pk=ordonnance.pk)
    document = ranger(contenu, type=TypeDocument.ORDONNANCE, nom=nom, patient=ordonnance.patient)
    with transaction.atomic():
        ordonnance.document_export = document
        ordonnance.save(update_fields=["document_export", "modifie_le"])
        tracer("ordonnance_exportee", ordonnance, utilisateur=utilisateur, document=document.pk)
    return document


def ordonnance_courante(acte: Acte) -> Ordonnance | None:
    """Dernière ordonnance rattachée à l'acte (une ordonnance corrigée suit l'initiale)."""
    return Ordonnance.objects.filter(actes=acte).order_by("-pk").first()


# --- Cases du contrôle, une à une ----------------------------------------------------------

# Champs qui ne changent pas le verdict : les modifier n'invite pas à recontrôler.
CHAMPS_HORS_VERDICT = frozenset({"indication"})
ACTION_CASE = "ordonnance_case_modifiee"
ACTION_CHAMP = "ordonnance_champ_modifie"


def enregistrer_case_validee(form, champ: str, utilisateur=None, *,
                             zone_suit_fiche: bool = False) -> bool:
    """Enregistre une case déjà validée par ``forms.formulaire_case`` : ce champ seul
    (``update_fields`` : un ``save()`` complet depuis une instance périmée écraserait le
    résultat du contrôle), journal sans la valeur. Le verdict ne change pas : il ne
    change qu'avec ``controler``. Rend True si la valeur a changé.

    Zone ALD (décisions D80, D135) : ``zone_suit_fiche`` vrai quand la zone est choisie
    faute de partie ou de mention ALD sur l'ordonnance (fenêtre « ALD / Hors ALD /
    Inconnu », ou reprise de la fiche) ; elle suivra la fiche du patient. Une zone cochée
    à la main ou lue sur le papier ne la suit pas."""
    if not form.has_changed():
        if champ == "zone_ald" and zone_suit_fiche and not form.instance.zone_ald_suit_fiche:
            Ordonnance.objects.filter(pk=form.instance.pk).update(zone_ald_suit_fiche=True)
        return False
    with transaction.atomic():
        objet = form.save(commit=False)
        champs = [champ, "modifie_le"]
        if champ == "zone_ald":
            objet.zone_ald_suit_fiche = bool(zone_suit_fiche)
            champs.append("zone_ald_suit_fiche")
        objet.save(update_fields=champs)
        tracer(ACTION_CHAMP if champ in CHAMPS_HORS_VERDICT else ACTION_CASE, objet,
               utilisateur=utilisateur, champ=champ)
    logger.info("ordonnance_case ordonnance=%s champ=%s", objet.pk, champ)
    return True


def _valeur_de_formulaire(valeur) -> str:
    if valeur is True:
        return "true"
    if valeur is False:
        return "false"
    if valeur is None:
        return ""
    if hasattr(valeur, "isoformat"):
        return valeur.isoformat()
    if hasattr(valeur, "pk"):
        return str(valeur.pk)
    return str(valeur)


def enregistrer_case(ordonnance: Ordonnance, champ: str, valeur, utilisateur=None, *,
                     zone_suit_fiche: bool = False) -> bool:
    """Même enregistrement qu'une case touchée à l'écran (mêmes contrôles, même journal,
    même invitation à recontrôler), pour une valeur donnée par le code (assistant).
    Lève ValidationError avec le message de l'écran si la valeur est refusée."""
    from .forms import CASES_CONTROLE, formulaire_case

    if champ not in CASES_CONTROLE:
        raise ValidationError(f"Case inconnue : {champ}.")
    ordonnance = Ordonnance.objects.get(pk=ordonnance.pk)
    nom = f"ordonnance-{ordonnance.pk}-{champ}"
    form = formulaire_case(ordonnance, champ, data={nom: _valeur_de_formulaire(valeur)})
    if not form.is_valid():
        raise ValidationError([m for liste in form.errors.values() for m in liste])
    return enregistrer_case_validee(form, champ, utilisateur, zone_suit_fiche=zone_suit_fiche)


# --- Libellé attendu sur l'ordonnance --------------------------------------------------------


def intitules_actes(ordonnance: Ordonnance, actes=None) -> list[str]:
    """Intitulés officiels des actes couverts, sans doublon ; à défaut, celui de l'acte
    prévu (ordonnance reçue avant la visite)."""
    if actes is None:
        actes = list(ordonnance.actes.select_related("nomenclature").order_by("date", "pk"))
    intitules = list(dict.fromkeys(a.nomenclature.libelle for a in actes))
    if not intitules and ordonnance.nomenclature_prevue_id:
        intitules = [ordonnance.nomenclature_prevue.libelle]
    return intitules


def modele_courrier(parametres: ParametresOrdonnances | None = None):
    """Modèle de courrier des paramètres, ou None s'il est invalide. Sans écriture en
    base : des paramètres jamais enregistrés donnent les valeurs par défaut."""
    from regles import demandes_medecin as regles_demandes

    if parametres is None:
        parametres = (ParametresOrdonnances.objects.filter(pk=ParametresOrdonnances.PK_UNIQUE)
                      .first() or ParametresOrdonnances())
    try:
        return parametres.vers_modele_courrier()
    except (regles_demandes.ModeleInvalide, ValueError, TypeError):
        return None


def libelles_attendus(ordonnance: Ordonnance, actes=None) -> list[str]:
    """Libellé exact attendu sur l'ordonnance, tel que le courrier le demanderait
    (paramètre « libellé demandé au médecin »), entre guillemets."""
    from regles import demandes_medecin as regles_demandes

    intitules = intitules_actes(ordonnance, actes)
    modele = modele_courrier()
    if modele is None:
        return [f"« {i} »" for i in intitules]
    return [regles_demandes.libelle_demande(i, modele) for i in intitules]


# --- Contrôle ----------------------------------------------------------------------------


def _exiger_cases(ordonnance: Ordonnance) -> None:
    if not ordonnance.cases_renseignees:
        if ordonnance.zone_ald_exigee:
            message = ("Contrôle incomplet : signature, identification du prescripteur et "
                       "du patient, libellé et zone ALD doivent être renseignés.")
        else:
            # Décision D102 : l'établissement paie lui-même, la zone ALD est facultative.
            message = ("Contrôle incomplet : signature, identification du prescripteur et "
                       "du patient, et libellé doivent être renseignés.")
        raise ControleIncomplet(message)


def ald_exigee(acte: Acte | None, patient=None) -> bool:
    """Décision D102 : l'ALD compte-t-elle pour cet acte (ou, sans acte, pour ce patient) ?
    Non quand l'établissement paie lui-même (facture par patient ou mensuelle) : ni zone
    ALD obligatoire, ni question ALD au médecin. Règle : ``regles.circuits``."""
    if acte is not None:
        return acte.ald_et_prescripteur_exiges
    if patient is None:
        return True
    return patient.ald_et_prescripteur_exiges


def mention_a_domicile_exigee(acte: Acte) -> bool:
    """La mention « à domicile » est à demander pour cet acte (§7 contrôle, règle 4).

    Vrai pour l'acte qui porte ou portera le déplacement de sa visite
    (``Visite.acte_porteur_prevu``, choisi sans tenir compte du circuit E), quand aucun
    acte de la visite n'a la mention, et jamais dans un lieu en dotation globale
    (décision D90, ``Visite.mention_a_domicile_a_demander`` reste faux). Avec D90, cet acte
    porte le déplacement même pendant qu'il attend la mention. Décisions D115 et D126 : à
    domicile, vrai pour CHAQUE acte réalisé dont l'ordonnance ne porte pas la mention,
    même si une autre ordonnance de la visite l'a déjà ; ces actes restent en attente et
    ne portent pas le déplacement tant qu'un autre peut le porter. Règle
    ``regles.deplacement.choisir_acte_porteur``.
    """
    visite = acte.visite
    if not visite.mention_a_domicile_a_demander:
        return False
    return acte.pk in services_actes.actes_mention_a_demander(visite)


def faits_de(ordonnance: Ordonnance, acte: Acte | None = None) -> regles_ordonnances.FaitsOrdonnance:
    """Faits du contrôle de l'ordonnance pour un acte (ou sans acte : reçue avant la visite).

    ``mention_a_domicile_exigee`` : voir ``mention_a_domicile_exigee`` (porteur prévu du
    déplacement, calculé par ``apps.actes.services.recalculer_visite``).
    """
    _exiger_cases(ordonnance)
    from apps.referentiels.models import Patient

    patient = Patient.objects.select_related("lieu_de_vie").get(pk=ordonnance.patient_id)
    date_acte = None
    exigee = False
    if acte is not None:
        acte = Acte.objects.select_related("visite__lieu").get(pk=acte.pk)
        date_acte = acte.date
        exigee = mention_a_domicile_exigee(acte)
    return regles_ordonnances.FaitsOrdonnance(
        signature_presente=bool(ordonnance.signature_presente),
        date_ordonnance=ordonnance.date_ordonnance,
        date_acte=date_acte,
        prescripteur_identifie=bool(ordonnance.prescripteur_identifie),
        patient_identifie=bool(ordonnance.patient_identifie),
        libelle_conforme=bool(ordonnance.libelle_conforme),
        zone_ald=regles_circuits.ZoneALD(ordonnance.zone_ald) if ordonnance.zone_ald else None,
        ald_patient=regles_circuits.ALDPatient(patient.ald),
        mention_a_domicile=bool(ordonnance.mention_a_domicile),
        mention_a_domicile_exigee=exigee,
        ald_exigee=ald_exigee(acte, patient),
    )


def _etat_deplacement(visite_id: int) -> tuple:
    return tuple(
        Visite.objects.filter(pk=visite_id)
        .values_list("acte_porteur_id", "acte_porteur_prevu_id",
                     "mention_a_domicile_a_demander").get()
    )


def _recharger_acte(acte: Acte) -> Acte:
    return Acte.objects.select_related("visite__lieu", "patient", "nomenclature").get(pk=acte.pk)


def controler(ordonnance: Ordonnance, utilisateur=None, *, _cascade: bool = True) -> ResultatControle:
    """Contrôle l'ordonnance pour chaque acte lié (ou sans acte), enregistre le verdict et
    le reporte sur chaque acte lié NON figé dont elle est l'ordonnance courante, puis
    recalcule leur visite (le circuit passe à C, D ou reste E).

    Si la mention « à domicile » reportée change l'acte porteur du déplacement, les autres
    ordonnances déjà contrôlées de la visite sont recontrôlées (§7 règle 4).
    """
    ordonnance = Ordonnance.objects.get(pk=ordonnance.pk)
    _exiger_cases(ordonnance)
    actes = [_recharger_acte(a) for a in ordonnance.actes.order_by("pk")]
    differes = _SYNCHRO_DIFFEREE.get()
    jeton = _SYNCHRO_DIFFEREE.set(differes | {a.pk for a in actes})
    try:
        resultat = _controler(ordonnance, actes, utilisateur, _cascade)
    finally:
        _SYNCHRO_DIFFEREE.reset(jeton)
    # Le résultat est enregistré : les tâches des actes se calent dessus (une ordonnance
    # de régularisation pas encore recevable ouvre « en attente de la CPAM »).
    for acte in actes:
        if acte.pk not in differes:
            synchroniser_taches_acte(Acte.objects.get(pk=acte.pk))
    return resultat


def _controler(ordonnance: Ordonnance, actes: list[Acte], utilisateur, _cascade: bool
               ) -> ResultatControle:
    parametres = ParametresOrdonnances.charger().vers_parametres_controle()
    par_acte: dict = {}
    figes: list[int] = []
    visites_a_revoir: set[int] = set()

    with transaction.atomic():
        if not actes:
            par_acte[None] = regles_ordonnances.controler(faits_de(ordonnance), parametres)
        for acte in actes:
            courante = ordonnance_courante(acte)
            reporter = courante is not None and courante.pk == ordonnance.pk and not acte.est_fige
            if acte.est_fige:
                figes.append(acte.pk)
            if reporter and acte.mention_a_domicile != ordonnance.mention_a_domicile:
                avant = _etat_deplacement(acte.visite_id)
                acte.mention_a_domicile = ordonnance.mention_a_domicile
                acte = _recharger_acte(services_actes.enregistrer_acte(acte))
                if _etat_deplacement(acte.visite_id) != avant:
                    visites_a_revoir.add(acte.visite_id)
            resultat = regles_ordonnances.controler(faits_de(ordonnance, acte), parametres)
            par_acte[acte.pk] = resultat
            if reporter:
                acte.etat_ordonnance = (
                    EtatOrdonnance.CONFORME if resultat.conforme else EtatOrdonnance.NON_CONFORME
                )
                acte.zone_ald_ordonnance = ordonnance.zone_ald
                services_actes.enregistrer_acte(acte)

        trouvees = {nc for r in par_acte.values() for nc in r.non_conformites}
        non_conformites = tuple(nc for nc in NonConformite if nc in trouvees)
        question_ald = any(r.question_ald for r in par_acte.values())
        deduites = {r.ald_patient_deduite for r in par_acte.values()} - {None}
        ald_deduite = deduites.pop() if len(deduites) == 1 else None

        ordonnance.verdict = Verdict.NON_CONFORME if non_conformites else Verdict.CONFORME
        ordonnance.non_conformites = [nc.value for nc in non_conformites]
        ordonnance.question_ald = question_ald
        ordonnance.controles = {
            (str(cle) if cle is not None else CLE_SANS_ACTE): {
                "non_conformites": [nc.value for nc in r.non_conformites],
                "question_ald": r.question_ald,
            }
            for cle, r in par_acte.items()
        }
        ordonnance.controlee_le = horloge.maintenant()
        ordonnance.save(update_fields=[
            "verdict", "non_conformites", "question_ald", "controles", "controlee_le",
            "modifie_le",
        ])
        tracer(
            "ordonnance_controlee", ordonnance, utilisateur=utilisateur,
            verdict=ordonnance.verdict, non_conformites=ordonnance.non_conformites,
            question_ald=question_ald, actes=[a.pk for a in actes], actes_figes=figes,
        )

        if _cascade:
            for visite_id in sorted(visites_a_revoir):
                _recontroler_visite(visite_id, exclure=ordonnance.pk, utilisateur=utilisateur)

        from . import demandes

        demandes.ordonnance_controlee(ordonnance, actes)

    signalements = []
    if figes:
        signalements.append(SIGNAL_ACTE_FIGE)
    if ald_deduite is not None:
        # DÉCISION PROVISOIRE (question du brief §14) : l'ALD déduite de l'ordonnance
        # n'est pas reportée sur la fiche patient ; l'acte reste « ALD à préciser ».
        signalements.append(SIGNAL_ALD_DEDUITE)
    return ResultatControle(
        ordonnance=ordonnance,
        verdict=ordonnance.verdict,
        non_conformites=non_conformites,
        question_ald=question_ald,
        par_acte=par_acte,
        actes_figes=tuple(figes),
        ald_deduite=ald_deduite,
        signalements=tuple(signalements),
    )


def _recontroler_visite(visite_id: int, *, exclure: int, utilisateur=None) -> None:
    """Recontrôle les ordonnances déjà contrôlées des autres actes de la visite."""
    vues = {exclure}
    for acte in Acte.objects.filter(visite_id=visite_id, fige_le__isnull=True).order_by("pk"):
        courante = ordonnance_courante(acte)
        if courante is None or courante.pk in vues:
            continue
        vues.add(courante.pk)
        if courante.verdict != Verdict.A_CONTROLER and courante.cases_renseignees:
            controler(courante, utilisateur, _cascade=False)


def lier_acte(ordonnance: Ordonnance, acte: Acte, utilisateur=None) -> ResultatControle | None:
    """Rattache un acte à l'ordonnance (après coup : ordonnance reçue avant la visite) et
    relance le contrôle si les cases sont renseignées."""
    ordonnance = Ordonnance.objects.get(pk=ordonnance.pk)
    if acte.patient_id != ordonnance.patient_id:
        raise OrdonnanceInvalide(f"L'acte n°{acte.pk} est d'un autre patient.")
    with transaction.atomic():
        ordonnance.actes.add(acte)
        tracer("ordonnance_liee", ordonnance, utilisateur=utilisateur, acte=acte.pk)
        from . import demandes

        demandes.rattacher_points_sans_acte(ordonnance, acte)
    if ordonnance.cases_renseignees:
        return controler(ordonnance, utilisateur)
    return None


# --- Tâches d'un acte (receveur post_save d'Acte, voir signals.py) ------------------------


def _ouvrir_ou_clore(requise: bool, type_, libelle: str, cle: str, objet, *,
                     statut_cloture: str, rouvrir_si: str, url_cible: str = "") -> None:
    if requise:
        derniere = Tache.objects.filter(cle=cle).order_by("-cree_le", "-id").first()
        rouvrir = derniere is not None and derniere.statut == rouvrir_si
        tache = taches.ouvrir(type_, libelle, cle=cle, objet=objet, rouvrir=rouvrir,
                              url_cible=url_cible)
        if url_cible and tache.ouverte and tache.url_cible != url_cible:
            tache.url_cible = url_cible  # l'ordonnance courante a changé
            tache.save(update_fields=["url_cible"])
    else:
        taches.clore(cle, statut=statut_cloture)


def synchroniser_taches_acte(acte: Acte) -> None:
    """Tâches nées de l'acte (idempotent) :

    - ordonnance à obtenir, contrôler ou faire corriger : acte réalisé sur ordonnance en
      circuit E (clé ``ordonnance:acte:<id>``), close comme faite dès qu'il en sort ;
    - ordonnance de régularisation reçue mais pas encore recevable (seuls défauts : date
      relative à l'acte, ``motifs_attente_cpam``) : la tâche précédente cède la place à
      « en attente de la décision de la CPAM » (``ordonnance:acte:<id>:regularisation``),
      qui mène à la fiche de l'ordonnance, close comme faite dès que l'acte sort de E ;
    - accès direct (§6.3) : envoi du CRBO au médecin traitant et dépôt au DMP, tâches
      obligatoires (``crbo:acte:<id>``, ``dmp:acte:<id>``), closes comme annulées si
      l'acte repasse sur ordonnance ou n'est pas réalisé.
    """
    if acte is None or acte.pk is None:
        return
    realise = acte.realisation == Realisation.REALISE
    sur_ordonnance = acte.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE
    acces_direct = acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT
    designation = _designation(acte)

    if acte.pk not in _SYNCHRO_DIFFEREE.get():
        ordonnance_attente = None
        if motifs_attente_cpam(acte):
            ordonnance_attente = ordonnance_courante(acte)
        # DÉCISION PROVISOIRE : une tâche close automatiquement est rouverte si le besoin
        # revient ; une tâche close à la main dans l'autre sens ne l'est pas.
        # DÉCISION PROVISOIRE : en attente de la CPAM, la tâche générique est close (faite)
        # et remplacée par la tâche explicite, sauf s'il reste aussi quelque chose à
        # demander au médecin (autre défaut, question ALD) : les deux restent alors.
        _ouvrir_ou_clore(
            realise and sur_ordonnance and acte.circuit == CircuitFacturation.E
            and (ordonnance_attente is None or _reste_a_demander(acte)),
            Tache.Type.ORDONNANCE,
            f"Ordonnance à obtenir, contrôler ou faire corriger : {designation}",
            cle_tache_ordonnance(acte.pk), acte,
            statut_cloture=Tache.Statut.FAITE, rouvrir_si=Tache.Statut.FAITE,
        )
        _ouvrir_ou_clore(
            ordonnance_attente is not None,
            Tache.Type.ORDONNANCE,
            f"{LIBELLE_TACHE_REGULARISATION} ({designation})",
            cle_tache_regularisation(acte.pk), acte,
            statut_cloture=Tache.Statut.FAITE, rouvrir_si=Tache.Statut.FAITE,
            url_cible=(reverse("ordonnances:fiche", args=[ordonnance_attente.pk])
                       if ordonnance_attente is not None else ""),
        )
    # Décision D69 : sans accès direct proposé, aucune nouvelle tâche ; celles d'anciens
    # actes en accès direct restent telles quelles (on ne réécrit pas l'historique).
    if acces_direct_propose() or not acces_direct:
        _ouvrir_ou_clore(
            realise and acces_direct, Tache.Type.CRBO,
            f"Accès direct : envoyer le bilan et le CRBO au médecin traitant ({designation})",
            cle_tache_crbo(acte.pk), acte,
            statut_cloture=Tache.Statut.ANNULEE, rouvrir_si=Tache.Statut.ANNULEE,
        )
        _ouvrir_ou_clore(
            realise and acces_direct, Tache.Type.DMP,
            f"Accès direct : verser le bilan et le CRBO au DMP ({designation})",
            cle_tache_dmp(acte.pk), acte,
            statut_cloture=Tache.Statut.ANNULEE, rouvrir_si=Tache.Statut.ANNULEE,
        )


# --- En attente de la décision de la CPAM (brief §6.3 « Point de vigilance sur la date »,
# §7 règle 2 et phrase sous le tableau des circuits, §14 première question) -------------
#
# Représentation : CALCULÉE, sans champ en base. Un acte est « en attente de la CPAM »
# quand il est réalisé sur ordonnance, en circuit E, non figé, et que le dernier contrôle
# de son ordonnance courante lui trouve un défaut de date relative à l'acte (datée après
# l'acte, ou du jour même). Ce défaut-là n'est jamais demandable au médecin (on ne lui
# demande jamais d'antidater) : seule la décision de la CPAM — portée par les paramètres —
# ou celle de l'utilisatrice (facture totale au payeur) peut le lever. Calculé, l'état
# suit d'office les paramètres, les recontrôles et les bascules. Les autres défauts
# éventuels (signature, « à domicile »…) restent demandables au médecin, comme avant.


def _resultat_courant(acte: Acte) -> dict | None:
    """Résultat enregistré du contrôle de l'ordonnance courante pour un acte réalisé sur
    ordonnance, en E, non figé et non basculé ; None sinon."""
    if (
        acte is None or acte.pk is None
        or acte.realisation != Realisation.REALISE
        or acte.base_prise_en_charge != BasePriseEnCharge.ORDONNANCE
        or acte.circuit != CircuitFacturation.E
        or acte.fige_le is not None
        or acte.bascule_payeur_decidee
    ):
        return None
    ordonnance = ordonnance_courante(acte)
    if ordonnance is None or ordonnance.verdict == Verdict.A_CONTROLER:
        return None
    return (ordonnance.controles or {}).get(str(acte.pk)) or None


def motifs_attente_cpam(acte: Acte) -> tuple[NonConformite, ...]:
    """Défauts de date qui retiennent l'acte « en attente de la CPAM », ou () s'il ne
    l'est pas. # DÉCISION PROVISOIRE : couvre aussi une première ordonnance déjà datée
    après l'acte (aucune demande au médecin), même impasse, même issue."""
    resultat = _resultat_courant(acte)
    if resultat is None:
        return ()
    return tuple(nc for nc in (NonConformite(v) for v in resultat.get("non_conformites") or ())
                 if nc in NON_CONFORMITES_NON_DEMANDABLES)


def _reste_a_demander(acte: Acte) -> bool:
    """Le contrôle de l'acte a aussi trouvé quelque chose de demandable au médecin."""
    resultat = _resultat_courant(acte) or {}
    return bool(resultat.get("question_ald")) or any(
        NonConformite(v) not in NON_CONFORMITES_NON_DEMANDABLES
        for v in resultat.get("non_conformites") or ()
    )


def en_attente_cpam(acte: Acte) -> bool:
    return bool(motifs_attente_cpam(acte))


def actes_en_attente_cpam() -> list[Acte]:
    """Actes en attente de la décision de la CPAM, du plus ancien au plus récent."""
    candidats = (
        Acte.objects.filter(
            realisation=Realisation.REALISE,
            base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
            circuit=CircuitFacturation.E,
            fige_le__isnull=True,
            bascule_payeur_decidee=False,
        )
        .select_related("patient", "nomenclature", "visite__lieu")
        .order_by("date", "pk")
    )
    return [acte for acte in candidats if motifs_attente_cpam(acte)]


# --- Recontrôle quand un paramètre du contrôle change -------------------------------------


@dataclass(frozen=True)
class Recontrole:
    """Effet d'un changement de paramètre du contrôle (identifiants seulement)."""

    champ: str
    ancienne: bool
    nouvelle: bool
    ordonnances: tuple[int, ...] = ()
    actes_debloques: tuple[int, ...] = ()
    actes_remis_en_attente: tuple[int, ...] = ()
    echecs: tuple[int, ...] = ()


def _empreinte_stockee(resultat: dict | None):
    if resultat is None:
        return None
    return (frozenset(resultat.get("non_conformites") or ()), bool(resultat.get("question_ald")))


def _empreinte(resultat: regles_ordonnances.ResultatControle):
    return (frozenset(nc.value for nc in resultat.non_conformites), bool(resultat.question_ald))


def _actes_suivis(ordonnance: Ordonnance) -> list[Acte]:
    """Actes non figés dont l'ordonnance est l'ordonnance courante (ceux qu'elle décide)."""
    suivis = []
    for acte in ordonnance.actes.filter(fige_le__isnull=True).order_by("pk"):
        courante = ordonnance_courante(acte)
        if courante is not None and courante.pk == ordonnance.pk:
            suivis.append(acte)
    return suivis


def verdict_perime(ordonnance: Ordonnance) -> bool:
    """Le verdict enregistré ne correspond plus à ce que donnerait le contrôle avec les
    paramètres et les faits en vigueur (pour les actes qu'elle décide, ou sans acte).
    Calcul seul : rien n'est écrit."""
    ordonnance = Ordonnance.objects.get(pk=ordonnance.pk)
    if ordonnance.verdict == Verdict.A_CONTROLER or not ordonnance.cases_renseignees:
        return False
    parametres = ParametresOrdonnances.charger().vers_parametres_controle()
    controles = ordonnance.controles or {}
    if not ordonnance.actes.exists():
        attendu = regles_ordonnances.controler(faits_de(ordonnance), parametres)
        return _empreinte(attendu) != _empreinte_stockee(controles.get(CLE_SANS_ACTE))
    for acte in _actes_suivis(ordonnance):
        if acte.bascule_payeur_decidee:
            # Facture totale décidée : un recontrôle la déferait (vers C ou D) ; on ne
            # l'invite pas.
            return False
        attendu = regles_ordonnances.controler(faits_de(ordonnance, acte), parametres)
        if _empreinte(attendu) != _empreinte_stockee(controles.get(str(acte.pk))):
            return True
    return False


def _exiger_champ_controle(champ: str) -> None:
    if champ not in CHAMPS_PARAMETRES_CONTROLE:
        raise ValueError(f"{champ!r} n'est pas un paramètre du contrôle des ordonnances.")


def ordonnances_dependantes(champ: str, ancienne: bool, nouvelle: bool) -> list[Ordonnance]:
    """Ordonnances à recontrôler si ``champ`` passe de ``ancienne`` à ``nouvelle`` :
    contrôlées, cases renseignées, courantes d'au moins un acte non figé, dont le verdict
    pour un de ces actes DÉPEND du paramètre (résultat différent avec l'une et l'autre
    valeur) et n'est pas déjà celui de la nouvelle valeur (idempotence).

    # DÉCISION PROVISOIRE : une ordonnance dont un acte a déjà été basculé vers le payeur
    # (circuit F décidé, pas encore figé) est laissée telle quelle : la recontrôler le
    # ferait revenir vers C ou D, alors que la facture totale a été décidée.
    """
    _exiger_champ_controle(champ)
    base = ParametresOrdonnances.charger().vers_parametres_controle()
    avant = dataclasses.replace(base, **{champ: bool(ancienne)})
    apres = dataclasses.replace(base, **{champ: bool(nouvelle)})
    trouvees = []
    candidates = (Ordonnance.objects.exclude(verdict=Verdict.A_CONTROLER)
                  .filter(actes__fige_le__isnull=True).distinct().order_by("pk"))
    for ordonnance in candidates:
        if not ordonnance.cases_renseignees:
            continue
        actes = _actes_suivis(ordonnance)
        if not actes or any(a.bascule_payeur_decidee for a in actes):
            continue
        controles = ordonnance.controles or {}
        for acte in actes:
            faits = faits_de(ordonnance, acte)
            attendu = _empreinte(regles_ordonnances.controler(faits, apres))
            if attendu == _empreinte_stockee(controles.get(str(acte.pk))):
                continue
            if attendu == _empreinte(regles_ordonnances.controler(faits, avant)):
                continue
            trouvees.append(ordonnance)
            break
    return trouvees


def prevoir_recontrole(champ: str, nouvelle: bool) -> int:
    """Nombre d'ordonnances qui seraient recontrôlées si ``champ`` prenait ``nouvelle``
    (avertissement affiché avant la modification). Rien n'est écrit."""
    _exiger_champ_controle(champ)
    actuelle = bool(getattr(ParametresOrdonnances.charger(), champ))
    if actuelle == bool(nouvelle):
        return 0
    return len(ordonnances_dependantes(champ, actuelle, bool(nouvelle)))


def recontroler_apres_changement_de_parametre(champ: str, ancienne: bool, nouvelle: bool,
                                              utilisateur=None) -> Recontrole:
    """Recontrôle, par ``controler`` et sans nouvelle saisie (les cases déjà cochées
    suffisent), les ordonnances dont le verdict dépend du paramètre ``champ`` qui vient
    de passer de ``ancienne`` à ``nouvelle`` (déjà enregistré). Les actes se débloquent
    vers C ou D (ou retournent en attente), leurs tâches suivent ; les actes figés ne
    sont jamais touchés. Tracé au journal : paramètre, valeurs, nombres — aucun nom.

    Appelé à l'enregistrement du paramètre (signal ``post_save``, édition en ligne
    comprise). Idempotent : rappelé, il ne recontrôle plus rien.
    """
    _exiger_champ_controle(champ)
    ancienne, nouvelle = bool(ancienne), bool(nouvelle)
    if ancienne == nouvelle:
        return Recontrole(champ, ancienne, nouvelle)
    parametres = ParametresOrdonnances.charger()
    if bool(getattr(parametres, champ)) != nouvelle:
        raise ValueError("Le paramètre doit être enregistré avant le recontrôle.")
    ordonnances = ordonnances_dependantes(champ, ancienne, nouvelle)
    circuits_avant = {}
    for ordonnance in ordonnances:
        for acte in _actes_suivis(ordonnance):
            circuits_avant[acte.pk] = acte.circuit
    recontrolees, echecs = [], []
    for ordonnance in ordonnances:
        try:
            with transaction.atomic():
                controler(ordonnance, utilisateur)
        except (ControleIncomplet, ValidationError, ValueError, LookupError) as erreur:
            logger.warning("recontrole ordonnance=%s echec=%s", ordonnance.pk,
                           type(erreur).__name__)
            echecs.append(ordonnance.pk)
        else:
            recontrolees.append(ordonnance.pk)
    circuits_apres = dict(Acte.objects.filter(pk__in=circuits_avant)
                          .values_list("pk", "circuit"))
    debloques = tuple(sorted(pk for pk, c in circuits_avant.items()
                             if c == CircuitFacturation.E and circuits_apres[pk] != CircuitFacturation.E))
    remis = tuple(sorted(pk for pk, c in circuits_avant.items()
                         if c != CircuitFacturation.E and circuits_apres[pk] == CircuitFacturation.E))
    tracer(
        "parametre_controle_modifie", parametres, utilisateur=utilisateur, champ=champ,
        ancienne=ancienne, nouvelle=nouvelle, ordonnances_recontrolees=len(recontrolees),
        actes_debloques=len(debloques), actes_remis_en_attente=len(remis),
        echecs=len(echecs),
    )
    return Recontrole(champ, ancienne, nouvelle, tuple(recontrolees), debloques, remis,
                      tuple(echecs))
