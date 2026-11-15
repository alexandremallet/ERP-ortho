"""Assistant des demandes et des visites (décision D60 : « l'assistant prépare,
l'utilisateur vérifie »).

Deux compétences, branchées sur le socle ``apps.assistant`` :

- **E-mail → demandes** (``actes.demande_email``) : le texte d'un e-mail collé (gardé dans
  ``DemandeIA.entree``, base locale seulement) ; le modèle rend demandeur, établissement,
  patients, motif, date, « ordonnance jointe ». ``interpreter`` rapproche lieu, patients et
  demandeur de la base (``apps.referentiels.normalisation.cle``) et prépare UNE proposition
  par patient. Accepter crée la demande par ``demandes.creer_demande`` (mêmes validations,
  même tâche, même rattachement d'office d'une ordonnance importée ensuite). Décision D69 :
  pas d'accès direct, une demande préparée ici est toujours « sur ordonnance » (le modèle
  Demande n'a pas d'autre base ; l'acte créé ensuite garde la base par défaut).
  Décision D79 : un patient inconnu (demande « patient à identifier ») et la personne qui
  écrit, inconnue, ne sont jamais créés d'office ; à la création de la demande, une fiche à
  relire est déposée pour chacun (``apps.referentiels.fiches_proposees``), avec les
  homonymes ; créée ou choisie, elle devient le patient ou le demandeur de la demande.
- **Photo de l'agenda → visites** (``actes.agenda_photo``) : l'image est rangée comme
  document de l'application (``apps.documents.stockage.ranger``, type « Autre », dossier
  ``_cabinet/autre``), jamais dans ``DemandeIA.entree`` ; ``preparer`` la relit et la réduit
  (``apps.assistant.images.reduire``). Une proposition par ligne lue ; accepter crée la
  visite par ``services.visite_pour`` (une par date et par lieu, idempotent) : ni acte ni
  patient.

Le modèle rend les dates telles qu'écrites : ``ia_dates.lire_date`` les transforme.
Confidentialité : ni le texte de l'e-mail, ni un nom lu, ni le contenu d'une image ne vont
au journal d'audit ou aux journaux techniques (identifiants et codes seulement).
"""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from difflib import SequenceMatcher

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.assistant.registre import Competence, ProjetProposition, enregistrer
from apps.referentiels.models import Contact, Lieu, Patient, TypeContact, TypeLieu
from apps.referentiels.normalisation import cle
from apps.socle import horloge
from apps.socle.journal import tracer
from connecteurs.ia import RequeteIA

from . import ia_dates

logger = logging.getLogger("ortho.actes")

CODE_EMAIL = "actes.demande_email"
CODE_AGENDA = "actes.agenda_photo"
CODE_RECUE = "actes.demande_recue"
CODES = (CODE_EMAIL, CODE_AGENDA)

LONGUEUR_EMAIL_MAX = 6000
PATIENTS_MAX = 12
# DÉCISION PROVISOIRE (14/11/2026) : 25 lignes au plus par page d'agenda. À 0,5 s par jeton
# écrit, 40 lignes (≈ 1 600 jetons) prendraient 13 minutes, plus que le délai accordé au
# serveur (10 minutes) : la lecture échouerait. 25 lignes (≈ 1 000 jetons) tiennent en
# 8 minutes ; une page de 10 lignes prend environ 3 minutes.
LIGNES_AGENDA_MAX = 25
JETONS_EMAIL = 400
JETONS_AGENDA = 1000
LONGUEUR_TEXTE_LIGNE = 80
LONGUEUR_PASSAGE = 160

# --- Consignes et schémas (courts : 0,15 s par jeton lu) --------------------------------------

SYSTEME_EMAIL = (
    "Tu lis un e-mail reçu par une orthophoniste. Réponds en JSON selon le schéma. "
    "Recopie seulement ce qui est écrit ; si une information manque : null. N'invente rien, "
    "n'interprète rien. patients : chaque personne pour qui un bilan est demandé. "
    "etablissement : le nom tel qu'écrit, ou « domicile ». motif : quelques mots de "
    "l'e-mail. date_email et naissance : telles qu'écrites. ordonnance_jointe : oui, non "
    "ou non_dit. Ne déduis rien ; s'il n'y a aucune demande de bilan, rends une liste vide."
)

SCHEMA_EMAIL = {
    "type": "object",
    "properties": {
        "demandeur": {"type": ["string", "null"], "maxLength": 120},
        "fonction": {"type": ["string", "null"], "maxLength": 80},
        "etablissement": {"type": ["string", "null"], "maxLength": 160},
        "patients": {
            "type": "array", "maxItems": PATIENTS_MAX,
            "items": {
                "type": "object",
                "properties": {"nom": {"type": "string", "maxLength": 80},
                               "prenom": {"type": ["string", "null"], "maxLength": 80},
                               "naissance": {"type": ["string", "null"], "maxLength": 40}},
                "required": ["nom", "prenom", "naissance"],
                "additionalProperties": False,
            },
        },
        "motif": {"type": ["string", "null"], "maxLength": 120},
        "date_email": {"type": ["string", "null"], "maxLength": 60},
        "ordonnance_jointe": {"type": "string", "enum": ["oui", "non", "non_dit"]},
    },
    "required": ["demandeur", "fonction", "etablissement", "patients", "motif", "date_email",
                 "ordonnance_jointe"],
    "additionalProperties": False,
}

SYSTEME_AGENDA = (
    "Tu recopies une page d'agenda papier d'une orthophoniste. Réponds en JSON selon le "
    "schéma, une ligne par visite ou rendez-vous écrit. Recopie seulement ce qui est écrit, "
    "ne devine rien ; illisible : null ; si la page est vide ou illisible, rends une liste "
    "vide. Ignore ce qui est barré. date : le jour de la page ou de la colonne, tel "
    "qu'écrit. lieu : le lieu ou le nom écrit. heure : si écrite. texte : la ligne telle "
    "qu'écrite."
)
MESSAGE_AGENDA = "Recopie les lignes de cette page d'agenda."

SCHEMA_AGENDA = {
    "type": "object",
    "properties": {
        "lignes": {
            "type": "array", "maxItems": LIGNES_AGENDA_MAX,
            "items": {
                "type": "object",
                "properties": {"date": {"type": ["string", "null"], "maxLength": 40},
                               "lieu": {"type": ["string", "null"], "maxLength": 120},
                               "heure": {"type": ["string", "null"], "maxLength": 20},
                               "texte": {"type": "string", "maxLength": 200},
                               "barree": {"type": "boolean"}},
                "required": ["date", "lieu", "heure", "texte", "barree"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["lignes"],
    "additionalProperties": False,
}

# --- Rapprochement avec la base (lecture seule) -------------------------------------------------

# Mots trop généraux pour distinguer deux lieux.
MOTS_GENERIQUES = frozenset("""
residence ehpad maison retraite de du des la le les l d et en a au aux foyer logement
centre site etablissement ehpa usld accueil
""".split())
CIVILITES = frozenset("""
mme madame mlle mademoiselle m mr monsieur dr docteur pr professeur
""".split())


def _mots(texte: str | None) -> list[str]:
    return [m for m in cle(texte).split() if m not in MOTS_GENERIQUES and len(m) > 1]


def _proches(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)):
        return True
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.85


def est_domicile(texte: str | None) -> bool:
    return "domicile" in cle(texte).split()


# --- Garde-fous : ce que rend le modèle doit être écrit dans l'e-mail --------------------------
# Le modèle a tendance à remplir et à déduire quand le texte ne dit rien : un nom, un lieu ou
# un demandeur n'est retenu que si ses mots figurent réellement dans le texte collé
# (comparaison sans accents ni casse, mots entiers).

MOTS_VIDES_MOTIF = frozenset("""
de du des la le les l d un une et en a au aux pour par sur avec chez son sa ses ce cette
""".split())


def figure_dans(valeur: str | None, texte: str | None, *, ignorer=frozenset()) -> bool:
    """Vrai si chaque mot de `valeur` (hors `ignorer`) est un mot entier de `texte`."""
    mots = [m for m in cle(valeur).split() if m not in ignorer]
    return bool(mots) and set(mots) <= set(cle(texte).split())


def motif_de_l_email(motif: str, texte: str) -> bool:
    """Au moins la moitié des mots significatifs du motif figurent dans l'e-mail."""
    mots = [m for m in cle(motif).split() if len(m) > 2 and m not in MOTS_VIDES_MOTIF]
    if not mots:
        return False
    dans = set(cle(texte).split())
    return sum(1 for m in mots if m in dans) * 2 >= len(mots)


def passage(texte: str, nom: str) -> str:
    """La phrase de l'e-mail qui cite ce nom (pour « dans l'e-mail : … »), ou « »."""
    mots = set(cle(nom).split())
    if not mots:
        return ""
    phrases: list[str] = []
    for morceau in re.split(r"(?<=[.!?])\s+|\n+", texte or ""):
        # « M. », « Mme. », « Dr. » ne terminent pas une phrase.
        if phrases and re.search(r"(?:^|\s)(?:M|Mr|Mme|Mlle|Dr|Pr|St)\.$", phrases[-1]):
            phrases[-1] = f"{phrases[-1]} {morceau}"
        else:
            phrases.append(morceau)
    for phrase in phrases:
        if mots <= set(cle(phrase).split()):
            phrase = " ".join(phrase.split())
            return phrase if len(phrase) <= LONGUEUR_PASSAGE else \
                phrase[:LONGUEUR_PASSAGE - 1] + "…"
    return ""


def lieu_exact(texte: str | None, lieux: list[Lieu]) -> Lieu | None:
    """Le lieu dont le nom d'affichage ou le nom simple, normalisé, est identique au texte
    lu ; None sinon (ou s'il y en a plusieurs)."""
    k = cle(texte)
    if not k:
        return None
    trouves = [l for l in lieux if k in (cle(l.nom_affichage), cle(l.nom_simple))]
    return trouves[0] if len(trouves) == 1 else None


def lieux_actifs() -> list[Lieu]:
    return list(Lieu.objects.actifs().order_by("nom_affichage", "pk"))


def rapprocher_lieu(texte: str | None, lieux: list[Lieu]) -> tuple[Lieu | None, list[Lieu]]:
    """(lieu sûr, candidats) pour un nom de lieu lu. Sûr : nom identique sans accents ni
    casse, ou un seul lieu qui contient tous les mots lus. Plusieurs → candidats, aucun sûr."""
    k = cle(texte)
    if not k or est_domicile(texte):
        return None, []
    exacts = [l for l in lieux if k in (cle(l.nom_affichage), cle(l.nom_simple))]
    if len(exacts) == 1:
        return exacts[0], exacts
    if exacts:
        return None, exacts
    lus = _mots(texte)
    if not lus:
        return None, []
    notes = []
    for lieu in lieux:
        siens = set(_mots(lieu.nom_affichage)) | set(_mots(lieu.nom_simple))
        if not siens:
            continue
        couverts = sum(1 for m in lus if any(_proches(m, s) for s in siens))
        if not couverts:
            continue
        retour = sum(1 for s in siens if any(_proches(m, s) for m in lus)) / len(siens)
        notes.append((couverts / len(lus), retour, lieu))
    complets = [n for n in notes if n[0] == 1]
    if complets:
        complets.sort(key=lambda n: (-n[1], n[2].nom_affichage))
        if len(complets) == 1:
            return complets[0][2], [complets[0][2]]
        exacts_mots = [n for n in complets if n[1] == 1]
        if len(exacts_mots) == 1:
            return exacts_mots[0][2], [n[2] for n in complets]
        return None, [n[2] for n in complets][:6]
    partiels = sorted((n for n in notes if n[0] >= 0.5), key=lambda n: (-n[0], -n[1]))
    return None, [n[2] for n in partiels][:6]


def _formes_du_nom(nom: str, prenom: str) -> list[tuple[str, str]]:
    """Couples (nom, prénom) à essayer : tels quels, inversés, et un nom en deux mots
    coupé (« TESTARD Hélène » rendu entier dans « nom »)."""
    kn, kp = cle(nom), cle(prenom)
    formes = []
    if kn and kp:
        formes += [(kn, kp), (kp, kn)]
    elif kn:
        mots = kn.split()
        formes.append((kn, ""))
        if len(mots) >= 2:
            formes += [(mots[0], " ".join(mots[1:])), (mots[-1], " ".join(mots[:-1]))]
    return formes


def sans_prenom_repete(nom: str, prenom: str) -> tuple[str, str]:
    """Essai réel du 14/11/2026 : le modèle rend parfois le prénom aussi dans le nom
    (nom « CHIMÉRINETTE Mireille », prénom « Mireille »), et la fiche n'était plus
    retrouvée. Le prénom répété à la fin (ou au début) du nom en est retiré."""
    mots, mots_prenom = (nom or "").split(), [cle(m) for m in (prenom or "").split()]
    if not mots_prenom or len(mots) <= len(mots_prenom):
        return nom, prenom
    if [cle(m) for m in mots[-len(mots_prenom):]] == mots_prenom:
        return " ".join(mots[:-len(mots_prenom)]), prenom
    if [cle(m) for m in mots[:len(mots_prenom)]] == mots_prenom:
        return " ".join(mots[len(mots_prenom):]), prenom
    return nom, prenom


def rapprocher_patient(nom: str, prenom: str, naissance: date | None,
                       lieux: list[Lieu] | None) -> tuple[list[Patient], str]:
    """(patients trouvés, où) ; où = « lieu » (dans un des lieux donnés), « ailleurs »
    (fiche dans un autre lieu), « inconnu ». Lecture seule ; clé de rapprochement du
    référentiel (``nom|prénom|naissance``)."""
    formes = _formes_du_nom(nom, prenom)
    if not formes:
        return [], "inconnu"

    def chercher(base) -> list[Patient]:
        trouves: dict[int, Patient] = {}
        for kn, kp in formes:
            prefixe = f"{kn}|{kp}|" if kp else f"{kn}|"
            for p in base.filter(cle_rapprochement__startswith=prefixe).select_related(
                    "lieu_de_vie")[:20]:
                if naissance is None or p.date_naissance in (None, naissance):
                    trouves[p.pk] = p
        return sorted(trouves.values(), key=lambda p: (p.nom, p.prenom, p.pk))

    actifs = Patient.objects.actifs()
    if lieux:
        dans_lieu = chercher(actifs.filter(lieu_de_vie__in=lieux))
        if dans_lieu:
            return dans_lieu, "lieu"
        ailleurs = chercher(actifs)
        return ailleurs, ("ailleurs" if ailleurs else "inconnu")
    trouves = chercher(actifs)
    return trouves, ("base" if trouves else "inconnu")


def _sans_civilite(texte: str) -> list[str]:
    """Mots d'un nom écrit, sans civilité ni ponctuation, casse d'origine."""
    mots = re.findall(r"[^\W\d_][\w'’-]*", texte or "")
    return [m for m in mots if cle(m) not in CIVILITES]


def decouper_nom(texte: str | None) -> tuple[str, str]:
    """« Mme Claire FICTIVE » → (« FICTIVE », « Claire ») ; « Mme Fictive » → (« Fictive »,
    « ») ; sans majuscules, le dernier mot est pris pour le nom."""
    mots = _sans_civilite(texte or "")
    if not mots:
        return "", ""
    majuscules = [m for m in mots if len(m) > 1 and m.isupper()]
    if majuscules and len(majuscules) < len(mots):
        return " ".join(majuscules), " ".join(m for m in mots if m not in majuscules)
    if len(mots) == 1:
        return mots[0], ""
    return mots[-1], " ".join(mots[:-1])


def type_demandeur(fonction: str | None, demandeur: str | None = "") -> str:
    """Type de contact déduit de la fonction écrite (prudent : « Autre » sinon)."""
    k = cle(f"{fonction or ''} {demandeur or ''}")
    mots = set(k.split())
    if "idec" in mots or ("infirmiere" in k and "coordin" in k) or "coordinatrice" in mots:
        return TypeContact.IDEC
    if "infirmier" in k:
        return TypeContact.INFIRMIERE
    if "secretar" in k or "secretaire" in k:
        return TypeContact.SECRETARIAT
    if mots & {"tuteur", "tutrice", "curateur", "curatrice", "mandataire", "tutelle",
               "curatelle"}:
        return TypeContact.TUTEUR_CURATEUR
    if mots & {"medecin", "docteur", "dr"}:
        return TypeContact.MEDECIN
    if mots & {"fille", "fils", "epouse", "epoux", "mari", "femme", "aidant", "aidante",
               "famille", "niece", "neveu", "soeur", "frere", "conjoint", "conjointe",
               "belle", "beau", "petite", "petit"}:
        return TypeContact.AIDANT
    return TypeContact.AUTRE


def rapprocher_demandeur(texte: str | None, candidats) -> Contact | None:
    """Le contact dont le nom (et le prénom, s'il est écrit) figure dans le nom lu ; None
    si aucun ou plusieurs."""
    lus = {cle(m) for m in _sans_civilite(texte or "")}
    if not lus:
        return None
    trouves = []
    for contact in candidats:
        nom = set(cle(contact.nom).split())
        if not nom or not nom <= lus:
            continue
        reste = lus - nom
        if reste and contact.prenom and not set(cle(contact.prenom).split()) <= reste:
            continue
        trouves.append(contact)
    return trouves[0] if len(trouves) == 1 else None


# --- Compétence « e-mail → demandes » -----------------------------------------------------------


def _texte(valeur, longueur: int) -> str:
    return valeur.strip()[:longueur] if isinstance(valeur, str) else ""


def reference_email(demande) -> date:
    try:
        return date.fromisoformat(str((demande.entree or {}).get("recu_le")))
    except ValueError:
        return demande.cree_le.date() if demande.cree_le else horloge.aujourdhui()


def preparer_email(demande) -> RequeteIA:
    texte = str((demande.entree or {}).get("texte") or "")[:LONGUEUR_EMAIL_MAX]
    return RequeteIA(systeme=SYSTEME_EMAIL, utilisateur=f"E-mail :\n{texte.strip()}",
                     schema=SCHEMA_EMAIL, max_jetons=JETONS_EMAIL)


def _naissance(texte: str | None, reference: date) -> date | None:
    lue = ia_dates.lire_date(texte, reference, ia_dates.PASSE)
    if lue.date is None or lue.date.year > reference.year - 1 or lue.date.year < 1900:
        return None
    return lue.date


def _demandeurs_possibles(lieu: Lieu | None, patient: Patient | None):
    from .forms import demandeurs_possibles

    if lieu is not None:
        return list(demandeurs_possibles(lieu)[:200])
    if patient is not None:
        return [l.contact for l in patient.liens_contacts.filter(
            archive_le__isnull=True, contact__archive_le__isnull=True).select_related("contact")]
    return []


def projets_email(donnees, reference: date, texte: str, lieux: list[Lieu] | None = None
                  ) -> list[ProjetProposition]:
    """Une proposition par patient lu ET nommé dans l'e-mail (garde-fou : un patient dont
    le nom n'est pas écrit dans le texte collé est écarté). Lecture seule de la base."""
    from . import demandes as dem

    if not isinstance(donnees, dict):
        return []
    patients_lus = [p for p in donnees.get("patients") or []
                    if isinstance(p, dict) and _texte(p.get("nom"), 80)
                    and figure_dans(_texte(p.get("nom"), 80), texte, ignorer=CIVILITES)]
    if not patients_lus:
        return []
    lieux = lieux if lieux is not None else lieux_actifs()
    etablissement = _texte(donnees.get("etablissement"), 160)
    if not figure_dans(etablissement, texte):
        etablissement = ""  # non écrit dans l'e-mail : à choisir par l'utilisateur
    domicile = est_domicile(etablissement)
    lieu_sur, lieux_candidats = rapprocher_lieu(etablissement, lieux)

    date_lue = ia_dates.lire_date(donnees.get("date_email"), reference, ia_dates.PASSE)
    if date_lue.date is not None and date_lue.sure:
        jour, explication_date = date_lue.date, "date de l'e-mail"
    else:
        jour, explication_date = reference, "date du jour (l'e-mail n'en donne pas)"

    demandeur_lu = _texte(donnees.get("demandeur"), 120)
    if not figure_dans(demandeur_lu, texte, ignorer=CIVILITES):
        demandeur_lu = ""
    fonction = _texte(donnees.get("fonction"), 80)
    if not motif_de_l_email(fonction, texte):
        fonction = ""
    d_nom, d_prenom = decouper_nom(demandeur_lu)
    motif = _texte(donnees.get("motif"), 120)
    if donnees.get("motif") is None:
        # Rien de rendu : le motif proposé par défaut, comme à la saisie à la main.
        motif = dem.parametres().motif_par_defaut
    elif not motif_de_l_email(motif, texte):
        motif = ""  # pas fait de mots de l'e-mail : laissé vide
    ordonnance = donnees.get("ordonnance_jointe")
    ordonnance = ordonnance if ordonnance in ("oui", "non", "non_dit") else "non_dit"

    projets, vus = [], set()
    for rang, lu in enumerate(patients_lus[:PATIENTS_MAX], start=1):
        nom, prenom = sans_prenom_repete(_texte(lu.get("nom"), 80), _texte(lu.get("prenom"), 80))
        naissance = _naissance(lu.get("naissance"), reference)
        cle_patient = (cle(nom), cle(prenom))
        if cle_patient in vus:
            continue
        vus.add(cle_patient)
        cherches = [lieu_sur] if lieu_sur else lieux_candidats
        trouves, ou = rapprocher_patient(nom, prenom, naissance, cherches)
        patient = trouves[0] if len(trouves) == 1 else None
        lieu = lieu_sur
        if lieu is None and patient is not None and (ou == "lieu" or domicile or not lieux_candidats):
            lieu = patient.lieu_de_vie  # lieu ambigu ou domicile : celui du patient
        a_choisir = lieu is None and len(lieux_candidats) > 1
        demandeur = rapprocher_demandeur(demandeur_lu, _demandeurs_possibles(lieu, patient))
        nom_affiche = f"{nom.upper()} {prenom}".strip()
        valeur = {
            "patient_lu": nom_affiche, "patient_nom": nom, "patient_prenom": prenom,
            "patient_naissance": naissance.isoformat() if naissance else None,
            "patient_choix": f"id:{patient.pk}" if patient else "a_identifier",
            "patient_trouve": ("plusieurs" if len(trouves) > 1 else ou),
            "patients_candidats": [p.pk for p in trouves[:6]],
            "lieu_id": lieu.pk if lieu else None,
            "lieux_candidats": [l.pk for l in lieux_candidats[:6]],
            "lieu_lu": etablissement, "lieu_a_choisir": a_choisir, "domicile": domicile,
            "demandeur_choix": f"id:{demandeur.pk}" if demandeur else "aucun",
            "demandeur_lu": demandeur_lu, "demandeur_fonction": fonction,
            "demandeur_nom": d_nom, "demandeur_prenom": d_prenom,
            "demandeur_type": type_demandeur(fonction, demandeur_lu),
            "motif": motif, "date": jour.isoformat(), "date_explication": explication_date,
            "ordonnance_jointe": ordonnance, "passage": passage(texte, nom),
        }
        projets.append(ProjetProposition(
            champ=f"demande_{rang}", libelle="Demande de bilan", valeur=valeur,
            valeur_affichee=(f"{patient.reference if patient else nom_affiche}"
                             f" — {lieu or 'lieu à préciser'}")[:500],
            explication=""))
    return projets


def interpreter_email(demande, reponse) -> list[ProjetProposition]:
    return projets_email(reponse.donnees, reference_email(demande),
                         str((demande.entree or {}).get("texte") or ""))


def _entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _choix_id(choix) -> int | None:
    if isinstance(choix, str) and choix.startswith("id:"):
        return _entier(choix[3:])
    return None


def _date_iso(valeur, message: str, *, naissance: bool = False) -> date:
    try:
        jour = date.fromisoformat(str(valeur))
    except ValueError:
        raise ValidationError(message) from None
    valide = (1900 <= jour.year <= horloge.aujourdhui().year) if naissance         else ia_dates.annee_valide(jour)
    if not valide:
        raise ValidationError(message)
    return jour


EXPLICATION_FICHE_PATIENT = (
    "Patient nommé dans l'e-mail, absent du logiciel ou à départager : la demande est créée "
    "« patient à identifier » ; une fois la fiche créée ou choisie, elle devient le patient "
    "de la demande.")
EXPLICATION_FICHE_DEMANDEUR = (
    "Personne qui a écrit l'e-mail, absente du logiciel : vérifiez sa fiche avant de la "
    "créer ; elle sera rattachée à l'établissement et à la demande.")


def proposer_fiches_email(proposition, valeur: dict, demande, utilisateur) -> None:
    """Décision D79 : le patient inconnu et la personne qui écrit, inconnue, ne sont jamais
    créés d'office ; une fiche à relire est déposée pour chacun, sur la demande de bilan
    créée (« À vérifier », écran des demandes). Rien si la demande a déjà son patient ou
    son demandeur, ou si le nom manque."""
    from apps.referentiels import fiches_proposees as fiches

    from .forms import TYPES_DEMANDEUR

    lieu_id = demande.lieu_id
    nom = _texte(valeur.get("patient_nom"), 120)
    if demande.patient_id is None and nom:
        fiches.proposer(
            "patient", {"nom": nom, "prenom": _texte(valeur.get("patient_prenom"), 120),
                        "date_naissance": valeur.get("patient_naissance") or ""},
            objet=demande, cibles={"lieu": lieu_id, "demande": demande.pk}, role="patient",
            libelle="Fiche à relire : patient", explication=EXPLICATION_FICHE_PATIENT,
            origine=proposition.demande, utilisateur=utilisateur)
    d_nom = _texte(valeur.get("demandeur_nom"), 120)
    if demande.demandeur_id is None and d_nom and valeur.get("demandeur_lu"):
        type_ = valeur.get("demandeur_type")
        if type_ not in {v for v, _ in TYPES_DEMANDEUR}:
            type_ = TypeContact.AUTRE
        fiches.proposer(
            "contact", {"type": type_, "nom": d_nom,
                        "prenom": _texte(valeur.get("demandeur_prenom"), 120)},
            objet=demande, cibles={"lieu": lieu_id, "demande": demande.pk,
                                   "patient": demande.patient_id},
            role="demandeur", libelle="Fiche à relire : personne qui a écrit",
            explication=EXPLICATION_FICHE_DEMANDEUR, origine=proposition.demande,
            utilisateur=utilisateur)


def accepter_email(proposition, utilisateur, valeur) -> None:
    """Crée la demande par les services du module (patient ou demandeur nouveaux compris,
    si l'utilisateur l'a choisi en corrigeant)."""
    from . import demandes as dem
    from .forms import TYPES_DEMANDEUR, nomenclature_habituelle
    from .models import CanalDemande, Nomenclature

    if not isinstance(valeur, dict):
        raise ValidationError("Proposition illisible : ignorez-la et saisissez la demande.")
    if valeur.get("lieu_a_choisir"):
        raise ValidationError("Plusieurs lieux sont possibles : touchez « Corriger » et "
                              "choisissez le bon.")
    lieu = None
    if valeur.get("lieu_id") not in (None, ""):
        lieu = Lieu.objects.actifs().filter(pk=_entier(valeur.get("lieu_id"))).first()
        if lieu is None:
            raise ValidationError("Ce lieu n'existe plus ou est archivé : choisissez-en un autre.")
    jour = _date_iso(valeur.get("date"), "Date de la demande invalide.")
    motif = _texte(valeur.get("motif"), 120)
    choix_patient = valeur.get("patient_choix")
    nom = _texte(valeur.get("patient_nom"), 120)
    prenom = _texte(valeur.get("patient_prenom"), 120)
    patient, nom_libre = None, ""
    try:
        with transaction.atomic():
            if _choix_id(choix_patient) is not None:
                patient = Patient.objects.actifs().filter(pk=_choix_id(choix_patient)).first()
                if patient is None:
                    raise ValidationError("Ce patient n'existe plus ou est archivé.")
            elif choix_patient == "nouveau":
                if lieu is None:
                    raise ValidationError("Choisissez le lieu pour créer la fiche du patient.")
                if not nom or not prenom:
                    raise ValidationError("Nom et prénom du patient sont nécessaires pour "
                                          "créer sa fiche.")
                naissance = None
                if valeur.get("patient_naissance"):
                    naissance = _date_iso(valeur["patient_naissance"],
                                          "Date de naissance invalide.", naissance=True)
                patient = dem.creer_patient(nom=nom, prenom=prenom, lieu=lieu,
                                            date_naissance=naissance, utilisateur=utilisateur)
            else:
                nom_libre = (f"{nom.upper()} {prenom}".strip()
                             or _texte(valeur.get("patient_lu"), 200))
                if not nom_libre:
                    raise ValidationError("Indiquez au moins le nom du patient.")
            choix_demandeur = valeur.get("demandeur_choix")
            demandeur = None
            note = "Demande préparée par l'assistant à partir d'un e-mail."
            if _choix_id(choix_demandeur) is not None:
                demandeur = Contact.objects.actifs().filter(
                    pk=_choix_id(choix_demandeur)).first()
                if demandeur is None:
                    raise ValidationError("Ce demandeur n'existe plus ou est archivé.")
            elif choix_demandeur == "nouveau":
                type_ = valeur.get("demandeur_type")
                if type_ not in {v for v, _ in TYPES_DEMANDEUR}:
                    type_ = TypeContact.AUTRE
                d_nom = _texte(valeur.get("demandeur_nom"), 120)
                if not d_nom:
                    raise ValidationError("Indiquez le nom du demandeur à créer.")
                demandeur = dem.creer_demandeur(
                    type=type_, nom=d_nom, prenom=_texte(valeur.get("demandeur_prenom"), 120),
                    lieu=lieu, patient=patient, utilisateur=utilisateur)
            else:
                lu = _texte(valeur.get("demandeur_lu"), 120)
                if lu:
                    fonction = _texte(valeur.get("demandeur_fonction"), 80)
                    note += f" Demandeur indiqué : {lu}{f' ({fonction})' if fonction else ''}."
            nomenclature = None
            pk = nomenclature_habituelle(lieu if lieu is not None else
                                         (patient.lieu_de_vie if patient else None))
            if pk is not None:
                nomenclature = Nomenclature.objects.filter(pk=pk).first()
            demande = dem.creer_demande(
                date=jour, canal=CanalDemande.EMAIL, motif=motif, patient=patient,
                nom_patient_libre=nom_libre, lieu=lieu, demandeur=demandeur,
                nomenclature_prevue=nomenclature, note=note, utilisateur=utilisateur)
            proposer_fiches_email(proposition, valeur, demande, utilisateur)
    except dem.DemandeInvalide as erreur:
        raise ValidationError(str(erreur)) from None
    # Lu par la vue (même objet Python que celui passé à services.accepter).
    proposition.demande_creee = demande
    logger.info("assistant demande_email proposition=%s demande=%s", proposition.pk, demande.pk)


def _patients_cites(texte_cle: str, base) -> list[Patient]:
    mots = set(texte_cle.split())
    return [p for p in base if cle(p.nom) and set(cle(p.nom).split()) <= mots
            and len(cle(p.nom)) >= 3]


def exemple_email(demande) -> dict:
    """Mode simulé : réponse vraisemblable et FICTIVE tirée de la base de démonstration.
    Le lieu cité dans l'e-mail s'il est trouvé, et au plus deux patients que l'e-mail
    NOMME (ceux du lieu d'abord ; un patient non nommé serait de toute façon écarté par le
    garde-fou de ``projets_email``) ; sinon aucune demande."""
    texte = str((demande.entree or {}).get("texte") or "")
    k = cle(texte)
    mots = set(k.split())
    meilleur, score = None, 0
    for lieu in lieux_actifs():
        siens = set(_mots(lieu.nom_simple or lieu.nom_affichage))
        if siens and siens <= mots and len(siens) > score:
            meilleur, score = lieu, len(siens)
    patients: list[Patient] = []
    demandeur = fonction = None
    if meilleur is not None:
        du_lieu = list(Patient.objects.actifs().filter(lieu_de_vie=meilleur)
                       .order_by("nom", "prenom")[:60])
        patients = _patients_cites(k, du_lieu)
        patients += [p for p in _patients_cites(k, Patient.objects.actifs().order_by("nom")[:500])
                     if p not in patients]
        idec = (Contact.objects.actifs().filter(rattachements__lieu=meilleur,
                                                type=TypeContact.IDEC).order_by("pk").first())
        if idec is not None and figure_dans(idec.nom, texte):
            demandeur, fonction = f"Mme {idec.nom}", "IDEC"
    else:
        patients = _patients_cites(k, Patient.objects.actifs().order_by("nom")[:500])
    patients = patients[:2]
    return {
        "demandeur": demandeur, "fonction": fonction,
        "etablissement": meilleur.nom_affichage if meilleur else None,
        "patients": [{"nom": p.nom.upper(), "prenom": p.prenom, "naissance": None}
                     for p in patients],
        "motif": ("bilan de déglutition" if "deglutition" in k else
                  ("bilan" if patients else None)),
        "date_email": None,
        "ordonnance_jointe": "oui" if "ordonnance" in k and "joint" in k else "non_dit",
    }


def demander_email(texte: str, utilisateur):
    """Met l'e-mail collé en file ; None si l'assistant est éteint. ValueError si le texte
    est vide ou trop long. Le même e-mail collé deux fois ne crée qu'une demande en file."""
    import hashlib

    from apps.assistant import services as assistant

    texte = (texte or "").strip()
    if not texte:
        raise ValueError("Collez d'abord le texte de l'e-mail.")
    if len(texte) > LONGUEUR_EMAIL_MAX:
        raise ValueError(f"E-mail trop long ({len(texte)} caractères) : collez seulement le "
                         f"message utile, {LONGUEUR_EMAIL_MAX} caractères au plus.")
    empreinte = hashlib.sha256(texte.encode("utf-8")).hexdigest()[:24]
    return assistant.demander(CODE_EMAIL, entree={"texte": texte,
                                                  "recu_le": horloge.aujourdhui().isoformat()},
                              utilisateur=utilisateur, cle=f"{CODE_EMAIL}:{empreinte}")


# --- Compétence « message reçu → demandes » (décisions D74, D75 du 15/11/2026) ----------------
# Un message relevé dans la boîte de réception (e-mail, ou message vocal transcrit) : le
# modèle lit l'établissement, le numéro à rappeler, la personne qui demande, les patients
# nommés et le NOMBRE de bilans quand les patients ne sont pas nommés (« trois bilans de
# déglutition »). Le code garde seulement ce qui est écrit dans le message (citation mot
# pour mot, noms, numéro, nombre), puis ``apps.assistant.boite`` crée les demandes sans
# geste (décision de l'utilisateur : l'assistant est masqué). Rien n'est jamais envoyé.

SYSTEME_RECUE = (
    "Tu lis un message reçu par une orthophoniste : un e-mail, ou un message vocal transcrit. "
    "Réponds en JSON selon le schéma. Recopie seulement ce qui est dit ; si une information "
    "manque : null. N'invente rien, ne déduis rien. demande_de_bilan : oui seulement si le "
    "message demande un ou des bilans orthophoniques. citation : la phrase qui demande le "
    "bilan, recopiée mot pour mot. etablissement : le nom tel que dit (EHPAD, résidence…), ou "
    "« domicile ». telephone : le numéro à rappeler tel que dit. demandeur et fonction : la "
    "personne qui demande. patients : chaque personne NOMMÉE pour qui un bilan est demandé. "
    "nombre_bilans : le nombre de bilans demandés s'il est dit, même sans les noms. motif : "
    "quelques mots du message. S'il n'y a aucune demande de bilan : demande_de_bilan non, "
    "liste vide."
)

SCHEMA_RECUE = {
    "type": "object",
    "properties": {
        "demande_de_bilan": {"type": "string", "enum": ["oui", "non"]},
        "citation": {"type": ["string", "null"], "maxLength": 300},
        "demandeur": {"type": ["string", "null"], "maxLength": 120},
        "fonction": {"type": ["string", "null"], "maxLength": 80},
        "etablissement": {"type": ["string", "null"], "maxLength": 160},
        "telephone": {"type": ["string", "null"], "maxLength": 40},
        "patients": SCHEMA_EMAIL["properties"]["patients"],
        "nombre_bilans": {"type": ["integer", "null"],
                          "enum": [None, *range(0, PATIENTS_MAX + 1)]},
        "motif": {"type": ["string", "null"], "maxLength": 120},
    },
    "required": ["demande_de_bilan", "citation", "demandeur", "fonction", "etablissement",
                 "telephone", "patients", "nombre_bilans", "motif"],
    "additionalProperties": False,
}
JETONS_RECUE = 450
LONGUEUR_MESSAGE_MAX = LONGUEUR_EMAIL_MAX
MOTS_CITATION_MIN = 3

NOMBRES_EN_LETTRES = {
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7,
    "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12,
}
RE_TELEPHONE = re.compile(r"(?<!\d)(?:\+33\s?(?:\(0\)\s?)?|0)[1-9](?:[\s.\-]?\d{2}){4}(?!\d)")


def citation_dans(citation: str | None, texte: str | None) -> bool:
    """Vrai si la citation (au moins trois mots) figure MOT POUR MOT dans le texte (sans
    accents, casse ni ponctuation)."""
    mots = cle(citation).split()
    if len(mots) < MOTS_CITATION_MIN:
        return False
    return f" {' '.join(mots)} " in f" {cle(texte)} "


def nombre_dans(nombre, texte: str | None) -> bool:
    """Vrai si le nombre est écrit dans le texte, en chiffres ou en lettres."""
    if not isinstance(nombre, int) or isinstance(nombre, bool) or nombre < 1:
        return False
    mots = set(cle(texte).split())
    return str(nombre) in mots or any(mot in mots for mot, valeur in NOMBRES_EN_LETTRES.items()
                                      if valeur == nombre)


def formater_telephone(chiffres_: str) -> str:
    return " ".join(chiffres_[i:i + 2] for i in range(0, 10, 2))


def _chiffres_telephone(texte: str) -> str:
    valeur = re.sub(r"\D", "", texte or "")
    if valeur.startswith("330") and len(valeur) == 12:  # +33 (0)1 23…
        valeur = valeur[3:]
    if valeur.startswith("33") and len(valeur) == 11:
        valeur = "0" + valeur[2:]
    return valeur if len(valeur) == 10 and valeur.startswith("0") else ""


def telephones_du_texte(texte: str | None) -> list[str]:
    """Numéros de téléphone français écrits dans le texte (10 chiffres), dans l'ordre."""
    trouves = []
    for correspondance in RE_TELEPHONE.finditer(texte or ""):
        numero = _chiffres_telephone(correspondance.group(0))
        if numero and numero not in trouves:
            trouves.append(numero)
    return trouves


def telephone_lu(valeur: str | None, texte: str | None) -> str:
    """Le numéro rendu par le modèle s'il est écrit dans le texte ; sinon le premier numéro
    écrit dans le texte ; sinon « ». Toujours sous la forme « 01 23 45 67 89 »."""
    ecrits = telephones_du_texte(texte)
    lu = _chiffres_telephone(valeur or "")
    if lu and lu in ecrits:
        return formater_telephone(lu)
    return formater_telephone(ecrits[0]) if ecrits else ""


def type_lieu_lu(etablissement: str | None, texte: str | None) -> str:
    """« ehpad » si le message le dit (dans le nom lu ou le texte), sinon « autre »."""
    if "ehpad" in cle(etablissement).split() or "ehpad" in cle(texte).split():
        return TypeLieu.EHPAD
    return TypeLieu.AUTRE


def lire_message_recu(donnees, texte: str) -> dict:
    """Ce que le modèle a lu, gardé seulement s'il est écrit dans le message (fonction pure,
    sans base). Rend un dictionnaire enregistrable :

    ``demande`` (bool), ``citation``, ``etablissement``, ``domicile``, ``type_lieu``,
    ``telephone``, ``demandeur_lu``, ``demandeur_nom``, ``demandeur_prenom``, ``fonction``,
    ``demandeur_type``, ``patients`` ([{nom, prenom, naissance}]), ``nombre`` (nombre lu et
    vérifié, ou None), ``nombre_total`` (demandes à créer, 12 au plus), ``motif``.

    Garde-fous : une demande n'est retenue que si la citation figure mot pour mot dans le
    message ou si un patient y est nommé ; un nombre non écrit est ignoré ; un numéro non
    écrit est remplacé par celui que le code trouve dans le texte.
    """
    vide = {"demande": False, "citation": "", "etablissement": "", "domicile": False,
            "type_lieu": TypeLieu.AUTRE, "telephone": telephone_lu(None, texte),
            "demandeur_lu": "", "demandeur_nom": "", "demandeur_prenom": "", "fonction": "",
            "demandeur_type": TypeContact.AUTRE, "patients": [], "nombre": None,
            "nombre_total": 0, "motif": ""}
    if not isinstance(donnees, dict):
        return vide
    citation = _texte(donnees.get("citation"), 300)
    citation_sure = citation_dans(citation, texte)
    patients, vus = [], set()
    for lu in donnees.get("patients") or []:
        if not isinstance(lu, dict):
            continue
        nom = _texte(lu.get("nom"), 80)
        if not nom or not figure_dans(nom, texte, ignorer=CIVILITES):
            continue
        nom, prenom = sans_prenom_repete(nom, _texte(lu.get("prenom"), 80))
        if prenom and not figure_dans(prenom, texte):
            prenom = ""
        if (cle(nom), cle(prenom)) in vus:
            continue
        vus.add((cle(nom), cle(prenom)))
        naissance = _texte(lu.get("naissance"), 40)
        patients.append({"nom": nom, "prenom": prenom,
                         "naissance": naissance if naissance and figure_dans(naissance, texte)
                         else ""})
        if len(patients) >= PATIENTS_MAX:
            break
    demande = bool(patients) or (donnees.get("demande_de_bilan") == "oui" and citation_sure)
    if not demande:
        return {**vide, "citation": citation if citation_sure else ""}
    nombre = donnees.get("nombre_bilans")
    nombre = nombre if nombre_dans(nombre, texte) and nombre <= PATIENTS_MAX else None
    total = min(PATIENTS_MAX, max(len(patients), nombre or 0) or 1)
    etablissement = _texte(donnees.get("etablissement"), 160)
    if not figure_dans(etablissement, texte):
        etablissement = ""
    domicile = est_domicile(etablissement)
    demandeur_lu = _texte(donnees.get("demandeur"), 120)
    if not figure_dans(demandeur_lu, texte, ignorer=CIVILITES):
        demandeur_lu = ""
    fonction = _texte(donnees.get("fonction"), 80)
    if not motif_de_l_email(fonction, texte):
        fonction = ""
    d_nom, d_prenom = decouper_nom(demandeur_lu)
    motif = _texte(donnees.get("motif"), 120)
    if not motif_de_l_email(motif, texte):
        motif = ""
    return {
        "demande": True, "citation": citation if citation_sure else "",
        "etablissement": "" if domicile else etablissement, "domicile": domicile,
        "type_lieu": type_lieu_lu(etablissement, texte),
        "telephone": telephone_lu(_texte(donnees.get("telephone"), 40), texte),
        "demandeur_lu": demandeur_lu, "demandeur_nom": d_nom, "demandeur_prenom": d_prenom,
        "fonction": fonction, "demandeur_type": type_demandeur(fonction, demandeur_lu),
        "patients": patients, "nombre": nombre, "nombre_total": total, "motif": motif,
    }


def _message_recu(demande):
    from apps.assistant.models import MessageRecu
    from apps.assistant.registre import ErreurDefinitive

    message = (MessageRecu.objects.filter(pk=demande.objet_id).first()
               if demande.objet_type == MessageRecu._meta.label_lower else None)
    if message is None:
        raise ErreurDefinitive("Le message reçu n'existe plus.")
    return message


def preparer_recue(demande) -> RequeteIA:
    message = _message_recu(demande)
    texte = message.texte_a_lire[:LONGUEUR_MESSAGE_MAX]
    if not texte.strip():
        from apps.assistant.registre import ErreurDefinitive

        raise ErreurDefinitive("Ce message ne contient aucun texte à lire.")
    origine = "Message vocal transcrit" if message.est_vocal else "E-mail"
    return RequeteIA(systeme=SYSTEME_RECUE, utilisateur=f"{origine} :\n{texte}",
                     schema=SCHEMA_RECUE, max_jetons=JETONS_RECUE)


def interpreter_recue(demande, reponse) -> list[ProjetProposition]:
    """Aucune proposition : la lecture est appliquée sans geste par
    ``apps.assistant.boite.lecture_terminee`` (fonction ``apres``), après les garde-fous de
    ``lire_message_recu``."""
    return []


def apres_recue(demande) -> None:
    from apps.assistant import boite

    boite.lecture_terminee(demande)


RE_ETABLISSEMENT = re.compile(
    r"\b((?:EHPAD|Ehpad|Résidence|Residence|Maison de retraite|Clinique|Foyer)"
    r"(?:\s+(?:[A-ZÉÈÀ][\w'’-]*|les|Les|des|du|de|la|La|le|Le)){1,5})")
RE_DEMANDEUR = re.compile(r"\b((?:Mme|Madame|M\.|Monsieur)\s+[A-ZÉÈ][\w'’-]+(?:\s+[A-ZÉÈ][\w'’-]+)?)")


def exemple_recue(demande) -> dict:
    """Mode simulé (démonstration) : lecture vraisemblable et FICTIVE faite par le code sur
    le texte du message (établissement, numéro, nombre de bilans, personne qui demande,
    patients de la base cités) ; sinon « aucune demande »."""
    message = _message_recu(demande)
    texte = message.texte_a_lire
    k = cle(texte)
    mots = k.split()
    phrases = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", texte) if p.strip()]
    citation = next((p for p in phrases if "bilan" in cle(p).split()
                     or "bilans" in cle(p).split()), None)
    if citation is None:
        return {"demande_de_bilan": "non", "citation": None, "demandeur": None,
                "fonction": None, "etablissement": None, "telephone": None, "patients": [],
                "nombre_bilans": None, "motif": None}
    nombre = None
    for rang, mot in enumerate(mots):
        if mot in ("bilan", "bilans") and rang:
            precedent = mots[rang - 1]
            nombre = NOMBRES_EN_LETTRES.get(precedent) or (
                int(precedent) if precedent.isdigit() and int(precedent) <= PATIENTS_MAX else None)
            if nombre:
                break
    etablissement = None
    for lieu in lieux_actifs():
        if lieu.type != TypeLieu.DOMICILE and cle(lieu.nom_affichage) and \
                f" {cle(lieu.nom_affichage)} " in f" {k} ":
            etablissement = lieu.nom_affichage
            break
    if etablissement is None:
        trouve = RE_ETABLISSEMENT.search(texte)
        if trouve:
            etablissement = re.sub(r"\s+(?:les|des|du|de|la|le)$", "", trouve.group(1).strip(),
                                   flags=re.IGNORECASE)
    demandeur = RE_DEMANDEUR.search(texte)
    patients = _patients_cites(k, Patient.objects.actifs().order_by("nom")[:500])[:PATIENTS_MAX]
    telephones = telephones_du_texte(texte)
    return {
        "demande_de_bilan": "oui", "citation": citation[:300],
        "demandeur": demandeur.group(1) if demandeur else None,
        "fonction": ("IDEC" if "idec" in mots else
                     ("infirmière coordinatrice" if "coordinatrice" in mots else None)),
        "etablissement": etablissement[:160] if etablissement else None,
        "telephone": formater_telephone(telephones[0]) if telephones else None,
        "patients": [{"nom": p.nom.upper(), "prenom": p.prenom, "naissance": None}
                     for p in patients],
        "nombre_bilans": nombre,
        "motif": "bilan de déglutition" if "deglutition" in mots else "bilan",
    }


# --- Compétence « photo de l'agenda → visites » ----------------------------------------------


def document_agenda(demande):
    from apps.documents.models import Document

    if demande.objet_type != Document._meta.label_lower:
        raise LookupError("document introuvable")
    document = Document.objects.filter(pk=demande.objet_id).first()
    if document is None:
        raise LookupError("document introuvable")
    return document


def type_image(contenu: bytes) -> str | None:
    from apps.ordonnances.forms import type_de_fichier

    trouve = type_de_fichier(contenu[:16])
    return trouve[1] if trouve and trouve[1].startswith("image/") else None


def reference_agenda(demande) -> date:
    try:
        return date.fromisoformat(str((demande.entree or {}).get("date_photo")))
    except ValueError:
        return demande.cree_le.date() if demande.cree_le else horloge.aujourdhui()


def preparer_agenda(demande) -> RequeteIA:
    from apps.assistant.images import reduire
    from apps.documents import stockage

    document = document_agenda(demande)
    contenu = stockage.ouvrir(document).read_bytes()
    mime = type_image(contenu)
    if mime is None:
        raise ValueError("format d'image non pris en charge")
    return RequeteIA(systeme=SYSTEME_AGENDA, utilisateur=MESSAGE_AGENDA,
                     images=(reduire(contenu, mime),), schema=SCHEMA_AGENDA,
                     max_jetons=JETONS_AGENDA)


def projets_agenda(donnees, reference: date, lieux: list[Lieu] | None = None
                   ) -> list[ProjetProposition]:
    """Une proposition par ligne lue : lignes barrées écartées, 25 au plus, deux lignes de
    même date et même lieu n'en font qu'une.

    Garde-fou (le texte lu ne peut pas être vérifié contre l'image) : une ligne n'est
    cochée d'office (``cocher``) que si le lieu est un rapprochement EXACT d'un lieu existant
    (nom d'affichage ou nom simple identique, sans accents ni casse) et la date une date
    complète (jour et mois écrits) à venir."""
    if not isinstance(donnees, dict):
        return []
    lieux = lieux if lieux is not None else lieux_actifs()
    projets, vues = [], set()
    for rang, ligne in enumerate((donnees.get("lignes") or [])[:LIGNES_AGENDA_MAX], start=1):
        if not isinstance(ligne, dict) or ligne.get("barree") is True:
            continue
        texte = _texte(ligne.get("texte"), LONGUEUR_TEXTE_LIGNE)
        lieu_lu = _texte(ligne.get("lieu"), 120)
        date_ecrite = _texte(ligne.get("date"), 40)
        if not (texte or lieu_lu or date_ecrite):
            continue
        lue = ia_dates.lire_date(date_ecrite, reference, ia_dates.AVENIR)
        lieu, candidats = rapprocher_lieu(lieu_lu, lieux)
        explication_lieu = ""
        if lieu is None and not candidats and lieu_lu:
            # Un nom de patient écrit à la place du lieu (visite à domicile).
            nom, prenom = decouper_nom(lieu_lu)
            trouves, _ = rapprocher_patient(nom, prenom, None, None)
            if len(trouves) == 1:
                lieu, candidats = trouves[0].lieu_de_vie, [trouves[0].lieu_de_vie]
                explication_lieu = "lieu de vie du patient écrit"
            elif trouves:
                candidats = list({p.lieu_de_vie_id: p.lieu_de_vie for p in trouves}.values())
        if lieu is not None and lieu.archive_le is not None:
            lieu = None
        cle_ligne = (lue.date.isoformat() if lue.date else cle(date_ecrite),
                     lieu.pk if lieu else cle(lieu_lu))
        if cle_ligne in vues:
            continue  # même date, même lieu : une seule ligne
        vues.add(cle_ligne)
        exact = lieu is not None and lieu_exact(lieu_lu, lieux) == lieu
        cocher = bool(exact and lue.date and lue.sure and lue.complete
                      and lue.date >= reference)
        valeur = {
            "texte": texte, "date_lue": date_ecrite, "lieu_lu": lieu_lu,
            "heure": _texte(ligne.get("heure"), 20),
            "date": lue.date.isoformat() if lue.date else None, "date_sure": lue.sure,
            "date_explication": lue.explication,
            "lieu_id": lieu.pk if lieu else None, "lieu_sur": lieu is not None,
            "lieux_candidats": [l.pk for l in candidats[:6]],
            "lieu_explication": explication_lieu,
            "lieu_exact": exact, "date_complete": lue.complete, "cocher": cocher,
        }
        affiche = f"{lue.date:%d/%m/%Y}" if lue.date else "date à préciser"
        projets.append(ProjetProposition(
            champ=f"ligne_{rang}", libelle=f"Ligne {rang}", valeur=valeur,
            valeur_affichee=f"{affiche} — {lieu or 'lieu à préciser'}"[:500]))
    return projets


def interpreter_agenda(demande, reponse) -> list[ProjetProposition]:
    return projets_agenda(reponse.donnees, reference_agenda(demande))


def accepter_agenda(proposition, utilisateur, valeur) -> None:
    """Crée la visite de cette date dans ce lieu si elle n'existe pas (jamais deux) ; aucun
    acte, aucun patient, aucun contrôle de planning."""
    from .models import Visite
    from .services import visite_pour

    if not isinstance(valeur, dict):
        raise ValidationError("Ligne illisible.")
    if not valeur.get("date"):
        raise ValidationError("Indiquez la date de la visite.")
    jour = _date_iso(valeur.get("date"), "Date de la visite invalide.")
    lieu = Lieu.objects.actifs().filter(pk=_entier(valeur.get("lieu_id"))).first() \
        if valeur.get("lieu_id") not in (None, "") else None
    if lieu is None:
        raise ValidationError("Choisissez le lieu de la visite.")
    existait = Visite.objects.filter(date=jour, lieu=lieu).exists()
    visite = visite_pour(jour, lieu)
    if not existait:
        tracer("visite_creee", visite, utilisateur=utilisateur, lieu=lieu.pk,
               origine="agenda", proposition=proposition.pk)
    proposition.visite_creee = visite
    proposition.visite_existait = existait


def exemple_agenda(demande) -> dict:
    """Mode simulé : trois lignes FICTIVES, sur des lieux existants, aux jours à venir
    (écritures variées : « mardi 17 novembre », « 18/11 », « 23 novembre »)."""
    reference = reference_agenda(demande)
    lieux = [l for l in lieux_actifs() if l.type != TypeLieu.DOMICILE][:3] or lieux_actifs()[:3]
    mois = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
            "septembre", "octobre", "novembre", "décembre")
    lignes = []
    for rang, (lieu, decalage) in enumerate(zip(lieux, (1, 2, 5))):
        jour = reference + timedelta(days=decalage)
        ecrite = (f"{ia_dates.NOMS_JOURS[jour.weekday()]} {jour.day} {mois[jour.month - 1]}"
                  if rang == 0 else f"{jour:%d/%m}" if rang == 1
                  else f"{jour.day} {mois[jour.month - 1]}")
        nom = lieu.nom_affichage
        lignes.append({"date": ecrite, "lieu": nom, "heure": ("9h30", "14h", None)[rang],
                       "texte": f"{nom} bilans", "barree": False})
    return {"lignes": lignes}


# --- Enregistrement ----------------------------------------------------------------------------


def brancher() -> None:
    """Déclare les compétences (appelé par ActesConfig.ready)."""
    from django.urls import reverse

    # Présentation « propre » : l'écran « À vérifier » mène aux cartes de l'e-mail et au
    # tableau de l'agenda, où se fait la vérification (rien n'est créé d'ailleurs).
    enregistrer(Competence(
        code=CODE_EMAIL, libelle="Préparer les demandes à partir d'un e-mail",
        preparer=preparer_email, interpreter=interpreter_email, accepter=accepter_email,
        exemple=exemple_email, presentation="propre",
        titre_objet=lambda objet: "Demandes de bilan lues dans un e-mail collé",
        # L'écran des demandes (page entière), à l'endroit du bloc de l'assistant —
        # « actes:assistant_email » n'est que le fragment rafraîchi par cet écran.
        url_objet=lambda objet: reverse("actes:demandes") + "#assistant-email",
        description=("Lit un e-mail collé et prépare une demande de bilan par patient "
                     "nommé dans l'e-mail ; vous vérifiez avant de créer.")))
    enregistrer(Competence(
        code=CODE_RECUE, libelle="Lire un message reçu (e-mail ou message vocal)",
        preparer=preparer_recue, interpreter=interpreter_recue, apres=apres_recue,
        exemple=exemple_recue, presentation="propre",
        titre_objet=lambda message: "Message reçu dans la boîte",
        url_objet=lambda message: reverse("assistant:message", args=[message.pk]),
        description=("Lit chaque message relevé dans la boîte mail (un message vocal est "
                     "d'abord transcrit) et crée les demandes de bilan qu'il contient ; "
                     "vous pouvez les annuler d'un toucher.")))
    enregistrer(Competence(
        code=CODE_AGENDA, libelle="Lire une page de l'agenda papier",
        preparer=preparer_agenda, interpreter=interpreter_agenda, accepter=accepter_agenda,
        exemple=exemple_agenda, presentation="propre",
        titre_objet=lambda document: "Visites lues sur une photo de l'agenda",
        url_objet=lambda document: reverse("actes:agenda_page", args=[document.pk]),
        description=("Lit la photo d'une page de l'agenda papier et propose les visites, "
                     "ligne par ligne ; vous cochez celles à créer.")))
