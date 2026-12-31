"""Modèle payant de l'assistant (décision D108 du 22/11/2026, question 28) : choix du
fournisseur, clé dans le dossier « secrets », plage horaire réservée à la maison, repli
« maison d'abord », jetons comptés, écran, commande d'essai.

FAUX module `anthropic` seulement (tests/connecteurs/faux_anthropic.py) : aucune connexion,
aucun appel payant. Clé FICTIVE dans tmp_path.
"""
import base64
import html as html_module
import json
import logging
import socket
import struct
import sys
import zlib
from datetime import datetime
from decimal import Decimal
from io import StringIO

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from apps.assistant import cle as cle_payant
from apps.assistant import essais, plage, services
from apps.assistant.management.commands import assistant_essai_payant as commande
from apps.assistant.models import (
    ConsommationIA,
    DemandeIA,
    Fournisseur,
    ParametresIA,
    Proposition,
)
from apps.sauvegarde.coffre import CoffreMemoire
from apps.socle.models import Journal, Tache
from connecteurs import ia_claude
from connecteurs.ia import ClientIALocal
from tests.connecteurs import faux_anthropic
from tests.connecteurs.faux_anthropic import message, message_json

from .conftest import CODE, TEMOIN

pytestmark = pytest.mark.django_db

CLE = "cle-fictive-de-test-0123456789"
AVERTISSEMENT = ("Ce que l'assistant lit (photos d'ordonnances, e-mails, notes dictées) est "
                 "envoyé à Anthropic, hors de ce poste. Le modèle de la maison, lui, ne fait "
                 "rien sortir.")


@pytest.fixture(autouse=True)
def _isolement(monkeypatch, settings, tmp_path):
    """Dossier des données temporaire, aucune clé désignée par l'environnement, coffre en
    mémoire (jamais celui de Windows, même quand un test lève l'interdiction du client
    réel), mémoire du repli remise à zéro, et jamais la vraie bibliothèque."""
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DATA_DIR.mkdir()
    monkeypatch.delenv(services.VARIABLE_FICHIER_CLE, raising=False)
    coffre = CoffreMemoire()
    monkeypatch.setattr(cle_payant, "_coffre", lambda: coffre)
    monkeypatch.setattr(services, "_maison_muette_jusqu_a", None)
    monkeypatch.setitem(sys.modules, "anthropic", None)  # « pas installée » par défaut
    return coffre


@pytest.fixture
def faux(monkeypatch):
    module = faux_anthropic.fabriquer()
    monkeypatch.setitem(sys.modules, "anthropic", module)
    return module


@pytest.fixture
def cle(settings):
    dossier = settings.DATA_DIR / "secrets"
    dossier.mkdir()
    chemin = dossier / "anthropic.key"
    chemin.write_text(CLE + "\n", encoding="utf-8")
    return chemin


def local(heure, minute=0):
    return timezone.make_aware(datetime(2026, 11, 14, heure, minute))


def _page(client, url):
    return html_module.unescape(client.get(url).content.decode())


def _port_ferme() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- Réglages et garde-fous ----------------------------------------------------------------------


def test_par_defaut_le_modele_payant(settings):
    """D132 (23/11/2026) : « Modèle payant pour tout » est le réglage par défaut ; le modèle de
    la maison reste au choix et demande toujours son adresse."""
    p = ParametresIA.charger()
    assert p.fournisseur == Fournisseur.PAYANT
    assert p.modele_payant == "claude-haiku-5-5"
    assert (p.prix_entree_million, p.prix_sortie_million) == (Decimal("0.100"), Decimal("0.500"))
    settings.ASSISTANT_SIMULE = False
    p.active = True
    p.fournisseur = Fournisseur.MAISON
    p.save()
    assert "adresse de l'ordinateur" in services.etat().raison  # comme avant


def test_client_reel_toujours_interdit_en_test(settings, faux, cle):
    settings.ASSISTANT_SIMULE = False
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    with pytest.raises(ImproperlyConfigured):
        services.client_courant()
    assert faux.clients == []


def test_cle_dans_le_dossier_secrets_ou_un_fichier_designe(settings, monkeypatch, tmp_path):
    assert services.chemin_cle() == settings.DATA_DIR / "secrets" / "anthropic.key"
    autre = tmp_path / "essai.key"
    monkeypatch.setenv(services.VARIABLE_FICHIER_CLE, str(autre))
    assert services.chemin_cle() == autre
    assert services.etat_payant().autre_fichier is True


def test_construire_client_payant_lit_la_cle_sans_la_garder(faux, cle, tache):
    p = essais.allumer(fournisseur=Fournisseur.PAYANT, modele_payant="claude-haiku-5-5")
    client = services.construire_client(p)
    assert isinstance(client, ia_claude.ClientIAClaude)
    faux.reponses.append(message("OK"))
    services.traiter(services.demander_essai(), client=client)
    assert faux.clients[0]["api_key"] == CLE
    assert faux.clients[0]["base_url"] == "https://api.anthropic.com"
    # La clé n'est copiée nulle part dans la base.
    for modele in (ParametresIA, DemandeIA, ConsommationIA, Journal):
        for ligne in modele.objects.values():
            assert CLE not in json.dumps(ligne, default=str)


def test_etat_payant_seul_sans_adresse_de_la_maison(settings, monkeypatch):
    settings.ASSISTANT_SIMULE = False
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    # D132 : pas encore prêt, l'assistant reste allumé et les demandes attendent.
    courant = services.etat()
    assert courant.actif and not courant.regle
    assert courant.attente.startswith(ia_claude.MESSAGE_BIBLIOTHEQUE_ABSENTE)
    monkeypatch.setitem(sys.modules, "anthropic", faux_anthropic.fabriquer())
    assert services.etat().attente == ("L'assistant attend sa clé. Pour que l'assistant "
                                       "travaille, collez la clé dans Plus → Assistant.")
    dossier = settings.DATA_DIR / "secrets"
    dossier.mkdir()
    (dossier / "anthropic.key").write_text(CLE, encoding="utf-8")
    courant = services.etat()
    assert courant.actif and courant.regle  # ni adresse ni modèle de la maison nécessaires
    assert courant.attente == ""


# --- Heures de travail : la maison seulement ----------------------------------------------------


def test_plage_ne_concerne_que_la_maison(horloge, monkeypatch, settings):
    horloge.instant = local(10)
    p = essais.allumer(fournisseur=Fournisseur.MAISON, a_toute_heure=False)
    assert not plage.file_ouverte(p) and plage.texte_reprise(p) == "L'assistant reprendra à 18 h"
    p.fournisseur = Fournisseur.PAYANT
    assert plage.file_ouverte(p) and plage.texte_reprise(p) == ""
    p.fournisseur = Fournisseur.REPLI
    assert not plage.file_ouverte(p)  # payant pas prêt : on attend la maison
    monkeypatch.setitem(sys.modules, "anthropic", faux_anthropic.fabriquer())
    dossier = settings.DATA_DIR / "secrets"
    dossier.mkdir()
    (dossier / "anthropic.key").write_text(CLE, encoding="utf-8")
    assert plage.file_ouverte(p) and plage.texte_reprise(p) == ""
    assert not plage.dans_la_plage(p)  # la maison, elle, reste à 18 h


def test_hors_plage_le_payant_traite_la_file(horloge, tache, faux, cle):
    horloge.instant = local(10)
    essais.allumer(fournisseur=Fournisseur.MAISON, a_toute_heure=False)
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    assert services.traiter_file(client=services.client_payant(bibliotheque=faux)) == 0
    p = ParametresIA.charger()
    p.fournisseur = Fournisseur.PAYANT
    p.save()
    faux.reponses.append(message_json({"libelle": "Lu par le payant"}))
    assert services.traiter_file(client=services.client_payant(bibliotheque=faux)) == 1


# --- Traitement : l'assistant propose, l'utilisateur valide ; jetons comptés -------------------


def test_traiter_avec_le_modele_payant(tache, faux, cle, caplog):
    caplog.set_level(logging.DEBUG)
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    demande = services.demander(CODE, objet=tache, entree={"texte": f"Texte {TEMOIN}"})
    faux.reponses.append(message_json({"libelle": "Libellé lu", "note": None},
                                      entree=300, sortie=20))
    demande = services.traiter(demande, client=services.client_payant(bibliotheque=faux))
    assert demande.statut == "terminee"
    assert (demande.jetons_entree, demande.jetons_sortie) == (300, 20)
    (conso,) = ConsommationIA.objects.all()
    assert (conso.jetons_entree, conso.jetons_sortie, conso.aboutie) == (300, 20, True)
    assert conso.demande == demande and conso.competence == CODE
    assert conso.modele == "claude-haiku-5-5"
    # Rien n'est appliqué : une proposition attend la décision de l'utilisateur.
    assert Proposition.objects.get(demande=demande).statut == "proposee"
    tache.refresh_from_db()
    assert tache.libelle == "Tâche fictive"
    # Ni le texte envoyé ni la clé dans les journaux.
    assert TEMOIN not in json.dumps(list(Journal.objects.values("detail")), default=str)
    assert TEMOIN not in caplog.text and CLE not in caplog.text
    assert TEMOIN in faux.appels[0]["messages"][0]["content"]  # il est bien parti, lui


def test_refus_echec_definitif_jetons_comptes(tache, faux, cle):
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    faux.reponses.append(message("", stop_reason="refusal", entree=40, sortie=2))
    demande = services.traiter(demande, client=services.client_payant(bibliotheque=faux))
    assert demande.statut == "echec" and demande.essais == 1
    assert demande.message_erreur == "Le modèle payant a refusé de traiter cette demande."
    conso = ConsommationIA.objects.get()
    assert (conso.jetons_entree, conso.aboutie) == (40, False)


def test_quota_la_demande_attend(tache, faux, cle):
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    faux.reponses.append(faux.RateLimitError(TEMOIN))
    demande = services.traiter(demande, client=services.client_payant(bibliotheque=faux))
    assert demande.statut == "en_attente" and demande.essais_injoignable == 1
    assert "patienter" in demande.message_erreur and TEMOIN not in demande.message_erreur
    assert ConsommationIA.objects.get().jetons_entree == 0


def test_reponse_coupee_nouvel_essai(tache, faux, cle):
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    faux.reponses.append(message('{"libelle": "Li', stop_reason="max_tokens"))
    demande = services.traiter(demande, client=services.client_payant(bibliotheque=faux))
    assert demande.statut == "en_attente" and demande.essais == 1
    assert "coupée" in demande.message_erreur


def test_cle_absente_la_demande_attend(settings, tache, faux):
    settings.ASSISTANT_SIMULE = False
    settings.ASSISTANT_CLIENT_REEL_INTERDIT = False  # faux module : aucun appel possible
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    demande = DemandeIA.objects.create(competence=CODE, entree={"texte": "x"})
    demande = services.traiter(demande)
    assert demande.statut == "en_attente" and demande.essais == 0
    assert demande.message_erreur == ia_claude.MESSAGE_CLE_ABSENTE
    assert faux.clients == [] and faux.appels == []


def test_repli_maison_puis_payant(horloge, tache, faux, cle):
    p = essais.allumer(fournisseur=Fournisseur.REPLI, url=f"http://127.0.0.1:{_port_ferme()}",
                       modele="modele-maison", delai_secondes=5)
    client = services.construire_client(p, bibliotheque=faux)
    assert isinstance(client, ia_claude.ClientIARepli) and client.essayer_maison
    assert isinstance(client.maison, ClientIALocal)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    faux.reponses.append(message_json({"libelle": "Lu par le payant"}))
    demande = services.traiter(demande, client=client)
    assert demande.statut == "terminee" and client.maison_injoignable
    assert ConsommationIA.objects.count() == 1
    # La maison vient de ne pas répondre : les suivantes vont droit au payant…
    assert not services.construire_client(p, bibliotheque=faux).essayer_maison
    # … puis on la réessaie plus tard.
    horloge.avancer(minutes=16)
    assert services.construire_client(p, bibliotheque=faux).essayer_maison


def test_repli_hors_plage_directement_payant(horloge, faux, cle):
    horloge.instant = local(10)
    p = essais.allumer(fournisseur=Fournisseur.REPLI, a_toute_heure=False,
                       url="http://192.168.1.134:1234", modele="m")
    assert not services.construire_client(p, bibliotheque=faux).essayer_maison
    horloge.instant = local(18, 30)
    assert services.construire_client(p, bibliotheque=faux).essayer_maison


def test_repli_sans_cle_la_maison_seule(faux):
    p = essais.allumer(fournisseur=Fournisseur.REPLI, url="http://192.168.1.134:1234",
                       modele="m")
    client = services.construire_client(p, bibliotheque=faux)
    assert client.payant is None


# --- Coût du mois -----------------------------------------------------------------------------------


def test_consommation_du_mois(horloge):
    assert services.consommation_du_mois()["cout_texte"] == "rien"
    ConsommationIA.objects.create(jetons_entree=1_000_000, jetons_sortie=200_000)
    ConsommationIA.objects.create(le=local(10).replace(month=10), jetons_entree=5_000_000)
    total = services.consommation_du_mois()
    assert (total["appels"], total["jetons_entree"], total["jetons_sortie"]) == \
        (1, 1_000_000, 200_000)
    assert total["cout"] == Decimal("0.2")
    assert total["cout_texte"] == "environ 0,20 $ (dollars américains)"
    p = ParametresIA.charger()
    p.prix_entree_million = Decimal("0")
    p.prix_sortie_million = Decimal("0.01")
    assert services.consommation_du_mois(p)["cout_texte"] == \
        "presque rien (moins d'un centime de dollar)"


# --- Écran Plus → Assistant ------------------------------------------------------------------------


def test_ecran_explique_et_ne_montre_jamais_la_cle(connecte, settings, horloge):
    page = _page(connecte, reverse("assistant:ecran"))
    assert AVERTISSEMENT in page
    assert "Modèle de la maison" in page and "Modèle payant (Claude)" in page
    assert "Maison d'abord" in page
    assert "Le modèle payant n'est pas encore installé sur ce poste." in page
    assert "Aucune clé." in page and "Enregistrer la clé" in page
    assert str(settings.DATA_DIR / "secrets") not in page  # plus d'invitation à un fichier
    assert "Aucune lecture par le modèle payant." in page
    dossier = settings.DATA_DIR / "secrets"
    dossier.mkdir()
    (dossier / "anthropic.key").write_text(CLE, encoding="utf-8")
    ConsommationIA.objects.create(jetons_entree=1_000_000, jetons_sortie=200_000)
    page = _page(connecte, reverse("assistant:ecran"))
    assert "la clé est lue dans un fichier sur ce poste" in page and CLE not in page
    assert "Ranger cette clé dans le coffre et effacer le fichier" in page
    assert "environ 0,20 $" in page and "1000000 jetons lus" in page


def test_changer_de_fournisseur_trace_sans_creer_de_dossier(connecte, settings):
    """D120 : la clé se colle sur l'écran ; le dossier « secrets » n'est plus créé d'office
    (il invitait à déposer la clé en clair sur le disque)."""
    ParametresIA.objects.update_or_create(pk=1, defaults={"fournisseur": "maison"})  # D132
    reponse = connecte.post(reverse("assistant:parametre", args=["fournisseur"]),
                            {"fournisseur": "payant"})
    assert reponse.status_code == 200
    assert ParametresIA.charger().fournisseur == "payant"
    trace = Journal.objects.get(action="ia_fournisseur")
    assert trace.detail == {"ancien": "maison", "nouveau": "payant"}
    assert not (settings.DATA_DIR / "secrets").exists()
    # Retour à la maison : tracé aussi.
    connecte.post(reverse("assistant:parametre", args=["fournisseur"]), {"fournisseur": "maison"})
    assert Journal.objects.filter(action="ia_fournisseur").count() == 2
    assert connecte.post(reverse("assistant:parametre", args=["fournisseur"]),
                         {"fournisseur": "autre"}).status_code == 422


def test_reglages_du_modele_payant(connecte):
    url = reverse("assistant:parametre", args=["modele_payant"])
    assert connecte.post(url, {"modele_payant": "Claude Haiku !"}).status_code == 422
    assert connecte.post(url, {"modele_payant": "claude-sonnet-5-5"}).status_code == 200
    assert ParametresIA.charger().modele_payant == "claude-sonnet-5-5"
    reponse = connecte.post(reverse("assistant:parametre", args=["prix_entree_million"]),
                            {"prix_entree_million": "0,200"})
    assert reponse.status_code == 200
    assert ParametresIA.charger().prix_entree_million == Decimal("0.200")


def test_tester_la_connexion_sans_appel_payant(connecte, _isolement, faux):
    essais.allumer(fournisseur=Fournisseur.PAYANT)
    html = html_module.unescape(connecte.post(reverse("assistant:tester")).content.decode())
    assert "n'appelle pas le modèle payant" in html and "aucune clé" in html
    assert "manage.py assistant_essai_payant --reel" in html
    _isolement.ecrire(cle_payant.NOM_COFFRE, CLE)
    html = html_module.unescape(connecte.post(reverse("assistant:tester")).content.decode())
    assert "prêt" in html and "clé enregistrée dans le coffre de Windows" in html
    assert CLE not in html
    assert not DemandeIA.objects.exists()
    assert faux.clients == [] and faux.appels == []
    assert Journal.objects.filter(action="ia_test_connexion",
                                  detail__resultat="payant_pret").exists()


def test_etat_dit_a_toute_heure_pour_le_payant(connecte, horloge):
    horloge.instant = local(10)
    essais.allumer(fournisseur=Fournisseur.PAYANT, a_toute_heure=False)
    page = _page(connecte, reverse("assistant:ecran") + "?fragment=etat")
    assert "à toute heure (modèle payant)" in page and "en pause" not in page


# --- Commande d'essai réel ----------------------------------------------------------------------------


def test_commande_sans_reel_n_envoie_rien(faux, cle):
    sortie = StringIO()
    call_command("assistant_essai_payant", "--image", stdout=sortie)
    texte = sortie.getvalue()
    assert "Rien n'a été envoyé" in texte and "PATIENT FICTIF" in texte
    assert "présente" in texte and CLE not in texte
    assert faux.clients == [] and faux.appels == []


def test_commande_reelle_interdite_en_test(faux, cle):
    with pytest.raises(CommandError, match="interdit"):
        call_command("assistant_essai_payant", "--reel", stdout=StringIO())
    assert faux.appels == []


def test_commande_reelle_avec_le_faux_module(settings, faux, cle):
    settings.ASSISTANT_CLIENT_REEL_INTERDIT = False  # faux module : aucun appel possible
    faux.reponses += [message_json({"reponse": "OK"}, entree=12, sortie=4),
                      message_json({"nom_patient": "PATIENT FICTIF"}, entree=900, sortie=9)]
    sortie = StringIO()
    call_command("assistant_essai_payant", "--reel", "--image", stdout=sortie)
    texte = sortie.getvalue()
    assert "jetons lus : 12" in texte and "{'reponse': 'OK'}" in texte
    assert "PATIENT FICTIF" in texte and CLE not in texte
    question, lecture = faux.appels
    assert question["messages"][0]["content"] == "Réponds par le mot OK."
    assert question["output_config"]["format"]["schema"]["required"] == ["reponse"]
    bloc_image = lecture["messages"][0]["content"][0]
    assert bloc_image["source"]["media_type"] == "image/png"
    assert base64.standard_b64decode(bloc_image["source"]["data"]).startswith(b"\x89PNG")
    assert ConsommationIA.objects.filter(competence="assistant.essai_payant").count() == 2
    assert Journal.objects.filter(action="ia_essai_payant", detail__resultat="ok").count() == 2


def test_commande_reelle_echec_explique(settings, faux, cle):
    settings.ASSISTANT_CLIENT_REEL_INTERDIT = False
    faux.reponses.append(faux.AuthenticationError(CLE))
    with pytest.raises(CommandError, match="Clé du modèle payant refusée") as erreur:
        call_command("assistant_essai_payant", "--reel", stdout=StringIO())
    assert CLE not in str(erreur.value)


def test_commande_bibliotheque_absente(settings, cle):
    settings.ASSISTANT_CLIENT_REEL_INTERDIT = False
    with pytest.raises(CommandError, match="pas encore installé"):
        call_command("assistant_essai_payant", "--reel", stdout=StringIO())


def test_image_fictive_est_un_png_valide():
    png = commande.image_fictive()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    largeur, hauteur = struct.unpack(">II", png[16:24])
    debut = png.index(b"IDAT") + 4
    taille = struct.unpack(">I", png[debut - 8:debut - 4])[0]
    brut = zlib.decompress(png[debut:debut + taille])
    assert len(brut) == hauteur * (largeur + 1)
    assert b"\x00" in brut and b"\xff" in brut  # du texte noir sur fond blanc
