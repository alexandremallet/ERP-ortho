"""Mise à jour automatique (D140) : lecture de GitHub simulée, jamais de réseau."""
import hashlib
import io
import json
import urllib.request
import zipfile

import pytest
from django.urls import reverse

from apps.sauvegarde.coffre import CoffreMemoire
from apps.socle import mise_a_jour as maj
from apps.socle.management.commands import lancer

ANCIENNE, NOUVELLE = "20261201-aaaaaaa", "20261231-bbbbbbb"


def archive(version=NOUVELLE, extra=None) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        z.writestr("VERSION.txt", f"\ufeffPaquet\r\nVersion : {version}\r\n")
        z.writestr("application/manage.py", "")
        z.writestr("application/deploiement/mettre-a-jour.ps1", "")
        for nom, contenu in (extra or {}).items():
            z.writestr(nom, contenu)
    return tampon.getvalue()


def reponse_github(octets, version=NOUVELLE, **paquet):
    return {"tag_name": f"v{version}", "body": "- Du neuf", "assets": [{
        "name": f"OrthoGestion-{version}.zip", "state": "uploaded", "size": len(octets),
        "digest": "sha256:" + hashlib.sha256(octets).hexdigest(),
        "url": "https://api.github.com/repos/x/y/releases/assets/1", **paquet}]}


@pytest.fixture
def installe(tmp_path, settings, monkeypatch):
    """Logiciel « installé » dans un dossier temporaire, GitHub et le coffre simulés."""
    application = tmp_path / "installe" / "application"
    application.mkdir(parents=True)
    (application.parent / "installation.json").write_text(
        json.dumps({"version": ANCIENNE, "port": 8765}), encoding="utf-8")
    settings.BASE_DIR = application
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DATA_DIR.mkdir()
    settings.MISE_A_JOUR_ACTIVE = True

    class Faux:
        octets = archive()
        annonce = None
        appels = []
        lances = []
        coffre = CoffreMemoire()

    Faux.appels, Faux.lances = [], []

    def ouvrir(url, accepte, jeton, delai_s):
        Faux.appels.append((url, jeton))
        if url.endswith("/releases/latest"):
            return io.BytesIO(json.dumps(Faux.annonce or reponse_github(Faux.octets)).encode())
        return io.BytesIO(Faux.octets)

    monkeypatch.setattr(maj, "_ouvrir", ouvrir)
    monkeypatch.setattr(maj, "coffre", lambda: Faux.coffre)
    monkeypatch.setattr(maj, "_demarrer_script", Faux.lances.append)
    return Faux


def installer_version(version):
    fichier = maj.dossier_installation() / "installation.json"
    fichier.write_text(json.dumps({"version": version, "port": 8765}), encoding="utf-8")


def test_poste_de_developpement_jamais_touche(settings):
    settings.MISE_A_JOUR_ACTIVE = True
    assert not maj.active() and maj.verifier() == "" and not maj.installer_a_l_ouverture()


def test_telecharge_puis_installe_une_seule_fois(installe):
    assert maj.verifier() == NOUVELLE
    assert maj.situation()["nouveautes"] == "- Du neuf"
    maj.verifier()
    assert sum("assets" in url for url, _ in installe.appels) == 1  # pas de second téléchargement
    assert maj.lancer_installation()
    commande = installe.lances[0]
    assert "-Automatique" in commande and "-SansQuestion" in commande
    assert commande[commande.index("-DossierDonnees") + 1].endswith("donnees")
    # L'installation a échoué (version inchangée) : pas de boucle au redémarrage.
    assert not maj.installer_a_l_ouverture() and len(installe.lances) == 1
    assert maj.situation()["echec"]
    assert maj.lancer_installation(reessayer=True) and len(installe.lances) == 2


def test_version_corrigee_installee_apres_un_echec(installe):
    maj.installer_a_l_ouverture()
    corrigee = "20270101-ccccccc"
    installe.octets = archive(corrigee)
    installe.annonce = reponse_github(installe.octets, corrigee)
    assert maj.installer_a_l_ouverture()
    assert corrigee in " ".join(installe.lances[-1])
    assert [p.name for p in (maj.dossier() / "paquets").iterdir()] == [corrigee]


def test_installee_puis_nettoyee(installe):
    maj.verifier()
    installer_version(NOUVELLE)
    assert maj.verifier() == "" and not maj.situation()["prete"]
    assert not list((maj.dossier() / "paquets").iterdir())


def test_jamais_de_version_plus_ancienne(installe):
    installer_version("20270105-ddddddd")
    assert maj.verifier() == "" and not maj.lancer_installation()


@pytest.mark.parametrize("change", [
    {"digest": "sha256:" + "0" * 64}, {"digest": None}, {"size": 5}, {"size": 10**12},
    {"name": "autre.zip"}, {"state": "starter"}])
def test_paquet_douteux_refuse(installe, change):
    installe.annonce = reponse_github(installe.octets, **change)
    assert maj.verifier() == "" and maj.lire_etat().erreur
    assert not maj.installer_a_l_ouverture()


@pytest.mark.parametrize("nom", ["../dehors.txt", "/abs.txt", "C:/x.txt", "a/../../b"])
def test_archive_qui_sort_du_dossier_refusee(installe, nom, tmp_path):
    installe.octets = archive(extra={nom: "x"})
    assert maj.verifier() == "" and "anormal" in maj.lire_etat().erreur
    assert not list(tmp_path.rglob("dehors.txt"))


def test_version_du_paquet_differente_refusee(installe):
    installe.octets = archive("20261231-fffffff")
    installe.annonce = reponse_github(installe.octets)
    assert maj.verifier() == ""


@pytest.mark.parametrize("etiquette", ["v../../x", "v1.0", ""])
def test_numero_de_version_invalide(installe, etiquette):
    installe.annonce = {**reponse_github(installe.octets), "tag_name": etiquette}
    assert maj.verifier() == ""


def test_hors_ligne_n_empeche_pas_d_ouvrir(installe, monkeypatch):
    def coupe(*a):
        raise maj.ErreurMiseAJour("hors_ligne", "Pas de connexion.")
    monkeypatch.setattr(maj, "_ouvrir", coupe)
    assert not maj.installer_a_l_ouverture()
    assert maj.lire_etat().erreur == "Pas de connexion."


def test_hors_ligne_installe_ce_qui_est_deja_telecharge(installe, monkeypatch):
    maj.verifier()
    monkeypatch.setattr(maj, "derniere_publication", lambda *a: (_ for _ in ()).throw(
        maj.ErreurMiseAJour("hors_ligne", "x")))
    assert maj.installer_a_l_ouverture()


def test_jeton_jamais_transmis_hors_de_l_api():
    requete = urllib.request.Request("https://api.github.com/a",
                                     headers={"Authorization": "Bearer secret"})
    redirige = maj._SansJetonAilleurs().redirect_request
    ailleurs = redirige(requete, None, 302, "", {}, "https://objects.githubusercontent.com/b")
    assert not ailleurs.has_header("Authorization")
    with pytest.raises(maj.ErreurMiseAJour):
        redirige(requete, None, 302, "", {}, "http://exemple.invalid/b")
    with pytest.raises(maj.ErreurMiseAJour):
        maj._ouvrir("https://exemple.invalid/b", "*/*", "secret", 1)


# --- Lancement ------------------------------------------------------------------------------


def test_lancer_installe_au_lieu_de_servir(monkeypatch):
    monkeypatch.setattr(lancer, "deja_en_service", lambda a: False)
    monkeypatch.setattr(lancer, "temoin_present", lambda: False)
    monkeypatch.setattr(maj, "installer_a_l_ouverture", lambda: True)
    monkeypatch.setattr(lancer, "servir", lambda a: pytest.fail("ne doit pas servir"))
    lancer.Command().handle()


@pytest.mark.parametrize("ouverte, attendu", [(False, 1), (True, 0)])
def test_double_clic_en_arriere_plan(installe, monkeypatch, ouverte, attendu):
    maj.verifier()
    arrets, fenetres = [], []
    monkeypatch.setattr(lancer, "deja_en_service", lambda a: True)
    monkeypatch.setattr(lancer, "repond", lambda a: "oui")
    monkeypatch.setattr(lancer, "fenetre_ouverte", lambda: ouverte)
    monkeypatch.setattr(lancer, "identifier", lambda a: lancer._processus.Diagnostic(
        None, object(), ()))
    monkeypatch.setattr(lancer, "arreter_serveur", lambda d, s: arrets.append(1) or "propre")
    monkeypatch.setattr(lancer, "ouvrir_fenetre", lambda url: fenetres.append(url) or True)
    lancer.Command().handle()
    assert len(installe.lances) == len(arrets) == attendu
    assert len(fenetres) == 1 - attendu


# --- Écran ----------------------------------------------------------------------------------


@pytest.fixture
def connecte(client, utilisateur, db):
    client.force_login(utilisateur)
    return client


def test_ecran_bandeau_et_installation(installe, connecte, monkeypatch):
    accueil = connecte.get(reverse("socle:accueil")).content.decode()
    assert "bandeau-mise-a-jour" not in accueil
    maj.verifier()
    assert "Installer maintenant" in connecte.get(reverse("socle:accueil")).content.decode()
    page = connecte.get(reverse("socle:mise_a_jour")).content.decode()
    assert NOUVELLE in page and "Du neuf" in page
    arrets = []
    monkeypatch.setattr(lancer, "arreter_pour_mise_a_jour", lambda: arrets.append(1))
    assert connecte.get(reverse("socle:mise_a_jour_installer")).status_code == 405
    page = connecte.post(reverse("socle:mise_a_jour_installer")).content.decode()
    assert "Mise à jour en cours" in page and arrets == [1] and len(installe.lances) == 1


def test_cle_rangee_dans_le_coffre_jamais_affichee(installe, connecte):
    cle = "github_pat_FICTIF123"
    connecte.post(reverse("socle:mise_a_jour_cle"), {"cle": cle})
    assert installe.coffre.lire(maj.NOM_JETON) == cle
    page = connecte.get(reverse("socle:mise_a_jour")).content.decode()
    assert "enregistrée" in page and cle not in page
    maj.verifier()
    assert installe.appels[-1][1] == cle
    connecte.post(reverse("socle:mise_a_jour_cle"), {"cle": "a b\r\nX: 1"})
    assert installe.coffre.lire(maj.NOM_JETON) == cle
    connecte.post(reverse("socle:mise_a_jour_cle"), {"retirer": "1"})
    assert installe.coffre.lire(maj.NOM_JETON) is None
