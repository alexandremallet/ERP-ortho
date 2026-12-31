"""Connecteur du modèle payant (connecteurs/ia_claude.py, décision D108) contre un FAUX
module `anthropic` : requête construite comme attendu (texte, images, schéma), chaque
erreur, refus, troncature, clé, bibliothèque absente, repli « maison d'abord », journaux
sans contenu.

Aucune connexion, aucun appel payant, aucune vraie clé (clé fictive dans tmp_path).
"""
import base64
import json
import logging
import sys

import pytest

from connecteurs import ia_claude
from connecteurs.ia import (
    ClientIASimule,
    ErreurIA,
    ErreurIADefinitive,
    IAInjoignable,
    ImageIA,
    ReponseIAInvalide,
    RequeteIA,
)
from connecteurs.ia_claude import (
    ADRESSE_API,
    MARGE_REFLEXION,
    MESSAGE_BIBLIOTHEQUE_ABSENTE,
    BibliothequeAbsente,
    CleAbsente,
    ClientIAClaude,
    ClientIARepli,
    schema_pour_api,
)

from . import faux_anthropic
from .faux_anthropic import message, message_json

TEMOIN = "TEMOIN-CONFIDENTIEL-4242"  # ne doit JAMAIS apparaître dans un message ni un journal
CLE = "cle-fictive-de-test-0123456789"
SCHEMA = {
    "type": "object",
    "properties": {"libelle": {"type": "string", "minLength": 3, "maxLength": 50},
                   "note": {"type": ["string", "null"]},
                   "codes": {"type": "array", "items": {"type": "string", "enum": ["a", "b"]},
                             "maxItems": 2}},
    "required": ["libelle", "note"],
    "additionalProperties": False,
}


@pytest.fixture
def faux():
    module = faux_anthropic.fabriquer()
    return module


@pytest.fixture
def client(faux):
    return ClientIAClaude(CLE, "claude-haiku-5-5", delai_s=30, bibliotheque=faux)


def requete(**options):
    valeurs = {"systeme": "Consigne fictive.", "utilisateur": f"Texte fictif {TEMOIN}",
               "schema": SCHEMA, "max_jetons": 100}
    valeurs.update(options)
    return RequeteIA(**valeurs)


# --- Requête construite --------------------------------------------------------------------


def test_requete_texte_et_schema(client, faux):
    faux.reponses.append(message_json({"libelle": "Bonjour", "note": None}))
    reponse = client.completer(requete())
    (options,) = faux.clients
    assert options == {"api_key": CLE, "base_url": ADRESSE_API, "timeout": 30.0,
                       "max_retries": 1}
    (appel,) = faux.appels
    assert appel["model"] == "claude-haiku-5-5"
    assert appel["max_tokens"] == 100 + MARGE_REFLEXION
    assert appel["system"] == "Consigne fictive."
    assert appel["messages"] == [{"role": "user", "content": f"Texte fictif {TEMOIN}"}]
    # Jamais de température, de budget de réflexion, ni de début de réponse imposé.
    for interdit in ("temperature", "top_p", "top_k", "thinking", "budget_tokens"):
        assert interdit not in appel
    assert all(m["role"] == "user" for m in appel["messages"])
    sortie = appel["output_config"]
    assert sortie["effort"] == "low"
    envoye = sortie["format"]
    assert envoye["type"] == "json_schema"
    schema = envoye["schema"]
    assert schema["additionalProperties"] is False
    # Contraintes non acceptées retirées (contrôlées ici) ; liste de types → anyOf.
    assert schema["properties"]["libelle"] == {"type": "string"}
    assert schema["properties"]["note"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert schema["properties"]["codes"] == {"type": "array", "items": {"enum": ["a", "b"]}}
    assert "maxLength" in json.dumps(SCHEMA)  # le schéma de la compétence est intact
    assert reponse.donnees == {"libelle": "Bonjour", "note": None}
    assert (reponse.jetons_entree, reponse.jetons_sortie) == (120, 15)
    assert reponse.payant is True and reponse.simule is False
    assert reponse.modele == "claude-haiku-5-5"


def test_raisonnement_demande_un_effort_moyen(client, faux):
    faux.reponses.append(message_json({"libelle": "Bonjour", "note": None}))
    client.completer(requete(raisonnement=True))
    assert faux.appels[0]["output_config"]["effort"] == "medium"


def test_texte_libre_sans_schema(client, faux):
    faux.reponses.append(message("OK"))
    reponse = client.completer(requete(schema=None, systeme=""))
    appel = faux.appels[0]
    assert "format" not in appel["output_config"] and "system" not in appel
    assert reponse.texte == "OK" and reponse.donnees is None


@pytest.mark.parametrize("mime", ["image/png", "image/jpeg", "image/webp"])
def test_images_en_base64_avant_le_texte(client, faux, mime):
    faux.reponses.append(message_json({"libelle": "Bonjour", "note": None}))
    contenu = b"\x89PNG fictif " + mime.encode()
    client.completer(requete(images=(ImageIA(contenu, mime), ImageIA(b"autre", mime))))
    blocs = faux.appels[0]["messages"][0]["content"]
    assert [b["type"] for b in blocs] == ["image", "image", "text"]
    assert blocs[0]["source"] == {"type": "base64", "media_type": mime,
                                  "data": base64.standard_b64encode(contenu).decode("ascii")}
    assert blocs[2]["text"] == f"Texte fictif {TEMOIN}"


def test_image_trop_lourde_refusee_sans_appel(client, faux):
    with pytest.raises(ErreurIA, match="Image trop lourde"):
        client.completer(requete(images=(ImageIA(b"x" * (8 * 1024 * 1024 + 1), "image/png"),)))
    assert faux.appels == []


# --- Réponse ---------------------------------------------------------------------------------


def test_seuls_les_blocs_de_texte_sont_lus(client, faux):
    blocs = [faux_anthropic.SimpleNamespace(type="thinking", thinking=TEMOIN),
             faux_anthropic.SimpleNamespace(type="text",
                                            text=json.dumps({"libelle": "Lu ici", "note": None}))]
    faux.reponses.append(message(blocs=blocs))
    reponse = client.completer(requete())
    assert reponse.donnees == {"libelle": "Lu ici", "note": None}
    assert TEMOIN not in reponse.texte


def test_reponse_revalidee_contre_le_schema_d_origine(client, faux):
    # « minLength: 3 » n'est pas envoyé au service, mais il est contrôlé ici.
    faux.reponses.append(message_json({"libelle": TEMOIN[:2], "note": None}))
    with pytest.raises(ReponseIAInvalide) as erreur:
        client.completer(requete())
    assert "texte trop court" in str(erreur.value) and TEMOIN[:2] not in str(erreur.value)
    assert erreur.value.payant and erreur.value.jetons_entree == 120


def test_refus_du_modele_echec_definitif(client, faux):
    faux.reponses.append(message(TEMOIN, stop_reason="refusal", entree=50, sortie=3))
    with pytest.raises(ErreurIADefinitive) as erreur:
        client.completer(requete())
    assert str(erreur.value) == "Le modèle payant a refusé de traiter cette demande."
    assert (erreur.value.jetons_entree, erreur.value.jetons_sortie) == (50, 3)


def test_reponse_coupee(client, faux):
    faux.reponses.append(message('{"libelle": "Bon', stop_reason="max_tokens"))
    with pytest.raises(ReponseIAInvalide, match="coupée avant la fin") as erreur:
        client.completer(requete())
    assert erreur.value.payant is True


def test_arret_inattendu(client, faux):
    faux.reponses.append(message("", stop_reason="pause_turn"))
    with pytest.raises(ReponseIAInvalide, match="pas terminé"):
        client.completer(requete())


def test_reponse_vide(client, faux):
    faux.reponses.append(message(blocs=[]))
    with pytest.raises(ReponseIAInvalide, match="rien répondu"):
        client.completer(requete())


# --- Erreurs : un message simple par cas, le bon comportement de file -----------------------

CAS_ERREURS = [
    ("APITimeoutError", {}, IAInjoignable, "pas répondu à temps"),
    ("APIConnectionError", {}, IAInjoignable, "Pas d'Internet pour l'instant"),  # D132
    ("RateLimitError", {}, IAInjoignable, "patienter"),
    ("InternalServerError", {}, IAInjoignable, "surchargé ou en panne"),
    ("APIStatusError", {"status_code": 529}, IAInjoignable, "surchargé ou en panne"),
    ("AuthenticationError", {}, ErreurIADefinitive, "Clé du modèle payant refusée"),
    ("PermissionDeniedError", {}, ErreurIADefinitive, "erreur 403"),
    ("NotFoundError", {}, ErreurIADefinitive, "inconnu"),
    ("BadRequestError", {}, ErreurIADefinitive, "erreur 400"),
    ("APIStatusError", {"status_code": 402}, ErreurIADefinitive, "facturation"),
    ("APIStatusError", {"status_code": 413}, ErreurIADefinitive, "trop lourde"),
    ("UnprocessableEntityError", {}, ErreurIADefinitive, "erreur 422"),
    ("APIError", {}, ErreurIA, "problème"),
]


@pytest.mark.parametrize("nom, options, attendue, mot", CAS_ERREURS)
def test_chaque_erreur(client, faux, nom, options, attendue, mot, caplog):
    caplog.set_level(logging.DEBUG)
    faux.reponses.append(getattr(faux, nom)(f"détail du service {TEMOIN} {CLE}", **options))
    with pytest.raises(ErreurIA) as erreur:
        client.completer(requete())
    assert type(erreur.value) is attendue
    assert mot in str(erreur.value)
    assert TEMOIN not in str(erreur.value) and CLE not in str(erreur.value)
    assert erreur.value.__cause__ is None and erreur.value.__suppress_context__
    assert erreur.value.payant is True
    assert TEMOIN not in caplog.text and CLE not in caplog.text


def test_erreur_inconnue(client, faux):
    faux.reponses.append(RuntimeError(TEMOIN))
    with pytest.raises(ErreurIA, match="inattendu") as erreur:
        client.completer(requete())
    assert TEMOIN not in str(erreur.value)


def test_journaux_sans_contenu_ni_cle(client, faux, caplog):
    caplog.set_level(logging.DEBUG)
    faux.reponses.append(message_json({"libelle": TEMOIN, "note": None}))
    client.completer(requete())
    assert TEMOIN not in caplog.text and CLE not in caplog.text
    assert CLE not in repr(client) and CLE not in str(client)


# --- Bibliothèque et clé -------------------------------------------------------------------------


def test_bibliotheque_absente(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert ia_claude.bibliotheque_presente() is False
    with pytest.raises(BibliothequeAbsente) as erreur:
        ia_claude.importer_bibliotheque()
    assert str(erreur.value) == MESSAGE_BIBLIOTHEQUE_ABSENTE
    assert isinstance(erreur.value, IAInjoignable)  # les demandes attendent
    client = ClientIAClaude(CLE)
    with pytest.raises(BibliothequeAbsente):
        client.completer(requete())


def test_bibliotheque_importee_tardivement_et_journaux_calmes(monkeypatch, faux):
    monkeypatch.setitem(sys.modules, "anthropic", faux)
    for nom in ia_claude.JOURNAUX_BIBLIOTHEQUE:
        monkeypatch.setattr(logging.getLogger(nom), "level", logging.DEBUG)
    assert ia_claude.bibliotheque_presente() is True
    assert ia_claude.importer_bibliotheque() is faux
    for nom in ia_claude.JOURNAUX_BIBLIOTHEQUE:
        assert logging.getLogger(nom).level == logging.WARNING
    faux.reponses.append(message("OK"))
    assert ClientIAClaude(CLE).completer(requete(schema=None)).texte == "OK"


def test_lire_cle(tmp_path):
    chemin = tmp_path / "anthropic.key"
    assert ia_claude.etat_cle(chemin) == "absente"
    with pytest.raises(CleAbsente, match="absente"):
        ia_claude.lire_cle(chemin)
    chemin.write_bytes(b"  \r\n")
    assert ia_claude.etat_cle(chemin) == "presente"  # sans lire : le contenu est contrôlé à la lecture
    with pytest.raises(CleAbsente, match="absente"):
        ia_claude.lire_cle(chemin)
    chemin.write_bytes(b"\xef\xbb\xbf" + CLE.encode() + b"\r\n")
    assert ia_claude.lire_cle(chemin) == CLE
    chemin.write_bytes(b"deux mots")
    with pytest.raises(CleAbsente, match="illisible") as erreur:
        ia_claude.lire_cle(chemin)
    assert "deux" not in str(erreur.value)
    chemin.write_bytes(b"x" * (ia_claude.TAILLE_MAX_CLE + 1))
    assert ia_claude.etat_cle(chemin) == "illisible"
    with pytest.raises(CleAbsente, match="illisible"):
        ia_claude.lire_cle(chemin)
    assert ia_claude.etat_cle(tmp_path) == "illisible"  # un dossier n'est pas une clé


def test_client_sans_cle_ni_modele():
    with pytest.raises(CleAbsente):
        ClientIAClaude("")
    with pytest.raises(ErreurIA, match="nom du modèle payant"):
        ClientIAClaude(CLE, "  ")


def test_dossier_secrets_et_lisez_moi(tmp_path):
    dossier = ia_claude.preparer_dossier_secrets(tmp_path / "donnees" / "secrets")
    lisez_moi = dossier / "LISEZ-MOI.txt"
    texte = lisez_moi.read_text(encoding="utf-8-sig")
    assert len(texte.strip().splitlines()) == 3 and "anthropic.key" in texte
    assert "\r\n" in lisez_moi.read_text(encoding="utf-8-sig", newline="")
    lisez_moi.write_text("modifié", encoding="utf-8")
    ia_claude.preparer_dossier_secrets(dossier)  # jamais écrasé
    assert lisez_moi.read_text(encoding="utf-8") == "modifié"
    assert not (dossier / "anthropic.key").exists()


# --- Schéma des sorties structurées ---------------------------------------------------------------


def test_schema_objet_libre_sans_sortie_structuree(client, faux):
    libre = {"type": "object", "properties": {"a": {"type": "string"}},
             "additionalProperties": {"type": "string"}}
    adaptation = schema_pour_api(libre)
    assert adaptation.schema is None and adaptation.ecarts
    faux.reponses.append(message_json({"a": "x", "b": "y"}))
    reponse = client.completer(requete(schema=libre))
    assert "format" not in faux.appels[0]["output_config"]  # contrôlé ici seulement
    assert reponse.donnees == {"a": "x", "b": "y"}


@pytest.mark.parametrize("schema", [
    {"type": "object"},
    {"type": "object", "properties": {"a": {"oneOf": [{"type": "string"}]}},
     "additionalProperties": False},
    {"type": "object", "properties": {"a": {"type": "array", "items": [{"type": "string"}]}},
     "additionalProperties": False},
])
def test_constructions_refusees(schema):
    assert schema_pour_api(schema).schema is None


def test_objet_sans_additional_properties_le_recoit():
    adaptation = schema_pour_api({"type": "object", "properties": {"a": {"type": "integer",
                                                                         "minimum": 1}}})
    assert adaptation.schema == {"type": "object", "properties": {"a": {"type": "integer"}},
                                 "additionalProperties": False}
    assert adaptation.retraits


# --- Repli « maison d'abord » ----------------------------------------------------------------


def _maison_en_panne(requete):
    raise IAInjoignable("ordinateur éteint (test)")


def test_repli_maison_repond(client, faux):
    maison = ClientIASimule(reponses={"libelle": "Maison", "note": None})
    repli = ClientIARepli(maison, client)
    assert repli.completer(requete()).donnees["libelle"] == "Maison"
    assert faux.appels == [] and repli.maison_injoignable is False


def test_repli_maison_injoignable_le_payant_prend_le_relais(client, faux):
    faux.reponses.append(message_json({"libelle": "Payant", "note": None}))
    repli = ClientIARepli(ClientIASimule(reponses=_maison_en_panne), client)
    reponse = repli.completer(requete())
    assert reponse.donnees["libelle"] == "Payant" and reponse.payant
    assert repli.maison_injoignable is True


def test_repli_maison_de_travers_pas_de_payant(client, faux):
    def de_travers(requete):
        raise ReponseIAInvalide("illisible (test)")

    with pytest.raises(ReponseIAInvalide):
        ClientIARepli(ClientIASimule(reponses=de_travers), client).completer(requete())
    assert faux.appels == []


def test_repli_directement_payant(client, faux):
    maison = ClientIASimule(reponses={"libelle": "Maison", "note": None})
    faux.reponses.append(message_json({"libelle": "Payant", "note": None}))
    repli = ClientIARepli(maison, client, essayer_maison=False)
    assert repli.completer(requete()).donnees["libelle"] == "Payant"
    assert maison.requetes == []


def test_repli_sans_payant_pret_la_demande_attend():
    repli = ClientIARepli(ClientIASimule(reponses=_maison_en_panne), None, essayer_maison=False)
    with pytest.raises(IAInjoignable):
        repli.completer(requete())
    assert repli.maison_injoignable is True
