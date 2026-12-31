"""Reconnaître, arrêter et relancer le serveur et la fenêtre de l'application (D98, D99).

Module privé des commandes `lancer` et `relancer` (le « _ » du nom le tient hors de la
liste des commandes de manage.py).

Règles tenues ici, sans exception :

- un processus n'est arrêté que si sa ligne de commande réelle (lue par Windows) ET sa
  date de création correspondent à ce qui est attendu : jamais sur la seule foi d'un
  numéro de processus, qui peut avoir été réattribué entre-temps. La date de création est
  revérifiée sur le descripteur même qui sert à l'arrêt ;
- serveur : `lancer` écrit un fichier témoin `<données>/demarrage/serveur.json` (numéro,
  date de création du processus, port, jeton aléatoire) et l'efface en s'arrêtant ;
- arrêt propre d'abord : une demande d'arrêt `<données>/demarrage/arret-demande.txt`,
  portant le jeton du témoin, est lue par le serveur, qui s'arrête comme sur Ctrl+C
  (travaux de fond arrêtés, requêtes en cours terminées) ; arrêt forcé seulement après
  un délai. SQLite (journal WAL) supporte l'arrêt brutal ;
- Chrome : seuls les processus dont la ligne de commande contient le dossier de profil
  de l'application (`<données>/navigateur`) sont concernés ; jamais le Chrome personnel
  de l'utilisateur, qui n'a pas ce dossier.

Les lectures passent par PowerShell (chemin absolu, script constant, valeurs par
l'environnement) et par l'API Windows (ctypes, bibliothèque standard) : rien à
installer. Chaque fonction qui touche au système est injectable : les tests ne tuent
aucun processus qu'ils n'ont pas lancés eux-mêmes.
"""
from __future__ import annotations

import _thread
import ctypes
import json
import os
import re
import secrets
import shlex
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from apps.socle import demarrage

NOM_TEMOIN = "serveur.json"
NOM_DEMANDE_ARRET = "arret-demande.txt"
NOMS_NAVIGATEURS = ("chrome.exe", "msedge.exe")
SECONDE_FILETIME = 10_000_000  # la date de création Windows compte en centaines de ns
TOLERANCE_CREATION = 2 * SECONDE_FILETIME
# Code de sortie donné au serveur arrêté de force pour être relancé : le script de
# démarrage qui l'attendait se tait au lieu d'afficher « n'a pas pu démarrer ».
CODE_ARRETE_POUR_RELANCE = demarrage.CODE_ARRETE_POUR_RELANCE


class ProcessusIllisibles(RuntimeError):
    """La liste des processus n'a pas pu être lue : on ne touche alors à rien."""


@dataclass(frozen=True)
class InfoProcessus:
    pid: int
    nom: str
    ligne: str
    creation: int | None  # date de création, FILETIME UTC
    parent: int | None = None


@dataclass(frozen=True)
class Releve:
    processus: tuple[InfoProcessus, ...]
    ecoute: tuple[int, ...]  # numéros des processus à l'écoute du port demandé


@dataclass(frozen=True)
class Fenetre:
    hwnd: int
    pid: int
    titre: str
    agrandie: bool
    figee: bool


# --- API Windows (ctypes) --------------------------------------------------------------

_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_WAIT_TIMEOUT = 0x102
_SW_MAXIMIZE = 3
_WM_NULL = 0x0000
_WM_CLOSE = 0x0010
_SMTO_BLOCK = 0x0001
_SMTO_ABORTIFHUNG = 0x0002


class _Api:
    """Fonctions de kernel32, user32 et shell32, typées une fois pour toutes (les
    descripteurs ont la taille d'un pointeur : sans types, ctypes les tronquerait)."""

    def __init__(self):
        from ctypes import wintypes as wt

        class FILETIME(ctypes.Structure):
            _fields_ = [("bas", wt.DWORD), ("haut", wt.DWORD)]

        self.FILETIME = FILETIME
        self.wt = wt
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wt.HANDLE
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.GetCurrentProcess.restype = wt.HANDLE
        k.GetProcessTimes.restype = wt.BOOL
        k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(FILETIME)] * 4
        k.TerminateProcess.restype = wt.BOOL
        k.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
        k.WaitForSingleObject.restype = wt.DWORD
        k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.LocalFree.argtypes = [wt.HLOCAL]
        self.k = k
        u = ctypes.WinDLL("user32", use_last_error=True)
        self.ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u.EnumWindows.argtypes = [self.ENUM, wt.LPARAM]
        u.GetWindowThreadProcessId.restype = wt.DWORD
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        for nom in ("IsWindowVisible", "IsZoomed", "IsHungAppWindow"):
            getattr(u, nom).argtypes = [wt.HWND]
            getattr(u, nom).restype = wt.BOOL
        u.GetWindowTextLengthW.argtypes = [wt.HWND]
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.ShowWindowAsync.argtypes = [wt.HWND, ctypes.c_int]
        u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        u.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT,
                                          wt.UINT, ctypes.POINTER(ctypes.c_size_t)]
        u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        self.u = u
        s = ctypes.WinDLL("shell32", use_last_error=True)
        s.CommandLineToArgvW.restype = ctypes.POINTER(wt.LPWSTR)
        s.CommandLineToArgvW.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        self.s = s

    def creation(self, descripteur) -> int | None:
        temps = [self.FILETIME() for _ in range(4)]
        if not self.k.GetProcessTimes(descripteur, *(ctypes.byref(t) for t in temps)):
            return None
        return (temps[0].haut << 32) | temps[0].bas


_api_instance: _Api | None = None


def _api() -> _Api:
    global _api_instance
    if os.name != "nt":
        raise ProcessusIllisibles("Fonction propre à Windows.")
    if _api_instance is None:
        _api_instance = _Api()
    return _api_instance


def creation_processus_courant() -> int | None:
    """Date de création (FILETIME UTC) du processus courant ; None hors Windows."""
    if os.name != "nt":
        return None
    api = _api()
    return api.creation(api.k.GetCurrentProcess())


def _meme_creation(a: int | None, b: int | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= TOLERANCE_CREATION


def processus_vivant(pid: int, creation: int | None) -> bool:
    """Vrai si le processus `pid` tourne encore ET a bien la date de création attendue."""
    api = _api()
    h = api.k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, int(pid))
    if not h:
        return False
    try:
        if creation is not None and not _meme_creation(api.creation(h), creation):
            return False  # numéro réattribué à un autre programme : le nôtre est fini
        return api.k.WaitForSingleObject(h, 0) == _WAIT_TIMEOUT
    finally:
        api.k.CloseHandle(h)


def terminer_processus(pid: int, creation: int | None,
                       code: int = CODE_ARRETE_POUR_RELANCE) -> bool:
    """Arrêt forcé. Refuse (rend False) si la date de création, relue sur le descripteur
    qui sert à l'arrêt, n'est pas celle attendue."""
    if creation is None:
        return False
    api = _api()
    h = api.k.OpenProcess(_PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION
                          | _SYNCHRONIZE, False, int(pid))
    if not h:
        return False
    try:
        if not _meme_creation(api.creation(h), creation):
            return False
        if not api.k.TerminateProcess(h, int(code)):
            return False
        api.k.WaitForSingleObject(h, 5000)
        return True
    finally:
        api.k.CloseHandle(h)


def decouper_ligne(ligne: str) -> list[str]:
    """Découpe une ligne de commande comme Windows la découpe pour le programme."""
    if not ligne:
        return []
    if os.name == "nt":
        api = _api()
        nombre = ctypes.c_int(0)
        tableau = api.s.CommandLineToArgvW(ligne, ctypes.byref(nombre))
        if not tableau:
            return []
        try:
            return [tableau[i] for i in range(nombre.value)]
        finally:
            api.k.LocalFree(ctypes.cast(tableau, ctypes.c_void_p))
    try:
        return shlex.split(ligne)
    except ValueError:
        return ligne.split()


def _normaliser(chemin: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(chemin)))


def ligne_est_lancer(ligne: str, manage: Path | None = None) -> bool:
    """Vrai si la ligne de commande est celle de `manage.py lancer` (et, si `manage` est
    donné, de CE manage.py, chemin complet identique)."""
    arguments = decouper_ligne(ligne)
    for rang, argument in enumerate(arguments):
        if Path(argument).name.lower() != "manage.py":
            continue
        if manage is not None and _normaliser(argument) != _normaliser(manage):
            continue
        suite = [a for a in arguments[rang + 1:] if not a.startswith("-")]
        return bool(suite) and suite[0] == "lancer"
    return False


def ligne_utilise_profil(ligne: str, profil: Path) -> bool:
    """Vrai si la ligne de commande contient le dossier de profil `profil` lui-même (ou un
    de ses sous-dossiers), et pas un dossier voisin au nom plus long."""
    if not ligne:
        return False
    texte = ligne.replace("/", "\\").lower()
    cible = str(profil).replace("/", "\\").rstrip("\\").lower()
    debut = 0
    while (rang := texte.find(cible, debut)) >= 0:
        avant = texte[rang - 1] if rang else " "
        fin = rang + len(cible)
        apres = texte[fin] if fin < len(texte) else " "
        if avant in ' ="\'' and apres in ' "\'\\':
            return True
        debut = rang + 1
    return False


# --- Lecture des processus par PowerShell ----------------------------------------------

# Script CONSTANT : les valeurs arrivent par l'environnement, jamais dans le texte.
_SCRIPT_PROCESSUS = (
    "$ErrorActionPreference='Stop';"
    "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding $false;"
    "$noms=@();if($env:ORTHO_PS_NOMS){$noms=@($env:ORTHO_PS_NOMS.Split(','))};"
    "$pids=@();if($env:ORTHO_PS_PIDS){$pids=@($env:ORTHO_PS_PIDS.Split(',')|ForEach-Object{[int]$_})};"
    "$ecoute=@();"
    "if($env:ORTHO_PS_PORT){try{$ecoute=@(Get-NetTCPConnection -State Listen "
    "-LocalPort ([int]$env:ORTHO_PS_PORT) -ErrorAction Stop|ForEach-Object{[int]$_.OwningProcess}"
    "|Sort-Object -Unique)}catch{$ecoute=@()}};"
    "$voulus=@($pids+$ecoute);"
    "$liste=@(Get-CimInstance Win32_Process|Where-Object{($noms -contains $_.Name) -or "
    "($voulus -contains [int]$_.ProcessId)}|ForEach-Object{$c=$null;"
    "if($_.CreationDate){$c=$_.CreationDate.ToFileTimeUtc()};"
    "[pscustomobject]@{pid=[int]$_.ProcessId;parent=[int]$_.ParentProcessId;"
    "nom=[string]$_.Name;ligne=[string]$_.CommandLine;creation=$c}});"
    "ConvertTo-Json -Compress -Depth 4 -InputObject ([pscustomobject]@{processus=$liste;ecoute=$ecoute})"
)


def _en_liste(valeur) -> list:
    if valeur is None:
        return []
    return valeur if isinstance(valeur, list) else [valeur]


def interroger_windows(*, noms: Iterable[str] = (), pids: Iterable[int] = (),
                       port: int | None = None, delai_s: float = 60.0) -> Releve:
    """Processus nommés `noms` ou numérotés `pids`, plus ceux qui écoutent `port`."""
    noms = [n for n in noms if re.fullmatch(r"[\w.-]+", n)]
    environ = dict(os.environ)
    environ["ORTHO_PS_NOMS"] = ",".join(noms)
    environ["ORTHO_PS_PIDS"] = ",".join(str(int(p)) for p in pids)
    environ["ORTHO_PS_PORT"] = str(int(port)) if port else ""
    try:
        resultat = subprocess.run(  # noqa: S603 - script constant, valeurs par l'environnement
            [str(demarrage.chemin_powershell()), "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", _SCRIPT_PROCESSUS],
            env=environ, capture_output=True, timeout=delai_s,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as erreur:
        raise ProcessusIllisibles(f"PowerShell indisponible ({type(erreur).__name__}).") from None
    if resultat.returncode != 0:
        raise ProcessusIllisibles(f"Lecture des processus impossible (code {resultat.returncode}).")
    try:
        donnees = json.loads(resultat.stdout.decode("utf-8-sig").strip() or "{}")
    except (UnicodeDecodeError, ValueError):
        raise ProcessusIllisibles("Réponse illisible de PowerShell.") from None
    processus = []
    for p in _en_liste(donnees.get("processus")):
        try:
            processus.append(InfoProcessus(
                pid=int(p["pid"]), nom=str(p.get("nom") or ""), ligne=str(p.get("ligne") or ""),
                creation=int(p["creation"]) if p.get("creation") is not None else None,
                parent=int(p["parent"]) if p.get("parent") is not None else None))
        except (KeyError, TypeError, ValueError):
            continue
    ecoute = tuple(int(x) for x in _en_liste(donnees.get("ecoute")) if str(x).isdigit())
    return Releve(tuple(processus), ecoute)


Interrogateur = Callable[..., Releve]


# --- Fichier témoin du serveur et demande d'arrêt --------------------------------------

@dataclass(frozen=True)
class Temoin:
    pid: int
    creation: int
    port: int
    jeton: str
    demarre_le: str = ""


def dossier_temoin(dossier_donnees: Path) -> Path:
    return Path(dossier_donnees) / demarrage.DOSSIER_SCRIPT


def chemin_temoin(dossier_donnees: Path) -> Path:
    return dossier_temoin(dossier_donnees) / NOM_TEMOIN


def chemin_demande_arret(dossier_donnees: Path) -> Path:
    return dossier_temoin(dossier_donnees) / NOM_DEMANDE_ARRET


def _ecrire(destination: Path, texte: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.",
                                      suffix=".partiel")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sortie:
            sortie.write(texte)
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def ecrire_temoin(dossier_donnees: Path, port: int, *, pid: int | None = None,
                  creation: int | None = None) -> Temoin | None:
    """Écrit le témoin du processus courant. Rend None (sans témoin) si la date de création
    est illisible : sans elle, le processus ne pourra pas être reconnu sans risque."""
    pid = os.getpid() if pid is None else pid
    creation = creation_processus_courant() if creation is None else creation
    if creation is None:
        return None
    temoin = Temoin(pid=int(pid), creation=int(creation), port=int(port),
                    jeton=secrets.token_hex(16),
                    demarre_le=datetime.now().astimezone().isoformat(timespec="seconds"))
    _ecrire(chemin_temoin(dossier_donnees), json.dumps(temoin.__dict__, ensure_ascii=False))
    return temoin


def lire_temoin(dossier_donnees: Path) -> Temoin | None:
    try:
        donnees = json.loads(chemin_temoin(dossier_donnees).read_text(encoding="utf-8"))
        return Temoin(pid=int(donnees["pid"]), creation=int(donnees["creation"]),
                      port=int(donnees["port"]), jeton=str(donnees["jeton"]),
                      demarre_le=str(donnees.get("demarre_le", "")))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def effacer_temoin(dossier_donnees: Path, jeton: str) -> None:
    """Efface le témoin seulement s'il porte ce jeton (jamais celui d'un serveur plus
    récent)."""
    actuel = lire_temoin(dossier_donnees)
    if actuel is not None and actuel.jeton == jeton:
        chemin_temoin(dossier_donnees).unlink(missing_ok=True)


def effacer_demande_arret(dossier_donnees: Path) -> None:
    chemin_demande_arret(dossier_donnees).unlink(missing_ok=True)


def demander_arret(dossier_donnees: Path, temoin: Temoin) -> None:
    _ecrire(chemin_demande_arret(dossier_donnees), temoin.jeton)


class SurveillanceArret:
    """Fil du serveur : lit la demande d'arrêt ; si elle porte le jeton de CE serveur, il
    l'efface et arrête le serveur comme un Ctrl+C (par défaut)."""

    def __init__(self, dossier_donnees: Path, jeton: str, *,
                 action: Callable[[], None] | None = None, intervalle_s: float = 0.5):
        self.chemin = chemin_demande_arret(dossier_donnees)
        self.jeton = jeton
        self.action = action or _thread.interrupt_main
        self.intervalle_s = intervalle_s
        self._arret = threading.Event()
        self._fil = threading.Thread(target=self._boucle, name="ortho-arret", daemon=True)
        self.declenchee = False

    def demarrer(self) -> "SurveillanceArret":
        self._fil.start()
        return self

    def arreter(self) -> None:
        self._arret.set()
        if self._fil.is_alive() and self._fil is not threading.current_thread():
            self._fil.join(2)

    def verifier(self) -> bool:
        try:
            contenu = self.chemin.read_text(encoding="utf-8").strip()
        except OSError:
            return False
        if contenu != self.jeton:
            return False
        self.chemin.unlink(missing_ok=True)
        self.declenchee = True
        self.action()
        return True

    def _boucle(self) -> None:
        while not self._arret.wait(self.intervalle_s):
            if self.verifier():
                return


# --- Reconnaître et arrêter le serveur -------------------------------------------------

@dataclass(frozen=True)
class Diagnostic:
    temoin: Temoin | None
    serveur: InfoProcessus | None   # notre serveur, vivant et vérifié
    ecouteurs: tuple[int, ...]      # processus à l'écoute du port

    @property
    def etranger(self) -> bool:
        """Le port est tenu par un processus qui n'est pas notre serveur."""
        return bool(self.ecouteurs) and (self.serveur is None
                                         or self.serveur.pid not in self.ecouteurs)


def identifier_serveur(dossier_donnees: Path, port: int, manage: Path, *,
                       interroger: Interrogateur = interroger_windows) -> Diagnostic:
    temoin = lire_temoin(dossier_donnees)
    releve = interroger(pids=[temoin.pid] if temoin else [], port=port)
    par_pid = {p.pid: p for p in releve.processus}
    serveur = None
    if temoin is not None:
        p = par_pid.get(temoin.pid)
        if p is not None and _meme_creation(p.creation, temoin.creation) \
                and ligne_est_lancer(p.ligne):
            serveur = p
    else:
        # Serveur d'une version sans témoin : reconnu seulement s'il écoute ce port ET que
        # sa ligne de commande est « <ce manage.py, chemin complet> lancer ».
        for pid in releve.ecoute:
            p = par_pid.get(pid)
            if p is not None and p.creation is not None and ligne_est_lancer(p.ligne, manage):
                serveur = p
                break
    return Diagnostic(temoin, serveur, releve.ecoute)


def _attendre(condition: Callable[[], bool], delai_s: float, pause: Callable[[float], None],
              pas_s: float = 0.25) -> bool:
    limite = time.monotonic() + delai_s
    while True:
        if condition():
            return True
        if time.monotonic() >= limite:
            return False
        pause(pas_s)


def arreter_serveur(dossier_donnees: Path, diagnostic: Diagnostic, *,
                    delai_propre_s: float = 15.0, delai_force_s: float = 10.0,
                    vivant: Callable[[int, int | None], bool] = processus_vivant,
                    terminer: Callable[[int, int | None], bool] = terminer_processus,
                    pause: Callable[[float], None] = time.sleep) -> str:
    """Arrête notre serveur : « propre », « force », ou « echec » s'il tourne encore."""
    serveur, temoin = diagnostic.serveur, diagnostic.temoin
    if serveur is None:
        return "propre"
    fini = lambda: not vivant(serveur.pid, serveur.creation)  # noqa: E731
    resultat = None
    if temoin is not None and temoin.pid == serveur.pid:
        demander_arret(dossier_donnees, temoin)
        if _attendre(fini, delai_propre_s, pause):
            resultat = "propre"
    if resultat is None:
        terminer(serveur.pid, serveur.creation)
        resultat = "force" if _attendre(fini, delai_force_s, pause) else "echec"
    if resultat != "echec":
        effacer_demande_arret(dossier_donnees)
        if temoin is not None:
            effacer_temoin(dossier_donnees, temoin.jeton)
    return resultat


# --- Fenêtres et Chrome du profil dédié ------------------------------------------------

def _ne_repond_pas(api: _Api, hwnd) -> bool:
    """Vrai si la fenêtre ne traite plus ses messages (attente d'au plus 1,5 s)."""
    if api.u.IsHungAppWindow(hwnd):
        return True
    resultat = ctypes.c_size_t(0)
    return not api.u.SendMessageTimeoutW(hwnd, _WM_NULL, 0, 0,
                                         _SMTO_BLOCK | _SMTO_ABORTIFHUNG, 1500,
                                         ctypes.byref(resultat))


def fenetres_visibles(pids: Iterable[int] | None = None) -> list[Fenetre]:
    """Fenêtres principales visibles de Chrome ou Edge (de ces processus, si `pids`).
    L'état « figée » n'est mesuré que pour les processus demandés (jamais pour les
    fenêtres de la navigation personnelle)."""
    if os.name != "nt":
        return []
    api = _api()
    voulus = None if pids is None else {int(p) for p in pids}
    trouvees: list[Fenetre] = []

    def examiner(hwnd, _):
        pid = api.wt.DWORD()
        api.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if (voulus is None or pid.value in voulus) and api.u.IsWindowVisible(hwnd):
            classe = ctypes.create_unicode_buffer(64)
            api.u.GetClassNameW(hwnd, classe, 64)
            longueur = api.u.GetWindowTextLengthW(hwnd)
            if classe.value.startswith("Chrome_WidgetWin") and longueur > 0:
                titre = ctypes.create_unicode_buffer(longueur + 1)
                api.u.GetWindowTextW(hwnd, titre, longueur + 1)
                trouvees.append(Fenetre(hwnd=int(hwnd), pid=pid.value, titre=titre.value,
                                        agrandie=bool(api.u.IsZoomed(hwnd)),
                                        figee=voulus is not None and _ne_repond_pas(api, hwnd)))
        return True

    api.u.EnumWindows(api.ENUM(examiner), 0)
    return trouvees


def agrandir_fenetre(hwnd: int) -> None:
    """Agrandit (et non plein écran : la barre des tâches reste visible)."""
    if os.name == "nt":
        _api().u.ShowWindowAsync(hwnd, _SW_MAXIMIZE)


def fermer_fenetre(hwnd: int) -> None:
    if os.name == "nt":
        _api().u.PostMessageW(hwnd, _WM_CLOSE, 0, 0)


def processus_du_profil(profil: Path, *, interroger: Interrogateur = interroger_windows
                        ) -> list[InfoProcessus]:
    releve = interroger(noms=NOMS_NAVIGATEURS)
    return [p for p in releve.processus
            if p.nom.lower() in NOMS_NAVIGATEURS and ligne_utilise_profil(p.ligne, profil)]


@dataclass
class Systeme:
    """Points d'accès au système, remplacés par des faux dans les tests. Les valeurs par
    défaut sont relues dans le module à chaque création (remplaçables par monkeypatch)."""
    interroger: Interrogateur = field(default_factory=lambda: interroger_windows)
    fenetres: Callable[[Iterable[int] | None], list[Fenetre]] = field(
        default_factory=lambda: fenetres_visibles)
    agrandir: Callable[[int], None] = field(default_factory=lambda: agrandir_fenetre)
    fermer: Callable[[int], None] = field(default_factory=lambda: fermer_fenetre)
    vivant: Callable[[int, int | None], bool] = field(default_factory=lambda: processus_vivant)
    terminer: Callable[[int, int | None], bool] = field(
        default_factory=lambda: terminer_processus)
    lancer: Callable[[list[str]], object] = field(default_factory=lambda: subprocess.Popen)
    pause: Callable[[float], None] = field(default_factory=lambda: time.sleep)


def fermer_navigateur_du_profil(profil: Path, *, systeme: Systeme | None = None,
                                delai_propre_s: float = 5.0) -> int:
    """Ferme les fenêtres du profil dédié (proprement, puis de force) ; rend le nombre de
    processus concernés. Les autres Chrome (navigation personnelle) ne sont pas touchés."""
    s = systeme or Systeme()
    procs = processus_du_profil(profil, interroger=s.interroger)
    if not procs:
        return 0
    fenetres = s.fenetres([p.pid for p in procs])
    if fenetres and not any(f.figee for f in fenetres):
        for f in fenetres:
            s.fermer(f.hwnd)
        _attendre(lambda: not any(s.vivant(p.pid, p.creation) for p in procs),
                  delai_propre_s, s.pause)
    restants = {p.pid: p for p in procs if s.vivant(p.pid, p.creation)}
    for p in processus_du_profil(profil, interroger=s.interroger):
        restants.setdefault(p.pid, p)
    for p in restants.values():
        s.terminer(p.pid, p.creation)
    return len(procs)


def ouvrir_fenetre_verifiee(commande: list[str], profil: Path, *,
                            systeme: Systeme | None = None, delai_s: float = 20.0,
                            essais: int = 2) -> bool:
    """Ouvre la fenêtre et vérifie qu'elle apparaît, agrandie.

    Avant : un Chrome du profil resté ouvert sans fenêtre, ou figé, est fermé (sinon la
    nouvelle fenêtre lui serait confiée et n'apparaîtrait jamais). Après : si aucune
    nouvelle fenêtre n'apparaît, le Chrome du profil est fermé et l'ouverture refaite.
    """
    s = systeme or Systeme()
    procs = processus_du_profil(profil, interroger=s.interroger)
    if procs:
        fenetres = s.fenetres([p.pid for p in procs])
        if not fenetres or any(f.figee for f in fenetres):
            fermer_navigateur_du_profil(profil, systeme=s, delai_propre_s=0)
    for essai in range(1, essais + 1):
        avant = {f.hwnd for f in s.fenetres(None)}
        s.lancer(commande)
        trouvees: list[Fenetre] = []

        def nouvelle_fenetre() -> bool:
            candidates = [f for f in s.fenetres(None) if f.hwnd not in avant]
            if not candidates:
                return False
            try:
                du_profil = {p.pid for p in processus_du_profil(profil, interroger=s.interroger)}
            except ProcessusIllisibles:
                # Lecture impossible pendant l'attente : une nouvelle fenêtre Chrome
                # suffit (on ne fait que l'agrandir, rien n'est arrêté sur cette base).
                du_profil = {f.pid for f in candidates}
            trouvees[:] = [f for f in candidates if f.pid in du_profil]
            return bool(trouvees)

        if _attendre(nouvelle_fenetre, delai_s, s.pause, pas_s=0.5):
            for f in trouvees:
                if not f.agrandie:
                    s.agrandir(f.hwnd)
            return True
        if essai < essais:
            try:
                fermer_navigateur_du_profil(profil, systeme=s, delai_propre_s=0)
            except ProcessusIllisibles:
                return False
    return False
