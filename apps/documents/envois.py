"""Le seul chemin par lequel quelque chose sort du poste (brief §1, §3, §9).

Cycle d'un envoi :

    preparer()  → a_confirmer   rien ne part ; aperçu possible (apercu())
    confirmer() → confirme      date et utilisateur enregistrés ; contenu figé
    expedier()  → envoye        connecteur du canal (simulation par défaut)
                → en_attente_reseau  hors ligne : réessayé par expedier_en_attente()
                → echec         refus définitif du service
                → confirme + detail « brouillon »  messagerie en mode brouillon : le
                  message s'ouvre dans le logiciel de messagerie ; il reste « à envoyer
                  depuis la messagerie » jusqu'à enregistrer_envoi_manuel()
    annuler()   → annule        seulement avant l'envoi
    jours sans envoi            décision du 14/11/2026 : rien ne part vers une famille ou un
                                établissement (factures, relances) un jour sans envoi
                                (dimanche) ; voir ``restreindre_jours_d_envoi``. L'annonce
                                d'une visite (D92, 15/11/2026) se confirme, mais attend :
                                elle part le jour d'envoi suivant
                                (``differer_jours_d_envoi``, ``expedier_en_attente``)
    enregistrer_envoi_manuel()  → envoye  envoi fait à la main hors application (APImail,
                                          brouillon envoyé depuis la messagerie…)

Journal d'audit : action, identifiant de l'envoi, canal ; jamais l'adresse ni le corps.
"""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

from apps.socle import horloge
from apps.socle.journal import tracer
from connecteurs import registre
from connecteurs.brouillon import DETAIL_BROUILLON
from connecteurs.base import (
    CANAUX_COURRIER,
    CANAUX_MESSAGERIE,
    AdressePostale,
    ConnecteurReelIndisponible,
    CourrierSortant,
    ErreurConnecteur,
    ErreurReseau,
    MessageSortant,
    SmsSortant,
)

from .models import CanalEnvoi, Document, Envoi, StatutEnvoi
from .stockage import DocumentAltere, ouvrir

logger = logging.getLogger("ortho.envois")

# DÉCISION PROVISOIRE : longueur maximale d'un SMS lue dans
# settings.ENVOIS_SMS_LONGUEUR_MAX, 160 caractères (un SMS simple) à défaut ; à déplacer
# dans les paramètres du cabinet quand le SMS sera décidé (brief §14).
SMS_LONGUEUR_MAX_DEFAUT = 160

_TELEPHONE = re.compile(r"^\+?[0-9][0-9 .\-]{5,19}$")

# Sérialise les expéditions du processus : l'interface et la tâche périodique ne peuvent
# pas expédier le même envoi deux fois en parallèle (application mono-poste).
_verrou_expedition = threading.RLock()


class ErreurEnvoi(Exception):
    """Base des erreurs du service d'envois."""


class AdresseManquante(ErreurEnvoi):
    """Le contact n'a pas de coordonnée pour ce canal, et aucune adresse n'est fournie."""


class AdresseInvalide(ErreurEnvoi):
    pass


class ContenuInvalide(ErreurEnvoi):
    """Pièces ou texte incompatibles avec le canal (SMS trop long, courrier sans PDF…)."""


class EnvoiNonConfirme(ErreurEnvoi):
    """Un envoi ne part jamais sans confirmation (brief §1)."""


class TransitionInterdite(ErreurEnvoi):
    pass


class JourSansEnvoi(ErreurEnvoi):
    """Décision du 14/11/2026 : rien ne part ce jour-là vers une famille ou un
    établissement (factures, relances). ``prochain`` : premier jour où cela peut partir."""

    def __init__(self, message: str, *, jour: date, prochain: date):
        super().__init__(message)
        self.jour = jour
        self.prochain = prochain


# --- Jours sans envoi (décision du 14/11/2026) --------------------------------------

NOMS_JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")

# Type d'objet lié (« facturation.facture »…) → fonction qui rend les jours sans envoi
# (lundi = 0, dimanche = 6). Les applications qui envoient vers les familles et les
# établissements s'y inscrivent au démarrage (``apps.relances.apps``) : ce module ne
# dépend d'aucune d'elles. Les courriers aux médecins et les comptes rendus n'y sont pas.
_JOURS_SANS_ENVOI: dict[str, Callable[[], Iterable[int]]] = {}
# Types dont l'envoi, confirmé un jour sans envoi, attend au lieu d'être refusé (décision
# D92 du 15/11/2026 : l'annonce d'une visite part le lundi).
_ENVOIS_DIFFERES: set[str] = set()
# ``Envoi.detail`` d'un envoi confirmé un jour sans envoi, qui attend le jour suivant.
DETAIL_JOUR_SANS_ENVOI = "jour_sans_envoi"


def restreindre_jours_d_envoi(objet_types: Iterable[str],
                              jours_sans_envoi: Callable[[], Iterable[int]]) -> None:
    """Les envois liés à ces types d'objets ne partent pas les jours rendus par
    ``jours_sans_envoi`` (un paramètre, lu à chaque envoi) : ils ne se confirment pas ce
    jour-là (``JourSansEnvoi``), rien ne part."""
    for objet_type in objet_types:
        _JOURS_SANS_ENVOI[objet_type] = jours_sans_envoi
        _ENVOIS_DIFFERES.discard(objet_type)


def differer_jours_d_envoi(objet_types: Iterable[str],
                           jours_sans_envoi: Callable[[], Iterable[int]]) -> None:
    """Les envois liés à ces types d'objets ne partent pas non plus les jours rendus par
    ``jours_sans_envoi``, mais se confirment quand même : l'envoi est mis en attente et
    ``expedier_en_attente`` l'expédie le premier jour d'envoi suivant (décision D92)."""
    for objet_type in objet_types:
        _JOURS_SANS_ENVOI[objet_type] = jours_sans_envoi
        _ENVOIS_DIFFERES.add(objet_type)


def est_differe(envoi: Envoi) -> bool:
    """Vrai si l'envoi, confirmé un jour sans envoi, attend au lieu d'être refusé."""
    return (envoi.objet_type or "") in _ENVOIS_DIFFERES


def message_report(envoi: Envoi) -> str:
    """« Pas d'envoi le dimanche : cela partira lundi. » pour un envoi qui attend le
    prochain jour d'envoi ; vide sinon."""
    if envoi.statut != StatutEnvoi.EN_ATTENTE_RESEAU or envoi.detail != DETAIL_JOUR_SANS_ENVOI:
        return ""
    jour = horloge.aujourdhui()
    prochain = prochain_jour_d_envoi(envoi, jour)
    if prochain is None:
        return envoi.erreur or ""
    return message_jour_sans_envoi(jour, prochain, automatique=True)


def prochain_jour_d_envoi(envoi: Envoi, jour: date | None = None) -> date | None:
    """None si l'envoi peut partir ``jour`` (aujourd'hui par défaut) ; sinon le premier
    jour suivant où il le peut."""
    fournisseur = _JOURS_SANS_ENVOI.get(envoi.objet_type or "")
    if fournisseur is None:
        return None
    jours = {int(j) for j in (fournisseur() or ())}
    jour = jour or horloge.aujourdhui()
    if jour.weekday() not in jours or len(jours) >= 7:
        return None
    prochain = jour + timedelta(days=1)
    while prochain.weekday() in jours:
        prochain += timedelta(days=1)
    return prochain


def message_jour_sans_envoi(jour: date, prochain: date, *, automatique: bool) -> str:
    """« Pas d'envoi le dimanche : cela partira lundi. » pour un envoi qui partira tout
    seul (en attente du réseau) ; sinon, rien n'est parti et c'est à refaire."""
    if automatique:
        return (f"Pas d'envoi le {NOMS_JOURS[jour.weekday()]} : cela partira "
                f"{NOMS_JOURS[prochain.weekday()]}.")
    return (f"Pas d'envoi le {NOMS_JOURS[jour.weekday()]} : rien n'est parti. Vous pourrez "
            f"l'envoyer {NOMS_JOURS[prochain.weekday()]}.")


def _exiger_jour_d_envoi(envoi: Envoi, *, automatique: bool) -> None:
    jour = horloge.aujourdhui()
    prochain = prochain_jour_d_envoi(envoi, jour)
    if prochain is not None:
        raise JourSansEnvoi(message_jour_sans_envoi(jour, prochain, automatique=automatique),
                            jour=jour, prochain=prochain)


@dataclass
class RapportLot:
    envoyes: list[int] = field(default_factory=list)
    en_attente_reseau: list[int] = field(default_factory=list)
    echecs: list[int] = field(default_factory=list)
    # (identifiant de l'envoi, code du motif) : non confirmé ou non expédié.
    ecartes: list[tuple[int, str]] = field(default_factory=list)
    # Brouillons ouverts dans le logiciel de messagerie, à envoyer depuis celui-ci.
    brouillons: list[int] = field(default_factory=list)

    @property
    def total(self) -> int:
        return (len(self.envoyes) + len(self.en_attente_reseau) + len(self.echecs)
                + len(self.ecartes) + len(self.brouillons))


# --- Adresses ----------------------------------------------------------------------


def longueur_max_sms() -> int:
    return int(getattr(settings, "ENVOIS_SMS_LONGUEUR_MAX", SMS_LONGUEUR_MAX_DEFAUT))


def adresse_postale_du_contact(contact) -> AdressePostale | None:
    """Adresse postale structurée d'un contact, lignes dans l'ordre de la norme postale."""
    if not (contact.adresse_rue and contact.code_postal and contact.ville):
        return None
    nom = " ".join(p for p in (contact.civilite, contact.prenom, contact.nom.upper()) if p)
    voie = " ".join(p for p in (contact.adresse_numero, contact.adresse_rue) if p)
    lignes = tuple(l.strip() for l in (contact.adresse_complement, voie) if l and l.strip())
    try:
        return AdressePostale(
            destinataire=nom.strip(), lignes=lignes,
            code_postal=contact.code_postal.strip(), ville=contact.ville.strip().upper(),
        )
    except ValueError:
        return None


def adresse_du_contact(contact, canal: str) -> str:
    """Coordonnée du contact pour le canal ; lève AdresseManquante si elle manque."""
    if contact is None:
        raise AdresseManquante("Aucun destinataire ni adresse.")
    if canal in CANAUX_COURRIER:
        adresse = adresse_postale_du_contact(contact)
        valeur = adresse.en_texte() if adresse else ""
    else:
        valeur = {
            CanalEnvoi.EMAIL: contact.email,
            CanalEnvoi.APICRYPT: contact.adresse_apicrypt,
            CanalEnvoi.MSSANTE: contact.adresse_mssante,
            CanalEnvoi.SMS: contact.telephone_portable,
        }[canal]
    valeur = (valeur or "").strip()
    if not valeur:
        raise AdresseManquante(f"Le contact n° {contact.pk} n'a pas de coordonnée pour ce canal.")
    return valeur


def _valider_adresse(canal: str, adresse: str) -> str:
    if canal in CANAUX_MESSAGERIE:
        try:
            validate_email(adresse)
        except ValidationError:
            raise AdresseInvalide("Adresse électronique invalide.") from None
        return adresse
    if canal in CANAUX_COURRIER:
        try:
            return AdressePostale.depuis_texte(adresse).en_texte()
        except ValueError as erreur:
            raise AdresseInvalide(str(erreur)) from None
    if not _TELEPHONE.match(adresse):
        raise AdresseInvalide("Numéro de téléphone invalide.")
    return adresse


def _valider_contenu(canal: str, corps: str, pieces: list[Document]) -> None:
    if canal == CanalEnvoi.SMS:
        if pieces:
            raise ContenuInvalide("Un SMS ne porte pas de pièce jointe.")
        if not corps.strip():
            raise ContenuInvalide("SMS vide.")
        if len(corps) > longueur_max_sms():
            raise ContenuInvalide(f"SMS trop long : {longueur_max_sms()} caractères au plus.")
    elif canal in CANAUX_COURRIER:
        # DÉCISION PROVISOIRE : un courrier porte exactement un PDF ; l'assemblage de
        # plusieurs documents (relance + facture) se fera en amont, en un seul PDF.
        if len(pieces) != 1 or not pieces[0].nom_fichier.lower().endswith(".pdf"):
            raise ContenuInvalide("Un courrier porte exactement un document PDF.")


# --- Préparation et aperçu ---------------------------------------------------------


def preparer(*, canal, destinataire=None, adresse="", objet="", corps="", pieces=(),
             objet_lie=None, texte_personnalise: str = "") -> Envoi:
    """Crée un envoi `a_confirmer`. Rien ne part.

    ``texte_personnalise`` : phrase de ``personnalisation.mention`` quand le texte vient
    d'un modèle personnalisé pour un établissement ou un contact (décision D100) ;
    montrée dans l'aperçu de l'envoi."""
    if canal not in CanalEnvoi.values:
        raise ValueError(f"Canal d'envoi inconnu : {canal}")
    adresse = (adresse or "").strip() or adresse_du_contact(destinataire, canal)
    adresse = _valider_adresse(canal, adresse)
    corps = corps or ""
    pieces = list(pieces)
    for piece in pieces:
        if not isinstance(piece, Document) or piece.pk is None:
            raise ContenuInvalide("Les pièces sont des documents enregistrés.")
        ouvrir(piece)  # DocumentAltere si le fichier a changé
    _valider_contenu(canal, corps, pieces)
    if objet_lie is not None and objet_lie.pk is None:
        raise ValueError("L'objet lié doit être enregistré.")

    with transaction.atomic():
        envoi = Envoi.objects.create(
            canal=canal,
            destinataire=destinataire,
            adresse=adresse,
            objet=objet or "",
            corps=corps,
            objet_type=objet_lie._meta.label_lower if objet_lie is not None else "",
            objet_id=objet_lie.pk if objet_lie is not None else None,
            texte_personnalise=(texte_personnalise or "")[:300],
        )
        if pieces:
            envoi.pieces.set(pieces)
        tracer("envoi_prepare", envoi, canal=canal, pieces=len(pieces))
    return envoi


def apercu(envoi: Envoi) -> dict:
    """Tout ce qui partira, tel qu'il partira, pour l'écran de confirmation."""
    return {
        "id": envoi.pk,
        "canal": envoi.canal,
        "canal_libelle": envoi.get_canal_display(),
        "statut": envoi.statut,
        "destinataire": str(envoi.destinataire) if envoi.destinataire_id else "",
        "adresse": envoi.adresse,
        "objet": envoi.objet,
        "corps": envoi.corps,
        "pieces": [
            {"id": d.pk, "nom": d.nom_fichier, "taille": d.taille}
            for d in envoi.pieces.order_by("pk")
        ],
        "simulation": registre.simulation_active(envoi.canal),
        "texte_personnalise": envoi.texte_personnalise,
    }


# --- Confirmation, expédition ------------------------------------------------------


def _recharger(envoi: Envoi) -> Envoi:
    return Envoi.objects.get(pk=envoi.pk)


def _exiger_utilisateur(utilisateur) -> None:
    if utilisateur is None:
        raise ValueError("Une confirmation se fait par un utilisateur identifié.")


def confirmer(envoi: Envoi, utilisateur) -> Envoi:
    """`a_confirmer` → `confirme`. Sans effet sur un envoi déjà confirmé ou parti."""
    _exiger_utilisateur(utilisateur)
    with _verrou_expedition, transaction.atomic():
        envoi = _recharger(envoi)
        if envoi.statut in (StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU,
                            StatutEnvoi.ENVOYE):
            return envoi
        if envoi.statut != StatutEnvoi.A_CONFIRMER:
            raise TransitionInterdite(f"Envoi {envoi.get_statut_display().lower()} : "
                                      "confirmation impossible.")
        if not est_differe(envoi):
            # Factures, relances : rien n'est confirmé un dimanche. Annonce de visite
            # (D92) : confirmée, elle attendra le jour d'envoi suivant (``expedier``).
            _exiger_jour_d_envoi(envoi, automatique=False)
        envoi.statut = StatutEnvoi.CONFIRME
        envoi.confirme_le = horloge.maintenant()
        envoi.confirme_par = utilisateur
        envoi.save(update_fields=["statut", "confirme_le", "confirme_par"])
        tracer("envoi_confirme", envoi, utilisateur=utilisateur, canal=envoi.canal)
    return envoi


def _sortant(envoi: Envoi):
    reference = f"envoi-{envoi.pk}"
    pieces = list(envoi.pieces.order_by("pk"))
    if envoi.canal in CANAUX_MESSAGERIE:
        return MessageSortant(
            canal=envoi.canal, adresse=envoi.adresse, objet=envoi.objet, corps=envoi.corps,
            pieces=tuple((d.nom_fichier, ouvrir(d)) for d in pieces), reference=reference,
        )
    if envoi.canal in CANAUX_COURRIER:
        recommande = envoi.canal == CanalEnvoi.RECOMMANDE_AR
        return CourrierSortant(
            adresse=AdressePostale.depuis_texte(envoi.adresse), pdf=ouvrir(pieces[0]),
            recommande=recommande, avis_de_reception=recommande, reference=reference,
        )
    return SmsSortant(numero=envoi.adresse, texte=envoi.corps, reference=reference)


def _clore_en_echec(envoi: Envoi, erreur: str, code: str) -> Envoi:
    envoi.statut = StatutEnvoi.ECHEC
    envoi.erreur = erreur
    envoi.save(update_fields=["statut", "erreur"])
    tracer("envoi_echec", envoi, canal=envoi.canal, motif=code, tentative=envoi.tentatives)
    logger.warning("envoi echec id=%s canal=%s motif=%s", envoi.pk, envoi.canal, code)
    return envoi


def _mettre_en_attente_du_jour_d_envoi(envoi: Envoi, jour: date, prochain: date) -> Envoi:
    """Décision D92 : envoi confirmé un jour sans envoi (annonce de visite) ; rien ne
    part, il attend et ``expedier_en_attente`` l'expédie le jour ``prochain``."""
    message = message_jour_sans_envoi(jour, prochain, automatique=True)
    if (envoi.statut != StatutEnvoi.EN_ATTENTE_RESEAU or envoi.detail != DETAIL_JOUR_SANS_ENVOI
            or envoi.erreur != message):
        envoi.statut = StatutEnvoi.EN_ATTENTE_RESEAU
        envoi.detail = DETAIL_JOUR_SANS_ENVOI
        envoi.erreur = message
        envoi.save(update_fields=["statut", "detail", "erreur"])
        tracer("envoi_differe", envoi, canal=envoi.canal, jour_d_envoi=prochain)
        logger.info("envoi differe id=%s canal=%s", envoi.pk, envoi.canal)
    return envoi


def expedier(envoi: Envoi) -> Envoi:
    """Remet un envoi confirmé au connecteur de son canal. Idempotent.

    Lève EnvoiNonConfirme avant confirmation, TransitionInterdite pour un envoi annulé ou
    en échec, ConnecteurReelIndisponible si le mode réel est demandé (l'envoi reste alors
    `confirme`, rien n'est parti), JourSansEnvoi un jour sans envoi pour une facture ou
    une relance (l'envoi garde son état : en attente du réseau, il partira le prochain
    jour d'envoi). Annonce de visite un jour sans envoi (D92) : rien ne part, l'envoi
    passe en attente (``message_report``) et partira le prochain jour d'envoi.
    """
    with _verrou_expedition:
        envoi = _recharger(envoi)
        if envoi.statut == StatutEnvoi.ENVOYE or envoi.brouillon_cree:
            return envoi  # déjà parti, ou brouillon déjà créé : rien ne repart
        if envoi.statut == StatutEnvoi.A_CONFIRMER:
            raise EnvoiNonConfirme("Un envoi ne part qu'après aperçu et confirmation.")
        if envoi.statut not in (StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU):
            raise TransitionInterdite(f"Envoi {envoi.get_statut_display().lower()} : "
                                      "expédition impossible.")
        if est_differe(envoi):
            jour = horloge.aujourdhui()
            prochain = prochain_jour_d_envoi(envoi, jour)
            if prochain is not None:
                return _mettre_en_attente_du_jour_d_envoi(envoi, jour, prochain)
        _exiger_jour_d_envoi(envoi,
                             automatique=envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU)

        connecteur = registre.pour_canal(envoi.canal)  # ConnecteurReelIndisponible
        try:
            sortant = _sortant(envoi)
        except DocumentAltere as erreur:
            return _clore_en_echec(envoi, str(erreur), "piece_alteree")

        envoi.tentatives += 1
        envoi.save(update_fields=["tentatives"])
        try:
            resultat = connecteur.envoyer(sortant)
        except ErreurReseau as erreur:
            envoi.statut = StatutEnvoi.EN_ATTENTE_RESEAU
            envoi.erreur = str(erreur)
            envoi.save(update_fields=["statut", "erreur"])
            tracer("envoi_en_attente_reseau", envoi, canal=envoi.canal,
                   tentative=envoi.tentatives)
            logger.info("envoi en_attente_reseau id=%s canal=%s", envoi.pk, envoi.canal)
            return envoi
        except ErreurConnecteur as erreur:
            return _clore_en_echec(envoi, str(erreur), "refus_service")

        if resultat.detail.startswith(DETAIL_BROUILLON):
            # Rien n'est parti : le brouillon attend dans le logiciel de messagerie.
            envoi.statut = StatutEnvoi.CONFIRME
            envoi.identifiant_externe = resultat.identifiant_externe
            envoi.simule = False
            envoi.detail = resultat.detail[:200]
            envoi.erreur = "" if resultat.detail == DETAIL_BROUILLON else (
                "Brouillon créé, mais le logiciel de messagerie ne s'est pas ouvert : "
                "rouvrez-le depuis l'écran Envois.")
            envoi.save(update_fields=["statut", "identifiant_externe", "simule", "detail",
                                      "erreur"])
            tracer("envoi_brouillon", envoi, canal=envoi.canal, tentative=envoi.tentatives,
                   ouvert=resultat.detail == DETAIL_BROUILLON)
            logger.info("envoi brouillon id=%s canal=%s", envoi.pk, envoi.canal)
            return envoi

        envoi.statut = StatutEnvoi.ENVOYE
        envoi.identifiant_externe = resultat.identifiant_externe
        envoi.simule = resultat.simule
        envoi.detail = resultat.detail[:200]
        envoi.erreur = ""
        envoi.envoye_le = horloge.maintenant()
        envoi.save(update_fields=["statut", "identifiant_externe", "simule", "detail",
                                  "erreur", "envoye_le"])
        tracer("envoi_expedie", envoi, canal=envoi.canal, simule=resultat.simule,
               identifiant_externe=resultat.identifiant_externe, tentative=envoi.tentatives)
        logger.info("envoi expedie id=%s canal=%s simule=%s", envoi.pk, envoi.canal,
                    resultat.simule)
        return envoi


def confirmer_et_expedier_lot(envois: Iterable[Envoi], utilisateur) -> RapportLot:
    """Validation par lot (relances, brief §1) : confirme puis expédie chaque envoi choisi."""
    _exiger_utilisateur(utilisateur)
    rapport = RapportLot()
    for envoi in envois:
        try:
            envoi = expedier(confirmer(envoi, utilisateur))
        except ErreurEnvoi as erreur:
            rapport.ecartes.append((envoi.pk, type(erreur).__name__))
            continue
        except ConnecteurReelIndisponible:
            rapport.ecartes.append((envoi.pk, "ConnecteurReelIndisponible"))
            continue
        if envoi.brouillon_cree:
            rapport.brouillons.append(envoi.pk)
            continue
        {
            StatutEnvoi.ENVOYE: rapport.envoyes,
            StatutEnvoi.EN_ATTENTE_RESEAU: rapport.en_attente_reseau,
            StatutEnvoi.ECHEC: rapport.echecs,
        }[envoi.statut].append(envoi.pk)
    tracer("envoi_lot", utilisateur=utilisateur, envoyes=len(rapport.envoyes),
           en_attente_reseau=len(rapport.en_attente_reseau), echecs=len(rapport.echecs),
           ecartes=len(rapport.ecartes), brouillons=len(rapport.brouillons))
    return rapport


def expedier_en_attente() -> int:
    """Réessaie les envois `en_attente_reseau`, du plus ancien au plus récent ; s'arrête au
    premier encore hors ligne. Renvoie le nombre d'envois partis. Appelé au démarrage et
    périodiquement (le connecteur réel est repris s'il est actif).

    Un connecteur « interactif » (brouillon, qui ouvre une fenêtre) n'est jamais lancé
    d'ici : ces envois se reprennent par « Réessayer » sur l'écran Envois. Enfin, ouvre
    une tâche pour chaque envoi en attente depuis trop longtemps."""
    partis = 0
    for pk, canal, objet_type in Envoi.objects.filter(statut=StatutEnvoi.EN_ATTENTE_RESEAU) \
            .order_by("pk").values_list("pk", "canal", "objet_type"):
        if prochain_jour_d_envoi(Envoi(pk=pk, objet_type=objet_type)) is not None:
            # Décision du 14/11/2026 : une facture ou une relance en attente ne part pas
            # un jour sans envoi (dimanche) ; elle partira le prochain jour d'envoi. De
            # même pour l'annonce d'une visite confirmée un dimanche (D92).
            continue
        try:
            if getattr(registre.pour_canal(canal), "interactif", False):
                continue
            envoi = expedier(Envoi(pk=pk))
        except ConnecteurReelIndisponible:
            logger.warning("envois en attente : connecteur reel indisponible")
            break
        except TransitionInterdite:
            continue  # annulé entre-temps
        if envoi.statut == StatutEnvoi.ENVOYE:
            partis += 1
        elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
            break
    signaler_attentes_anciennes()
    return partis


# L'entretien l'exécute hors transaction : un envoi réel peut attendre le serveur de
# messagerie jusqu'à son délai, et une transaction SQLite IMMEDIATE ouverte pendant ce
# temps bloquerait toutes les écritures de l'interface. Chaque écriture d'`expedier`
# est déjà unitaire, comme lorsqu'il est appelé depuis un écran.
expedier_en_attente.entretien_sans_transaction = True


def cle_tache_attente(envoi_pk: int) -> str:
    return f"envoi:{envoi_pk}:attente"


def signaler_attentes_anciennes() -> int:
    """Ouvre une tâche pour chaque envoi en attente du réseau depuis plus de N jours
    (`ParametresMessagerie.alerte_attente_jours`), et clôt celles des envois repartis
    ou annulés. Libellé sans nom ni adresse. Rend le nombre de tâches ouvertes."""
    from datetime import timedelta

    from django.urls import reverse

    from apps.socle import taches
    from apps.socle.models import Tache

    from .models import ParametresMessagerie

    jours = ParametresMessagerie.lire().alerte_attente_jours
    limite = horloge.maintenant() - timedelta(days=jours)
    anciens = Envoi.objects.filter(statut=StatutEnvoi.EN_ATTENTE_RESEAU) \
        .filter(confirme_le__lt=limite).order_by("pk")
    url = reverse("documents:envois") + f"?statut={StatutEnvoi.EN_ATTENTE_RESEAU}"
    ouvertes = 0
    for envoi in anciens:
        # DÉCISION PROVISOIRE : type « tâche libre » (le socle n'a pas de type « envoi »).
        tache = taches.ouvrir(
            Tache.Type.LIBRE,
            f"Envoi n° {envoi.pk} ({envoi.get_canal_display()}) en attente du réseau depuis "
            f"plus de {jours} jour(s) : vérifier la connexion et la messagerie",
            cle=cle_tache_attente(envoi.pk), objet=envoi, echeance=horloge.aujourdhui(),
            url_cible=url)  # close à la main : elle n'est pas rouverte à chaque passage
        ouvertes += int(tache.ouverte)
    for tache in Tache.objects.filter(statut=Tache.Statut.A_FAIRE, cle__startswith="envoi:",
                                      cle__endswith=":attente"):
        if not Envoi.objects.filter(pk=tache.objet_id,
                                    statut=StatutEnvoi.EN_ATTENTE_RESEAU).exists():
            taches.changer_statut(tache, Tache.Statut.FAITE)
    return ouvertes


def annuler(envoi: Envoi, utilisateur) -> Envoi:
    """Annule un envoi qui n'est pas encore parti."""
    _exiger_utilisateur(utilisateur)
    with _verrou_expedition, transaction.atomic():
        envoi = _recharger(envoi)
        if envoi.statut == StatutEnvoi.ANNULE:
            return envoi
        if envoi.statut not in (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME,
                                StatutEnvoi.EN_ATTENTE_RESEAU):
            raise TransitionInterdite(f"Envoi {envoi.get_statut_display().lower()} : "
                                      "annulation impossible.")
        envoi.statut = StatutEnvoi.ANNULE
        envoi.save(update_fields=["statut"])
        tracer("envoi_annule", envoi, utilisateur=utilisateur, canal=envoi.canal)
    return envoi


def annuler_automatiquement(envoi: Envoi, motif: str) -> Envoi:
    """Annule, sans utilisateur, un envoi qui n'est pas encore parti : arrêt décidé par une
    règle (paiement rapproché, avoir, décès…). Même transition que ``annuler`` ; refusée
    pour un envoi parti ou en échec. ``motif`` est un code court (jamais un nom ni un
    texte saisi) : il est écrit au journal avec ``automatique=True``."""
    motif = (motif or "").strip()
    if not motif:
        raise ValueError("Une annulation automatique porte un motif.")
    with _verrou_expedition, transaction.atomic():
        envoi = _recharger(envoi)
        if envoi.statut == StatutEnvoi.ANNULE:
            return envoi
        if envoi.statut not in (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME,
                                StatutEnvoi.EN_ATTENTE_RESEAU):
            raise TransitionInterdite(f"Envoi {envoi.get_statut_display().lower()} : "
                                      "annulation impossible.")
        envoi.statut = StatutEnvoi.ANNULE
        envoi.save(update_fields=["statut"])
        tracer("envoi_annule", envoi, canal=envoi.canal, automatique=True, motif=motif)
    return envoi


def enregistrer_envoi_manuel(envoi: Envoi, utilisateur) -> Envoi:
    """Note d'un clic un envoi fait à la main hors application (Apicrypt depuis APImail,
    brief §9). Aucun connecteur n'est appelé."""
    _exiger_utilisateur(utilisateur)
    with _verrou_expedition, transaction.atomic():
        envoi = _recharger(envoi)
        if envoi.statut == StatutEnvoi.ENVOYE:
            return envoi
        if envoi.statut not in (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME,
                                StatutEnvoi.EN_ATTENTE_RESEAU):
            raise TransitionInterdite(f"Envoi {envoi.get_statut_display().lower()} : "
                                      "impossible de le noter envoyé.")
        maintenant = horloge.maintenant()
        if envoi.confirme_le is None:
            envoi.confirme_le, envoi.confirme_par = maintenant, utilisateur
        envoi.statut = StatutEnvoi.ENVOYE
        envoi.simule = False
        envoi.detail = "manuel"
        envoi.erreur = ""
        envoi.envoye_le = maintenant
        envoi.save(update_fields=["statut", "simule", "detail", "erreur", "envoye_le",
                                  "confirme_le", "confirme_par"])
        tracer("envoi_manuel", envoi, utilisateur=utilisateur, canal=envoi.canal)
    return envoi
