"""Boîte de réception relevée par l'assistant (décisions D74 et D75 du 15/11/2026).

Décision de l'utilisateur : « l'assistant ne doit pas être appelé par l'utilisateur, il est
masqué. Le message vocal (une demande de bilan pour 3 patients dans un EHPAD) est transmis
en MP3 dans une pièce jointe e-mail. L'IA parcourt la boîte mail toutes les 2 h, extrait ce
vocal et le transcrit, comprend qu'il y a 3 demandes de bilans, ajoute sur le tableau de
bord « demande 3 bilans à l'EHPAD X », crée la fiche de l'EHPAD, cherche les
renseignements, ajoute le numéro de téléphone qui a laissé le message, ajoute la tâche
« remplir la fiche de l'EHPAD X ». » Et pour le notaire (D91) : « si dans les 7 jours l'IA
ne voit pas de mail de retour, alors courrier ».

Parcours d'un message
---------------------
1. **Relève** (``relever`` ; entretien ``relever_si_du`` toutes les ``intervalle`` minutes,
   bouton « Relever maintenant ») : la boîte (``connecteurs.registre.boite_reception``,
   simulée tant qu'aucune boîte réelle n'est branchée) rend les messages nouveaux ; chacun
   est enregistré UNE fois (``MessageRecu.identifiant`` unique), ses pièces rangées dans le
   dossier des données (``apps.documents.stockage``). La relève n'a pas besoin du modèle.
2. **Tri par règles** (sans modèle) : (a) réponse du notaire d'une déclaration de créance
   envoyée → ``apps.relances.services.noter_reponse_du_notaire`` ; (b) pièce audio →
   message vocal ; (c) image ou PDF → ordonnance possible ; (d) expéditeur connu de la base ;
   (e) e-mail ordinaire. Tout message est ensuite lu par l'assistant, même un e-mail d'un
   inconnu sans pièce jointe (décision D111 du 22/11/2026) ; celui où il ne trouve aucune
   demande est gardé « à trier » et montré un par un sur l'accueil (D110).
3. **Message vocal** : transcription (``registre.transcription``) ; si elle est impossible,
   une tâche « Écouter le message vocal » mène à la page du message (lecteur audio, zone
   pour taper ce qui est dit) ; le texte tapé suit la même voie.
4. **Lecture** par la compétence ``actes.demande_recue`` (file de l'assistant, en arrière-
   plan) ; à son retour (``lecture_terminee``), APPLICATION SANS GESTE : demandes de bilan
   créées (« reçue par l'assistant », reliées au message, annulables d'un toucher), N
   patients non nommés → N demandes « patient à identifier » ; établissement reconnu sans
   ambiguïté → utilisé (message vocal : numéro de l'appelant ajouté à la fiche de
   l'établissement et de la personne connue qui appelle s'il n'y est pas, D125 ; e-mail :
   numéro lu PROPOSÉ dans « À vérifier ») ; inconnu sans homonyme → fiche créée d'office
   (type EHPAD si le message le dit, téléphone de l'appelant) + tâche « Compléter la fiche » ; homonymes →
   fiche à relire (``fiches_proposees``, genre « lieu ») et demandes créées une fois le choix
   fait ; personne qui demande et patients nommés inconnus → fiches à relire (D79).
5. **Pièces image ou PDF** : un seul patient connu et une seule pièce → ordonnance importée
   et rattachée à sa demande (``demandes.importer_ordonnance``) ; sinon « pièces reçues à
   classer », avec « C'est l'ordonnance de… ».

Rien n'est jamais ENVOYÉ. Hors des heures où le modèle répond, le message apparaît tout de
suite sur l'accueil (« en attente de lecture ») et peut être traité à la main. Une erreur
sur un message ne bloque pas les autres (``journaux.noter_incident``, sans contenu) ; le
message passe « à reprendre ».

Journal d'audit et journaux techniques : identifiants et nombres seulement ; jamais une
adresse, un objet, un texte, un nom.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.socle import horloge, journaux, taches
from apps.socle.journal import tracer
from apps.socle.models import Tache
from connecteurs import registre as connecteurs
from connecteurs.base import ConnecteurReelIndisponible, ErreurConnecteur, ErreurReseau
from connecteurs.transcription import ErreurTranscription

from . import services
from .models import (
    ETATS_A_TRAITER,
    DemandeRecue,
    EtatMessage,
    EtatPiece,
    GenreMessage,
    GenrePiece,
    MessageRecu,
    ParametresIA,
    PieceRecue,
    StatutDemande as StatutIA,
)

logger = logging.getLogger("ortho.boite")

CODE_LECTURE = "actes.demande_recue"  # compétence déclarée par apps.actes.ia
EXTENSIONS_AUDIO = frozenset({".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".amr",
                              ".aac", ".3gp"})
# Décision D111 du 22/11/2026 (« Lis tout ») : l'assistant lit TOUS les e-mails, y compris
# celui d'un inconnu sans pièce jointe ; l'ancien filtre par mots (« bilan »,
# « orthophonie »…) est retiré. Il propose, l'utilisateur valide : rien d'autre ne change.
NOTE_ANNULATION = ("Annulée depuis le message reçu : demande lue par erreur par "
                   "l'assistant.")
ERREUR_TRAITEMENT = ("Ce message n'a pas pu être traité (erreur du logiciel) : touchez "
                     "« Reprendre », ou traitez-le à la main.")
DEMANDES_CHOIX_MAX = 30


def _reglage(nom: str, defaut: int) -> int:
    return int(getattr(settings, nom, defaut))


def parametres() -> ParametresIA:
    return ParametresIA.charger()


def _jour(instant):
    return timezone.localtime(instant).date() if instant is not None else horloge.aujourdhui()


def cle_tache_ecoute(message: MessageRecu) -> str:
    return f"boite:message:{message.pk}:ecouter"


def cle_tache_lieu(lieu) -> str:
    return f"boite:lieu:{lieu.pk}:completer"


# --- Relève ----------------------------------------------------------------------------------


@dataclass
class RapportReleve:
    nouveaux: int = 0
    erreurs: int = 0
    message: str = ""
    motif: str = ""   # code court pour l'entretien (« ok », « reseau », « refus »…)
    messages: list = field(default_factory=list)

    def __int__(self) -> int:
        return self.nouveaux


def releve_due(p: ParametresIA | None = None) -> bool:
    p = p or parametres()
    if not p.releve_active:
        return False
    if p.derniere_releve_le is None:
        return True
    return horloge.maintenant() - p.derniere_releve_le >= timedelta(
        minutes=max(1, p.releve_intervalle_minutes))


def _depuis(p: ParametresIA):
    """Date de recherche : la veille de la dernière relève (marge), ou N jours à la
    première relève. Les messages déjà enregistrés sont écartés par leur identifiant."""
    if p.derniere_releve_le is not None:
        return p.derniere_releve_le - timedelta(days=_reglage("BOITE_MARGE_JOURS", 1))
    return horloge.maintenant() - timedelta(days=_reglage("BOITE_PREMIERE_RELEVE_JOURS", 7))


def _noter_releve(**champs) -> None:
    ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE).update(**champs)


def relever(utilisateur=None) -> RapportReleve:
    """Relève la boîte une fois : enregistre les messages nouveaux, puis traite ceux qui
    attendent. Ne lève jamais pour une panne de la boîte (message simple gardé dans les
    réglages). Hors de toute transaction (la boîte et la transcription peuvent être lentes)."""
    p = parametres()
    rapport = RapportReleve()
    connecteur = connecteurs.boite_reception()
    deja_vus = set(MessageRecu.objects.values_list("identifiant", flat=True))
    try:
        lus = connecteur.relever(_depuis(p), deja_vus)
    except (ErreurReseau, ErreurConnecteur, ConnecteurReelIndisponible) as erreur:
        rapport.motif = "reseau" if isinstance(erreur, ErreurReseau) else "refus"
        rapport.message = f"La dernière relève n'a pas abouti : {erreur}"[:300]
        _noter_releve(releve_message=rapport.message)
        logger.info("boite releve issue=%s", rapport.motif)
        return rapport
    for lu in lus:
        if lu.identifiant in deja_vus:
            continue
        try:
            message = enregistrer(lu)
        except Exception as erreur:  # un message illisible n'empêche pas les autres
            rapport.erreurs += 1
            journaux.noter_incident(journaux.ORIGINE_ENTRETIEN, erreur,
                                    chemin="assistant.boite.enregistrer")
            continue
        deja_vus.add(lu.identifiant)
        if message is not None:
            rapport.nouveaux += 1
            rapport.messages.append(message.pk)
    instant = horloge.maintenant()
    rapport.motif = "ok"
    rapport.message = (f"Relevée le {timezone.localtime(instant):%d/%m/%Y à %H h %M} : "
                       f"{rapport.nouveaux} message{'s' if rapport.nouveaux > 1 else ''} "
                       f"nouveau{'x' if rapport.nouveaux > 1 else ''}.")
    _noter_releve(derniere_releve_le=instant, releve_message=rapport.message)
    tracer("boite_relevee", utilisateur=utilisateur, nouveaux=rapport.nouveaux,
           erreurs=rapport.erreurs, simulee=bool(getattr(connecteur, "simule", False)))
    traiter_en_attente(utilisateur=utilisateur)
    logger.info("boite releve nouveaux=%d erreurs=%d", rapport.nouveaux, rapport.erreurs)
    return rapport


def relever_si_du() -> RapportReleve | int:
    """Fonction d'entretien (``settings.ENTRETIEN_FONCTIONS``) : relève si la relève est
    activée et que l'intervalle est passé ; sinon redemande seulement la lecture des
    messages qui attendent l'assistant (il a pu être rallumé)."""
    if releve_due():
        return relever()
    return traiter_en_attente()


relever_si_du.entretien_sans_transaction = True


# --- Enregistrement et tri ------------------------------------------------------------------


def genre_piece(nom: str, type_mime: str, contenu: bytes) -> str:
    from apps.ordonnances.forms import type_de_fichier

    if (type_mime or "").startswith("audio/") or Path(nom or "").suffix.lower() in \
            EXTENSIONS_AUDIO:
        return GenrePiece.AUDIO
    trouve = type_de_fichier((contenu or b"")[:16])
    if trouve is not None:
        return GenrePiece.PDF if trouve[1] == "application/pdf" else GenrePiece.IMAGE
    return GenrePiece.AUTRE


def _ranger_piece(message: MessageRecu, piece) -> PieceRecue:
    from apps.documents import stockage
    from apps.documents.models import TypeDocument

    jour = _jour(message.recu_le)
    document = stockage.ranger(piece.contenu, type=TypeDocument.AUTRE,
                               nom=f"recu-{jour:%Y-%m-%d}-{piece.nom}")
    genre = genre_piece(piece.nom, piece.type_mime, piece.contenu)
    return PieceRecue.objects.create(
        message=message, nom=piece.nom[:150], type_mime=piece.type_mime[:100], genre=genre,
        taille=len(piece.contenu), document=document,
        etat=EtatPiece.A_CLASSER if genre in (GenrePiece.IMAGE, GenrePiece.PDF)
        else EtatPiece.CLASSEE)


def enregistrer(lu) -> MessageRecu | None:
    """Enregistre un message relevé et ses pièces, une seule fois (None s'il l'est déjà)."""
    if MessageRecu.objects.filter(identifiant=lu.identifiant).exists():
        return None
    with transaction.atomic():
        message = MessageRecu.objects.create(
            identifiant=lu.identifiant[:255], expediteur_nom=lu.expediteur_nom[:200],
            expediteur_adresse=lu.expediteur_adresse[:254], objet=lu.objet[:300],
            recu_le=lu.date or horloge.maintenant(), releve_le=horloge.maintenant(),
            texte=lu.texte, pieces_ecartees=list(lu.pieces_ecartees)[:20])
        for piece in lu.pieces:
            _ranger_piece(message, piece)
        message.genre = trier(message)
        message.save(update_fields=["genre"])
        tracer("boite_message_recu", message, genre=message.genre,
               pieces=len(lu.pieces), ecartees=len(lu.pieces_ecartees))
    return message


def declarations_du_notaire(message: MessageRecu) -> list:
    """Déclarations de créance envoyées à cet expéditeur (notaire), sans réponse notée,
    parties avant le message."""
    from apps.relances.models import DeclarationCreance, StatutRelance

    if not message.expediteur_adresse:
        return []
    return list(DeclarationCreance.objects.filter(
        statut=StatutRelance.ENVOYEE, reponse_recue_le__isnull=True,
        notaire__email__iexact=message.expediteur_adresse,
        envoyee_le__lte=message.recu_le).order_by("pk"))


def expediteur_connu(message: MessageRecu) -> bool:
    from apps.referentiels.models import Contact, Lieu

    adresse = message.expediteur_adresse
    if not adresse:
        return False
    return (Contact.objects.actifs().filter(email__iexact=adresse).exists()
            or Lieu.objects.actifs().filter(Q(email__iexact=adresse)
                                            | Q(email_facturation__iexact=adresse)).exists())


def trier(message: MessageRecu) -> str:
    """Règles simples, sans modèle (voir l'en-tête du module)."""
    if declarations_du_notaire(message):
        return GenreMessage.NOTAIRE
    genres = set(message.pieces.values_list("genre", flat=True))
    if GenrePiece.AUDIO in genres:
        return GenreMessage.VOCAL
    if genres & {GenrePiece.IMAGE, GenrePiece.PDF}:
        return GenreMessage.ORDONNANCE
    if expediteur_connu(message):
        return GenreMessage.CONNU
    return GenreMessage.ORDINAIRE


# --- Traitement ------------------------------------------------------------------------------


def _changer(message: MessageRecu, **champs) -> None:
    for nom, valeur in champs.items():
        setattr(message, nom, valeur)
    message.save(update_fields=list(champs))


def traiter(message: MessageRecu, utilisateur=None) -> MessageRecu:
    """Traite un message enregistré ; une erreur le met « à reprendre » sans rien lever.
    La transcription (lente) se fait hors transaction ; les écritures, dans une seule."""
    message.refresh_from_db()
    try:
        transcrit = None
        if message.genre == GenreMessage.VOCAL and not message.transcription:
            transcrit = _transcrire_fichier(message)
        with transaction.atomic():
            _traiter(message, utilisateur, transcrit)
    except Exception as erreur:
        journaux.noter_incident(journaux.ORIGINE_ENTRETIEN, erreur,
                                chemin="assistant.boite.traiter")
        MessageRecu.objects.filter(pk=message.pk).update(etat=EtatMessage.A_REPRENDRE,
                                                         erreur=ERREUR_TRAITEMENT[:200])
        logger.warning("boite message=%s a reprendre (%s)", message.pk, type(erreur).__name__)
    message.refresh_from_db()
    return message


def _traiter(message: MessageRecu, utilisateur, transcrit: tuple[str, str] | None) -> None:
    if message.genre == GenreMessage.NOTAIRE:
        _noter_notaire(message, utilisateur)
        return
    if message.genre == GenreMessage.VOCAL and not message.transcription:
        if not _noter_transcription(message, transcrit or ("", ""), utilisateur):
            return
    demander_lecture(message, utilisateur)  # tout e-mail est lu (D111)


def _noter_notaire(message: MessageRecu, utilisateur) -> None:
    from apps.relances import services as relances

    jour = min(_jour(message.recu_le), horloge.aujourdhui())
    notees = 0
    for declaration in declarations_du_notaire(message):
        relances.noter_reponse_du_notaire(declaration, date=jour, utilisateur=utilisateur)
        notees += 1
    _changer(message, etat=EtatMessage.TRAITE, erreur="",
             resume=("Réponse du notaire notée : le courrier postal de la déclaration de "
                     "créance n'est plus proposé." if notees else
                     "Réponse du notaire : déjà notée."))
    tracer("boite_reponse_notaire", message, declarations=notees)


def _transcrire_fichier(message: MessageRecu) -> tuple[str, str]:
    """(texte, raison de l'échec) pour le premier fichier audio du message. Aucune écriture
    en base : appelé hors transaction (un vrai moteur peut prendre du temps)."""
    from apps.documents import stockage

    piece = message.pieces.filter(genre=GenrePiece.AUDIO).order_by("pk").first()
    raison = "Aucun moteur de transcription n'est installé."
    if piece is None:
        return "", raison
    try:
        contenu = stockage.ouvrir(piece.document).read_bytes()
        return connecteurs.transcription().transcrire(contenu, piece.nom) or "", ""
    except (ErreurTranscription, stockage.DocumentAltere) as erreur:
        return "", str(erreur) or raison


def _noter_transcription(message: MessageRecu, transcrit: tuple[str, str],
                         utilisateur) -> bool:
    """Garde la transcription ; sans elle, tâche « Écouter le message vocal »."""
    texte, raison = transcrit
    raison = raison or "Aucun moteur de transcription n'est installé."
    if texte.strip():
        _changer(message, transcription=texte.strip(), transcription_tapee=False)
        tracer("boite_vocal_transcrit", message, longueur=len(texte))
        return True
    jour = timezone.localtime(message.recu_le)
    taches.ouvrir(Tache.Type.LIBRE,
                  f"Écouter le message vocal reçu le {jour:%d/%m/%Y à %H h %M} et taper ce "
                  "qui est dit", cle=cle_tache_ecoute(message), objet=message,
                  url_cible=reverse("assistant:message", args=[message.pk]),
                  utilisateur=utilisateur)
    _changer(message, etat=EtatMessage.A_ECOUTER, erreur="",
             resume=f"Message vocal à écouter : {raison}"[:300])
    return False


def demander_lecture(message: MessageRecu, utilisateur=None) -> MessageRecu:
    """Met le message dans la file de l'assistant (rien si l'assistant est éteint : le
    message attend, visible sur l'accueil, et peut être traité à la main)."""
    demande = services.demander(CODE_LECTURE, objet=message,
                                entree={"recu_le": _jour(message.recu_le).isoformat()},
                                utilisateur=utilisateur, cle=f"{CODE_LECTURE}:{message.pk}")
    _changer(message, demande_ia=demande, etat=EtatMessage.EN_LECTURE, erreur="",
             resume=("En attente de lecture par l'assistant." if demande is not None else
                     "L'assistant est éteint : le message attend sa lecture (ou traitez-le "
                     "à la main)."))
    return message


def _lecture_a_redemander(message: MessageRecu) -> bool:
    demande = message.demande_ia
    return demande is None or demande.statut == StatutIA.ANNULEE


def traiter_en_attente(utilisateur=None) -> int:
    """Traite les messages tout juste enregistrés et redemande la lecture de ceux qui
    l'attendent sans demande en file (assistant éteint au moment de la relève)."""
    n = 0
    for message in list(MessageRecu.objects.filter(etat=EtatMessage.RECU).order_by("pk")):
        traiter(message, utilisateur)
        n += 1
    if services.actif():
        for message in list(MessageRecu.objects.filter(etat=EtatMessage.EN_LECTURE)
                            .select_related("demande_ia").order_by("pk")):
            if _lecture_a_redemander(message):
                try:
                    demander_lecture(message, utilisateur)
                    n += 1
                except Exception as erreur:
                    journaux.noter_incident(journaux.ORIGINE_ENTRETIEN, erreur,
                                            chemin="assistant.boite.demander_lecture")
    return n


# --- Retour de l'assistant : application sans geste --------------------------------------------


def lecture_terminee(demande_ia) -> None:
    """Fonction ``apres`` de la compétence ``actes.demande_recue`` : applique la lecture
    (garde-fous de ``apps.actes.ia.lire_message_recu``) au message. Une erreur le met « à
    reprendre » (incident noté, sans contenu) sans casser le traitement de la file."""
    from apps.actes import ia as actes_ia

    message = MessageRecu.objects.filter(pk=demande_ia.objet_id).first() \
        if demande_ia.objet_type == MessageRecu._meta.label_lower else None
    if message is None or message.demande_ia_id != demande_ia.pk \
            or message.etat != EtatMessage.EN_LECTURE:
        return
    donnees = (demande_ia.resultat or {}).get("donnees")
    try:
        with transaction.atomic():
            lecture = actes_ia.lire_message_recu(donnees, message.texte_a_lire)
            appliquer_lecture(message, lecture)
    except Exception as erreur:
        journaux.noter_incident(journaux.ORIGINE_TRAVAILLEUR, erreur,
                                chemin="assistant.boite.lecture_terminee")
        MessageRecu.objects.filter(pk=message.pk).update(etat=EtatMessage.A_REPRENDRE,
                                                         erreur=ERREUR_TRAITEMENT[:200])


def _lieux_de_l_expediteur(message: MessageRecu) -> list:
    from apps.referentiels.models import ContactLieu, Lieu

    adresse = message.expediteur_adresse
    if not adresse or message.est_vocal:
        return []
    lieux = list(Lieu.objects.actifs().filter(Q(email__iexact=adresse)
                                              | Q(email_facturation__iexact=adresse)))
    if not lieux:
        liens = ContactLieu.objects.filter(
            contact__email__iexact=adresse, contact__archive_le__isnull=True,
            archive_le__isnull=True, lieu__archive_le__isnull=True).select_related("lieu")
        lieux = list({lien.lieu_id: lien.lieu for lien in liens}.values())
    return lieux


def numero_comparable(telephone: str) -> str:
    """Chiffres d'un numéro, forme nationale (« +33 6… », « 0033 6… » → « 06… ») : deux
    écritures du même numéro donnent la même valeur."""
    from apps.referentiels.normalisation import telephone_comparable

    return telephone_comparable(telephone)


def _lieux_du_telephone(telephone: str) -> list:
    """Établissements actifs qui portent ce numéro : numéro principal ou l'un de leurs
    « Autres numéros » (décision D124)."""
    from apps.referentiels.telephones import lieux_du_numero

    if len(numero_comparable(telephone)) != 10:
        return []
    return lieux_du_numero(telephone)


def _note_vocal(message: MessageRecu) -> str:
    return f"message vocal du {_jour(message.recu_le):%d/%m/%Y}"


def apprendre_numero(message: MessageRecu, fiche, utilisateur=None):
    """Décision D125 du 22/11/2026 (« si tu peux en ajouter ») : le numéro de l'appelant
    d'un message vocal (une donnée du message) est AJOUTÉ d'office à la fiche déjà connue
    (établissement ou personne) s'il n'y est pas : numéro principal si la fiche n'en a
    aucun, sinon dans « Autres numéros » avec la note « message vocal du JJ/MM/AAAA ». Le
    numéro reste aussi noté sur la demande. Journal sans le numéro. Rend l'ajout, ou None
    quand rien ne change."""
    from apps.referentiels import telephones

    numero = (message.telephone or "").strip()
    if fiche is None or not message.est_vocal or not numero:
        return None
    return telephones.apprendre(fiche, numero, note=_note_vocal(message),
                                regle=telephones.SI_AUCUN, utilisateur=utilisateur,
                                source="boite", message=message.pk)


def _phrase_numero(ajout, qui: str) -> str:
    ou = "comme numéro principal" if ajout.principal else "dans « Autres numéros »"
    return f"numéro de l'appelant ajouté à la fiche {qui} ({ou})"


def _noter_numeros_appris(message: MessageRecu, lieu, contact, utilisateur=None,
                          lieu_cree: bool = False) -> list[str]:
    """Message vocal : numéro de l'appelant ajouté à l'établissement connu et à la personne
    connue qui appelle (D125). Rend les phrases ajoutées au résumé du message."""
    phrases = []
    if lieu is not None and not lieu_cree:
        ajout = apprendre_numero(message, lieu, utilisateur)
        if ajout is not None:
            phrases.append(_phrase_numero(ajout, "de l'établissement"))
    if contact is not None:
        ajout = apprendre_numero(message, contact, utilisateur)
        if ajout is not None:
            phrases.append(_phrase_numero(ajout, "de la personne qui appelle"))
    if phrases:
        message.refresh_from_db(fields=["resume"])
        _changer(message, resume=" ; ".join([message.resume, *phrases])[:300])
    return phrases


def proposer_numero_lu(message: MessageRecu, lecture: dict, lieu, contact,
                       utilisateur=None) -> list:
    """Décision D125 : un numéro LU par l'assistant dans un e-mail (signature, corps) ne
    s'écrit jamais tout seul. Il devient une proposition « Ajouter le … à la fiche de … ? »
    (« À vérifier »), sur la fiche de l'expéditeur connu (la personne, sinon son
    établissement). Écarté s'il ne figure pas tel quel dans le texte du message."""
    from apps.referentiels import telephones

    numero = (lecture or {}).get("telephone") or ""
    if message.est_vocal or not numero:
        return []
    fiche = contact if contact is not None else lieu
    if fiche is None:
        return []
    jour = f"{_jour(message.recu_le):%d/%m/%Y}"
    proposition = telephones.proposer_numero(
        fiche, numero, texte=message.texte_a_lire, note=f"e-mail du {jour}",
        explication=f"Lu dans l'e-mail reçu le {jour} (signature ou corps du message).",
        origine=message.demande_ia, message=message, utilisateur=utilisateur)
    return [proposition] if proposition is not None else []


def _contact_de_l_expediteur(message: MessageRecu):
    from apps.referentiels.models import Contact

    if not message.expediteur_adresse or message.est_vocal:
        return None
    trouves = list(Contact.objects.actifs().filter(
        email__iexact=message.expediteur_adresse)[:2])
    return trouves[0] if len(trouves) == 1 else None


def resoudre_lieu(message: MessageRecu, lecture: dict):
    """(lieu sûr, candidats). Sûr : même nom sans accents ni casse (ou mêmes mots
    distinctifs) et un seul ; sinon l'établissement de l'expéditeur (e-mail) ou du numéro à
    rappeler, s'il est unique et compatible avec le nom lu. Candidats : fiches au nom proche
    (à relire). Ni l'un ni l'autre avec un nom lu : établissement inconnu (à créer)."""
    from apps.actes import ia as actes_ia
    from apps.referentiels.fiches_proposees import mots_du_lieu
    from apps.referentiels.normalisation import cle

    nom = lecture.get("etablissement") or ""
    connus = _lieux_de_l_expediteur(message)
    if len(connus) != 1:
        connus = _lieux_du_telephone(lecture.get("telephone") or "")
    connu = connus[0] if len(connus) == 1 else None
    if not nom or lecture.get("domicile"):
        return connu, []
    lieux = [l for l in actes_ia.lieux_actifs() if l.type != "domicile"]
    exacts = [l for l in lieux if cle(nom) in (cle(l.nom_affichage), cle(l.nom_simple))]
    if not exacts and mots_du_lieu(nom):
        exacts = [l for l in lieux if mots_du_lieu(l.nom_affichage) == mots_du_lieu(nom)
                  or (l.nom_simple and mots_du_lieu(l.nom_simple) == mots_du_lieu(nom))]
    if len(exacts) == 1:
        return exacts[0], []
    _, candidats = actes_ia.rapprocher_lieu(nom, lieux)
    candidats = list(dict.fromkeys([*exacts, *candidats]))
    if connu is not None and (not candidats or connu in candidats):
        return connu, []
    return None, candidats


def _proposer_lieu(message: MessageRecu, lecture: dict, utilisateur) -> None:
    from apps.referentiels import fiches_proposees as fiches

    fiches.proposer(
        "lieu", {"nom": lecture.get("etablissement") or "", "type": lecture.get("type_lieu"),
                 "telephone": lecture.get("telephone") or ""},
        objet=message, cibles={"message": message.pk}, role="lieu",
        libelle="Fiche à relire : établissement",
        explication=("Établissement lu dans un message reçu : des fiches portent un nom "
                     "proche. Choisissez la bonne, ou créez la fiche ; les demandes de bilan "
                     "seront créées ensuite."),
        origine=message.demande_ia, utilisateur=utilisateur)


def creer_lieu(message: MessageRecu, lecture: dict, utilisateur=None):
    """Fiche créée d'office : nom lu, type EHPAD si le message le dit (sinon « autre »),
    téléphone de l'appelant ; puis tâche « Compléter la fiche »."""
    from apps.referentiels.models import Lieu, TypeLieu

    type_ = TypeLieu.EHPAD if lecture.get("type_lieu") == TypeLieu.EHPAD else TypeLieu.AUTRE
    lieu = Lieu(nom_affichage=(lecture.get("etablissement") or "")[:200], type=type_,
                telephone=(lecture.get("telephone") or "")[:30])
    lieu.full_clean()
    lieu.save()
    tracer("creation", lieu, utilisateur=utilisateur, source="boite", message=message.pk)
    return lieu


def _renseignements(lieu) -> dict:
    trouves = connecteurs.recherche_etablissement().rechercher_etablissement(
        lieu.nom_affichage, lieu.ville or "")
    if trouves is None or trouves.vide:
        return {}
    return {k: v for k, v in asdict(trouves).items() if v}


def _texte_renseignements(renseignements: dict) -> str:
    morceaux = []
    adresse = " ".join(x for x in (renseignements.get("adresse"), renseignements.get(
        "code_postal"), renseignements.get("ville")) if x)
    for valeur in (adresse, renseignements.get("telephone"), renseignements.get("email")):
        if valeur:
            morceaux.append(valeur)
    return " ; ".join(morceaux)


def ouvrir_tache_lieu(message: MessageRecu, lieu, utilisateur=None) -> Tache:
    """Tâche « Compléter la fiche de <nom> » (ouvre la fiche). Les renseignements trouvés
    sont PROPOSÉS (dans la tâche et sur la page du message), jamais écrits d'office."""
    renseignements = _renseignements(lieu)
    if renseignements:
        _changer(message, renseignements=renseignements)
    libelle = (f"Compléter la fiche de {lieu.nom_affichage} : e-mail, contact, adresse, "
               "kilomètres, mode de facturation")
    if renseignements:
        libelle += f". Trouvé (à vérifier) : {_texte_renseignements(renseignements)}"
    return taches.ouvrir(Tache.Type.COORDONNEES_MANQUANTES, libelle[:300],
                         cle=cle_tache_lieu(lieu), objet=lieu,
                         url_cible=reverse("referentiels:lieu", args=[lieu.pk]),
                         utilisateur=utilisateur)


def appliquer_lecture(message: MessageRecu, lecture: dict, utilisateur=None) -> None:
    """Applique une lecture vérifiée (voir l'en-tête du module) ; dans une transaction."""
    _changer(message, lecture=lecture, telephone=(lecture.get("telephone") or "")[:30],
             nombre_bilans=lecture.get("nombre_total") or None, erreur="")
    if not lecture.get("demande"):
        _changer(message, etat=EtatMessage.A_TRIER,
                 resume="L'assistant n'y a pas trouvé de demande de bilan : gardé à trier.")
        if message.pieces.filter(etat=EtatPiece.A_CLASSER).exists():
            _changer(message, resume="Pas de demande de bilan lue ; pièces jointes à classer.")
        lieux = _lieux_de_l_expediteur(message)
        proposer_numero_lu(message, lecture, lieux[0] if len(lieux) == 1 else None,
                           _contact_de_l_expediteur(message), utilisateur)
        tracer("boite_message_lu", message, demandes=0)
        return
    lieu, candidats = resoudre_lieu(message, lecture)
    if lieu is None and candidats:
        _proposer_lieu(message, lecture, utilisateur)
        _changer(message, etat=EtatMessage.LIEU_A_CHOISIR,
                 resume=(f"Établissement à choisir : {len(candidats)} fiche"
                         f"{'s' if len(candidats) > 1 else ''} au nom proche. Les demandes "
                         "seront créées une fois le choix fait."))
        tracer("boite_message_lu", message, demandes=0, lieu_a_choisir=len(candidats))
        return
    cree = False
    if lieu is None and lecture.get("etablissement") and not lecture.get("domicile"):
        lieu = creer_lieu(message, lecture, utilisateur)
        cree = True
    _changer(message, lieu=lieu, lieu_cree=cree)
    if cree:
        ouvrir_tache_lieu(message, lieu, utilisateur)
    creer_demandes(message, lecture, lieu, utilisateur)
    _apres_demandes(message, lecture, lieu, utilisateur, lieu_cree=cree)


def _apres_demandes(message: MessageRecu, lecture: dict, lieu, utilisateur,
                    lieu_cree: bool) -> list[str]:
    """Numéro de l'appelant (message vocal) ajouté aux fiches connues ; numéro lu dans un
    e-mail proposé (D125)."""
    contact = _demandeur_connu(message, lecture, lieu)
    if message.est_vocal:
        return _noter_numeros_appris(message, lieu, contact, utilisateur, lieu_cree=lieu_cree)
    proposer_numero_lu(message, lecture, None if lieu_cree else lieu, contact, utilisateur)
    return []


def _demande_ouverte_du_patient(patient):
    from apps.actes.models import Demande, StatutDemande

    return (Demande.objects.filter(patient=patient, statut__in=(StatutDemande.A_PLANIFIER,
                                                                 StatutDemande.PLANIFIEE))
            .order_by("date", "pk").first())


def _demandeur_connu(message: MessageRecu, lecture: dict, lieu):
    from apps.actes import ia as actes_ia
    from apps.actes.forms import demandeurs_possibles
    from apps.referentiels.models import Contact

    if lecture.get("demandeur_lu"):
        trouve = actes_ia.rapprocher_demandeur(lecture["demandeur_lu"],
                                               list(demandeurs_possibles(lieu)[:200]))
        if trouve is not None:
            return trouve
    if message.expediteur_adresse and not message.est_vocal:
        par_adresse = list(Contact.objects.actifs().filter(
            email__iexact=message.expediteur_adresse)[:2])
        if len(par_adresse) == 1:
            return par_adresse[0]
    if message.est_vocal and lecture.get("telephone"):
        # La personne qui appelle, reconnue par son numéro (l'un de ceux de sa fiche, D124).
        from apps.referentiels.telephones import contacts_du_numero

        par_numero = contacts_du_numero(lecture["telephone"])
        if len(par_numero) == 1:
            return par_numero[0]
    return None


def _note(message: MessageRecu, lecture: dict) -> str:
    origine = "message vocal" if message.est_vocal else "e-mail"
    note = (f"Demande reçue par l'assistant ({origine} du {_jour(message.recu_le):%d/%m/%Y}, "
            f"message n°{message.pk}).")
    if lecture.get("telephone"):
        note += f" Numéro à rappeler : {lecture['telephone']}."
    if lecture.get("demandeur_lu"):
        fonction = lecture.get("fonction")
        note += f" Demandeur indiqué : {lecture['demandeur_lu']}"
        note += f" ({fonction})." if fonction else "."
    return note


def creer_demandes(message: MessageRecu, lecture: dict, lieu, utilisateur=None) -> list:
    """Crée les demandes du message (sans geste) : une par patient nommé (retrouvé, ou
    « patient à identifier » avec une fiche à relire), plus une « patient à identifier »
    par bilan demandé sans nom. Une demande déjà ouverte pour un patient retrouvé est
    reprise, pas doublée. Rien n'est envoyé."""
    from apps.actes import demandes as dem
    from apps.actes import ia as actes_ia
    from apps.actes.forms import TYPES_DEMANDEUR, nomenclature_habituelle
    from apps.actes.models import CanalDemande, Nomenclature
    from apps.referentiels import fiches_proposees as fiches
    from apps.referentiels.models import TypeContact

    canal = CanalDemande.REPONDEUR if message.est_vocal else CanalDemande.EMAIL
    jour = _jour(message.recu_le)
    motif = lecture.get("motif") or dem.parametres().motif_par_defaut
    nomenclature = None
    pk = nomenclature_habituelle(lieu)
    if pk is not None:
        nomenclature = Nomenclature.objects.filter(pk=pk).first()
    demandeur = _demandeur_connu(message, lecture, lieu)
    note = _note(message, lecture)
    total = int(lecture.get("nombre_total") or 0)
    patients_lus = list(lecture.get("patients") or [])
    total = max(total, len(patients_lus)) or 1
    liens: list[DemandeRecue] = []
    creees: list = []

    def lier(demande, rang, existante=False):
        lien, _ = DemandeRecue.objects.get_or_create(
            message=message, demande_pk=demande.pk,
            defaults={"rang": rang, "existante": existante})
        liens.append(lien)

    rang = 0
    for lu in patients_lus:
        rang += 1
        nom, prenom = lu.get("nom") or "", lu.get("prenom") or ""
        naissance = actes_ia._naissance(lu.get("naissance"), jour) if lu.get("naissance") else None
        trouves, ou = actes_ia.rapprocher_patient(nom, prenom, naissance,
                                                  [lieu] if lieu is not None else None)
        patient = trouves[0] if len(trouves) == 1 and ou in ("lieu", "base") else None
        if patient is not None:
            existante = _demande_ouverte_du_patient(patient)
            if existante is not None:
                lier(existante, rang, existante=True)
                continue
        demande = dem.creer_demande(
            date=jour, canal=canal, motif=motif, patient=patient,
            nom_patient_libre=f"{nom.upper()} {prenom}".strip(), lieu=lieu,
            demandeur=demandeur, nomenclature_prevue=nomenclature, note=note,
            utilisateur=utilisateur)
        creees.append(demande)
        lier(demande, rang)
        if patient is None:
            fiches.proposer(
                "patient", {"nom": nom, "prenom": prenom,
                            "date_naissance": naissance.isoformat() if naissance else ""},
                objet=demande, cibles={"lieu": demande.lieu_id, "demande": demande.pk},
                role="patient", libelle="Fiche à relire : patient",
                explication=("Patient nommé dans un message reçu, absent du logiciel ou à "
                             "départager : la demande est créée « patient à identifier » ; "
                             "une fois la fiche créée ou choisie, elle devient le patient de "
                             "la demande."),
                origine=message.demande_ia, utilisateur=utilisateur)
    sans_nom = total - len(patients_lus)
    for numero in range(1, sans_nom + 1):
        rang += 1
        libre = ("Patient à identifier" if sans_nom == 1
                 else f"Patient à identifier ({numero} sur {sans_nom})")
        demande = dem.creer_demande(
            date=jour, canal=canal, motif=motif, nom_patient_libre=libre, lieu=lieu,
            demandeur=demandeur, nomenclature_prevue=nomenclature, note=note,
            utilisateur=utilisateur)
        creees.append(demande)
        lier(demande, rang)
    if demandeur is None and lecture.get("demandeur_nom"):
        type_ = lecture.get("demandeur_type")
        if type_ not in {v for v, _ in TYPES_DEMANDEUR}:
            type_ = TypeContact.AUTRE
        valeurs = {"type": type_, "nom": lecture["demandeur_nom"],
                   "prenom": lecture.get("demandeur_prenom") or ""}
        telephone = lecture.get("telephone") or ""
        if telephone:
            from apps.referentiels.telephones import SorteNumero, sorte_selon_numero

            portable = sorte_selon_numero(telephone) == SorteNumero.PORTABLE
            valeurs["telephone_portable" if portable else "telephone_fixe"] = telephone
        if message.expediteur_adresse and not message.est_vocal:
            valeurs["email"] = message.expediteur_adresse
        fiches.proposer(
            "contact", valeurs, objet=message,
            cibles={"lieu": lieu.pk if lieu is not None else None, "message": message.pk},
            role="demandeur", libelle="Fiche à relire : personne qui demande",
            explication=("Personne qui demande les bilans, absente du logiciel : vérifiez sa "
                         "fiche avant de la créer ; elle sera rattachée à l'établissement et "
                         "deviendra le demandeur des demandes de ce message."),
            origine=message.demande_ia, utilisateur=utilisateur)
    nombre = len(liens)
    morceaux = [f"{nombre} demande{'s' if nombre > 1 else ''} de bilan"]
    if len(creees) != nombre:
        morceaux.append(f"dont {nombre - len(creees)} déjà enregistrée"
                        f"{'s' if nombre - len(creees) > 1 else ''}")
    resume = " ".join(morceaux) + (" créée" + ("s" if len(creees) > 1 else "")
                                   if creees else "")
    if lieu is not None:
        resume += f" — {lieu}"
    if message.lieu_cree:
        resume += " (fiche de l'établissement créée, à compléter)"
    _changer(message, etat=EtatMessage.TRAITE, resume=resume[:300])
    tracer("boite_demandes_creees", message, demandes=[l.demande_pk for l in liens],
           creees=len(creees), lieu=lieu.pk if lieu is not None else None,
           lieu_cree=message.lieu_cree)
    importer_pieces(message, utilisateur)
    return creees


def demandes_du_message(message: MessageRecu) -> list:
    """Demandes de bilan liées au message, dans l'ordre (annulées comprises)."""
    from apps.actes.models import Demande

    liens = list(message.demandes_recues.order_by("rang", "pk"))
    par_pk = {d.pk: d for d in Demande.objects.filter(
        pk__in=[l.demande_pk for l in liens]).select_related("patient", "lieu", "demandeur")}
    resultat = []
    for lien in liens:
        demande = par_pk.get(lien.demande_pk)
        if demande is not None:
            demande.lien_message = lien
            resultat.append(demande)
    return resultat


def importer_pieces(message: MessageRecu, utilisateur=None) -> int:
    """Un seul patient connu et une seule pièce image ou PDF : l'ordonnance est importée et
    rattachée à sa demande. Sinon les pièces restent « à classer »."""
    from apps.actes import demandes as dem
    from apps.documents import stockage
    from apps.ordonnances.forms import type_de_fichier

    pieces = list(message.pieces.filter(etat=EtatPiece.A_CLASSER).order_by("pk"))
    demandes = demandes_du_message(message)
    if len(pieces) != 1 or len(demandes) != 1:
        return 0
    demande = demandes[0]
    if demande.patient_id is None or demande.ordonnance_id is not None or not demande.ouverte:
        return 0
    piece = pieces[0]
    contenu = stockage.ouvrir(piece.document).read_bytes()
    trouve = type_de_fichier(contenu[:16])
    if trouve is None:
        return 0
    ordonnance = dem.importer_ordonnance(demande, contenu, extension=trouve[0],
                                         utilisateur=utilisateur)
    _changer(piece, etat=EtatPiece.CLASSEE, ordonnance_pk=ordonnance.pk)
    tracer("boite_ordonnance_importee", message, piece=piece.pk, demande=demande.pk,
           ordonnance=ordonnance.pk)
    return 1


# --- Suite d'une fiche relue (appelée par apps.referentiels.fiches_proposees) ----------------


def fiche_relue(message_pk, genre: str, objet, utilisateur, cree: bool) -> list[str]:
    """Une fiche lue dans un message vient d'être créée ou choisie : établissement →
    demandes créées pour lui ; personne qui demande → demandeur des demandes ouvertes du
    message qui n'en ont pas. Rend les phrases à afficher."""
    message = MessageRecu.objects.filter(pk=message_pk).first()
    if message is None:
        return []
    if genre == "lieu":
        if message.etat != EtatMessage.LIEU_A_CHOISIR or not message.lecture:
            return []
        _changer(message, lieu=objet, lieu_cree=cree)
        if cree:
            ouvrir_tache_lieu(message, objet, utilisateur)
        creees = creer_demandes(message, message.lecture, objet, utilisateur)
        phrases = []
        n = len(creees)
        if n:
            phrases.append(f"{n} demande{'s' if n > 1 else ''} de bilan créée"
                           f"{'s' if n > 1 else ''} d'après le message reçu")
        phrases += _apres_demandes(message, message.lecture, objet, utilisateur, lieu_cree=cree)
        return phrases
    if genre == "contact":
        poses = 0
        for demande in demandes_du_message(message):
            if demande.ouverte and demande.demandeur_id is None:
                demande.demandeur = objet
                demande.save(update_fields=["demandeur", "modifie_le"])
                tracer("demande_demandeur", demande, utilisateur=utilisateur,
                       contact=objet.pk, source="boite")
                poses += 1
        phrases = [f"demandeur de {poses} demande{'s' if poses > 1 else ''} de bilan"] \
            if poses else []
        if not cree and message.est_vocal:
            # Personne déjà connue choisie à la relecture : le numéro de l'appelant est
            # ajouté à sa fiche s'il n'y est pas (D125).
            ajout = apprendre_numero(message, objet, utilisateur)
            if ajout is not None:
                phrases.append(_phrase_numero(ajout, "de la personne qui appelle"))
        elif not cree and message.lecture:
            proposer_numero_lu(message, message.lecture, None, objet, utilisateur)
        return phrases
    return []


# --- Gestes de l'utilisateur ---------------------------------------------------------------


class GesteRefuse(ValueError):
    """Geste impossible sur ce message (message simple, affichable)."""


def saisir_transcription(message: MessageRecu, texte: str, utilisateur) -> MessageRecu:
    """Le texte tapé en écoutant le message vocal suit la même voie qu'une transcription."""
    texte = (texte or "").replace("\r\n", "\n").strip()
    if not texte:
        raise GesteRefuse("Tapez ce qui est dit dans le message.")
    if len(texte) > 6000:
        raise GesteRefuse("Texte trop long : 6000 caractères au plus.")
    with transaction.atomic():
        message = MessageRecu.objects.select_for_update().get(pk=message.pk)
        if not message.est_vocal or message.etat not in (EtatMessage.A_ECOUTER,
                                                         EtatMessage.A_REPRENDRE,
                                                         EtatMessage.EN_LECTURE):
            raise GesteRefuse("Ce message n'attend pas de transcription.")
        _changer(message, transcription=texte, transcription_tapee=True)
        taches.clore(cle_tache_ecoute(message), utilisateur=utilisateur)
        tracer("boite_vocal_tape", message, utilisateur=utilisateur, longueur=len(texte))
        demander_lecture(message, utilisateur)
    return message


def annuler_demandes(message: MessageRecu, utilisateur, demande_pk: int | None = None) -> int:
    """Annule (on archive, on ne supprime pas) les demandes CRÉÉES d'après le message (ou
    l'une d'elles) ; une demande retrouvée, déjà enregistrée avant le message, ne bouge pas.
    Tout annulé : la fiche d'établissement créée d'office est archivée si rien d'autre ne
    s'y rattache, et sa tâche close. Rend le nombre de demandes annulées."""
    from apps.actes import demandes as dem
    from apps.actes.models import Demande
    from apps.referentiels import fiches_proposees as fiches

    annulees = 0
    with transaction.atomic():
        for demande in demandes_du_message(message):
            if demande_pk is not None and demande.pk != demande_pk:
                continue
            if demande.lien_message.existante or not demande.ouverte:
                continue
            dem.annuler(demande, NOTE_ANNULATION, utilisateur=utilisateur)
            fiches.retirer(demande, "patient", utilisateur=utilisateur)
            annulees += 1
        restantes = [d for d in demandes_du_message(message)
                     if d.ouverte and not d.lien_message.existante]
        if annulees and not restantes:
            fiches.retirer(message, "demandeur", utilisateur=utilisateur)
            lieu = message.lieu
            if message.lieu_cree and lieu is not None and lieu.archive_le is None \
                    and not lieu.patients.exists() \
                    and not Demande.objects.filter(lieu=lieu).exclude(
                        pk__in=[l.demande_pk for l in message.demandes_recues.all()]).exists() \
                    and not lieu.visites.exists():
                lieu.archiver()
                tracer("archivage", lieu, utilisateur=utilisateur, source="boite")
                taches.clore(cle_tache_lieu(lieu), statut=Tache.Statut.ANNULEE,
                             utilisateur=utilisateur)
            _changer(message, resume="Demandes annulées : lues par erreur.",
                     vu_le=horloge.maintenant())
        if annulees:
            tracer("boite_demandes_annulees", message, utilisateur=utilisateur,
                   demandes=annulees)
    return annulees


def demandes_pour_piece(message: MessageRecu) -> list:
    """Demandes à qui une pièce peut appartenir : celles du message (patient identifié,
    ouvertes, sans ordonnance), sinon les dernières demandes ouvertes de tous les lieux."""
    from apps.actes.models import Demande, StatutDemande

    du_message = [d for d in demandes_du_message(message)
                  if d.patient_id is not None and d.ouverte and d.ordonnance_id is None]
    if du_message:
        return du_message
    return list(Demande.objects.filter(
        patient__isnull=False, ordonnance__isnull=True,
        statut__in=(StatutDemande.A_PLANIFIER, StatutDemande.PLANIFIEE))
        .select_related("patient", "lieu").order_by("-date", "-pk")[:DEMANDES_CHOIX_MAX])


def classer_piece(piece: PieceRecue, demande_pk, utilisateur):
    """« C'est l'ordonnance de… » : la pièce devient l'ordonnance de la demande choisie."""
    from apps.actes import demandes as dem
    from apps.documents import stockage
    from apps.ordonnances.forms import type_de_fichier

    if piece.etat != EtatPiece.A_CLASSER:
        raise GesteRefuse("Cette pièce est déjà classée.")
    choix = {d.pk: d for d in demandes_pour_piece(piece.message)}
    try:
        demande = choix.get(int(demande_pk))
    except (TypeError, ValueError):
        demande = None
    if demande is None:
        raise GesteRefuse("Choisissez la demande de bilan dont c'est l'ordonnance.")
    try:
        contenu = stockage.ouvrir(piece.document).read_bytes()
    except stockage.DocumentAltere as erreur:
        raise GesteRefuse(str(erreur)) from None
    trouve = type_de_fichier(contenu[:16])
    if trouve is None:
        raise GesteRefuse("Ce fichier n'est ni une image ni un PDF.")
    try:
        ordonnance = dem.importer_ordonnance(demande, contenu, extension=trouve[0],
                                             utilisateur=utilisateur)
    except dem.DemandeInvalide as erreur:
        raise GesteRefuse(str(erreur)) from None
    _changer(piece, etat=EtatPiece.CLASSEE, ordonnance_pk=ordonnance.pk)
    tracer("boite_piece_classee", piece.message, utilisateur=utilisateur, piece=piece.pk,
           demande=demande.pk, ordonnance=ordonnance.pk)
    return ordonnance


def ignorer_piece(piece: PieceRecue, utilisateur) -> None:
    if piece.etat != EtatPiece.A_CLASSER:
        raise GesteRefuse("Cette pièce est déjà classée.")
    _changer(piece, etat=EtatPiece.IGNOREE)
    tracer("boite_piece_ignoree", piece.message, utilisateur=utilisateur, piece=piece.pk)


def marquer_traite(message: MessageRecu, utilisateur) -> MessageRecu:
    """« C'est fait » : le message quitte l'accueil (traité à la main, ou lu)."""
    champs = {"vu_le": horloge.maintenant()}
    if message.etat in (*ETATS_A_TRAITER, EtatMessage.A_TRIER, EtatMessage.RECU):
        champs.update(etat=EtatMessage.TRAITE, resume="Traité à la main.", erreur="")
        if message.demande_ia_id and message.demande_ia.ouverte:
            services.annuler(message.demande_ia, utilisateur)
        taches.clore(cle_tache_ecoute(message), utilisateur=utilisateur)
    _changer(message, **champs)
    tracer("boite_message_traite", message, utilisateur=utilisateur)
    return message


def reprendre(message: MessageRecu, utilisateur) -> MessageRecu:
    """Refait le traitement d'un message « à reprendre » (ou à trier)."""
    if message.etat not in (EtatMessage.A_REPRENDRE, EtatMessage.A_TRIER, EtatMessage.RECU,
                            EtatMessage.EN_LECTURE):
        raise GesteRefuse("Ce message n'est pas à reprendre.")
    if message.demande_ia_id and message.demande_ia.ouverte:
        services.annuler(message.demande_ia, utilisateur)
    if message.genre == GenreMessage.ORDINAIRE and message.etat == EtatMessage.A_TRIER:
        # L'utilisateur demande la lecture d'un message gardé « à trier ».
        _changer(message, etat=EtatMessage.RECU, erreur="")
        demander_lecture(message, utilisateur)
        return message
    _changer(message, etat=EtatMessage.RECU, erreur="")
    return traiter(message, utilisateur)


def recopier_renseignements(message: MessageRecu, utilisateur) -> list[str]:
    """Recopie dans la fiche de l'établissement les renseignements trouvés, seulement dans
    les champs encore vides (geste de l'utilisateur, après vérification)."""
    lieu = message.lieu
    if lieu is None or not message.renseignements:
        raise GesteRefuse("Aucun renseignement à recopier.")
    correspondances = {"adresse": "adresse_ligne1", "code_postal": "code_postal",
                       "ville": "ville", "telephone": "telephone", "email": "email"}
    faits = []
    for source, champ in correspondances.items():
        valeur = (message.renseignements.get(source) or "").strip()
        if valeur and not (getattr(lieu, champ) or "").strip():
            setattr(lieu, champ, valeur)
            faits.append(champ)
    from apps.referentiels import telephones

    numero = (message.renseignements.get("telephone") or "").strip()
    # D124 : un numéro trouvé, différent de ceux de la fiche, rejoint ses « Autres numéros »
    # au lieu d'être perdu (même geste de l'utilisateur).
    numero_a_ajouter = bool(numero) and "telephone" not in faits \
        and not telephones.a_le_numero(lieu, numero)
    if not faits and not numero_a_ajouter:
        raise GesteRefuse("Les champs de la fiche sont déjà remplis : rien n'a changé.")
    if faits:
        lieu.full_clean()
        lieu.save(update_fields=[*faits, "modifie_le"])
        tracer("modification", lieu, utilisateur=utilisateur, champs=faits, source="boite")
    if numero_a_ajouter and telephones.apprendre(
            lieu, numero, regle=telephones.AUTRES,
            note=f"trouvé le {_jour(message.releve_le):%d/%m/%Y}", utilisateur=utilisateur,
            source="boite", message=message.pk) is not None:
        faits.append("autres_numeros")
    if not faits:
        raise GesteRefuse("Les champs de la fiche sont déjà remplis : rien n'a changé.")
    return faits


# --- Lecture pour les écrans ----------------------------------------------------------------


@dataclass
class LigneAccueil:
    message: MessageRecu
    titre: str
    detail: str
    demandes: list
    fiches: list
    planifier_url: str = ""
    lieu: object = None


def _origine(message: MessageRecu) -> str:
    jour = timezone.localtime(message.recu_le)
    nature = "message vocal" if message.est_vocal else "e-mail"
    return f"{nature} du {jour:%d/%m}"


def ligne_accueil(message: MessageRecu) -> LigneAccueil:
    from apps.referentiels import fiches_proposees as fiches

    demandes = demandes_du_message(message)
    ouvertes = [d for d in demandes if d.ouverte]
    fiches_ouvertes = list(fiches.ouvertes(objet=message))
    for demande in ouvertes:
        fiches_ouvertes += list(fiches.ouvertes(objet=demande))
    lieu = message.lieu
    if message.etat == EtatMessage.TRAITE and demandes:
        n = len(ouvertes) or len(demandes)
        titre = f"Demande de {n} bilan{'s' if n > 1 else ''}"
        titre += f" — {lieu}" if lieu is not None else " — lieu à préciser"
    elif message.etat == EtatMessage.A_ECOUTER:
        titre = f"Message vocal reçu de {message.expediteur_nom or message.expediteur_adresse or 'un correspondant'}, à écouter"
    elif message.etat == EtatMessage.LIEU_A_CHOISIR:
        n = message.nombre_bilans or 1
        titre = f"Demande de {n} bilan{'s' if n > 1 else ''} — établissement à choisir"
    elif message.etat == EtatMessage.A_REPRENDRE:
        titre = "Message reçu à reprendre"
    else:
        expediteur = message.expediteur_nom or message.expediteur_adresse or "un correspondant"
        titre = f"Message reçu de {expediteur}, en attente de lecture"
        if message.demande_ia_id and message.demande_ia.statut == StatutIA.ECHEC:
            titre = f"Message reçu de {expediteur} : l'assistant n'a pas pu le lire"
    planifier = ""
    if lieu is not None and any(d.statut == "a_planifier" for d in ouvertes):
        planifier = reverse("actes:demandes") + f"#planifier-{lieu.pk}"
    return LigneAccueil(message=message, titre=titre, detail=_origine(message),
                        demandes=ouvertes, fiches=fiches_ouvertes, planifier_url=planifier,
                        lieu=lieu)


def messages_utiles(limite: int = 20) -> list[MessageRecu]:
    """Messages à montrer sur l'accueil : ceux qui attendent un geste ou une lecture, et
    ceux dont des demandes restent à planifier, tant qu'ils ne sont pas marqués « vu »."""
    from apps.actes.models import Demande, StatutDemande

    a_planifier = set(Demande.objects.filter(statut=StatutDemande.A_PLANIFIER)
                      .values_list("pk", flat=True))
    candidats = (MessageRecu.objects.filter(vu_le__isnull=True)
                 .filter(Q(etat__in=ETATS_A_TRAITER) | Q(etat=EtatMessage.TRAITE,
                                                         demandes_recues__isnull=False))
                 .distinct().select_related("lieu", "demande_ia").order_by("-recu_le", "-pk"))
    resultat = []
    for message in candidats[:200]:
        if message.etat == EtatMessage.TRAITE and not any(
                l.demande_pk in a_planifier for l in message.demandes_recues.all()):
            continue
        resultat.append(message)
        if len(resultat) >= limite:
            break
    return resultat


A_TRIER_SUR_L_ACCUEIL = 10
LONGUEUR_APERCU = 160


def _a_trier():
    return MessageRecu.objects.filter(etat=EtatMessage.A_TRIER, vu_le__isnull=True)


def nombre_a_trier() -> int:
    return _a_trier().count()


def apercu(message: MessageRecu, longueur: int = LONGUEUR_APERCU) -> str:
    """Début du texte (ou de la transcription) sur une ligne : espaces et retours à la ligne
    ramenés à un seul espace, coupé au-delà de ``longueur`` caractères."""
    corps = (message.transcription if message.est_vocal else message.texte) or ""
    ligne = " ".join(corps.split())
    return ligne if len(ligne) <= longueur else ligne[:longueur - 1].rstrip() + "…"


def messages_a_trier(limite: int = A_TRIER_SUR_L_ACCUEIL) -> list[MessageRecu]:
    """Décision D110 du 22/11/2026 : les e-mails que le logiciel ne sait pas classer (ni
    demande, ni ordonnance, ni notaire) s'affichent UN PAR UN sur l'accueil, du plus récent
    au plus ancien (``limite`` au plus ; les autres derrière « Voir les N autres »). Un
    message classé (lu, repris) ou écarté (« C'est fait ») quitte la liste. Chaque message
    porte ``apercu`` : le début de son texte sur une ligne."""
    resultat = list(_a_trier().order_by("-recu_le", "-pk")[:max(0, limite)])
    for message in resultat:
        message.apercu = apercu(message)
    return resultat


def message_d_origine(demande) -> MessageRecu | None:
    lien = DemandeRecue.objects.filter(demande_pk=demande.pk).select_related(
        "message").order_by("pk").first()
    return lien.message if lien is not None else None
