"""Numéros de téléphone d'une fiche de contact ou de lieu (décisions D124 et D125 du
22/11/2026).

D124 — « il peut y avoir plusieurs numéros de fixe par exemple » : les champs de la fiche
(``Lieu.telephone`` ; ``Contact.telephone_portable``, ``telephone_fixe``,
``telephone_secretariat``) restent le numéro PRINCIPAL de chaque sorte ; s'y ajoute la liste
« Autres numéros » (``NumeroTelephone``), chacun avec une sorte (fixe, portable,
secrétariat, autre) et une note courte facultative (« accueil de nuit »).

- Forme : un numéro français est écrit « 01 00 00 00 12 » ; un numéro étranger commence par
  « + » ou « 00 » (6 à 15 chiffres) ; tout le reste est refusé (``normaliser``).
- Pas de doublon sur une même fiche : comparaison sur les chiffres de la forme nationale
  (« +33 », « 0033 », « 0 », espaces et points neutralisés, ``telephone_comparable``),
  numéros principaux compris.
- On archive, on ne supprime jamais : un numéro retiré disparaît de l'écran et reste en base
  avec sa date (``retirer``). Le journal d'audit garde chaque geste, jamais le numéro.

D125 — « dès que le logiciel apprend un numéro, il l'ajoute » :

- numéro de l'appelant d'un message vocal (une donnée du message) : ajouté d'office
  (``apprendre``, règle ``SI_AUCUN`` : numéro principal si la fiche n'en a aucun, sinon
  « Autres numéros » avec la note « message vocal du JJ/MM/AAAA ») ;
- numéro LU par l'assistant dans un e-mail : c'est une lecture du modèle, il ne s'écrit
  jamais tout seul ; il devient une proposition « Ajouter le … à la fiche de … ? » dans
  « À vérifier » (``proposer_numero``, compétence ``CODE``), acceptée ou ignorée par
  l'utilisateur. Garde-fou : le numéro doit figurer tel quel (aux séparateurs près) dans le
  texte du message, sinon il est écarté.

Reconnaissance par le numéro (boîte de réception, fiches proposées) : ``lieux_du_numero``,
``contacts_du_numero`` comparent TOUS les numéros actifs de chaque fiche.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.socle import horloge
from apps.socle.journal import tracer

from .models import Contact, Lieu, NumeroTelephone, SorteNumero, TypeContact
from .normalisation import chiffres, numero_national, telephone_comparable

logger = logging.getLogger("ortho.referentiels.telephones")

CODE = "referentiels.numero_appris"
LIBELLE = "Ajouter un numéro appris à une fiche"
DESCRIPTION = ("Quand l'assistant lit un numéro de téléphone dans un e-mail (signature, "
               "corps du message), il propose de l'ajouter à la fiche de l'expéditeur ; "
               "vous acceptez ou ignorez.")
NOTE_MAX = 80

# Règles de placement d'un numéro sur une fiche.
AUTRES = "autres"            # toujours dans « Autres numéros » (ajout depuis la fiche)
EMPLACEMENT = "emplacement"  # dans le champ principal de sa sorte s'il est vide, sinon autres
SI_AUCUN = "si_aucun"        # principal si la fiche n'a AUCUN numéro, sinon autres (D125)

# Champs principaux d'un contact : (champ, sorte, libellé).
CHAMPS_CONTACT = {
    SorteNumero.SECRETARIAT: ("telephone_secretariat", "Secrétariat"),
    SorteNumero.PORTABLE: ("telephone_portable", "Portable"),
    SorteNumero.FIXE: ("telephone_fixe", "Fixe"),
}
ORDRE_MEDECIN = (SorteNumero.SECRETARIAT, SorteNumero.FIXE, SorteNumero.PORTABLE)
ORDRE_CONTACT = (SorteNumero.PORTABLE, SorteNumero.FIXE, SorteNumero.SECRETARIAT)

MESSAGE_VIDE = "Saisissez un numéro de téléphone."
MESSAGE_FORME = ("Ce n'est pas un numéro de téléphone complet : 10 chiffres pour un numéro "
                 "français (exemple : 01 00 00 00 12), ou « + » suivi de l'indicatif du pays.")
MESSAGE_ARCHIVE = "Cette fiche est archivée : désarchivez-la pour lui ajouter un numéro."

_CARACTERES = re.compile(r"^[\d\s.\-+()/]+$")


class NumeroEnDouble(ValidationError):
    """Le numéro est déjà sur la fiche (principal ou « Autres numéros »)."""


# --- Forme ------------------------------------------------------------------------------------


def formater(national: str) -> str:
    return " ".join(national[i:i + 2] for i in range(0, 10, 2))


def normaliser(numero) -> str:
    """Numéro saisi → forme enregistrée ; ValidationError (message simple) sinon."""
    texte = " ".join(str(numero or "").split())
    if not texte:
        raise ValidationError(MESSAGE_VIDE)
    national = numero_national(texte)
    if national is not None:
        return formater(national)
    nombre = chiffres(texte)
    international = texte.startswith("+") or nombre.startswith("00")
    if (len(texte) > 30 or not _CARACTERES.match(texte) or not international
            or not 6 <= len(nombre.removeprefix("00")) <= 15):
        raise ValidationError(MESSAGE_FORME)
    return texte


def normaliser_note(note) -> str:
    return " ".join(str(note or "").split())[:NOTE_MAX]


def sorte_selon_numero(numero) -> str:
    """06 ou 07 : portable ; tout autre numéro : fixe (D124, fenêtre du « + »)."""
    national = numero_national(numero)
    return SorteNumero.PORTABLE if national and national[:2] in ("06", "07") \
        else SorteNumero.FIXE


# --- Lecture ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class NumeroAffiche:
    numero: str
    sorte: str
    libelle: str
    note: str = ""
    principal: bool = True
    objet: NumeroTelephone | None = None

    @property
    def comparable(self) -> str:
        return telephone_comparable(self.numero)


def _principaux(fiche) -> list[NumeroAffiche]:
    if isinstance(fiche, Lieu):
        valeur = (fiche.telephone or "").strip()
        return [NumeroAffiche(valeur, SorteNumero.FIXE, "Téléphone")] if valeur else []
    ordre = ORDRE_MEDECIN if fiche.type == TypeContact.MEDECIN else ORDRE_CONTACT
    resultat = []
    for sorte in ordre:
        champ, libelle = CHAMPS_CONTACT[sorte]
        valeur = (getattr(fiche, champ) or "").strip()
        if valeur:
            resultat.append(NumeroAffiche(valeur, sorte, libelle))
    return resultat


def autres_actifs(fiche):
    if fiche is None or fiche.pk is None:
        return NumeroTelephone.objects.none()
    return fiche.autres_numeros.actifs().order_by("cree_le", "pk")


def numeros_de(fiche) -> list[NumeroAffiche]:
    """Numéros principaux non vides, puis « Autres numéros » actifs ; sans doublon."""
    if fiche is None:
        return []
    resultat, vus = [], set()
    for numero in _principaux(fiche):
        if numero.comparable not in vus:
            vus.add(numero.comparable)
            resultat.append(numero)
    for autre in autres_actifs(fiche):
        if autre.comparable in vus:
            continue
        vus.add(autre.comparable)
        resultat.append(NumeroAffiche(autre.numero, autre.sorte, autre.get_sorte_display(),
                                      autre.note, principal=False, objet=autre))
    return resultat


def textes(fiche) -> list[str]:
    """Les numéros de la fiche, en texte, principal d'abord (tâches d'appel)."""
    return [n.numero for n in numeros_de(fiche)]


def pour_export(fiche) -> list[dict]:
    """« Autres numéros » de la fiche pour l'export d'un dossier (retirés compris)."""
    if fiche is None or fiche.pk is None:
        return []
    lignes = []
    for autre in fiche.autres_numeros.order_by("cree_le", "pk"):
        lignes.append({
            "Numéro": autre.numero, "Sorte": autre.get_sorte_display(), "Note": autre.note,
            "Ajouté le": autre.cree_le.isoformat() if autre.cree_le else None,
            "Retiré le": autre.archive_le.isoformat() if autre.archive_le else None,
        })
    return lignes


def a_le_numero(fiche, numero) -> bool:
    cherche = telephone_comparable(numero)
    return bool(cherche) and any(n.comparable == cherche for n in numeros_de(fiche))


def a_un_numero(fiche) -> bool:
    return bool(numeros_de(fiche))


def _ids_par_autres(modele_champ: str, comparable: str) -> set[int]:
    return set(NumeroTelephone.objects.actifs().filter(
        comparable=comparable, **{f"{modele_champ}__isnull": False,
                                  f"{modele_champ}__archive_le__isnull": True})
        .values_list(f"{modele_champ}_id", flat=True))


def lieux_du_numero(numero) -> list[Lieu]:
    """Lieux actifs qui portent ce numéro (principal ou autre numéro actif)."""
    cherche = telephone_comparable(numero)
    if len(cherche) < 6:
        return []
    ids = _ids_par_autres("lieu", cherche)
    for lieu in Lieu.objects.actifs().exclude(telephone="").only("pk", "telephone"):
        if telephone_comparable(lieu.telephone) == cherche:
            ids.add(lieu.pk)
    return list(Lieu.objects.filter(pk__in=ids).order_by("nom_affichage", "pk"))


def contacts_du_numero(numero) -> list[Contact]:
    """Contacts actifs qui portent ce numéro (principaux ou autres numéros actifs)."""
    cherche = telephone_comparable(numero)
    if len(cherche) < 6:
        return []
    ids = _ids_par_autres("contact", cherche)
    champs = [champ for champ, _ in CHAMPS_CONTACT.values()]
    for valeurs in Contact.objects.actifs().values("pk", *champs):
        if any(telephone_comparable(valeurs[c]) == cherche for c in champs if valeurs[c]):
            ids.add(valeurs["pk"])
    return list(Contact.objects.filter(pk__in=ids).order_by("nom", "prenom", "pk"))


# --- Écriture ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ajout:
    """Ce qui a été écrit : ``champ`` (numéro principal) ou ``autre`` (autres numéros)."""

    numero: str
    champ: str = ""
    autre: NumeroTelephone | None = None

    @property
    def principal(self) -> bool:
        return bool(self.champ)


def _champ_principal(fiche, sorte: str) -> str:
    if isinstance(fiche, Lieu):
        return "telephone"
    return CHAMPS_CONTACT[sorte][0] if sorte in CHAMPS_CONTACT else ""


def _emplacement(fiche, sorte: str, regle: str) -> str:
    """Champ principal où écrire le numéro, ou « » pour « Autres numéros »."""
    if regle == AUTRES:
        return ""
    if regle == SI_AUCUN and a_un_numero(fiche):
        return ""
    champ = _champ_principal(fiche, sorte)
    if champ and not (getattr(fiche, champ) or "").strip():
        return champ
    return ""


def _modele(fiche) -> str:
    return "lieu" if isinstance(fiche, Lieu) else "contact"


def ajouter(fiche, numero, *, sorte: str = "", note: str = "", regle: str = AUTRES,
            utilisateur=None, source: str = "saisie", **trace) -> Ajout:
    """Ajoute le numéro à la fiche (voir les règles en tête du module). ValidationError si
    la fiche est archivée ou le numéro mal formé ; ``NumeroEnDouble`` s'il y est déjà."""
    if fiche is None or fiche.pk is None:
        raise ValidationError("Fiche introuvable.")
    if fiche.est_archive:
        raise ValidationError(MESSAGE_ARCHIVE)
    valeur = normaliser(numero)
    if sorte not in SorteNumero.values:
        sorte = sorte_selon_numero(valeur)
    note = normaliser_note(note)
    with transaction.atomic():
        type(fiche).objects.select_for_update().filter(pk=fiche.pk).first()
        fiche.refresh_from_db()
        deja = next((n for n in numeros_de(fiche)
                     if n.comparable == telephone_comparable(valeur)), None)
        if deja is not None:
            raise NumeroEnDouble(f"Ce numéro est déjà sur la fiche ({deja.libelle.lower()}).")
        champ = _emplacement(fiche, sorte, regle)
        if champ:
            setattr(fiche, champ, valeur)
            fiche.save(update_fields=[champ, "modifie_le"])
            tracer("modification", fiche, utilisateur=utilisateur, champs=[champ],
                   source=source, **trace)
            return Ajout(numero=valeur, champ=champ)
        autre = NumeroTelephone(sorte=sorte, numero=valeur, note=note,
                                **{_modele(fiche): fiche})
        autre.save()
        tracer("telephone_ajoute", fiche, utilisateur=utilisateur, numero_id=autre.pk,
               sorte=sorte, source=source, **trace)
    logger.info("telephone ajoute fiche=%s#%s numero=%s", _modele(fiche), fiche.pk, autre.pk)
    return Ajout(numero=valeur, autre=autre)


def apprendre(fiche, numero, *, note: str = "", regle: str = SI_AUCUN, utilisateur=None,
              source: str, **trace) -> Ajout | None:
    """Numéro appris (D125) : ajouté s'il n'est pas déjà sur la fiche. Rend None quand rien
    ne change (déjà présent, numéro illisible, fiche archivée ou absente) ; ne lève jamais."""
    if fiche is None or fiche.pk is None or fiche.est_archive or not str(numero or "").strip():
        return None
    try:
        return ajouter(fiche, numero, note=note, regle=regle, utilisateur=utilisateur,
                       source=source, **trace)
    except ValidationError:
        return None


def retirer(autre: NumeroTelephone, utilisateur=None) -> bool:
    """Retire un autre numéro : archivé (gardé en base avec sa date), journal sans le
    numéro. Rend vrai s'il était encore actif."""
    fiche = autre.fiche
    if fiche is not None and fiche.est_archive:
        raise ValidationError("Cette fiche est archivée : elle n'est plus modifiable.")
    if autre.est_archive:
        return False
    with transaction.atomic():
        autre.archiver()
        tracer("telephone_retire", fiche, utilisateur=utilisateur, numero_id=autre.pk)
    return True


def remettre(autre: NumeroTelephone, utilisateur=None) -> bool:
    """Annule un retrait (« Remettre ») si le numéro n'est pas revenu entre-temps."""
    fiche = autre.fiche
    if fiche is None or fiche.est_archive:
        raise ValidationError("Cette fiche est archivée : elle n'est plus modifiable.")
    if not autre.est_archive:
        return False
    if a_le_numero(fiche, autre.numero):
        raise NumeroEnDouble("Ce numéro est de nouveau sur la fiche : rien à remettre.")
    with transaction.atomic():
        autre.desarchiver()
        tracer("telephone_remis", fiche, utilisateur=utilisateur, numero_id=autre.pk)
    return True


# --- Numéro lu dans un e-mail : proposition (D125) ------------------------------------------


def _ref(objet) -> tuple[str, int | None]:
    return (objet._meta.label_lower, objet.pk) if objet is not None else ("", None)


def _utilisateur(utilisateur):
    return utilisateur if getattr(utilisateur, "is_authenticated", False) else None


def designation(fiche) -> str:
    if isinstance(fiche, Lieu):
        return f"l'établissement {fiche}" if fiche.type != "domicile" else f"{fiche}"
    return f"Dr {fiche}" if fiche.type == TypeContact.MEDECIN else str(fiche)


def proposer_numero(fiche, numero, *, texte: str, note: str = "", explication: str = "",
                    origine=None, message=None, utilisateur=None):
    """Dépose « Ajouter le … à la fiche de … ? » (compétence ``CODE``) ; n'écrit rien sur la
    fiche. None (rien proposé) si le numéro ne figure pas dans ``texte`` (garde-fou), s'il
    est déjà sur la fiche, ou déjà proposé (ouvert ou ignoré) pour cette fiche."""
    from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition

    from .ia import telephone_dans

    national = numero_national(numero)
    if fiche is None or fiche.pk is None or fiche.est_archive or national is None:
        return None
    if not telephone_dans(texte or "", national):
        return None
    if a_le_numero(fiche, national):
        return None
    objet_type, objet_id = _ref(fiche)
    valeur = formater(national)
    deja = Proposition.objects.filter(
        demande__competence=CODE, objet_type=objet_type, objet_id=objet_id,
        statut__in=(StatutProposition.PROPOSEE, StatutProposition.IGNOREE))
    if any(telephone_comparable(str(p.valeur or "")) == national for p in deja):
        return None
    instant = horloge.maintenant()
    with transaction.atomic():
        demande = DemandeIA.objects.create(
            competence=CODE, objet_type=objet_type, objet_id=objet_id,
            entree={"note": normaliser_note(note),
                    "origine": origine.pk if origine is not None else None,
                    "message": message.pk if message is not None else None},
            statut=StatutDemande.TERMINEE, cree_le=instant, debut_le=instant, fin_le=instant,
            duree_ms=0, resultat={"propositions": 1},
            simulee=bool(getattr(origine, "simulee", False)),
            cree_par=_utilisateur(utilisateur))
        proposition = Proposition.objects.create(
            demande=demande, objet_type=objet_type, objet_id=objet_id, champ="telephone",
            libelle=f"Ajouter le {valeur} à la fiche de {designation(fiche)} ?"[:200],
            valeur=valeur, valeur_affichee=valeur, explication=(explication or "")[:300],
            cree_le=instant)
        tracer("ia_numero_propose", fiche, utilisateur=utilisateur,
               proposition=proposition.pk,
               message=message.pk if message is not None else None)
    return proposition


def accepter(proposition, utilisateur, valeur) -> None:
    """Fonction ``accepter`` de la compétence : le numéro (éventuellement corrigé) est
    ajouté à la fiche, numéro principal si elle n'en a aucun, sinon « Autres numéros ».
    Déjà présent entre-temps : rien ne change."""
    fiche = proposition.objet()
    if not isinstance(fiche, (Contact, Lieu)):
        raise ValidationError("Cette fiche n'existe plus.")
    entree = proposition.demande.entree if isinstance(proposition.demande.entree, dict) else {}
    try:
        ajouter(fiche, valeur, note=entree.get("note") or "", regle=SI_AUCUN,
                utilisateur=utilisateur, source="assistant", proposition=proposition.pk)
    except NumeroEnDouble:
        return


def _preparer(demande):
    from apps.assistant.registre import ErreurDefinitive

    raise ErreurDefinitive("Un numéro appris ne se demande pas à l'assistant : il est "
                           "proposé à la lecture d'un message reçu.")


def _interpreter(demande, reponse):
    return []


def titre_objet(objet) -> str:
    if isinstance(objet, Lieu):
        return f"Fiche de {objet}"
    return f"Fiche contact {objet}"


def url_objet(objet) -> str:
    modele = _modele(objet)
    return reverse(f"referentiels:{modele}", args=[objet.pk]) + f"#numeros-{modele}-{objet.pk}"


def _competence():
    from apps.assistant.registre import Competence

    return Competence(code=CODE, libelle=LIBELLE, preparer=_preparer,
                      interpreter=_interpreter, accepter=accepter, titre_objet=titre_objet,
                      url_objet=url_objet, description=DESCRIPTION)


COMPETENCE = _competence()
