import subprocess
from pathlib import Path

import pytest

from apps.sauvegarde import disque
from apps.sauvegarde.disque import (
    EtatChiffrement,
    avertissement_disque,
    commande_bitlocker,
    etat_chiffrement_disque,
)

CHEMIN = Path("C:/Donnees/OrthoGestion")


@pytest.fixture(autouse=True)
def _windows(monkeypatch):
    monkeypatch.setattr(disque, "_est_windows", lambda: True)


def _sortie(texte):
    appels = []

    def executer(arguments, delai_s):
        appels.append((arguments, delai_s))
        return texte

    executer.appels = appels
    return executer


def _leve(exception):
    def executer(arguments, delai_s):
        raise exception

    return executer


@pytest.mark.parametrize(
    ("sortie", "attendu"),
    [
        ("1\r\n", EtatChiffrement.CHIFFRE),
        ("3", EtatChiffrement.CHIFFRE),
        ("5\n", EtatChiffrement.CHIFFRE),
        ("2\r\n", EtatChiffrement.NON_CHIFFRE),
        ("4", EtatChiffrement.NON_CHIFFRE),
        ("0", EtatChiffrement.INCONNU),
        ("6", EtatChiffrement.INCONNU),
        ("", EtatChiffrement.INCONNU),
        ("   \r\n", EtatChiffrement.INCONNU),
        ("Accès refusé", EtatChiffrement.INCONNU),
    ],
)
def test_valeurs_bitlocker(sortie, attendu):
    assert etat_chiffrement_disque(CHEMIN, executer=_sortie(sortie)) is attendu


@pytest.mark.parametrize(
    "exception",
    [
        subprocess.TimeoutExpired(cmd="powershell.exe", timeout=5),
        FileNotFoundError("powershell.exe introuvable"),
        subprocess.CalledProcessError(1, "powershell.exe"),
        RuntimeError("panne simulée"),
    ],
)
def test_erreurs_donnent_inconnu(exception):
    assert etat_chiffrement_disque(CHEMIN, executer=_leve(exception)) is EtatChiffrement.INCONNU


def test_commande_sans_droits_admin_et_delai_court():
    executer = _sortie("1")
    etat_chiffrement_disque(Path("d:/x"), executer=executer)
    (arguments, delai_s), = executer.appels
    assert arguments[0] == "powershell.exe" and "-NoProfile" in arguments
    assert "NameSpace('D:')" in arguments[-1]
    assert "System.Volume.BitLockerProtection" in arguments[-1]
    assert delai_s <= 10


def test_hors_windows_inconnu_sans_lancer_powershell(monkeypatch):
    monkeypatch.setattr(disque, "_est_windows", lambda: False)
    executer = _sortie("1")
    assert etat_chiffrement_disque(CHEMIN, executer=executer) is EtatChiffrement.INCONNU
    assert executer.appels == []


def test_chemin_reseau_inconnu_sans_lancer_powershell():
    executer = _sortie("1")
    assert etat_chiffrement_disque(Path(r"\\serveur\partage\x"), executer=executer) is EtatChiffrement.INCONNU
    assert executer.appels == []


def test_lettre_invalide_refusee_dans_le_script():
    with pytest.raises(ValueError):
        commande_bitlocker("C:'); Remove-Item x; ('")


def test_avertissements():
    assert avertissement_disque(CHEMIN, executer=_sortie("1")) is None
    assert "n'est pas chiffré" in avertissement_disque(CHEMIN, executer=_sortie("2"))
    assert "Impossible de vérifier" in avertissement_disque(CHEMIN, executer=_sortie(""))


# --- Dossiers Google Drive (D96) ----------------------------------------------


def test_dossiers_google_drive_detectes_sans_rien_parcourir(tmp_path):
    lecteur_g = tmp_path / "G"
    (lecteur_g / "Mon Drive").mkdir(parents=True)
    (lecteur_g / "Autres ordinateurs").mkdir()
    lecteur_e = tmp_path / "E"
    (lecteur_e / "Photos" / "Mon Drive").mkdir(parents=True)  # trop profond : ignoré
    personnel = tmp_path / "utilisateur"
    (personnel / "My Drive").mkdir(parents=True)
    trouves = disque.dossiers_google_drive(lecteurs=[str(lecteur_g), str(lecteur_e)],
                                           dossier_personnel=personnel)
    assert trouves == [lecteur_g / "Mon Drive", personnel / "My Drive"]


def test_aucun_google_drive(tmp_path):
    assert disque.dossiers_google_drive(lecteurs=[str(tmp_path)], dossier_personnel=tmp_path) == []


def test_lecteurs_fixes_seulement_hors_windows_vide(monkeypatch):
    monkeypatch.setattr(disque, "_est_windows", lambda: False)
    assert disque._lecteurs_fixes() == []


@pytest.mark.parametrize(
    ("chemin", "attendu"),
    [
        ("G:/Mon Drive/Sauvegardes", True),
        ("C:/Users/x/My Drive", True),
        ("G:/Drive partagés/Cabinet/Sauvegardes", True),
        ("G:/Shared drives/Cabinet", True),
        ("E:/Sauvegardes", False),
        ("C:/Users/x/Documents/Drive", False),
    ],
)
def test_est_dans_google_drive(chemin, attendu):
    assert disque.est_dans_google_drive(Path(chemin)) is attendu
