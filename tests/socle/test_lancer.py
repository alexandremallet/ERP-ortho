"""Commande `lancer` : écoute sur la boucle locale uniquement (brief §10)."""
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.socle.management.commands import lancer


def test_arguments_lient_la_boucle_locale(settings):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    settings.PORT_ECOUTE = 8765
    arguments = lancer.arguments_serveur()
    assert arguments["host"] == "127.0.0.1"
    assert arguments["port"] == 8765
    assert arguments["ipv6"] is False
    assert lancer.url_application(arguments) == "http://127.0.0.1:8765/"


@pytest.mark.parametrize("adresse", ["0.0.0.0", "192.168.1.10", "::", "localhost", "", "exemple.invalid"])
def test_autre_adresse_refusee(settings, adresse):
    settings.ADRESSE_ECOUTE = adresse
    with pytest.raises(CommandError):
        lancer.arguments_serveur()


def test_port_hors_limites_refuse():
    with pytest.raises(CommandError):
        lancer.arguments_serveur(80)


def test_l_adresse_n_est_pas_une_option():
    parser = lancer.Command().create_parser("manage.py", "lancer")
    options = {o for action in parser._actions for o in action.option_strings}
    assert not any(o in options for o in ("--adresse", "--host", "--bind", "--listen"))
    with pytest.raises(CommandError):
        call_command("lancer", "--host", "0.0.0.0")


def test_commande_fenetre_applicative():
    cmd = lancer.commande_fenetre(r"C:\Chrome\chrome.exe", "http://127.0.0.1:8765/", Path("P"))
    assert cmd[0] == r"C:\Chrome\chrome.exe"
    assert "--app=http://127.0.0.1:8765/" in cmd


class _ServeurFactice:
    """Petit serveur HTTP sur 127.0.0.1, port libre, qui répond `corps` à toute requête."""

    def __init__(self, corps: bytes, type_contenu="application/json"):
        import http.server
        import threading

        class Gestionnaire(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                Gestionnaire.chemins.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", type_contenu)
                self.end_headers()
                self.wfile.write(corps)

            def log_message(self, *args):
                pass

        Gestionnaire.chemins = []
        self.gestionnaire = Gestionnaire
        self.serveur = http.server.HTTPServer(("127.0.0.1", 0), Gestionnaire)
        self.port = self.serveur.server_address[1]
        self.fil = threading.Thread(target=self.serveur.serve_forever, daemon=True)

    def __enter__(self):
        self.fil.start()
        return self

    def __exit__(self, *exc):
        self.serveur.shutdown()
        self.serveur.server_close()


def _sans_effet(monkeypatch, appels):
    monkeypatch.setattr(lancer, "appliquer_migrations", lambda: appels.append("migrate"))
    monkeypatch.setattr(lancer, "servir", lambda a: appels.append("servir"))
    monkeypatch.setattr(lancer, "ouvrir_fenetre", lambda url: appels.append(("fenetre", url)))
    monkeypatch.setattr(lancer, "demarrer_entretien", lambda: appels.append("entretien"))
    monkeypatch.setattr(lancer, "arreter_entretien", lambda: appels.append("arret_entretien"))


def test_deja_lancee_ouvre_seulement_la_fenetre(monkeypatch, settings):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    appels = []
    _sans_effet(monkeypatch, appels)
    with _ServeurFactice(b'{"application": "ortho-gestion", "etat": "ok"}') as serveur:
        call_command("lancer", "--port", str(serveur.port))
        assert serveur.gestionnaire.chemins == ["/sante/"]
    assert appels == [("fenetre", f"http://127.0.0.1:{serveur.port}/")]


@pytest.mark.parametrize("corps,type_contenu", [
    (b"<html>Autre programme</html>", "text/html"),
    (b'{"application": "autre"}', "application/json"),
    (b"\xff\xfe pas du json", "application/json"),
])
def test_port_pris_par_un_autre_programme(monkeypatch, settings, corps, type_contenu):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    appels = []
    _sans_effet(monkeypatch, appels)
    with _ServeurFactice(corps, type_contenu) as serveur:
        with pytest.raises(CommandError) as erreur:
            call_command("lancer", "--port", str(serveur.port))
    assert erreur.value.returncode == lancer.CODE_PORT_PRIS
    message = str(erreur.value)
    assert f"port {serveur.port}" in message and "ORTHO_PORT" in message
    assert appels == []  # ni fenêtre sur le mauvais programme, ni serveur, ni migration


def test_sonde_sans_mandataire(monkeypatch, settings):
    """Un proxy système ne doit pas s'interposer entre `lancer` et la boucle locale."""
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    with _ServeurFactice(b'{"application": "ortho-gestion"}') as serveur:
        assert lancer.est_cette_application({"host": "127.0.0.1", "port": serveur.port})


def test_sonde_rien_n_ecoute():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert not lancer.est_cette_application({"host": "127.0.0.1", "port": port}, delai_s=0.5)


@pytest.mark.django_db
def test_la_sonde_de_l_application_est_reconnue(client, monkeypatch):
    """La réponse réelle de /sante/ est bien celle que `lancer` attend."""
    import json

    from apps.socle.middleware import IDENTIFIANT_APPLICATION

    donnees = json.loads(client.get("/sante/").content)
    assert donnees["application"] == IDENTIFIANT_APPLICATION


def test_handle_migre_puis_sert_sans_navigateur(monkeypatch, settings):
    settings.ADRESSE_ECOUTE = "127.0.0.1"
    appels = []
    monkeypatch.setattr(lancer, "deja_en_service", lambda a: False)
    monkeypatch.setattr(lancer, "appliquer_migrations", lambda: appels.append("migrate"))
    monkeypatch.setattr(lancer, "servir", lambda a: appels.append(("servir", a["host"], a["port"])))
    monkeypatch.setattr(lancer, "ouvrir_fenetre", lambda url: appels.append("fenetre"))
    # Aucun vrai planificateur d'entretien dans ce test (voir tests/socle/test_entretien.py).
    monkeypatch.setattr(lancer, "demarrer_entretien", lambda: appels.append("entretien"))
    monkeypatch.setattr(lancer, "arreter_entretien", lambda: appels.append("arret_entretien"))
    call_command("lancer", "--sans-navigateur", "--port", "8799")
    assert appels == ["migrate", "entretien", ("servir", "127.0.0.1", 8799), "arret_entretien"]


def test_chrome_avant_edge(tmp_path, monkeypatch):
    """Chrome d'abord (décision du 13/11/2026), Edge en repli."""
    environ = {"ProgramFiles": str(tmp_path / "pf"), "ProgramFiles(x86)": str(tmp_path / "pf86"),
               "LOCALAPPDATA": str(tmp_path / "local")}
    candidats = lancer.candidats_navigateur(environ)
    noms = [c.name for c in candidats]
    assert noms.index("chrome.exe") < noms.index("msedge.exe")
    assert noms[:3] == ["chrome.exe"] * 3
    monkeypatch.setattr(lancer, "candidats_navigateur", lambda environ=None: candidats)
    monkeypatch.setattr(lancer.shutil, "which", lambda nom: None)
    edge = tmp_path / "pf86" / "Microsoft/Edge/Application/msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.write_bytes(b"")
    assert lancer.trouver_navigateur() == str(edge)  # repli sur Edge
    chrome = tmp_path / "local" / "Google/Chrome/Application/chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_bytes(b"")
    assert lancer.trouver_navigateur() == str(chrome)  # Chrome préféré dès qu'il existe
