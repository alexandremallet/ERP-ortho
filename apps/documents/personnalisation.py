"""Modèles de messages personnalisés par établissement et par contact (décision D100,
retours des premiers tests réels du 22/11/2026).

Trois niveaux, du plus général au plus précis :

1. le modèle par défaut (paramètres de chaque application, écran « Messages ») ;
2. le texte personnalisé pour un établissement (``Lieu``) ;
3. le texte personnalisé pour un contact.

- La personnalisation se fait **champ par champ** (objet, corps…) : seuls les champs
  réellement modifiés sont stockés (``TextePersonnalise``). Un champ non personnalisé suit
  le niveau au-dessus, y compris quand ce niveau change plus tard.
- À l'envoi, chaque champ prend le texte le plus précis qui existe : celui du contact
  destinataire, sinon celui de l'établissement concerné par le message, sinon le défaut
  (``personnaliser``). Chaque application dit quel établissement est concerné.
- Mêmes garde-fous que le modèle par défaut : le texte complet du niveau (champs
  personnalisés + champs hérités) passe par ``modeles_messages.verifier`` avant d'être
  enregistré. À l'envoi, si un texte personnalisé ne passe plus les contrôles (le modèle
  par défaut a changé depuis, par exemple), il n'est pas utilisé et l'aperçu de l'envoi
  le dit.
- « Revenir au modèle du niveau au-dessus » archive la personnalisation (on ne supprime
  jamais) ; le journal d'audit garde le code du message, le champ et le niveau, jamais le
  texte ni un nom.

# DÉCISION PROVISOIRE : à l'écran, le niveau au-dessus d'un contact est le modèle par
# défaut (un contact peut travailler dans plusieurs établissements). À l'envoi, un champ
# que le contact n'a pas personnalisé suit bien l'établissement concerné s'il en a un.

Rien ici n'envoie quoi que ce soit.
"""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q

from apps.socle import horloge

from . import modeles_messages as registre
from .models import TextePersonnalise

logger = logging.getLogger("ortho.documents.messages")

TYPE_LIEU = "lieu"
TYPE_CONTACT = "contact"
TYPES = (TYPE_LIEU, TYPE_CONTACT)
LONGUEUR_MENTION = 300


class CibleInconnue(LookupError):
    """Établissement ou contact introuvable."""


# --- Niveau édité ------------------------------------------------------------------------


@dataclass(frozen=True)
class Cible:
    """Un établissement (``lieu``) ou un contact pour qui un message est personnalisé."""

    lieu: object = None
    contact: object = None

    @property
    def type(self) -> str:
        return TYPE_LIEU if self.lieu is not None else TYPE_CONTACT

    @property
    def objet(self):
        return self.lieu if self.lieu is not None else self.contact

    @property
    def cle(self) -> str:
        """Valeur du paramètre ``pour`` des URL : « lieu-12 », « contact-5 »."""
        return f"{self.type}-{self.objet.pk}"

    @property
    def nom(self) -> str:
        return str(self.objet)

    @property
    def libelle(self) -> str:
        """« l'établissement « EHPAD … » » ou « le contact « DUPONT Marie » (médecin) »."""
        if self.lieu is not None:
            return f"l'établissement « {self.nom} »"
        nature = self.contact.get_type_display() if self.contact.type else ""
        nature = nature if nature.isupper() else nature.lower()  # « IDEC » reste en capitales
        return f"le contact « {self.nom} »" + (f" ({nature})" if nature else "")

    @property
    def archive(self) -> bool:
        return getattr(self.objet, "archive_le", None) is not None

    def filtre(self) -> dict:
        return {"lieu": self.lieu} if self.lieu is not None else {"contact": self.contact}


def cible_depuis(cle: str | None) -> Cible | None:
    """« lieu-12 » → Cible ; vide → None (modèle par défaut) ; CibleInconnue sinon."""
    from apps.referentiels.models import Contact, Lieu

    cle = (cle or "").strip()
    if not cle:
        return None
    type_, _, pk = cle.partition("-")
    if type_ not in TYPES or not pk.isdigit():
        raise CibleInconnue(cle)
    modele = Lieu if type_ == TYPE_LIEU else Contact
    objet = modele.objects.filter(pk=int(pk)).first()
    if objet is None:
        raise CibleInconnue(cle)
    return Cible(lieu=objet) if type_ == TYPE_LIEU else Cible(contact=objet)


def chercher(type_: str, texte: str, limite: int = 12) -> list[Cible]:
    """Établissements ou contacts actifs dont le nom contient le texte saisi."""
    from apps.referentiels.models import Contact, Lieu

    mots = (texte or "").split()
    if type_ == TYPE_LIEU:
        requete = Lieu.objects.actifs()
        for mot in mots:
            requete = requete.filter(Q(nom_affichage__icontains=mot)
                                     | Q(nom_simple__icontains=mot) | Q(ville__icontains=mot))
        return [Cible(lieu=x) for x in requete.order_by("nom_affichage")[:limite]]
    if type_ == TYPE_CONTACT:
        requete = Contact.objects.actifs()
        for mot in mots:
            requete = requete.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
        return [Cible(contact=x) for x in requete.order_by("nom", "prenom")[:limite]]
    return []


def cibles_personnalisees() -> list[dict]:
    """Établissements puis contacts qui ont au moins un message personnalisé :
    ``{"cible", "codes"}`` (codes des messages personnalisés)."""
    from apps.referentiels.models import Contact, Lieu

    codes_par_cle: dict[tuple[str, int], set[str]] = {}
    for code, lieu_id, contact_id in TextePersonnalise.objects.actifs().values_list(
            "code", "lieu_id", "contact_id"):
        cle = (TYPE_LIEU, lieu_id) if lieu_id else (TYPE_CONTACT, contact_id)
        codes_par_cle.setdefault(cle, set()).add(code)
    resultat = []
    lieux = Lieu.objects.filter(pk__in=[pk for t, pk in codes_par_cle if t == TYPE_LIEU])
    contacts = Contact.objects.filter(
        pk__in=[pk for t, pk in codes_par_cle if t == TYPE_CONTACT])
    for lieu in lieux.order_by("nom_affichage"):
        resultat.append({"cible": Cible(lieu=lieu),
                         "codes": sorted(codes_par_cle[(TYPE_LIEU, lieu.pk)])})
    for contact in contacts.order_by("nom", "prenom"):
        resultat.append({"cible": Cible(contact=contact),
                         "codes": sorted(codes_par_cle[(TYPE_CONTACT, contact.pk)])})
    return resultat


# --- Valeurs d'un niveau -------------------------------------------------------------------


def textes(m: registre.ModeleMessage, cible: Cible) -> dict[str, TextePersonnalise]:
    """Champs personnalisés (lignes actives) du message pour ce niveau."""
    noms = {c.nom for c in m.champs}
    return {t.champ: t for t in TextePersonnalise.objects.actifs().filter(code=m.code,
                                                                           **cible.filtre())
            if t.champ in noms}


def valeurs_heritees(m: registre.ModeleMessage, cible: Cible | None = None) -> dict[str, str]:
    """Textes du niveau au-dessus : le modèle par défaut enregistré (DÉCISION PROVISOIRE
    pour un contact, voir l'en-tête du module)."""
    return registre.valeurs_enregistrees(m)


def valeurs_du_niveau(m: registre.ModeleMessage, cible: Cible | None) -> dict[str, str]:
    """Textes enregistrés du niveau : hérités, remplacés par les champs personnalisés."""
    valeurs = valeurs_heritees(m, cible)
    if cible is not None:
        for nom, texte in textes(m, cible).items():
            valeurs[nom] = texte.valeur
    return valeurs


def valeurs_depuis(m: registre.ModeleMessage, cible: Cible | None, donnees) -> dict[str, str]:
    """Valeurs saisies ; un champ absent garde la valeur enregistrée du niveau."""
    if cible is None:
        return registre.valeurs_depuis(m, donnees)
    enregistrees = valeurs_du_niveau(m, cible)
    return {c.nom: (registre._normaliser(donnees.get(c.nom), c.multiligne)
                    if c.nom in donnees else enregistrees[c.nom]) for c in m.champs}


def _tracer(action: str, m, champ: str, cible: Cible, utilisateur) -> None:
    from apps.socle.journal import tracer

    tracer(action, cible.objet, utilisateur=utilisateur, code=m.code, champ=champ,
           niveau=cible.type)


def _utilisateur_reel(utilisateur):
    return utilisateur if getattr(utilisateur, "is_authenticated", False) else None


def enregistrer(m: registre.ModeleMessage, cible: Cible, valeurs: dict[str, str],
                utilisateur=None) -> list[str]:
    """Enregistre les champs personnalisés du niveau ; rend les noms des champs changés.

    Mêmes contrôles que le modèle par défaut, sur le texte complet du niveau. Un champ
    identique au niveau au-dessus n'est pas stocké (une personnalisation existante est
    alors archivée : le champ suit de nouveau le niveau au-dessus). Lève
    ValidationError({champ: [messages]}) si le texte est refusé.
    """
    verification = registre.verifier(m, valeurs)
    if not verification.valide:
        raise ValidationError({nom or "__all__": messages
                               for nom, messages in verification.erreurs.items() if messages})
    heritees = valeurs_heritees(m, cible)
    changes = []
    with transaction.atomic():
        actuels = textes(m, cible)
        maintenant = horloge.maintenant()
        for champ in m.champs:
            valeur = valeurs[champ.nom]
            actuel = actuels.get(champ.nom)
            if valeur == heritees[champ.nom]:
                if actuel is not None:
                    _archiver(actuel, maintenant)
                    _tracer("modele_message_perso_retire", m, champ.nom, cible, utilisateur)
                    changes.append(champ.nom)
                continue
            if actuel is not None and actuel.valeur == valeur:
                continue
            if actuel is not None:
                _archiver(actuel, maintenant)
            TextePersonnalise.objects.create(code=m.code, champ=champ.nom, valeur=valeur,
                                             cree_par=_utilisateur_reel(utilisateur),
                                             **cible.filtre())
            _tracer("modele_message_personnalise", m, champ.nom, cible, utilisateur)
            changes.append(champ.nom)
    if changes:
        logger.info("messages perso code=%s niveau=%s champs=%d", m.code, cible.type,
                    len(changes))
    return changes


def _archiver(texte: TextePersonnalise, quand) -> None:
    texte.archive_le = quand
    texte.save(update_fields=["archive_le"])


def revenir(m: registre.ModeleMessage, cible: Cible, champs=None,
            utilisateur=None) -> list[str]:
    """« Revenir au modèle du niveau au-dessus » : archive la personnalisation des champs
    donnés (tous si ``champs`` est vide). Rend les noms des champs revenus."""
    noms = set(champs or (c.nom for c in m.champs))
    revenus = []
    with transaction.atomic():
        maintenant = horloge.maintenant()
        for nom, texte in textes(m, cible).items():
            if nom in noms:
                _archiver(texte, maintenant)
                _tracer("modele_message_perso_retire", m, nom, cible, utilisateur)
                revenus.append(nom)
    return revenus


# --- À l'envoi -----------------------------------------------------------------------------


def _modeles_de(codes) -> list[registre.ModeleMessage]:
    resultat = []
    for code in codes:
        try:
            resultat.append(registre.modele(code))
        except registre.MessageInconnu:
            logger.warning("messages perso code inconnu=%s", code)
    return resultat


def _interdit(*args, **kwargs):
    raise ValidationError("Copie de paramètres personnalisée : elle ne s'enregistre pas.")


def _mention(utilisees: list[Cible], ecartees: list[Cible]) -> str:
    # Du plus précis au plus général : le contact, puis l'établissement.
    utilisees = sorted(utilisees, key=lambda c: c.type != TYPE_CONTACT)
    ecartees = sorted(ecartees, key=lambda c: c.type != TYPE_CONTACT)
    morceaux = []
    if utilisees:
        noms = " et ".join(f"« {c.nom} »" for c in utilisees)
        morceaux.append(f"Texte personnalisé pour {noms}.")
    if ecartees:
        noms = " et ".join(f"« {c.nom} »" for c in ecartees)
        morceaux.append(f"Le texte personnalisé pour {noms} n'est pas utilisé : il ne passe "
                        "plus les contrôles ; corrigez-le dans l'écran Messages.")
    return " ".join(morceaux)[:LONGUEUR_MENTION]


def personnaliser(parametres: models.Model, codes, *, contact=None, lieu=None):
    """Paramètres à utiliser pour composer ces messages (codes déclarés) pour ce contact
    destinataire et cet établissement : une COPIE non enregistrable de ``parametres`` dont
    chaque champ personnalisé est remplacé par le texte le plus précis (contact, sinon
    établissement). Sans personnalisation, rend ``parametres`` tel quel.

    ``mention(copie)`` : la phrase à montrer dans l'aperçu de l'envoi (« Texte
    personnalisé pour « EHPAD … » »), vide pour le modèle par défaut.
    """
    if parametres is None or (contact is None and lieu is None):
        return parametres
    contact = contact if getattr(contact, "pk", None) is not None else None
    lieu = lieu if getattr(lieu, "pk", None) is not None else None
    if contact is None and lieu is None:
        return parametres
    modeles = [m for m in _modeles_de(codes)
               if all(c.modele_parametres is type(parametres) and c.attribut for c in m.champs)]
    if not modeles:
        return parametres
    filtre = Q()
    if contact is not None:
        filtre |= Q(contact=contact)
    if lieu is not None:
        filtre |= Q(lieu=lieu)
    lignes = list(TextePersonnalise.objects.actifs()
                  .filter(filtre, code__in=[m.code for m in modeles]))
    if not lignes:
        return parametres
    par_contact = {(t.code, t.champ): t.valeur for t in lignes if t.contact_id is not None}
    par_lieu = {(t.code, t.champ): t.valeur for t in lignes if t.lieu_id is not None}
    cible_contact = Cible(contact=contact) if contact is not None else None
    cible_lieu = Cible(lieu=lieu) if lieu is not None else None

    remplacements: dict[str, str] = {}
    utilisees: list[Cible] = []
    ecartees: list[Cible] = []

    def noter(liste, cible):
        if cible is not None and cible not in liste:
            liste.append(cible)

    def valide(m, valeurs) -> bool:
        if registre.verifier(m, valeurs).valide:
            return True
        logger.warning("messages perso code=%s ecarte (controles)", m.code)
        return False

    for m in modeles:
        base = {c.nom: getattr(parametres, c.attribut) or "" for c in m.champs}
        avec_contact = {n: par_contact[(m.code, n)] for n in base if (m.code, n) in par_contact}
        avec_lieu = {n: par_lieu[(m.code, n)] for n in base if (m.code, n) in par_lieu}
        retenues = None
        # Du plus précis au plus général : contact (sur l'établissement), établissement.
        if avec_contact:
            valeurs = {**base, **avec_lieu, **avec_contact}
            if valide(m, valeurs):
                retenues = valeurs
                noter(utilisees, cible_contact)
                if avec_lieu:
                    noter(utilisees, cible_lieu)
            else:
                noter(ecartees, cible_contact)
        if retenues is None and avec_lieu:
            valeurs = {**base, **avec_lieu}
            if valide(m, valeurs):
                retenues = valeurs
                noter(utilisees, cible_lieu)
            else:
                noter(ecartees, cible_lieu)
        if retenues is not None:
            for champ in m.champs:
                remplacements[champ.attribut] = retenues[champ.nom]
    ecartees = [c for c in ecartees if c not in utilisees]
    if not remplacements and not ecartees:
        return parametres
    copie = copy.copy(parametres)
    copie._state = copy.copy(parametres._state)
    for attribut, valeur in remplacements.items():
        setattr(copie, attribut, valeur)
    copie.save = _interdit
    copie._mention_personnalisation = _mention(utilisees, ecartees)
    return copie


def mention(parametres) -> str:
    """Phrase d'aperçu laissée par ``personnaliser`` ; vide pour le modèle par défaut."""
    return getattr(parametres, "_mention_personnalisation", "") or ""


__all__ = [
    "TYPE_LIEU", "TYPE_CONTACT", "Cible", "CibleInconnue", "cible_depuis", "chercher",
    "cibles_personnalisees", "textes", "valeurs_heritees", "valeurs_du_niveau",
    "valeurs_depuis", "enregistrer", "revenir", "personnaliser", "mention",
]
