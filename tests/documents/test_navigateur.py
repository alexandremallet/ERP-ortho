from pathlib import Path

from apps.documents.navigateur import VARIABLE, trouver_navigateur

PF86 = r"C:\PF86"
PF = r"C:\PF"
ENV = {"ProgramFiles(x86)": PF86, "ProgramFiles": PF, "LOCALAPPDATA": r"C:\Users\essai\AppData\Local"}

EDGE_86 = Path(PF86) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
EDGE = Path(PF) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
CHROME = Path(PF) / "Google" / "Chrome" / "Application" / "chrome.exe"
CHROME_UTILISATEUR = Path(ENV["LOCALAPPDATA"]) / "Google" / "Chrome" / "Application" / "chrome.exe"


def _presents(*chemins):
    presents = {Path(c) for c in chemins}
    return lambda chemin: Path(chemin) in presents


def test_variable_d_environnement_prioritaire():
    perso = r"D:\Outils\chromium\chrome.exe"
    env = dict(ENV, **{VARIABLE: perso})
    assert trouver_navigateur(environ=env, est_fichier=_presents(perso, EDGE_86)) == Path(perso)


def test_variable_invalide_ne_se_replie_pas():
    env = dict(ENV, **{VARIABLE: r"D:\absent\chrome.exe"})
    assert trouver_navigateur(environ=env, est_fichier=_presents(EDGE_86, CHROME)) is None


def test_edge_x86_puis_edge_puis_chrome():
    assert trouver_navigateur(environ=ENV, est_fichier=_presents(EDGE_86, EDGE, CHROME)) == EDGE_86
    assert trouver_navigateur(environ=ENV, est_fichier=_presents(EDGE, CHROME)) == EDGE
    assert trouver_navigateur(environ=ENV, est_fichier=_presents(CHROME)) == CHROME
    assert trouver_navigateur(environ=ENV, est_fichier=_presents(CHROME_UTILISATEUR)) == CHROME_UTILISATEUR


def test_aucun_navigateur():
    assert trouver_navigateur(environ=ENV, est_fichier=_presents()) is None


def test_chemins_par_defaut_sans_variables():
    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    assert trouver_navigateur(environ={}, est_fichier=_presents(edge)) == edge
