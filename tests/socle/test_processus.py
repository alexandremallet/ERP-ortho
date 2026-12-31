"""Reconnaissance et arrêt du serveur et du Chrome de l'application (D98, D99).

Tout ce qui touche au système est remplacé par des faux : aucun processus réel n'est
arrêté ici (voir test_relance_reelle.py pour l'essai réel, limité aux processus que ce
test lance lui-même)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from apps.socle.management.commands import _processus as P

MANAGE = Path(r"C:\Logiciel fictif\application\manage.py")
PYTHON = r"C:\Logiciel fictif\environnement\Scripts\python.exe"
CREATION = 134_000_000_000_000_000


def _releve(*processus, ecoute=()):
    return P.Releve(tuple(processus), tuple(ecoute))


def _info(pid, ligne, creation=CREATION, nom="python.exe"):
    return P.InfoProcessus(pid=pid, nom=nom, ligne=ligne, creation=creation)


# --- Lignes de commande ------------------------------------------------------------------

@pytest.mark.parametrize("ligne,attendu", [
    (f'"{PYTHON}" "{MANAGE}" lancer', True),
    (f'"{PYTHON}" "{MANAGE}" lancer --port 8766 --sans-navigateur', True),
    (f'"{PYTHON}" manage.py lancer --sans-navigateur', True),
    (f'"{PYTHON}" "{MANAGE}" relancer', False),
    (f'"{PYTHON}" "{MANAGE}" runserver', False),
    (f'"{PYTHON}" -m pytest -k lancer', False),
    (f'"{PYTHON}" "C:\\autre\\lancer.py"', False),
    ("", False),
])
def test_ligne_est_lancer(ligne, attendu):
    assert P.ligne_est_lancer(ligne) is attendu


def test_ligne_est_lancer_avec_ce_manage_seulement():
    assert P.ligne_est_lancer(f'"{PYTHON}" "{MANAGE}" lancer', MANAGE)
    assert not P.ligne_est_lancer(f'"{PYTHON}" "C:\\Autre copie\\manage.py" lancer', MANAGE)
    assert not P.ligne_est_lancer(f'"{PYTHON}" manage.py lancer', MANAGE)  # chemin inconnu


PROFIL = Path(r"C:\Users\fictif\AppData\Local\OrthoGestion\navigateur")


@pytest.mark.parametrize("ligne,attendu", [
    (rf'"chrome.exe" --app=http://127.0.0.1:8765/ --user-data-dir={PROFIL} --start-maximized', True),
    (rf'"chrome.exe" "--user-data-dir={PROFIL}" --type=renderer', True),
    (rf'"chrome.exe" --type=crashpad-handler "--database={PROFIL}\Crashpad"', True),
    (rf'"chrome.exe" --user-data-dir={str(PROFIL).upper()}', True),  # Windows : casse indifférente
    (rf'"chrome.exe" --user-data-dir={PROFIL}2', False),            # dossier voisin
    (rf'"chrome.exe" --user-data-dir={PROFIL}-perso', False),
    (r'"C:\Program Files\Google\Chrome\Application\chrome.exe"', False),  # Chrome personnel
    (r'"chrome.exe" --type=renderer --lang=fr', False),
    ("", False),
])
def test_ligne_utilise_profil(ligne, attendu):
    assert P.ligne_utilise_profil(ligne, PROFIL) is attendu


# --- Témoin --------------------------------------------------------------------------------

def test_temoin_ecrit_relu_et_efface_seulement_avec_son_jeton(tmp_path):
    temoin = P.ecrire_temoin(tmp_path, 8765, pid=4242, creation=CREATION)
    assert P.lire_temoin(tmp_path) == temoin
    contenu = json.loads(P.chemin_temoin(tmp_path).read_text(encoding="utf-8"))
    assert set(contenu) == {"pid", "creation", "port", "jeton", "demarre_le"}  # rien d'autre
    P.effacer_temoin(tmp_path, "jeton d'un autre serveur")
    assert P.chemin_temoin(tmp_path).is_file()
    P.effacer_temoin(tmp_path, temoin.jeton)
    assert not P.chemin_temoin(tmp_path).exists()


def test_temoin_illisible_vaut_absent(tmp_path):
    P.chemin_temoin(tmp_path).parent.mkdir(parents=True)
    P.chemin_temoin(tmp_path).write_text("{abîmé", encoding="utf-8")
    assert P.lire_temoin(tmp_path) is None


def test_pas_de_temoin_sans_date_de_creation(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "creation_processus_courant", lambda: None)
    assert P.ecrire_temoin(tmp_path, 8765) is None
    assert not P.chemin_temoin(tmp_path).exists()


@pytest.mark.skipif(os.name != "nt", reason="date de création Windows")
def test_creation_du_processus_courant_est_coherente():
    creation = P.creation_processus_courant()
    assert creation and P.processus_vivant(os.getpid(), creation)
    assert not P.processus_vivant(os.getpid(), creation - 10 * P.SECONDE_FILETIME)


# --- Reconnaître le serveur --------------------------------------------------------------

def _identifier(tmp_path, releve, port=8765):
    appels = []

    def interroger(**kw):
        appels.append(kw)
        return releve

    return P.identifier_serveur(tmp_path, port, MANAGE, interroger=interroger), appels


def test_serveur_reconnu_par_son_temoin(tmp_path):
    P.ecrire_temoin(tmp_path, 8765, pid=4242, creation=CREATION)
    serveur = _info(4242, f'"{PYTHON}" "{MANAGE}" lancer')
    diag, appels = _identifier(tmp_path, _releve(serveur, ecoute=[4242]))
    assert diag.serveur == serveur and not diag.etranger
    assert appels == [{"pids": [4242], "port": 8765}]


def test_numero_reattribue_n_est_pas_notre_serveur(tmp_path):
    """Même numéro, mais processus créé à une autre date : ce n'est plus le nôtre."""
    P.ecrire_temoin(tmp_path, 8765, pid=4242, creation=CREATION)
    autre = _info(4242, f'"{PYTHON}" "{MANAGE}" lancer', creation=CREATION + 3600 * P.SECONDE_FILETIME)
    diag, _ = _identifier(tmp_path, _releve(autre, ecoute=[4242]))
    assert diag.serveur is None and diag.etranger


def test_bonne_date_mais_autre_programme_n_est_pas_notre_serveur(tmp_path):
    P.ecrire_temoin(tmp_path, 8765, pid=4242, creation=CREATION)
    etranger = _info(4242, '"C:\\Programmes\\Autre\\serveur.exe" --port 8765', nom="serveur.exe")
    diag, _ = _identifier(tmp_path, _releve(etranger, ecoute=[4242]))
    assert diag.serveur is None and diag.etranger


def test_port_tenu_par_un_autre_que_notre_serveur(tmp_path):
    P.ecrire_temoin(tmp_path, 8765, pid=4242, creation=CREATION)
    notre = _info(4242, f'"{PYTHON}" "{MANAGE}" lancer')
    autre = _info(999, '"C:\\Programmes\\Autre\\serveur.exe"', nom="serveur.exe")
    diag, _ = _identifier(tmp_path, _releve(notre, autre, ecoute=[999]))
    assert diag.serveur == notre and diag.etranger


def test_sans_temoin_reconnu_seulement_par_le_port_et_ce_manage(tmp_path):
    """Serveur d'une ancienne version (pas de témoin)."""
    notre = _info(4242, f'"{PYTHON}" "{MANAGE}" lancer')
    diag, _ = _identifier(tmp_path, _releve(notre, ecoute=[4242]))
    assert diag.serveur == notre and not diag.etranger
    copie = _info(4242, f'"{PYTHON}" "D:\\Autre copie\\manage.py" lancer')
    diag, _ = _identifier(tmp_path, _releve(copie, ecoute=[4242]))
    assert diag.serveur is None and diag.etranger
    # Un serveur qui n'écoute pas ce port n'est pas visé sans témoin.
    diag, _ = _identifier(tmp_path, _releve(notre, ecoute=[]))
    assert diag.serveur is None and not diag.etranger


# --- Arrêter le serveur --------------------------------------------------------------------

class _Faux:
    def __init__(self, s_arrete_apres_demande=True, s_arrete_de_force=True):
        self.vivant_ = True
        self.demande_lue = False
        self.s_arrete_apres_demande = s_arrete_apres_demande
        self.s_arrete_de_force = s_arrete_de_force
        self.forces = []
        self.dossier = None

    def vivant(self, pid, creation):
        demande = P.chemin_demande_arret(self.dossier)
        if self.s_arrete_apres_demande and demande.is_file():
            self.demande_lue = True
            self.vivant_ = False
        return self.vivant_

    def terminer(self, pid, creation):
        self.forces.append((pid, creation))
        if self.s_arrete_de_force:
            self.vivant_ = False
        return True


def _diag(dossier):
    temoin = P.ecrire_temoin(dossier, 8765, pid=4242, creation=CREATION)
    return P.Diagnostic(temoin, _info(4242, f'"{PYTHON}" "{MANAGE}" lancer'), (4242,))


def _arreter(dossier, faux, **kw):
    faux.dossier = dossier
    return P.arreter_serveur(dossier, _diag(dossier), vivant=faux.vivant,
                             terminer=faux.terminer, pause=lambda s: None,
                             delai_propre_s=kw.get("delai", 0.2), delai_force_s=0.2)


def test_arret_propre_par_demande_portant_le_jeton(tmp_path):
    faux = _Faux()
    assert _arreter(tmp_path, faux) == "propre"
    assert faux.demande_lue and faux.forces == []
    assert not P.chemin_demande_arret(tmp_path).exists()
    assert not P.chemin_temoin(tmp_path).exists()


def test_arret_force_apres_le_delai(tmp_path):
    faux = _Faux(s_arrete_apres_demande=False)
    assert _arreter(tmp_path, faux) == "force"
    assert faux.forces == [(4242, CREATION)]  # numéro ET date de création transmis
    assert not P.chemin_temoin(tmp_path).exists()


def test_arret_impossible(tmp_path):
    faux = _Faux(s_arrete_apres_demande=False, s_arrete_de_force=False)
    assert _arreter(tmp_path, faux) == "echec"
    assert P.chemin_temoin(tmp_path).exists()  # rien n'est effacé tant qu'il tourne


def test_sans_serveur_rien_a_arreter(tmp_path):
    diag = P.Diagnostic(None, None, ())
    assert P.arreter_serveur(tmp_path, diag, vivant=lambda *a: pytest.fail("appel"),
                             terminer=lambda *a: pytest.fail("appel")) == "propre"


def test_terminer_refuse_sans_date_de_creation():
    assert P.terminer_processus(4242, None) is False


@pytest.mark.skipif(os.name != "nt", reason="processus Windows")
def test_terminer_refuse_un_processus_de_date_differente():
    """Le processus de ce test, avec une fausse date de création : refus, il vit."""
    vraie = P.creation_processus_courant()
    assert P.terminer_processus(os.getpid(), vraie + 60 * P.SECONDE_FILETIME) is False
    assert P.processus_vivant(os.getpid(), vraie)


# --- Surveillance de la demande d'arrêt (côté serveur) -----------------------------------

def test_surveillance_n_obeit_qu_a_son_jeton(tmp_path):
    actions = []
    s = P.SurveillanceArret(tmp_path, "bon-jeton", action=lambda: actions.append("arret"))
    assert not s.verifier()
    P.chemin_demande_arret(tmp_path).parent.mkdir(parents=True)
    P.chemin_demande_arret(tmp_path).write_text("jeton-perime", encoding="utf-8")
    assert not s.verifier() and actions == []
    P.chemin_demande_arret(tmp_path).write_text("bon-jeton\n", encoding="utf-8")
    assert s.verifier() and actions == ["arret"] and s.declenchee
    assert not P.chemin_demande_arret(tmp_path).exists()


def test_surveillance_en_fil(tmp_path):
    import threading

    evenement = threading.Event()
    s = P.SurveillanceArret(tmp_path, "j", action=evenement.set, intervalle_s=0.05).demarrer()
    try:
        P.chemin_demande_arret(tmp_path).parent.mkdir(parents=True, exist_ok=True)
        P.chemin_demande_arret(tmp_path).write_text("j", encoding="utf-8")
        assert evenement.wait(5)
    finally:
        s.arreter()


# --- Chrome du profil dédié ----------------------------------------------------------------

class _Chrome:
    """Faux système : des processus Chrome (du profil et personnels) et leurs fenêtres."""

    def __init__(self, du_profil=(), personnels=(), fenetres=(), apparait=True):
        self.du_profil = {p.pid: p for p in du_profil}
        self.personnels = {p.pid: p for p in personnels}
        self.fen = list(fenetres)
        self.apparait = apparait
        self.fermees, self.terminees, self.agrandies, self.lances = [], [], [], []

    def interroger(self, **kw):
        assert kw == {"noms": P.NOMS_NAVIGATEURS}
        return _releve(*self.du_profil.values(), *self.personnels.values())

    def fenetres(self, pids):
        return [f for f in self.fen if pids is None or f.pid in set(pids)]

    def vivant(self, pid, creation):
        return pid in self.du_profil or pid in self.personnels

    def terminer(self, pid, creation):
        assert pid not in self.personnels, "Chrome personnel visé !"
        self.terminees.append(pid)
        self.du_profil.pop(pid, None)
        self.fen = [f for f in self.fen if f.pid != pid]
        return True

    def fermer(self, hwnd):
        self.fermees.append(hwnd)
        pids = {f.pid for f in self.fen if f.hwnd == hwnd}
        for pid in pids:
            self.du_profil.pop(pid, None)
        self.fen = [f for f in self.fen if f.hwnd != hwnd]

    def lancer(self, commande):
        self.lances.append(commande)
        if self.apparait:
            pid = 7000 + len(self.lances)
            self.du_profil[pid] = _info(pid, f"chrome.exe --user-data-dir={PROFIL}", nom="chrome.exe")
            self.fen.append(P.Fenetre(hwnd=pid * 10, pid=pid, titre="Gestion orthophonique",
                                      agrandie=False, figee=False))

    def systeme(self):
        return P.Systeme(interroger=self.interroger, fenetres=self.fenetres,
                         agrandir=self.agrandies.append, fermer=self.fermer,
                         vivant=self.vivant, terminer=self.terminer, lancer=self.lancer,
                         pause=lambda s: None)


def _chrome(pid, profil=True):
    ligne = f"chrome.exe --user-data-dir={PROFIL}" if profil else "chrome.exe --lang=fr"
    return _info(pid, ligne, nom="chrome.exe")


def test_fermeture_propre_du_seul_profil_dedie():
    faux = _Chrome(du_profil=[_chrome(1)], personnels=[_chrome(2, profil=False)],
                   fenetres=[P.Fenetre(10, 1, "Gestion orthophonique", True, False),
                             P.Fenetre(20, 2, "Ma messagerie", True, False)])
    assert P.fermer_navigateur_du_profil(PROFIL, systeme=faux.systeme()) == 1
    assert faux.fermees == [10] and faux.terminees == []
    assert 2 in faux.personnels and [f.hwnd for f in faux.fen] == [20]


def test_fenetre_figee_fermee_de_force():
    faux = _Chrome(du_profil=[_chrome(1), _chrome(3)], personnels=[_chrome(2, profil=False)],
                   fenetres=[P.Fenetre(10, 1, "Gestion orthophonique", True, True)])
    P.fermer_navigateur_du_profil(PROFIL, systeme=faux.systeme())
    assert faux.fermees == [] and sorted(faux.terminees) == [1, 3]
    assert 2 in faux.personnels


def test_ouverture_verifiee_et_agrandie():
    faux = _Chrome(personnels=[_chrome(2, profil=False)],
                   fenetres=[P.Fenetre(20, 2, "Ma messagerie", False, False)])
    assert P.ouvrir_fenetre_verifiee(["chrome", "--app=x"], PROFIL, systeme=faux.systeme(),
                                     delai_s=1)
    assert faux.lances == [["chrome", "--app=x"]]
    assert faux.agrandies == [70010]  # la nouvelle fenêtre, pas celle de la messagerie


def test_chrome_du_profil_reste_sans_fenetre_ferme_avant_ouverture():
    """Hypothèse du blocage du 22/11 : un Chrome du profil survit sans fenêtre ; la
    nouvelle fenêtre lui serait confiée et n'apparaîtrait jamais."""
    faux = _Chrome(du_profil=[_chrome(1)], personnels=[_chrome(2, profil=False)])
    assert P.ouvrir_fenetre_verifiee(["chrome"], PROFIL, systeme=faux.systeme(), delai_s=1)
    assert faux.terminees == [1] and len(faux.lances) == 1


def test_fenetre_qui_n_apparait_pas_une_seconde_tentative_puis_echec():
    faux = _Chrome(apparait=False)
    assert not P.ouvrir_fenetre_verifiee(["chrome"], PROFIL, systeme=faux.systeme(),
                                         delai_s=0.1)
    assert len(faux.lances) == 2


def test_interrogation_illisible_ne_touche_a_rien():
    def illisible(**kw):
        raise P.ProcessusIllisibles("essai")

    s = P.Systeme(interroger=illisible, terminer=lambda *a: pytest.fail("arrêt"),
                  fermer=lambda *a: pytest.fail("fermeture"))
    with pytest.raises(P.ProcessusIllisibles):
        P.fermer_navigateur_du_profil(PROFIL, systeme=s)


@pytest.mark.skipif(os.name != "nt", reason="PowerShell")
def test_lecture_reelle_des_processus_accents_compris():
    """Lecture réelle par PowerShell : ce processus de test y figure, avec sa vraie
    ligne de commande et sa date de création."""
    releve = P.interroger_windows(pids=[os.getpid()])
    moi = [p for p in releve.processus if p.pid == os.getpid()]
    assert moi and abs(moi[0].creation - P.creation_processus_courant()) <= P.TOLERANCE_CREATION
    assert "pytest" in moi[0].ligne
