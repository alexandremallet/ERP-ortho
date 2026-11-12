"""Relances et recouvrement des factures (brief §6.7, §7 « Calendrier de relance »,
« Règles de relance », « Référence de paiement »).

Cycle d'une relance :

    examiner() / relances_dues()   lecture seule : étapes dues, destinataires proposés
    preparer_relance()             → a_confirmer   envois préparés, rien ne part
    valider_lot()                  → envoyee       après confirmation, par lot
    preparer_mise_en_demeure()     → a_confirmer   lettre recommandée + copie e-mail
    valider_mise_en_demeure()      → envoyee       validation explicite, hors lot
    annuler_relance(), arrêts      → annulee       paiement, contestation, décès, avoir

Toute la logique du calendrier est dans ``regles.relances`` : ce module fournit les faits
(``faits_de``) et stocke les résultats. Règle 1 : les relances dues ne se proposent
qu'après l'import du relevé de la semaine — c'est ``revue.etat_revue`` qui en décide.

Journal d'audit : identifiants, codes et montants seulement ; jamais un nom ni un texte.
"""
from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from apps.documents import envois as service_envois
from apps.documents import stockage
from apps.documents.models import CanalEnvoi, Document, Envoi, StatutEnvoi, TypeDocument
from apps.facturation.messages import date_fr, euros
from apps.facturation.models import (
    Avoir,
    Creance,
    Debiteur,
    Facture,
    StatutCreance,
    StatutFacture,
    TypeFacture,
)
from apps.paiements import soldes
from apps.referentiels.models import Contact, ContactPatient, RoleContact
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from connecteurs.base import AdressePostale
from regles import relances as regles
from regles.relances import Canal, CodeEtape, Decision, EtapeCalendrier

from . import messages
from .models import (
    STATUTS_EN_COURS,
    DecisionFinale,
    ParametresRelances,
    Relance,
    StatutRelance,
    SuiviRecouvrement,
)

logger = logging.getLogger("ortho.relances")

ZERO = Decimal("0.00")
GenerateurPDF = Callable[[str, Path], object]

LIBELLES_ETAPES = {
    CodeEtape.RELANCE_1: "Relance 1",
    CodeEtape.RELANCE_2: "Relance 2",
    CodeEtape.RELANCE_3: "Relance 3",
    CodeEtape.MISE_EN_DEMEURE: "Mise en demeure",
    CodeEtape.FIN_AMIABLE: "Fin de la procédure amiable",
}
ETAPES_MESSAGE = (CodeEtape.RELANCE_1, CodeEtape.RELANCE_2, CodeEtape.RELANCE_3)

# Canaux du calendrier qui sont des envois ; les tâches (appel, décision) n'en sont pas.
CANAL_ENVOI = {
    Canal.EMAIL: CanalEnvoi.EMAIL,
    Canal.SMS: CanalEnvoi.SMS,
    Canal.COURRIER_SIMPLE: CanalEnvoi.COURRIER_SIMPLE,
    Canal.RECOMMANDE_AR: CanalEnvoi.RECOMMANDE_AR,
}
# Canaux qu'une relance 1 à 3 peut emprunter si l'utilisatrice les choisit ; le
# recommandé est réservé à la mise en demeure, après validation explicite.
CANAUX_RELANCE = (CanalEnvoi.EMAIL, CanalEnvoi.SMS, CanalEnvoi.COURRIER_SIMPLE)
_ENVOIS_NON_PARTIS = (StatutEnvoi.A_CONFIRMER, StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU)
# Rôles qui peuvent recevoir une mise en demeure (brief §6.7, §7 règle 4).
ROLES_MISE_EN_DEMEURE = (RoleContact.PAYEUR, RoleContact.REPRESENTANT_LEGAL)
# Destinataire d'une relance de facture d'établissement : l'établissement lui-même, sans
# contact (e-mail de facturation de l'entité ou du lieu, adresse figée de la facture).
ETABLISSEMENT = "etablissement"


# --- Erreurs -----------------------------------------------------------------------


class ErreurRelance(Exception):
    """Base des erreurs des relances."""


class EtapeNonDue(ErreurRelance):
    """L'étape demandée n'est pas celle que le calendrier rend due aujourd'hui."""


class RelanceDejaPreparee(ErreurRelance):
    def __init__(self, relance: Relance):
        super().__init__(f"La relance n°{relance.pk} de cette étape est déjà préparée.")
        self.relance = relance


class AucunEnvoiPossible(ErreurRelance):
    """Aucun destinataire n'est joignable par les canaux demandés : rien n'est créé."""

    def __init__(self, signalements: list[dict]):
        super().__init__("Aucun envoi possible : coordonnées manquantes.")
        self.signalements = signalements


class DestinataireInvalide(ErreurRelance):
    pass


class MiseEnDemeureHorsLot(ErreurRelance):
    """Une mise en demeure ne se valide jamais dans un lot (brief §6.7)."""


class ConfirmationRequise(ErreurRelance):
    """La mise en demeure exige une validation explicite (``confirmation=True``)."""


class LettrePerimee(ErreurRelance):
    """La lettre de mise en demeure n'est pas datée du jour : délai faussé, à refaire."""


class DecisionInvalide(ErreurRelance):
    pass


class PDFInvalide(ErreurRelance):
    pass


# --- Clés des tâches ---------------------------------------------------------------


def cle_appel(facture_id: int) -> str:
    return f"relance:{facture_id}:appel"


def cle_abandon(facture_id: int) -> str:
    return f"relance:{facture_id}:abandon"


def cle_decision(facture_id: int) -> str:
    return f"relance:{facture_id}:decision"


def cle_contestation(facture_id: int) -> str:
    return f"relance:{facture_id}:contestation"


def cle_deces(facture_id: int) -> str:
    return f"relance:{facture_id}:deces"


def cle_prescription(facture_id: int) -> str:
    return f"relance:{facture_id}:prescription"


_CLES_DE_SUIVI = (cle_appel, cle_abandon, cle_decision, cle_deces, cle_prescription)


# --- Faits ---------------------------------------------------------------------------


def _jour(instant) -> date:
    return timezone.localdate(instant)


def _code(etape) -> CodeEtape:
    if isinstance(etape, CodeEtape):
        return etape
    if isinstance(etape, EtapeCalendrier):
        return etape.code
    return CodeEtape(etape)


def parametres() -> ParametresRelances:
    return ParametresRelances.charger()


def faits_de(facture: Facture) -> regles.FaitsFacture:
    """État de la facture vu par ``regles.relances.prochaine_action``."""
    suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()
    ordre = [c.value for c in CodeEtape]
    faites = sorted(
        Relance.objects.filter(facture_id=facture.pk, statut=StatutRelance.ENVOYEE),
        key=lambda r: (r.envoyee_le, ordre.index(r.etape), r.pk),
    )
    patient = facture.patient
    return regles.FaitsFacture(
        date_envoi=_jour(facture.envoyee_le) if facture.envoyee_le else None,
        montant=Decimal(facture.total),
        solde=soldes.solde_facture(facture),
        etapes_faites=tuple((CodeEtape(r.etape), _jour(r.envoyee_le)) for r in faites),
        contestee=bool(suivi and suivi.contestee),
        # Facture d'établissement : l'établissement paie, le décès d'un résident n'arrête
        # rien ; une facture mensuelle n'a d'ailleurs pas de patient unique (lot 6).
        patient_decede=(not facture.est_etablissement and patient is not None
                        and patient.date_deces is not None),
        basculee_assurance_maladie=(facture.statut == StatutFacture.ANNULEE
                                    or Avoir.objects.filter(facture_id=facture.pk).exists()),
        abandonnee=bool(suivi and suivi.abandonnee_le),
    )


def prochaine_action(facture: Facture, aujourd_hui: date | None = None,
                     params: ParametresRelances | None = None) -> regles.ResultatRelance:
    params = params or parametres()
    return regles.prochaine_action(faits_de(facture), params.vers_calendrier(),
                                   aujourd_hui or horloge.aujourdhui())


# --- Destinataires proposés -----------------------------------------------------------


@dataclass(frozen=True)
class DestinatairePropose:
    """Un contact du patient, ses rôles, coché ou non, et ses canaux pour l'étape.

    ``canaux_possibles`` : canaux de l'étape pour lesquels il a une coordonnée ;
    ``autres_canaux`` : canaux hors de l'étape qu'il peut recevoir, au choix de
    l'utilisatrice (repli). Les tâches (appel, décision) ne figurent pas ici.

    Facture d'établissement : ``contact`` vaut None, ``roles`` vaut (« etablissement »,) ;
    ``nom``, ``email`` et ``adresse_postale`` portent les coordonnées de facturation de
    l'entité (à défaut du lieu). ``identifiant`` vaut alors ``ETABLISSEMENT``.
    """

    contact: Contact | None
    roles: tuple[str, ...]
    coche: bool
    canaux_possibles: tuple[str, ...]
    autres_canaux: tuple[str, ...] = ()
    nom: str = ""
    email: str = ""
    adresse_postale: str = ""

    @property
    def joignable(self) -> bool:
        return bool(self.canaux_possibles)

    @property
    def identifiant(self) -> str:
        """Identifiant du contact, ou ``ETABLISSEMENT`` : valeur à rendre dans
        ``destinataires`` de ``preparer_relance``."""
        return str(self.contact.pk) if self.contact is not None else ETABLISSEMENT

    @property
    def libelle(self) -> str:
        return str(self.contact) if self.contact is not None else self.nom


@dataclass(frozen=True)
class RelanceDue:
    """Étape due d'une facture, prête à préparer (``preparer_relance`` ou, pour la mise
    en demeure, ``preparer_mise_en_demeure``)."""

    facture: Facture
    etape: EtapeCalendrier
    date_due: date
    montant: Decimal
    destinataires: tuple[DestinatairePropose, ...]
    tache_appel: bool
    relance_en_cours: Relance | None
    retard_jours: int

    @property
    def code(self) -> str:
        return self.etape.code.value

    @property
    def mise_en_demeure(self) -> bool:
        return self.etape.code is CodeEtape.MISE_EN_DEMEURE

    @property
    def destinataires_coches(self) -> list:
        """Contacts cochés ; pour une facture d'établissement, ``[ETABLISSEMENT]``."""
        return [d.contact if d.contact is not None else ETABLISSEMENT
                for d in self.destinataires if d.coche]

    @property
    def etablissement(self) -> bool:
        return self.facture.est_etablissement


@dataclass(frozen=True)
class DecisionDue:
    """Facture qui n'appelle pas d'envoi mais une décision ou une attente.

    ``motif`` : « suspendue_contestation », « suspendue_deces », « abandon_a_proposer »,
    « fin_procedure » ou « historique_incoherent ».
    """

    facture: Facture
    decision: Decision | None
    motif: str
    etape: EtapeCalendrier | None
    date_due: date | None
    montant: Decimal


@dataclass(frozen=True)
class Examen:
    dues: tuple[RelanceDue, ...]
    decisions: tuple[DecisionDue, ...]


def destinataire_par_defaut(facture: Facture) -> Contact | None:
    """Le destinataire de la facture ; sous mesure de protection, le représentant légal
    (brief §7 Règles de relance, règle 4). None pour une facture d'établissement : son
    destinataire n'est pas un contact (voir ``coordonnees_etablissement``)."""
    patient = facture.patient
    if facture.est_etablissement or patient is None:
        return None
    if patient.sous_protection:
        representant = patient.representant_legal()
        if representant is not None:
            return representant
    return facture.destinataire or patient.destinataire_facture()


@dataclass(frozen=True)
class CoordonneesEtablissement:
    """Destinataire d'une relance de facture d'établissement, sans contact.

    ``adresse_postale`` : texte complet (nom, voie, code postal et ville) lisible par
    ``AdressePostale.depuis_texte``, vide si l'adresse figée de la facture est absente ou
    incomplète."""

    nom: str
    email: str
    adresse_postale: str
    telephone: str


def coordonnees_etablissement(facture: Facture) -> CoordonneesEtablissement:
    """E-mail de facturation de l'entité (à défaut du lieu), adresse postale figée à
    l'émission, téléphone du lieu (brief §6.8)."""
    from apps.facturation.etablissements import destinataire_relance

    nom, email = destinataire_relance(facture)
    adresse = ""
    if facture.destinataire_adresse.strip():
        try:
            adresse = AdressePostale.depuis_texte(
                f"{nom}\n{facture.destinataire_adresse}").en_texte()
        except ValueError:
            adresse = ""
    telephone = facture.lieu.telephone if facture.lieu_id else ""
    return CoordonneesEtablissement(nom=nom, email=email or "", adresse_postale=adresse,
                                    telephone=telephone or "")


def _canaux_etablissement(coordonnees: CoordonneesEtablissement) -> set[str]:
    """Pas de SMS vers un établissement."""
    canaux = set()
    if coordonnees.email:
        canaux.add(CanalEnvoi.EMAIL.value)
    if coordonnees.adresse_postale:
        canaux.update({CanalEnvoi.COURRIER_SIMPLE.value, CanalEnvoi.RECOMMANDE_AR.value})
    return canaux


def _contacts_actifs(facture: Facture) -> dict[int, tuple[Contact, list[str]]]:
    if facture.patient_id is None or facture.est_etablissement:
        return {}
    liens = (ContactPatient.objects
             .filter(patient_id=facture.patient_id, archive_le__isnull=True,
                     contact__archive_le__isnull=True)
             .select_related("contact").order_by("pk"))
    contacts: dict[int, tuple[Contact, list[str]]] = {}
    for lien in liens:
        contact, roles = contacts.setdefault(lien.contact_id, (lien.contact, []))
        roles.append(lien.role)
    return contacts


def joignable_par(contact: Contact, params: ParametresRelances) -> set[str]:
    """Canaux d'envoi pour lesquels le contact a une coordonnée."""
    canaux = set()
    if contact.email:
        canaux.add(CanalEnvoi.EMAIL.value)
    if params.sms_actif and contact.telephone_portable:
        canaux.add(CanalEnvoi.SMS.value)
    if service_envois.adresse_postale_du_contact(contact) is not None:
        canaux.update({CanalEnvoi.COURRIER_SIMPLE.value, CanalEnvoi.RECOMMANDE_AR.value})
    return canaux


def _canaux_etape(etape: EtapeCalendrier) -> list[str]:
    return [CANAL_ENVOI[c].value for c in etape.canaux if c in CANAL_ENVOI]


def destinataires_proposes(facture: Facture, etape: EtapeCalendrier,
                           params: ParametresRelances | None = None
                           ) -> tuple[DestinatairePropose, ...]:
    """Destinataire par défaut coché, puis les autres contacts actifs du patient, non
    cochés (brief §6.7 « Destinataires »). Mise en demeure : payeur ou représentant
    légal seulement. Facture d'établissement : l'établissement seul, coché."""
    params = params or parametres()
    if facture.est_etablissement:
        coordonnees = coordonnees_etablissement(facture)
        joignables = _canaux_etablissement(coordonnees)
        possibles = tuple(c for c in _canaux_etape(etape) if c in joignables)
        autres = () if etape.code is CodeEtape.MISE_EN_DEMEURE else tuple(
            c for c in CANAUX_RELANCE if c in joignables and c not in possibles)
        return (DestinatairePropose(
            contact=None, roles=(ETABLISSEMENT,), coche=True, canaux_possibles=possibles,
            autres_canaux=autres, nom=coordonnees.nom, email=coordonnees.email,
            adresse_postale=coordonnees.adresse_postale,
        ),)
    defaut = destinataire_par_defaut(facture)
    contacts = _contacts_actifs(facture)
    ordre: list[tuple[Contact, list[str]]] = []
    if defaut is not None:
        ordre.append(contacts.pop(defaut.pk, (defaut, [])))
    if facture.destinataire_id and facture.destinataire_id in contacts:
        ordre.append(contacts.pop(facture.destinataire_id))
    elif facture.destinataire_id and (defaut is None or defaut.pk != facture.destinataire_id):
        ordre.append((facture.destinataire, []))
    ordre.extend(contacts.values())

    med = etape.code is CodeEtape.MISE_EN_DEMEURE
    etape_canaux = _canaux_etape(etape)
    proposes = []
    for contact, roles in ordre:
        est_defaut = defaut is not None and contact.pk == defaut.pk
        if med and not (est_defaut or contact.pk == facture.destinataire_id
                        or set(roles) & set(ROLES_MISE_EN_DEMEURE)):
            continue
        joignables = joignable_par(contact, params)
        possibles = tuple(c for c in etape_canaux if c in joignables)
        autres = () if med else tuple(
            c for c in CANAUX_RELANCE if c in joignables and c not in possibles)
        proposes.append(DestinatairePropose(
            contact=contact, roles=tuple(roles), coche=est_defaut,
            canaux_possibles=possibles, autres_canaux=autres,
        ))
    return tuple(proposes)


def _factures_suivies():
    """Factures envoyées (patients et établissements), sans décision de fin de procédure.
    Les factures d'établissement suivent le même calendrier (brief §6.8)."""
    return (Facture.objects.filter(statut=StatutFacture.ENVOYEE, envoyee_le__isnull=False)
            .exclude(recouvrement__decision_finale__gt="")
            .select_related("patient", "destinataire", "lieu", "entite")
            .order_by("envoyee_le", "pk"))


def examiner(aujourd_hui: date | None = None) -> Examen:
    """Pour chaque facture envoyée non soldée : étape due ou décision à prendre.

    Lecture seule. Règle 1 de relance : ne se propose qu'après l'import du relevé de la
    semaine (``revue.etat_revue``).
    """
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    params = parametres()
    calendrier = params.vers_calendrier()
    dues, decisions = [], []
    for facture in _factures_suivies():
        try:
            resultat = regles.prochaine_action(faits_de(facture), calendrier, aujourd_hui)
        except regles.HistoriqueIncoherent:
            # Calendrier modifié depuis les premières relances : à examiner à la main.
            decisions.append(DecisionDue(facture, None, "historique_incoherent", None, None,
                                         soldes.solde_facture(facture)))
            continue
        decision, etape = resultat.decision, resultat.etape
        montant = resultat.montant_a_relancer
        if decision is Decision.ETAPE_DUE and etape.code is CodeEtape.FIN_AMIABLE:
            decisions.append(DecisionDue(facture, decision, "fin_procedure", etape,
                                         resultat.date_due, montant))
        elif decision is Decision.ETAPE_DUE:
            en_cours = Relance.objects.filter(facture_id=facture.pk, etape=etape.code.value,
                                              statut__in=STATUTS_EN_COURS).first()
            dues.append(RelanceDue(
                facture=facture, etape=etape, date_due=resultat.date_due, montant=montant,
                destinataires=destinataires_proposes(facture, etape, params),
                tache_appel=Canal.TACHE_APPEL in etape.canaux,
                relance_en_cours=en_cours,
                retard_jours=(aujourd_hui - resultat.date_due).days,
            ))
        elif decision in (Decision.PROPOSER_ABANDON, Decision.SUSPENDUE_CONTESTATION,
                          Decision.SUSPENDUE_DECES):
            motif = {
                Decision.PROPOSER_ABANDON: "abandon_a_proposer",
                Decision.SUSPENDUE_CONTESTATION: "suspendue_contestation",
                Decision.SUSPENDUE_DECES: "suspendue_deces",
            }[decision]
            decisions.append(DecisionDue(facture, decision, motif, etape, resultat.date_due,
                                         montant))
    return Examen(dues=tuple(dues), decisions=tuple(decisions))


def relances_dues(aujourd_hui: date | None = None) -> list[RelanceDue]:
    """Étapes dues aujourd'hui (relances 1 à 3, mise en demeure), destinataires proposés."""
    return list(examiner(aujourd_hui).dues)


def decisions_dues(aujourd_hui: date | None = None) -> list[DecisionDue]:
    """Factures suspendues, abandon à proposer, fin de procédure : rendues à part."""
    return list(examiner(aujourd_hui).decisions)


# --- Outils internes -------------------------------------------------------------------


def _suivi(facture: Facture) -> SuiviRecouvrement:
    suivi, _ = SuiviRecouvrement.objects.get_or_create(facture_id=facture.pk)
    return suivi


def _exiger_due(resultat: regles.ResultatRelance, code: CodeEtape) -> None:
    if resultat.decision is Decision.ETAPE_DUE and resultat.etape.code is code:
        return
    if (resultat.decision is Decision.PROPOSER_ABANDON
            and code is CodeEtape.MISE_EN_DEMEURE):
        raise EtapeNonDue("Solde sous le seuil de mise en demeure : l'abandon de créance "
                          "est proposé à la place (brief §7, règle 5).")
    attendue = resultat.etape.code.value if resultat.etape else "aucune"
    raise EtapeNonDue(f"L'étape « {code.value} » n'est pas due (décision : "
                      f"{resultat.decision.value}, étape attendue : {attendue}).")


def _exiger_utilisateur(utilisateur) -> None:
    if utilisateur is None:
        raise ValueError("Une validation se fait par un utilisateur identifié.")


def _generateur(generer_pdf: GenerateurPDF | None) -> GenerateurPDF:
    if generer_pdf is not None:
        return generer_pdf
    from apps.documents.pdf import html_vers_pdf

    return html_vers_pdf


def _produire_pdf(html: str, generer_pdf: GenerateurPDF, *, nom: str, facture: Facture) -> Document:
    """PDF rangé dans le dossier du patient ; facture d'établissement : dans celui du lieu."""
    if facture.est_etablissement:
        rangement = {"patient": None, "lieu": facture.lieu}
    else:
        rangement = {"patient": facture.patient}
    with tempfile.TemporaryDirectory(prefix="ortho-relance-") as dossier:
        chemin = Path(dossier) / "courrier.pdf"
        generer_pdf(html, chemin)
        if not chemin.is_file():
            raise PDFInvalide("Le générateur n'a produit aucun fichier.")
        with open(chemin, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise PDFInvalide("Le fichier produit n'est pas un PDF.")
        return stockage.ranger(chemin, type=TypeDocument.COURRIER, nom=nom, **rangement)


def _retirer_fichiers(documents: list[Document]) -> None:
    """Après l'échec d'une transaction : les fichiers déposés n'ont plus de Document."""
    for document in documents:
        try:
            document.chemin_absolu.unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.warning("relances fichier_orphelin document=%s", document.pk)


def _annuler_envoi(envoi: Envoi, utilisateur, motif: str) -> None:
    """Annule un envoi pas encore parti : par l'utilisatrice, ou automatiquement (signal
    sans utilisateur : paiement, avoir, décès) par ``envois.annuler_automatiquement``."""
    try:
        if utilisateur is not None:
            service_envois.annuler(envoi, utilisateur)
        else:
            service_envois.annuler_automatiquement(envoi, motif.split(":")[0] or "relance")
    except service_envois.TransitionInterdite:
        pass  # parti ou en échec entre-temps : rien à annuler


def _annuler(relance: Relance, utilisateur, motif: str) -> Relance:
    if not relance.en_cours:
        return relance
    for envoi in relance.envois.filter(statut__in=_ENVOIS_NON_PARTIS):
        _annuler_envoi(envoi, utilisateur, motif)
    relance.statut = StatutRelance.ANNULEE
    relance.annulee_le = horloge.maintenant()
    relance.motif_annulation = motif[:40]
    relance.save(update_fields=["statut", "annulee_le", "motif_annulation", "modifie_le"])
    if relance.tache_appel_id:
        tache = Tache.objects.get(pk=relance.tache_appel_id)
        if tache.ouverte:
            taches.changer_statut(tache, Tache.Statut.ANNULEE, utilisateur=utilisateur)
    tracer("relance_annulee", relance, utilisateur=utilisateur, etape=relance.etape,
           facture=relance.facture_id, motif=motif)
    return relance


def _annuler_en_cours(facture_id: int, utilisateur, motif: str) -> int:
    n = 0
    for relance in Relance.objects.filter(facture_id=facture_id, statut__in=STATUTS_EN_COURS):
        _annuler(relance, utilisateur, motif)
        n += 1
    return n


def _clore_taches(facture_id: int, utilisateur, *, statut=Tache.Statut.ANNULEE, cles=None) -> None:
    for fabrique in cles or _CLES_DE_SUIVI:
        taches.clore(fabrique(facture_id), statut=statut, utilisateur=utilisateur)


def annuler_relance(relance: Relance, utilisateur, motif: str = "manuel") -> Relance:
    """Annule une relance préparée et ses envois non partis ; l'étape redevient proposable."""
    _exiger_utilisateur(utilisateur)
    with transaction.atomic():
        relance = Relance.objects.select_for_update().get(pk=relance.pk)
        if relance.statut == StatutRelance.ENVOYEE:
            raise ErreurRelance("Une relance envoyée ne s'annule plus.")
        return _annuler(relance, utilisateur, motif)


def apercu(relance: Relance) -> dict:
    """Tout ce qui partira, envoi par envoi, et ce qui n'a pas pu être préparé."""
    relance = Relance.objects.get(pk=relance.pk)
    return {
        "id": relance.pk,
        "etape": relance.etape,
        "etape_libelle": LIBELLES_ETAPES[relance.code],
        "statut": relance.statut,
        "montant": relance.montant,
        "montant_texte": euros(relance.montant),
        "envois": [service_envois.apercu(e) for e in relance.envois.order_by("pk")],
        "signalements": list(relance.signalements),
        "tache_appel": relance.tache_appel_id,
        "mise_en_demeure": relance.est_mise_en_demeure,
        "date_limite": relance.date_limite,
        "etablissement": relance.destinataire_nom,
    }


# --- Préparation d'une relance 1 à 3 ------------------------------------------------------


def _valider_destinataires(facture: Facture, destinataires: Iterable, *,
                           roles_permis: tuple[str, ...] | None = None) -> list[Contact]:
    contacts = []
    for d in destinataires:
        if isinstance(d, Contact):
            contact = d
        else:
            try:
                contact = Contact.objects.get(pk=int(d))
            except (TypeError, ValueError, Contact.DoesNotExist):
                raise DestinataireInvalide(f"Destinataire inconnu : {d!r}.") from None
        if contact.pk not in {c.pk for c in contacts}:
            contacts.append(contact)
    if not contacts:
        raise DestinataireInvalide("Choisissez au moins un destinataire.")
    actifs = _contacts_actifs(facture)
    defaut = destinataire_par_defaut(facture)
    permis_d_office = {c.pk for c in (defaut, facture.destinataire) if c is not None}
    for contact in contacts:
        if contact.pk in permis_d_office:
            continue
        roles = actifs.get(contact.pk, (None, []))[1]
        if not roles or (roles_permis is not None and not set(roles) & set(roles_permis)):
            raise DestinataireInvalide(
                f"Le contact n°{contact.pk} n'est pas un destinataire possible de cette facture."
            )
    return contacts


@dataclass(frozen=True)
class _Cible:
    """Destinataire d'une relance : un contact du patient, ou l'établissement facturé
    (``contact`` None, coordonnées de facturation)."""

    cle: str
    contact: Contact | None
    nom: str
    email: str
    adresse_postale: str
    canaux: frozenset[str]

    def adresse(self, canal: str) -> str:
        """Adresse à passer à ``envois.preparer`` : vide pour un contact (elle est lue sur
        sa fiche), explicite pour l'établissement."""
        if self.contact is not None:
            return ""
        if canal == CanalEnvoi.EMAIL:
            return self.email
        if canal in (CanalEnvoi.COURRIER_SIMPLE, CanalEnvoi.RECOMMANDE_AR):
            return self.adresse_postale
        return ""

    def bloc_lettre(self):
        """Destinataire tel qu'imprimé sur une lettre."""
        if self.contact is not None:
            return self.contact
        lignes = self.adresse_postale.splitlines()
        return {"nom": self.nom, "adresse": lignes[1:]}


def _cible_contact(contact: Contact, params: ParametresRelances) -> _Cible:
    adresse = service_envois.adresse_postale_du_contact(contact)
    return _Cible(cle=str(contact.pk), contact=contact, nom=str(contact),
                  email=contact.email, adresse_postale=adresse.en_texte() if adresse else "",
                  canaux=frozenset(joignable_par(contact, params)))


def _cible_etablissement(facture: Facture) -> _Cible:
    coordonnees = coordonnees_etablissement(facture)
    return _Cible(cle=ETABLISSEMENT, contact=None, nom=coordonnees.nom,
                  email=coordonnees.email, adresse_postale=coordonnees.adresse_postale,
                  canaux=frozenset(_canaux_etablissement(coordonnees)))


def _cibles(facture: Facture, destinataires, params: ParametresRelances, *,
            roles_permis: tuple[str, ...] | None = None) -> list[_Cible]:
    """Facture d'établissement : l'établissement seul (``destinataires`` vide ou
    ``[ETABLISSEMENT]``) ; facture d'un patient : les contacts choisis, contrôlés."""
    if facture.est_etablissement:
        valeurs = [d for d in (destinataires or ()) if d is not None]
        if any(v != ETABLISSEMENT for v in valeurs):
            raise DestinataireInvalide(
                "Une facture d'établissement se relance auprès de l'établissement seul.")
        return [_cible_etablissement(facture)]
    contacts = _valider_destinataires(facture, destinataires or (), roles_permis=roles_permis)
    return [_cible_contact(c, params) for c in contacts]


def _cle_canaux(cle) -> str:
    if isinstance(cle, Contact):
        return str(cle.pk)
    return ETABLISSEMENT if cle == ETABLISSEMENT else str(int(cle))


def _plan_canaux(cibles: list[_Cible], etape: EtapeCalendrier, canaux,
                 params: ParametresRelances) -> tuple[dict[str, list[str]], list[dict]]:
    """Canaux retenus par destinataire et signalements. ``canaux`` : None (canaux de
    l'étape), une liste pour tous, ou ``{contact, identifiant ou ETABLISSEMENT: [canaux]}``."""
    defaut = _canaux_etape(etape)
    explicites: dict[str, list[str]] = {}
    if isinstance(canaux, dict):
        for cle, valeur in canaux.items():
            explicites[_cle_canaux(cle)] = list(valeur)
    elif canaux is not None:
        commun = list(canaux)
        explicites = {c.cle: commun for c in cibles}
    plan: dict[str, list[str]] = {}
    signalements: list[dict] = []
    for cible in cibles:
        ident = cible.contact.pk if cible.contact is not None else ETABLISSEMENT
        explicite = cible.cle in explicites
        retenus = []
        for canal in explicites.get(cible.cle, defaut):
            canal = CanalEnvoi(canal).value
            if canal not in CANAUX_RELANCE:
                raise ValueError(f"Canal « {canal} » non permis pour une relance 1 à 3.")
            if canal == CanalEnvoi.SMS and (cible.contact is None or not params.sms_actif):
                # Jamais de SMS à un établissement ; option désactivée pour les autres.
                if explicite:
                    signalements.append({"contact": ident, "canal": canal,
                                         "motif": "sms_inactif" if cible.contact else
                                         "sms_etablissement"})
                continue
            if canal not in cible.canaux:
                # SMS sans portable : option du calendrier (« si portable connu »).
                if explicite or canal != CanalEnvoi.SMS:
                    signalements.append({"contact": ident, "canal": canal,
                                         "motif": "coordonnee_manquante"})
                continue
            if canal not in retenus:
                retenus.append(canal)
        if not retenus:
            signalements.append({"contact": ident, "canal": "", "motif": "aucun_canal"})
        plan[cible.cle] = retenus
    return plan, signalements


def _ouvrir_tache_appel(relance: Relance, facture: Facture, utilisateur,
                        signalements: list[dict]) -> Tache:
    """Tâche d'appel de la relance : le payeur (portable, sinon fixe) ; pour une facture
    d'établissement, le téléphone du lieu."""
    if facture.est_etablissement:
        telephone = facture.lieu.telephone if facture.lieu_id else ""
        qui, saisis = "l'établissement", {"lieu": facture.lieu_id}
        ident = ETABLISSEMENT
    else:
        payeur = destinataire_par_defaut(facture)
        telephone = (payeur.telephone_portable or payeur.telephone_fixe) if payeur else ""
        qui, saisis = "le payeur", {"contact": payeur.pk if payeur else None}
        ident = payeur.pk if payeur else None
    if not telephone:
        signalements.append({"contact": ident, "canal": "tache_appel",
                             "motif": "telephone_manquant"})
    # Aucun nom dans le libellé : la liste « à faire » s'affiche à l'accueil.
    tache = taches.ouvrir(
        Tache.Type.APPEL,
        f"Appeler {qui} de la facture {facture.numero} "
        f"({LIBELLES_ETAPES[relance.code].lower()}, solde {euros(relance.montant)})",
        cle=cle_appel(facture.pk), objet=facture, echeance=horloge.aujourdhui(),
        rouvrir=True, utilisateur=utilisateur,
    )
    tache.champs_saisis = {**(tache.champs_saisis or {}), **saisis, "telephone": telephone,
                           "relance": relance.pk, "motif": relance.etape}
    tache.save(update_fields=["champs_saisis"])
    return tache


def _memes_destinataires(relance: Relance, cibles: list[_Cible]) -> bool:
    return (set(relance.destinataires.values_list("pk", flat=True))
            == {c.contact.pk for c in cibles if c.contact is not None})


def _noter_etablissement(relance: Relance, cibles: list[_Cible]) -> None:
    """Copie, sur la relance, des coordonnées de l'établissement (destinataire sans contact)."""
    for cible in cibles:
        if cible.contact is None:
            relance.destinataire_nom = cible.nom[:300]
            relance.destinataire_email = cible.email
            relance.destinataire_adresse = cible.adresse_postale


def preparer_relance(facture: Facture, etape, destinataires: Iterable, *, canaux=None,
                     utilisateur=None, generer_pdf: GenerateurPDF | None = None) -> Relance:
    """Prépare une relance 1, 2 ou 3 « à confirmer » : rien ne part (brief §1).

    Un ``Envoi`` à confirmer par destinataire et par canal : e-mail (facture jointe), SMS
    (référence et montant), courrier simple (un seul PDF : lettre et rappel de la
    facture). Relance 3 : tâche d'appel au payeur. Un destinataire ou un canal sans
    coordonnée est noté dans ``relance.signalements`` ; si rien n'est possible, lève
    ``AucunEnvoiPossible`` et rien n'est créé. Rappelée avec les mêmes destinataires,
    rend la relance déjà préparée.

    Facture d'établissement (brief §6.8) : ``destinataires`` vide ou ``[ETABLISSEMENT]`` ;
    e-mail de facturation de l'entité (à défaut du lieu), sans contact ; jamais de SMS ;
    relance 3 : courrier à l'adresse figée de la facture si elle existe, sinon tâche
    d'appel au téléphone du lieu.
    """
    code = _code(etape)
    if code is CodeEtape.MISE_EN_DEMEURE:
        raise ErreurRelance("La mise en demeure se prépare par preparer_mise_en_demeure.")
    if code is CodeEtape.FIN_AMIABLE:
        raise ErreurRelance("La fin de procédure appelle une décision, pas un envoi.")
    generer_pdf = _generateur(generer_pdf)
    documents: list[Document] = []
    try:
        with transaction.atomic():
            facture = Facture.objects.select_for_update().select_related(
                "patient", "destinataire", "document", "lieu", "entite").get(pk=facture.pk)
            params = parametres()
            aujourd_hui = horloge.aujourdhui()
            resultat = regles.prochaine_action(faits_de(facture), params.vers_calendrier(),
                                               aujourd_hui)
            _exiger_due(resultat, code)
            cibles = _cibles(facture, destinataires, params)
            existante = Relance.objects.filter(facture_id=facture.pk, etape=code.value,
                                               statut__in=STATUTS_EN_COURS).first()
            if existante is not None:
                if _memes_destinataires(existante, cibles):
                    return existante
                raise RelanceDejaPreparee(existante)

            etape_cal = resultat.etape
            solde = resultat.montant_a_relancer
            plan, signalements = _plan_canaux(cibles, etape_cal, canaux, params)
            relance = Relance(facture=facture, etape=code.value,
                              statut=StatutRelance.A_CONFIRMER, date_due=resultat.date_due,
                              montant=solde, canaux=plan)
            _noter_etablissement(relance, cibles)
            relance.save()
            relance.destinataires.set([c.contact for c in cibles if c.contact is not None])
            message = messages.message_relance(facture, code, solde, params)
            envois = []
            for cible in cibles:
                for canal in plan[cible.cle]:
                    try:
                        if canal == CanalEnvoi.EMAIL:
                            if facture.document is None:
                                raise service_envois.ContenuInvalide("facture sans PDF")
                            envoi = service_envois.preparer(
                                canal=canal, destinataire=cible.contact,
                                adresse=cible.adresse(canal), objet=message.objet,
                                corps=message.corps, pieces=[facture.document],
                                objet_lie=relance)
                        elif canal == CanalEnvoi.SMS:
                            envoi = service_envois.preparer(
                                canal=canal, destinataire=cible.contact,
                                corps=messages.texte_sms(facture, solde, params),
                                objet_lie=relance)
                        else:
                            html = messages.html_courrier_relance(
                                facture, code, solde, cible.bloc_lettre(),
                                date_lettre=aujourd_hui, parametres=params)
                            document = _produire_pdf(
                                html, generer_pdf, facture=facture,
                                nom=f"{LIBELLES_ETAPES[code]} {facture.numero}.pdf")
                            documents.append(document)
                            envoi = service_envois.preparer(
                                canal=canal, destinataire=cible.contact,
                                adresse=cible.adresse(canal), objet=message.objet,
                                pieces=[document], objet_lie=relance)
                    except service_envois.ErreurEnvoi as erreur:
                        signalements.append({
                            "contact": cible.contact.pk if cible.contact else ETABLISSEMENT,
                            "canal": canal, "motif": type(erreur).__name__})
                        continue
                    envois.append(envoi)
            if envois:
                relance.envois.set(envois)
            tache = None
            courrier_parti = any(e.canal == CanalEnvoi.COURRIER_SIMPLE for e in envois)
            if Canal.TACHE_APPEL in etape_cal.canaux and not (
                    facture.est_etablissement and courrier_parti):
                # Établissement : l'appel ne remplace le courrier que faute d'adresse.
                tache = _ouvrir_tache_appel(relance, facture, utilisateur, signalements)
                relance.tache_appel = tache
            if not envois and tache is None:
                raise AucunEnvoiPossible(signalements)
            relance.signalements = signalements
            relance.save(update_fields=["signalements", "tache_appel", "modifie_le"])
            tracer("relance_preparee", relance, utilisateur=utilisateur, etape=code.value,
                   facture=facture.pk, montant=solde, envois=[e.pk for e in envois],
                   signalements=len(signalements), etablissement=facture.est_etablissement)
    except BaseException:
        _retirer_fichiers(documents)
        raise
    return relance


# --- Validation ---------------------------------------------------------------------------


@dataclass
class RapportLot:
    """Issue d'une validation par lot.

    ``envoyees`` : relances parties ; ``en_attente`` : validées, envois en attente du
    réseau (``synchroniser_envois``) ; ``ecartees`` : (identifiant, motif), rien n'est parti ;
    ``envois`` : rapport détaillé de ``apps.documents.envois``.
    """

    envoyees: list[int] = field(default_factory=list)
    en_attente: list[int] = field(default_factory=list)
    ecartees: list[tuple[int, str]] = field(default_factory=list)
    envois: service_envois.RapportLot = field(default_factory=service_envois.RapportLot)


def _motif_perime(relance: Relance, params: ParametresRelances, aujourd_hui: date) -> str:
    """Vide si la relance est toujours celle à envoyer, avec le même solde."""
    facture = relance.facture
    if facture.statut != StatutFacture.ENVOYEE:
        return "facture_" + facture.statut
    try:
        resultat = regles.prochaine_action(faits_de(facture), params.vers_calendrier(),
                                           aujourd_hui)
    except regles.HistoriqueIncoherent:
        return "historique_incoherent"
    if resultat.decision is not Decision.ETAPE_DUE or resultat.etape.code is not relance.code:
        return resultat.decision.value
    if Decimal(resultat.montant_a_relancer) != Decimal(relance.montant):
        return "solde_modifie"
    return ""


def _actualiser_statut(relance: Relance) -> bool:
    """Passe la relance à « envoyée » quand un de ses envois est parti. Rend vrai si oui.

    Mise en demeure : quand le recommandé est parti ; son identifiant devient le numéro
    de suivi.
    """
    if relance.statut != StatutRelance.A_CONFIRMER or relance.validee_le is None:
        return False
    partis = relance.envois.filter(statut=StatutEnvoi.ENVOYE)
    if relance.est_mise_en_demeure:
        partis = partis.filter(canal=CanalEnvoi.RECOMMANDE_AR)
    premier = partis.order_by("envoye_le", "pk").first()
    if premier is not None:
        relance.envoyee_le = premier.envoye_le
        if relance.est_mise_en_demeure:
            relance.numero_suivi = premier.identifiant_externe
    elif not relance.envois.exists() and relance.tache_appel_id:
        # DÉCISION PROVISOIRE : une relance 3 sans courrier possible (aucune adresse)
        # compte comme faite quand sa tâche d'appel est validée.
        relance.envoyee_le = relance.validee_le
    else:
        return False
    relance.statut = StatutRelance.ENVOYEE
    relance.save(update_fields=["statut", "envoyee_le", "numero_suivi", "modifie_le"])
    tracer("relance_envoyee", relance, etape=relance.etape, facture=relance.facture_id,
           montant=relance.montant, numero_suivi=relance.numero_suivi)
    return True


def _fusionner(rapport: service_envois.RapportLot, autre: service_envois.RapportLot) -> None:
    rapport.envoyes += autre.envoyes
    rapport.en_attente_reseau += autre.en_attente_reseau
    rapport.echecs += autre.echecs
    rapport.ecartes += autre.ecartes


def valider_lot(relances: Iterable[Relance], utilisateur) -> RapportLot:
    """Confirme et expédie les envois des relances choisies (brief §1 : les relances se
    valident par lot, destinataires choisis). Une mise en demeure dans le lot fait
    refuser le lot entier : elle passe par ``valider_mise_en_demeure``.

    Une relance devenue sans objet (payée, contestée, solde modifié…) est annulée et
    écartée : rien ne part pour elle.
    """
    _exiger_utilisateur(utilisateur)
    ids = list(dict.fromkeys(r.pk for r in relances))
    relances = [Relance.objects.select_related("facture").get(pk=pk) for pk in ids]
    if any(r.est_mise_en_demeure for r in relances):
        raise MiseEnDemeureHorsLot("La mise en demeure exige une validation explicite, hors lot.")
    rapport = RapportLot()
    params = parametres()
    aujourd_hui = horloge.aujourdhui()
    retenues = []
    for relance in relances:
        if relance.statut != StatutRelance.A_CONFIRMER:
            rapport.ecartees.append((relance.pk, relance.statut))
            continue
        motif = _motif_perime(relance, params, aujourd_hui)
        if motif:
            with transaction.atomic():
                _annuler(relance, utilisateur, f"perimee:{motif}")
            rapport.ecartees.append((relance.pk, motif))
            continue
        retenues.append(relance)

    envois = [e for r in retenues for e in r.envois.filter(statut__in=_ENVOIS_NON_PARTIS)
              .order_by("pk")]
    if envois:
        _fusionner(rapport.envois, service_envois.confirmer_et_expedier_lot(envois, utilisateur))
    instant = horloge.maintenant()
    for relance in retenues:
        with transaction.atomic():
            relance = Relance.objects.select_for_update().get(pk=relance.pk)
            if relance.validee_le is None:
                relance.validee_le, relance.validee_par = instant, utilisateur
                relance.save(update_fields=["validee_le", "validee_par", "modifie_le"])
                tracer("relance_validee", relance, utilisateur=utilisateur,
                       etape=relance.etape, facture=relance.facture_id)
            if _actualiser_statut(relance):
                rapport.envoyees.append(relance.pk)
            else:
                rapport.en_attente.append(relance.pk)
    return rapport


def synchroniser_envois() -> int:
    """Passe à « envoyée » les relances validées dont un envoi est parti depuis (retour du
    réseau). Ne réexpédie rien : c'est ``apps.documents.envois.expedier_en_attente``."""
    n = 0
    for relance in Relance.objects.filter(statut=StatutRelance.A_CONFIRMER,
                                          validee_le__isnull=False):
        with transaction.atomic():
            if _actualiser_statut(Relance.objects.select_for_update().get(pk=relance.pk)):
                n += 1
    return n


# --- Mise en demeure ------------------------------------------------------------------------


def preparer_mise_en_demeure(facture: Facture, destinataire: Contact | str | None = None,
                             utilisateur=None, *,
                             generer_pdf: GenerateurPDF | None = None) -> Relance:
    """Prépare la mise en demeure « à confirmer » (brief §6.7, §7 règle 6) : lettre PDF
    datée du jour, envoi en recommandé avec avis de réception (simulé en développement),
    copie par e-mail si l'adresse est connue et l'étape la prévoit. Destinataire : le
    payeur ou le représentant légal (par défaut, celui de la facture ; sous mesure de
    protection, le représentant légal). Facture d'établissement : l'établissement
    (``destinataire`` None ou ``ETABLISSEMENT``), à l'adresse figée de la facture."""
    generer_pdf = _generateur(generer_pdf)
    documents: list[Document] = []
    try:
        with transaction.atomic():
            facture = Facture.objects.select_for_update().select_related(
                "patient", "destinataire", "document", "lieu", "entite").get(pk=facture.pk)
            params = parametres()
            calendrier = params.vers_calendrier()
            aujourd_hui = horloge.aujourdhui()
            resultat = regles.prochaine_action(faits_de(facture), calendrier, aujourd_hui)
            _exiger_due(resultat, CodeEtape.MISE_EN_DEMEURE)
            if facture.est_etablissement:
                (cible,) = _cibles(facture, [destinataire], params)
            else:
                contact = destinataire or destinataire_par_defaut(facture)
                if contact is None:
                    raise DestinataireInvalide(
                        "Aucun payeur ni représentant légal pour cette facture.")
                (cible,) = _cibles(facture, [contact], params,
                                   roles_permis=ROLES_MISE_EN_DEMEURE)
            ident = cible.contact.pk if cible.contact is not None else ETABLISSEMENT
            existante = Relance.objects.filter(facture_id=facture.pk,
                                               etape=CodeEtape.MISE_EN_DEMEURE.value,
                                               statut__in=STATUTS_EN_COURS).first()
            if existante is not None:
                if _memes_destinataires(existante, [cible]) and existante.date_lettre == aujourd_hui:
                    return existante
                raise RelanceDejaPreparee(existante)
            if not cible.adresse_postale:
                raise AucunEnvoiPossible([{"contact": ident, "canal": "recommande_ar",
                                           "motif": "coordonnee_manquante"}])

            solde = resultat.montant_a_relancer
            date_limite = regles.date_limite_mise_en_demeure(aujourd_hui, calendrier)
            relance = Relance(
                facture=facture, etape=CodeEtape.MISE_EN_DEMEURE.value,
                statut=StatutRelance.A_CONFIRMER, date_due=resultat.date_due, montant=solde,
                date_lettre=aujourd_hui, date_limite=date_limite,
            )
            _noter_etablissement(relance, [cible])
            relance.save()
            if cible.contact is not None:
                relance.destinataires.set([cible.contact])
            html = messages.html_mise_en_demeure(facture, solde, cible.bloc_lettre(),
                                                 date_lettre=aujourd_hui,
                                                 date_limite=date_limite, parametres=params)
            document = _produire_pdf(html, generer_pdf, facture=facture,
                                     nom=f"Mise en demeure {facture.numero}.pdf")
            documents.append(document)
            objet = messages.message_copie_mise_en_demeure(
                facture, solde, date_lettre=aujourd_hui, date_limite=date_limite,
                parametres=params)
            envois = [service_envois.preparer(
                canal=CanalEnvoi.RECOMMANDE_AR, destinataire=cible.contact,
                adresse=cible.adresse(CanalEnvoi.RECOMMANDE_AR), objet=objet.objet,
                pieces=[document], objet_lie=relance)]
            canaux = [CanalEnvoi.RECOMMANDE_AR.value]
            signalements = []
            if Canal.EMAIL in resultat.etape.canaux:
                if cible.email:
                    pieces = [document] + ([facture.document] if facture.document else [])
                    envois.append(service_envois.preparer(
                        canal=CanalEnvoi.EMAIL, destinataire=cible.contact,
                        adresse=cible.adresse(CanalEnvoi.EMAIL), objet=objet.objet,
                        corps=objet.corps, pieces=pieces, objet_lie=relance))
                    canaux.append(CanalEnvoi.EMAIL.value)
                else:
                    signalements.append({"contact": ident, "canal": "email",
                                         "motif": "coordonnee_manquante"})
            relance.envois.set(envois)
            relance.document = document
            relance.canaux = {cible.cle: canaux}
            relance.signalements = signalements
            relance.save(update_fields=["document", "canaux", "signalements", "modifie_le"])
            tracer("mise_en_demeure_preparee", relance, utilisateur=utilisateur,
                   facture=facture.pk, montant=solde, date_limite=date_limite,
                   envois=[e.pk for e in envois], document=document.pk,
                   etablissement=facture.est_etablissement)
    except BaseException:
        _retirer_fichiers(documents)
        raise
    return relance


def valider_mise_en_demeure(relance: Relance, utilisateur, *, confirmation: bool) -> Relance:
    """Expédie la mise en demeure après validation explicite (``confirmation=True``),
    jamais dans un lot. La lettre doit être datée du jour : sinon ``LettrePerimee``
    (annulez-la et préparez-la de nouveau, le délai écrit serait faux)."""
    if confirmation is not True:
        raise ConfirmationRequise("La mise en demeure exige une validation explicite.")
    _exiger_utilisateur(utilisateur)
    relance = Relance.objects.select_related("facture").get(pk=relance.pk)
    if not relance.est_mise_en_demeure:
        raise ErreurRelance("Cette relance n'est pas une mise en demeure.")
    if relance.statut != StatutRelance.A_CONFIRMER:
        raise ErreurRelance(f"Mise en demeure {relance.get_statut_display().lower()}.")
    aujourd_hui = horloge.aujourdhui()
    if relance.validee_le is None:
        if relance.date_lettre != aujourd_hui:
            raise LettrePerimee("La lettre n'est pas datée du jour : préparez-la de nouveau.")
        motif = _motif_perime(relance, parametres(), aujourd_hui)
        if motif:
            with transaction.atomic():
                _annuler(relance, utilisateur, f"perimee:{motif}")
            raise EtapeNonDue(f"La mise en demeure n'est plus due ({motif}) : annulée.")
    envois = sorted(relance.envois.filter(statut__in=_ENVOIS_NON_PARTIS),
                    key=lambda e: (e.canal != CanalEnvoi.RECOMMANDE_AR, e.pk))
    if envois:
        service_envois.confirmer_et_expedier_lot(envois, utilisateur)
    with transaction.atomic():
        relance = Relance.objects.select_for_update().get(pk=relance.pk)
        if relance.validee_le is None:
            relance.validee_le, relance.validee_par = horloge.maintenant(), utilisateur
            relance.save(update_fields=["validee_le", "validee_par", "modifie_le"])
            tracer("mise_en_demeure_validee", relance, utilisateur=utilisateur,
                   facture=relance.facture_id, montant=relance.montant)
        _actualiser_statut(relance)
    return Relance.objects.get(pk=relance.pk)


def enregistrer_avis_reception(relance: Relance, contenu: bytes | Path, nom: str,
                               utilisateur=None) -> Relance:
    """Rattache l'avis de réception (scan ou PDF) à la mise en demeure et au dossier."""
    with transaction.atomic():
        relance = Relance.objects.select_for_update().select_related(
            "facture__patient", "facture__lieu").get(pk=relance.pk)
        if not relance.est_mise_en_demeure or relance.statut != StatutRelance.ENVOYEE:
            raise ErreurRelance("L'avis de réception se rattache à une mise en demeure envoyée.")
        if relance.avis_reception_id:
            raise ErreurRelance("Un avis de réception est déjà rattaché à cette mise en demeure.")
        facture = relance.facture
        if facture.est_etablissement:
            rangement = {"patient": None, "lieu": facture.lieu}
        else:
            rangement = {"patient": facture.patient}
        document = stockage.ranger(contenu, type=TypeDocument.PREUVE_ENVOI, nom=nom,
                                   **rangement)
        relance.avis_reception = document
        relance.save(update_fields=["avis_reception", "modifie_le"])
        tracer("avis_reception", relance, utilisateur=utilisateur, document=document.pk,
               facture=relance.facture_id)
    return relance


# --- Arrêts et suspensions --------------------------------------------------------------------


def arreter_apres_paiement(facture: Facture, utilisateur=None) -> int:
    """Paiement rapproché (règle 2) : relances en cours annulées, tâches de suivi closes."""
    n = _annuler_en_cours(facture.pk, utilisateur, "paiement")
    _clore_taches(facture.pk, utilisateur)
    if n:
        tracer("relances_arretees", facture, utilisateur=utilisateur, motif="paiement",
               relances=n)
    return n


def arreter_apres_avoir(avoir: Avoir) -> int:
    """Facture annulée par un avoir (bascule vers l'Assurance Maladie, correction) :
    relances en cours annulées, tâches closes."""
    utilisateur = avoir.emis_par if avoir.emis_par_id else None
    n = _annuler_en_cours(avoir.facture_id, utilisateur, "avoir")
    _clore_taches(avoir.facture_id, utilisateur, cles=(*_CLES_DE_SUIVI, cle_contestation))
    tracer("relances_arretees", avoir.facture, utilisateur=utilisateur, motif="avoir",
           relances=n, avoir=avoir.pk)
    return n


def contester(facture: Facture, motif: str, utilisateur) -> SuiviRecouvrement:
    """Contestation (règle 3) : relances suspendues, tâche à traiter."""
    _exiger_utilisateur(utilisateur)
    motif = (motif or "").strip()
    if not motif:
        raise ValueError("Une contestation porte un motif.")
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        suivi = _suivi(facture)
        if suivi.contestee:
            return suivi
        suivi.contestee_le = horloge.maintenant()
        suivi.motif_contestation = motif
        suivi.contestation_levee_le = None
        suivi.save(update_fields=["contestee_le", "motif_contestation",
                                  "contestation_levee_le", "modifie_le"])
        n = _annuler_en_cours(facture.pk, utilisateur, "contestation")
        taches.ouvrir(Tache.Type.RELANCE,
                      f"Facture {facture.numero} contestée : traiter la contestation",
                      cle=cle_contestation(facture.pk), objet=facture,
                      echeance=horloge.aujourdhui(), rouvrir=True, utilisateur=utilisateur)
        tracer("facture_contestee", facture, utilisateur=utilisateur, relances_annulees=n)
    return suivi


def lever_contestation(facture: Facture, utilisateur) -> SuiviRecouvrement:
    """Fin de la contestation : les relances reprennent selon le calendrier."""
    _exiger_utilisateur(utilisateur)
    with transaction.atomic():
        suivi = _suivi(facture)
        if not suivi.contestee:
            raise ErreurRelance("Cette facture n'est pas contestée.")
        suivi.contestation_levee_le = horloge.maintenant()
        suivi.save(update_fields=["contestation_levee_le", "modifie_le"])
        taches.clore(cle_contestation(facture.pk), utilisateur=utilisateur)
        tracer("contestation_levee", facture, utilisateur=utilisateur)
    return suivi


def suspendre_pour_deces(patient, utilisateur=None) -> list[Tache]:
    """Décès enregistré (règle 3) : relances en cours annulées, tâche de décision par
    facture envoyée non soldée. Idempotent."""
    ouvertes = []
    if patient.date_deces is None:
        return ouvertes
    # Facture d'établissement d'un résident : l'établissement paie, le décès n'arrête rien.
    for facture in (Facture.objects.filter(patient_id=patient.pk, statut=StatutFacture.ENVOYEE)
                    .exclude(type=TypeFacture.ETABLISSEMENT)):
        if soldes.solde_facture(facture) <= 0:
            continue
        n = _annuler_en_cours(facture.pk, utilisateur, "deces")
        tache = taches.ouvrir(
            Tache.Type.RELANCE,
            f"Décès enregistré : décider de la suite de la facture {facture.numero}",
            cle=cle_deces(facture.pk), objet=facture, echeance=horloge.aujourdhui(),
            utilisateur=utilisateur,
        )
        taches.clore(cle_appel(facture.pk), statut=Tache.Statut.ANNULEE, utilisateur=utilisateur)
        if n:
            tracer("relances_arretees", facture, utilisateur=utilisateur, motif="deces",
                   relances=n)
        ouvertes.append(tache)
    return ouvertes


# --- Décisions -----------------------------------------------------------------------------------


def ouvrir_taches_decision(aujourd_hui: date | None = None, utilisateur=None) -> list[Tache]:
    """Ouvre les tâches de décision des factures qui en appellent une (idempotent) :

    - solde sous le seuil à la date de la mise en demeure : abandon à proposer (règle 5) ;
    - fin de la procédure amiable : l'étape est notée faite et la décision demandée
      (abandon ou action en justice, brief §6.7) ;
    - décès : tâche de décision si elle manque.
    """
    resultat = []
    for decision in decisions_dues(aujourd_hui):
        facture = decision.facture
        if decision.motif == "abandon_a_proposer":
            resultat.append(taches.ouvrir(
                Tache.Type.MISE_EN_DEMEURE,
                f"Facture {facture.numero} : solde de {euros(decision.montant)} sous le seuil "
                "de mise en demeure, décider l'abandon de créance",
                cle=cle_abandon(facture.pk), objet=facture, echeance=decision.date_due,
                utilisateur=utilisateur))
        elif decision.motif == "fin_procedure":
            with transaction.atomic():
                relance, cree = Relance.objects.get_or_create(
                    facture=facture, etape=CodeEtape.FIN_AMIABLE.value,
                    statut=StatutRelance.ENVOYEE,
                    defaults={"date_due": decision.date_due, "montant": decision.montant,
                              "envoyee_le": horloge.maintenant()},
                )
                tache = taches.ouvrir(
                    Tache.Type.MISE_EN_DEMEURE,
                    f"Facture {facture.numero} : fin de la procédure amiable, décider "
                    "l'abandon de créance ou l'action en justice",
                    cle=cle_decision(facture.pk), objet=facture, echeance=decision.date_due,
                    utilisateur=utilisateur)
                if cree:
                    tracer("fin_procedure_amiable", relance, utilisateur=utilisateur,
                           facture=facture.pk, montant=decision.montant, tache=tache.pk)
            resultat.append(tache)
        elif decision.motif == "suspendue_deces":
            resultat.extend(suspendre_pour_deces(facture.patient, utilisateur))
    return resultat


def decider(facture: Facture, decision: str, motif: str, utilisateur) -> SuiviRecouvrement:
    """Décision de fin de procédure (brief §6.7) :

    - « abandon » : les créances de la facture passent « abandonnées » avec le motif (une
      créance ne se supprime pas) ; les relances s'arrêtent ;
    - « action_en_justice » : rien d'autre que la décision notée ; le dossier s'exporte par
      ``dossier.exporter_dossier`` (le recouvrement judiciaire est hors périmètre, §13).
    """
    _exiger_utilisateur(utilisateur)
    if decision not in (DecisionFinale.ABANDON, DecisionFinale.ACTION_EN_JUSTICE):
        raise DecisionInvalide("Décision attendue : « abandon » ou « action_en_justice ».")
    motif = (motif or "").strip()
    if decision == DecisionFinale.ABANDON and not motif:
        raise DecisionInvalide("Un abandon de créance porte un motif.")
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        suivi = _suivi(facture)
        if suivi.decision_finale:
            raise DecisionInvalide("La décision de fin de procédure est déjà prise.")
        if facture.statut != StatutFacture.ENVOYEE or soldes.solde_facture(facture) <= 0:
            raise DecisionInvalide("Seule une facture envoyée non soldée appelle une décision.")
        instant = horloge.maintenant()
        suivi.decision_finale = decision
        suivi.decidee_le = instant
        champs = ["decision_finale", "decidee_le", "modifie_le"]
        if decision == DecisionFinale.ABANDON:
            suivi.abandonnee_le = instant
            suivi.motif_abandon = motif
            champs += ["abandonnee_le", "motif_abandon"]
            for creance in Creance.objects.select_for_update().filter(
                    facture_id=facture.pk, statut=StatutCreance.OUVERTE,
                    debiteur__in=(Debiteur.PAYEUR, Debiteur.ETABLISSEMENT)):
                creance.statut = StatutCreance.ABANDONNEE
                creance.motif = f"Abandon de créance : {motif}"[:300]
                creance.close_le = instant
                creance.save(update_fields=["statut", "motif", "close_le", "modifie_le"])
                tracer("creance_abandonnee", creance, utilisateur=utilisateur,
                       facture=facture.pk, montant=creance.montant)
        suivi.save(update_fields=champs)
        _annuler_en_cours(facture.pk, utilisateur, "decision")
        _clore_taches(facture.pk, utilisateur, statut=Tache.Statut.FAITE,
                      cles=(cle_abandon, cle_decision, cle_deces))
        _clore_taches(facture.pk, utilisateur, cles=(cle_appel,))
        tracer("recouvrement_decide", facture, utilisateur=utilisateur, decision=decision)
    return suivi


# --- Prescription ----------------------------------------------------------------------------------


def alertes_prescription(aujourd_hui: date | None = None, utilisateur=None) -> list[Tache]:
    """Une tâche par facture non soldée qui approche de la prescription (règle 7).

    # DÉCISION PROVISOIRE : le délai court depuis la date d'émission de la facture ;
    # durée et préavis sont des paramètres (durée à confirmer pour des soins, §14).
    """
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    params = parametres()
    duree = int(params.duree_prescription_jours)
    preavis = int(params.preavis_prescription_jours)
    resultat = []
    for facture in Facture.objects.filter(statut__in=(StatutFacture.EMISE, StatutFacture.ENVOYEE),
                                          date_emission__isnull=False).order_by("pk"):
        if not regles.alerte_prescription(facture.date_emission, aujourd_hui,
                                          duree_prescription_jours=duree, preavis_jours=preavis):
            continue
        if soldes.solde_facture(facture) <= 0:
            continue
        prescrite_le = facture.date_emission + timedelta(days=duree)
        resultat.append(taches.ouvrir(
            Tache.Type.RELANCE,
            f"Facture {facture.numero} : la créance se prescrit le {date_fr(prescrite_le)}",
            cle=cle_prescription(facture.pk), objet=facture, echeance=prescrite_le,
            utilisateur=utilisateur))
    return resultat
