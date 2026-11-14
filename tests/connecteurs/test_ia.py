"""Connecteur de l'assistant (connecteurs/ia.py) : adresse limitée au réseau privé,
client compatible OpenAI contre un faux serveur local, validation du schéma.

Aucune résolution de nom réelle, aucune connexion hors de 127.0.0.1.
"""
import json
import logging
import socket
import time

import pytest

from connecteurs import ia
from connecteurs.ia import (
    AdresseIARefusee,
    ClientIALocal,
    ClientIASimule,
    ErreurIA,
    IAInjoignable,
    ImageIA,
    ReponseIAInvalide,
    RequeteIA,
    valider_schema,
    verifier_adresse,
)
from tests.assistant.faux_serveur import FauxServeurIA, reponse_chat

TEMOIN = "TEMOIN-CONFIDENTIEL-4242"
RESOLUTIONS = {
    "localhost": ["127.0.0.1", "::1"],
    "serveur-maison": ["192.168.1.134"],
    "site-public.example": ["93.184.216.34"],
    "mixte.example": ["192.168.1.10", "8.8.8.8"],
}


@pytest.fixture(autouse=True)
def resolution_simulee(monkeypatch):
    def resoudre(hote, port):
        if hote not in RESOLUTIONS:
            raise socket.gaierror("nom inconnu (test)")
        return list(RESOLUTIONS[hote])

    monkeypatch.setattr(ia, "_resoudre", resoudre)


@pytest.fixture
def serveur():
    s = FauxServeurIA()
    yield s
    s.arreter()


# --- Adresse ------------------------------------------------------------------------------

@pytest.mark.parametrize("url,attendu", [
    ("http://127.0.0.1:1234", "http://127.0.0.1:1234"),
    ("http://localhost:1234/", "http://localhost:1234"),
    ("http://192.168.1.134:1234", "http://192.168.1.134:1234"),
    ("HTTP://192.168.1.134:1234/v1", "http://192.168.1.134:1234"),
    ("http://10.0.0.5:8080", "http://10.0.0.5:8080"),
    ("http://172.16.4.2:1234", "http://172.16.4.2:1234"),
    ("https://172.31.255.1", "https://172.31.255.1"),
    ("http://169.254.10.1:1234", "http://169.254.10.1:1234"),
    ("http://[fd00::12]:1234", "http://[fd00::12]:1234"),
    ("http://[::1]:1234", "http://[::1]:1234"),
    ("http://serveur-maison:1234", "http://serveur-maison:1234"),
])
def test_adresses_acceptees(url, attendu):
    assert verifier_adresse(url) == attendu


@pytest.mark.parametrize("url", [
    "http://8.8.8.8:1234",                 # adresse publique
    "http://172.32.0.1:1234",              # juste hors de 172.16/12
    "http://[2001:4860:4860::8888]:1234",  # IPv6 publique
    "http://[::ffff:8.8.8.8]:1234",        # IPv4 publique déguisée
    "http://0.0.0.0:1234",
    "http://site-public.example:1234",     # nom public
    "http://mixte.example:1234",           # UNE des adresses est publique
    "http://inconnu.example:1234",         # nom introuvable
    "file:///C:/Windows/win.ini",
    "ftp://192.168.1.2/",
    "http://utilisateur:secret@192.168.1.134:1234",
    "http://utilisateur@192.168.1.134:1234",
    "http://192.168.1.134:1234/?cle=1",
    "http://192.168.1.134:99999",
    "",
    "192.168.1.134:1234",
])
def test_adresses_refusees(url):
    with pytest.raises(AdresseIARefusee):
        verifier_adresse(url)


def test_message_adresse_publique_simple():
    with pytest.raises(AdresseIARefusee) as erreur:
        verifier_adresse("http://8.8.8.8:1234")
    assert "l'assistant ne parle qu'à un ordinateur de votre réseau" in str(erreur.value)


def test_le_controle_est_refait_a_la_connexion(monkeypatch, serveur):
    """Un nom accepté au réglage puis résolu vers une adresse publique est refusé à
    l'appel, avant toute connexion."""
    RESOLUTIONS["change.example"] = ["127.0.0.1"]
    try:
        client = ClientIALocal(f"http://change.example:{serveur.port}", "modele-test",
                               delai_s=2)
        assert client.modeles()
        RESOLUTIONS["change.example"] = ["8.8.8.8"]
        with pytest.raises(AdresseIARefusee):
            client.modeles()
    finally:
        RESOLUTIONS.pop("change.example")


# --- Schéma -----------------------------------------------------------------------------------

SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "minLength": 10, "maxLength": 10},
        "signature": {"type": "boolean"},
        "zone": {"type": "string", "enum": ["ald", "hors_ald"]},
        "nombre": {"type": "integer"},
        "taux": {"type": "number"},
        "remarque": {"type": ["string", "null"]},
        "actes": {"type": "array", "minItems": 1, "maxItems": 2,
                  "items": {"type": "object", "properties": {"code": {"type": "string"}},
                            "required": ["code"], "additionalProperties": False}},
    },
    "required": ["date", "signature"],
    "additionalProperties": False,
}
CONFORME = {"date": "2026-03-12", "signature": True, "zone": "ald", "nombre": 2, "taux": 0.6,
            "remarque": None, "actes": [{"code": "AMO 33,99"}]}


@pytest.mark.parametrize("donnees,morceau", [
    (CONFORME, None),
    ({**CONFORME, "remarque": "texte"}, None),
    ({**CONFORME, "nombre": 2.0}, None),
    ({"signature": True}, "date : valeur manquante"),
    ({**CONFORME, "signature": "oui"}, "signature : type attendu boolean"),
    ({**CONFORME, "nombre": True}, "nombre : type attendu integer"),
    ({**CONFORME, "nombre": 2.5}, "nombre : type attendu integer"),
    ({**CONFORME, "taux": "0,6"}, "taux : type attendu number"),
    ({**CONFORME, "zone": "autre"}, "zone : valeur hors de la liste permise"),
    ({**CONFORME, "date": "12/03/26"}, "date : texte trop court"),
    ({**CONFORME, "date": "2026-03-12T00"}, "date : texte trop long"),
    ({**CONFORME, "inattendu": 1}, "inattendu : champ non prévu"),
    ({**CONFORME, "actes": []}, "actes : trop peu d'éléments"),
    ({**CONFORME, "actes": [{"code": "a"}] * 3}, "actes : trop d'éléments"),
    ({**CONFORME, "actes": [{"libelle": "x"}]}, "actes[0].code : valeur manquante"),
    ({**CONFORME, "remarque": 3}, "remarque : type attendu string ou null"),
    ([1, 2], "réponse : type attendu object"),
])
def test_valider_schema(donnees, morceau):
    ecarts = valider_schema(donnees, SCHEMA)
    if morceau is None:
        assert ecarts == []
    else:
        assert any(morceau in e for e in ecarts), ecarts


def test_extraire_json_avec_barrieres():
    assert ia.extraire_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert ia.extraire_json('Voici :\n```\n{"a": 2}\n```\nFin.') == {"a": 2}
    assert ia.extraire_json('Réponse : {"a": 3}') == {"a": 3}
    with pytest.raises(ReponseIAInvalide):
        ia.extraire_json("pas de JSON")


# --- Client réel contre le faux serveur ----------------------------------------------------------

SCHEMA_SIMPLE = {"type": "object", "properties": {"date": {"type": "string"}},
                 "required": ["date"], "additionalProperties": False}


def test_requete_bien_formee(serveur):
    serveur.repondre("/v1/chat/completions", 200, reponse_chat('{"date": "2026-03-12"}'))
    client = ClientIALocal(serveur.url, "modele-test", delai_s=5)
    image = ImageIA(b"\x89PNG fictif", "image/png")
    reponse = client.completer(RequeteIA(systeme="Système", utilisateur="Question",
                                         images=(image,), schema=SCHEMA_SIMPLE,
                                         max_jetons=123))
    assert reponse.donnees == {"date": "2026-03-12"}
    assert reponse.jetons_entree == 12 and reponse.jetons_sortie == 3
    assert reponse.modele == "modele-test" and not reponse.simule
    corps = serveur.requetes[-1]["corps"]
    assert serveur.requetes[-1]["chemin"] == "/v1/chat/completions"
    assert corps["model"] == "modele-test"
    assert corps["temperature"] == 0 and corps["max_tokens"] == 123
    assert corps["reasoning_effort"] == "none"
    assert corps["stream"] is False
    assert corps["response_format"] == {"type": "json_schema", "json_schema": {
        "name": "reponse", "strict": True, "schema": SCHEMA_SIMPLE}}
    systeme, utilisateur = corps["messages"]
    assert systeme == {"role": "system", "content": "Système"}
    assert utilisateur["content"][0] == {"type": "text", "text": "Question"}
    assert utilisateur["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_texte_libre_et_raisonnement(serveur):
    client = ClientIALocal(serveur.url, "modele-test", delai_s=5)
    reponse = client.completer(RequeteIA(systeme="S", utilisateur="U", raisonnement=True))
    assert reponse.texte == "OK" and reponse.donnees is None
    corps = serveur.requetes[-1]["corps"]
    assert "reasoning_effort" not in corps and "response_format" not in corps
    assert corps["messages"][1]["content"] == "U"


def test_modele_images_utilise_pour_une_image(serveur):
    client = ClientIALocal(serveur.url, "modele-texte", delai_s=5, modele_images="modele-vision")
    client.completer(RequeteIA(systeme="S", utilisateur="U",
                               images=(ImageIA(b"x", "image/jpeg"),)))
    assert serveur.requetes[-1]["corps"]["model"] == "modele-vision"
    client.completer(RequeteIA(systeme="S", utilisateur="U"))
    assert serveur.requetes[-1]["corps"]["model"] == "modele-texte"


def test_liste_des_modeles(serveur):
    assert ClientIALocal(serveur.url, "", delai_s=5).modeles() == ["modele-test", "autre-modele"]
    assert serveur.requetes[-1]["methode"] == "GET"
    assert serveur.requetes[-1]["chemin"] == "/v1/models"


def test_json_entoure_de_barrieres_accepte(serveur):
    serveur.repondre("/v1/chat/completions", 200,
                     reponse_chat('```json\n{"date": "2026-03-12"}\n```'))
    reponse = ClientIALocal(serveur.url, "m", delai_s=5).completer(
        RequeteIA(systeme="S", utilisateur="U", schema=SCHEMA_SIMPLE))
    assert reponse.donnees == {"date": "2026-03-12"}


def test_schema_non_respecte(serveur):
    serveur.repondre("/v1/chat/completions", 200, reponse_chat('{"jour": "12"}'))
    with pytest.raises(ReponseIAInvalide) as erreur:
        ClientIALocal(serveur.url, "m", delai_s=5).completer(
            RequeteIA(systeme="S", utilisateur="U", schema=SCHEMA_SIMPLE))
    assert "forme attendue" in str(erreur.value)
    assert "12" not in str(erreur.value)  # aucune valeur reçue dans le message


@pytest.mark.parametrize("contenu", ["", None, "   "])
def test_contenu_vide(serveur, contenu):
    serveur.repondre("/v1/chat/completions", 200, reponse_chat(contenu))
    with pytest.raises(ReponseIAInvalide) as erreur:
        ClientIALocal(serveur.url, "m", delai_s=5).completer(RequeteIA(systeme="S",
                                                                       utilisateur="U"))
    assert "n'a rien répondu" in str(erreur.value)


def test_reponse_illisible(serveur):
    serveur.repondre("/v1/chat/completions", 200, b"<html>pas du JSON</html>")
    with pytest.raises(ReponseIAInvalide):
        ClientIALocal(serveur.url, "m", delai_s=5).completer(RequeteIA(systeme="S",
                                                                       utilisateur="U"))


def test_erreur_500_sans_le_corps(serveur, caplog):
    serveur.repondre("/v1/chat/completions", 500, {"error": f"écho {TEMOIN}"})
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ErreurIA) as erreur:
        ClientIALocal(serveur.url, "m", delai_s=5).completer(
            RequeteIA(systeme=f"S {TEMOIN}", utilisateur=f"U {TEMOIN}"))
    assert not isinstance(erreur.value, IAInjoignable)
    assert "erreur 500" in str(erreur.value)
    assert TEMOIN not in str(erreur.value) and TEMOIN not in repr(erreur.value)
    assert TEMOIN not in caplog.text


def test_erreur_400(serveur):
    serveur.repondre("/v1/chat/completions", 400, {"error": "x"})
    with pytest.raises(ErreurIA) as erreur:
        ClientIALocal(serveur.url, "m", delai_s=5).completer(RequeteIA(systeme="S",
                                                                       utilisateur="U"))
    assert "refusé" in str(erreur.value)


def test_503_est_temporaire(serveur):
    serveur.repondre("/v1/chat/completions", 503, {"error": "chargement"})
    with pytest.raises(IAInjoignable):
        ClientIALocal(serveur.url, "m", delai_s=5).completer(RequeteIA(systeme="S",
                                                                       utilisateur="U"))


def test_connexion_refusee():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(IAInjoignable) as erreur:
        ClientIALocal(f"http://127.0.0.1:{port}", "m", delai_s=3).completer(
            RequeteIA(systeme="S", utilisateur=f"U {TEMOIN}"))
    assert "injoignable" in str(erreur.value)
    assert TEMOIN not in str(erreur.value)


def test_delai_depasse(serveur):
    serveur.delai_s = 1.5
    debut = time.monotonic()
    with pytest.raises(IAInjoignable):
        ClientIALocal(serveur.url, "m", delai_s=0.5).completer(RequeteIA(systeme="S",
                                                                         utilisateur="U"))
    assert time.monotonic() - debut < 1.4


def test_redirection_non_suivie(serveur):
    serveur.repondre("/v1/chat/completions", 302, b"", {"Location": "http://8.8.8.8/v1/x"})
    with pytest.raises(ErreurIA) as erreur:
        ClientIALocal(serveur.url, "m", delai_s=5).completer(RequeteIA(systeme="S",
                                                                       utilisateur="U"))
    assert "redirection" in str(erreur.value)
    assert len(serveur.requetes) == 1  # aucune seconde requête


def test_pas_de_proxy_systeme(serveur, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://8.8.8.8:3128")
    monkeypatch.setenv("http_proxy", "http://8.8.8.8:3128")
    assert ClientIALocal(serveur.url, "m", delai_s=5).modeles()


def test_image_trop_lourde_refusee(serveur):
    image = ImageIA(b"0" * (8 * 1024 * 1024 + 1), "image/png")
    with pytest.raises(ErreurIA) as erreur:
        ClientIALocal(serveur.url, "m", delai_s=5).completer(
            RequeteIA(systeme="S", utilisateur="U", images=(image,)))
    assert "8 Mo" in str(erreur.value)
    assert serveur.requetes == []  # rien n'est parti


def test_format_d_image_refuse():
    with pytest.raises(ErreurIA):
        ImageIA(b"x", "image/gif")


def test_client_refuse_une_adresse_publique():
    with pytest.raises(AdresseIARefusee):
        ClientIALocal("http://8.8.8.8:1234", "m")


# --- Client simulé ------------------------------------------------------------------------------------

def test_client_simule_garde_les_requetes_et_valide_le_schema():
    client = ClientIASimule({"date": "2026-03-12"})
    requete = RequeteIA(systeme="S", utilisateur="U", schema=SCHEMA_SIMPLE)
    reponse = client.completer(requete)
    assert reponse.donnees == {"date": "2026-03-12"} and reponse.simule
    assert client.requetes == [requete]
    with pytest.raises(ReponseIAInvalide):
        ClientIASimule({"autre": 1}).completer(requete)
    assert ClientIASimule(lambda r: "bonjour").completer(
        RequeteIA(systeme="S", utilisateur="U")).texte == "bonjour"
    assert json.loads(ClientIASimule({"date": "x"}).completer(requete).texte) == {"date": "x"}
