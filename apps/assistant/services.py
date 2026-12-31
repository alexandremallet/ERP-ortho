"""Services de l'assistant : file des demandes, traitement, propositions.

Principe (décision de l'utilisateur du 14/11/2026) : **l'assistant propose,
l'utilisateur vérifie.** Ce module n'écrit jamais une donnée métier ; il enregistre des
propositions. Seule `accepter` (un geste de l'utilisateur) applique une valeur, par la
fonction `Competence.accepter` de l'application métier.

Jamais d'appel au modèle pendant une requête web : `demander` met en file, le
travailleur (`apps.assistant.travailleur`) appelle `traiter_file` en arrière-plan.
Aucune transaction n'est ouverte pendant l'appel au modèle (SQLite : les écritures de
l'interface ne doivent jamais attendre l'assistant).

Journal d'audit : code de la compétence, durée, identifiants. JAMAIS le texte envoyé ni
reçu, jamais un nom de patient. Journaux techniques : pareil.
"""
from __future__ import annotations

import dataclasses
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import Count, Q, Sum

from django.utils import timezone

from apps.socle import horloge, journaux
from apps.socle.journal import tracer
from connecteurs import ia_claude
from connecteurs.ia import (
    AdresseIARefusee,
    ClientIA,
    ClientIALocal,
    ClientIASimule,
    ErreurIA,
    ErreurIADefinitive,
    IAInjoignable,
    ReponseIA,
    RequeteIA,
    verifier_adresse,
)

from . import cle as cle_payant
from . import plage, registre
from .competences import CODE_ESSAI
from .models import (
    STATUTS_OUVERTS,
    ConsommationIA,
    DemandeIA,
    Fournisseur,
    ParametresIA,
    Proposition,
    StatutDemande,
    StatutProposition,
)

logger = logging.getLogger("ortho.assistant")

MESSAGE_ERREUR_INTERNE = "L'assistant n'a pas pu traiter cette demande (erreur interne)."
MESSAGE_COMPETENCE_INCONNUE = "Cette demande n'est plus prise en charge par le logiciel."
MESSAGE_INFORMATION = "C'est une information : touchez « Vu » quand vous l'avez lue."
MESSAGE_RELECTURE = ("Cette fiche se relit avant d'être créée : touchez « Relire la fiche ». "
                     "Rien n'est créé sans votre relecture.")
MESSAGE_CHOIX = "Choisissez une des réponses proposées."
# Jetons ajoutés quand l'utilisateur laisse l'assistant réfléchir (réglage) : le
# raisonnement consomme des jetons avant la réponse elle-même.
RESERVE_RAISONNEMENT = 2000
AGE_DEMANDE_INTERROMPUE_MINUTES = 10


def _delais_reprise() -> tuple[int, ...]:
    return tuple(getattr(settings, "ASSISTANT_DELAIS_REPRISE_MINUTES", (1, 5, 15))) or (15,)


# --- État ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EtatAssistant:
    actif: bool        # allumé et réglé : les demandes sont acceptées (et traitées, sauf
                       # `attente`)
    raison: str        # texte simple quand il ne l'est pas
    simule: bool       # mode simulé (tests, démonstration) : aucun appel réseau
    regle: bool        # adresse et modèle renseignés (l'essai de connexion est possible)
    # Décision D132 : modèle payant choisi, mais pas encore utilisable (clé pas encore
    # collée, le plus souvent). L'assistant reste allumé : les demandes sont acceptées et
    # ATTENDENT, rien ne part. Texte simple qui dit quoi faire ; « » sinon.
    attente: str = ""


# Décision D132 du 23/11/2026 : après la mise à jour, le réglage passe au modèle payant alors
# qu'aucune clé n'a encore été collée. Phrase reprise sur l'accueil, l'écran « À vérifier » et
# l'écran Plus → Assistant.
MESSAGE_ATTENTE_CLE = "Pour que l'assistant travaille, collez la clé dans Plus → Assistant."


def _parametres() -> ParametresIA:
    return ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE).first() or ParametresIA()


def attente_payant(parametres: ParametresIA | None = None) -> str:
    """Décision D132 : le modèle payant est choisi (seul), mais il ne peut pas encore lire
    (clé absente, illisible ; bibliothèque pas installée). Rend une phrase simple qui dit
    quoi faire, ou « » s'il est prêt, si un autre fournisseur est choisi, ou en mode simulé
    (aucun appel : la clé n'y sert pas). Ne lit jamais la clé elle-même."""
    p = parametres or _parametres()
    if p.fournisseur != Fournisseur.PAYANT or getattr(settings, "ASSISTANT_SIMULE", False):
        return ""
    courant = etat_payant(p)
    if courant.pret:
        return ""
    if courant.bibliotheque and courant.cle == cle_payant.ABSENTE:
        return f"L'assistant attend sa clé. {MESSAGE_ATTENTE_CLE}"
    return f"{courant.raison} Les demandes attendent ; rien n'est envoyé."


def payant_disponible(parametres: ParametresIA | None = None) -> bool:
    """Le modèle payant (choisi seul) peut lire maintenant : prêt, ou mode simulé."""
    return not attente_payant(parametres)


def etat() -> EtatAssistant:
    p = _parametres()
    simule = bool(getattr(settings, "ASSISTANT_SIMULE", False))
    raison_reglage = ""
    if p.fournisseur == Fournisseur.PAYANT:
        # Modèle payant seul : ni adresse ni modèle de la maison nécessaires. Sans clé
        # (décision D132), l'assistant reste allumé et les demandes attendent.
        attente = attente_payant(p)
        if not p.active:
            return EtatAssistant(False, "L'assistant est éteint.", simule, not attente,
                                 attente)
        return EtatAssistant(True, "", simule, not attente, attente)
    if not simule:
        if not p.url:
            raison_reglage = ("Indiquez l'adresse de l'ordinateur où tourne l'assistant "
                              "(écran Assistant).")
        else:
            try:
                verifier_adresse(p.url, resoudre=False)
            except AdresseIARefusee as exc:
                raison_reglage = str(exc)
        if not raison_reglage and not p.modele:
            raison_reglage = ("Choisissez le modèle : bouton « Tester la connexion » de "
                              "l'écran Assistant.")
    regle = not raison_reglage
    if not p.active:
        return EtatAssistant(False, "L'assistant est éteint.", simule, regle)
    if raison_reglage:
        return EtatAssistant(False, raison_reglage, simule, regle)
    return EtatAssistant(True, "", simule, regle)


def actif() -> bool:
    return etat().actif


def aides_a_la_demande() -> bool:
    """Les aides « à la demande » (boutons où l'utilisateur appelle l'assistant) sont-elles
    proposées ? Réglage `ParametresIA.aides_a_la_demande` (D74), affiché par défaut depuis la
    décision D122 du 22/11/2026 ; jamais quand l'assistant est éteint. Ce que l'assistant
    fait seul n'en dépend pas."""
    return bool(_parametres().aides_a_la_demande) and actif()


# --- Modèle payant (décision D108 du 22/11/2026) --------------------------------------------

# La clé (décision D120 du 22/11/2026) se range dans le coffre de Windows : apps.assistant.cle.
# Ancienne façon gardée en second recours : un fichier dans le dossier « secrets », ou le
# fichier désigné par cette variable d'environnement (essai sur un poste).
VARIABLE_FICHIER_CLE = cle_payant.VARIABLE_FICHIER_CLE
dossier_secrets = cle_payant.dossier_secrets
chemin_cle = cle_payant.chemin_fichier


def preparer_dossier_secrets() -> Path | None:
    """Crée le dossier « secrets » avec son LISEZ-MOI.txt ; None si impossible. N'est plus
    appelé d'office (D120 : la clé se colle sur l'écran et va dans le coffre)."""
    try:
        return ia_claude.preparer_dossier_secrets(dossier_secrets())
    except OSError as exc:
        logger.warning("assistant dossier des clés impossible à créer (%s)", type(exc).__name__)
        return None


MESSAGE_CLE_ILLISIBLE_COFFRE = cle_payant.MESSAGE_COFFRE_INDISPONIBLE


@dataclass(frozen=True)
class EtatPayant:
    """Ce qu'il faut savoir du modèle payant, sans jamais lire ni montrer la clé."""

    bibliotheque: bool
    cle: str                  # « presente », « absente », « illisible » ou « indisponible »
    modele: str
    dossier: Path
    nom_fichier: str
    autre_fichier: bool       # clé désignée par la variable d'environnement
    detail_cle: cle_payant.EtatCle | None = None

    @property
    def source(self) -> str:
        """« coffre », « fichier » ou « » : d'où viendra la clé."""
        return self.detail_cle.source if self.detail_cle is not None else ""

    @property
    def pret(self) -> bool:
        return self.bibliotheque and self.cle == "presente" and bool(self.modele)

    @property
    def raison(self) -> str:
        if not self.bibliotheque:
            return ia_claude.MESSAGE_BIBLIOTHEQUE_ABSENTE
        if self.cle == "illisible":
            return ia_claude.MESSAGE_CLE_ILLISIBLE
        if self.cle == "indisponible":
            return MESSAGE_CLE_ILLISIBLE_COFFRE
        if self.cle != "presente":
            return ia_claude.MESSAGE_CLE_ABSENTE
        if not self.modele:
            return ia_claude.MESSAGE_MODELE_ABSENT
        return ""


def etat_payant(parametres: ParametresIA | None = None) -> EtatPayant:
    p = parametres or _parametres()
    detail = cle_payant.etat(p)
    return EtatPayant(bibliotheque=ia_claude.bibliotheque_presente(), cle=detail.resume,
                      modele=(p.modele_payant or "").strip(), dossier=dossier_secrets(),
                      nom_fichier=ia_claude.NOM_FICHIER_CLE,
                      autre_fichier=detail.fichier_designe, detail_cle=detail)


def client_payant(parametres: ParametresIA | None = None,
                  bibliotheque=None) -> ia_claude.ClientIAClaude:
    """Client du modèle payant. Lève BibliothequeAbsente ou CleAbsente (l'assistant
    attend alors, comme pour un ordinateur éteint). La clé vient du coffre de Windows,
    sinon du fichier (apps.assistant.cle). `bibliotheque` : faux module (tests)."""
    p = parametres or ParametresIA.charger()
    if bibliotheque is None and not ia_claude.bibliotheque_presente():
        raise ia_claude.BibliothequeAbsente(ia_claude.MESSAGE_BIBLIOTHEQUE_ABSENTE)
    return ia_claude.ClientIAClaude(cle_payant.lire(), p.modele_payant,
                                    delai_s=p.delai_payant_secondes, bibliotheque=bibliotheque)


# Mode « maison d'abord » : l'ordinateur de la maison vient de ne pas répondre ; jusqu'à
# cet instant, les demandes vont directement au modèle payant (pas 10 s d'attente chacune).
_maison_muette_jusqu_a = None


def _maison_en_pause(instant=None) -> bool:
    return _maison_muette_jusqu_a is not None and \
        (instant or horloge.maintenant()) < _maison_muette_jusqu_a


def _noter_maison(client) -> None:
    global _maison_muette_jusqu_a
    if not isinstance(client, ia_claude.ClientIARepli):
        return
    if client.maison_injoignable:
        _maison_muette_jusqu_a = horloge.maintenant() + timedelta(minutes=_delais_reprise()[-1])
    elif client.essayer_maison:
        _maison_muette_jusqu_a = None


def construire_client(parametres: ParametresIA, bibliotheque=None, instant=None) -> ClientIA:
    """Client réel d'après le fournisseur choisi, sans les garde-fous des réglages (voir
    `client_courant`). `bibliotheque` : faux module `anthropic` (tests)."""
    p = parametres
    if p.fournisseur == Fournisseur.PAYANT:
        return client_payant(p, bibliotheque)
    maison = ClientIALocal(p.url, p.modele, delai_s=p.delai_secondes,
                           modele_images=p.modele_images)
    if p.fournisseur != Fournisseur.REPLI:
        return maison
    try:
        payant = client_payant(p, bibliotheque)
    except ErreurIA:
        payant = None  # pas prêt : la maison seule, comme avant
    essayer = plage.dans_la_plage(p, instant) and not _maison_en_pause(instant)
    return ia_claude.ClientIARepli(maison, payant, essayer_maison=essayer)


def noter_consommation(demande: DemandeIA | None, source, aboutie: bool,
                       competence: str = "") -> None:
    """Jetons d'un appel au modèle payant (réponse, ou erreur facturée). Sans contenu."""
    if not getattr(source, "payant", False):
        return
    entree = _entier(getattr(source, "jetons_entree", None))
    sortie = _entier(getattr(source, "jetons_sortie", None))
    competence = competence or (demande.competence if demande is not None else "")
    try:
        ConsommationIA.objects.create(
            demande=demande, competence=competence[:100],
            modele=str(getattr(source, "modele", "") or "")[:100],
            jetons_entree=entree or 0, jetons_sortie=sortie or 0, aboutie=aboutie)
    except Exception as exc:  # le suivi du coût ne casse jamais le traitement
        logger.error("assistant consommation non enregistrée (%s)", type(exc).__name__)


def _centimes(montant: Decimal) -> str:
    return f"{montant:.2f}".replace(".", ",")


def consommation_du_mois(parametres: ParametresIA | None = None, instant=None) -> dict:
    """Total du mois en cours (heure du cabinet) des appels au modèle payant : nombre,
    jetons lus et écrits, et une ESTIMATION du coût d'après les prix réglés."""
    p = parametres or _parametres()
    local = timezone.localtime(instant or horloge.maintenant())
    debut = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    totaux = ConsommationIA.objects.filter(le__gte=debut).aggregate(
        appels=Count("id"), entree=Sum("jetons_entree"), sortie=Sum("jetons_sortie"))
    entree, sortie = totaux["entree"] or 0, totaux["sortie"] or 0
    cout = (Decimal(entree) * (p.prix_entree_million or 0)
            + Decimal(sortie) * (p.prix_sortie_million or 0)) / Decimal(1_000_000)
    if not cout:
        texte = "rien"
    elif cout < Decimal("0.01"):
        texte = "presque rien (moins d'un centime de dollar)"
    else:
        texte = f"environ {_centimes(cout)} $ (dollars américains)"
    return {"appels": totaux["appels"] or 0, "jetons_entree": entree, "jetons_sortie": sortie,
            "cout": cout, "cout_texte": texte, "mois": f"{local:%m/%Y}"}


# --- Clients ------------------------------------------------------------------------

_client_impose: ClientIA | None = None  # posé par apps.assistant.essais (tests)


def _reponse_exemple(requete: RequeteIA) -> ReponseIA | dict | str:
    """Mode simulé : la réponse vient de `Competence.exemple(demande)`."""
    competence = registre.competence_ou_none(requete.competence)
    demande = DemandeIA.objects.filter(pk=requete.demande_id).first()
    if competence is None or competence.exemple is None or demande is None:
        return ReponseIA(texte="", donnees=None, duree_ms=0, jetons_entree=None,
                         jetons_sortie=None, modele="simulé", simule=True)
    return competence.exemple(demande)


def client_courant() -> ClientIA:
    """Client utilisé par le traitement de la file.

    Simulé si `settings.ASSISTANT_SIMULE` (vrai dans les tests, et si ORTHO_IA_SIMULEE=1) ;
    sinon le client du fournisseur choisi dans ParametresIA (`construire_client` : la
    maison, le modèle payant, ou la maison d'abord puis le payant). Avec
    `settings.ASSISTANT_CLIENT_REEL_INTERDIT` (tests), le client réel est impossible.
    """
    if _client_impose is not None:
        return _client_impose
    if getattr(settings, "ASSISTANT_SIMULE", False):
        return ClientIASimule(reponses=_reponse_exemple)
    if getattr(settings, "ASSISTANT_CLIENT_REEL_INTERDIT", False):
        raise ImproperlyConfigured("Client réel de l'assistant interdit par les réglages "
                                   "(tests) : utilisez apps.assistant.essais.")
    return construire_client(ParametresIA.charger())


def client_connexion(parametres: ParametresIA | None = None, delai_s: float = 5) -> ClientIA:
    """Client du bouton « Tester la connexion » (délai court) : le SEUL appel direct au
    serveur depuis une vue web, pour lire la liste des modèles."""
    if _client_impose is not None:
        return _client_impose
    if getattr(settings, "ASSISTANT_SIMULE", False):
        return ClientIASimule()
    p = parametres or ParametresIA.charger()
    return ClientIALocal(p.url, p.modele, delai_s=delai_s, modele_images=p.modele_images)


# --- Création des demandes ------------------------------------------------------------


def _reference(objet) -> tuple[str, int | None]:
    if objet is None:
        return "", None
    return objet._meta.label_lower, objet.pk


def _utilisateur(utilisateur):
    return utilisateur if getattr(utilisateur, "is_authenticated", False) else None


def _creer(code: str, objet, entree, utilisateur, cle: str) -> DemandeIA:
    objet_type, objet_id = _reference(objet)
    cle = (cle or "")[:200]
    if cle:
        existante = DemandeIA.objects.filter(cle=cle, statut__in=STATUTS_OUVERTS).first()
        if existante is not None:
            return existante
    instant = horloge.maintenant()
    try:
        with transaction.atomic():
            if cle:
                Proposition.objects.filter(demande__cle=cle,
                                           statut=StatutProposition.PROPOSEE).update(
                    statut=StatutProposition.PERIMEE, decidee_le=instant)
            demande = DemandeIA.objects.create(
                competence=code, objet_type=objet_type, objet_id=objet_id, cle=cle,
                entree=entree or {}, cree_le=instant, cree_par=_utilisateur(utilisateur),
            )
            tracer("ia_demande_creee", demande, utilisateur=utilisateur, competence=code,
                   objet_type=objet_type, objet_id=objet_id)
    except IntegrityError:
        # Une autre demande ouverte de même clé vient d'être créée : on la rend.
        return DemandeIA.objects.get(cle=cle, statut__in=STATUTS_OUVERTS)
    logger.info("assistant demande id=%s competence=%s creee", demande.pk, code)
    return demande


def demander(code: str, *, objet=None, entree=None, utilisateur=None,
             cle: str = "") -> DemandeIA | None:
    """Met une demande en file. None si l'assistant est éteint ou mal réglé (rien n'est
    créé). Si une demande ouverte existe déjà pour `cle`, la rend telle quelle ; sinon
    crée la demande, et les propositions encore « proposées » d'une demande précédente
    de même clé passent « périmées »."""
    registre.competence(code)  # erreur claire si la compétence n'est pas déclarée
    if not actif():
        return None
    return _creer(code, objet, entree, utilisateur, cle)


def demander_essai(utilisateur=None) -> DemandeIA | None:
    """Demande d'essai du bouton « Tester la connexion ». Acceptée même assistant éteint
    (l'utilisateur la demande explicitement), pourvu que l'adresse et le modèle soient
    renseignés."""
    if not etat().regle:
        return None
    return _creer(CODE_ESSAI, None, {}, utilisateur, CODE_ESSAI)


# --- Traitement -----------------------------------------------------------------------


def _ecrire(demande: DemandeIA, debut_le, /, **valeurs) -> bool:
    """Écriture conditionnelle : seulement si la demande est toujours celle qu'on traite
    (ni annulée ni reprise entre-temps). Rend False sinon."""
    n = DemandeIA.objects.filter(pk=demande.pk, statut=StatutDemande.EN_COURS,
                                 debut_le=debut_le).update(**valeurs)
    return n == 1


def _resultat(reponse: ReponseIA, nombre: int) -> dict:
    resultat = {"modele": reponse.modele, "jetons_entree": reponse.jetons_entree,
                "jetons_sortie": reponse.jetons_sortie, "propositions": nombre}
    if reponse.donnees is not None:
        resultat["donnees"] = reponse.donnees
    else:
        resultat["texte"] = reponse.texte
    return resultat


def _entier(valeur) -> int | None:
    return valeur if isinstance(valeur, int) and not isinstance(valeur, bool) \
        and valeur >= 0 else None


def _reporter(demande: DemandeIA, debut_le, message: str) -> None:
    """Assistant injoignable : la demande retourne en file ; 1, 5 puis 15 minutes, sans
    limite d'essais (la tablette peut être hors de la maison toute la journée).

    Pendant les heures de travail (décision D76), l'état « injoignable » est aussi noté
    une seule fois pour tout l'assistant (`ParametresIA.injoignable_depuis`, affiché
    « injoignable depuis 18 h 12 ») et le prochain essai discret vaut pour toute la file
    (`ParametresIA.reprise_le`) : une seule tentative par intervalle, pas une par demande.
    Le journal technique n'en garde que le premier échec, pas chaque nouvel essai."""
    delais = _delais_reprise()
    fois = demande.essais_injoignable + 1
    instant = horloge.maintenant()
    prochain = instant + timedelta(minutes=delais[min(fois, len(delais)) - 1])
    _ecrire(demande, debut_le, statut=StatutDemande.EN_ATTENTE, essais_injoignable=fois,
            prochain_essai_le=prochain, message_erreur=message[:300], debut_le=None)
    p = _parametres()
    if p.pk is None or not plage.file_ouverte(p, instant):
        # Hors des heures de travail : seul un geste volontaire a essayé ; rien de global.
        logger.info("assistant demande id=%s injoignable hors des heures de travail",
                    demande.pk)
        return
    premier = ParametresIA.objects.filter(pk=p.pk, injoignable_depuis__isnull=True).update(
        injoignable_depuis=instant)
    ParametresIA.objects.filter(pk=p.pk).update(reprise_le=prochain)
    if premier:
        logger.info("assistant injoignable : nouvel essai discret plus tard")


def _noter_joignable() -> None:
    """L'ordinateur de l'assistant a répondu : fin de l'état « injoignable »."""
    qs = (ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE)
          .filter(Q(injoignable_depuis__isnull=False) | Q(reprise_le__isnull=False)))
    n = qs.update(injoignable_depuis=None, reprise_le=None) if qs.exists() else 0
    if n:
        logger.info("assistant de nouveau joignable")


def _oublier_injoignable() -> None:
    """Fin des heures de travail : l'état « injoignable » de la plage passée est oublié
    (l'ordinateur est éteint, c'est normal). Sans journal."""
    (ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE)
     .filter(Q(injoignable_depuis__isnull=False) | Q(reprise_le__isnull=False))
     .update(injoignable_depuis=None, reprise_le=None))


def _essai_rate(demande: DemandeIA, debut_le, message: str, motif: str, essais_max: int,
                duree_ms: int, definitif: bool = False) -> None:
    essais = demande.essais + 1
    instant = horloge.maintenant()
    if definitif or essais >= essais_max:
        if _ecrire(demande, debut_le, statut=StatutDemande.ECHEC, essais=essais,
                   message_erreur=message[:300], fin_le=instant, duree_ms=duree_ms,
                   prochain_essai_le=None):
            tracer("ia_demande_echec", demande, competence=demande.competence, motif=motif,
                   essais=essais, duree_ms=duree_ms, objet_type=demande.objet_type,
                   objet_id=demande.objet_id)
        logger.warning("assistant demande id=%s competence=%s echec motif=%s",
                       demande.pk, demande.competence, motif)
    else:
        _ecrire(demande, debut_le, statut=StatutDemande.EN_ATTENTE, essais=essais,
                message_erreur=message[:300], prochain_essai_le=instant, debut_le=None)
        logger.info("assistant demande id=%s nouvel essai motif=%s", demande.pk, motif)


def traiter(demande: DemandeIA, client: ClientIA | None = None) -> DemandeIA:
    """Traite une demande tout de suite (tests, commande, travailleur).

    en_cours → preparer → client.completer → interpreter → propositions → terminee.
    Ne fait rien si la demande n'est pas en attente.
    """
    debut_le = horloge.maintenant()
    pris = DemandeIA.objects.filter(pk=demande.pk, statut=StatutDemande.EN_ATTENTE).update(
        statut=StatutDemande.EN_COURS, debut_le=debut_le, essai_force=False)
    demande.refresh_from_db()
    if not pris:
        return demande
    parametres = _parametres()
    top = time.monotonic()

    def duree() -> int:
        return int((time.monotonic() - top) * 1000)

    competence = registre.competence_ou_none(demande.competence)
    if competence is None:
        _essai_rate(demande, debut_le, MESSAGE_COMPETENCE_INCONNUE, "competence_inconnue",
                    parametres.essais_max, duree(), definitif=True)
        demande.refresh_from_db()
        return demande

    # Rien n'est ouvert en écriture pendant ce bloc : lecture, appel, interprétation.
    appele = repondu = False
    try:
        requete = competence.preparer(demande)
        raisonnement = requete.raisonnement or parametres.raisonnement
        requete = dataclasses.replace(
            requete, competence=demande.competence, demande_id=demande.pk,
            raisonnement=raisonnement,
            max_jetons=requete.max_jetons + (RESERVE_RAISONNEMENT
                                             if raisonnement and not requete.raisonnement
                                             else 0))
        utilise = client or client_courant()
        appele = True
        try:
            reponse = utilise.completer(requete)
        except ErreurIA as exc:
            noter_consommation(demande, exc, aboutie=False)  # appel payant facturé
            raise
        finally:
            _noter_maison(utilise)
        noter_consommation(demande, reponse, aboutie=True)
        repondu = True
        if reponse.simule and not reponse.texte and reponse.donnees is None:
            projets = []  # mode simulé sans exemple : aucune proposition
        else:
            projets = list(competence.interpreter(demande, reponse) or [])
    except IAInjoignable as exc:
        _reporter(demande, debut_le, str(exc))
        demande.refresh_from_db()
        demande.injoignable = True
        return demande
    except (registre.ErreurDefinitive, ErreurIADefinitive) as exc:
        # Refaire ne changerait rien (refus du modèle, clé refusée…) : échec tout de suite.
        repondu = repondu or appele
        _essai_rate(demande, debut_le, str(exc) or MESSAGE_ERREUR_INTERNE, "definitive",
                    parametres.essais_max, duree(), definitif=True)
        demande.refresh_from_db()
        return demande
    except ErreurIA as exc:
        repondu = repondu or appele  # l'ordinateur a répondu, mais de travers
        motif = "reponse_invalide" if type(exc).__name__ == "ReponseIAInvalide" else "erreur"
        _essai_rate(demande, debut_le, str(exc), motif, parametres.essais_max, duree())
        demande.refresh_from_db()
        return demande
    except Exception as exc:  # erreur d'une compétence : jamais son message (données)
        logger.error("assistant demande id=%s competence=%s erreur (%s)", demande.pk,
                     demande.competence, type(exc).__name__)
        _essai_rate(demande, debut_le, MESSAGE_ERREUR_INTERNE, "erreur_interne",
                    parametres.essais_max, duree())
        demande.refresh_from_db()
        return demande
    finally:
        if repondu:
            _noter_joignable()

    duree_ms = duree()
    with transaction.atomic():
        termine = _ecrire(demande, debut_le, statut=StatutDemande.TERMINEE,
                          fin_le=horloge.maintenant(), duree_ms=duree_ms,
                          resultat=_resultat(reponse, len(projets)), message_erreur="",
                          prochain_essai_le=None, simulee=bool(reponse.simule),
                          jetons_entree=_entier(reponse.jetons_entree),
                          jetons_sortie=_entier(reponse.jetons_sortie))
        if termine:
            for projet in projets:
                objet_type, objet_id = (_reference(projet.objet) if projet.objet is not None
                                        else (demande.objet_type, demande.objet_id))
                Proposition.objects.create(
                    demande=demande, objet_type=objet_type, objet_id=objet_id,
                    champ=projet.champ[:100], libelle=projet.libelle[:200],
                    valeur=projet.valeur, valeur_affichee=(projet.valeur_affichee or "")[:500],
                    explication=(projet.explication or "")[:300],
                    information=bool(projet.information),
                )
            tracer("ia_demande_terminee", demande, competence=demande.competence,
                   duree_ms=duree_ms, propositions=len(projets), simulee=bool(reponse.simule),
                   objet_type=demande.objet_type, objet_id=demande.objet_id)
    demande.refresh_from_db()
    if not termine:
        logger.info("assistant demande id=%s résultat écarté (annulée ou reprise)", demande.pk)
        return demande
    logger.info("assistant demande id=%s competence=%s terminee duree=%dms propositions=%d",
                demande.pk, demande.competence, duree_ms, len(projets))
    if competence.apres is not None:
        try:
            with transaction.atomic():
                competence.apres(demande)
        except Exception as exc:
            logger.error("assistant demande id=%s apres en échec (%s)", demande.pk,
                         type(exc).__name__)
    return demande


def demandes_dues():
    """Demandes à traiter maintenant, dans l'ordre d'arrivée."""
    instant = horloge.maintenant()
    return (DemandeIA.objects.filter(statut=StatutDemande.EN_ATTENTE)
            .filter(Q(prochain_essai_le__isnull=True) | Q(prochain_essai_le__lte=instant))
            .order_by("cree_le", "id"))


def traiter_file(limite: int | None = None, client: ClientIA | None = None) -> int:
    """Traite les demandes dues, dans l'ordre ; rend le nombre traité.

    Assistant éteint : seul l'essai de connexion demandé depuis l'écran est traité.
    Hors des heures de travail (décision D76, voir `apps.assistant.plage`) : l'ordinateur
    de l'assistant n'est pas joint ; seuls les gestes volontaires partent (essai de
    connexion, « Réessayer » : `DemandeIA.essai_force`), les autres demandes attendent sans
    erreur ni essai compté. Pendant les heures de travail, après un échec de connexion,
    rien d'autre ne part avant le nouvel essai discret (`ParametresIA.reprise_le`).
    Dès que l'assistant est injoignable, le passage s'arrête (inutile d'attendre le
    délai pour chacune des suivantes). Modèle payant sans clé (décision D132,
    `EtatAssistant.attente`) : rien ne part, les demandes attendent la clé.
    """
    courant = etat()
    dues = demandes_dues()
    codes = [c.code for c in registre.toutes() if c.hors_interrupteur]
    if not courant.actif:
        if not courant.regle:
            return 0
        dues = dues.filter(competence__in=codes)
    elif courant.attente:
        # Décision D132 : modèle payant sans clé (ou pas installé). Rien ne part, pas même
        # un « Réessayer » : les demandes attendent, sans erreur ni essai compté.
        return 0
    else:
        p = _parametres()
        volontaires = Q(essai_force=True) | Q(competence__in=codes)
        if not plage.file_ouverte(p):  # le modèle payant, lui, répond à toute heure (D108)
            if p.injoignable_depuis is not None or p.reprise_le is not None:
                _oublier_injoignable()
            dues = dues.filter(volontaires)
        elif p.reprise_le is not None and p.reprise_le > horloge.maintenant():
            dues = dues.filter(volontaires)
    identifiants = list(dues.values_list("pk", flat=True)[:limite] if limite
                        else dues.values_list("pk", flat=True))
    traitees = 0
    for pk in identifiants:
        demande = DemandeIA.objects.filter(pk=pk).first()
        if demande is None:
            continue
        force = demande.essai_force
        demande = traiter(demande, client=client)
        traitees += 1
        if getattr(demande, "injoignable", False):
            if force:  # un essai volontaire suffit pour savoir : les autres attendent
                DemandeIA.objects.filter(essai_force=True).update(essai_force=False)
            break
    return traitees


def age_demande_interrompue_minutes() -> float:
    """10 minutes, ou plus si le temps d'attente réglé est plus long (une demande en
    cours de lecture ne doit jamais être prise pour une demande interrompue)."""
    return max(float(AGE_DEMANDE_INTERROMPUE_MINUTES),
               _parametres().delai_secondes / 60 + 5)


def reprendre_demandes_interrompues(age_minutes: float | None = None) -> int:
    """Remet en file les demandes restées « en cours » plus de `age_minutes` (arrêt
    brutal de l'application pendant un traitement). Fonction d'entretien.

    Par défaut : 10 minutes, ou le temps d'attente réglé plus 5 minutes s'il est plus
    long. Le résultat d'une demande reprise à tort serait de toute façon écarté
    (écriture conditionnelle, voir `_ecrire`)."""
    if age_minutes is None:
        age_minutes = age_demande_interrompue_minutes()
    limite = horloge.maintenant() - timedelta(minutes=age_minutes)
    n = DemandeIA.objects.filter(statut=StatutDemande.EN_COURS, debut_le__lte=limite).update(
        statut=StatutDemande.EN_ATTENTE, debut_le=None, prochain_essai_le=None)
    if n:
        logger.info("assistant %d demande(s) interrompue(s) remise(s) en file", n)
    return n


# --- Gestes de l'utilisateur sur les demandes -------------------------------------------


def annuler(demande: DemandeIA, utilisateur) -> DemandeIA:
    """Annule une demande en file, en cours ou en échec (elle est gardée, pas supprimée)."""
    n = DemandeIA.objects.filter(
        pk=demande.pk,
        statut__in=[StatutDemande.EN_ATTENTE, StatutDemande.EN_COURS, StatutDemande.ECHEC],
    ).update(statut=StatutDemande.ANNULEE, fin_le=horloge.maintenant(), prochain_essai_le=None)
    demande.refresh_from_db()
    if not n:
        raise ValidationError("Cette demande est déjà terminée.")
    tracer("ia_demande_annulee", demande, utilisateur=utilisateur, competence=demande.competence)
    return demande


def relancer(demande: DemandeIA, utilisateur) -> DemandeIA:
    """Remet dans la file une demande en échec (ou en attente d'un nouvel essai : elle
    repart tout de suite, même hors des heures de travail : c'est un geste volontaire)."""
    try:
        with transaction.atomic():
            n = DemandeIA.objects.filter(
                pk=demande.pk, statut__in=[StatutDemande.ECHEC, StatutDemande.EN_ATTENTE],
            ).update(statut=StatutDemande.EN_ATTENTE, essais=0, essais_injoignable=0,
                     prochain_essai_le=None, message_erreur="", fin_le=None, debut_le=None,
                     essai_force=True)
    except IntegrityError:
        raise ValidationError("Une autre demande identique est déjà en file.") from None
    demande.refresh_from_db()
    if not n:
        raise ValidationError("Cette demande ne peut pas être relancée.")
    tracer("ia_demande_relancee", demande, utilisateur=utilisateur,
           competence=demande.competence)
    return demande


def relancer_tout(utilisateur) -> int:
    """« Réessayer maintenant » de l'écran « À vérifier » : le prochain essai de TOUTES
    les demandes en file passe à maintenant (l'assistant était injoignable, la tablette
    est revenue sur le réseau de la maison). Geste volontaire : elles partent même hors des
    heures de travail, et sans attendre le nouvel essai discret. Rend le nombre de
    demandes concernées."""
    n = DemandeIA.objects.filter(statut=StatutDemande.EN_ATTENTE).update(
        prochain_essai_le=horloge.maintenant(), message_erreur="", essai_force=True)
    ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE, reprise_le__isnull=False).update(
        reprise_le=None)
    tracer("ia_relance_generale", utilisateur=utilisateur, demandes=n)
    logger.info("assistant relance generale demandes=%d", n)
    return n


def _perimer_reference(objet_type: str, objet_id, *, competences=None, utilisateur=None,
                       objet=None) -> int:
    instant = horloge.maintenant()
    with transaction.atomic():
        n = (Proposition.objects
             .filter(objet_type=objet_type, objet_id=objet_id,
                     statut=StatutProposition.PROPOSEE)
             .filter(filtre_competences(competences, "demande__competence"))
             .update(statut=StatutProposition.PERIMEE, decidee_le=instant))
        annulees = (DemandeIA.objects
                    .filter(objet_type=objet_type, objet_id=objet_id,
                            statut__in=STATUTS_OUVERTS)
                    .filter(filtre_competences(competences, "competence"))
                    .update(statut=StatutDemande.ANNULEE, fin_le=instant,
                            prochain_essai_le=None))
        if n or annulees:
            codes = normaliser_competences(competences)
            detail = {"propositions": n, "demandes_annulees": annulees,
                      "competences": list(codes) if codes is not None else None}
            if objet is None:
                detail.update(objet_type=objet_type, objet_id=objet_id)
            tracer("ia_propositions_perimees", objet, utilisateur=utilisateur, **detail)
    if n or annulees:
        logger.info("assistant objet=%s#%s propositions perimees=%d demandes annulees=%d",
                    objet_type or "-", objet_id if objet_id is not None else "-", n, annulees)
    return n


def perimer(objet, *, competences=None, utilisateur=None) -> int:
    """L'objet a changé : ses propositions encore ouvertes passent « périmées » (toutes, ou
    celles des `competences` données : codes, ou préfixes terminés par un point) et ses
    demandes encore en file ou en cours sont annulées (le résultat d'une demande en cours
    sera écarté à son arrivée). Journalisé sans contenu. Rend le nombre de propositions
    périmées."""
    objet_type, objet_id = _reference(objet)
    return _perimer_reference(objet_type, objet_id, competences=competences,
                              utilisateur=utilisateur, objet=objet)


# --- Conservation -------------------------------------------------------------------------

STATUTS_CLOS = (StatutDemande.TERMINEE, StatutDemande.ANNULEE, StatutDemande.ECHEC)
TAILLE_LOT_ALLEGEMENT = 500


NOM_ARCHIVE = "assistant"  # archives/assistant-AAAA-MM.jsonl.zip (apps.socle.journaux)
CHAMPS_ARCHIVES = ("pk", "competence", "objet_type", "objet_id", "statut", "cree_le",
                   "debut_le", "fin_le", "essais", "message_erreur", "entree", "resultat")


def _ligne_archive(valeurs: dict, instant) -> dict:
    """Une ligne des archives pour une demande : identifiant, compétence, objet, état,
    dates, texte lu (`entree`) et réponse brute (`resultat`). Jamais d'image : une demande
    n'en contient pas (les photos lues restent des documents)."""
    return {
        "demande": valeurs["pk"],
        "competence": valeurs["competence"],
        "objet_type": valeurs["objet_type"],
        "objet_id": valeurs["objet_id"],
        "etat": valeurs["statut"],
        "cree_le": valeurs["cree_le"],
        "debut_le": valeurs["debut_le"],
        "fin_le": valeurs["fin_le"],
        "essais": valeurs["essais"],
        "message_erreur": valeurs["message_erreur"],
        "texte_lu": valeurs["entree"],
        "reponse_brute": valeurs["resultat"],
        "archivee_le": instant,
    }


def _mois_de(instant) -> str:
    return f"{timezone.localtime(instant):%Y-%m}"


def alleger_demandes_anciennes() -> int:
    """Fonction d'entretien (décision D78 du 15/11/2026 : « On garde des logs sans cesse,
    on les consolide juste tous les 30 jours »). Rien n'est effacé.

    Pour les demandes terminées, annulées ou en échec depuis plus de
    `ParametresIA.conservation_jours` (30 jours) : le texte lu (`entree`) et la réponse
    brute du modèle (`resultat`) sont d'abord écrits dans les archives du journal
    (`journaux.archiver_lignes("assistant", …)`, une ligne par demande, regroupées par mois
    de la demande), et ne sont retirés de la base QU'APRÈS une écriture réussie. Si
    l'archivage échoue, rien n'est retiré et un incident est noté (sans contenu).

    Idempotent : une demande archivée porte `archivee_le` et n'est jamais réarchivée. Les
    lignes restent ; les propositions gardent leur valeur et leur décision. Une demande dont
    une proposition attend encore une décision n'est pas touchée (l'acceptation peut avoir
    besoin de son entrée). Rend le nombre de demandes archivées."""
    jours = max(1, int(_parametres().conservation_jours or 1))
    instant = horloge.maintenant()
    limite = instant - timedelta(days=jours)
    identifiants = list(
        DemandeIA.objects.filter(statut__in=STATUTS_CLOS, archivee_le__isnull=True)
        .filter(Q(fin_le__lte=limite) | Q(fin_le__isnull=True, cree_le__lte=limite))
        .exclude(propositions__statut=StatutProposition.PROPOSEE)
        .order_by("cree_le", "id").values_list("pk", flat=True))
    archivees = 0
    for debut in range(0, len(identifiants), TAILLE_LOT_ALLEGEMENT):
        lot = identifiants[debut:debut + TAILLE_LOT_ALLEGEMENT]
        par_mois: dict[str, list[dict]] = {}
        for valeurs in (DemandeIA.objects.filter(pk__in=lot).order_by("cree_le", "id")
                        .values(*CHAMPS_ARCHIVES)):
            par_mois.setdefault(_mois_de(valeurs["cree_le"]), []).append(valeurs)
        for mois, lignes in sorted(par_mois.items()):
            try:
                journaux.archiver_lignes(NOM_ARCHIVE, [_ligne_archive(v, instant)
                                                       for v in lignes], mois=mois)
            except Exception as exc:  # disque plein, archive illisible… : on garde tout
                logger.error("assistant archivage mois=%s en échec (%s) : rien n'est retiré",
                             mois, type(exc).__name__)
                journaux.noter_incident(journaux.ORIGINE_ENTRETIEN, exc,
                                        chemin="apps.assistant.services."
                                               "alleger_demandes_anciennes")
                return _fin_archivage(archivees, jours)
            archivees += DemandeIA.objects.filter(
                pk__in=[v["pk"] for v in lignes], statut__in=STATUTS_CLOS,
                archivee_le__isnull=True,
            ).update(entree={}, resultat=None, archivee_le=instant)
    return _fin_archivage(archivees, jours)


def _fin_archivage(archivees: int, jours: int) -> int:
    if archivees:
        tracer("ia_demandes_archivees", demandes=archivees, jours=jours)
        logger.info("assistant %d demande(s) rangée(s) dans les archives (après %d j)",
                    archivees, jours)
    return archivees


# --- Lecture ------------------------------------------------------------------------------


def _filtre_objet(objet) -> dict:
    objet_type, objet_id = _reference(objet)
    return {"objet_type": objet_type, "objet_id": objet_id}


def normaliser_competences(competences) -> tuple[str, ...] | None:
    """Filtre par compétence : None ou "" → pas de filtre ; sinon un tuple de codes (texte
    « code.a,code.b » ou liste). Un code terminé par un point est un préfixe
    (« bilans.dictee. »). Une liste vide ne laisse rien passer."""
    if competences is None:
        return None
    if isinstance(competences, str):
        if not competences.strip():
            return None
        competences = competences.split(",")
    return tuple(c.strip() for c in competences if isinstance(c, str) and c.strip())


def filtre_competences(competences, champ: str = "competence") -> Q:
    """Q sur `champ` (« competence » pour une demande, « demande__competence » pour une
    proposition) d'après `normaliser_competences`."""
    codes = normaliser_competences(competences)
    if codes is None:
        return Q()
    if not codes:
        return Q(pk__in=[])
    filtre = Q(pk__in=[])
    for code in codes:
        filtre |= Q(**{f"{champ}__startswith": code}) if code.endswith(".") \
            else Q(**{champ: code})
    return filtre


def propositions_de(objet, *, ouvertes: bool = True, competences=None) -> models.QuerySet:
    """Propositions d'un objet (ouvertes par défaut) ; `competences` : filtre facultatif
    (voir `normaliser_competences`)."""
    qs = Proposition.objects.filter(**_filtre_objet(objet)).select_related("demande")
    if ouvertes:
        qs = qs.filter(statut=StatutProposition.PROPOSEE)
    qs = qs.filter(filtre_competences(competences, "demande__competence"))
    return qs.order_by("id")


def demande_en_cours(objet, code: str | None = None) -> DemandeIA | None:
    qs = DemandeIA.objects.filter(statut__in=STATUTS_OUVERTS, **_filtre_objet(objet))
    if code:
        qs = qs.filter(competence=code)
    return qs.order_by("-cree_le", "-id").first()


def derniere_demande(objet, code: str | None = None) -> DemandeIA | None:
    """Dernière demande non annulée pour cet objet (pour afficher un échec)."""
    qs = DemandeIA.objects.filter(**_filtre_objet(objet)).exclude(
        statut=StatutDemande.ANNULEE)
    if code:
        qs = qs.filter(competence=code)
    return qs.order_by("-cree_le", "-id").first()


# --- Gestes de l'utilisateur sur les propositions -----------------------------------------


def _egales(a, b) -> bool:
    if a == b:
        return True
    if isinstance(a, str) and not isinstance(b, (dict, list)) and b is not None:
        return a.strip() == str(b).strip()
    return False


def accepter(proposition: Proposition, utilisateur, valeur=None, *,
             relue: bool = False) -> Proposition:
    """Accepte une proposition : la fonction `accepter` de la compétence applique la
    valeur, dans une transaction. `valeur` donnée et différente → statut « corrigée ».

    Proposition « à relire » (`registre.Competence.relecture`) : refusée sauf `relue=True`,
    que seul l'écran de relecture passe. Valeur à choisir (`Proposition.choix`) : `valeur`
    doit être l'un des codes proposés (statut « acceptée »).

    Une ValidationError du métier remonte telle quelle ; la proposition reste alors
    « proposée ».
    """
    proposition.refresh_from_db()
    if not proposition.ouverte:
        raise ValidationError("Cette proposition a déjà été traitée.")
    if proposition.information:
        raise ValidationError(MESSAGE_INFORMATION)
    competence = registre.competence_ou_none(proposition.demande.competence)
    if competence is None:
        raise ValidationError(MESSAGE_COMPETENCE_INCONNUE)
    if competence.relecture is not None and not relue:
        raise ValidationError(MESSAGE_RELECTURE)
    choix = proposition.choix
    if choix:
        if not isinstance(valeur, str) or valeur not in {code for code, _ in choix}:
            raise ValidationError(MESSAGE_CHOIX)
        corrigee, retenue, statut = False, valeur, StatutProposition.ACCEPTEE
    else:
        corrigee = valeur is not None and not _egales(valeur, proposition.valeur)
        retenue = valeur if corrigee else proposition.valeur
        statut = StatutProposition.CORRIGEE if corrigee else StatutProposition.ACCEPTEE
    try:
        with transaction.atomic():
            n = Proposition.objects.filter(pk=proposition.pk,
                                           statut=StatutProposition.PROPOSEE).update(
                statut=statut, valeur_retenue=retenue, decidee_le=horloge.maintenant(),
                decidee_par=_utilisateur(utilisateur))
            if not n:
                raise ValidationError("Cette proposition a déjà été traitée.")
            proposition.refresh_from_db()
            if competence.accepter is not None:
                competence.accepter(proposition, utilisateur, retenue)
            tracer("ia_proposition_acceptee", proposition, utilisateur=utilisateur,
                   competence=competence.code, champ=proposition.champ, corrigee=corrigee,
                   objet_type=proposition.objet_type, objet_id=proposition.objet_id)
    except Exception:
        proposition.refresh_from_db()
        raise
    return proposition


def tout_accepter(objet, utilisateur, erreurs: dict | None = None, *,
                  competences=None) -> list[Proposition]:
    """Accepte chaque proposition ouverte de l'objet, chacune dans sa transaction.

    Celles que le métier refuse restent « proposées » ; leurs messages vont dans
    `erreurs` ({pk: [messages]}) si ce dictionnaire est fourni. `competences` : seulement
    celles de ces compétences (codes, ou préfixes terminés par un point). Les
    informations (« Vu » seulement), les propositions à relire (fiches lues par
    l'assistant : jamais créées sans relecture, décision D79) et les valeurs à choisir ne
    sont ni acceptées ni comptées en erreur : elles demandent leur propre geste.
    """
    acceptees = []
    for proposition in list(propositions_de(objet, competences=competences)
                            .filter(information=False)):
        if proposition.a_relire or proposition.choix:
            continue
        try:
            acceptees.append(accepter(proposition, utilisateur))
        except ValidationError as exc:
            if erreurs is not None:
                erreurs[proposition.pk] = list(exc.messages)
    return acceptees


def ignorer(proposition: Proposition, utilisateur) -> Proposition:
    n = Proposition.objects.filter(pk=proposition.pk, statut=StatutProposition.PROPOSEE).update(
        statut=StatutProposition.IGNOREE, decidee_le=horloge.maintenant(),
        decidee_par=_utilisateur(utilisateur))
    proposition.refresh_from_db()
    if not n:
        raise ValidationError("Cette proposition a déjà été traitée.")
    detail = {"information": True} if proposition.information else {}
    tracer("ia_proposition_ignoree", proposition, utilisateur=utilisateur,
           competence=proposition.demande.competence, champ=proposition.champ,
           objet_type=proposition.objet_type, objet_id=proposition.objet_id, **detail)
    return proposition


def marquer_vu(proposition: Proposition, utilisateur) -> Proposition:
    """« Vu » sur une information : même effet qu'« Ignorer » (statut « ignorée »)."""
    return ignorer(proposition, utilisateur)
