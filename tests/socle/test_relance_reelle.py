"""Relance réelle, de bout en bout (D98), sous Windows, dans un dossier de données
temporaire et sur un port libre :

1. un vrai serveur `manage.py lancer` démarre ;
2. `manage.py relancer` l'arrête proprement (demande d'arrêt), en redémarre un autre ;
3. ce second serveur est figé (comme un logiciel bloqué) : un double-clic sur l'icône
   normale (`manage.py lancer`) le reconnaît, l'arrête de force et redémarre ;
4. un programme étranger sur le port n'est jamais pris pour l'application.

Les seuls processus arrêtés sont ceux que ce test a lancés (reconnus par le témoin de
SON dossier de données temporaire) ; jamais de fenêtre Chrome (--sans-navigateur).
Lent (environ une minute) : chaque serveur applique les migrations sur une base neuve.
"""
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from apps.socle.management.commands import _processus, lancer

pytestmark = pytest.mark.skipif(os.name != "nt", reason="processus Windows")

RACINE = Path(__file__).resolve().parents[2]
MANAGE = RACINE / "manage.py"


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _environ(donnees: Path) -> dict:
    environ = {k: v for k, v in os.environ.items() if not k.upper().startswith("ORTHO_")}
    environ.update({"ORTHO_DATA_DIR": str(donnees), "PYTHONIOENCODING": "utf-8",
                    "PYTHONUNBUFFERED": "1",
                    "DJANGO_SETTINGS_MODULE": "config.settings"})
    return environ


def _attendre(condition, delai_s: float) -> bool:
    limite = time.monotonic() + delai_s
    while time.monotonic() < limite:
        if condition():
            return True
        time.sleep(0.5)
    return condition()


def _temoin(donnees: Path) -> dict | None:
    try:
        return json.loads((donnees / "demarrage" / "serveur.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class _Serveurs:
    """Garde la trace des processus lancés par le test, pour tout arrêter à la fin."""

    def __init__(self, donnees: Path, port: int):
        self.donnees, self.port = donnees, port
        self.lances: list[subprocess.Popen] = []

    def lancer(self, *extra: str) -> subprocess.Popen:
        sortie = self.donnees.parent / f"sortie-{len(self.lances)}.txt"
        with open(sortie, "wb") as fichier:  # un fichier, jamais un tube qui se remplit
            p = subprocess.Popen(
                [sys.executable, str(MANAGE), "lancer", "--sans-navigateur", "--sans-entretien",
                 "--port", str(self.port), *extra],
                cwd=str(RACINE), env=_environ(self.donnees), stdout=fichier,
                stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        p.sortie = sortie
        self.lances.append(p)
        return p

    @staticmethod
    def journal(p: subprocess.Popen) -> str:
        return p.sortie.read_bytes().decode("utf-8", "replace")

    def repond(self) -> bool:
        return lancer.etat_sonde({"host": "127.0.0.1", "port": self.port}, delai_s=1) == "oui"

    def nettoyer(self) -> None:
        temoin = _processus.lire_temoin(self.donnees)
        if temoin is not None:
            diag = _processus.Diagnostic(temoin, _processus.InfoProcessus(
                temoin.pid, "python.exe", "manage.py lancer", temoin.creation), ())
            # Seulement le serveur de CE dossier temporaire (date de création vérifiée).
            _processus.arreter_serveur(self.donnees, diag, delai_propre_s=10)
        for p in self.lances:
            if p.poll() is None:
                p.kill()


def test_relance_puis_reparation_d_un_serveur_fige(tmp_path):
    donnees = tmp_path / "données fictives"
    donnees.mkdir()
    serveurs = _Serveurs(donnees, _port_libre())
    try:
        # 1. Premier serveur.
        premier = serveurs.lancer()
        assert _attendre(serveurs.repond, 120), serveurs.journal(premier)
        temoin1 = _temoin(donnees)
        assert temoin1 is not None and temoin1["port"] == serveurs.port
        assert temoin1["pid"] == premier.pid or _processus.processus_vivant(
            temoin1["pid"], temoin1["creation"])

        # 2. « Relancer » : arrêt propre, nouveau serveur détaché.
        resultat = subprocess.run(
            [sys.executable, str(MANAGE), "relancer", "--sans-navigateur",
             "--port", str(serveurs.port)],
            cwd=str(RACINE), env=_environ(donnees), capture_output=True, timeout=240)
        sortie = resultat.stdout.decode("utf-8", "replace") + resultat.stderr.decode("utf-8", "replace")
        assert resultat.returncode == 0, sortie
        assert "arrêtée proprement" in sortie and "relancé" in sortie
        assert premier.wait(10) == 0  # arrêt propre : code 0, rien à signaler
        temoin2 = _temoin(donnees)
        assert temoin2 is not None and temoin2["pid"] != temoin1["pid"]
        assert serveurs.repond()
        assert not (donnees / "demarrage" / "arret-demande.txt").exists()

        # 3. Le serveur relancé se fige : la sonde ne répond plus.
        ntdll = ctypes.WinDLL("ntdll")
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        descripteur = kernel32.OpenProcess(0x0800, False, temoin2["pid"])  # SUSPEND_RESUME
        assert descripteur
        ntdll.NtSuspendProcess(ctypes.c_void_p(descripteur))
        kernel32.CloseHandle(ctypes.c_void_p(descripteur))
        assert lancer.etat_sonde({"host": "127.0.0.1", "port": serveurs.port}, delai_s=2) == "muet"

        # Double-clic sur l'icône normale : reconnu, arrêté de force, redémarré.
        troisieme = serveurs.lancer("--delai-arret", "3")
        assert _attendre(lambda: serveurs.repond() and (_temoin(donnees) or {}).get("pid")
                         not in (None, temoin2["pid"]), 120)
        assert not _processus.processus_vivant(temoin2["pid"], temoin2["creation"])
        assert troisieme.poll() is None  # c'est lui qui sert désormais
        temoin3 = _temoin(donnees)
        assert temoin3["pid"] not in (temoin1["pid"], temoin2["pid"])
        journal = serveurs.journal(troisieme)
        assert "ne répond plus" in journal and "arrêtée de force" in journal, journal
    finally:
        serveurs.nettoyer()
    assert not serveurs.repond()


def test_programme_etranger_jamais_pris_pour_l_application(tmp_path):
    """Le port tenu par ce processus de test (qui n'est pas « manage.py lancer ») : la
    lecture réelle de Windows le classe « étranger », même avec un témoin à son nom."""
    with socket.socket() as ecoute:
        ecoute.bind(("127.0.0.1", 0))
        ecoute.listen()
        port = ecoute.getsockname()[1]
        diag = _processus.identifier_serveur(tmp_path, port, MANAGE)
        assert diag.serveur is None and diag.etranger
        assert os.getpid() in diag.ecouteurs
        # Témoin trafiqué au numéro de ce processus : la ligne de commande ne correspond
        # pas, il n'est toujours pas reconnu.
        _processus.ecrire_temoin(tmp_path, port)
        diag = _processus.identifier_serveur(tmp_path, port, MANAGE)
        assert diag.temoin is not None and diag.serveur is None and diag.etranger
