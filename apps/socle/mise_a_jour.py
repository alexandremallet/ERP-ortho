"""Mise à jour automatique depuis GitHub (décision D140).

Chaîne complète :

1. un changement arrive sur la branche `main` du dépôt ; GitHub lance tous les tests sous
   Windows (`.github/workflows/publier.yml`) et ne publie une « release » que s'ils passent ;
2. ce module lit la dernière release (à l'ouverture du logiciel, puis à chaque passage
   d'entretien), télécharge le paquet, contrôle son empreinte SHA-256 et le range dans
   `<données>/mises-a-jour/paquets/<version>/` ;
3. l'installation (à l'ouverture, ou par le bouton « Installer maintenant ») lance le script
   `mettre-a-jour.ps1` du NOUVEAU paquet : copie de la base, remplacement du code,
   migrations, retour à l'ancienne version en cas d'échec, puis réouverture.

Garde-fous :
- rien ne se passe sur un poste de développement (pas de fichier `installation.json`) ;
- une version dont l'installation a échoué n'est jamais retentée d'office (pas de boucle) ;
- jamais de retour vers une version plus ancienne ;
- le jeton de lecture (dépôt privé) vit dans le coffre de Windows et n'est envoyé qu'à
  api.github.com ;
- aucune donnée du logiciel n'est envoyée : seulement des lectures.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from django.conf import settings

from . import demarrage, horloge

logger = logging.getLogger("ortho.miseajour")

HOTE_API = "api.github.com"
NOM_JETON = "jeton_mise_a_jour"
NOM_PAQUET = re.compile(r"^OrthoGestion-[0-9A-Za-z._-]+\.zip$")
VERSION_VALIDE = re.compile(r"^\d{8}-[0-9a-f]{7}$")
TAILLE_MAX_PAQUET = 200 * 1024 * 1024
TAILLE_MAX_EXTRAIT = 500 * 1024 * 1024
NOUVEAUTES_MAX = 4000

_verrou = threading.Lock()


class ErreurMiseAJour(Exception):
    """Échec prévu ; `code` est court et sans donnée (journal), `str()` se lit à l'écran."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Publication:
    version: str
    url: str
    empreinte: str  # sha256 en hexadécimal
    taille: int
    nouveautes: str = ""


@dataclass
class Etat:
    prete: str = ""             # version téléchargée et contrôlée
    nouveautes: str = ""
    verifie_le: str = ""        # dernière vérification réussie (ISO)
    erreur: str = ""            # phrase affichable, vide si tout va bien
    tentees: list[str] = field(default_factory=list)  # installations lancées


# --- Installation en place ----------------------------------------------------------------


def dossier_installation() -> Path:
    """Le code installé est dans `<installation>/application`."""
    return Path(settings.BASE_DIR).parent


def lire_installation() -> dict | None:
    """Contenu d'`installation.json` ; None sur un poste de développement."""
    try:
        contenu = json.loads((dossier_installation() / "installation.json")
                             .read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(contenu, dict) or Path(settings.BASE_DIR).name.lower() != "application":
        return None
    return contenu


def version_installee() -> str:
    return str((lire_installation() or {}).get("version") or "")


def active() -> bool:
    return bool(getattr(settings, "MISE_A_JOUR_ACTIVE", False)) and lire_installation() is not None


# --- État gardé dans le dossier des données -----------------------------------------------


def dossier() -> Path:
    return Path(settings.DATA_DIR) / "mises-a-jour"


def dossier_paquet(version: str) -> Path:
    if not VERSION_VALIDE.match(version):
        raise ErreurMiseAJour("version_invalide", "Le numéro de la nouvelle version est illisible.")
    return dossier() / "paquets" / version


def lire_etat() -> Etat:
    try:
        brut = json.loads((dossier() / "etat.json").read_text(encoding="utf-8"))
        return Etat(prete=str(brut.get("prete", "")), nouveautes=str(brut.get("nouveautes", "")),
                    verifie_le=str(brut.get("verifie_le", "")), erreur=str(brut.get("erreur", "")),
                    tentees=[str(v) for v in brut.get("tentees", [])])
    except (OSError, ValueError, AttributeError, TypeError):
        return Etat()


def ecrire_etat(etat: Etat) -> None:
    racine = dossier()
    racine.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=racine, prefix=".etat.", suffix=".partiel")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sortie:
            json.dump(asdict(etat), sortie, ensure_ascii=False)
        os.replace(temporaire, racine / "etat.json")
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def plus_recente(candidate: str, installee: str) -> bool:
    """Une version commence par sa date : on n'installe jamais une date antérieure."""
    if not VERSION_VALIDE.match(candidate) or candidate == installee:
        return False
    if not re.match(r"^\d{8}-", installee):
        return True
    return candidate[:8] >= installee[:8]


def paquet_pret(etat: Etat | None = None) -> str:
    """Version prête à installer, ou « » (déjà installée, ancienne ou paquet absent)."""
    etat = lire_etat() if etat is None else etat
    if not etat.prete or not plus_recente(etat.prete, version_installee()):
        return ""
    script = dossier_paquet(etat.prete) / "application" / "deploiement" / "mettre-a-jour.ps1"
    return etat.prete if script.is_file() else ""


def situation() -> dict:
    """Ce qu'affichent le bandeau et l'écran « Mise à jour »."""
    if not active():
        return {"active": False}
    etat = lire_etat()
    prete = paquet_pret(etat)
    return {"active": True, "installee": version_installee(), "prete": prete,
            "echec": bool(prete and prete in etat.tentees),
            "nouveautes": etat.nouveautes if prete else "",
            "verifie_le": etat.verifie_le, "erreur": etat.erreur}


# --- Lecture de GitHub --------------------------------------------------------------------


def coffre():
    """Point d'injection des tests : jamais le vrai coffre dans un test."""
    from apps.sauvegarde.coffre import coffre_par_defaut

    return coffre_par_defaut()


def _jeton() -> str:
    try:
        return coffre().lire(NOM_JETON) or ""
    except Exception as erreur:  # noqa: BLE001 - coffre absent : lecture publique
        logger.warning("mise a jour coffre indisponible (%s)", type(erreur).__name__)
        return ""


class _SansJetonAilleurs(urllib.request.HTTPRedirectHandler):
    """GitHub redirige le téléchargement vers un autre hôte : le jeton n'y va jamais, et une
    redirection hors HTTPS est refusée."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ErreurMiseAJour("redirection", "GitHub a renvoyé une adresse non sécurisée.")
        suivante = super().redirect_request(req, fp, code, msg, headers, newurl)
        if suivante is not None and urlsplit(newurl).hostname != HOTE_API:
            suivante.remove_header("Authorization")
        return suivante


def _ouvrir(url: str, accepte: str, jeton: str, delai_s: float):
    morceaux = urlsplit(url)
    if morceaux.scheme != "https" or morceaux.hostname != HOTE_API:
        raise ErreurMiseAJour("adresse", "L'adresse de la mise à jour n'est pas celle de GitHub.")
    requete = urllib.request.Request(url, headers={
        "Accept": accepte, "User-Agent": "gestion-orthophonique",
        "X-GitHub-Api-Version": "2022-11-28"})
    if jeton:
        requete.add_header("Authorization", f"Bearer {jeton}")
    try:
        return urllib.request.build_opener(_SansJetonAilleurs()).open(requete, timeout=delai_s)
    except urllib.error.HTTPError as erreur:
        if erreur.code == 401:
            raise ErreurMiseAJour("jeton", "La clé d'accès aux mises à jour est refusée ou "
                                           "expirée.") from None
        if erreur.code in (403, 429):
            raise ErreurMiseAJour("refus", "GitHub refuse la demande pour l'instant. Nouvel "
                                           "essai automatique plus tard.") from None
        if erreur.code == 404:
            raise ErreurMiseAJour(
                "introuvable", "Aucune version publiée n'est visible. Si le dépôt est privé, "
                               "renseignez la clé d'accès.") from None
        raise ErreurMiseAJour(f"http_{erreur.code}", "GitHub ne répond pas correctement.") from None
    except (urllib.error.URLError, OSError):
        raise ErreurMiseAJour("hors_ligne", "Pas de connexion à GitHub. Nouvel essai "
                                            "automatique plus tard.") from None


def lire_publication(donnees: dict) -> Publication:
    """Traduit la réponse de GitHub ; refuse tout ce qui n'est pas exactement attendu."""
    version = str(donnees.get("tag_name", "")).removeprefix("v")
    if not VERSION_VALIDE.match(version):
        raise ErreurMiseAJour("version_invalide", "Le numéro de la nouvelle version est illisible.")
    paquets = [a for a in donnees.get("assets") or []
               if NOM_PAQUET.match(str(a.get("name", ""))) and a.get("state") == "uploaded"]
    if len(paquets) != 1:
        raise ErreurMiseAJour("paquet_absent", "La nouvelle version n'a pas de paquet à installer.")
    paquet = paquets[0]
    trouve = re.match(r"^sha256:([0-9a-f]{64})$", str(paquet.get("digest") or ""))
    if not trouve:
        raise ErreurMiseAJour("empreinte_absente", "La nouvelle version ne peut pas être contrôlée.")
    taille = int(paquet.get("size") or 0)
    if not 0 < taille <= TAILLE_MAX_PAQUET:
        raise ErreurMiseAJour("taille", "La taille de la nouvelle version est anormale.")
    return Publication(version=version, url=str(paquet.get("url", "")), empreinte=trouve.group(1),
                       taille=taille, nouveautes=str(donnees.get("body") or "")[:NOUVEAUTES_MAX])


def derniere_publication(jeton: str, delai_s: float) -> Publication:
    url = f"https://{HOTE_API}/repos/{settings.MISE_A_JOUR_DEPOT}/releases/latest"
    try:
        with _ouvrir(url, "application/vnd.github+json", jeton, delai_s) as reponse:
            donnees = json.loads(reponse.read(2 * 1024 * 1024).decode("utf-8"))
    except OSError:
        raise ErreurMiseAJour("hors_ligne", "La connexion à GitHub a été coupée.") from None
    except ValueError:
        raise ErreurMiseAJour("reponse", "La réponse de GitHub est illisible.") from None
    if not isinstance(donnees, dict):
        raise ErreurMiseAJour("reponse", "La réponse de GitHub est illisible.")
    return lire_publication(donnees)


# --- Téléchargement et contrôle -----------------------------------------------------------


def _telecharger(publication: Publication, cible: Path, jeton: str, delai_s: float) -> None:
    empreinte, recus = hashlib.sha256(), 0
    try:
        with (_ouvrir(publication.url, "application/octet-stream", jeton, delai_s) as reponse,
              open(cible, "wb") as sortie):
            while bloc := reponse.read(1024 * 256):
                recus += len(bloc)
                if recus > publication.taille:
                    break
                empreinte.update(bloc)
                sortie.write(bloc)
    except OSError:
        raise ErreurMiseAJour("hors_ligne", "Le téléchargement a été interrompu. Nouvel essai "
                                            "automatique plus tard.") from None
    if recus != publication.taille or empreinte.hexdigest() != publication.empreinte:
        raise ErreurMiseAJour("empreinte", "Le fichier téléchargé est incomplet ou modifié : il "
                                           "n'a pas été gardé.")


def extraire(archive: Path, cible: Path) -> None:
    """Extrait le paquet ; refuse les chemins qui sortiraient du dossier et les liens."""
    try:
        with zipfile.ZipFile(archive) as paquet:
            entrees = paquet.infolist()
            if sum(e.file_size for e in entrees) > TAILLE_MAX_EXTRAIT:
                raise ErreurMiseAJour("taille", "La taille de la nouvelle version est anormale.")
            for entree in entrees:
                nom = entree.filename
                chemin = PurePosixPath(nom)
                if (chemin.is_absolute() or ".." in chemin.parts or "\\" in nom or ":" in nom
                        or (entree.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ErreurMiseAJour("archive", "Le paquet de mise à jour est anormal : il "
                                                     "n'a pas été gardé.")
            paquet.extractall(cible)
    except (zipfile.BadZipFile, OSError):
        raise ErreurMiseAJour("archive", "Le paquet de mise à jour est illisible.") from None


def _version_du_paquet(paquet: Path) -> str:
    try:
        texte = (paquet / "VERSION.txt").read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    trouve = re.search(r"^\s*Version\s*:\s*(\S+)\s*$", texte, re.MULTILINE)
    return trouve.group(1) if trouve else ""


def _preparer(publication: Publication, jeton: str, delai_s: float) -> None:
    cible = dossier_paquet(publication.version)
    cible.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cible.parent, prefix=".recu-",
                                     ignore_cleanup_errors=True) as chantier:
        archive, contenu = Path(chantier) / "paquet.zip", Path(chantier) / "contenu"
        _telecharger(publication, archive, jeton, delai_s)
        extraire(archive, contenu)
        if (_version_du_paquet(contenu) != publication.version
                or not (contenu / "application" / "manage.py").is_file()
                or not (contenu / "application/deploiement/mettre-a-jour.ps1").is_file()):
            raise ErreurMiseAJour("archive", "Le paquet de mise à jour est incomplet.")
        if cible.exists():
            shutil.rmtree(cible)
        os.replace(contenu, cible)


def _nettoyer(garder: str) -> None:
    """Retire les anciens paquets téléchargés (jamais une donnée : ce dossier ne contient que
    des copies du logiciel)."""
    racine = dossier() / "paquets"
    if racine.is_dir():
        for ancien in racine.iterdir():
            if ancien.is_dir() and ancien.name != garder and VERSION_VALIDE.match(ancien.name):
                shutil.rmtree(ancien, ignore_errors=True)


def verifier(*, delai_s: float = 20.0) -> str:
    """Cherche une nouvelle version et la télécharge. Rend la version prête, ou « ».
    Ne lève jamais : l'erreur se lit dans l'état."""
    if not active():
        return ""
    with _verrou:
        etat = lire_etat()
        try:
            jeton = _jeton()
            publication = derniere_publication(jeton, delai_s)
            etat.verifie_le = horloge.maintenant().isoformat()
            etat.erreur = ""
            if not plus_recente(publication.version, version_installee()):
                etat.prete = etat.nouveautes = ""
                _nettoyer("")
            else:
                if publication.version != paquet_pret(etat):
                    _preparer(publication, jeton, max(delai_s, 20.0))
                    logger.info("mise a jour prete version=%s", publication.version)
                etat.prete, etat.nouveautes = publication.version, publication.nouveautes
                _nettoyer(publication.version)
        except ErreurMiseAJour as erreur:
            etat.erreur = str(erreur)
            logger.warning("mise a jour non verifiee (%s)", erreur.code)
        except OSError as erreur:
            etat.erreur = "La mise à jour n'a pas pu être enregistrée sur cet ordinateur."
            logger.warning("mise a jour non enregistree (%s)", type(erreur).__name__)
        try:
            ecrire_etat(etat)
        except OSError as erreur:
            logger.warning("mise a jour etat non ecrit (%s)", type(erreur).__name__)
        return paquet_pret(etat)


def verifier_periodiquement() -> int:
    """Fonction d'entretien : 1 si une version est prête, 0 sinon."""
    return 1 if verifier() else 0


verifier_periodiquement.entretien_sans_transaction = True


# --- Installation -------------------------------------------------------------------------


def commande_installation(version: str) -> list[str]:
    paquet = dossier_paquet(version)
    installation = lire_installation() or {}
    commande = [str(demarrage.chemin_powershell()), "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(paquet / "application" / "deploiement" / "mettre-a-jour.ps1"),
                "-Paquet", str(paquet), "-Destination", str(dossier_installation()),
                "-DossierDonnees", str(settings.DATA_DIR),
                "-Automatique", "-SansQuestion"]
    if installation.get("port"):
        commande += ["-Port", str(int(installation["port"]))]
    return commande


def _demarrer_script(commande: list[str]) -> None:
    """Fenêtre à part, détachée : elle survit à l'arrêt du logiciel."""
    console = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    hors_du_groupe = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    for supplement in ((hors_du_groupe, 0) if hors_du_groupe else (0,)):
        try:
            subprocess.Popen(commande, cwd=str(settings.DATA_DIR),  # noqa: S603 - liste fixe
                             creationflags=console | supplement, close_fds=True)
            return
        except OSError:
            if supplement == 0:
                raise


def lancer_installation(*, reessayer: bool = False) -> bool:
    """Lance la mise à jour prête ; rend False s'il n'y a rien à faire. L'appelant doit
    ensuite arrêter le serveur : le script attend sa fermeture."""
    if not active():
        return False
    with _verrou:
        etat = lire_etat()
        version = paquet_pret(etat)
        if not version or (version in etat.tentees and not reessayer):
            return False
        # Notée AVANT le lancement : si l'installation échoue, l'ancienne version relancée ne
        # recommence pas toute seule.
        if version not in etat.tentees:
            etat.tentees = [*etat.tentees, version][-20:]
        ecrire_etat(etat)
        _demarrer_script(commande_installation(version))
    logger.info("mise a jour lancee version=%s", version)
    return True


def installer_a_l_ouverture() -> bool:
    """Au démarrage du logiciel : vérification rapide, puis installation si une version est
    prête. Aucun échec n'empêche le logiciel de s'ouvrir."""
    try:
        if not active():
            return False
        verifier(delai_s=4.0)
        return lancer_installation()
    except Exception as erreur:  # noqa: BLE001 - le logiciel doit s'ouvrir quoi qu'il arrive
        logger.warning("mise a jour impossible (%s)", type(erreur).__name__)
        return False
