"""Compétence de l'assistant « Remplir une fiche contact depuis un texte collé »
(décision de l'utilisateur du 14/11/2026 ; brief §6.1 « Contact »).

L'utilisatrice colle une signature d'e-mail, un en-tête d'ordonnance recopié, une carte de
visite dictée… L'assistant y relève civilité, nom, prénom, fonction, messageries,
téléphones, adresse, RPPS et ADELI ; il PROPOSE, l'utilisatrice vérifie.

- Le texte collé reste dans ``DemandeIA.entree`` (base locale), jamais dans un journal.
- ``interpreter`` : chaque valeur doit figurer dans le texte collé (adresses et numéros
  comparés sans espaces, points ni tirets ; noms et ville en mots entiers, sans accents ni
  casse) et passer les contrôles de forme du modèle ``Contact`` ; seulement ce qui diffère
  de la fiche, une proposition par champ.
- ``accepter`` écrit le champ par l'édition en ligne de la fiche (mêmes contrôles, même
  journal, sans la valeur).
- Création rapide : la demande n'a pas encore d'objet ; le résultat pré-remplit le
  formulaire de création (``champs_pour_creation``), que l'utilisatrice valide — rien
  n'est créé sans son geste, le contrôle de doublon s'applique.
"""
from __future__ import annotations

import logging
import re
import secrets

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.assistant import services as assistant
from apps.assistant.models import DemandeIA, Proposition, StatutDemande
from apps.assistant.registre import Competence, ErreurDefinitive, ProjetProposition
from apps.socle import edition
from apps.socle.journal import tracer
from connecteurs.ia import RequeteIA

from .models import Contact, TypeContact
from .normalisation import cle as normaliser

logger = logging.getLogger("ortho.referentiels.assistant")

CODE = "referentiels.contact_texte"
LIBELLE = "Remplir une fiche contact depuis un texte collé"
DESCRIPTION = ("Relève dans une signature d'e-mail ou un en-tête collé les coordonnées d'un "
               "contact (téléphones, messageries, adresse, RPPS…) pour compléter sa fiche.")
OBJET_TYPE = "referentiels.contact"
TITRE_BLOC = "L'assistant a lu le texte collé"
LONGUEUR_TEXTE_MAX = 2000
MAX_JETONS = 320

CIVILITES = {"Dr": ("dr", "docteur"), "Pr": ("pr", "professeur"), "Mme": ("mme", "madame"),
             "M.": ("m", "mr", "monsieur"), "Me": ("me", "maitre")}
TYPES_EXPLIQUES = {
    TypeContact.MEDECIN: "médecin", TypeContact.IDEC: "infirmière coordinatrice",
    TypeContact.INFIRMIERE: "infirmière", TypeContact.AIDANT: "aidant",
    TypeContact.TUTEUR_CURATEUR: "tuteur ou curateur", TypeContact.SECRETARIAT: "secrétariat",
    TypeContact.DIETETICIENNE: "diététicienne", TypeContact.NOTAIRE: "notaire",
    TypeContact.AUTRE: "autre",
}

# Champs rendus par le modèle (tous présents, null si le texte n'en dit rien).
CHAMPS_TEXTE = {
    "nom": 120, "prenom": 120, "email": 254, "adresse_apicrypt": 254, "adresse_mssante": 254,
    "telephone_portable": 30, "telephone_fixe": 30, "telephone_secretariat": 30,
    "adresse_ligne1": 200, "adresse_ligne2": 200, "code_postal": 10, "ville": 120,
    "rpps": 20, "adeli": 20,
}

CONSIGNE = (
    "Tu remplis la fiche d'un contact à partir d'un texte collé (signature d'e-mail, en-tête "
    "d'ordonnance, carte de visite). Recopie exactement ce qui est écrit ; null si "
    "l'information n'y est pas. N'invente rien, ne déduis rien. adresse_apicrypt : adresse "
    "en apicrypt.org ; adresse_mssante : adresse en mssante ; email : les autres. "
    "type : la fonction écrite, parmi " + ", ".join(
        f"{code.value} ({texte})" if code.value != texte else code.value
        for code, texte in TYPES_EXPLIQUES.items())
    + " ; type_mots : les mots du texte qui la donnent. Réponds en JSON."
)


def _texte_ou_null(longueur: int) -> dict:
    return {"type": ["string", "null"], "maxLength": longueur}


SCHEMA = {
    "type": "object",
    "properties": {
        "civilite": {"type": ["string", "null"], "enum": [*CIVILITES, None]},
        "nom": _texte_ou_null(120),
        "prenom": _texte_ou_null(120),
        # La citation d'abord : le modèle montre les mots avant de choisir la fonction.
        "type_mots": _texte_ou_null(60),
        "type": {"type": ["string", "null"], "enum": [*TypeContact.values, None]},
        **{nom: _texte_ou_null(longueur) for nom, longueur in CHAMPS_TEXTE.items()
           if nom not in ("nom", "prenom")},
    },
    "required": ["civilite", "nom", "prenom", "type_mots", "type", *[
        n for n in CHAMPS_TEXTE if n not in ("nom", "prenom")]],
    "additionalProperties": False,
}

# Champs de la fiche que l'assistant peut proposer, dans l'ordre de l'écran.
CHAMPS_FICHE = (
    "type", "civilite", "nom", "prenom", "email", "adresse_apicrypt", "adresse_mssante",
    "telephone_portable", "telephone_fixe", "telephone_secretariat", "adresse_numero",
    "adresse_rue", "adresse_complement", "code_postal", "ville", "rpps", "adeli",
)
CHAMPS_TELEPHONE = ("telephone_portable", "telephone_fixe", "telephone_secretariat")
CHAMPS_ADRESSE_ELECTRONIQUE = ("email", "adresse_apicrypt", "adresse_mssante")

MESSAGE_TEXTE_VIDE = "Collez d'abord un texte (signature d'e-mail, en-tête…)."
MESSAGE_TEXTE_LONG = (f"Texte trop long pour l'assistant ({LONGUEUR_TEXTE_MAX} caractères au "
                      "plus) : collez seulement la signature ou l'en-tête.")


# --- Contrôles « la valeur figure dans le texte » --------------------------------------------

_SEPARATEURS = re.compile(r"[\s.\-]+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_TITRES = {"dr", "docteur", "pr", "professeur", "mme", "madame", "m", "mr", "monsieur", "me",
           "maitre", "mlle", "mademoiselle"}


def _compact(texte: str) -> str:
    """Sans espaces, points ni tirets (numéros de téléphone, RPPS, ADELI)."""
    return _SEPARATEURS.sub("", texte or "")


def _mots(texte) -> list[str]:
    return normaliser(texte).split()


def mots_dans(texte: str, valeur: str) -> bool:
    """Tous les mots de ``valeur`` forment une suite de mots entiers de ``texte``, sans
    accents, casse ni ponctuation."""
    cherche = normaliser(valeur)
    return bool(cherche) and f" {cherche} " in f" {normaliser(texte)} "


def nombre_dans(texte: str, chiffres: str) -> bool:
    """Le nombre figure dans le texte compacté, sans chiffre collé avant ni après."""
    return re.search(rf"(?<!\d){re.escape(chiffres)}(?!\d)", _compact(texte)) is not None


def adresses_du_texte(texte: str) -> set[str]:
    return {a.lower().strip(".") for a in _EMAIL.findall(texte or "")}


def numero_national(valeur: str) -> str | None:
    """« 06 12 34 56 78 », « +33 6 12… », « 0033 6… » → « 0612345678 » ; None si ce n'est
    pas un numéro de téléphone français. # DÉCISION PROVISOIRE : le modèle Contact n'a
    pas de validateur de téléphone ; ce contrôle de forme est le seul."""
    brut = re.sub(r"[\s.\-()/]", "", valeur or "")
    brut = brut.replace("+33(0)", "+33")
    if re.fullmatch(r"0[1-9]\d{8}", brut):
        return brut
    trouve = re.fullmatch(r"(?:\+33|0033)([1-9]\d{8})", brut)
    return "0" + trouve[1] if trouve else None


def telephone_dans(texte: str, national: str) -> bool:
    compact = _compact(texte).replace("(0)", "").replace("(", "").replace(")", "")
    reste = national[1:]
    return any(re.search(rf"(?<![\d+]){re.escape(forme)}(?!\d)", compact)
               for forme in (national, "+33" + reste, "0033" + reste))


def format_telephone(national: str) -> str:
    return " ".join(national[i:i + 2] for i in range(0, 10, 2))


def _est_portable(national: str) -> bool:
    return national[:2] in ("06", "07")


def _sans_titre(valeur: str) -> str:
    mots = (valeur or "").split()
    while mots and normaliser(mots[0]) in _TITRES:
        mots = mots[1:]
    return " ".join(mots).strip(" ,;:")


_NUMERO_RUE = re.compile(r"^\s*(\d+\s*(?:bis|ter|quater|[a-d])?)\b[\s,]*(.+)$", re.IGNORECASE)


def _controler(champ: str, valeur: str) -> str | None:
    """Contrôles de forme du modèle Contact (validateurs, longueur, choix) ; None si refusé."""
    try:
        return Contact._meta.get_field(champ).clean(valeur, None)
    except ValidationError:
        return None


def champs_trouves(texte: str, donnees) -> dict[str, str]:
    """{champ de la fiche : valeur} pour ce que le modèle a lu ET qui figure dans le texte
    collé ET passe les contrôles de forme. Tout le reste est écarté. N'écrit rien."""
    if not isinstance(donnees, dict) or not isinstance(texte, str):
        return {}
    trouves: dict[str, str] = {}

    def lu(nom) -> str:
        valeur = donnees.get(nom)
        return valeur.strip() if isinstance(valeur, str) else ""

    civilite = donnees.get("civilite")
    if civilite in CIVILITES and any(f" {v} " in f" {normaliser(texte)} "
                                     for v in CIVILITES[civilite]):
        trouves["civilite"] = civilite

    type_ = donnees.get("type")
    type_mots = lu("type_mots")
    if type_ in TypeContact.values and type_mots and mots_dans(texte, type_mots):
        trouves["type"] = type_

    # Le modèle met parfois le prénom dans le nom (« Jeanne DUPOND ») : on les sépare comme
    # pour l'en-tête d'une ordonnance (mots en capitales = nom ; titres retirés).
    from apps.ordonnances.ia import separer_nom

    nom, prenom = separer_nom(_sans_titre(lu("nom")), _sans_titre(lu("prenom")))
    for champ, valeur in (("nom", nom), ("prenom", prenom)):
        if valeur and mots_dans(texte, valeur):
            trouves[champ] = valeur

    adresses = adresses_du_texte(texte)
    for champ in CHAMPS_ADRESSE_ELECTRONIQUE:
        valeur = lu(champ).lower()
        if not valeur or valeur not in adresses:
            continue
        domaine = valeur.rpartition("@")[2]
        # DÉCISION PROVISOIRE : une adresse Apicrypt est en apicrypt.org, une adresse
        # MSSanté contient « mssante » ; aucune des deux n'est un e-mail ordinaire.
        if champ == "adresse_apicrypt" and "apicrypt" not in domaine:
            continue
        if champ == "adresse_mssante" and "mssante" not in domaine:
            continue
        if champ == "email" and ("apicrypt" in domaine or "mssante" in domaine):
            continue
        trouves[champ] = valeur

    for champ in CHAMPS_TELEPHONE:
        national = numero_national(lu(champ))
        if national is None or not telephone_dans(texte, national):
            continue
        if champ == "telephone_portable" and not _est_portable(national):
            continue
        if champ == "telephone_fixe" and _est_portable(national):
            continue
        trouves[champ] = format_telephone(national)
    # Essai réel du 14/11/2026 : le modèle range parfois le même numéro en « fixe » et en
    # « secrétariat ». Le numéro n'est gardé qu'une fois, comme numéro du secrétariat.
    if trouves.get("telephone_fixe") and             trouves.get("telephone_fixe") == trouves.get("telephone_secretariat"):
        del trouves["telephone_fixe"]

    ligne1 = lu("adresse_ligne1")
    if ligne1 and mots_dans(texte, ligne1):
        decoupe = _NUMERO_RUE.match(ligne1)
        if decoupe:
            trouves["adresse_numero"] = decoupe[1].strip()
            trouves["adresse_rue"] = decoupe[2].strip()
        else:
            trouves["adresse_rue"] = ligne1
    ligne2 = lu("adresse_ligne2")
    if ligne2 and mots_dans(texte, ligne2):
        trouves["adresse_complement"] = ligne2
    code_postal = re.sub(r"\s", "", lu("code_postal"))
    if re.fullmatch(r"\d{5}", code_postal) and nombre_dans(texte, code_postal):
        trouves["code_postal"] = code_postal
    ville = lu("ville")
    if ville and mots_dans(texte, ville):
        trouves["ville"] = ville

    for champ, taille in (("rpps", 11), ("adeli", 9)):
        chiffres = re.sub(r"\s", "", lu(champ))
        if re.fullmatch(rf"\d{{{taille}}}", chiffres) and nombre_dans(texte, chiffres):
            trouves[champ] = chiffres

    return {champ: valeur for champ, valeur in trouves.items()
            if _controler(champ, valeur) is not None}


def _identiques(champ: str, avant, apres: str) -> bool:
    avant = str(avant or "")
    if champ in CHAMPS_TELEPHONE:
        return numero_national(avant) == numero_national(apres) and bool(avant)
    if champ in CHAMPS_ADRESSE_ELECTRONIQUE:
        return avant.strip().lower() == apres.lower()
    return normaliser(avant) == normaliser(apres) and bool(avant.strip())


def _libelle(champ: str) -> str:
    texte = str(Contact._meta.get_field(champ).verbose_name)
    return texte[:1].upper() + texte[1:]


def _affiche(champ: str, valeur: str) -> str:
    if champ == "type":
        return TypeContact(valeur).label
    return valeur


# --- preparer / interpreter ------------------------------------------------------------------


def _texte_de(demande: DemandeIA) -> str:
    entree = demande.entree if isinstance(demande.entree, dict) else {}
    texte = entree.get("texte")
    return texte if isinstance(texte, str) else ""


def preparer(demande: DemandeIA) -> RequeteIA:
    texte = _texte_de(demande).strip()
    if not texte:
        raise ErreurDefinitive("Le texte collé a été effacé : collez-le de nouveau.")
    return RequeteIA(systeme=CONSIGNE, utilisateur=f"Texte :\n{texte[:LONGUEUR_TEXTE_MAX]}",
                     schema=SCHEMA, max_jetons=MAX_JETONS)


def interpreter(demande: DemandeIA, reponse) -> list[ProjetProposition]:
    """Fiche existante : une proposition par champ trouvé et différent de la fiche.
    Création rapide (demande sans objet) : aucune proposition ; le résultat, gardé dans la
    demande, pré-remplit le formulaire de création (``champs_pour_creation``)."""
    contact = demande.objet()
    if not isinstance(contact, Contact):
        return []
    projets = []
    trouves = champs_trouves(_texte_de(demande), reponse.donnees)
    for champ in CHAMPS_FICHE:
        if champ not in trouves:
            continue
        valeur = trouves[champ]
        avant = getattr(contact, champ)
        if _identiques(champ, avant, valeur):
            continue
        if champ == "type" and avant == valeur:
            continue
        explication = "trouvé dans le texte collé"
        if champ == "type":
            explication = f"dans le texte : « {(reponse.donnees.get('type_mots') or '').strip()} »"
        if avant:
            explication += f" — remplace « {_affiche(champ, avant)} »"
        projets.append(ProjetProposition(champ=champ, libelle=_libelle(champ), valeur=valeur,
                                         valeur_affichee=_affiche(champ, valeur),
                                         explication=explication[:300]))
    return projets


# --- accepter -------------------------------------------------------------------------------


def _valeur_saisie(champ: str, valeur) -> str:
    texte = str(valeur if valeur is not None else "").strip()
    if champ in CHAMPS_TELEPHONE:
        national = numero_national(texte)
        if national is None:
            raise ValidationError("Numéro de téléphone français attendu (exemple : "
                                  "06 12 34 56 78).")
        return format_telephone(national)
    if champ == "code_postal" and not re.fullmatch(r"\d{5}", texte):
        raise ValidationError("Le code postal compte 5 chiffres.")
    if champ == "type":
        par_libelle = {normaliser(l): v for v, l in TypeContact.choices}
        return texte if texte in TypeContact.values else par_libelle.get(normaliser(texte), texte)
    if champ in ("rpps", "adeli"):
        return re.sub(r"\s", "", texte)
    return texte


def ecrire_champ(contact: Contact, champ: str, valeur, utilisateur) -> bool:
    """Écrit un champ de la fiche par l'édition en ligne (mêmes contrôles ; journal sans la
    valeur). Rend True si la fiche a changé."""
    if champ not in CHAMPS_FICHE:
        raise ValidationError("Champ inconnu : il ne peut pas être enregistré.")
    contact = Contact.objects.get(pk=contact.pk)
    config = edition.config_pour("referentiels", "contact")
    if config is not None and config.modifiable and not config.modifiable(contact):
        raise ValidationError("Ce contact est archivé : sa fiche n'est plus modifiable.")
    form = edition.formulaire(contact, champ, data={champ: _valeur_saisie(champ, valeur)})
    if not form.is_valid():
        raise ValidationError([m for liste in form.errors.values() for m in liste])
    if not form.has_changed():
        return False
    form.save()
    tracer("modification", contact, utilisateur=utilisateur, champ=champ, source="assistant")
    return True


def accepter(proposition: Proposition, utilisateur, valeur) -> None:
    contact = proposition.objet()
    if not isinstance(contact, Contact):
        raise ValidationError("Ce contact n'existe plus.")
    ecrire_champ(contact, proposition.champ, valeur, utilisateur)


# --- Exemple du mode simulé ------------------------------------------------------------------


def exemple(demande: DemandeIA) -> dict:
    """Réponse d'exemple : ce que de simples motifs retrouvent dans le texte (e-mail,
    téléphone, code postal) ; tout le reste null."""
    texte = _texte_de(demande)
    reponse = {nom: None for nom in SCHEMA["required"]}
    for adresse in sorted(adresses_du_texte(texte)):
        domaine = adresse.rpartition("@")[2]
        champ = ("adresse_apicrypt" if "apicrypt" in domaine
                 else "adresse_mssante" if "mssante" in domaine else "email")
        reponse[champ] = reponse[champ] or adresse
    for brut in re.findall(r"(?:\+33|0033|0)\s*[1-9](?:[\s.\-]*\d{2}){4}", texte):
        national = numero_national(brut)
        if national:
            champ = "telephone_portable" if _est_portable(national) else "telephone_fixe"
            reponse[champ] = reponse[champ] or brut.strip()
    code = re.search(r"(?<!\d)\d{5}(?!\d)", re.sub(r"(?:\+33|0033|0)\s*[1-9](?:[\s.\-]*\d{2}){4}",
                                                   " ", texte))
    if code:
        reponse["code_postal"] = code[0]
    return reponse


# --- Mise en file -----------------------------------------------------------------------------


def _verifier_texte(texte) -> str:
    texte = (texte or "").replace("\r\n", "\n").strip() if isinstance(texte, str) else ""
    if not texte:
        raise ValidationError(MESSAGE_TEXTE_VIDE)
    if len(texte) > LONGUEUR_TEXTE_MAX:
        raise ValidationError(MESSAGE_TEXTE_LONG)
    return texte


def cle_fiche(contact) -> str:
    return f"{CODE}:{contact.pk}"


def demander_pour_fiche(contact: Contact, texte, utilisateur=None) -> DemandeIA | None:
    """Lecture d'un nouveau texte pour une fiche : ce qui était proposé d'après un texte
    précédent est périmé, la lecture précédente encore en file annulée. None si
    l'assistant est éteint. ValidationError si le texte est vide ou trop long."""
    texte = _verifier_texte(texte)
    if not assistant.actif():
        return None
    with transaction.atomic():
        assistant.perimer(contact, competences=CODE, utilisateur=utilisateur)
        return assistant.demander(CODE, objet=contact, entree={"texte": texte},
                                  utilisateur=utilisateur, cle=cle_fiche(contact))


def demander_pour_creation(texte, utilisateur=None) -> DemandeIA | None:
    """Lecture d'un texte pour la création rapide d'un contact (pas encore d'objet)."""
    texte = _verifier_texte(texte)
    if not assistant.actif():
        return None
    return assistant.demander(CODE, entree={"texte": texte, "creation": True},
                              utilisateur=utilisateur,
                              cle=f"{CODE}:creation:{secrets.token_hex(8)}")


def demande_de_creation(pk) -> DemandeIA | None:
    """Demande de création rapide désignée par l'adresse (seulement de cette compétence et
    sans objet)."""
    if not str(pk or "").isdigit():
        return None
    return DemandeIA.objects.filter(pk=int(pk), competence=CODE, objet_type="").first()


def champs_pour_creation(demande: DemandeIA) -> dict[str, str]:
    """Champs trouvés pour pré-remplir le formulaire de création ({} tant que la demande
    n'est pas terminée)."""
    if demande is None or demande.statut != StatutDemande.TERMINEE:
        return {}
    resultat = demande.resultat if isinstance(demande.resultat, dict) else {}
    return champs_trouves(_texte_de(demande), resultat.get("donnees"))


# --- Écran « À vérifier » ---------------------------------------------------------------------


def titre_objet(contact) -> str:
    return f"Fiche contact {contact}"


def url_objet(contact) -> str:
    return reverse("referentiels:contact", args=[contact.pk]) + "#assistant-texte"


COMPETENCE = Competence(
    code=CODE, libelle=LIBELLE, preparer=preparer, interpreter=interpreter, accepter=accepter,
    exemple=exemple, titre_objet=titre_objet, url_objet=url_objet, description=DESCRIPTION)
