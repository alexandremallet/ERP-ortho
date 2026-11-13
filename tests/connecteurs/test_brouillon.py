"""Brouillon dans le logiciel de messagerie : .eml relisible, X-Unsent, lanceur simulé."""
import hashlib
from email import message_from_bytes, policy

import pytest

from connecteurs.base import ErreurConnecteur, MessageSortant
from connecteurs.brouillon import (
    DETAIL_BROUILLON,
    DETAIL_BROUILLON_NON_OUVERT,
    MessagerieBrouillon,
    nom_de_fichier,
)

PDF = b"%PDF-1.4\n% fictif\n" + bytes(range(256)) + b"\n%%EOF\n"


@pytest.fixture
def pdf(tmp_path):
    chemin = tmp_path / "piece.pdf"
    chemin.write_bytes(PDF)
    return chemin


def _message(pdf, **autres):
    valeurs = dict(canal="email", adresse="payeur.fictif@exemple.invalid",
                   objet="FICTIF Alice – F-0001", corps="Montant : 35,35 €.",
                   pieces=(("Facture FICTIF Alice.pdf", pdf),), reference="envoi-7")
    valeurs.update(autres)
    return MessageSortant(**valeurs)


def test_brouillon_eml_complet(tmp_path, pdf):
    lances = []
    connecteur = MessagerieBrouillon(tmp_path / "brouillons", expediteur_adresse=
                                     "cabinet@exemple.invalid", expediteur_nom="Cabinet fictif",
                                     lanceur=lances.append)
    resultat = connecteur.envoyer(_message(pdf))
    assert resultat.simule is False and resultat.detail == DETAIL_BROUILLON
    fichier = tmp_path / "brouillons" / "envoi-7.eml"
    assert lances == [fichier]
    assert "FICTIF" not in fichier.name and "Alice" not in fichier.name
    courriel = message_from_bytes(fichier.read_bytes(), policy=policy.default)
    assert courriel["X-Unsent"] == "1"
    assert courriel["To"] == "payeur.fictif@exemple.invalid"
    assert courriel["Subject"] == "FICTIF Alice – F-0001"
    assert courriel["Message-ID"] == resultat.identifiant_externe
    assert courriel.get_body(("plain",)).get_content().strip() == "Montant : 35,35 €."
    (jointe,) = courriel.iter_attachments()
    assert jointe.get_filename() == "Facture FICTIF Alice.pdf"
    assert hashlib.sha256(jointe.get_content()).digest() == hashlib.sha256(PDF).digest()
    assert not list((tmp_path / "brouillons").glob("*.partiel"))


def test_lanceur_en_echec_le_brouillon_reste(tmp_path, pdf):
    def echec(chemin):
        raise OSError("aucune application associée")

    connecteur = MessagerieBrouillon(tmp_path, expediteur_adresse="cabinet@exemple.invalid",
                                     lanceur=echec)
    resultat = connecteur.envoyer(_message(pdf))
    assert resultat.detail == DETAIL_BROUILLON_NON_OUVERT
    assert (tmp_path / "envoi-7.eml").is_file()


def test_rouvrir(tmp_path, pdf):
    lances = []
    connecteur = MessagerieBrouillon(tmp_path, expediteur_adresse="cabinet@exemple.invalid",
                                     lanceur=lances.append)
    connecteur.envoyer(_message(pdf))
    assert connecteur.ouvrir(connecteur.chemin("envoi-7")) is True
    assert connecteur.ouvrir(connecteur.chemin("envoi-8")) is False
    assert len(lances) == 2


@pytest.mark.parametrize("canal", ["apicrypt", "mssante"])
def test_jamais_pour_apicrypt_ni_mssante(tmp_path, pdf, canal):
    lances = []
    connecteur = MessagerieBrouillon(tmp_path, expediteur_adresse="cabinet@exemple.invalid",
                                     lanceur=lances.append)
    with pytest.raises(ErreurConnecteur):
        connecteur.envoyer(_message(pdf, canal=canal))
    assert lances == [] and not list(tmp_path.glob("*.eml"))


def test_injection_refusee(tmp_path, pdf):
    connecteur = MessagerieBrouillon(tmp_path, expediteur_adresse="cabinet@exemple.invalid",
                                     lanceur=lambda c: None)
    with pytest.raises(ErreurConnecteur):
        connecteur.envoyer(_message(pdf, objet="x\r\nBcc: espion@exemple.invalid"))
    assert not list(tmp_path.glob("*.eml"))


def test_nom_de_fichier():
    assert nom_de_fichier("envoi-12") == "envoi-12.eml"
    assert nom_de_fichier("../../x y") == "xy.eml"
    assert nom_de_fichier("").startswith("brouillon-")
