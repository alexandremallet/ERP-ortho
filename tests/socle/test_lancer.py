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
    cmd = lancer.commande_fenetre(r"C:\Edge\msedge.exe", "http://127.0.0.1:8765/", Path("P"))
    assert cmd[0] == r"C:\Edge\msedge.exe"
    assert "--app=http://127.0.0.1:8765/" in cmd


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
