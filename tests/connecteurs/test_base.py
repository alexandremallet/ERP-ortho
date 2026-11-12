"""Interfaces des connecteurs : objets sortants gelés, adresse postale, aucun Django."""
import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from connecteurs.base import (
    AdressePostale,
    ConnecteurCourrier,
    ConnecteurMessagerie,
    ConnecteurSms,
    CourrierSortant,
    MessageSortant,
)
from connecteurs.simulation import CourrierSimule, MessagerieSimulee, SmsSimule

RACINE = Path(__file__).resolve().parents[2]


def test_base_et_simulation_n_importent_pas_django():
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import connecteurs.base, connecteurs.simulation; "
        "sys.exit(1 if any(m == 'django' or m.startswith('django.') for m in sys.modules) else 0)"
    )
    resultat = subprocess.run([sys.executable, "-I", "-c", code, str(RACINE)], capture_output=True)
    assert resultat.returncode == 0, resultat.stderr.decode(errors="replace")


def test_objets_sortants_geles():
    message = MessageSortant(canal="email", adresse="payeur@exemple.invalid", objet="o", corps="c")
    with pytest.raises(dataclasses.FrozenInstanceError):
        message.corps = "autre"


def test_canal_de_messagerie_controle():
    with pytest.raises(ValueError):
        MessageSortant(canal="sms", adresse="x", objet="", corps="")


def test_avis_de_reception_exige_un_recommande(tmp_path):
    adresse = AdressePostale("M. Fictif", ("1 rue Imaginaire",), "00000", "NULLEPART")
    with pytest.raises(ValueError):
        CourrierSortant(adresse=adresse, pdf=tmp_path / "x.pdf", avis_de_reception=True)


def test_adresse_postale_aller_retour():
    adresse = AdressePostale("Mme Aidante FICTIVE", ("Bâtiment B", "3 allée des Essais"),
                             "00100", "VILLE-TEST")
    assert AdressePostale.depuis_texte(adresse.en_texte()) == adresse


@pytest.mark.parametrize("texte", [
    "", "Mme Fictive\n00000 VILLE", "Mme Fictive\n1 rue X\nVILLE SANS CODE",
    "Mme Fictive\n1 rue X\n123 VILLE",
])
def test_adresse_postale_incomplete_refusee(texte):
    with pytest.raises(ValueError):
        AdressePostale.depuis_texte(texte)


def test_simulations_respectent_les_protocoles(tmp_path):
    assert isinstance(MessagerieSimulee(tmp_path), ConnecteurMessagerie)
    assert isinstance(CourrierSimule(tmp_path), ConnecteurCourrier)
    assert isinstance(SmsSimule(tmp_path), ConnecteurSms)
