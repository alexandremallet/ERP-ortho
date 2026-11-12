"""Connecteurs de simulation : rien ne part, une trace exploitable reste dans la boîte."""
import json
from email import policy
from email.parser import BytesParser

import pytest

from connecteurs.base import (
    AdressePostale,
    CourrierSortant,
    ErreurConnecteur,
    ErreurReseau,
    MessageSortant,
    SmsSortant,
)
from connecteurs.simulation import CourrierSimule, MessagerieSimulee, SmsSimule, boite_envoi

PDF = b"%PDF-1.4\n% document fictif\n%%EOF\n"


@pytest.fixture
def piece(tmp_path):
    chemin = tmp_path / "sources" / "facture-fictive.pdf"
    chemin.parent.mkdir()
    chemin.write_bytes(PDF)
    return chemin


def _message(piece=None, **kw):
    valeurs = dict(canal="email", adresse="payeur@exemple.invalid", objet="FICTIF Alice – F-0001",
                   corps="Bonjour,\nveuillez trouver la facture.", reference="envoi-1")
    valeurs.update(kw)
    pieces = (("facture-fictive.pdf", piece),) if piece else ()
    return MessageSortant(pieces=pieces, **valeurs)


def test_messagerie_ecrit_un_eml_valide_avec_la_piece(tmp_path, piece):
    messagerie = MessagerieSimulee(tmp_path / "donnees")
    resultat = messagerie.envoyer(_message(piece))

    assert resultat.simule is True
    assert resultat.identifiant_externe == "SIMU-MSG-000001"
    fichier = boite_envoi(tmp_path / "donnees") / "SIMU-MSG-000001.eml"
    courriel = BytesParser(policy=policy.default).parsebytes(fichier.read_bytes())
    assert courriel["To"] == "payeur@exemple.invalid"
    assert courriel["Subject"] == "FICTIF Alice – F-0001"
    assert courriel["X-Ortho-Simulation"] == "oui"
    assert "veuillez trouver la facture" in courriel.get_body(("plain",)).get_content()
    jointes = list(courriel.iter_attachments())
    assert [j.get_filename() for j in jointes] == ["facture-fictive.pdf"]
    assert jointes[0].get_content_type() == "application/pdf"
    assert jointes[0].get_content() == PDF
    assert messagerie.envoyes == [_message(piece)]


def test_identifiants_sequentiels_et_deterministes(tmp_path):
    premiere = MessagerieSimulee(tmp_path)
    assert premiere.envoyer(_message()).identifiant_externe == "SIMU-MSG-000001"
    assert premiere.envoyer(_message()).identifiant_externe == "SIMU-MSG-000002"
    # Une nouvelle instance reprend la numérotation de la boîte : aucun écrasement.
    assert MessagerieSimulee(tmp_path).envoyer(_message()).identifiant_externe == "SIMU-MSG-000003"
    assert len(list(boite_envoi(tmp_path).glob("*.eml"))) == 3


def test_apicrypt_passe_par_la_messagerie(tmp_path):
    messagerie = MessagerieSimulee(tmp_path)
    messagerie.envoyer(_message(canal="apicrypt", adresse="dr.fictif@apicrypt.invalid"))
    fichier = next(boite_envoi(tmp_path).glob("*.eml"))
    assert BytesParser(policy=policy.default).parsebytes(fichier.read_bytes())["X-Ortho-Canal"] == "apicrypt"


def test_hors_ligne_et_refus(tmp_path):
    messagerie = MessagerieSimulee(tmp_path)
    messagerie.hors_ligne = True
    with pytest.raises(ErreurReseau):
        messagerie.envoyer(_message())
    messagerie.hors_ligne, messagerie.refuser = False, True
    with pytest.raises(ErreurConnecteur):
        messagerie.envoyer(_message())
    assert messagerie.envoyes == []
    assert not boite_envoi(tmp_path).exists() or not list(boite_envoi(tmp_path).iterdir())


def test_courrier_recommande_json_et_copie_du_pdf(tmp_path, piece):
    courrier = CourrierSimule(tmp_path)
    adresse = AdressePostale("Mme Aidante FICTIVE", ("3 allée des Essais",), "00100", "VILLE-TEST")
    resultat = courrier.envoyer(CourrierSortant(adresse=adresse, pdf=piece, recommande=True,
                                                avis_de_reception=True, reference="envoi-7"))
    assert resultat.identifiant_externe == "SIMU-COURRIER-000001"
    boite = boite_envoi(tmp_path)
    trace = json.loads((boite / "SIMU-COURRIER-000001.json").read_text(encoding="utf-8"))
    assert trace["recommande"] is True and trace["avis_de_reception"] is True
    assert trace["adresse"]["code_postal"] == "00100"
    assert (boite / trace["pdf"]).read_bytes() == PDF
    assert courrier.suivre("SIMU-COURRIER-000001") == "depose"
    courrier.statuts["SIMU-COURRIER-000001"] = "avis_recu"
    assert courrier.suivre("SIMU-COURRIER-000001") == "avis_recu"
    with pytest.raises(ErreurConnecteur):
        courrier.suivre("SIMU-COURRIER-999999")


def test_sms_json(tmp_path):
    sms = SmsSimule(tmp_path)
    resultat = sms.envoyer(SmsSortant(numero="0600000000", texte="Rappel facture F-0001"))
    assert resultat.identifiant_externe == "SIMU-SMS-000001"
    trace = json.loads((boite_envoi(tmp_path) / "SIMU-SMS-000001.json").read_text(encoding="utf-8"))
    assert trace == {"identifiant": "SIMU-SMS-000001", "simulation": True,
                     "numero": "0600000000", "texte": "Rappel facture F-0001", "reference": ""}
