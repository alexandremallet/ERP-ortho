"""Registre des modèles de messages (écran « Messages », proposition G acceptée le
14/11/2026 : « le texte à gauche, l'aperçu à droite avec un patient d'exemple »).

Chaque application déclare ses messages dans son ``AppConfig.ready()`` :

    from apps.documents.modeles_messages import ModeleMessage, champ_parametre, declarer
    declarer(ModeleMessage(code="relances.relance_1", groupe="Relances", ...))

- Les textes restent où ils vivent (paramètres de chaque application) : un champ se lit et
  s'écrit par les fonctions fournies par l'application (``ChampMessage.lire`` et
  ``ecrire``) ; la validation est celle de l'application (``ModeleMessage.valider``).
- L'aperçu (``ModeleMessage.apercu``) est produit par le MÊME code de composition que
  les vrais envois, avec un exemple entièrement fictif (patient « EXEMPLE Paul »,
  facture « 2026-0000 ») : jamais un enregistrement de la base. Quand la composition lit
  ses paramètres ou ses objets en base, l'application compose dans une transaction
  annulée (``transaction_annulee``) : rien n'est gardé.
- Ce module ajoute des contrôles communs, en mots simples : accolades, variables
  inconnues ou obligatoires (avant la validation de l'application), puis des
  avertissements (référence de paiement, date demandée au médecin). L'alerte « mots
  médicaux » a été retirée à la demande de l'utilisateur (décision D94 du 15/11/2026) ;
  les messages proposés par défaut ne contiennent toujours aucune donnée clinique.

Rien ici n'envoie quoi que ce soit.
"""
from __future__ import annotations

import logging
import re
import string
import unicodedata
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models, transaction

logger = logging.getLogger("ortho.documents.messages")

# Ordre d'affichage des groupes dans la liste de l'écran.
GROUPES = ("Factures", "Relances", "Médecins", "Comptes rendus", "Visites")

# À qui s'adresse le message : décide des contrôles communs.
PUBLIC_FAMILLE = "famille"            # payeur, famille, tuteur, notaire
PUBLIC_ETABLISSEMENT = "etablissement"
PUBLIC_MEDECIN = "medecin"
PUBLICS = (PUBLIC_FAMILLE, PUBLIC_ETABLISSEMENT, PUBLIC_MEDECIN)

# Courte liste de mots qui trahissent une donnée de santé. Elle ne sert plus à l'écran
# « Messages » (alerte retirée, décision D94 du 15/11/2026) ; elle sert encore de
# garde-fou à l'assistant de reformulation (``reformulation.py``), qui ne doit jamais
# AJOUTER de mot médical à un texte.
MOTS_CLINIQUES = (
    "déglutition", "dysphagie", "diagnostic", "pathologie", "fausse route",
    "fausses routes", "pneumopathie", "aphasie", "dysarthrie", "démence", "Alzheimer",
    "Parkinson", "AVC", "ALD", "affection de longue durée", "cancer", "gastrostomie",
    "sonde",
)

# Formules qui demanderaient au médecin une date précise pour l'ordonnance (brief §1 et
# §6.3 : aucun message ne demande de dater une ordonnance d'un autre jour que celui où
# il la rédige). « datée du jour où vous la rédigez » reste permise.
_FORMULES_DATE = (
    re.compile(r"antidat", re.IGNORECASE),
    re.compile(r"r[ée]troacti", re.IGNORECASE),
    re.compile(r"date\s+ant[ée]rieure", re.IGNORECASE),
    re.compile(r"\bdat[ée]es?\s+(?:d'|d’)?avant", re.IGNORECASE),
    re.compile(r"\bdat[ée]es?\s+de\s+la\s+veille", re.IGNORECASE),
    re.compile(r"\bdat[ée]es?\s+(?:du|au|le)\s+"
               r"(?!jour\s+o[uù]\s|jour\s+de\s+(?:sa\s+)?r[ée]daction)", re.IGNORECASE),
)
AVERTISSEMENT_DATE = ("Ce texte semble demander une date précise pour l'ordonnance. Règle : "
                      "on ne demande jamais au médecin de dater une ordonnance d'un autre "
                      "jour que celui où il la rédige (seule formule permise : « datée du "
                      "jour où vous la rédigez »).")


class MessageInconnu(LookupError):
    """Aucun message déclaré sous ce code."""


@dataclass(frozen=True)
class Variable:
    """Une variable permise, avec son explication en mots simples."""

    nom: str
    explication: str

    @property
    def jeton(self) -> str:
        return "{" + self.nom + "}"


@dataclass(frozen=True)
class ChampMessage:
    """Un texte modifiable d'un message (objet, corps…).

    ``lire()`` rend la valeur enregistrée, ``ecrire(valeur)`` l'enregistre (après la
    validation du message), ``defaut()`` rend le texte d'origine. ``variables`` : celles
    que l'écran propose (boutons) et accepte ; ``obligatoires`` : celles exigées.
    ``reference`` : le brief demande que la référence de paiement figure dans ce champ.
    """

    nom: str
    libelle: str
    lire: Callable[[], str]
    ecrire: Callable[[str], None]
    defaut: Callable[[], str]
    variables: tuple[Variable, ...] = ()
    obligatoires: tuple[str, ...] = ()
    multiligne: bool = True
    longueur_max: int | None = None
    reference: bool = False
    aide: str = ""
    # Vrai : toute variable est admise par ce contrôle (l'application seule décide).
    variables_libres: bool = False
    # Ligne de paramètres et attribut qui portent ce texte (``champ_parametre``) : la
    # personnalisation par établissement ou par contact (décision D100) remplace cet
    # attribut sur une copie non enregistrée des paramètres, au moment de l'envoi.
    modele_parametres: type | None = None
    attribut: str = ""

    @property
    def noms_variables(self) -> frozenset[str]:
        return frozenset(v.nom for v in self.variables)


@dataclass(frozen=True)
class ApercuMessage:
    """Rendu d'un message avec l'exemple fictif. ``lettre_html`` : la lettre telle
    qu'imprimée (courrier), affichée dans un cadre isolé ; ``remarques`` : précisions
    utiles (« après un décès, … »)."""

    objet: str
    corps: str
    pieces: tuple[str, ...] = ()
    lettre_html: str = ""
    remarques: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModeleMessage:
    code: str
    groupe: str
    libelle: str
    quand: str | Callable[[], str]
    destinataire: str
    champs: tuple[ChampMessage, ...]
    apercu: Callable[[dict], ApercuMessage]
    # Validation de l'application : valeurs {champ: texte} → {champ ou "": [messages]}.
    valider: Callable[[dict], dict] | None = None
    public: str = PUBLIC_FAMILLE
    # Variables qui portent la référence de paiement (une suffit).
    variables_reference: tuple[str, ...] = ("reference",)
    controle_date_ordonnance: bool = False
    # Une phrase sur l'exemple fictif de l'aperçu.
    exemple: str = ""

    @property
    def phrase_quand(self) -> str:
        if callable(self.quand):
            try:
                return str(self.quand())
            except Exception as exc:  # jamais l'écran cassé par un paramètre illisible
                logger.warning("messages quand code=%s illisible (%s)", self.code,
                               type(exc).__name__)
                return ""
        return self.quand

    def champ(self, nom: str) -> ChampMessage:
        for champ in self.champs:
            if champ.nom == nom:
                return champ
        raise KeyError(nom)


# --- Registre ---------------------------------------------------------------------------

_modeles: dict[str, ModeleMessage] = {}


def declarer(modele: ModeleMessage) -> None:
    """Déclare un message ; un nouvel appel avec le même code remplace."""
    if not modele.code or len(modele.code) > 80 or "/" in modele.code:
        raise ImproperlyConfigured("Le code d'un message fait 1 à 80 caractères, sans « / ».")
    if modele.groupe not in GROUPES:
        raise ImproperlyConfigured(f"Groupe inconnu : « {modele.groupe} ».")
    if modele.public not in PUBLICS:
        raise ImproperlyConfigured(f"Public inconnu : « {modele.public} ».")
    noms = [c.nom for c in modele.champs]
    if not noms or len(set(noms)) != len(noms):
        raise ImproperlyConfigured(f"{modele.code} : champs absents ou en double.")
    if not callable(modele.apercu):
        raise ImproperlyConfigured(f"{modele.code} : `apercu` doit être une fonction.")
    _modeles[modele.code] = modele


def modele(code: str) -> ModeleMessage:
    try:
        return _modeles[code]
    except KeyError:
        raise MessageInconnu(f"Message inconnu : « {code} ».") from None


def tous() -> list[ModeleMessage]:
    """Tous les messages, groupe par groupe, dans l'ordre de déclaration."""
    ordre = {code: rang for rang, code in enumerate(_modeles)}
    return sorted(_modeles.values(),
                  key=lambda m: (GROUPES.index(m.groupe), ordre[m.code]))


def par_groupe() -> list[tuple[str, list[ModeleMessage]]]:
    resultat: dict[str, list[ModeleMessage]] = {}
    for m in tous():
        resultat.setdefault(m.groupe, []).append(m)
    return list(resultat.items())


# --- Valeurs ----------------------------------------------------------------------------


def _normaliser(texte, multiligne: bool) -> str:
    texte = str(texte or "").replace("\r\n", "\n").replace("\r", "\n")
    if not multiligne:
        texte = " ".join(texte.split("\n"))
    return texte


def valeurs_enregistrees(m: ModeleMessage) -> dict[str, str]:
    return {c.nom: c.lire() or "" for c in m.champs}


def valeurs_origine(m: ModeleMessage) -> dict[str, str]:
    return {c.nom: c.defaut() or "" for c in m.champs}


def valeurs_depuis(m: ModeleMessage, donnees) -> dict[str, str]:
    """Valeurs saisies (formulaire) ; un champ absent garde sa valeur enregistrée."""
    enregistrees = None
    valeurs = {}
    for c in m.champs:
        if c.nom in donnees:
            valeurs[c.nom] = _normaliser(donnees.get(c.nom), c.multiligne)
        else:
            if enregistrees is None:
                enregistrees = valeurs_enregistrees(m)
            valeurs[c.nom] = enregistrees[c.nom]
    return valeurs


# --- Contrôles ----------------------------------------------------------------------------


def variables_du_texte(texte: str) -> set[str]:
    """Noms des variables {…} d'un texte ; ValueError si une accolade est mal fermée."""
    noms = set()
    for _, nom, _, _ in string.Formatter().parse(texte or ""):
        if nom is None:
            continue
        noms.add(nom.split(".")[0].split("[")[0].split("!")[0].split(":")[0])
    return noms


def _liste(noms) -> str:
    return ", ".join("{" + n + "}" for n in sorted(noms))


def _sans_accents(texte: str) -> str:
    decompose = unicodedata.normalize("NFD", texte or "")
    return "".join(c for c in decompose if not unicodedata.combining(c)).lower()


_MOTIFS_CLINIQUES = tuple(
    (mot, re.compile(r"(?<![\w])" + re.escape(_sans_accents(mot)) + r"s?(?![\w])"))
    for mot in MOTS_CLINIQUES
)


def mots_cliniques(texte: str) -> list[str]:
    """Mots de la liste d'alerte présents dans le texte (forme de la liste)."""
    plat = _sans_accents(texte)
    return [mot for mot, motif in _MOTIFS_CLINIQUES if motif.search(plat)]


def demande_une_date(texte: str) -> bool:
    return any(motif.search(texte or "") for motif in _FORMULES_DATE)


def controles_du_champ(champ: ChampMessage, texte: str) -> list[str]:
    """Contrôles communs, en mots simples, avant la validation de l'application."""
    if not (texte or "").strip():
        return ["Ce texte ne peut pas être vide."]
    erreurs = []
    if champ.longueur_max and len(texte) > champ.longueur_max:
        erreurs.append(f"Ce texte est trop long : {champ.longueur_max} caractères au plus "
                       f"(il en a {len(texte)}).")
    try:
        trouvees = variables_du_texte(texte)
    except ValueError:
        return erreurs + ["Une accolade est mal fermée. Une variable s'écrit entre deux "
                          "accolades, par exemple {reference} ; utilisez les boutons des "
                          "variables sous le champ."]
    if any(not nom or nom.isdigit() for nom in trouvees):
        return erreurs + ["Des accolades vides ou un chiffre entre accolades : une variable "
                          "se nomme, par exemple {reference}."]
    if not champ.variables_libres:
        inconnues = trouvees - champ.noms_variables
        if inconnues:
            possibles = _liste(champ.noms_variables) or "aucune"
            mot = "La variable" if len(inconnues) == 1 else "Les variables"
            verbe = "n'existe pas" if len(inconnues) == 1 else "n'existent pas"
            erreurs.append(f"{mot} {_liste(inconnues)} {verbe} dans ce texte. Variables "
                           f"possibles : {possibles}.")
    manquantes = [n for n in champ.obligatoires if n not in trouvees]
    if manquantes:
        if len(manquantes) == 1:
            erreurs.append(f"La variable {_liste(manquantes)} est obligatoire dans ce texte : "
                           "remettez-la (bouton sous le champ).")
        else:
            erreurs.append(f"Les variables {_liste(manquantes)} sont obligatoires dans ce "
                           "texte : remettez-les (boutons sous le champ).")
    return erreurs


def _simplifier(message: str) -> str:
    """Message d'erreur de l'application, rendu plus lisible quand on le reconnaît."""
    message = str(message)
    trouve = re.search(r"champs variables attendus \[(.*?)\], trouvés \[(.*?)\]", message)
    if trouve:
        attendus = set(re.findall(r"'([^']+)'", trouve.group(1)))
        trouves = set(re.findall(r"'([^']+)'", trouve.group(2)))
        morceaux = []
        if trouves - attendus:
            morceaux.append(f"variable non permise ici : {_liste(trouves - attendus)}")
        if attendus - trouves:
            morceaux.append(f"variable obligatoire absente : {_liste(attendus - trouves)}")
        if morceaux:
            return "Texte refusé : " + " ; ".join(morceaux) + "."
    if "format ou conversion interdits" in message:
        return "Une variable s'écrit seulement {nom}, sans « : » ni « ! » à l'intérieur."
    return message


@dataclass
class Verification:
    """Résultat des contrôles : ``erreurs`` bloquent l'enregistrement et l'aperçu ;
    ``avertissements`` informent. Clé "" : le message entier."""

    erreurs: dict[str, list[str]] = field(default_factory=dict)
    avertissements: dict[str, list[str]] = field(default_factory=dict)

    @property
    def valide(self) -> bool:
        return not any(self.erreurs.values())

    def ajouter(self, cible: dict, nom: str, messages) -> None:
        for message in messages:
            liste = cible.setdefault(nom, [])
            if message not in liste:
                liste.append(message)


def avertissements_communs(m: ModeleMessage, valeurs: dict[str, str],
                           en_erreur=frozenset()) -> dict[str, list[str]]:
    """Avertissements non bloquants ; ``en_erreur`` : champs déjà refusés (la référence
    n'y est pas signalée deux fois)."""
    resultat: dict[str, list[str]] = {}
    for champ in m.champs:
        texte = valeurs.get(champ.nom, "")
        liste = []
        if champ.reference and champ.nom not in en_erreur:
            try:
                presentes = variables_du_texte(texte)
            except ValueError:
                presentes = set()
            exigee_par_l_application = any(v in champ.obligatoires
                                           for v in m.variables_reference)
            if not presentes & set(m.variables_reference) and not exigee_par_l_application:
                liste.append(f"La référence de paiement {_liste(m.variables_reference[:1])} "
                             "n'est pas dans ce texte : elle doit figurer dans chaque message "
                             "pour que le paiement se rattache à la bonne facture.")
        if m.controle_date_ordonnance and demande_une_date(texte):
            liste.append(AVERTISSEMENT_DATE)
        if liste:
            resultat[champ.nom] = liste
    return resultat


def verifier(m: ModeleMessage, valeurs: dict[str, str]) -> Verification:
    """Contrôles communs, puis validation de l'application, puis avertissements."""
    verification = Verification()
    for champ in m.champs:
        erreurs = controles_du_champ(champ, valeurs.get(champ.nom, ""))
        if erreurs:
            verification.ajouter(verification.erreurs, champ.nom, erreurs)
    if verification.valide and m.valider is not None:
        try:
            erreurs_app = m.valider(dict(valeurs)) or {}
        except ValidationError as exc:
            erreurs_app = {"": list(exc.messages)}
        for nom, messages in erreurs_app.items():
            cible = nom if nom in {c.nom for c in m.champs} else ""
            verification.ajouter(verification.erreurs, cible,
                                 [_simplifier(x) for x in messages])
    en_erreur = frozenset(n for n, x in verification.erreurs.items() if x)
    for nom, messages in avertissements_communs(m, valeurs, en_erreur).items():
        verification.ajouter(verification.avertissements, nom, messages)
    return verification


# --- Aperçu -------------------------------------------------------------------------------


MESSAGE_APERCU_IMPOSSIBLE = "L'aperçu n'a pas pu être construit avec ce texte."


def composer_apercu(m: ModeleMessage, valeurs: dict[str, str],
                    verification: Verification | None = None
                    ) -> tuple[ApercuMessage | None, str]:
    """(aperçu, explication) : l'aperçu n'est construit que si le texte est valide."""
    verification = verification or verifier(m, valeurs)
    if not verification.valide:
        return None, ("Aperçu impossible tant que le texte contient une erreur : corrigez "
                      "d'abord ce qui est signalé en rouge.")
    try:
        return m.apercu(dict(valeurs)), ""
    except (ValidationError, ValueError, KeyError, IndexError) as exc:
        # Erreur de composition du métier (référence absente, paramètres du cabinet
        # incomplets…) : message court, jamais de données.
        texte = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        logger.info("messages apercu code=%s refuse (%s)", m.code, type(exc).__name__)
        if isinstance(exc, (KeyError, IndexError)) or not texte:
            return None, MESSAGE_APERCU_IMPOSSIBLE
        return None, f"{MESSAGE_APERCU_IMPOSSIBLE} {texte[:300]}"
    except Exception as exc:  # jamais l'écran cassé par l'aperçu
        logger.warning("messages apercu code=%s en échec (%s)", m.code, type(exc).__name__)
        return None, MESSAGE_APERCU_IMPOSSIBLE


# --- Enregistrement -----------------------------------------------------------------------


def enregistrer(m: ModeleMessage, valeurs: dict[str, str], utilisateur=None) -> list[str]:
    """Enregistre les champs changés après vérification ; rend leurs noms.

    Lève ValidationError({champ: [messages]}) si le texte est refusé. Journal : « modèle
    de message modifié », avec le code du message et le nom du champ, jamais le texte.
    """
    from apps.socle.journal import tracer

    verification = verifier(m, valeurs)
    if not verification.valide:
        raise ValidationError({nom or "__all__": messages
                               for nom, messages in verification.erreurs.items() if messages})
    enregistrees = valeurs_enregistrees(m)
    changes = [c for c in m.champs if valeurs[c.nom] != enregistrees[c.nom]]
    with transaction.atomic():
        for champ in changes:
            champ.ecrire(valeurs[champ.nom])
            tracer("modele_message_modifie", utilisateur=utilisateur, code=m.code,
                   champ=champ.nom)
    if changes:
        logger.info("messages modele code=%s champs=%d enregistres", m.code, len(changes))
    return [c.nom for c in changes]


# --- Aides pour les applications ----------------------------------------------------------


class _Annulation(Exception):
    pass


@contextmanager
def transaction_annulee():
    """Bloc dont toutes les écritures en base sont annulées à la sortie (aperçu composé
    par un code qui lit ses paramètres ou ses objets en base)."""
    try:
        with transaction.atomic():
            yield
            raise _Annulation
    except _Annulation:
        pass


def parametres_sans_creer(modele_parametres: type[models.Model]) -> models.Model:
    """Ligne unique de paramètres, sans la créer si elle manque (valeurs par défaut)."""
    pk = getattr(modele_parametres, "PK_UNIQUE", 1)
    return (modele_parametres._default_manager.filter(pk=pk).first()
            or modele_parametres(pk=pk))


def parametres_avec(modele_parametres: type[models.Model], valeurs: dict) -> models.Model:
    """Copie NON enregistrée des paramètres, avec les valeurs saisies."""
    instance = parametres_sans_creer(modele_parametres)
    for nom, valeur in valeurs.items():
        setattr(instance, nom, valeur)
    return instance


def ecrire_parametres(modele_parametres: type[models.Model], valeurs: dict) -> None:
    """Enregistre ces champs de la ligne unique de paramètres (créée au besoin)."""
    instance = modele_parametres.charger()
    for nom, valeur in valeurs.items():
        setattr(instance, nom, valeur)
    instance.save(update_fields=list(valeurs))


def champ_parametre(modele_parametres: type[models.Model], nom: str, libelle: str,
                    **options) -> ChampMessage:
    """Champ d'un message stocké dans une ligne unique de paramètres (``charger()``)."""
    champ_modele = modele_parametres._meta.get_field(nom)
    options.setdefault("multiligne", isinstance(champ_modele, models.TextField))
    options.setdefault("longueur_max", getattr(champ_modele, "max_length", None))
    return ChampMessage(
        nom=nom, libelle=libelle,
        lire=lambda: getattr(parametres_sans_creer(modele_parametres), nom) or "",
        ecrire=lambda valeur: ecrire_parametres(modele_parametres, {nom: valeur}),
        defaut=lambda: champ_modele.get_default() or "",
        modele_parametres=modele_parametres, attribut=nom,
        **options,
    )


def validation_parametres(modele_parametres: type[models.Model],
                          attribuer: Callable[[str], str] | None = None) -> Callable:
    """Validation par l'application : ``full_clean`` d'une copie non enregistrée des
    paramètres portant les valeurs saisies (validateurs des champs et ``clean()``).
    ``attribuer(message)`` : champ visé par une erreur générale (sinon le message)."""

    def valider(valeurs: dict) -> dict[str, list[str]]:
        instance = parametres_avec(modele_parametres, valeurs)
        autres = [f.name for f in modele_parametres._meta.concrete_fields
                  if f.name not in valeurs]
        try:
            instance.full_clean(exclude=autres, validate_unique=False)
        except ValidationError as exc:
            erreurs: dict[str, list[str]] = {}
            for nom, messages in exc.message_dict.items():
                for message in messages:
                    cible = nom if nom in valeurs else ""
                    if not cible and attribuer is not None:
                        cible = attribuer(message) or ""
                    erreurs.setdefault(cible if cible in valeurs else "", []).append(message)
            return erreurs
        return {}

    return valider


__all__ = [
    "GROUPES", "PUBLIC_FAMILLE", "PUBLIC_ETABLISSEMENT", "PUBLIC_MEDECIN", "MOTS_CLINIQUES",
    "Variable", "ChampMessage", "ApercuMessage", "ModeleMessage", "MessageInconnu",
    "Verification", "declarer", "modele", "tous", "par_groupe", "valeurs_enregistrees",
    "valeurs_origine", "valeurs_depuis", "variables_du_texte", "mots_cliniques",
    "demande_une_date", "verifier", "composer_apercu", "enregistrer", "transaction_annulee",
    "parametres_sans_creer", "parametres_avec", "ecrire_parametres", "champ_parametre",
    "validation_parametres",
]
