"""Gestion des journaux du logiciel (décision D78 du 15/11/2026).

« On garde des logs sans cesse, on les consolide juste tous les 30 jours, je dois créer un
journal en cas de problème majeur. »

Règle du brief §10 : les journaux techniques ne contiennent ni nom de patient ni contenu de
document ; seulement des codes, des identifiants numériques, des noms de champ, des durées,
des types d'erreur. Le message d'une exception et la valeur des variables n'y entrent
JAMAIS (ils peuvent contenir un nom).

Dossier : ``settings.JOURNAUX_DIR`` (``<dossier des données>/journaux``)

- ``technique-AAAA-MM-JJ.log`` : journal technique du jour, une ligne par événement, UTF-8,
  écrit en ajout par ``FichierJournalier`` (branché dans ``settings.LOGGING``, en plus de
  la console). Dossier non inscriptible : rien n'échoue, la console reste seule.
- ``archives/technique-AAAA-MM.zip`` : les fichiers du jour de plus de
  ``settings.JOURNAUX_CONSOLIDATION_JOURS`` jours, regroupés par mois par l'entretien
  ``consolider_journaux`` ; un fichier n'est retiré qu'après relecture dans l'archive.
- ``archives/<nom>-AAAA-MM.jsonl.zip`` : lignes archivées par les autres applications.
- ``rapports/rapport-probleme-AAAAMMJJ-HHMMSS.zip`` : rapports de problème.

Interface pour les autres applications
--------------------------------------

``archiver_lignes(nom, lignes, *, mois) -> int``
    Ajoute chaque élément de ``lignes`` (sérialisable en JSON, dates et ``Decimal``
    compris) comme une ligne JSON dans ``archives/<nom>-AAAA-MM.jsonl.zip``. ``nom`` :
    minuscules, chiffres, ``_`` ou ``-`` (60 caractères au plus) ; ``mois`` : une
    ``date``, un ``datetime`` ou le texte ``"AAAA-MM"``. Écriture atomique (archive
    temporaire relue, puis remplacement) : une archive existante est complétée, jamais
    écrasée à perte. Rend le nombre de lignes écrites. En cas d'échec, lève une exception
    (``OSError``, ``ArchiveIllisible``…) : l'appelant ne doit alors RIEN effacer.
    Attention : ces archives peuvent contenir des données personnelles ; elles restent
    sur le poste et n'entrent jamais dans un rapport de problème.

``noter_incident(origine, exception, *, chemin="", methode="", vue="") -> Incident | None``
    Trace durable d'une erreur non prévue (modèle ``Incident``) : origine (``"page"``,
    ``"entretien"``, ``"travailleur"``, ``"autre"``), type de l'exception, pile réduite
    aux fichiers, lignes et fonctions. Ne lève jamais ; une même exception n'est notée
    qu'une fois. Les pages sont couvertes par ``middleware.IncidentsMiddleware`` ; les
    erreurs des loggers ``ortho.entretien`` et ``ortho.assistant.travailleur`` par
    ``GestionnaireIncidents`` (branché dans ``settings.LOGGING``).

``consolider_journaux(*, aujourd_hui=None, jours=None) -> int``
    Fonction d'entretien (``settings.ENTRETIEN_FONCTIONS``), idempotente.

``creer_rapport(description, *, utilisateur=None) -> Path``
    Rapport de problème (ZIP) à transmettre à la personne qui dépanne : rien de personnel.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import sys
import threading
import time
import traceback
import unicodedata
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder

logger = logging.getLogger("ortho.journaux")

PREFIXE_TECHNIQUE = "technique"
MOTIF_TECHNIQUE = re.compile(r"^technique-(\d{4})-(\d{2})-(\d{2})\.log$")
MOTIF_NOM_ARCHIVE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
NIVEAUX_ERREUR = ("ERROR", "CRITICAL")

ORIGINE_PAGE = "page"
ORIGINE_ENTRETIEN = "entretien"
ORIGINE_TRAVAILLEUR = "travailleur"
ORIGINE_AUTRE = "autre"

# Loggers dont une erreur (avec une exception en cours) devient un incident.
LOGGERS_INCIDENTS = {
    "ortho.entretien": ORIGINE_ENTRETIEN,
    "ortho.assistant.travailleur": ORIGINE_TRAVAILLEUR,
}

_verrou_archives = threading.Lock()
_garde = threading.local()


class ArchiveIllisible(OSError):
    """Une archive existante ne se relit pas : on n'y touche pas (rien n'est perdu)."""


# --- Dossiers -----------------------------------------------------------------------------


def dossier_journaux() -> Path:
    dossier = getattr(settings, "JOURNAUX_DIR", None)
    return Path(dossier) if dossier else Path(settings.DATA_DIR) / "journaux"


def dossier_archives() -> Path:
    return dossier_journaux() / "archives"


def dossier_rapports() -> Path:
    return dossier_journaux() / "rapports"


def nom_fichier_du_jour(jour: date) -> str:
    return f"{PREFIXE_TECHNIQUE}-{jour:%Y-%m-%d}.log"


def _reglage(nom: str, defaut: int) -> int:
    return int(getattr(settings, nom, defaut))


def jours_consolidation() -> int:
    """Âge (en jours) au-delà duquel un journal du jour rejoint l'archive du mois."""
    return max(_reglage("JOURNAUX_CONSOLIDATION_JOURS", 30), 1)


# --- Réduction des exceptions : jamais de message, jamais de valeur -------------------------


def nom_type(exception: BaseException) -> str:
    """Nom qualifié de la classe de l'exception (« django.db.utils.IntegrityError »)."""
    classe = type(exception)
    module = getattr(classe, "__module__", "") or ""
    nom = getattr(classe, "__qualname__", classe.__name__)
    return nom if module in ("builtins", "") else f"{module}.{nom}"


def fichier_court(chemin: str) -> str:
    """Chemin d'un fichier de code sans le début propre au poste (qui contient souvent le
    nom du compte Windows) : relatif au logiciel, aux bibliothèques ou réduit au nom."""
    texte = (chemin or "").replace("\\", "/")
    if texte.startswith("<"):
        return texte[:80]
    base = str(settings.BASE_DIR).replace("\\", "/").rstrip("/") + "/"
    if texte.lower().startswith(base.lower()):
        return texte[len(base):]
    for marque in ("/site-packages/", "/Lib/", "/lib/"):
        position = texte.rfind(marque)
        if position >= 0:
            reste = texte[position + len(marque):]
            if marque != "/site-packages/":
                reste = re.sub(r"^python\d[\d.]*/", "", reste)
            return reste
    return texte.rsplit("/", 1)[-1]


def pile_reduite(exception: BaseException, *, max_cadres: int = 40,
                 max_causes: int = 3) -> list[str]:
    """Lignes « fichier:ligne dans fonction », de l'appel le plus ancien au plus récent,
    puis les causes enchaînées (type seulement). Ni message, ni texte de code, ni valeur."""
    lignes: list[str] = []
    courante: BaseException | None = exception
    vues: set[int] = set()
    rang = 0
    while courante is not None and id(courante) not in vues and rang <= max_causes:
        vues.add(id(courante))
        if rang:
            lignes.append(f"cause : {nom_type(courante)}")
        cadres = traceback.extract_tb(courante.__traceback__)[-max_cadres:]
        lignes.extend(f"{fichier_court(c.filename)}:{c.lineno} dans {c.name}" for c in cadres)
        courante = courante.__cause__ or (None if courante.__suppress_context__
                                         else courante.__context__)
        rang += 1
    return lignes


# --- Chemins de page -------------------------------------------------------------------------

_SEGMENT_SUR = re.compile(r"^[a-z0-9_-]{1,40}$")


def chemin_sur(chemin: str) -> str:
    """Chemin d'une page sans paramètres de requête ; un morceau qui n'a pas la forme d'un
    mot de l'application ou d'un identifiant (« Dupont.pdf ») est remplacé par « * »."""
    chemin = (chemin or "").split("?", 1)[0].split("#", 1)[0]
    morceaux = [m if (not m or _SEGMENT_SUR.match(m)) else "*" for m in chemin.split("/")]
    return "/".join(morceaux)[:255] or "/"


# --- Journal technique sur disque -----------------------------------------------------------


def _message_sur(record: logging.LogRecord) -> str:
    """Message de l'enregistrement ; ceux de Django sur les requêtes sont réécrits (code de
    réponse et chemin sans paramètres)."""
    if record.name in ("django.request", "django.server"):
        requete = getattr(record, "request", None)
        chemin = chemin_sur(getattr(requete, "path", "") or "") if requete is not None else "-"
        statut = getattr(record, "status_code", None) or "-"
        return f"réponse {statut} chemin={chemin}"
    try:
        return record.getMessage()
    except Exception:  # arguments qui ne correspondent pas au format : le format seul
        return str(record.msg)


class FormatTechnique(logging.Formatter):
    """Une ligne par événement : « AAAA-MM-JJ HH:MM:SS,mmm NIVEAU logger message », suivie,
    s'il y a une exception, de son type et de sa pile réduite. Ne touche pas à
    l'enregistrement (partagé avec la console)."""

    LONGUEUR_MAX = 4000

    def format(self, record: logging.LogRecord) -> str:
        horodatage = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.created))
        ligne = (f"{horodatage},{int(record.msecs):03d} {record.levelname} {record.name} "
                 f"{_message_sur(record)}")
        if record.exc_info and record.exc_info[1] is not None:
            erreur = record.exc_info[1]
            ligne += (f" | exception={nom_type(erreur)} pile="
                      + " > ".join(pile_reduite(erreur, max_cadres=15, max_causes=1)))
        ligne = ligne.replace("\r", " ").replace("\n", " ⏎ ")
        return ligne[:self.LONGUEUR_MAX]


class FichierJournalier(logging.Handler):
    """Écrit le journal technique dans ``<dossier>/technique-AAAA-MM-JJ.log`` (date du
    poste au moment de l'événement), en ajout, UTF-8. Le fichier est ouvert à chaque
    écriture : le changement de jour et la consolidation n'ont rien à fermer.

    Dossier impossible à créer ou à écrire : le gestionnaire se tait (la console garde
    tout) et réessaie une minute plus tard."""

    PAUSE_APRES_ECHEC_S = 60.0

    def __init__(self, dossier: str | os.PathLike | None = None, level=logging.NOTSET):
        super().__init__(level)
        self.dossier = Path(dossier) if dossier else None
        self._pause_jusqu_a = 0.0
        self.setFormatter(FormatTechnique())
        self._preparer()

    def _preparer(self) -> bool:
        if self.dossier is None:
            return False
        try:
            self.dossier.mkdir(parents=True, exist_ok=True)
            return True
        except OSError:
            self._pause_jusqu_a = time.monotonic() + self.PAUSE_APRES_ECHEC_S
            return False

    def chemin_pour(self, instant: float) -> Path:
        return self.dossier / nom_fichier_du_jour(date.fromtimestamp(instant))

    def emit(self, record: logging.LogRecord) -> None:
        if self.dossier is None or time.monotonic() < self._pause_jusqu_a:
            return
        try:
            ligne = self.format(record)
            chemin = self.chemin_pour(record.created)
            try:
                fichier = open(chemin, "a", encoding="utf-8", newline="\n")
            except FileNotFoundError:
                if not self._preparer():
                    return
                fichier = open(chemin, "a", encoding="utf-8", newline="\n")
            with fichier:
                fichier.write(ligne + "\n")
        except OSError:
            self._pause_jusqu_a = time.monotonic() + self.PAUSE_APRES_ECHEC_S
        except Exception:  # jamais d'erreur du journal dans le logiciel
            pass


# --- Incidents ------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def version_logiciel() -> str:
    """Numéro du commit git (12 caractères) s'il est lisible, sinon la version du paquet
    d'installation (VERSION.txt), sinon « inconnue ». Aucun appel à git : lecture des
    fichiers seulement."""
    racine = Path(settings.BASE_DIR)
    try:
        commit = _commit_git(racine / ".git")
        if commit:
            return commit[:12]
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    for chemin in (racine / "VERSION.txt", racine.parent / "VERSION.txt"):
        try:
            for ligne in chemin.read_text(encoding="utf-8").splitlines():
                if ligne.lower().startswith("version :"):
                    valeur = ligne.split(":", 1)[1].strip()
                    if valeur:
                        return valeur[:60]
        except (OSError, UnicodeDecodeError):
            continue
    return "inconnue"


def _commit_git(dossier_git: Path) -> str | None:
    if dossier_git.is_file():  # copie de travail secondaire : « gitdir: chemin »
        contenu = dossier_git.read_text(encoding="utf-8").strip()
        if not contenu.startswith("gitdir:"):
            return None
        dossier_git = (dossier_git.parent / contenu.split(":", 1)[1].strip()).resolve()
    tete = (dossier_git / "HEAD").read_text(encoding="utf-8").strip()
    if not tete.startswith("ref:"):
        return tete if re.fullmatch(r"[0-9a-f]{40,64}", tete) else None
    reference = tete.split(":", 1)[1].strip()
    communs = [dossier_git]
    fichier_commun = dossier_git / "commondir"
    if fichier_commun.is_file():
        communs.append((dossier_git / fichier_commun.read_text(encoding="utf-8").strip())
                       .resolve())
    for dossier in communs:
        fichier = dossier / reference
        if fichier.is_file():
            valeur = fichier.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[0-9a-f]{40,64}", valeur):
                return valeur
        emballes = dossier / "packed-refs"
        if emballes.is_file():
            for ligne in emballes.read_text(encoding="utf-8").splitlines():
                morceaux = ligne.split()
                if len(morceaux) == 2 and morceaux[1] == reference:
                    return morceaux[0]
    return None


def _deja_note(exception: BaseException) -> bool:
    return bool(getattr(exception, "_ortho_incident_note", False))


def _marquer(exception: BaseException) -> None:
    try:
        exception._ortho_incident_note = True
    except Exception:  # certaines exceptions refusent les attributs
        pass


def noter_incident(origine: str, exception: BaseException | None, *, chemin: str = "",
                   methode: str = "", vue: str = ""):
    """Enregistre un incident (modèle ``Incident``) et l'écrit au journal technique.

    Ne lève jamais : un échec d'écriture est seulement signalé au journal technique.
    Rend l'incident créé, ou None (déjà noté, base indisponible).
    """
    if exception is not None and _deja_note(exception):
        return None
    if getattr(_garde, "actif", False):
        return None
    _garde.actif = True
    try:
        if exception is not None:
            _marquer(exception)
        type_exception = nom_type(exception)[:200] if exception is not None else ""
        pile = "\n".join(pile_reduite(exception)) if exception is not None else ""
        incident = None
        try:
            from django.db import transaction

            from .models import Incident

            origines = {valeur for valeur, _ in Incident.Origine.choices}
            if transaction.get_connection().needs_rollback:
                raise RuntimeError("transaction en échec")
            with transaction.atomic():
                incident = Incident.objects.create(
                    origine=origine if origine in origines else ORIGINE_AUTRE,
                    chemin=(chemin or "")[:255], methode=(methode or "")[:10],
                    vue=(vue or "")[:150], type_exception=type_exception, pile=pile,
                    version=version_logiciel()[:80])
        except Exception as erreur:
            logger.warning("incident non enregistré en base (%s)", type(erreur).__name__)
        logger.error("incident id=%s origine=%s type=%s chemin=%s",
                     incident.pk if incident is not None else "-", origine,
                     type_exception or "-", chemin or "-")
        return incident
    except Exception:
        return None
    finally:
        _garde.actif = False


def problemes_a_voir():
    """Avertissement de l'accueil (décision D112 du 22/11/2026) : « 2 problèmes à voir »,
    avec un lien vers Plus → Journal, tant que des incidents ne sont pas marqués « Vu »
    (bouton « Vu » ou « Tout marquer « Vu » » de l'écran Journal). Rien sinon."""
    from django.urls import reverse

    from .avertissements import Avertissement
    from .models import Incident

    nombre = Incident.objects.filter(vu=False).count()
    if not nombre:
        return None
    if nombre == 1:
        texte = ("1 problème à voir : le logiciel a rencontré une erreur inattendue. Ouvrez "
                 "Plus → Journal, puis marquez-le « Vu ».")
    else:
        texte = (f"{nombre} problèmes à voir : le logiciel a rencontré des erreurs "
                 "inattendues. Ouvrez Plus → Journal, puis marquez-les « Vu ».")
    return Avertissement("attention", texte, reverse("socle:journal") + "#incidents")


class GestionnaireIncidents(logging.Handler):
    """Fait un incident de chaque erreur journalisée par l'entretien ou par le travailleur
    de l'assistant pendant qu'une exception est traitée (l'exception est lue dans
    ``record.exc_info`` ou, à défaut, dans ``sys.exc_info()`` : ces journaux sont écrits
    dans le bloc ``except``). Le message de l'exception n'est jamais lu."""

    def __init__(self, level=logging.ERROR):
        super().__init__(level)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.exc_info and record.exc_info[1] is not None:
                exception = record.exc_info[1]
            else:
                exception = sys.exc_info()[1]
            if exception is None or _deja_note(exception):
                return
            origine = ORIGINE_AUTRE
            for prefixe, valeur in LOGGERS_INCIDENTS.items():
                if record.name == prefixe or record.name.startswith(prefixe + "."):
                    origine = valeur
            chemin = ""
            if (isinstance(record.msg, str) and record.msg.startswith("entretien fonction=")
                    and isinstance(record.args, tuple) and record.args
                    and isinstance(record.args[0], str)):
                chemin = record.args[0]  # chemin pointé de la fonction d'entretien
            noter_incident(origine, exception, chemin=chemin)
        except Exception:
            pass


# --- Lecture du journal technique ------------------------------------------------------------


def lire_journal(jour: date) -> str | None:
    """Contenu du journal technique d'un jour : fichier du jour, sinon son entrée dans
    l'archive du mois ; None s'il n'existe pas."""
    nom = nom_fichier_du_jour(jour)
    chemin = dossier_journaux() / nom
    try:
        return chemin.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        pass
    except OSError:
        return None
    archive = dossier_archives() / f"{PREFIXE_TECHNIQUE}-{jour:%Y-%m}.zip"
    if not archive.is_file():
        return None
    try:
        with zipfile.ZipFile(archive) as zf:
            noms = [n for n in zf.namelist() if n == nom or
                    (n.startswith(nom[:-4] + "-") and n.endswith(".log"))]
            if not noms:
                return None
            return "".join(zf.read(n).decode("utf-8", errors="replace") for n in sorted(noms))
    except (OSError, zipfile.BadZipFile):
        return None


def est_ligne_d_erreur(ligne: str) -> bool:
    morceaux = ligne.split(" ", 3)
    return len(morceaux) >= 3 and morceaux[2] in NIVEAUX_ERREUR


def dernieres_lignes(jour: date, nombre: int = 200, *, erreurs_seulement: bool = False,
                     octets_max: int = 2_000_000) -> list[str]:
    """Les `nombre` dernières lignes du journal technique du jour, la plus récente en
    premier (lecture de la fin du fichier seulement)."""
    chemin = dossier_journaux() / nom_fichier_du_jour(jour)
    try:
        with open(chemin, "rb") as fichier:
            fichier.seek(0, os.SEEK_END)
            taille = fichier.tell()
            fichier.seek(max(0, taille - octets_max))
            brut = fichier.read()
    except OSError:
        return []
    lignes = brut.decode("utf-8", errors="replace").splitlines()
    if taille > octets_max and lignes:
        lignes = lignes[1:]  # première ligne probablement coupée
    if erreurs_seulement:
        lignes = [l for l in lignes if est_ligne_d_erreur(l)]
    return list(reversed(lignes[-nombre:]))


@dataclass(frozen=True)
class FichierJournal:
    nom: str
    categorie: str  # « Journal du jour », « Archive », « Rapport de problème »
    taille: int
    modifie: datetime

    @property
    def taille_lisible(self) -> str:
        return taille_lisible(self.taille)


def taille_lisible(octets: int) -> str:
    if octets < 1024:
        return f"{octets} octets"
    if octets < 1024 * 1024:
        return f"{octets / 1024:.0f} Ko".replace(".", ",")
    return f"{octets / (1024 * 1024):.1f} Mo".replace(".", ",")


def lister_fichiers() -> list[FichierJournal]:
    """Fichiers du jour, archives et rapports, du plus récent au plus ancien par catégorie."""
    resultat = []
    for dossier, categorie in ((dossier_journaux(), "Journal du jour"),
                               (dossier_archives(), "Archive"),
                               (dossier_rapports(), "Rapport de problème")):
        try:
            entrees = [f for f in dossier.iterdir() if f.is_file()
                       and not f.name.endswith(".tmp")]
        except OSError:
            continue
        lignes = []
        for fichier in entrees:
            try:
                infos = fichier.stat()
            except OSError:
                continue
            sorte = categorie
            if categorie == "Journal du jour" and not MOTIF_TECHNIQUE.match(fichier.name):
                sorte = "Autre journal"  # installation, mise à jour (deploiement/)
            lignes.append(FichierJournal(fichier.name, sorte, infos.st_size,
                                         datetime.fromtimestamp(infos.st_mtime)))
        resultat.extend(sorted(lignes, key=lambda f: f.nom, reverse=True))
    return resultat


# --- Écriture atomique d'archives ZIP --------------------------------------------------------


def _fsync(chemin: Path) -> None:
    try:
        with open(chemin, "rb+") as fichier:
            os.fsync(fichier.fileno())
    except OSError:
        pass


def _empreinte(donnees: bytes) -> str:
    return hashlib.sha256(donnees).hexdigest()


def _remplacer(temporaire: Path, cible: Path) -> None:
    """Relit l'archive temporaire, puis la met à la place de la cible."""
    with zipfile.ZipFile(temporaire) as zf:
        if zf.testzip() is not None:
            raise ArchiveIllisible("archive temporaire illisible")
    _fsync(temporaire)
    os.replace(temporaire, cible)


def _temporaire(cible: Path) -> Path:
    return cible.with_name(f"{cible.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def _copie_info(info: zipfile.ZipInfo) -> zipfile.ZipInfo:
    copie = zipfile.ZipInfo(info.filename, date_time=info.date_time)
    copie.compress_type = info.compress_type
    copie.external_attr = info.external_attr
    copie.file_size = info.file_size  # sert au choix du format ZIP64 à l'écriture
    return copie


def _copier_entrees(source: Path, destination: zipfile.ZipFile) -> set[str]:
    """Recopie toutes les entrées d'une archive existante ; ArchiveIllisible sinon."""
    try:
        with zipfile.ZipFile(source) as ancien:
            if ancien.testzip() is not None:
                raise ArchiveIllisible(source.name)
            for info in ancien.infolist():
                with ancien.open(info) as entree, \
                        destination.open(_copie_info(info), "w") as sortie:
                    while bloc := entree.read(1024 * 1024):
                        sortie.write(bloc)
            return set(ancien.namelist())
    except zipfile.BadZipFile as erreur:
        raise ArchiveIllisible(source.name) from erreur


def _mois(mois) -> tuple[int, int]:
    if isinstance(mois, (date, datetime)):
        return mois.year, mois.month
    if isinstance(mois, str):
        trouve = re.fullmatch(r"(\d{4})-(\d{2})", mois.strip())
        if trouve and 1 <= int(trouve.group(2)) <= 12:
            return int(trouve.group(1)), int(trouve.group(2))
    raise ValueError("Le mois s'écrit AAAA-MM (ou se donne par une date).")


def archiver_lignes(nom: str, lignes: Iterable, *, mois) -> int:
    """Ajoute une ligne JSON par élément dans ``archives/<nom>-AAAA-MM.jsonl.zip``.

    Voir l'en-tête du module. Rend le nombre de lignes écrites (0 : rien n'est touché)."""
    if not isinstance(nom, str) or not MOTIF_NOM_ARCHIVE.match(nom):
        raise ValueError("Nom d'archive : minuscules, chiffres, « _ » ou « - » seulement.")
    annee, numero_mois = _mois(mois)
    # Sérialisation complète avant de toucher au disque : un élément refusé n'écrit rien.
    textes = [json.dumps(element, ensure_ascii=False, cls=DjangoJSONEncoder,
                         separators=(",", ":")) for element in lignes]
    if not textes:
        return 0
    base = f"{nom}-{annee:04d}-{numero_mois:02d}"
    cible = dossier_archives() / f"{base}.jsonl.zip"
    entree = f"{base}.jsonl"
    ajout = ("\n".join(textes) + "\n").encode("utf-8")
    with _verrou_archives:
        cible.parent.mkdir(parents=True, exist_ok=True)
        temporaire = _temporaire(cible)
        try:
            with zipfile.ZipFile(temporaire, "w", zipfile.ZIP_DEFLATED,
                                 compresslevel=9) as nouveau:
                info = zipfile.ZipInfo(entree, date_time=time.localtime()[:6])
                info.compress_type = zipfile.ZIP_DEFLATED
                dernier = b"\n"
                with nouveau.open(info, "w", force_zip64=True) as sortie:
                    if cible.exists():
                        try:
                            with zipfile.ZipFile(cible) as ancien:
                                if ancien.testzip() is not None:
                                    raise ArchiveIllisible(cible.name)
                                autres = [i for i in ancien.infolist() if i.filename != entree]
                                if entree in ancien.namelist():
                                    with ancien.open(entree) as source:
                                        while bloc := source.read(1024 * 1024):
                                            sortie.write(bloc)
                                            dernier = bloc[-1:]
                        except zipfile.BadZipFile as erreur:
                            raise ArchiveIllisible(cible.name) from erreur
                    else:
                        autres = []
                    if dernier != b"\n":
                        sortie.write(b"\n")
                    sortie.write(ajout)
                if autres:  # entrées étrangères éventuelles : gardées telles quelles
                    with zipfile.ZipFile(cible) as ancien:
                        for autre in autres:
                            nouveau.writestr(_copie_info(autre), ancien.read(autre))
            _remplacer(temporaire, cible)
        finally:
            if temporaire.exists():
                try:
                    temporaire.unlink()
                except OSError:
                    pass
    logger.info("archive nom=%s mois=%04d-%02d lignes=%d", nom, annee, numero_mois,
                len(textes))
    return len(textes)


# --- Consolidation mensuelle (entretien) ----------------------------------------------------


def _consolider_mois(archive: Path, fichiers: list[Path]) -> int:
    """Ajoute les fichiers du jour à l'archive du mois, la relit, puis retire chaque
    fichier dont le contenu est retrouvé à l'identique. Rend le nombre de fichiers retirés."""
    a_retirer: list[tuple[Path, str, str]] = []  # (fichier, nom dans l'archive, empreinte)
    with _verrou_archives:
        archive.parent.mkdir(parents=True, exist_ok=True)
        temporaire = _temporaire(archive)
        a_ecrire = False
        try:
            with zipfile.ZipFile(temporaire, "w", zipfile.ZIP_DEFLATED,
                                 compresslevel=9) as nouveau:
                noms = _copier_entrees(archive, nouveau) if archive.exists() else set()
                existants: dict[str, str] = {}
                if noms:
                    with zipfile.ZipFile(archive) as ancien:
                        for nom in noms:
                            if nom.endswith(".log"):
                                existants[nom] = _empreinte(ancien.read(nom))
                for fichier in sorted(fichiers):
                    donnees = fichier.read_bytes()
                    empreinte = _empreinte(donnees)
                    nom = fichier.name
                    if existants.get(nom) == empreinte:  # passage précédent interrompu
                        a_retirer.append((fichier, nom, empreinte))
                        continue
                    suffixe = 2
                    while nom in noms:  # même nom, contenu différent : on garde les deux
                        nom = f"{fichier.stem}-{suffixe}{fichier.suffix}"
                        suffixe += 1
                    info = zipfile.ZipInfo(nom, date_time=time.localtime(
                        fichier.stat().st_mtime)[:6])
                    info.compress_type = zipfile.ZIP_DEFLATED
                    nouveau.writestr(info, donnees, compress_type=zipfile.ZIP_DEFLATED,
                                     compresslevel=9)
                    noms.add(nom)
                    a_retirer.append((fichier, nom, empreinte))
                    a_ecrire = True
            if a_ecrire:
                _remplacer(temporaire, archive)
        finally:
            if temporaire.exists():
                try:
                    temporaire.unlink()
                except OSError:
                    pass
        retires = 0
        with zipfile.ZipFile(archive) as relue:
            if relue.testzip() is not None:
                raise ArchiveIllisible(archive.name)
            presents = set(relue.namelist())
            for fichier, nom, empreinte in a_retirer:
                if nom in presents and _empreinte(relue.read(nom)) == empreinte:
                    try:
                        fichier.unlink()
                        retires += 1
                    except OSError:
                        pass  # fichier occupé : il sera retiré au prochain passage
    return retires


def consolider_journaux(*, aujourd_hui: date | None = None, jours: int | None = None) -> int:
    """Regroupe les journaux techniques du jour de plus de `jours` jours
    (``settings.JOURNAUX_CONSOLIDATION_JOURS``) dans ``archives/technique-AAAA-MM.zip``.

    Idempotent ; rien n'est perdu : une archive existante est complétée (réécrite à côté
    puis remplacée), une archive illisible n'est pas touchée et ses fichiers restent.
    Rend le nombre de fichiers du jour consolidés."""
    from . import horloge

    jours = jours_consolidation() if jours is None else max(int(jours), 1)
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    limite = aujourd_hui - timedelta(days=jours)
    dossier = dossier_journaux()
    if not dossier.is_dir():
        return 0
    par_mois: dict[tuple[int, int], list[Path]] = defaultdict(list)
    for fichier in dossier.iterdir():
        trouve = MOTIF_TECHNIQUE.match(fichier.name)
        if not trouve or not fichier.is_file():
            continue
        try:
            jour = date(int(trouve.group(1)), int(trouve.group(2)), int(trouve.group(3)))
        except ValueError:
            continue
        if jour < limite:
            par_mois[(jour.year, jour.month)].append(fichier)
    total = 0
    for (annee, mois), fichiers in sorted(par_mois.items()):
        archive = dossier_archives() / f"{PREFIXE_TECHNIQUE}-{annee:04d}-{mois:02d}.zip"
        try:
            total += _consolider_mois(archive, fichiers)
        except (OSError, zipfile.BadZipFile) as erreur:
            logger.error("consolidation mois=%04d-%02d en échec (%s) : fichiers gardés",
                         annee, mois, type(erreur).__name__)
    if total:
        logger.info("consolidation fichiers=%d", total)
    return total


# Pas de base : ne bloque jamais les écritures de l'interface.
consolider_journaux.entretien_sans_transaction = True


# --- Rapport de problème -------------------------------------------------------------------

_LETTRES = re.compile(r"[^\W\d_]+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TELEPHONE = re.compile(r"(?<!\d)(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}(?!\d)")
_NIR = re.compile(r"(?<!\d)[12]\s?\d{2}\s?\d{2}\s?\d{2}\s?\d{3}\s?\d{3}\s?\d{2}(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,4})?\b")


def _normaliser(mot: str) -> str:
    decompose = unicodedata.normalize("NFKD", mot)
    return "".join(c for c in decompose if not unicodedata.combining(c)).casefold()


class Masqueur:
    """Dernier filet du rapport : masque les noms et prénoms connus du logiciel (patients,
    contacts, comptes, cabinet, compte Windows), les adresses e-mail, téléphones, numéros
    de sécurité sociale et IBAN, et le dossier personnel du poste. La règle reste de ne
    jamais écrire ces données dans un journal : ce filet ne fait que la doubler."""

    # Petits mots courants qui figurent parfois dans le nom d'un contact (« Secrétariat des
    # Lilas ») : les masquer rendrait le rapport illisible sans rien protéger.
    MOTS_COURANTS = frozenset(_normaliser(m) for m in (
        "les", "des", "une", "aux", "pour", "dans", "sur", "avec", "par", "chez", "sans",
        "son", "ses", "leur", "the", "and", "mme", "docteur", "madame", "monsieur",
        "secretariat", "ehpad", "residence", "clinique", "hopital", "centre", "maison",
        "accueil", "cabinet", "saint", "sainte"))

    def __init__(self, mots: Iterable[str] = (), chemins: Iterable[str] = (),
                 expressions: Iterable[str] = ()):
        """`mots` : noms et prénoms, masqués morceau par morceau (3 lettres au moins, sans
        tenir compte des accents ni des majuscules) ; `expressions` : masquées entières
        (identifiants de connexion) ; `chemins` : dossiers du poste."""
        self.mots: set[str] = set()
        for mot in mots:
            for morceau in _LETTRES.findall(mot or ""):
                normal = _normaliser(morceau)
                if len(normal) >= 3 and normal not in self.MOTS_COURANTS:
                    self.mots.add(normal)
        self.chemins = sorted({c for c in chemins if c and len(c) >= 4}, key=len, reverse=True)
        entieres = sorted({e for e in expressions if e and len(e) >= 3
                           and _normaliser(e) not in self.MOTS_COURANTS}, key=len, reverse=True)
        self.expressions = (re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, entieres))
                                       + r")(?![\w-])", re.IGNORECASE) if entieres else None)

    @classmethod
    def depuis_la_base(cls) -> "Masqueur":
        mots: list[str] = []
        expressions: list[str] = []
        try:
            from django.apps import apps
            from django.contrib.auth import get_user_model

            for etiquette, champs in (("referentiels.Patient", ("nom", "prenom", "nom_naissance",
                                                                "nom_usage")),
                                      ("referentiels.Contact", ("nom", "prenom")),
                                      ("socle.ParametresCabinet", ("nom", "prenom"))):
                try:
                    modele = apps.get_model(etiquette)
                except LookupError:
                    continue
                presents = [c for c in champs if any(f.name == c for f in modele._meta.fields)]
                for valeurs in modele.objects.values_list(*presents):
                    mots.extend(v for v in valeurs if isinstance(v, str))
            for identifiant, prenom, nom in get_user_model().objects.values_list(
                    "username", "first_name", "last_name"):
                expressions.append(identifiant or "")
                mots.extend(v for v in (prenom, nom) if isinstance(v, str))
        except Exception as erreur:
            logger.warning("rapport masquage incomplet (%s)", type(erreur).__name__)
        for variable in ("USERNAME", "USER", "LOGNAME"):
            if os.environ.get(variable):
                expressions.append(os.environ[variable])
        chemins = []
        try:
            maison = str(Path.home())
            chemins += [maison, maison.replace("\\", "/"), maison.replace("\\", "\\\\")]
        except Exception:
            pass
        return cls(mots, chemins, expressions)

    def __call__(self, texte: str) -> str:
        for chemin in self.chemins:
            texte = re.sub(re.escape(chemin), "%USERPROFILE%", texte, flags=re.IGNORECASE)
        texte = _EMAIL.sub("[e-mail masqué]", texte)
        if self.expressions is not None:
            texte = self.expressions.sub("[masqué]", texte)
        texte = _IBAN.sub("[IBAN masqué]", texte)
        texte = _NIR.sub("[numéro masqué]", texte)
        texte = _TELEPHONE.sub("[téléphone masqué]", texte)
        if self.mots:
            texte = _LETTRES.sub(
                lambda m: "[masqué]" if _normaliser(m.group()) in self.mots else m.group(),
                texte)
        return texte


def _json(donnees) -> str:
    return json.dumps(donnees, ensure_ascii=False, indent=2, cls=DjangoJSONEncoder)


_CODE = re.compile(r"^[\w.:/-]{0,60}$")


def _valeur_de_code(valeur):
    """Garde un nombre, un booléen ou un code court sans espace ; écarte le reste."""
    if valeur is None or isinstance(valeur, (bool, int, float)):
        return valeur
    if isinstance(valeur, str) and _CODE.match(valeur):
        return valeur
    if isinstance(valeur, (list, tuple)):
        return [_valeur_de_code(v) for v in valeur[:20]]
    return "[écarté]"


def _incidents_recents(depuis: datetime) -> list[dict]:
    from .models import Incident

    return [{
        "id": i.pk, "date": i.horodatage, "origine": i.origine, "chemin": i.chemin,
        "methode": i.methode, "vue": i.vue, "type": i.type_exception,
        "pile": i.pile.splitlines(), "version": i.version, "vu": i.vu,
    } for i in Incident.objects.filter(horodatage__gte=depuis).order_by("-horodatage", "-id")]


def _audit_recent(nombre: int) -> list[dict]:
    from .models import Journal

    return [{
        "id": e.pk, "date": e.horodatage, "action": e.action, "objet_type": e.objet_type,
        "objet_id": e.objet_id, "utilisateur_id": e.utilisateur_id,
        "detail": {str(k)[:40]: _valeur_de_code(v) for k, v in (e.detail or {}).items()},
    } for e in Journal.objects.order_by("-horodatage", "-id")[:nombre]]


def etat_connecteurs() -> dict:
    """Simulé ou réel, canal par canal ; jamais d'adresse ni de secret."""
    etat: dict = {}
    try:
        from connecteurs import registre
        from connecteurs.base import CANAL_SMS, CANAUX_COURRIER, CANAUX_MESSAGERIE

        etat["garde_fou_simulation"] = registre.mode_simulation()
        for canal in (*CANAUX_MESSAGERIE, *CANAUX_COURRIER, CANAL_SMS):
            try:
                etat[canal] = "simulé" if registre.simulation_active(canal) else "réel"
            except Exception as erreur:
                etat[canal] = f"inconnu ({type(erreur).__name__})"
    except Exception as erreur:
        etat["connecteurs"] = f"inconnu ({type(erreur).__name__})"
    try:
        from django.apps import apps

        modele = apps.get_model("assistant", "ParametresIA")
        reglage = modele.objects.order_by("pk").values_list("active", flat=True).first()
        etat["assistant"] = ("simulé" if getattr(settings, "ASSISTANT_SIMULE", False)
                             else "allumé" if reglage else "éteint")
    except Exception as erreur:
        etat["assistant"] = f"inconnu ({type(erreur).__name__})"
    return etat


def infos_systeme() -> dict:
    import django

    return {
        "version_logiciel": version_logiciel(),
        "python": platform.python_version(),
        "django": django.get_version(),
        "systeme": platform.platform(terse=False),
        "windows": platform.version() if sys.platform == "win32" else "",
        "processeur_64_bits": sys.maxsize > 2 ** 32,
    }


def _texte_entretien() -> str:
    from . import entretien

    rapport = entretien.dernier_rapport()
    if rapport is None:
        return "Aucun passage d'entretien depuis le démarrage du logiciel.\n"
    return "\n".join(rapport.lignes()) + "\n"


LISEZMOI = """Rapport de problème du logiciel de gestion orthophonique
Créé le {date} ; version du logiciel : {version}.

Contenu (rien de personnel : ni nom, ni contenu de document, ni secret) :
- description.txt : ce que l'utilisateur a décrit ;
- incidents.json : erreurs inattendues des {jours_incidents} derniers jours (type d'erreur
  et pile réduite aux fichiers, lignes et fonctions ; jamais le message de l'erreur) ;
- journaux/ : journaux techniques des {jours_journaux} derniers jours ;
- audit.json : les {nombre_audit} dernières actions enregistrées (codes et identifiants) ;
- systeme.json : versions du logiciel, de Python, de Django et de Windows ;
- connecteurs.json : simulé ou réel, service par service ;
- entretien.txt : dernier passage de l'entretien automatique.

Par précaution, les noms connus du logiciel, adresses e-mail, téléphones et numéros
ressemblant à un numéro de sécurité sociale ou à un IBAN sont remplacés par « [masqué] ».
"""


def creer_rapport(description: str, *, utilisateur=None) -> Path:
    """Fabrique le rapport de problème (ZIP), le range dans ``journaux/rapports/`` et rend
    son chemin. Rien de personnel : voir ``LISEZMOI``."""
    from django.utils import timezone

    from . import horloge
    from .journal import tracer

    instant = horloge.maintenant()
    local = timezone.localtime(instant)
    jours_incidents = _reglage("JOURNAUX_RAPPORT_INCIDENTS_JOURS", 30)
    jours_journaux = _reglage("JOURNAUX_RAPPORT_JOURNAUX_JOURS", 7)
    nombre_audit = _reglage("JOURNAUX_RAPPORT_AUDIT_ENTREES", 500)
    masquer = Masqueur.depuis_la_base()

    incidents = _incidents_recents(instant - timedelta(days=jours_incidents))
    contenus: dict[str, str] = {
        "LISEZMOI.txt": LISEZMOI.format(date=f"{local:%d/%m/%Y à %H:%M}",
                                        version=version_logiciel(),
                                        jours_incidents=jours_incidents,
                                        jours_journaux=jours_journaux,
                                        nombre_audit=nombre_audit),
        "description.txt": ((description or "").strip()[:5000]
                            or "(aucune description)") + "\n",
        "incidents.json": _json(incidents),
        "audit.json": _json(_audit_recent(nombre_audit)),
        "systeme.json": _json(infos_systeme()),
        "connecteurs.json": _json(etat_connecteurs()),
        "entretien.txt": _texte_entretien(),
    }
    jour = timezone.localdate(instant)
    for decalage in range(jours_journaux):
        un_jour = jour - timedelta(days=decalage)
        texte = lire_journal(un_jour)
        if texte is not None:
            contenus[f"journaux/{nom_fichier_du_jour(un_jour)}"] = texte

    dossier = dossier_rapports()
    dossier.mkdir(parents=True, exist_ok=True)
    base = f"rapport-probleme-{local:%Y%m%d-%H%M%S}"
    cible, rang = dossier / f"{base}.zip", 2
    while cible.exists():
        cible, rang = dossier / f"{base}-{rang}.zip", rang + 1
    temporaire = _temporaire(cible)
    try:
        with zipfile.ZipFile(temporaire, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for nom, texte in contenus.items():
                zf.writestr(nom, masquer(texte).encode("utf-8"))
        _remplacer(temporaire, cible)
    finally:
        if temporaire.exists():
            try:
                temporaire.unlink()
            except OSError:
                pass
    tracer("rapport_probleme", utilisateur=utilisateur, fichier=cible.name,
           incidents=len(incidents))
    return cible
