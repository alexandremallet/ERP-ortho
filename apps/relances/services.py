"""Relances et recouvrement des factures (brief §6.7, §7 « Calendrier de relance »,
« Règles de relance », « Référence de paiement »).

Cycle d'une relance :

    examiner() / relances_dues()   lecture seule : étapes dues, destinataires proposés
    preparer_relance()             → a_confirmer   envois préparés, rien ne part
    valider_lot()                  → envoyee       après confirmation, par lot
    preparer_mise_en_demeure()     → a_confirmer   lettre recommandée + copie e-mail
    valider_mise_en_demeure()      → envoyee       validation explicite, hors lot ; la
                                                   lettre est datée de ce jour (D46)
    annuler_relance(), arrêts      → annulee       paiement, contestation, décès,
                                                   facture annulée
    arreter_relances() / reprendre_relances()      décision de l'utilisatrice (D43)

Décisions D40 à D46 : dix jours au moins entre deux relances, rien un jour sans envoi
(dimanche), sous le montant minimal seulement des moyens gratuits, rappels périodiques
sans fin après la mise en demeure, jamais de courrier choisi d'office pour un payeur sans
e-mail, après un décès les relances vont au notaire chargé de la succession.

Décisions du 14/11/2026 :

- montant minimal des petites sommes : 20,00 € (paramètre) ; sous ce montant, le courrier
  payant part seulement si l'utilisateur coche exprès « Envoyer exceptionnellement par
  courrier (payant) » pour un destinataire sans e-mail ; jamais de mise en demeure ;
- relance due pour un destinataire sans e-mail ni portable : tâche « Trouver le téléphone
  ou l'e-mail de … » (``relance_sans_moyen_de_contact``, une par personne) ;
- après un décès, le premier message au notaire est une déclaration de créance à la
  succession, une par succession, qui regroupe toutes les factures dues :

      declarations_dues()            lecture seule
      preparer_declaration()         → a_confirmer   lettre PDF, par e-mail seul (D91)
      valider_declaration()          → envoyee       confirmation explicite, hors lot

- décisions du 15/11/2026 (D91) : sans réponse du notaire notée
  (``noter_reponse_du_notaire``, bouton « Le notaire a répondu ») au bout du délai réglé
  (7 jours par défaut), le courrier postal de la déclaration est proposé
  (``courriers_declaration_dus`` → ``preparer_courrier_declaration`` →
  ``valider_courrier_declaration``, après confirmation) ; puis les relances reprennent DE
  ZÉRO pour le notaire, selon son propre calendrier (``ParametresRelances
  .calendrier_notaire``), avec une nouvelle mise en demeure (``Relance.succession``) ;
- rien ne part vers une famille ou un établissement un jour sans envoi
  (``apps.documents.envois.restreindre_jours_d_envoi``).

Toute la logique du calendrier est dans ``regles.relances`` : ce module fournit les faits
(``faits_de``) et stocke les résultats. Règle 1 : les relances dues ne se proposent
qu'après l'import du relevé de la semaine — c'est ``revue.etat_revue`` qui en décide.

Journal d'audit : identifiants, codes et montants seulement ; jamais un nom ni un texte.
"""
from __future__ import annotations

import dataclasses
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
from django.urls import NoReverseMatch, reverse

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
from apps.referentiels import coordonnees as regles_coordonnees
from apps.referentiels import telephones as numeros_telephone
from apps.referentiels.models import Contact, ContactPatient, Patient, RoleContact
from apps.socle import horloge, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from connecteurs.base import AdressePostale
from regles import relances as regles
from regles.relances import Canal, CodeEtape, CodeRappel, Decision, EtapeCalendrier, code_etape

from . import messages
from .models import (
    NOMS_JOURS,
    STATUTS_EN_COURS,
    DeclarationCreance,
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
    CodeRappel.RAPPEL: "Rappel",
}
ETAPES_MESSAGE = (CodeEtape.RELANCE_1, CodeEtape.RELANCE_2, CodeEtape.RELANCE_3,
                  CodeRappel.RAPPEL)
# Ordre de tri des étapes faites le même jour (le rappel vient après le calendrier).
_ORDRE_ETAPES = [c.value for c in CodeEtape] + [CodeRappel.RAPPEL.value]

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
# Rôles qui peuvent recevoir une mise en demeure (brief §6.7, §7 règle 4) ; après un
# décès, le notaire chargé de la succession (D45).
ROLES_MISE_EN_DEMEURE = (RoleContact.PAYEUR, RoleContact.REPRESENTANT_LEGAL)
ROLES_SUCCESSION = (RoleContact.NOTAIRE,)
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
    """Héritée : depuis la décision D46, une lettre préparée un autre jour est refaite à
    la date de la validation ; cette erreur n'est plus levée."""


class JourSansEnvoi(ErreurRelance):
    """Aucune relance ne part ce jour-là (décision D41 : pas d'envoi le dimanche)."""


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


def cle_notaire(patient_id: int) -> str:
    """Tâche « Renseigner le notaire chargé de la succession » d'un patient décédé (D45)."""
    return f"relance:patient:{patient_id}:notaire"


_CLES_DE_SUIVI = (cle_appel, cle_abandon, cle_decision, cle_deces, cle_prescription)


# --- Faits ---------------------------------------------------------------------------


def _jour(instant) -> date:
    return timezone.localdate(instant)


def _code(etape):
    if isinstance(etape, EtapeCalendrier):
        return etape.code
    return code_etape(etape)


def parametres() -> ParametresRelances:
    return ParametresRelances.charger()


def _textes(params: ParametresRelances, code_message: str, contact: Contact | None, *,
            facture: Facture | None = None, patient: Patient | None = None):
    """Paramètres du message ``code_message`` personnalisés pour ce destinataire et
    l'établissement concerné (décision D100 : contact, sinon établissement, sinon défaut).
    # DÉCISION PROVISOIRE : l'établissement concerné est le lieu facturé (facture
    # d'établissement), sinon le lieu de vie du patient."""
    from apps.documents.personnalisation import personnaliser
    from apps.facturation.messages import lieu_de_facture

    if facture is not None:
        lieu = lieu_de_facture(facture)
    else:
        lieu = patient.lieu_de_vie if patient is not None else None
    return personnaliser(params, (code_message,), contact=contact, lieu=lieu)


def _mention(textes) -> str:
    from apps.documents.personnalisation import mention

    return mention(textes)


def _code_message(code, succession: bool = False) -> str:
    """Code du message déclaré (écran « Messages ») d'une étape de relance."""
    return "relances.notaire" if succession else f"relances.{code.value}"


def _patient_decede(facture: Facture) -> bool:
    """Facture d'établissement : l'établissement paie, le décès d'un résident n'arrête
    rien ; une facture mensuelle n'a d'ailleurs pas de patient unique (lot 6)."""
    patient = facture.patient
    return (not facture.est_etablissement and patient is not None
            and patient.date_deces is not None)


def _notaire(facture: Facture) -> Contact | None:
    """Notaire chargé de la succession, pour une facture d'un patient décédé (D45)."""
    return facture.patient.notaire() if _patient_decede(facture) else None


def faits_de(facture: Facture,
             calendrier: regles.CalendrierRelance | None = None) -> regles.FaitsFacture:
    """État de la facture vu par ``regles.relances.prochaine_action``.

    Une « fin de la procédure amiable » notée avant que l'étape ne quitte le calendrier
    (décision D43) n'est plus une étape du calendrier : elle est ignorée.
    """
    calendrier = calendrier or parametres().vers_calendrier()
    suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()

    def _faites(succession: bool, cal: regles.CalendrierRelance):
        codes_calendrier = {e.code for e in cal.etapes}
        return sorted(
            (r for r in Relance.objects.filter(facture_id=facture.pk,
                                               statut=StatutRelance.ENVOYEE,
                                               succession=succession)
             if not (r.code is CodeEtape.FIN_AMIABLE
                     and CodeEtape.FIN_AMIABLE not in codes_calendrier)),
            key=lambda r: (r.envoyee_le, _ORDRE_ETAPES.index(r.etape), r.pk),
        )

    faites = _faites(False, calendrier)
    # Décision D91 : les relances au notaire, reprises de zéro après la déclaration.
    faites_notaire = _faites(True, calendrier.succession or calendrier)
    decede = _patient_decede(facture)
    declaration = None
    if decede:
        premiere = (DeclarationCreance.objects
                    .filter(factures=facture.pk, statut=StatutRelance.ENVOYEE)
                    .order_by("envoyee_le").values_list("envoyee_le", flat=True).first())
        declaration = _jour(premiere) if premiere else None
    return regles.FaitsFacture(
        date_envoi=_jour(facture.envoyee_le) if facture.envoyee_le else None,
        montant=Decimal(facture.total),
        solde=soldes.solde_facture(facture),
        etapes_faites=tuple((r.code, _jour(r.envoyee_le)) for r in faites),
        contestee=bool(suivi and suivi.contestee),
        patient_decede=decede,
        basculee_assurance_maladie=(facture.statut == StatutFacture.ANNULEE
                                    or Avoir.objects.filter(facture_id=facture.pk).exists()),
        abandonnee=bool(suivi and suivi.abandonnee_le),
        destinataire_succession_connu=decede and facture.patient.notaire() is not None,
        declaration_succession_le=declaration,
        etapes_succession=tuple((r.code, _jour(r.envoyee_le)) for r in faites_notaire)
        if declaration else (),
    )


def prochaine_action(facture: Facture, aujourd_hui: date | None = None,
                     params: ParametresRelances | None = None) -> regles.ResultatRelance:
    params = params or parametres()
    calendrier = params.vers_calendrier()
    return regles.prochaine_action(faits_de(facture, calendrier), calendrier,
                                   aujourd_hui or horloge.aujourdhui())


def jour_d_envoi(aujourd_hui: date | None = None,
                 calendrier: regles.CalendrierRelance | None = None) -> tuple[bool, date]:
    """(aujourd'hui est-il un jour d'envoi ?, prochain jour d'envoi à partir d'aujourd'hui)."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    calendrier = calendrier or parametres().vers_calendrier()
    return (regles.est_jour_d_envoi(aujourd_hui, calendrier),
            regles.prochain_jour_d_envoi(aujourd_hui, calendrier))


def message_jour_sans_envoi(aujourd_hui: date, prochain: date) -> str:
    """« Pas d'envoi le dimanche : revenez lundi. »"""
    return (f"Pas d'envoi le {NOMS_JOURS[aujourd_hui.weekday()]} : revenez "
            f"{NOMS_JOURS[prochain.weekday()]}.")


def _exiger_jour_d_envoi(calendrier: regles.CalendrierRelance, aujourd_hui: date) -> None:
    if not regles.est_jour_d_envoi(aujourd_hui, calendrier):
        raise JourSansEnvoi(message_jour_sans_envoi(
            aujourd_hui, regles.prochain_jour_d_envoi(aujourd_hui, calendrier)))


def sous_le_seuil(montant: Decimal, calendrier: regles.CalendrierRelance) -> bool:
    """Petite somme (D42) : seulement des moyens gratuits."""
    return (calendrier.canaux_gratuits is not None
            and Decimal(montant) < calendrier.seuil_mise_en_demeure)


def etape_autorisee(resultat: regles.ResultatRelance) -> EtapeCalendrier | None:
    """L'étape du résultat, ses canaux réduits aux canaux autorisés (``resultat.canaux`` :
    gratuits seulement sous le seuil, D42)."""
    etape = resultat.etape
    if etape is None or not resultat.canaux or tuple(resultat.canaux) == etape.canaux:
        return etape
    return dataclasses.replace(etape, canaux=tuple(resultat.canaux))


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

    ``sans_email`` (D44) : l'étape passe par e-mail et ce destinataire n'en a pas ; l'écran
    ne propose pas d'envoyer, mais de saisir ses coordonnées (``url_fiche``) ou, s'il a une
    adresse (``courrier_possible``), d'envoyer exceptionnellement un courrier payant, à
    cocher exprès — même pour une petite somme (décision du 14/11/2026). Jamais de
    courrier d'office.
    """

    contact: Contact | None
    roles: tuple[str, ...]
    coche: bool
    canaux_possibles: tuple[str, ...]
    autres_canaux: tuple[str, ...] = ()
    nom: str = ""
    email: str = ""
    adresse_postale: str = ""
    sans_email: bool = False
    courrier_possible: bool = False
    url_fiche: str = ""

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
    vers_succession: bool = False
    petite_somme: bool = False

    @property
    def code(self) -> str:
        return self.etape.code.value

    @property
    def envoi_prevu(self) -> bool:
        """L'étape prévoit au moins un envoi (sinon : tâche d'appel seule)."""
        return any(c in CANAL_ENVOI for c in self.etape.canaux)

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

    ``motif`` : « suspendue_contestation », « suspendue_deces » (en attente du notaire),
    « fin_procedure » (si l'étape est active dans le calendrier) ou
    « historique_incoherent ». Plus jamais d'abandon proposé (D42, D43).
    """

    facture: Facture
    decision: Decision | None
    motif: str
    etape: EtapeCalendrier | None
    date_due: date | None
    montant: Decimal
    vers_succession: bool = False


@dataclass(frozen=True)
class DeclarationDue:
    """Déclaration de créance à la succession à préparer (décision du 14/11/2026) : une
    par patient décédé dont le notaire est connu, avec toutes ses factures dues.

    Décision D91 (15/11/2026) : elle part d'abord par e-mail seul ; le courrier n'est
    proposé qu'ensuite, sans réponse du notaire (``CourrierDeclarationDu``). Notaire sans
    e-mail : le courrier ne part que coché exprès (``courrier_expres_possible``)."""

    patient: Patient
    notaire: Contact
    factures: tuple[Facture, ...]
    soldes: tuple[Decimal, ...]
    total: Decimal
    petite_somme: bool
    en_cours: DeclarationCreance | None

    @property
    def email(self) -> str:
        return self.notaire.email or ""

    @property
    def courrier_possible(self) -> bool:
        return service_envois.adresse_postale_du_contact(self.notaire) is not None

    @property
    def courrier_expres_possible(self) -> bool:
        """Pas d'e-mail, mais une adresse : le courrier (payant) se coche exprès."""
        return not self.email and self.courrier_possible

    @property
    def joignable(self) -> bool:
        return bool(self.email) or self.courrier_possible

    @property
    def lignes(self) -> list[tuple[Facture, Decimal]]:
        return list(zip(self.factures, self.soldes))

    @property
    def url_fiche(self) -> str:
        return _url_ou_vide("referentiels:contact", self.notaire.pk)


@dataclass(frozen=True)
class CourrierDeclarationDu:
    """Décision D91 : déclaration envoyée par e-mail, sans réponse du notaire notée au
    bout du délai réglé ; son courrier postal (une page : la lettre et le tableau des
    factures encore dues, sans les factures) est à proposer. Il ne part qu'après
    validation. Petite somme : seulement si l'utilisateur le coche exprès."""

    declaration: DeclarationCreance
    date_due: date
    factures: tuple[Facture, ...]
    soldes: tuple[Decimal, ...]
    total: Decimal
    petite_somme: bool
    courrier_possible: bool
    en_cours: Envoi | None
    retard_jours: int

    @property
    def notaire(self) -> Contact:
        return self.declaration.notaire

    @property
    def patient(self) -> Patient:
        return self.declaration.patient

    @property
    def lignes(self) -> list[tuple[Facture, Decimal]]:
        return list(zip(self.factures, self.soldes))

    @property
    def url_fiche(self) -> str:
        return _url_ou_vide("referentiels:contact", self.declaration.notaire_id)


@dataclass(frozen=True)
class Examen:
    dues: tuple[RelanceDue, ...]
    decisions: tuple[DecisionDue, ...]
    declarations: tuple[DeclarationDue, ...] = ()
    courriers_declaration: tuple[CourrierDeclarationDu, ...] = ()


def destinataire_par_defaut(facture: Facture) -> Contact | None:
    """Le destinataire de la facture ; sous mesure de protection, le représentant légal
    (brief §7 Règles de relance, règle 4) ; patient décédé, le notaire chargé de la
    succession s'il est renseigné (D45). None pour une facture d'établissement : son
    destinataire n'est pas un contact (voir ``coordonnees_etablissement``)."""
    patient = facture.patient
    if facture.est_etablissement or patient is None:
        return None
    notaire = _notaire(facture)
    if notaire is not None:
        return notaire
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
    # Tous les numéros du lieu, principal d'abord (« Autres numéros », décision D124).
    telephones: tuple[str, ...] = ()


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
    numeros = tuple(numeros_telephone.textes(facture.lieu)) if facture.lieu_id else ()
    return CoordonneesEtablissement(nom=nom, email=email or "", adresse_postale=adresse,
                                    telephone=numeros[0] if numeros else "",
                                    telephones=numeros)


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


def _url_ou_vide(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _canaux_supplementaires(joignables, possibles, *, med: bool, petite_somme: bool,
                            sans_email: bool, params: ParametresRelances) -> tuple[str, ...]:
    """Canaux hors étape proposés NON cochés : jamais pour une mise en demeure ; sous le
    seuil, seulement les gratuits (D42) ; sans e-mail, le courrier n'apparaît que dans le
    choix exprès « Envoyer exceptionnellement par courrier » (D44)."""
    if med:
        return ()
    gratuits = {CANAL_ENVOI[c].value for c in params.vers_calendrier().canaux_gratuits or ()
                if c in CANAL_ENVOI}
    autres = []
    for canal in CANAUX_RELANCE:
        if canal not in joignables or canal in possibles:
            continue
        if petite_somme and canal not in gratuits:
            continue
        if sans_email and canal == CanalEnvoi.COURRIER_SIMPLE:
            continue
        autres.append(canal)
    return tuple(autres)


def destinataires_proposes(facture: Facture, etape: EtapeCalendrier,
                           params: ParametresRelances | None = None, *,
                           vers_succession: bool = False, petite_somme: bool = False
                           ) -> tuple[DestinatairePropose, ...]:
    """Destinataire par défaut coché, puis les autres contacts actifs du patient, non
    cochés (brief §6.7 « Destinataires »). Mise en demeure : payeur ou représentant
    légal seulement. Facture d'établissement : l'établissement seul, coché. Patient
    décédé avec notaire connu (``vers_succession``, D45) : le notaire seul, coché.

    ``etape`` porte les canaux autorisés (``etape_autorisee``) ; ``petite_somme`` : solde
    sous le seuil, seulement des moyens gratuits (D42)."""
    params = params or parametres()
    etape_canaux = _canaux_etape(etape)
    med = etape.code is CodeEtape.MISE_EN_DEMEURE
    email_attendu = CanalEnvoi.EMAIL.value in etape_canaux
    if facture.est_etablissement:
        coordonnees = coordonnees_etablissement(facture)
        joignables = _canaux_etablissement(coordonnees)
        possibles = tuple(c for c in etape_canaux if c in joignables)
        sans_email = email_attendu and not coordonnees.email
        return (DestinatairePropose(
            contact=None, roles=(ETABLISSEMENT,), coche=True, canaux_possibles=possibles,
            autres_canaux=_canaux_supplementaires(
                joignables, possibles, med=med, petite_somme=petite_somme,
                sans_email=sans_email, params=params),
            nom=coordonnees.nom, email=coordonnees.email,
            adresse_postale=coordonnees.adresse_postale, sans_email=sans_email,
            courrier_possible=bool(coordonnees.adresse_postale),
            url_fiche=_url_ou_vide("referentiels:lieu", facture.lieu_id),
        ),)
    defaut = destinataire_par_defaut(facture)
    contacts = _contacts_actifs(facture)
    ordre: list[tuple[Contact, list[str]]] = []
    if defaut is not None:
        ordre.append(contacts.pop(defaut.pk, (defaut, [])))
    if vers_succession:
        # Après un décès, les relances vont au notaire seul (D45).
        ordre.extend((c, r) for c, r in contacts.values() if set(r) & set(ROLES_SUCCESSION))
    else:
        if facture.destinataire_id and facture.destinataire_id in contacts:
            ordre.append(contacts.pop(facture.destinataire_id))
        elif facture.destinataire_id and (defaut is None
                                          or defaut.pk != facture.destinataire_id):
            ordre.append((facture.destinataire, []))
        ordre.extend(contacts.values())

    roles_med = ROLES_SUCCESSION if vers_succession else ROLES_MISE_EN_DEMEURE
    proposes = []
    for contact, roles in ordre:
        est_defaut = defaut is not None and contact.pk == defaut.pk
        if med and not (est_defaut or (not vers_succession
                                       and contact.pk == facture.destinataire_id)
                        or set(roles) & set(roles_med)):
            continue
        joignables = joignable_par(contact, params)
        possibles = tuple(c for c in etape_canaux if c in joignables)
        sans_email = email_attendu and not med and not contact.email
        proposes.append(DestinatairePropose(
            contact=contact, roles=tuple(roles), coche=est_defaut,
            canaux_possibles=possibles,
            autres_canaux=_canaux_supplementaires(
                joignables, possibles, med=med, petite_somme=petite_somme,
                sans_email=sans_email, params=params),
            sans_email=sans_email,
            courrier_possible=CanalEnvoi.COURRIER_SIMPLE.value in joignables,
            url_fiche=_url_ou_vide("referentiels:contact", contact.pk),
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
    successions: dict[int, list[tuple[Facture, Decimal]]] = {}
    for facture in _factures_suivies():
        try:
            resultat = regles.prochaine_action(faits_de(facture, calendrier), calendrier,
                                               aujourd_hui)
        except regles.HistoriqueIncoherent:
            # Calendrier modifié depuis les premières relances : à examiner à la main.
            decisions.append(DecisionDue(facture, None, "historique_incoherent", None, None,
                                         soldes.solde_facture(facture)))
            continue
        decision, etape = resultat.decision, etape_autorisee(resultat)
        montant = resultat.montant_a_relancer
        if decision is Decision.DECLARATION_DUE:
            successions.setdefault(facture.patient_id, []).append((facture, montant))
        elif decision is Decision.ETAPE_DUE and etape.code is CodeEtape.FIN_AMIABLE:
            decisions.append(DecisionDue(facture, decision, "fin_procedure", etape,
                                         resultat.date_due, montant,
                                         vers_succession=resultat.vers_succession))
        elif decision is Decision.ETAPE_DUE:
            en_cours = Relance.objects.filter(facture_id=facture.pk, etape=etape.code.value,
                                              statut__in=STATUTS_EN_COURS,
                                              succession=resultat.vers_succession).first()
            petite = sous_le_seuil(montant, calendrier)
            dues.append(RelanceDue(
                facture=facture, etape=etape, date_due=resultat.date_due, montant=montant,
                destinataires=destinataires_proposes(
                    facture, etape, params, vers_succession=resultat.vers_succession,
                    petite_somme=petite),
                tache_appel=Canal.TACHE_APPEL in etape.canaux,
                relance_en_cours=en_cours,
                retard_jours=(aujourd_hui - resultat.date_due).days,
                vers_succession=resultat.vers_succession,
                petite_somme=petite,
            ))
        elif decision in (Decision.SUSPENDUE_CONTESTATION, Decision.SUSPENDUE_DECES):
            # Plus jamais d'abandon proposé (D42, D43) : Decision.PROPOSER_ABANDON n'est
            # rendue que sans canaux gratuits, ce que les paramètres ne produisent pas.
            motif = {
                Decision.SUSPENDUE_CONTESTATION: "suspendue_contestation",
                Decision.SUSPENDUE_DECES: "suspendue_deces",
            }[decision]
            decisions.append(DecisionDue(facture, decision, motif, etape, resultat.date_due,
                                         montant))
    declarations = []
    for lignes in successions.values():
        patient = lignes[0][0].patient
        notaire = patient.notaire()
        total = sum((m for _, m in lignes), ZERO)
        declarations.append(DeclarationDue(
            patient=patient, notaire=notaire, factures=tuple(f for f, _ in lignes),
            soldes=tuple(m for _, m in lignes), total=total,
            petite_somme=sous_le_seuil(total, calendrier),
            en_cours=DeclarationCreance.objects.filter(
                patient_id=patient.pk, statut__in=STATUTS_EN_COURS).first(),
        ))
    return Examen(dues=tuple(dues), decisions=tuple(decisions),
                  declarations=tuple(declarations),
                  courriers_declaration=tuple(_courriers_declaration_dus(aujourd_hui, params,
                                                                         calendrier)))


def relances_dues(aujourd_hui: date | None = None) -> list[RelanceDue]:
    """Étapes dues aujourd'hui (relances 1 à 3, mise en demeure, rappels), destinataires
    proposés. Rien un jour sans envoi (D41)."""
    return list(examiner(aujourd_hui).dues)


def declarations_dues(aujourd_hui: date | None = None) -> list[DeclarationDue]:
    """Déclarations de créance à la succession à préparer (décision du 14/11/2026)."""
    return list(examiner(aujourd_hui).declarations)


def courriers_declaration_dus(aujourd_hui: date | None = None) -> list[CourrierDeclarationDu]:
    """Courriers postaux de déclarations restées sans réponse du notaire (D91)."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    params = parametres()
    return _courriers_declaration_dus(aujourd_hui, params, params.vers_calendrier())


def decisions_dues(aujourd_hui: date | None = None) -> list[DecisionDue]:
    """Factures suspendues (contestation, décès sans notaire), fin de procédure si l'étape
    est active : rendues à part."""
    return list(examiner(aujourd_hui).decisions)


# --- Outils internes -------------------------------------------------------------------


def _suivi(facture: Facture) -> SuiviRecouvrement:
    suivi, _ = SuiviRecouvrement.objects.get_or_create(facture_id=facture.pk)
    return suivi


def _exiger_due(resultat: regles.ResultatRelance, code) -> None:
    if resultat.decision is Decision.ETAPE_DUE and resultat.etape.code is code:
        return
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
    sans utilisateur : paiement, décès) par ``envois.annuler_automatiquement``."""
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
                           roles_permis: tuple[str, ...] | None = None,
                           vers_succession: bool = False) -> list[Contact]:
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
    if vers_succession:
        # Après un décès, seul le notaire chargé de la succession reçoit les relances.
        permis_d_office = {defaut.pk} if defaut is not None else set()
        roles_permis = ROLES_SUCCESSION
    else:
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
            roles_permis: tuple[str, ...] | None = None,
            vers_succession: bool = False) -> list[_Cible]:
    """Facture d'établissement : l'établissement seul (``destinataires`` vide ou
    ``[ETABLISSEMENT]``) ; facture d'un patient : les contacts choisis, contrôlés."""
    if facture.est_etablissement:
        valeurs = [d for d in (destinataires or ()) if d is not None]
        if any(v != ETABLISSEMENT for v in valeurs):
            raise DestinataireInvalide(
                "Une facture d'établissement se relance auprès de l'établissement seul.")
        return [_cible_etablissement(facture)]
    contacts = _valider_destinataires(facture, destinataires or (), roles_permis=roles_permis,
                                      vers_succession=vers_succession)
    return [_cible_contact(c, params) for c in contacts]


def _cle_canaux(cle) -> str:
    if isinstance(cle, Contact):
        return str(cle.pk)
    return ETABLISSEMENT if cle == ETABLISSEMENT else str(int(cle))


def _plan_canaux(cibles: list[_Cible], etape: EtapeCalendrier, canaux,
                 params: ParametresRelances, *, gratuits: set[str] | None = None
                 ) -> tuple[dict[str, list[str]], list[dict]]:
    """Canaux retenus par destinataire et signalements. ``canaux`` : None (canaux de
    l'étape, déjà réduits aux canaux autorisés), une liste pour tous, ou ``{contact,
    identifiant ou ETABLISSEMENT: [canaux]}``. ``gratuits`` : petite somme (D42), seuls
    ces canaux sont permis, sauf le courrier simple choisi exprès pour un destinataire
    sans e-mail (décision du 14/11/2026 : c'est la case « Envoyer exceptionnellement par
    courrier (payant) »). Un canal absent des coordonnées n'est jamais remplacé par un
    autre (D44 : jamais de courrier d'office)."""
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
            courrier_expres = (explicite and canal == CanalEnvoi.COURRIER_SIMPLE
                               and not cible.email)
            if gratuits is not None and canal not in gratuits and not courrier_expres:
                signalements.append({"contact": ident, "canal": canal,
                                     "motif": "payant_petite_somme"})
                continue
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
        if not retenus and (explicite or defaut):
            signalements.append({"contact": ident, "canal": "", "motif": "aucun_canal"})
        plan[cible.cle] = retenus
    return plan, signalements


def _ouvrir_tache_appel(relance: Relance, facture: Facture, utilisateur,
                        signalements: list[dict]) -> Tache:
    """Tâche d'appel de la relance : le payeur (portable, sinon fixe, puis ses autres
    numéros) ; pour une facture d'établissement, les numéros du lieu (principal d'abord,
    puis ses « Autres numéros », décision D124)."""
    if facture.est_etablissement:
        numeros = numeros_telephone.textes(facture.lieu) if facture.lieu_id else []
        qui, saisis = "l'établissement", {"lieu": facture.lieu_id}
        ident = ETABLISSEMENT
    else:
        payeur = destinataire_par_defaut(facture)
        numeros = numeros_telephone.textes(payeur) if payeur else []
        if payeur is not None:
            # Portable, sinon fixe, en tête (règle d'avant D124), puis les autres numéros.
            premier = payeur.telephone_portable or payeur.telephone_fixe
            if premier in numeros:
                numeros = [premier, *[n for n in numeros if n != premier]]
        qui = "le notaire" if _notaire(facture) is not None else "le payeur"
        saisis = {"contact": payeur.pk if payeur else None}
        ident = payeur.pk if payeur else None
    telephone = numeros[0] if numeros else ""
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
                           "telephones": list(numeros),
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
    """Prépare une relance 1, 2, 3 ou un rappel « à confirmer » : rien ne part (brief §1).

    Canaux par défaut : ceux que la règle autorise (``ResultatRelance.canaux``), réduits
    aux gratuits sous le seuil (D42). Un destinataire sans e-mail n'est jamais basculé
    d'office vers le courrier (D44) : le courrier se choisit exprès dans ``canaux``. Après
    un décès, la relance va au notaire avec le message de succession (D45).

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
            calendrier = params.vers_calendrier()
            aujourd_hui = horloge.aujourdhui()
            _exiger_jour_d_envoi(calendrier, aujourd_hui)
            resultat = regles.prochaine_action(faits_de(facture, calendrier), calendrier,
                                               aujourd_hui)
            _exiger_due(resultat, code)
            succession = resultat.vers_succession
            cibles = _cibles(facture, destinataires, params, vers_succession=succession)
            existante = Relance.objects.filter(facture_id=facture.pk, etape=code.value,
                                               statut__in=STATUTS_EN_COURS,
                                               succession=succession).first()
            if existante is not None:
                if _memes_destinataires(existante, cibles):
                    return existante
                raise RelanceDejaPreparee(existante)

            etape_cal = etape_autorisee(resultat)
            solde = resultat.montant_a_relancer
            gratuits = None
            if sous_le_seuil(solde, calendrier):
                gratuits = {CANAL_ENVOI[c].value for c in calendrier.canaux_gratuits
                            if c in CANAL_ENVOI}
            plan, signalements = _plan_canaux(cibles, etape_cal, canaux, params,
                                              gratuits=gratuits)
            relance = Relance(facture=facture, etape=code.value,
                              statut=StatutRelance.A_CONFIRMER, date_due=resultat.date_due,
                              montant=solde, canaux=plan, succession=succession)
            _noter_etablissement(relance, cibles)
            relance.save()
            relance.destinataires.set([c.contact for c in cibles if c.contact is not None])
            envois = []
            for cible in cibles:
                # D100 : chaque destinataire reçoit le texte de son propre niveau.
                textes = _textes(params, _code_message(code, succession), cible.contact,
                                 facture=facture)
                message = messages.message_relance(facture, code, solde, textes,
                                                   succession=succession)
                for canal in plan[cible.cle]:
                    try:
                        if canal == CanalEnvoi.EMAIL:
                            if facture.document is None:
                                raise service_envois.ContenuInvalide("facture sans PDF")
                            envoi = service_envois.preparer(
                                canal=canal, destinataire=cible.contact,
                                adresse=cible.adresse(canal), objet=message.objet,
                                corps=message.corps, pieces=[facture.document],
                                objet_lie=relance, texte_personnalise=_mention(textes))
                        elif canal == CanalEnvoi.SMS:
                            textes_sms = _textes(params, "relances.sms", cible.contact,
                                                 facture=facture)
                            envoi = service_envois.preparer(
                                canal=canal, destinataire=cible.contact,
                                corps=messages.texte_sms(facture, solde, textes_sms),
                                objet_lie=relance, texte_personnalise=_mention(textes_sms))
                        else:
                            html = messages.html_courrier_relance(
                                facture, code, solde, cible.bloc_lettre(),
                                date_lettre=aujourd_hui, parametres=textes,
                                succession=succession)
                            document = _produire_pdf(
                                html, generer_pdf, facture=facture,
                                nom=f"{LIBELLES_ETAPES[code]} {facture.numero}.pdf")
                            documents.append(document)
                            envoi = service_envois.preparer(
                                canal=canal, destinataire=cible.contact,
                                adresse=cible.adresse(canal), objet=message.objet,
                                pieces=[document], objet_lie=relance,
                                texte_personnalise=_mention(textes))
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
                   signalements=len(signalements), etablissement=facture.est_etablissement,
                   succession=succession, petite_somme=gratuits is not None)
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
    calendrier = params.vers_calendrier()
    try:
        resultat = regles.prochaine_action(faits_de(facture, calendrier), calendrier,
                                           aujourd_hui)
    except regles.HistoriqueIncoherent:
        return "historique_incoherent"
    if resultat.decision is not Decision.ETAPE_DUE or resultat.etape.code is not relance.code:
        return resultat.decision.value
    if resultat.vers_succession != relance.succession:
        return "cycle_change"  # décès ou déclaration survenus depuis la préparation (D91)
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
    écartée : rien ne part pour elle. Un jour sans envoi (D41), le lot est refusé :
    ``JourSansEnvoi``, rien ne part.
    """
    _exiger_utilisateur(utilisateur)
    ids = list(dict.fromkeys(r.pk for r in relances))
    relances = [Relance.objects.select_related("facture").get(pk=pk) for pk in ids]
    if any(r.est_mise_en_demeure for r in relances):
        raise MiseEnDemeureHorsLot("La mise en demeure exige une validation explicite, hors lot.")
    rapport = RapportLot()
    params = parametres()
    aujourd_hui = horloge.aujourdhui()
    _exiger_jour_d_envoi(params.vers_calendrier(), aujourd_hui)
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
    return n + synchroniser_declarations()


# --- Mise en demeure ------------------------------------------------------------------------


def _lettre_et_envois(facture: Facture, relance: Relance, cible: _Cible, *, solde: Decimal,
                      date_lettre: date, date_limite: date, avec_email: bool,
                      params: ParametresRelances, generer_pdf: GenerateurPDF,
                      documents: list[Document]) -> None:
    """Produit la lettre datée de ``date_lettre`` et prépare ses envois (recommandé, copie
    par e-mail si prévue et possible) ; les enregistre sur la relance. Rien ne part."""
    ident = cible.contact.pk if cible.contact is not None else ETABLISSEMENT
    notaire = _notaire(facture)
    # Après un décès, la mise en demeure va au notaire : « Maître » (D45, 14/11/2026).
    succession = (notaire is not None and cible.contact is not None
                  and cible.contact.pk == notaire.pk)
    params = _textes(params, "relances.mise_en_demeure", cible.contact, facture=facture)
    html = messages.html_mise_en_demeure(facture, solde, cible.bloc_lettre(),
                                         date_lettre=date_lettre, date_limite=date_limite,
                                         parametres=params, succession=succession)
    document = _produire_pdf(html, generer_pdf, facture=facture,
                             nom=f"Mise en demeure {facture.numero}.pdf")
    documents.append(document)
    objet = messages.message_copie_mise_en_demeure(
        facture, solde, date_lettre=date_lettre, date_limite=date_limite, parametres=params,
        succession=succession)
    envois = [service_envois.preparer(
        canal=CanalEnvoi.RECOMMANDE_AR, destinataire=cible.contact,
        adresse=cible.adresse(CanalEnvoi.RECOMMANDE_AR), objet=objet.objet,
        pieces=[document], objet_lie=relance, texte_personnalise=_mention(params))]
    canaux = [CanalEnvoi.RECOMMANDE_AR.value]
    signalements = []
    if avec_email:
        if cible.email:
            pieces = [document] + ([facture.document] if facture.document else [])
            envois.append(service_envois.preparer(
                canal=CanalEnvoi.EMAIL, destinataire=cible.contact,
                adresse=cible.adresse(CanalEnvoi.EMAIL), objet=objet.objet,
                corps=objet.corps, pieces=pieces, objet_lie=relance,
                texte_personnalise=_mention(params)))
            canaux.append(CanalEnvoi.EMAIL.value)
        else:
            signalements.append({"contact": ident, "canal": "email",
                                 "motif": "coordonnee_manquante"})
    relance.envois.set(envois)
    relance.document = document
    relance.date_lettre = date_lettre
    relance.date_limite = date_limite
    relance.canaux = {cible.cle: canaux}
    relance.signalements = signalements
    relance.save(update_fields=["document", "date_lettre", "date_limite", "canaux",
                                "signalements", "modifie_le"])


def preparer_mise_en_demeure(facture: Facture, destinataire: Contact | str | None = None,
                             utilisateur=None, *,
                             generer_pdf: GenerateurPDF | None = None) -> Relance:
    """Prépare la mise en demeure « à confirmer » (brief §6.7, §7 règle 6) : lettre PDF
    datée du jour, pour relecture, envoi en recommandé avec avis de réception (simulé en
    développement), copie par e-mail si l'adresse est connue et l'étape la prévoit.
    Destinataire : le payeur ou le représentant légal (par défaut, celui de la facture ;
    sous mesure de protection, le représentant légal ; après un décès, le notaire chargé
    de la succession, D45). Facture d'établissement : l'établissement (``destinataire``
    None ou ``ETABLISSEMENT``), à l'adresse figée de la facture.

    Décision D46 : la lettre envoyée est datée du jour de la validation ; si elle est
    validée un autre jour, ``valider_mise_en_demeure`` la refait à cette date."""
    generer_pdf = _generateur(generer_pdf)
    documents: list[Document] = []
    try:
        with transaction.atomic():
            facture = Facture.objects.select_for_update().select_related(
                "patient", "destinataire", "document", "lieu", "entite").get(pk=facture.pk)
            params = parametres()
            calendrier = params.vers_calendrier()
            aujourd_hui = horloge.aujourdhui()
            _exiger_jour_d_envoi(calendrier, aujourd_hui)
            resultat = regles.prochaine_action(faits_de(facture, calendrier), calendrier,
                                               aujourd_hui)
            _exiger_due(resultat, CodeEtape.MISE_EN_DEMEURE)
            succession = resultat.vers_succession
            if facture.est_etablissement:
                (cible,) = _cibles(facture, [destinataire], params)
            else:
                contact = destinataire or destinataire_par_defaut(facture)
                if contact is None:
                    raise DestinataireInvalide(
                        "Aucun payeur ni représentant légal pour cette facture.")
                (cible,) = _cibles(facture, [contact], params,
                                   roles_permis=ROLES_MISE_EN_DEMEURE,
                                   vers_succession=succession)
            ident = cible.contact.pk if cible.contact is not None else ETABLISSEMENT
            existante = Relance.objects.filter(facture_id=facture.pk,
                                               etape=CodeEtape.MISE_EN_DEMEURE.value,
                                               statut__in=STATUTS_EN_COURS,
                                               succession=succession).first()
            if existante is not None:
                if _memes_destinataires(existante, [cible]):
                    return existante  # redatée, s'il le faut, à la validation (D46)
                raise RelanceDejaPreparee(existante)
            if not cible.adresse_postale:
                raise AucunEnvoiPossible([{"contact": ident, "canal": "recommande_ar",
                                           "motif": "coordonnee_manquante"}])

            solde = resultat.montant_a_relancer
            date_limite = regles.date_limite_mise_en_demeure(aujourd_hui, calendrier)
            relance = Relance(
                facture=facture, etape=CodeEtape.MISE_EN_DEMEURE.value,
                statut=StatutRelance.A_CONFIRMER, date_due=resultat.date_due, montant=solde,
                date_lettre=aujourd_hui, date_limite=date_limite, succession=succession,
            )
            _noter_etablissement(relance, [cible])
            relance.save()
            if cible.contact is not None:
                relance.destinataires.set([cible.contact])
            _lettre_et_envois(facture, relance, cible, solde=solde, date_lettre=aujourd_hui,
                              date_limite=date_limite,
                              avec_email=Canal.EMAIL in resultat.canaux, params=params,
                              generer_pdf=generer_pdf, documents=documents)
            tracer("mise_en_demeure_preparee", relance, utilisateur=utilisateur,
                   facture=facture.pk, montant=solde, date_limite=date_limite,
                   envois=list(relance.envois.values_list("pk", flat=True)),
                   document=relance.document_id, etablissement=facture.est_etablissement,
                   succession=succession)
    except BaseException:
        _retirer_fichiers(documents)
        raise
    return relance


def redater_mise_en_demeure(relance: Relance, utilisateur=None, *,
                            generer_pdf: GenerateurPDF | None = None) -> Relance:
    """Décision D46 : refait la lettre d'une mise en demeure pas encore validée à la date
    du jour, avec le délai compté depuis ce jour. Les envois préparés à l'ancienne date
    sont annulés et remplacés ; l'ancienne lettre reste archivée. Rien ne part. Sans effet
    si la lettre est déjà datée du jour."""
    aujourd_hui = horloge.aujourdhui()
    relance = Relance.objects.select_related("facture").get(pk=relance.pk)
    if (not relance.est_mise_en_demeure or relance.statut != StatutRelance.A_CONFIRMER
            or relance.validee_le is not None or relance.date_lettre == aujourd_hui):
        return relance
    generer_pdf = _generateur(generer_pdf)
    documents: list[Document] = []
    try:
        with transaction.atomic():
            relance = Relance.objects.select_for_update().get(pk=relance.pk)
            facture = Facture.objects.select_related(
                "patient", "destinataire", "document", "lieu", "entite").get(
                pk=relance.facture_id)
            params = parametres()
            calendrier = params.vers_calendrier()
            _exiger_jour_d_envoi(calendrier, aujourd_hui)
            contact = relance.destinataires.order_by("pk").first()
            cible = (_cible_contact(contact, params) if contact is not None
                     else _cible_etablissement(facture))
            if not cible.adresse_postale:
                ident = contact.pk if contact is not None else ETABLISSEMENT
                raise AucunEnvoiPossible([{"contact": ident, "canal": "recommande_ar",
                                           "motif": "coordonnee_manquante"}])
            ancienne = relance.date_lettre
            for envoi in relance.envois.filter(statut__in=_ENVOIS_NON_PARTIS):
                _annuler_envoi(envoi, utilisateur, "mise_en_demeure_redatee")
            date_limite = regles.date_limite_mise_en_demeure(aujourd_hui, calendrier)
            avec_email = any(c == CanalEnvoi.EMAIL.value
                             for canaux in (relance.canaux or {}).values() for c in canaux) \
                or any(s.get("canal") == "email" for s in relance.signalements or [])
            _lettre_et_envois(facture, relance, cible, solde=Decimal(relance.montant),
                              date_lettre=aujourd_hui, date_limite=date_limite,
                              avec_email=avec_email, params=params, generer_pdf=generer_pdf,
                              documents=documents)
            tracer("mise_en_demeure_redatee", relance, utilisateur=utilisateur,
                   facture=facture.pk, ancienne_date=ancienne, date_lettre=aujourd_hui,
                   date_limite=date_limite, document=relance.document_id)
    except BaseException:
        _retirer_fichiers(documents)
        raise
    return Relance.objects.get(pk=relance.pk)


def valider_mise_en_demeure(relance: Relance, utilisateur, *, confirmation: bool,
                            generer_pdf: GenerateurPDF | None = None) -> Relance:
    """Expédie la mise en demeure après validation explicite (``confirmation=True``),
    jamais dans un lot, jamais un jour sans envoi (D41). Décision D46 : la lettre est
    datée du jour où l'utilisatrice valide l'envoi ; préparée un autre jour, elle est
    refaite à la date du jour (``redater_mise_en_demeure``) et le délai court depuis ce
    jour."""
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
        params = parametres()
        _exiger_jour_d_envoi(params.vers_calendrier(), aujourd_hui)
        motif = _motif_perime(relance, params, aujourd_hui)
        if motif:
            with transaction.atomic():
                _annuler(relance, utilisateur, f"perimee:{motif}")
            raise EtapeNonDue(f"La mise en demeure n'est plus due ({motif}) : annulée.")
        if relance.date_lettre != aujourd_hui:
            relance = redater_mise_en_demeure(relance, utilisateur, generer_pdf=generer_pdf)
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
                   facture=relance.facture_id, montant=relance.montant,
                   date_lettre=relance.date_lettre)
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


def _apres_arret(facture: Facture, utilisateur, motif: str) -> None:
    """Facture payée, annulée ou relances arrêtées : la déclaration de créance en cours
    qui la porte est annulée (son total n'est plus juste ; elle se prépare de nouveau
    pour les autres factures), et la tâche « Trouver le téléphone ou l'e-mail » de son
    destinataire est revue (close si plus aucune relance ne l'attend)."""
    for declaration in DeclarationCreance.objects.filter(factures=facture.pk,
                                                          statut__in=STATUTS_EN_COURS):
        _annuler_declaration(declaration, utilisateur, motif)
    # D91 : courrier d'une déclaration envoyée, préparé mais devenu sans objet (plus
    # aucune facture à recouvrer) : annulé, rien ne part.
    for declaration in DeclarationCreance.objects.filter(factures=facture.pk,
                                                          statut=StatutRelance.ENVOYEE):
        envoi = courrier_en_cours(declaration)
        if envoi is not None and not _factures_encore_dues(declaration):
            _annuler_envoi(envoi, utilisateur, motif)
    reverifier_coordonnees(facture)


def reverifier_coordonnees(facture: Facture) -> None:
    """Revoit la tâche de coordonnées du destinataire de la facture (idempotent)."""
    if facture.est_etablissement or facture.patient_id is None:
        return
    for contact in {c.pk: c for c in (destinataire_par_defaut(facture), facture.destinataire)
                    if c is not None}.values():
        regles_coordonnees.verifier_contact(Contact.objects.get(pk=contact.pk))


def arreter_apres_paiement(facture: Facture, utilisateur=None) -> int:
    """Paiement rapproché (règle 2) : relances en cours annulées, tâches de suivi closes."""
    n = _annuler_en_cours(facture.pk, utilisateur, "paiement")
    _clore_taches(facture.pk, utilisateur)
    _apres_arret(facture, utilisateur, "paiement")
    if n:
        tracer("relances_arretees", facture, utilisateur=utilisateur, motif="paiement",
               relances=n)
    return n


def arreter_apres_avoir(avoir: Avoir) -> int:
    """HÉRITÉ (décision D30 : jamais d'avoir) : facture annulée par un avoir émis par une
    ancienne version ou par le jeu de démonstration : relances en cours annulées, tâches
    closes. Les annulations d'aujourd'hui passent par ``arreter_apres_annulation``."""
    utilisateur = avoir.emis_par if avoir.emis_par_id else None
    n = _annuler_en_cours(avoir.facture_id, utilisateur, "avoir")
    _clore_taches(avoir.facture_id, utilisateur, cles=(*_CLES_DE_SUIVI, cle_contestation))
    tracer("relances_arretees", avoir.facture, utilisateur=utilisateur, motif="avoir",
           relances=n, avoir=avoir.pk)
    return n


def arreter_apres_annulation(facture: Facture, utilisateur=None) -> int:
    """Facture annulée (décision D30 : correction, bascule vers l'Assurance Maladie) :
    relances en cours annulées et leurs envois non partis aussi, tâches de suivi closes.
    Appelée par le signal ``facturation.signals.facture_annulee``."""
    n = _annuler_en_cours(facture.pk, utilisateur, "facture_annulee")
    _clore_taches(facture.pk, utilisateur, cles=(*_CLES_DE_SUIVI, cle_contestation))
    _apres_arret(facture, utilisateur, "facture_annulee")
    tracer("relances_arretees", facture, utilisateur=utilisateur, motif="facture_annulee",
           relances=n)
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


def _factures_a_relancer_du_patient(patient):
    """Factures envoyées non soldées du patient (hors factures d'établissement : c'est
    l'établissement qui paie, le décès d'un résident n'arrête rien)."""
    for facture in (Facture.objects.filter(patient_id=patient.pk, statut=StatutFacture.ENVOYEE)
                    .exclude(type=TypeFacture.ETABLISSEMENT).order_by("pk")):
        if soldes.solde_facture(facture) > 0:
            yield facture


def suspendre_pour_deces(patient, utilisateur=None) -> list[Tache]:
    """Décès enregistré (règle 3, décision D45). Idempotent ; appelée à chaque
    enregistrement du patient décédé et de ses contacts.

    - Relances en cours qui ne sont pas adressées au seul notaire : annulées (rien ne
      part vers la famille), tâches d'appel closes.
    - Aucun notaire chargé de la succession renseigné : relances suspendues et tâche
      « Renseigner le notaire chargé de la succession » (une par patient, libellé sans nom,
      lien vers la fiche du patient).
    - Notaire renseigné : la tâche se clôt ; les relances reprennent, adressées au notaire.

    Rend la tâche « notaire » ouverte (liste vide si aucune)."""
    if patient.date_deces is None:
        return []
    notaire = patient.notaire()
    factures = list(_factures_a_relancer_du_patient(patient))
    for facture in factures:
        n = 0
        for relance in Relance.objects.filter(facture_id=facture.pk,
                                              statut__in=STATUTS_EN_COURS):
            vers_notaire = notaire is not None and set(
                relance.destinataires.values_list("pk", flat=True)) == {notaire.pk}
            if not vers_notaire:
                _annuler(relance, utilisateur, "deces")
                n += 1
        if n:
            taches.clore(cle_appel(facture.pk), statut=Tache.Statut.ANNULEE,
                         utilisateur=utilisateur)
            tracer("relances_arretees", facture, utilisateur=utilisateur, motif="deces",
                   relances=n)
    cle = cle_notaire(patient.pk)
    if notaire is not None or not factures:
        taches.clore(cle, utilisateur=utilisateur)
        return []
    n = len(factures)
    url = _url_ou_vide("referentiels:patient", patient.pk)
    tache = taches.ouvrir(
        Tache.Type.COORDONNEES_MANQUANTES,
        # Aucun nom : la liste « à faire » s'affiche à l'accueil.
        f"Renseigner le notaire chargé de la succession ({n} facture{'s' if n > 1 else ''} "
        f"impayée{'s' if n > 1 else ''} en attente)",
        cle=cle, objet=patient, echeance=horloge.aujourdhui(),
        url_cible=f"{url}#contacts" if url else "",
        utilisateur=utilisateur,
    )
    return [tache]


# --- Décisions -----------------------------------------------------------------------------------


def _clore_taches_notaire_resolues(utilisateur=None) -> None:
    """Tâches « notaire » dont le patient a maintenant un notaire : closes (les relances
    reprennent vers lui)."""
    from apps.referentiels.models import Patient

    for tache in Tache.objects.filter(cle__startswith="relance:patient:",
                                      cle__endswith=":notaire", statut=Tache.Statut.A_FAIRE):
        patient = Patient.objects.filter(pk=tache.objet_id).first()
        if patient is not None:
            suspendre_pour_deces(patient, utilisateur)


def ouvrir_taches_decision(aujourd_hui: date | None = None, utilisateur=None) -> list[Tache]:
    """Ouvre les tâches de décision des factures qui en appellent une (idempotent) :

    - décès sans notaire connu : tâche « Renseigner le notaire chargé de la succession »
      (D45) ; elle se clôt d'elle-même quand le notaire est renseigné ;
    - fin de la procédure amiable, seulement si l'utilisatrice a gardé cette étape dans
      son calendrier : l'étape est notée faite et la décision demandée.

    Plus jamais d'abandon proposé (D42, D43) : arrêter les relances est une décision de
    l'utilisatrice (``arreter_relances``)."""
    resultat = []
    _clore_taches_notaire_resolues(utilisateur)
    ouvrir_taches_coordonnees(aujourd_hui)
    patients_vus = set()
    for decision in decisions_dues(aujourd_hui):
        facture = decision.facture
        if decision.motif == "fin_procedure":
            with transaction.atomic():
                relance, cree = Relance.objects.get_or_create(
                    facture=facture, etape=CodeEtape.FIN_AMIABLE.value,
                    statut=StatutRelance.ENVOYEE, succession=decision.vers_succession,
                    defaults={"date_due": decision.date_due, "montant": decision.montant,
                              "envoyee_le": horloge.maintenant()},
                )
                tache = taches.ouvrir(
                    Tache.Type.MISE_EN_DEMEURE,
                    f"Facture {facture.numero} : fin de la procédure amiable, décider "
                    "d'arrêter les relances ou d'agir en justice",
                    cle=cle_decision(facture.pk), objet=facture, echeance=decision.date_due,
                    utilisateur=utilisateur)
                if cree:
                    tracer("fin_procedure_amiable", relance, utilisateur=utilisateur,
                           facture=facture.pk, montant=decision.montant, tache=tache.pk)
            resultat.append(tache)
        elif decision.motif == "suspendue_deces" and facture.patient_id not in patients_vus:
            patients_vus.add(facture.patient_id)
            resultat.extend(suspendre_pour_deces(facture.patient, utilisateur))
    return resultat


def decider(facture: Facture, decision: str, motif: str, utilisateur) -> SuiviRecouvrement:
    """Décision sur la suite du recouvrement (brief §6.7), prise par l'utilisatrice :

    - « abandon » : les relances s'arrêtent ; les créances de la facture passent
      « abandonnées » avec le motif (une créance ne se supprime pas). Réversible par
      ``reprendre_relances`` ;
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
            raise DecisionInvalide("Une décision est déjà prise pour cette facture : ses "
                                   "relances sont arrêtées.")
        if facture.statut != StatutFacture.ENVOYEE or soldes.solde_facture(facture) <= 0:
            raise DecisionInvalide("Seule une facture envoyée et pas encore payée se relance.")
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
        _apres_arret(facture, utilisateur, "decision")
        tracer("recouvrement_decide", facture, utilisateur=utilisateur, decision=decision)
    return suivi


MOTIF_ARRET_PAR_DEFAUT = "Relances arrêtées par l'utilisatrice"


def arreter_relances(facture: Facture, motif: str, utilisateur) -> SuiviRecouvrement:
    """« Arrêter les relances de cette facture » (décision D43 : c'est l'utilisatrice qui
    décide). C'est l'abandon de créance de ``decider`` : plus aucune relance, les sommes
    restant dues passent « abandonnées » avec le motif (facultatif). Réversible par
    ``reprendre_relances``."""
    motif = (motif or "").strip() or MOTIF_ARRET_PAR_DEFAUT
    return decider(facture, DecisionFinale.ABANDON, motif, utilisateur)


def reprendre_relances(facture: Facture, utilisateur) -> SuiviRecouvrement:
    """Revient sur « Arrêter les relances » : les sommes abandonnées redeviennent dues
    (« ouvertes »), la décision est effacée et les relances reprennent selon le calendrier
    (rappels compris). Seul un arrêt (abandon) se reprend ; une action en justice, non.
    Tout est tracé au journal."""
    _exiger_utilisateur(utilisateur)
    with transaction.atomic():
        facture = Facture.objects.select_for_update().get(pk=facture.pk)
        suivi = SuiviRecouvrement.objects.select_for_update().filter(
            facture_id=facture.pk).first()
        if suivi is None or suivi.decision_finale != DecisionFinale.ABANDON:
            raise DecisionInvalide("Les relances de cette facture ne sont pas arrêtées.")
        if facture.statut != StatutFacture.ENVOYEE:
            raise DecisionInvalide("Seule une facture envoyée et pas encore payée se relance.")
        rouvertes = 0
        for creance in Creance.objects.select_for_update().filter(
                facture_id=facture.pk, statut=StatutCreance.ABANDONNEE,
                debiteur__in=(Debiteur.PAYEUR, Debiteur.ETABLISSEMENT)):
            creance.statut = StatutCreance.OUVERTE
            creance.motif = ""
            creance.close_le = None
            creance.save(update_fields=["statut", "motif", "close_le", "modifie_le"])
            tracer("creance_rouverte", creance, utilisateur=utilisateur, facture=facture.pk,
                   montant=creance.montant)
            rouvertes += 1
        suivi.decision_finale = DecisionFinale.AUCUNE
        suivi.decidee_le = None
        suivi.abandonnee_le = None
        suivi.motif_abandon = ""
        suivi.save(update_fields=["decision_finale", "decidee_le", "abandonnee_le",
                                  "motif_abandon", "modifie_le"])
        tracer("relances_reprises", facture, utilisateur=utilisateur, creances=rouvertes)
    return suivi


# --- Prescription ----------------------------------------------------------------------------------


def alertes_prescription(aujourd_hui: date | None = None, utilisateur=None) -> list[Tache]:
    """Une tâche par facture non soldée qui approche de la prescription (règle 7).

    Décision D43 : plus d'alerte ni d'arrêt pour prescription. Cette fonction n'est plus
    appelée par l'application ; elle est gardée (rien ne se supprime).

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


# --- Destinataire sans e-mail ni portable (décision du 14/11/2026) ---------------------------


def _factures_du_contact(contact: Contact):
    """Factures suivies dont le contact peut être le destinataire des relances : payeur
    de la facture, représentant légal ou notaire du patient."""
    patients = ContactPatient.objects.filter(
        contact_id=contact.pk, archive_le__isnull=True,
        role__in=(RoleContact.REPRESENTANT_LEGAL, RoleContact.NOTAIRE),
    ).values_list("patient_id", flat=True)
    from django.db.models import Q

    return (_factures_suivies().exclude(type=TypeFacture.ETABLISSEMENT)
            .filter(Q(destinataire_id=contact.pk) | Q(patient_id__in=list(patients))))


def relance_sans_moyen_de_contact(contact: Contact, aujourd_hui: date | None = None) -> bool:
    """Vrai si une relance (ou une déclaration de créance) est due, ou déjà commencée,
    pour une facture dont ce contact est le destinataire, et qu'il n'a ni e-mail ni
    portable. Faux dès que la facture est payée, annulée, contestée ou ses relances
    arrêtées. Règle inscrite dans ``apps.referentiels.coordonnees`` : elle ouvre et ferme
    la tâche « Trouver le téléphone ou l'e-mail de … » (une seule par personne)."""
    # Un portable parmi les « Autres numéros » compte aussi (D124).
    if contact is None or contact.pk is None or contact.email or contact.a_un_portable:
        return False
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    calendrier = parametres().vers_calendrier()
    for facture in _factures_du_contact(contact):
        defaut = destinataire_par_defaut(facture)
        if defaut is None or defaut.pk != contact.pk:
            continue
        try:
            resultat = regles.prochaine_action(faits_de(facture, calendrier), calendrier,
                                               aujourd_hui)
        except regles.HistoriqueIncoherent:
            continue
        if resultat.decision in (Decision.ETAPE_DUE, Decision.DECLARATION_DUE):
            return True
        if resultat.decision is Decision.RIEN and (
                Relance.objects.filter(facture_id=facture.pk,
                                       statut=StatutRelance.ENVOYEE).exists()
                or DeclarationCreance.objects.filter(factures=facture.pk).exclude(
                    statut=StatutRelance.ANNULEE).exists()):
            return True  # relances commencées : la tâche reste ouverte entre deux étapes
    return False


def ouvrir_taches_coordonnees(aujourd_hui: date | None = None) -> int:
    """Revoit la tâche de coordonnées de chaque destinataire d'une relance ou d'une
    déclaration due (idempotent). Rend le nombre de contacts revus."""
    examen = examiner(aujourd_hui)
    contacts = {}
    for due in examen.dues:
        if due.etablissement:
            continue
        defaut = destinataire_par_defaut(due.facture)
        if defaut is not None:
            contacts[defaut.pk] = defaut
    for declaration in examen.declarations:
        contacts[declaration.notaire.pk] = declaration.notaire
    for contact in contacts.values():
        regles_coordonnees.verifier_contact(contact)
    return len(contacts)


# --- Déclaration de créance à la succession (décision du 14/11/2026) -------------------------


def _declaration_due(patient: Patient, aujourd_hui: date) -> DeclarationDue | None:
    return next((d for d in examiner(aujourd_hui).declarations if d.patient.pk == patient.pk),
                None)


def _pdf_declaration(html: str, generer_pdf: GenerateurPDF, patient: Patient, *,
                     nom: str) -> Document:
    """Lettre de déclaration (PDF) rangée dans le dossier du patient."""
    with tempfile.TemporaryDirectory(prefix="ortho-declaration-") as dossier:
        chemin = Path(dossier) / "declaration.pdf"
        generer_pdf(html, chemin)
        if not chemin.is_file() or chemin.read_bytes()[:5] != b"%PDF-":
            raise PDFInvalide("Le générateur n'a pas produit de PDF.")
        return stockage.ranger(chemin, type=TypeDocument.COURRIER, patient=patient, nom=nom)


def preparer_declaration(patient: Patient, *, courrier: bool | None = None, utilisateur=None,
                         generer_pdf: GenerateurPDF | None = None) -> DeclarationCreance:
    """Prépare « à confirmer » la déclaration de créance à la succession du patient
    décédé : rien ne part (brief §1). Une seule déclaration par succession, qui regroupe
    toutes les factures dues du patient.

    La lettre (PDF, datée du jour) part (décision D91 du 15/11/2026) :
    - par e-mail SEUL si le notaire en a un (lettre et factures jointes) ; le courrier
      ne vient qu'ensuite, sans réponse du notaire (``preparer_courrier_declaration``) ;
    - notaire sans e-mail : par courrier simple seulement si ``courrier`` est vrai (case
      « Envoyer exceptionnellement par courrier (payant) » cochée exprès, même pour une
      petite somme) et son adresse connue.
    Sans aucun moyen possible : ``AucunEnvoiPossible``, rien n'est créé (la tâche
    « Trouver le téléphone ou l'e-mail de Maître … » est ouverte par la règle des
    coordonnées). Rendue telle quelle si une déclaration est déjà en cours."""
    generer_pdf = _generateur(generer_pdf)
    documents: list[Document] = []
    try:
        with transaction.atomic():
            patient = Patient.objects.select_for_update().get(pk=patient.pk)
            params = parametres()
            calendrier = params.vers_calendrier()
            aujourd_hui = horloge.aujourdhui()
            _exiger_jour_d_envoi(calendrier, aujourd_hui)
            existante = DeclarationCreance.objects.filter(
                patient_id=patient.pk, statut__in=STATUTS_EN_COURS).first()
            if existante is not None:
                return existante
            due = _declaration_due(patient, aujourd_hui)
            if due is None:
                raise EtapeNonDue("Aucune déclaration de créance n'est due pour ce patient.")
            notaire = due.notaire
            adresse = service_envois.adresse_postale_du_contact(notaire)
            signalements = []
            canaux = []
            if notaire.email:
                # D91 : d'abord par e-mail seul.
                canaux.append(CanalEnvoi.EMAIL.value)
            else:
                signalements.append({"contact": notaire.pk, "canal": "email",
                                     "motif": "coordonnee_manquante"})
                if courrier and adresse is not None:
                    canaux.append(CanalEnvoi.COURRIER_SIMPLE.value)  # coché exprès
                elif courrier:
                    signalements.append({"contact": notaire.pk, "canal": "courrier_simple",
                                         "motif": "coordonnee_manquante"})
            if not canaux:
                raise AucunEnvoiPossible(signalements)

            declaration = DeclarationCreance.objects.create(
                patient=patient, notaire=notaire, montant=due.total,
                statut=StatutRelance.A_CONFIRMER, canaux=canaux, date_lettre=aujourd_hui)
            declaration.factures.set(due.factures)
            textes = _textes(params, "relances.declaration", notaire, patient=patient)
            message = messages.message_declaration(patient, due.lignes, parametres=textes,
                                                   date_lettre=aujourd_hui)
            html = messages.html_declaration(patient, due.lignes, notaire,
                                             date_lettre=aujourd_hui, parametres=textes)
            document = _pdf_declaration(html, generer_pdf, patient,
                                        nom=f"Declaration de creance {patient.pk}.pdf")
            documents.append(document)
            envois = []
            if CanalEnvoi.EMAIL.value in canaux:
                pieces = [document] + [f.document for f in due.factures if f.document_id]
                envois.append(service_envois.preparer(
                    canal=CanalEnvoi.EMAIL, destinataire=notaire, objet=message.objet,
                    corps=message.corps, pieces=pieces, objet_lie=declaration,
                    texte_personnalise=_mention(textes)))
            if CanalEnvoi.COURRIER_SIMPLE.value in canaux:
                envois.append(service_envois.preparer(
                    canal=CanalEnvoi.COURRIER_SIMPLE, destinataire=notaire,
                    objet=message.objet, pieces=[document], objet_lie=declaration,
                    texte_personnalise=_mention(textes)))
            declaration.envois.set(envois)
            declaration.document = document
            declaration.signalements = signalements
            declaration.save(update_fields=["document", "signalements", "modifie_le"])
            tracer("declaration_preparee", declaration, utilisateur=utilisateur,
                   patient=patient.pk, factures=[f.pk for f in due.factures],
                   montant=due.total, envois=[e.pk for e in envois],
                   petite_somme=due.petite_somme)
    except BaseException:
        _retirer_fichiers(documents)
        raise
    return declaration


def apercu_declaration(declaration: DeclarationCreance) -> dict:
    declaration = DeclarationCreance.objects.get(pk=declaration.pk)
    # Le courrier préparé ensuite, faute de réponse (D91), porte une autre lettre que la
    # déclaration : il a sa propre partie à l'écran.
    envois = [e for e in declaration.envois.order_by("pk")
              if e.canal != CanalEnvoi.COURRIER_SIMPLE
              or declaration.document_id in set(e.pieces.values_list("pk", flat=True))]
    return {
        "id": declaration.pk,
        "statut": declaration.statut,
        "montant_texte": euros(declaration.montant),
        "envois": [service_envois.apercu(e) for e in envois],
        "signalements": list(declaration.signalements),
        "document": declaration.document_id,
    }


def _annuler_declaration(declaration: DeclarationCreance, utilisateur,
                         motif: str) -> DeclarationCreance:
    if not declaration.en_cours:
        return declaration
    for envoi in declaration.envois.filter(statut__in=_ENVOIS_NON_PARTIS):
        _annuler_envoi(envoi, utilisateur, motif)
    declaration.statut = StatutRelance.ANNULEE
    declaration.annulee_le = horloge.maintenant()
    declaration.motif_annulation = motif[:40]
    declaration.save(update_fields=["statut", "annulee_le", "motif_annulation", "modifie_le"])
    tracer("declaration_annulee", declaration, utilisateur=utilisateur, motif=motif)
    return declaration


def annuler_declaration(declaration: DeclarationCreance, utilisateur,
                        motif: str = "manuel") -> DeclarationCreance:
    """Annule une déclaration préparée et ses envois non partis ; elle se prépare de
    nouveau. Une déclaration envoyée ne s'annule plus."""
    _exiger_utilisateur(utilisateur)
    with transaction.atomic():
        declaration = DeclarationCreance.objects.select_for_update().get(pk=declaration.pk)
        if declaration.statut == StatutRelance.ENVOYEE:
            raise ErreurRelance("Une déclaration envoyée ne s'annule plus.")
        return _annuler_declaration(declaration, utilisateur, motif)


def _actualiser_declaration(declaration: DeclarationCreance) -> bool:
    if declaration.statut != StatutRelance.A_CONFIRMER or declaration.validee_le is None:
        return False
    premier = (declaration.envois.filter(statut=StatutEnvoi.ENVOYE)
               .order_by("envoye_le", "pk").first())
    if premier is None:
        return False
    declaration.statut = StatutRelance.ENVOYEE
    declaration.envoyee_le = premier.envoye_le
    declaration.save(update_fields=["statut", "envoyee_le", "modifie_le"])
    tracer("declaration_envoyee", declaration, patient=declaration.patient_id,
           montant=declaration.montant)
    return True


def valider_declaration(declaration: DeclarationCreance, utilisateur, *, confirmation: bool,
                        generer_pdf: GenerateurPDF | None = None) -> DeclarationCreance:
    """Envoie la déclaration après confirmation explicite, hors lot, jamais un jour sans
    envoi. Devenue sans objet (factures payées, notaire changé…) : annulée, rien ne part
    (``EtapeNonDue``). Préparée un autre jour : refaite à la date du jour, puis envoyée."""
    if confirmation is not True:
        raise ConfirmationRequise("La déclaration de créance exige une confirmation.")
    _exiger_utilisateur(utilisateur)
    declaration = DeclarationCreance.objects.get(pk=declaration.pk)
    if declaration.statut != StatutRelance.A_CONFIRMER:
        raise ErreurRelance(f"Déclaration {declaration.get_statut_display().lower()}.")
    aujourd_hui = horloge.aujourdhui()
    if declaration.validee_le is None:
        _exiger_jour_d_envoi(parametres().vers_calendrier(), aujourd_hui)
        due = _declaration_due(declaration.patient, aujourd_hui)
        factures = set(declaration.factures.values_list("pk", flat=True))
        if (due is None or {f.pk for f in due.factures} != factures
                or due.notaire.pk != declaration.notaire_id
                or Decimal(due.total) != Decimal(declaration.montant)):
            with transaction.atomic():
                _annuler_declaration(declaration, utilisateur, "perimee")
            raise EtapeNonDue("La déclaration n'est plus à jour (paiement, facture ou notaire "
                              "changé) : elle est annulée, préparez-la de nouveau.")
        if declaration.date_lettre != aujourd_hui:
            courrier = CanalEnvoi.COURRIER_SIMPLE.value in (declaration.canaux or [])
            with transaction.atomic():
                _annuler_declaration(declaration, utilisateur, "redatee")
            declaration = preparer_declaration(declaration.patient, courrier=courrier,
                                               utilisateur=utilisateur,
                                               generer_pdf=generer_pdf)
    envois = list(declaration.envois.filter(statut__in=_ENVOIS_NON_PARTIS).order_by("pk"))
    if envois:
        service_envois.confirmer_et_expedier_lot(envois, utilisateur)
    with transaction.atomic():
        declaration = DeclarationCreance.objects.select_for_update().get(pk=declaration.pk)
        if declaration.validee_le is None:
            declaration.validee_le, declaration.validee_par = horloge.maintenant(), utilisateur
            declaration.save(update_fields=["validee_le", "validee_par", "modifie_le"])
            tracer("declaration_validee", declaration, utilisateur=utilisateur,
                   patient=declaration.patient_id, montant=declaration.montant)
        _actualiser_declaration(declaration)
    return DeclarationCreance.objects.get(pk=declaration.pk)


def synchroniser_declarations() -> int:
    """Passe à « envoyée » les déclarations validées dont un envoi est parti depuis, et
    note la date d'envoi de leur courrier postal (D91) quand il est parti."""
    n = 0
    for declaration in DeclarationCreance.objects.filter(statut=StatutRelance.A_CONFIRMER,
                                                         validee_le__isnull=False):
        with transaction.atomic():
            if _actualiser_declaration(
                    DeclarationCreance.objects.select_for_update().get(pk=declaration.pk)):
                n += 1
    for declaration in DeclarationCreance.objects.filter(statut=StatutRelance.ENVOYEE,
                                                         courrier_envoye_le__isnull=True):
        with transaction.atomic():
            _actualiser_courrier(
                DeclarationCreance.objects.select_for_update().get(pk=declaration.pk))
    return n


# --- Réponse du notaire et courrier de la déclaration (décision D91 du 15/11/2026) ------------
#
# « D'abord par e-mail uniquement. Si dans les 7 jours [on] ne voit pas [de réponse] sur
# les mails de retour, alors courrier. » La réponse se note par le bouton « Le notaire a
# répondu », ou plus tard par la relève automatique de la boîte mail (autre lot), qui
# appellera ``noter_reponse_du_notaire``. Le courrier n'est jamais envoyé d'office : il
# est proposé dans la revue (étape 4) et ne part qu'après aperçu et confirmation.


def noter_reponse_du_notaire(declaration: DeclarationCreance, date=None,
                             utilisateur=None) -> DeclarationCreance:
    """Note que le notaire a répondu à la déclaration de créance, le jour ``date``
    (aujourd'hui par défaut ; jamais dans le futur). Le courrier postal n'est alors plus
    proposé ; s'il était préparé et pas encore parti, il est annulé (rien ne part). La
    plus ancienne date notée est gardée. Les relances au notaire continuent : une
    réponse n'est pas un paiement."""
    aujourd_hui = horloge.aujourdhui()
    jour = date or aujourd_hui
    if jour > aujourd_hui:
        raise ValueError("La date de la réponse ne peut pas être dans le futur.")
    with transaction.atomic():
        declaration = DeclarationCreance.objects.select_for_update().get(pk=declaration.pk)
        if declaration.statut != StatutRelance.ENVOYEE:
            raise ErreurRelance("La déclaration n'est pas encore partie : il n'y a pas de "
                                "réponse à noter.")
        if declaration.reponse_recue_le is None or jour < declaration.reponse_recue_le:
            declaration.reponse_recue_le = jour
            declaration.save(update_fields=["reponse_recue_le", "modifie_le"])
            tracer("reponse_notaire", declaration, utilisateur=utilisateur,
                   patient=declaration.patient_id, date=jour)
        envoi = courrier_en_cours(declaration)
        if envoi is not None:
            _annuler_envoi(envoi, utilisateur, "reponse_notaire")
    return DeclarationCreance.objects.get(pk=declaration.pk)


def courrier_en_cours(declaration: DeclarationCreance) -> Envoi | None:
    """Courrier de la déclaration préparé, pas encore confirmé."""
    return (declaration.envois.filter(canal=CanalEnvoi.COURRIER_SIMPLE,
                                      statut=StatutEnvoi.A_CONFIRMER)
            .order_by("-pk").first())


def _courrier_parti_ou_valide(declaration: DeclarationCreance) -> bool:
    """Un courrier de la déclaration est parti, ou validé et en route (y compris celui
    d'une déclaration préparée avant la décision D91, envoyé avec l'e-mail)."""
    return declaration.courrier_envoye_le is not None or declaration.envois.filter(
        canal=CanalEnvoi.COURRIER_SIMPLE,
        statut__in=(StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU, StatutEnvoi.ENVOYE),
    ).exists()


def _factures_encore_dues(declaration: DeclarationCreance) -> list[tuple[Facture, Decimal]]:
    """Factures de la déclaration encore à recouvrer : envoyées, non réglées, ni
    contestées ni arrêtées par l'utilisateur, avec leur reste à payer."""
    lignes = []
    for facture in declaration.factures.select_related("patient", "document").order_by(
            "date_emission", "pk"):
        if facture.statut != StatutFacture.ENVOYEE:
            continue
        suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()
        if suivi is not None and (suivi.decision_finale or suivi.contestee):
            continue
        solde = soldes.solde_facture(facture)
        if solde > 0:
            lignes.append((facture, solde))
    return lignes


def date_courrier_declaration(declaration: DeclarationCreance,
                              params: ParametresRelances | None = None,
                              calendrier: regles.CalendrierRelance | None = None) -> date | None:
    """Jour où le courrier devient dû faute de réponse : envoi de la déclaration + délai
    réglé (7 jours par défaut), reporté au premier jour d'envoi. None si elle n'est pas
    partie."""
    if declaration.envoyee_le is None:
        return None
    params = params or parametres()
    calendrier = calendrier or params.vers_calendrier()
    jour = _jour(declaration.envoyee_le) + timedelta(
        days=int(params.delai_courrier_declaration_jours))
    return regles.prochain_jour_d_envoi(jour, calendrier)


def _courrier_declaration_du(declaration: DeclarationCreance, aujourd_hui: date,
                             params: ParametresRelances,
                             calendrier: regles.CalendrierRelance
                             ) -> CourrierDeclarationDu | None:
    if (declaration.statut != StatutRelance.ENVOYEE or declaration.reponse_recue_le is not None
            or _courrier_parti_ou_valide(declaration)):
        return None
    patient = declaration.patient
    if patient.date_deces is None:
        return None
    notaire = patient.notaire()
    if notaire is None or notaire.pk != declaration.notaire_id:
        return None  # notaire changé : c'est une autre succession à déclarer
    due = date_courrier_declaration(declaration, params, calendrier)
    if aujourd_hui < due or not regles.est_jour_d_envoi(aujourd_hui, calendrier):
        return None
    lignes = _factures_encore_dues(declaration)
    if not lignes:
        return None
    total = sum((s for _, s in lignes), ZERO)
    return CourrierDeclarationDu(
        declaration=declaration, date_due=due, factures=tuple(f for f, _ in lignes),
        soldes=tuple(s for _, s in lignes), total=total,
        petite_somme=sous_le_seuil(total, calendrier),
        courrier_possible=service_envois.adresse_postale_du_contact(declaration.notaire)
        is not None,
        en_cours=courrier_en_cours(declaration),
        retard_jours=(aujourd_hui - due).days,
    )


def _courriers_declaration_dus(aujourd_hui: date, params: ParametresRelances,
                               calendrier: regles.CalendrierRelance
                               ) -> list[CourrierDeclarationDu]:
    resultat = []
    for declaration in (DeclarationCreance.objects
                        .filter(statut=StatutRelance.ENVOYEE, reponse_recue_le__isnull=True,
                                courrier_envoye_le__isnull=True)
                        .select_related("patient", "notaire").order_by("envoyee_le", "pk")):
        du = _courrier_declaration_du(declaration, aujourd_hui, params, calendrier)
        if du is not None:
            resultat.append(du)
    return resultat


def preparer_courrier_declaration(declaration: DeclarationCreance, *, expres: bool = False,
                                  utilisateur=None,
                                  generer_pdf: GenerateurPDF | None = None) -> Envoi:
    """Prépare « à confirmer » le courrier postal d'une déclaration restée sans réponse
    (D91) : rien ne part. Une page : la lettre, datée du jour, avec le tableau des
    factures encore dues et leur total, sans les factures. Sous le montant minimal, le
    courrier (payant) n'est préparé que si ``expres`` (case cochée exprès). Sans adresse
    postale : ``AucunEnvoiPossible``. Rendu tel quel s'il est déjà préparé."""
    generer_pdf = _generateur(generer_pdf)
    documents: list[Document] = []
    try:
        with transaction.atomic():
            declaration = DeclarationCreance.objects.select_for_update().select_related(
                "patient", "notaire").get(pk=declaration.pk)
            params = parametres()
            calendrier = params.vers_calendrier()
            aujourd_hui = horloge.aujourdhui()
            _exiger_jour_d_envoi(calendrier, aujourd_hui)
            du = _courrier_declaration_du(declaration, aujourd_hui, params, calendrier)
            if du is None:
                raise EtapeNonDue("Aucun courrier n'est à envoyer pour cette déclaration (le "
                                  "notaire a répondu, le courrier est déjà parti, ou les "
                                  "factures sont réglées).")
            if du.en_cours is not None:
                return du.en_cours
            notaire = declaration.notaire
            if not du.courrier_possible:
                raise AucunEnvoiPossible([{"contact": notaire.pk, "canal": "courrier_simple",
                                           "motif": "coordonnee_manquante"}])
            if du.petite_somme and not expres:
                raise AucunEnvoiPossible([{"contact": notaire.pk, "canal": "courrier_simple",
                                           "motif": "payant_petite_somme"}])
            patient = declaration.patient
            textes = _textes(params, "relances.declaration", notaire, patient=patient)
            message = messages.message_declaration(patient, du.lignes, parametres=textes,
                                                   date_lettre=aujourd_hui)
            html = messages.html_declaration(patient, du.lignes, notaire,
                                             date_lettre=aujourd_hui, parametres=textes)
            document = _pdf_declaration(
                html, generer_pdf, patient,
                nom=f"Declaration de creance {patient.pk} courrier.pdf")
            documents.append(document)
            envoi = service_envois.preparer(
                canal=CanalEnvoi.COURRIER_SIMPLE, destinataire=notaire, objet=message.objet,
                pieces=[document], objet_lie=declaration, texte_personnalise=_mention(textes))
            declaration.envois.add(envoi)
            declaration.courrier_document = document
            declaration.courrier_date_lettre = aujourd_hui
            declaration.save(update_fields=["courrier_document", "courrier_date_lettre",
                                            "modifie_le"])
            tracer("declaration_courrier_prepare", declaration, utilisateur=utilisateur,
                   patient=patient.pk, envoi=envoi.pk, montant=du.total,
                   factures=[f.pk for f in du.factures], petite_somme=du.petite_somme)
    except BaseException:
        _retirer_fichiers(documents)
        raise
    return envoi


def _actualiser_courrier(declaration: DeclarationCreance) -> bool:
    """Note la date d'envoi du courrier de la déclaration quand il est parti."""
    if declaration.courrier_envoye_le is not None:
        return False
    parti = (declaration.envois.filter(canal=CanalEnvoi.COURRIER_SIMPLE,
                                       statut=StatutEnvoi.ENVOYE)
             .order_by("envoye_le", "pk").first())
    if parti is None:
        return False
    declaration.courrier_envoye_le = parti.envoye_le
    declaration.save(update_fields=["courrier_envoye_le", "modifie_le"])
    tracer("declaration_courrier_envoye", declaration, patient=declaration.patient_id,
           envoi=parti.pk)
    return True


def valider_courrier_declaration(declaration: DeclarationCreance, utilisateur, *,
                                 confirmation: bool,
                                 generer_pdf: GenerateurPDF | None = None) -> DeclarationCreance:
    """Envoie le courrier préparé après confirmation explicite (``confirmation=True``),
    jamais un jour sans envoi. Devenu sans objet (réponse notée, factures réglées…) : il
    est annulé, rien ne part (``EtapeNonDue``). Préparé un autre jour : refait à la date
    du jour, puis envoyé."""
    if confirmation is not True:
        raise ConfirmationRequise("Le courrier au notaire exige une confirmation.")
    _exiger_utilisateur(utilisateur)
    declaration = DeclarationCreance.objects.select_related("patient", "notaire").get(
        pk=declaration.pk)
    envoi = courrier_en_cours(declaration)
    if envoi is None:
        raise ErreurRelance("Aucun courrier n'est préparé pour cette déclaration.")
    params = parametres()
    calendrier = params.vers_calendrier()
    aujourd_hui = horloge.aujourdhui()
    _exiger_jour_d_envoi(calendrier, aujourd_hui)
    du = _courrier_declaration_du(declaration, aujourd_hui, params, calendrier)
    if du is None:
        with transaction.atomic():
            _annuler_envoi(envoi, utilisateur, "courrier_sans_objet")
        raise EtapeNonDue("Le courrier n'est plus à envoyer (réponse du notaire notée, ou "
                          "factures réglées) : il est annulé, rien n'est parti.")
    if declaration.courrier_date_lettre != aujourd_hui:
        with transaction.atomic():
            _annuler_envoi(envoi, utilisateur, "courrier_redate")
        # Déjà choisi par l'utilisateur à la préparation, petite somme comprise.
        envoi = preparer_courrier_declaration(declaration, expres=True,
                                              utilisateur=utilisateur,
                                              generer_pdf=generer_pdf)
    service_envois.confirmer_et_expedier_lot([envoi], utilisateur)
    with transaction.atomic():
        declaration = DeclarationCreance.objects.select_for_update().get(pk=declaration.pk)
        tracer("declaration_courrier_valide", declaration, utilisateur=utilisateur,
               patient=declaration.patient_id, envoi=envoi.pk)
        _actualiser_courrier(declaration)
    return DeclarationCreance.objects.get(pk=declaration.pk)
