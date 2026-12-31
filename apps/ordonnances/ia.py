"""Compétence de l'assistant « Lire l'ordonnance » (décisions D60 et D61 ; brief §6.3
« Contrôle dès réception », §7 « Contrôle des ordonnances »).

L'assistant lit la photo de l'ordonnance et PROPOSE de remplir son contrôle ;
l'utilisateur vérifie et accepte. Règles tenues ici :

- déclenchement à chaque import (``services.importer_ordonnance``, point commun de la
  photo, de la pièce jointe d'une demande et de l'ordonnance corrigée reçue), si
  l'assistant est allumé, et par le bouton « Relire avec l'assistant » de la fiche ;
- ``preparer`` relit l'image du document au moment du traitement (jamais d'image dans
  la demande), la réduit (``apps.assistant.images.reduire``) ;
- ``interpreter`` ne propose que ce qui diffère de ce qui est déjà saisi, et n'écrit rien ;
- ``accepter`` applique par les services des ordonnances (les mêmes que les cases de
  l'écran) et de l'édition des contacts. L'assistant ne lance JAMAIS le contrôle
  lui-même, ne modifie jamais le fichier de l'ordonnance et ne la déplace jamais ;
- médecin absent du logiciel, ou plusieurs fiches possibles (décision D79) : ``apres``
  dépose une fiche à relire (``apps.referentiels.fiches_proposees``), jamais une création
  directe ; créée ou choisie, elle devient le prescripteur de l'ordonnance ;
- zone ALD d'une ordonnance sans partie ni mention ALD (décision D80, qui prime sur la
  règle 3 du brief §7) : reprise de la fiche du patient, sinon choix de l'utilisateur
  (ALD, Hors ALD, Inconnu) — voir ``_propositions_zone`` ;
- journal et journaux techniques : identifiants et noms de champ seulement, jamais le
  texte lu ni un nom.
"""
from __future__ import annotations

import dataclasses
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta

from django.core.exceptions import ValidationError

from apps.assistant import services as assistant
from apps.assistant.images import reduire
from apps.assistant.models import STATUTS_OUVERTS, DemandeIA, ParametresIA, Proposition
from apps.assistant.registre import Competence, ErreurDefinitive, ProjetProposition
from apps.socle import horloge
from apps.socle.journal import tracer
from connecteurs.ia import TYPES_IMAGES, ErreurIA, RequeteIA

from .models import Ordonnance, ZoneALD

logger = logging.getLogger("ortho.ordonnances.assistant")

CODE = "ordonnances.lecture"
LIBELLE = "Lire l'ordonnance"
LIBELLE_BOUTON = "Relire avec l'assistant"
OBJET_TYPE = "ordonnances.ordonnance"

# --- Question posée au modèle --------------------------------------------------------------
# Consigne et schéma éprouvés sur le modèle local (Gemma 4) avec des ordonnances
# inventées. Chaque jeton lu coûte du temps (0,15 s) : ne pas allonger la consigne.

CONSIGNE = (
    "Tu lis la photo d'une ordonnance médicale française pour préremplir un formulaire. "
    "Tu recopies seulement ce qui est écrit ; si une information est absente ou "
    "illisible, tu réponds null. Tu n'inventes jamais. « signature_presente » est vrai "
    "seulement si une signature manuscrite ou un paraphe est visible. "
    "« mention_a_domicile » est vrai seulement si les mots « à domicile » sont écrits. "
    "« zone_ald » : « ald » si la prescription est écrite dans la partie haute d'une "
    "ordonnance bizone (affection de longue durée) ou porte la mention ALD ; « hors_ald » "
    "si elle est dans la partie basse ; « pas_de_zone » si l'ordonnance n'a pas de zones. "
    "Réponds en JSON."
)
QUESTION = "Lis cette ordonnance."
ZONES_LUES = ("ald", "hors_ald", "pas_de_zone", "incertain")
_TEXTE = {"type": ["string", "null"]}
CHAMPS_TEXTE = ("date_ordonnance", "medecin_nom", "medecin_prenom", "rpps", "patient_nom",
                "patient_prenom", "patient_naissance", "texte_prescription")
SCHEMA = {
    "type": "object",
    "properties": {
        **{nom: dict(_TEXTE) for nom in CHAMPS_TEXTE},
        "signature_presente": {"type": "boolean"},
        "mention_a_domicile": {"type": "boolean"},
        "zone_ald": {"type": "string", "enum": list(ZONES_LUES)},
        "lisible": {"type": "boolean"},
    },
    "required": [*CHAMPS_TEXTE, "signature_presente", "mention_a_domicile", "zone_ald",
                 "lisible"],
    "additionalProperties": False,
}
MAX_JETONS = 400

MESSAGE_PAS_UNE_PHOTO = ("L'assistant ne sait lire que les photos (PNG, JPEG ou WebP) : "
                         "cette ordonnance est un PDF ou un fichier qu'il ne sait pas ouvrir.")
MESSAGE_FICHIER_ALTERE = ("Le fichier de l'ordonnance est introuvable ou abîmé : l'assistant "
                          "ne peut pas le lire.")
MESSAGE_INFORMATION = ("Ceci est une information à vérifier, pas une valeur à enregistrer : "
                       "touchez « Ignorer » une fois vérifié.")

# --- Champs des propositions ------------------------------------------------------------------

CASES_OUI_NON = ("signature_presente", "prescripteur_identifie", "patient_identifie",
                 "libelle_conforme", "mention_a_domicile")
INFO = "info_"  # préfixe des propositions seulement informatives (à ignorer une fois vues)
CHAMP_CREER_MEDECIN = "prescripteur_creer"
PREFIXE_RPPS = "prescripteur_rpps:"

LIBELLES = {
    "signature_presente": "Signature du prescripteur présente",
    "prescripteur_identifie": "Prescripteur identifié",
    "patient_identifie": "Patient identifié",
    "libelle_conforme": "Libellé de la prescription conforme",
    "zone_ald": "Zone ALD",
    "mention_a_domicile": "Mention « à domicile »",
    "date_ordonnance": "Date de l'ordonnance",
    "indication": "Texte de la prescription",
    "prescripteur": "Prescripteur",
}
AFFICHAGE_ZONE = {ZoneALD.ALD: "Partie ALD", ZoneALD.HORS_ALD: "Hors ALD"}


def cle(ordonnance) -> str:
    """Clé de la demande de lecture : une seule lecture ouverte par ordonnance."""
    return f"{CODE}:{ordonnance.pk}"


# --- Lecture des valeurs rendues par le modèle -----------------------------------------------

MOIS = ("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
        "septembre", "octobre", "novembre", "decembre")
MOIS_AFFICHES = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                 "septembre", "octobre", "novembre", "décembre")
_MOIS_ABREGES = {"janv": 1, "jan": 1, "fev": 2, "fevr": 2, "avr": 4, "juil": 7, "sep": 9,
                 "sept": 9, "oct": 10, "nov": 11, "dec": 12}
_TITRES = {"dr", "docteur", "pr", "professeur", "m", "mr", "mme", "mlle", "monsieur",
           "madame", "mademoiselle"}


def _cle(texte) -> str:
    from apps.referentiels.normalisation import cle as cle_rapprochement

    return cle_rapprochement(texte)


def _mots(texte) -> set[str]:
    return set(_cle(texte).split())


def _numero_mois(mot: str) -> int | None:
    mot = _cle(mot).replace(" ", "")
    if mot in MOIS:
        return MOIS.index(mot) + 1
    return _MOIS_ABREGES.get(mot)


def _annee(texte: str) -> int:
    annee = int(texte)
    if len(texte) == 2:
        # « 03/03/40 » : une année à deux chiffres au-delà de l'an prochain est du XXe siècle.
        siecle = 2000 if 2000 + annee <= horloge.aujourdhui().year + 1 else 1900
        annee += siecle
    return annee


def _date_valide(annee: int, mois: int, jour: int) -> date | None:
    if not 1900 <= annee <= 2100:
        return None
    try:
        return date(annee, mois, jour)
    except ValueError:
        return None


def lire_date(texte) -> date | None:
    """Date écrite à la française ou en chiffres : « 12 mars 2026 », « 1er avril 2026 »,
    « jeudi 12 mars 2026 », « 03/03/2026 », « 3.3.26 », « 2026-03-12 ». None sinon."""
    if isinstance(texte, date):
        return texte
    if not isinstance(texte, str) or not texte.strip():
        return None
    brut = texte.strip()
    trouve = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", brut)
    if trouve:
        return _date_valide(int(trouve[1]), int(trouve[2]), int(trouve[3]))
    trouve = re.search(r"\b(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4}|\d{2})\b", brut)
    if trouve:
        return _date_valide(_annee(trouve[3]), int(trouve[2]), int(trouve[1]))
    simple = _cle(brut)  # minuscules, sans accent ni ponctuation : « 1er avril 2026 »
    trouve = re.search(r"\b(\d{1,2})(?:er)?\s+([a-z]+)\s+(\d{4})\b", simple)
    if trouve:
        mois = _numero_mois(trouve[2])
        if mois is not None:
            return _date_valide(int(trouve[3]), mois, int(trouve[1]))
    return None


def lire_rpps(texte) -> str | None:
    """Numéro RPPS : exactement 11 chiffres (espaces tolérés), sinon None."""
    if not isinstance(texte, str):
        return None
    chiffres = re.sub(r"\D", "", texte)
    return chiffres if len(chiffres) == 11 else None


def _nettoyer(texte) -> str:
    if not isinstance(texte, str):
        return ""
    return re.sub(r"\s+", " ", texte).strip(" ,;:")


def _sans_titre(mots: list[str]) -> list[str]:
    while mots and _cle(mots[0]).replace(" ", "") in _TITRES:
        mots = mots[1:]
    return mots


def _est_majuscule(mot: str) -> bool:
    lettres = [c for c in mot if c.isalpha()]
    return len(lettres) >= 2 and all(c.isupper() for c in lettres)


def separer_nom(nom, prenom, *, prenom_d_abord: bool = False) -> tuple[str, str]:
    """(nom, prénom) à partir de ce que le modèle a lu, qui met parfois le prénom dans le
    nom (« Alexis REGULFICTIF ») : les mots en capitales sont le nom, les autres le
    prénom. Titres (« Dr », « Mme »…) retirés.

    Sans capitales pour trancher (« Alexis Regulfictif ») : avec ``prenom_d_abord``, le
    premier mot est le prénom (en-tête « Docteur Prénom Nom ») ; sinon tout reste dans
    le nom. # DÉCISION PROVISOIRE
    """
    mots_nom = _sans_titre(_nettoyer(nom).split())
    mots_prenom = _sans_titre(_nettoyer(prenom).split())
    if not mots_nom and len(mots_prenom) >= 2:
        mots_nom, mots_prenom = mots_prenom, []
    if mots_prenom:
        # Prénom aussi recopié dans le nom : on l'en retire.
        a_retirer = {_cle(m) for m in mots_prenom}
        restants = [m for m in mots_nom if _cle(m) not in a_retirer]
        if restants:
            mots_nom = restants
    elif len(mots_nom) >= 2:
        capitales = [m for m in mots_nom if _est_majuscule(m)]
        autres = [m for m in mots_nom if not _est_majuscule(m)]
        if capitales and autres:
            mots_nom, mots_prenom = capitales, autres
        elif prenom_d_abord:
            mots_nom, mots_prenom = mots_nom[1:], mots_nom[:1]
    return " ".join(mots_nom), " ".join(mots_prenom)


def _personne(nom: str, prenom: str) -> str:
    """« NOM Prénom », comme les références du logiciel."""
    return " ".join(x for x in (nom.upper(), prenom) if x)


def _medecin(nom: str, prenom: str, rpps: str | None = None) -> str:
    texte = "Dr " + " ".join(x for x in (prenom, nom.upper()) if x)
    return f"{texte} (RPPS {rpps})" if rpps else texte


def _jjmmaaaa(valeur: date | None) -> str:
    return valeur.strftime("%d/%m/%Y") if valeur else ""


def _oui_non(valeur) -> str:
    return {True: "Oui", False: "Non"}.get(valeur, "non renseigné")


def _tronque(texte: str, longueur: int = 120) -> str:
    texte = _nettoyer(texte)
    return texte if len(texte) <= longueur else texte[: longueur - 1] + "…"


# --- Mise en file ---------------------------------------------------------------------------


def type_image_des_octets(debut: bytes) -> str | None:
    """Type MIME d'une image lisible par l'assistant d'après les premiers octets d'un
    fichier (16 suffisent), ou None (PDF, autre type)."""
    from .forms import type_de_fichier

    trouve = type_de_fichier(debut)
    if trouve is None or trouve[1] not in TYPES_IMAGES:
        return None
    return trouve[1]


def type_image(document) -> str | None:
    """Type MIME d'une image lisible par l'assistant (premiers octets du fichier rangé),
    ou None (PDF, fichier absent ou d'un autre type)."""
    try:
        with open(document.chemin_absolu, "rb") as fichier:
            debut = fichier.read(16)
    except Exception:  # fichier absent, chemin refusé… : pas une photo lisible
        return None
    return type_image_des_octets(debut)


def lisible_par_assistant(ordonnance: Ordonnance) -> bool:
    return type_image(ordonnance.document) is not None


def demander_lecture(ordonnance: Ordonnance, utilisateur=None) -> DemandeIA | None:
    """Met la lecture en file si l'assistant est allumé et que le fichier est une photo.
    None sinon (rien n'est créé, rien ne s'affiche)."""
    if not assistant.actif():
        return None
    ordonnance = Ordonnance.objects.select_related("document").get(pk=ordonnance.pk)
    if not lisible_par_assistant(ordonnance):
        return None
    return assistant.demander(CODE, objet=ordonnance, utilisateur=utilisateur,
                              cle=cle(ordonnance))


# --- preparer --------------------------------------------------------------------------------

# Essai réel du 14/11/2026 sur deux ordonnances fictives : à 800 px, le modèle ne lit plus
# les petits caractères (titres des zones d'une ordonnance bizone, numéro RPPS) et écorche
# un nom ; à 1100 px il lit tout juste, pour environ une minute de plus. La justesse passe
# avant la vitesse : la lecture se fait en arrière-plan.
COTE_IMAGE = 1100


def requete_lecture(contenu: bytes, type_mime: str) -> RequeteIA:
    """Question posée au modèle pour la photo d'une ordonnance, à partir des octets du
    fichier : image réduite, consigne et schéma de la compétence. Seule fabrique de cette
    question : `preparer` l'utilise, et la commande d'essai `assistant_essai_dossier`
    (décision D131) aussi, pour mesurer exactement la lecture de la compétence."""
    image = reduire(contenu, type_mime, cote_max=COTE_IMAGE)
    return RequeteIA(systeme=CONSIGNE, utilisateur=QUESTION, images=(image,), schema=SCHEMA,
                     max_jetons=MAX_JETONS)


def preparer(demande: DemandeIA) -> RequeteIA:
    """Relit le fichier d'origine (empreinte vérifiée) au moment du traitement, le réduit
    et construit la question. Rien n'est gardé dans la demande."""
    from apps.documents.stockage import DocumentAltere, ouvrir

    ordonnance = demande.objet()
    if ordonnance is None:
        raise ErreurDefinitive("Cette ordonnance n'existe plus.")
    type_mime = type_image(ordonnance.document)
    if type_mime is None:
        raise ErreurDefinitive(MESSAGE_PAS_UNE_PHOTO)
    try:
        contenu = ouvrir(ordonnance.document).read_bytes()
    except (DocumentAltere, OSError):
        raise ErreurDefinitive(MESSAGE_FICHIER_ALTERE) from None
    return requete_lecture(contenu, type_mime)


# --- interpreter -------------------------------------------------------------------------------


def _proposer_case(projets: list, champ: str, lu, actuel, affichee: str,
                   raison: str = "", actuel_affiche: str = "", *, vide: bool | None = None
                   ) -> None:
    """Proposition pour une case : rien si la valeur saisie est la même ; sinon la valeur
    lue, avec « l'assistant lit autre chose » si une autre valeur est déjà saisie.
    ``vide`` : la valeur actuelle n'a pas été saisie (par défaut : None ou texte vide)."""
    if lu is None or lu == actuel:
        return
    if vide is None:
        vide = actuel in (None, "")
    if vide:
        explication = raison
    else:
        explication = (f"L'assistant lit autre chose que la valeur saisie "
                       f"(« {actuel_affiche or actuel} »)" + (f" : {raison}" if raison else "."))
    projets.append(ProjetProposition(champ=champ, libelle=LIBELLES[champ], valeur=lu,
                                     valeur_affichee=affichee, explication=explication))


def _info(champ: str, libelle: str, texte: str, explication: str = MESSAGE_INFORMATION):
    return ProjetProposition(champ=INFO + champ, libelle=libelle, valeur=None,
                             valeur_affichee=texte, explication=explication,
                             information=True)  # on ne peut que la marquer « Vu »


def medecins_correspondants(nom: str, prenom: str, rpps: str | None):
    """Fiches de médecins actives qui correspondent à ce qui est lu : par RPPS d'abord,
    sinon par nom et prénom (sans tenir compte des accents ni des majuscules).
    Rend (liste, « rpps » | « nom » | « »)."""
    from apps.referentiels.models import Contact, TypeContact

    medecins = Contact.objects.filter(type=TypeContact.MEDECIN, archive_le__isnull=True)
    if rpps:
        par_rpps = list(medecins.filter(rpps=rpps).order_by("pk"))
        if par_rpps:
            return par_rpps, "rpps"
    mots_nom, mots_prenom = _mots(nom), _mots(prenom)
    if not mots_nom:
        return [], ""
    lus = mots_nom | mots_prenom
    trouves = []
    for contact in medecins.only("pk", "nom", "prenom", "rpps").order_by("pk"):
        if rpps and contact.rpps and contact.rpps != rpps:
            continue  # homonyme : un autre numéro RPPS
        du_contact = _mots(contact.nom) | _mots(contact.prenom)
        if du_contact == lus or (not mots_prenom and _mots(contact.nom) == mots_nom):
            trouves.append(contact)
    return trouves, "nom" if trouves else ""


def _meme_medecin(contact, nom: str, prenom: str, rpps: str | None) -> bool | None:
    """Le médecin lu est-il ce contact ? None si on ne peut pas le dire."""
    if rpps and contact.rpps:
        return rpps == contact.rpps
    if not _mots(nom):
        return None
    lus = _mots(nom) | _mots(prenom)
    if not _mots(contact.nom) <= lus:
        return False
    if _mots(prenom) and _mots(contact.prenom) and not _mots(contact.prenom) <= lus:
        return False
    return True


def _propositions_medecin(ordonnance: Ordonnance, donnees: dict) -> list:
    projets = []
    nom, prenom = separer_nom(donnees.get("medecin_nom"), donnees.get("medecin_prenom"),
                              prenom_d_abord=True)
    rpps = lire_rpps(donnees.get("rpps"))
    if not nom and not rpps:
        return projets
    lu = _medecin(nom, prenom, rpps)
    actuel = ordonnance.prescripteur
    if actuel is None:
        trouves, par = medecins_correspondants(nom, prenom, rpps)
        if len(trouves) == 1:
            contact = trouves[0]
            raison = "même numéro RPPS" if par == "rpps" else "même nom"
            projets.append(ProjetProposition(
                champ="prescripteur", libelle=LIBELLES["prescripteur"], valeur=contact.pk,
                valeur_affichee=f"Rattacher le Dr {contact}",
                explication=_tronque(f"lu : {lu} ({raison})", 300)))
            if rpps and not contact.rpps:
                projets.append(_projet_rpps(contact, rpps))
        # Aucune fiche, ou plusieurs : décision D79, une fiche à relire (avec les
        # homonymes) est déposée par `apres` — `interpreter` n'écrit jamais.
        return projets
    meme = _meme_medecin(actuel, nom, prenom, rpps)
    if meme is False:
        projets.append(_info("medecin", "À vérifier : prescripteur",
                             _tronque(f"L'assistant lit un autre médecin : {lu}. Médecin "
                                      f"rattaché : Dr {actuel}.", 480)))
    elif meme and rpps and not actuel.rpps:
        projets.append(_projet_rpps(actuel, rpps))
    return projets


ROLE_FICHE_MEDECIN = "prescripteur"
EXPLICATION_FICHE_INCONNU = ("Médecin lu sur l'ordonnance, absent du logiciel : vérifiez sa "
                             "fiche avant de la créer.")
EXPLICATION_FICHE_PLUSIEURS = ("Plusieurs fiches de médecin portent ce nom : choisissez la "
                               "bonne, ou créez la fiche si aucune ne convient.")


def medecin_a_relire(ordonnance: Ordonnance, donnees: dict) -> tuple[dict, str] | None:
    """Décision D79 : (valeurs lues, explication) quand le médecin lu n'a pas de fiche, ou
    en a plusieurs possibles, et que l'ordonnance n'a pas encore de prescripteur ; None
    sinon (fiche unique trouvée : proposée par `interpreter`). Lecture seule."""
    if ordonnance.prescripteur_id is not None or donnees.get("lisible") is False:
        return None
    nom, prenom = separer_nom(donnees.get("medecin_nom"), donnees.get("medecin_prenom"),
                              prenom_d_abord=True)
    if not nom:
        return None
    rpps = lire_rpps(donnees.get("rpps"))
    trouves, _ = medecins_correspondants(nom, prenom, rpps)
    if len(trouves) == 1:
        return None
    valeurs = {"type": "medecin", "nom": nom, "prenom": prenom, "rpps": rpps or ""}
    return valeurs, (EXPLICATION_FICHE_PLUSIEURS if trouves else EXPLICATION_FICHE_INCONNU)


def apres(demande: DemandeIA) -> None:
    """Après la lecture (contexte qui peut écrire) : la fiche du médecin inconnu est
    déposée « à relire » (décision D79), rattachée ensuite à l'ordonnance (prescripteur), au
    patient et à son établissement. Une fiche devenue inutile (médecin trouvé, prescripteur
    choisi) est retirée."""
    from apps.referentiels import fiches_proposees as fiches

    ordonnance = demande.objet()
    donnees = (demande.resultat or {}).get("donnees") if isinstance(demande.resultat, dict) \
        else None
    if not isinstance(ordonnance, Ordonnance) or not isinstance(donnees, dict):
        return
    ordonnance = Ordonnance.objects.select_related("patient").get(pk=ordonnance.pk)
    trouve = medecin_a_relire(ordonnance, donnees)
    if trouve is None:
        fiches.retirer(ordonnance, ROLE_FICHE_MEDECIN)
        return
    valeurs, explication = trouve
    patient = ordonnance.patient
    fiches.proposer(
        "contact", valeurs, objet=ordonnance,
        cibles={"ordonnance": ordonnance.pk, "patient": patient.pk,
                "lieu": patient.lieu_de_vie_id},
        role=ROLE_FICHE_MEDECIN, libelle="Fiche à relire : médecin prescripteur",
        explication=explication, origine=demande)


def _projet_rpps(contact, rpps: str) -> ProjetProposition:
    return ProjetProposition(
        champ=f"{PREFIXE_RPPS}{contact.pk}", libelle=f"Numéro RPPS du Dr {contact}",
        valeur=rpps, valeur_affichee=rpps,
        explication="Lu sur l'ordonnance ; la fiche du médecin n'en a pas.")


def _propositions_patient(ordonnance: Ordonnance, donnees: dict) -> list:
    """Patient identifié (oui / non), ou information si le nom lu n'est pas celui du
    dossier : l'assistant ne déplace jamais une ordonnance."""
    projets = []
    patient = ordonnance.patient
    nom, prenom = separer_nom(donnees.get("patient_nom"), donnees.get("patient_prenom"))
    lus = _mots(nom) | _mots(prenom)
    actuel = ordonnance.patient_identifie
    if not lus:
        _proposer_case(projets, "patient_identifie", False, actuel, "Non",
                       "l'assistant ne lit pas le nom du patient.", _oui_non(actuel))
        return projets
    dossier_nom, dossier_prenom = _mots(patient.nom), _mots(patient.prenom)
    autres = lus - dossier_nom - dossier_prenom
    if not dossier_nom <= lus or (not dossier_prenom <= lus and autres):
        projets.append(_info(
            "patient", "À vérifier : patient",
            _tronque(f"Le nom lu sur l'ordonnance, {_personne(nom, prenom)}, ne correspond "
                     f"pas au patient du dossier, {patient.reference} : vérifiez que la photo "
                     "est rangée au bon endroit.", 480),
            "L'assistant ne déplace jamais une ordonnance : touchez « Ignorer » une fois "
            "vérifié."))
        return projets
    if not dossier_prenom <= lus:
        _proposer_case(projets, "patient_identifie", False, actuel, "Non",
                       "l'assistant lit le nom du patient mais pas son prénom.",
                       _oui_non(actuel))
        return projets
    naissance = lire_date(donnees.get("patient_naissance"))
    if naissance and patient.date_naissance and naissance != patient.date_naissance:
        projets.append(_info(
            "naissance", "À vérifier : date de naissance",
            f"La date de naissance lue ({_jjmmaaaa(naissance)}) diffère de celle du dossier "
            f"({_jjmmaaaa(patient.date_naissance)}).",
            "Vérifiez la photo et la fiche du patient ; touchez « Ignorer » une fois vérifié."))
        return projets
    raison = "lu : " + _personne(nom, prenom) + (" et sa date de naissance" if naissance else "")
    _proposer_case(projets, "patient_identifie", True, actuel, "Oui", raison, _oui_non(actuel))
    return projets


def textes_attendus(ordonnance: Ordonnance) -> list[list[str]]:
    """Pour chaque intitulé attendu, les textes qui doivent figurer sur l'ordonnance,
    d'après le paramètre « libellé demandé au médecin » (``libelle_demande`` des règles :
    intitulé de l'acte, libellé NGAP, ou les deux)."""
    from regles import demandes_medecin as regles_demandes

    from . import services

    modele = services.modele_courrier()
    intitules = services.intitules_actes(ordonnance)
    if modele is None or not intitules:
        return []
    modes = ((regles_demandes.ModeLibelle.INTITULE_ACTE, regles_demandes.ModeLibelle.LIBELLE_NGAP)
             if modele.mode_libelle is regles_demandes.ModeLibelle.LES_DEUX
             else (modele.mode_libelle,))
    groupes = []
    for intitule in intitules:
        textes = []
        for mode in modes:
            texte = regles_demandes.libelle_demande(
                intitule, dataclasses.replace(modele, mode_libelle=mode))
            textes.append(texte.strip().removeprefix("«").removesuffix("»").strip())
        groupes.append(textes)
    return groupes


def libelle_lu_conforme(lu: str, groupes: list[list[str]]) -> bool:
    """Chaque texte attendu figure dans le texte lu (sans tenir compte des accents, des
    majuscules ni de la ponctuation)."""
    lu_simple = f" {_cle(lu)} "
    return all(f" {_cle(t)} " in lu_simple for textes in groupes for t in textes)


def _propositions_libelle(ordonnance: Ordonnance, texte: str) -> list:
    projets = []
    groupes = textes_attendus(ordonnance)
    if not texte or not groupes:
        return projets  # rien de lu, ou rien à comparer (aucun acte ni acte prévu)
    conforme = libelle_lu_conforme(texte, groupes)
    raison = f"lu : « {_tronque(texte)} »"
    if not conforme:
        attendus = " ; ".join(" + ".join(f"« {t} »" for t in textes) for textes in groupes)
        raison += f" — attendu : {attendus}"
    _proposer_case(projets, "libelle_conforme", conforme, ordonnance.libelle_conforme,
                   _oui_non(conforme), _tronque(raison, 260), _oui_non(ordonnance.libelle_conforme))
    return projets


# Zone ALD d'une ordonnance sans partie ALD ni mention ALD (décision D80, 15/11/2026) :
# « Il doit vérifier dans la base si le patient est en ALD ; si concordance on met ALD ou
# Hors ALD (jamais sans mention) ; si pas d'infos dans la base ni ordonnance, on demande à
# l'utilisateur de choisir : ALD, hors ALD ou inconnu. » D80 PRIME sur la règle 3 du
# contrôle des ordonnances du brief (§7 : « sinon hors ALD ») : on ne propose plus « Hors
# ALD » d'office. `regles/ordonnances.py` n'est pas modifié : il reçoit la zone retenue.
CHOIX_ZONE = (("ald", "ALD"), ("hors_ald", "Hors ALD"), ("inconnu", "Inconnu"))
VALEUR_INCONNU = "inconnu"
# Repère, dans l'explication, d'une zone reprise de la fiche du patient (ordonnance sans
# partie ni mention ALD) : à l'acceptation, la zone suit ensuite la fiche (D135).
REPERE_FICHE = "d'après la fiche du patient"


def _propositions_zone(ordonnance: Ordonnance, zone_lue) -> list:
    from apps.referentiels.models import ALD

    projets: list[ProjetProposition] = []
    if zone_lue in ("ald", "hors_ald"):
        zone = ZoneALD.ALD if zone_lue == "ald" else ZoneALD.HORS_ALD
        raison = ("prescription dans la partie ALD (en haut) ou mention ALD."
                  if zone_lue == "ald" else "prescription dans la partie basse, hors ALD.")
        _proposer_case(projets, "zone_ald", zone.value, ordonnance.zone_ald,
                       AFFICHAGE_ZONE[zone], raison,
                       AFFICHAGE_ZONE.get(ordonnance.zone_ald, ""))
        return projets
    if zone_lue != "pas_de_zone":
        return projets  # « incertain » : rien
    ald_patient = ordonnance.patient.ald if ordonnance.patient_id else None
    if ald_patient in (ALD.OUI, ALD.NON):
        zone = ZoneALD.ALD if ald_patient == ALD.OUI else ZoneALD.HORS_ALD
        raison = (f"ordonnance sans partie ALD ni mention ALD : {REPERE_FICHE} "
                  f"(ALD : {'oui' if ald_patient == ALD.OUI else 'non'}).")
        _proposer_case(projets, "zone_ald", zone.value, ordonnance.zone_ald,
                       "ALD" if zone == ZoneALD.ALD else "Hors ALD", raison,
                       AFFICHAGE_ZONE.get(ordonnance.zone_ald, ""))
        return projets
    if ordonnance.zone_ald:
        return projets  # déjà choisie : rien à demander
    projets.append(ProjetProposition(
        champ="zone_ald", libelle=LIBELLES["zone_ald"],
        valeur={"choix": [list(c) for c in CHOIX_ZONE]},
        valeur_affichee="À choisir : ALD, Hors ALD ou Inconnu",
        explication=("L'ordonnance ne porte ni partie ALD ni mention ALD, et la fiche du "
                     "patient ne dit pas s'il est en ALD. Choisissez. « Inconnu » : la "
                     "question sera posée au médecin dans le courrier.")))
    return projets


def interpreter(demande: DemandeIA, reponse) -> list[ProjetProposition]:
    """Propositions pour ce qui diffère de ce qui est déjà saisi. N'écrit rien."""
    donnees = reponse.donnees if isinstance(reponse.donnees, dict) else None
    ordonnance = demande.objet()
    if donnees is None or ordonnance is None:
        return []
    ordonnance = (Ordonnance.objects.select_related("patient", "prescripteur",
                                                    "nomenclature_prevue")
                  .get(pk=ordonnance.pk))
    if donnees.get("lisible") is False:
        return [_info("illisible", "Lecture impossible",
                      "L'assistant n'arrive pas à lire cette photo : refaites-la ou saisissez "
                      "à la main.")]
    projets: list[ProjetProposition] = []
    patient = _propositions_patient(ordonnance, donnees)
    projets += [p for p in patient if p.champ.startswith(INFO)]  # avertissements en tête
    projets += _propositions_medecin(ordonnance, donnees)

    signature = donnees.get("signature_presente")
    if isinstance(signature, bool):
        _proposer_case(projets, "signature_presente", signature, ordonnance.signature_presente,
                       _oui_non(signature),
                       "une signature ou un paraphe est visible." if signature
                       else "l'assistant ne voit ni signature ni paraphe.",
                       _oui_non(ordonnance.signature_presente))

    nom_medecin, _ = separer_nom(donnees.get("medecin_nom"), donnees.get("medecin_prenom"))
    rpps = lire_rpps(donnees.get("rpps"))
    if nom_medecin or rpps:
        _proposer_case(projets, "prescripteur_identifie", True, ordonnance.prescripteur_identifie,
                       "Oui", "le nom ou le numéro RPPS du médecin est lisible.",
                       _oui_non(ordonnance.prescripteur_identifie))
    else:
        _proposer_case(projets, "prescripteur_identifie", False, ordonnance.prescripteur_identifie,
                       "Non", "l'assistant ne lit ni nom de médecin ni numéro RPPS.",
                       _oui_non(ordonnance.prescripteur_identifie))

    projets += [p for p in patient if not p.champ.startswith(INFO)]

    texte = _nettoyer(donnees.get("texte_prescription"))
    projets += _propositions_libelle(ordonnance, texte)

    projets += _propositions_zone(ordonnance, donnees.get("zone_ald"))

    domicile = donnees.get("mention_a_domicile")
    if isinstance(domicile, bool):
        _proposer_case(projets, "mention_a_domicile", domicile, ordonnance.mention_a_domicile,
                       _oui_non(domicile),
                       "les mots « à domicile » sont écrits." if domicile
                       else "l'assistant ne lit pas « à domicile ».",
                       _oui_non(ordonnance.mention_a_domicile),
                       # « Non » est aussi la valeur de départ : rien ne dit qu'il a été saisi.
                       vide=ordonnance.mention_a_domicile is False)

    brut_date = _nettoyer(donnees.get("date_ordonnance"))
    date_lue = lire_date(brut_date)
    if date_lue is not None:
        _proposer_case(projets, "date_ordonnance", date_lue.isoformat(),
                       ordonnance.date_ordonnance.isoformat() if ordonnance.date_ordonnance
                       else None,
                       _jjmmaaaa(date_lue), f"lu : « {_tronque(brut_date, 60)} »",
                       _jjmmaaaa(ordonnance.date_ordonnance))

    if texte and _cle(texte) != _cle(ordonnance.indication):
        _proposer_case(projets, "indication", texte, ordonnance.indication or None,
                       _tronque(texte, 480), "recopié de l'ordonnance.",
                       _tronque(ordonnance.indication, 80))
    return projets


# --- accepter --------------------------------------------------------------------------------


def _booleen(valeur) -> bool:
    if isinstance(valeur, bool):
        return valeur
    texte = _cle(valeur)
    if texte in ("oui", "true", "vrai", "1", "o"):
        return True
    if texte in ("non", "false", "faux", "0", "n"):
        return False
    raise ValidationError("Répondez « oui » ou « non ».")


def _zone(valeur) -> str:
    texte = _cle(valeur).replace(" ", "_")
    if texte in ("ald", "partie_ald"):
        return ZoneALD.ALD
    if texte in ("hors_ald", "horsald"):
        return ZoneALD.HORS_ALD
    if texte == VALEUR_INCONNU:
        return _zone_inconnue()
    raise ValidationError("Répondez « Partie ALD » ou « Hors ALD ».")


def _zone_inconnue() -> str:
    """« Inconnu » (décision D80) : rien ne dit si le soin est en rapport avec une ALD.
    # DÉCISION PROVISOIRE : la case reçoit « Hors ALD » — ce que porte l'ordonnance, sans
    partie ni mention ALD — et la fiche du patient reste « ALD inconnue » : le contrôle pose
    alors la question ALD au médecin dans le courrier (tableau de concordance du §7), comme
    quand la précision manque. Le modèle Ordonnance n'a pas de valeur « inconnue » pour la
    zone. Si le réglage « ALD inconnue sur la fiche : reprendre ce que dit l'ordonnance »
    est actif, la question ne serait pas posée : « Inconnu » est alors refusé.
    Décision D135 : la fiche n'est pas modifiée ; la zone ainsi choisie suit ensuite la
    fiche (``zone_ald_suit_fiche``), donc la réponse du médecin la fixe."""
    from .models import ParametresOrdonnances

    if ParametresOrdonnances.charger().ald_inconnue_suit_ordonnance:
        raise ValidationError("Le réglage « ALD inconnue : reprendre ce que dit l'ordonnance » "
                              "est actif : choisissez « ALD » ou « Hors ALD ».")
    return ZoneALD.HORS_ALD


def _medecin_actif(pk):
    from apps.referentiels.models import Contact, TypeContact

    try:
        pk = int(pk)
    except (TypeError, ValueError):
        raise ValidationError("Choisissez le médecin dans la liste « Prescripteur » de la "
                              "fiche.") from None
    contact = Contact.objects.filter(pk=pk, type=TypeContact.MEDECIN,
                                     archive_le__isnull=True).first()
    if contact is None:
        raise ValidationError("Cette fiche de médecin n'existe plus ou est archivée : "
                              "choisissez le médecin dans la liste « Prescripteur ».")
    return contact


def _fixer_rpps(contact, rpps, utilisateur) -> None:
    """RPPS sur la fiche du médecin, par l'édition en ligne des contacts (mêmes
    contrôles, même journal que l'écran du contact)."""
    from apps.socle import edition

    rpps = lire_rpps(str(rpps or ""))
    if rpps is None:
        raise ValidationError("Le numéro RPPS compte 11 chiffres.")
    contact = type(contact).objects.get(pk=contact.pk)
    config = edition.config_pour("referentiels", "contact")
    if config is not None and config.modifiable and not config.modifiable(contact):
        raise ValidationError("Cette fiche de médecin est archivée : elle n'est plus modifiable.")
    form = edition.formulaire(contact, "rpps", data={"rpps": rpps})
    if not form.is_valid():
        raise ValidationError([m for liste in form.errors.values() for m in liste])
    if form.has_changed():
        form.save()
        tracer("modification", contact, utilisateur=utilisateur, champ="rpps",
               source="assistant")


def _accepter_zone(proposition: Proposition, ordonnance: Ordonnance, valeur, utilisateur) -> None:
    """Zone ALD validée par l'utilisateur. Décision D135 : ce choix synchronise la fiche du
    patient (``ald_fiche.apres_choix_zone`` : fiche « inconnue » écrite aussitôt ; fiche
    contraire : confirmation demandée sur l'écran de l'ordonnance). « Inconnu » ne change
    rien à la fiche : la question part au médecin. Une zone choisie faute de partie ou de
    mention ALD (fenêtre à trois boutons, ou reprise de la fiche) suit ensuite la fiche."""
    from . import ald_fiche, services

    inconnu = _cle(valeur) == VALEUR_INCONNU
    zone = _zone(valeur)
    suit_fiche = inconnu or bool(proposition.choix) or REPERE_FICHE in (proposition.explication
                                                                        or "")
    services.enregistrer_case(ordonnance, "zone_ald", zone, utilisateur,
                              zone_suit_fiche=suit_fiche)
    if not inconnu:
        ald_fiche.apres_choix_zone(ordonnance, utilisateur)


def accepter(proposition: Proposition, utilisateur, valeur) -> None:
    """Applique une proposition acceptée par les services des ordonnances (les mêmes que
    les cases de l'écran : journal, invitation à recontrôler). Ne lance jamais le
    contrôle ; ne touche jamais au fichier de l'ordonnance."""
    from . import services

    ordonnance = proposition.objet()
    if not isinstance(ordonnance, Ordonnance):
        raise ValidationError("Cette ordonnance n'existe plus.")
    champ = proposition.champ
    if champ.startswith(INFO):
        raise ValidationError(MESSAGE_INFORMATION)
    if champ in CASES_OUI_NON:
        services.enregistrer_case(ordonnance, champ, _booleen(valeur), utilisateur)
    elif champ == "zone_ald":
        _accepter_zone(proposition, ordonnance, valeur, utilisateur)
    elif champ == "date_ordonnance":
        jour = lire_date(valeur)
        if jour is None:
            raise ValidationError("Date non comprise : écrivez-la comme 12/03/2026.")
        services.enregistrer_case(ordonnance, champ, jour, utilisateur)
    elif champ == "indication":
        texte = _nettoyer(valeur if isinstance(valeur, str) else "")
        if not texte:
            raise ValidationError("Le texte de la prescription est vide.")
        services.enregistrer_case(ordonnance, champ, texte, utilisateur)
    elif champ == "prescripteur":
        services.enregistrer_case(ordonnance, champ, _medecin_actif(valeur), utilisateur)
    elif champ == CHAMP_CREER_MEDECIN:
        # Proposition d'avant la décision D79 (création directe) : plus jamais acceptée.
        raise ValidationError("Cette proposition date d'avant la relecture des fiches : "
                              "touchez « Relire avec l'assistant » pour obtenir la fiche à "
                              "relire du médecin.")
    elif champ.startswith(PREFIXE_RPPS):
        contact = _medecin_actif(champ.removeprefix(PREFIXE_RPPS))
        _fixer_rpps(contact, valeur, utilisateur)
    else:
        raise ValidationError("Proposition inconnue : elle ne peut pas être enregistrée.")


# --- Exemple du mode simulé (démonstration) ---------------------------------------------------


def exemple(demande: DemandeIA) -> dict:
    """Réponse d'exemple FICTIVE, cohérente avec le dossier (patient, médecin, acte) : en
    démonstration, les propositions portent sur ce qui reste à cocher."""
    from apps.referentiels.models import ALD

    from . import services

    vide = {nom: None for nom in CHAMPS_TEXTE}
    ordonnance = demande.objet()
    if ordonnance is None:
        return {**vide, "signature_presente": False, "mention_a_domicile": False,
                "zone_ald": "incertain", "lisible": False}
    patient = ordonnance.patient
    medecin = (ordonnance.prescripteur or patient.prescripteur_habituel
               or patient.medecin_traitant)
    actes = list(ordonnance.actes.order_by("date", "pk"))
    jour = (ordonnance.date_ordonnance
            or (actes[0].date - timedelta(days=10) if actes else None)
            or horloge.aujourdhui() - timedelta(days=7))
    groupes = textes_attendus(ordonnance)
    texte = (" — ".join(groupes[0]) if groupes
             else "Bilan orthophonique de la déglutition et rééducation si nécessaire")
    zone = {ALD.OUI: "ald", ALD.NON: "hors_ald"}.get(patient.ald, "pas_de_zone")
    return {
        **vide,
        "date_ordonnance": f"{jour.day} {MOIS_AFFICHES[jour.month - 1]} {jour.year}",
        "medecin_nom": medecin.nom.upper() if medecin else None,
        "medecin_prenom": (medecin.prenom or None) if medecin else None,
        "rpps": (medecin.rpps or None) if medecin else None,
        "patient_nom": patient.nom.upper(),
        "patient_prenom": patient.prenom,
        "patient_naissance": _jjmmaaaa(patient.date_naissance) or None,
        "texte_prescription": f"{texte}, à domicile",
        "signature_presente": True,
        "mention_a_domicile": True,
        "zone_ald": zone,
        "lisible": True,
    }


# --- Écrans ----------------------------------------------------------------------------------


def propositions_acceptables(ordonnance: Ordonnance) -> list[Proposition]:
    """Propositions ouvertes de la lecture qui s'enregistrent d'un geste groupé : ni les
    informations à vérifier, ni les valeurs à choisir (zone ALD, décision D80), ni les
    fiches à relire (décision D79 : jamais créées sans relecture)."""
    return [p for p in assistant.propositions_de(ordonnance, competences=CODE)
            if not p.champ.startswith(INFO) and not p.choix]


@dataclass(frozen=True)
class ResultatToutAccepter:
    acceptees: int
    echec: Proposition | None = None
    message: str = ""


def tout_accepter(ordonnance: Ordonnance, utilisateur) -> ResultatToutAccepter:
    """Accepte, une à une et dans l'ordre de l'écran, les propositions qui s'enregistrent.
    S'arrête à la première refusée (rend laquelle et pourquoi). Les informations à
    vérifier, les valeurs à choisir et les fiches à relire restent affichées."""
    acceptees = 0
    for proposition in propositions_acceptables(ordonnance):
        try:
            assistant.accepter(proposition, utilisateur)
        except ValidationError as erreur:
            return ResultatToutAccepter(acceptees, proposition, " ".join(erreur.messages))
        acceptees += 1
    return ResultatToutAccepter(acceptees)


def etat_lectures(ordonnances) -> dict[int, tuple[int, bool]]:
    """{pk : (propositions à vérifier, lecture en cours)} pour la liste des ordonnances.
    Vide si l'assistant est éteint."""
    from django.db.models import Count

    ids = [o.pk for o in ordonnances]
    if not ids or not assistant.actif():
        return {}
    comptes = dict(Proposition.objects.filter(objet_type=OBJET_TYPE, objet_id__in=ids,
                                              statut="proposee")
                   .values("objet_id").annotate(n=Count("id")).values_list("objet_id", "n"))
    en_cours = set(DemandeIA.objects.filter(competence=CODE, objet_type=OBJET_TYPE,
                                            objet_id__in=ids, statut__in=STATUTS_OUVERTS)
                   .values_list("objet_id", flat=True))
    return {pk: (comptes.get(pk, 0), pk in en_cours) for pk in ids
            if comptes.get(pk) or pk in en_cours}


def titre_ordonnance(ordonnance) -> str:
    """Titre affiché dans l'écran « À vérifier » (à l'écran seulement : jamais dans une
    adresse ni dans un journal)."""
    jour = ordonnance.date_ordonnance
    return f"Ordonnance de {ordonnance.patient}" + (f" du {jour:%d/%m/%Y}" if jour else "")


def url_ordonnance(ordonnance) -> str:
    from django.urls import reverse

    return reverse("ordonnances:fiche", args=[ordonnance.pk])


# Présentation « propre » : une lecture d'ordonnance se vérifie à côté de l'image, sur la
# fiche ; l'écran « À vérifier » y mène.
COMPETENCE = Competence(
    code=CODE, libelle=LIBELLE, preparer=preparer, interpreter=interpreter,
    accepter=accepter, exemple=exemple, titre_objet=titre_ordonnance,
    url_objet=url_ordonnance, presentation="propre", apres=apres,
    description="Lit la photo de l'ordonnance et propose de remplir son contrôle : date, "
                "signature, mention « à domicile », partie ALD, prescripteur. Vous "
                "vérifiez à côté de l'image, puis vous lancez le contrôle. Un médecin "
                "absent du logiciel devient une fiche à relire.")
