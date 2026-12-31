"""Démarrage de l'application à l'ouverture de session Windows (brief §11 « Lancement »).

Deux fichiers, sans droits administrateur et sans toucher au registre :

1. un script `lancer-ortho.vbs` dans `<dossier des données>/demarrage/`, qui lance
   `manage.py lancer` SANS fenêtre de console (Windows Script Host, style 0), avec les
   valeurs courantes d'`ORTHO_DATA_DIR` et d'`ORTHO_PORT` si elles sont définies, puis
   affiche un message si le lancement échoue (port pris par un autre programme…) ;
2. un raccourci « Gestion orthophonique.lnk » vers ce script dans le dossier
   « Démarrage » de l'utilisateur (`%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\
   Startup`), créé par l'objet COM `WScript.Shell` via PowerShell. Les chemins passent à
   PowerShell par des variables d'environnement, jamais dans le texte du script.

Un second script, `relancer-ortho.vbs` (même dossier, D98), lance `manage.py relancer`
sans console : il arrête le logiciel bloqué et ses fenêtres, le redémarre, rouvre la
fenêtre, puis dit en une phrase si cela a marché. L'icône « Relancer Gestion
orthophonique » du bureau (posée par deploiement/installer.ps1) pointe vers lui.

Réversible (`retirer`), idempotent, `--dry-run` sans aucune écriture. Le dossier
« Démarrage » et le créateur de raccourci sont injectables : les tests n'écrivent jamais
dans le vrai dossier « Démarrage ».
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

NOM_RACCOURCI = "Gestion orthophonique.lnk"
NOM_SCRIPT = "lancer-ortho.vbs"
NOM_RACCOURCI_RELANCE = "Relancer Gestion orthophonique.lnk"  # posé par installer.ps1
NOM_SCRIPT_RELANCE = "relancer-ortho.vbs"
DOSSIER_SCRIPT = "demarrage"
VARIABLES_TRANSMISES = ("ORTHO_DATA_DIR", "ORTHO_PORT")
# Codes de sortie de `manage.py lancer` et `manage.py relancer`, lus par les scripts.
CODE_PORT_PRIS = 3             # un autre programme occupe le port
CODE_FENETRE_IMPOSSIBLE = 4    # le serveur tourne, mais la fenêtre ne s'ouvre pas
CODE_ARRET_IMPOSSIBLE = 5      # le serveur bloqué ne s'arrête pas, même de force
CODE_DEMARRAGE_IMPOSSIBLE = 6  # le nouveau serveur ne répond pas (relancer)
CODE_ARRETE_POUR_RELANCE = 7   # serveur arrêté de force pour être relancé : rien à dire
TITRE_MESSAGE = '"Gestion orthophonique"'

CreateurRaccourci = Callable[[Path, Path, str, Path], None]


def dossier_demarrage_par_defaut(environ: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    appdata = environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("Variable APPDATA absente : dossier « Démarrage » introuvable "
                           "(indiquez-le avec --dossier-demarrage).")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _systeme(environ: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    return Path(environ.get("SystemRoot") or environ.get("SYSTEMROOT") or r"C:\Windows")


def chemin_wscript(environ: Mapping[str, str] | None = None) -> Path:
    """Chemin absolu de wscript.exe (jamais résolu par le PATH ni le dossier courant)."""
    return _systeme(environ) / "System32" / "wscript.exe"


def chemin_powershell(environ: Mapping[str, str] | None = None) -> Path:
    return _systeme(environ) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def _vbs(texte: str) -> str:
    """Chaîne VBScript : guillemets doublés, rien d'autre n'est interprété."""
    if any(c in texte for c in "\r\n\x00"):
        raise ValueError("Retour à la ligne interdit dans une valeur du script.")
    return '"' + texte.replace('"', '""') + '"'


class _Brut(str):
    """Expression VBScript déjà écrite (n'est pas mise entre guillemets)."""


def _avec_code(avant: str, apres: str) -> _Brut:
    """Phrase qui cite le code de sortie : « avant <code> après »."""
    return _Brut(f"{_vbs(avant)} & code & {_vbs(apres)}")


def _message(*phrases: str, icone: str = "vbExclamation") -> str:
    """Ligne VBScript « MsgBox » : une phrase par ligne, en français simple."""
    texte = " & vbCrLf & ".join(p if isinstance(p, _Brut) else _vbs(p) for p in phrases)
    return f"  MsgBox {texte}, {icone}, {TITRE_MESSAGE}"


_POUR_RELANCER = ("Double-cliquez sur l'icône « Relancer Gestion orthophonique » du "
                  "bureau.")
_DONNEES_SURES = "Vos données ne risquent rien."


def _entete(*, titre: str, dossier_travail: Path, variables: Mapping[str, str]) -> list[str]:
    lignes = [
        f"' Gestion orthophonique : {titre}.",
        "' Généré par « manage.py installer_demarrage » ; retrait : « manage.py "
        "installer_demarrage --retirer ».",
        "Option Explicit",
        "Dim sh, env, code",
        'Set sh = CreateObject("WScript.Shell")',
        'Set env = sh.Environment("PROCESS")',
    ]
    for nom in VARIABLES_TRANSMISES:
        if nom in variables:
            lignes.append(f"env({_vbs(nom)}) = {_vbs(variables[nom])}")
    lignes.append(f"sh.CurrentDirectory = {_vbs(str(dossier_travail))}")
    return lignes


def contenu_script(*, python: Path, manage: Path, dossier_travail: Path,
                   variables: Mapping[str, str]) -> str:
    """Texte du script de lancement (UTF-16 avec BOM : chemins accentués compris)."""
    commande = f'"{python}" "{manage}" lancer'
    lignes = _entete(titre="lancement (icône du bureau et ouverture de session)",
                     dossier_travail=dossier_travail, variables=variables)
    lignes += [
        "' 0 : aucune fenêtre ; True : attendre la fin pour lire le code de sortie.",
        f"code = sh.Run({_vbs(commande)}, 0, True)",
        f"If code = 0 Or code = {CODE_ARRETE_POUR_RELANCE} Then",
        "  ' Fin normale, ou logiciel arrêté par « Relancer » : rien à dire.",
        f"ElseIf code = {CODE_PORT_PRIS} Then",
        _message("Gestion orthophonique ne démarre pas : un autre programme occupe sa place "
                 "sur cet ordinateur.",
                 "Redémarrez l'ordinateur. Si ce message revient, envoyez-en une photo.",
                 "(Pour l'informaticien : port occupé, variable ORTHO_PORT.)"),
        f"ElseIf code = {CODE_FENETRE_IMPOSSIBLE} Then",
        _message("La fenêtre de Gestion orthophonique ne s'ouvre pas.", _POUR_RELANCER),
        f"ElseIf code = {CODE_ARRET_IMPOSSIBLE} Then",
        _message("Gestion orthophonique est bloqué et ne s'arrête pas.",
                 "Redémarrez l'ordinateur. " + _DONNEES_SURES),
        "Else",
        _message(_avec_code("Gestion orthophonique n'a pas pu démarrer (code ", ")."),
                 _POUR_RELANCER + " Si cela ne suffit pas, redémarrez l'ordinateur."),
        "End If",
    ]
    return "\r\n".join(lignes) + "\r\n"


def contenu_script_relance(*, python: Path, manage: Path, dossier_travail: Path,
                           variables: Mapping[str, str]) -> str:
    """Texte du script « Relancer » (D98) : arrête proprement le logiciel bloqué et ses
    fenêtres, le redémarre, rouvre la fenêtre, et le dit en une phrase."""
    commande = f'"{python}" "{manage}" relancer'
    lignes = _entete(titre="relance (logiciel bloqué ou fenêtre qui ne s'ouvre plus)",
                     dossier_travail=dossier_travail, variables=variables)
    lignes += [
        "' Message qui se ferme seul après 2 secondes, pour dire que la relance commence.",
        "sh.Popup " + _vbs("Relance de Gestion orthophonique en cours.") + " & vbCrLf & "
        + _vbs("Patientez : la fenêtre va se rouvrir dans quelques secondes.")
        + f", 2, {TITRE_MESSAGE}, vbInformation",
        f"code = sh.Run({_vbs(commande)}, 0, True)",
        "If code = 0 Then",
        _message("Le logiciel a été relancé.", icone="vbInformation"),
        f"ElseIf code = {CODE_PORT_PRIS} Then",
        _message("Le logiciel ne peut pas redémarrer : un autre programme occupe sa place "
                 "sur cet ordinateur.",
                 "Redémarrez l'ordinateur. " + _DONNEES_SURES,
                 "(Pour l'informaticien : port occupé, variable ORTHO_PORT.)"),
        f"ElseIf code = {CODE_FENETRE_IMPOSSIBLE} Then",
        _message("Le logiciel a redémarré, mais sa fenêtre ne s'ouvre pas.",
                 "Redémarrez l'ordinateur. " + _DONNEES_SURES),
        f"ElseIf code = {CODE_ARRET_IMPOSSIBLE} Then",
        _message("Le logiciel bloqué ne s'arrête pas.",
                 "Redémarrez l'ordinateur. " + _DONNEES_SURES),
        "Else",
        _message(_avec_code("Le logiciel n'a pas pu redémarrer (code ", ")."),
                 "Redémarrez l'ordinateur. Si le problème revient, envoyez une photo de ce "
                 "message. " + _DONNEES_SURES),
        "End If",
    ]
    return "\r\n".join(lignes) + "\r\n"


def _ecrire_atomiquement(destination: Path, texte: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.",
                                      suffix=".partiel")
    try:
        with os.fdopen(fd, "w", encoding="utf-16", newline="") as sortie:
            sortie.write(texte)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


# Script PowerShell CONSTANT : les valeurs arrivent par l'environnement du processus.
_SCRIPT_RACCOURCI = (
    "$ErrorActionPreference='Stop';"
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:ORTHO_LNK_CHEMIN);"
    "$s.TargetPath=$env:ORTHO_LNK_CIBLE;"
    "$s.Arguments=$env:ORTHO_LNK_ARGUMENTS;"
    "$s.WorkingDirectory=$env:ORTHO_LNK_DOSSIER;"
    "$s.Description='Gestion orthophonique : lancement a l''ouverture de session';"
    "$s.WindowStyle=7;"
    "$s.Save()"
)


def creer_raccourci_windows(raccourci: Path, cible: Path, arguments: str,
                            dossier_travail: Path) -> None:
    """Crée le fichier .lnk par l'objet COM WScript.Shell (PowerShell sans profil)."""
    environ = dict(os.environ)
    environ.update({
        "ORTHO_LNK_CHEMIN": str(raccourci), "ORTHO_LNK_CIBLE": str(cible),
        "ORTHO_LNK_ARGUMENTS": arguments, "ORTHO_LNK_DOSSIER": str(dossier_travail),
    })
    subprocess.run(  # noqa: S603 - arguments fixes, valeurs par l'environnement
        [str(chemin_powershell()), "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
         "Bypass", "-Command", _SCRIPT_RACCOURCI],
        env=environ, check=True, capture_output=True, timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if not raccourci.is_file():
        raise RuntimeError("Le raccourci n'a pas été créé.")


@dataclass
class Rapport:
    actions: list[str] = field(default_factory=list)
    rien_a_faire: bool = True

    def noter(self, texte: str, *, change: bool = True) -> None:
        self.actions.append(texte)
        if change:
            self.rien_a_faire = False


@dataclass(frozen=True)
class Installation:
    dossier_demarrage: Path
    dossier_donnees: Path
    python: Path
    manage: Path
    variables: Mapping[str, str]

    @property
    def raccourci(self) -> Path:
        return self.dossier_demarrage / NOM_RACCOURCI

    @property
    def script(self) -> Path:
        return self.dossier_donnees / DOSSIER_SCRIPT / NOM_SCRIPT

    @property
    def script_relance(self) -> Path:
        return self.dossier_donnees / DOSSIER_SCRIPT / NOM_SCRIPT_RELANCE

    def texte_script(self) -> str:
        return contenu_script(python=self.python, manage=self.manage,
                              dossier_travail=self.dossier_donnees, variables=self.variables)

    def texte_script_relance(self) -> str:
        return contenu_script_relance(python=self.python, manage=self.manage,
                                      dossier_travail=self.dossier_donnees,
                                      variables=self.variables)


def preparer(*, dossier_demarrage: Path | None, dossier_donnees: Path, manage: Path,
             environ: Mapping[str, str] | None = None, python: Path | None = None
             ) -> Installation:
    environ = os.environ if environ is None else environ
    return Installation(
        dossier_demarrage=Path(dossier_demarrage) if dossier_demarrage
        else dossier_demarrage_par_defaut(environ),
        dossier_donnees=Path(dossier_donnees),
        # python.exe et non pythonw.exe : sous pythonw, sys.stdout vaut None et les
        # commandes Django échouent à la première écriture. La console reste cachée par
        # le style de fenêtre 0 du script.
        python=Path(python or sys.executable),
        manage=Path(manage),
        variables={n: environ[n] for n in VARIABLES_TRANSMISES if environ.get(n)},
    )


def _ecrire_script(rapport: Rapport, chemin: Path, texte: str, nom: str, dry_run: bool) -> None:
    actuel = None
    if chemin.is_file():
        try:
            # Octets bruts : read_text convertirait les fins de ligne \r\n.
            actuel = chemin.read_bytes().decode("utf-16")
        except (UnicodeError, OSError):
            actuel = None
    if actuel == texte:
        rapport.noter(f"Script {nom} déjà à jour : {chemin}", change=False)
    else:
        verbe = "Écrirait" if dry_run else ("Mis à jour" if actuel is not None else "Écrit")
        rapport.noter(f"{verbe} le script {nom} : {chemin}")
        if not dry_run:
            _ecrire_atomiquement(chemin, texte)


def installer(inst: Installation, *, dry_run: bool = False,
              creer_raccourci: CreateurRaccourci = creer_raccourci_windows,
              raccourci_demarrage: bool = True) -> Rapport:
    """Écrit les deux scripts (lancement, relance) puis, sauf `raccourci_demarrage=False`,
    le raccourci du dossier « Démarrage »."""
    rapport = Rapport()
    _ecrire_script(rapport, inst.script, inst.texte_script(), "de lancement", dry_run)
    _ecrire_script(rapport, inst.script_relance, inst.texte_script_relance(), "de relance",
                   dry_run)
    if not raccourci_demarrage:
        return rapport
    if inst.raccourci.is_file():
        rapport.noter(f"Raccourci déjà présent : {inst.raccourci}", change=False)
    else:
        if not inst.dossier_demarrage.is_dir():
            raise FileNotFoundError(f"Dossier « Démarrage » introuvable : {inst.dossier_demarrage}")
        rapport.noter(("Créerait" if dry_run else "Créé") + f" le raccourci : {inst.raccourci}")
        if not dry_run:
            creer_raccourci(inst.raccourci, chemin_wscript(), f'"{inst.script}"',
                            inst.dossier_donnees)
    return rapport


def retirer(inst: Installation, *, dry_run: bool = False) -> Rapport:
    rapport = Rapport()
    for chemin, nom in ((inst.raccourci, "le raccourci"), (inst.script, "le script de lancement"),
                        (inst.script_relance, "le script de relance")):
        if chemin.is_file():
            rapport.noter(("Retirerait" if dry_run else "Retiré") + f" {nom} : {chemin}")
            if not dry_run:
                chemin.unlink()
        else:
            rapport.noter(f"Rien à retirer pour {nom} ({chemin}).", change=False)
    return rapport
