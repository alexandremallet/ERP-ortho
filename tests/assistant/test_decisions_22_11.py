"""Décisions de l'utilisateur du 22/11/2026 (questions 39 et 40) appliquées à l'assistant.

- D120 « trouve un moyen pour que je rentre la clé dans le logiciel puis qu'elle soit
  stockée chiffrée » : la clé se colle sur l'écran et part dans le coffre de Windows ;
  jamais réaffichée, jamais dans la base, la session, un journal ou l'audit.
- D121 « de 18H a 20H le modele peut tourner à fond […], de 23H a 6H aussi si besoin » :
  deux plages de travail pour l'ordinateur de la maison.
- D122 « Montre-les voir » : les aides à la demande sont affichées par défaut.

Coffre EN MÉMOIRE seulement (jamais celui de Windows), faux module `anthropic`, clé FICTIVE,
heure simulée : aucun appel réseau ni payant."""
import html as html_module
import importlib
import json
import logging
import sys
from datetime import datetime

import pytest
from django.apps import apps as registre_django
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.urls import reverse
from django.utils import timezone
from django.views.debug import SafeExceptionReporterFilter

from apps.assistant import cle as cle_payant
from apps.assistant import essais, plage, services, views
from apps.assistant.models import Fournisseur, ParametresIA
from apps.sauvegarde.coffre import CoffreMemoire, ErreurCoffre
from apps.socle.models import Journal
from connecteurs import ia_claude
from tests.connecteurs import faux_anthropic
from tests.connecteurs.faux_anthropic import message

pytestmark = pytest.mark.django_db

CLE = "sk-ant-cle-fictive-de-test-0123456789abcdef"
AUTRE_CLE = "sk-ant-autre-cle-fictive-9876543210fedcba"
CLE_FICHIER = "sk-ant-cle-fictive-du-fichier-00000000000"


class CoffreEnPanne(CoffreMemoire):
    def lire(self, nom):
        raise ErreurCoffre("Gestionnaire d'identifiants indisponible (Essai).")

    def ecrire(self, nom, valeur):
        raise ErreurCoffre("Écriture refusée (Essai).")

    def effacer(self, nom):
        raise ErreurCoffre("Effacement refusé (Essai).")


@pytest.fixture(autouse=True)
def coffre(monkeypatch, settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DATA_DIR.mkdir()
    monkeypatch.delenv(cle_payant.VARIABLE_FICHIER_CLE, raising=False)
    monkeypatch.setattr(services, "_maison_muette_jusqu_a", None)
    monkeypatch.setitem(sys.modules, "anthropic", None)
    memoire = CoffreMemoire()
    monkeypatch.setattr(cle_payant, "_coffre", lambda: memoire)
    return memoire


@pytest.fixture
def fichier_cle(settings):
    dossier = settings.DATA_DIR / "secrets"
    dossier.mkdir(exist_ok=True)
    chemin = dossier / "anthropic.key"
    chemin.write_text(CLE_FICHIER + "\n", encoding="utf-8")
    return chemin


def local(heure, minute=0, jour=22):
    return timezone.make_aware(datetime(2026, 11, jour, heure, minute))


def _page(client, url=None):
    reponse = client.get(url or reverse("assistant:ecran"))
    return html_module.unescape(reponse.content.decode())


def _poster_cle(client, texte):
    return client.post(reverse("assistant:cle_enregistrer"), {"cle": texte}, follow=True)


def _tout_ce_qui_est_garde() -> str:
    """Base (réglages, journal d'audit, sessions décodées) : la clé ne doit y être nulle part."""
    morceaux = [json.dumps(list(ParametresIA.objects.values()), default=str),
                json.dumps(list(Journal.objects.values()), default=str)]
    for session in Session.objects.all():
        morceaux.append(json.dumps(SessionStore().decode(session.session_data), default=str))
    return "\n".join(morceaux)


# =============================================================================================
# D120 — la clé se saisit dans le logiciel et elle est rangée dans le coffre
# =============================================================================================


def test_controle_de_forme():
    assert ia_claude.controler_forme_cle(f"  {CLE}\r\n") == CLE
    for texte, morceau in [("", "Collez la clé"), ("   ", "Collez la clé"),
                           ("sk-ant deux morceaux-0123456789", "ni espace"),
                           ("sk-ant-0123\n456789-abcdefghij", "ni espace"),
                           ("sk-ant-clé-accentuée-0123456789", "caractères inattendus"),
                           ("sk-ant-courte", "trop courte"), ("x" * 501, "trop long")]:
        with pytest.raises(ValueError, match=morceau) as erreur:
            ia_claude.controler_forme_cle(texte)
        assert (texte.strip() or "§") not in str(erreur.value)  # jamais la saisie


def test_enregistrer_la_cle_puis_jamais_reaffichee(connecte, coffre, horloge, caplog):
    horloge.instant = local(19, 50)
    caplog.set_level(logging.DEBUG)
    page = _page(connecte)
    assert "Aucune clé." in page and "Enregistrer la clé" in page
    reponse = _poster_cle(connecte, CLE)
    page = html_module.unescape(reponse.content.decode())
    assert reponse.redirect_chain[-1][0].endswith(reverse("assistant:ecran") + "#assistant-cle")
    assert coffre.lire(cle_payant.NOM_COFFRE) == CLE
    assert "Clé enregistrée dans le coffre de Windows. Elle ne sera plus jamais affichée." in page
    assert "Clé enregistrée le 22/11/2026 à 19 h 50." in page
    assert "Remplacer" in page and "Retirer la clé" in page
    # Ni en entier ni en partie.
    for morceau in (CLE, CLE[-6:], CLE[:12], "0123456789abcdef"):
        assert morceau not in page
    assert CLE not in _tout_ce_qui_est_garde() and CLE not in caplog.text
    trace = Journal.objects.get(action="ia_cle_enregistree")
    assert trace.detail == {"remplacement": False}
    assert ParametresIA.charger().cle_enregistree_le == local(19, 50)


def test_champ_de_saisie_masque_sans_micro(connecte):
    page = _page(connecte)
    debut = page.index('id="assistant-cle-saisie"')
    balise = page[page.rindex("<input", 0, debut):page.index(">", debut)]
    assert 'type="password"' in balise and 'autocomplete="off"' in balise
    assert "data-sans-dictee" in balise and 'name="cle"' in balise
    assert 'value=' not in balise  # le champ revient toujours vide


def test_reponses_non_mises_en_cache(connecte):
    for reponse in (connecte.get(reverse("assistant:ecran")),
                    connecte.post(reverse("assistant:cle_enregistrer"), {"cle": CLE}),
                    connecte.post(reverse("assistant:cle_retirer"))):
        assert "no-store" in reponse["Cache-Control"]
        assert "no-cache" in reponse["Cache-Control"]  # never_cache


def test_vue_masque_la_cle_dans_les_rapports_d_erreur(rf, utilisateur, coffre):
    requete = rf.post(reverse("assistant:cle_enregistrer"), {"cle": CLE})
    requete.user = utilisateur
    requete.session = SessionStore()
    requete._messages = FallbackStorage(requete)
    views.cle_enregistrer(requete)
    filtre = SafeExceptionReporterFilter()
    assert filtre.get_post_parameters(requete)["cle"] == filtre.cleansed_substitute
    assert coffre.lire(cle_payant.NOM_COFFRE) == CLE


def test_cle_de_forme_refusee_rien_n_est_garde(connecte, coffre):
    texte = "sk-ant cle avec des espaces 0123456789"
    page = html_module.unescape(_poster_cle(connecte, texte).content.decode())
    assert "Clé non enregistrée : La clé ne doit contenir ni espace" in page
    assert texte not in page and coffre.lire(cle_payant.NOM_COFFRE) is None
    assert not Journal.objects.filter(action="ia_cle_enregistree").exists()
    assert texte not in _tout_ce_qui_est_garde()


def test_remplacer_puis_retirer(connecte, coffre):
    _poster_cle(connecte, CLE)
    page = html_module.unescape(_poster_cle(connecte, AUTRE_CLE).content.decode())
    assert "Nouvelle clé enregistrée" in page and AUTRE_CLE not in page
    assert coffre.lire(cle_payant.NOM_COFFRE) == AUTRE_CLE
    assert [j.detail for j in Journal.objects.filter(action="ia_cle_enregistree")
            .order_by("pk")] == [{"remplacement": False}, {"remplacement": True}]
    reponse = connecte.post(reverse("assistant:cle_retirer"), follow=True)
    page = html_module.unescape(reponse.content.decode())
    assert "Clé retirée du coffre de Windows" in page and "Aucune clé." in page
    assert coffre.lire(cle_payant.NOM_COFFRE) is None
    assert ParametresIA.charger().cle_enregistree_le is None
    assert Journal.objects.get(action="ia_cle_retiree").detail == {"efface": True}
    page = html_module.unescape(connecte.post(reverse("assistant:cle_retirer"),
                                              follow=True).content.decode())
    assert "Aucune clé n'était enregistrée dans le coffre." in page


def test_coffre_en_panne(connecte, monkeypatch):
    monkeypatch.setattr(cle_payant, "_coffre", lambda: CoffreEnPanne())
    page = _page(connecte)
    assert "Le coffre de Windows ne répond pas." in page
    page = html_module.unescape(_poster_cle(connecte, CLE).content.decode())
    assert "Le coffre de Windows a refusé d'enregistrer la clé : rien n'a été changé." in page
    assert CLE not in page and not Journal.objects.filter(action="ia_cle_enregistree").exists()


def test_ordre_de_lecture_coffre_puis_fichier(coffre, fichier_cle):
    faux = faux_anthropic.fabriquer()
    p = essais.allumer(fournisseur=Fournisseur.PAYANT)

    def cle_utilisee():
        faux.reponses.append(message("OK"))
        services.traiter(services.demander_essai(),
                         client=services.client_payant(p, bibliotheque=faux))
        return faux.clients[-1]["api_key"]

    assert services.etat_payant(p).source == "fichier"
    assert cle_utilisee() == CLE_FICHIER  # le fichier, gardé pour ne rien casser
    coffre.ecrire(cle_payant.NOM_COFFRE, CLE)
    assert services.etat_payant(p).source == "coffre"
    assert cle_utilisee() == CLE  # le coffre d'abord
    fichier_cle.unlink()
    coffre.effacer(cle_payant.NOM_COFFRE)
    with pytest.raises(ia_claude.CleAbsente, match="collez-la sur l'écran"):
        services.client_payant(p, bibliotheque=faux)


def test_ranger_le_fichier_dans_le_coffre(connecte, coffre, fichier_cle, settings):
    page = _page(connecte)
    assert "Ranger cette clé dans le coffre et effacer le fichier" in page
    assert str(settings.DATA_DIR / "secrets") in page and CLE_FICHIER not in page
    assert fichier_cle.exists()  # jamais automatique
    reponse = connecte.post(reverse("assistant:cle_ranger"), follow=True)
    page = html_module.unescape(reponse.content.decode())
    assert "Clé rangée dans le coffre de Windows ; le fichier en clair a été effacé." in page
    assert coffre.lire(cle_payant.NOM_COFFRE) == CLE_FICHIER
    assert not fichier_cle.exists() and CLE_FICHIER not in page
    assert "Ranger cette clé" not in page and "Clé enregistrée le" in page
    assert Journal.objects.get(action="ia_cle_fichier_range").detail == {"resultat": "rangee"}
    assert CLE_FICHIER not in _tout_ce_qui_est_garde()


def test_ranger_quand_le_coffre_a_deja_une_cle(connecte, coffre, fichier_cle):
    coffre.ecrire(cle_payant.NOM_COFFRE, CLE)
    assert "Effacer ce fichier (la clé du coffre est gardée)" in _page(connecte)
    connecte.post(reverse("assistant:cle_ranger"))
    assert coffre.lire(cle_payant.NOM_COFFRE) == CLE and not fichier_cle.exists()


def test_fichier_illisible_jamais_efface(connecte, coffre, fichier_cle):
    fichier_cle.write_text("deux mots", encoding="utf-8")
    page = html_module.unescape(connecte.post(reverse("assistant:cle_ranger"),
                                              follow=True).content.decode())
    assert "rien n'a été rangé ni effacé" in page
    assert fichier_cle.exists() and coffre.lire(cle_payant.NOM_COFFRE) is None


def test_coffre_muet_le_fichier_reste(connecte, fichier_cle, monkeypatch):
    monkeypatch.setattr(cle_payant, "_coffre", lambda: CoffreEnPanne())
    page = html_module.unescape(connecte.post(reverse("assistant:cle_ranger"),
                                              follow=True).content.decode())
    assert "Le fichier n'a pas été effacé." in page and fichier_cle.exists()


def test_fichier_designe_jamais_touche(connecte, coffre, monkeypatch, tmp_path):
    designe = tmp_path / "essai.key"
    designe.write_text(CLE_FICHIER, encoding="utf-8")
    monkeypatch.setenv(cle_payant.VARIABLE_FICHIER_CLE, str(designe))
    page = _page(connecte)
    assert "Une clé d'essai est aussi désignée dans un fichier" in page
    assert "Ranger cette clé" not in page
    connecte.post(reverse("assistant:cle_ranger"))
    assert designe.read_text(encoding="utf-8") == CLE_FICHIER
    assert coffre.lire(cle_payant.NOM_COFFRE) is None


def test_vrai_coffre_jamais_utilise_en_test(monkeypatch):
    monkeypatch.undo()  # le point d'injection d'origine
    assert cle_payant._coffre() is cle_payant._COFFRE_ESSAIS


# =============================================================================================
# D121 — deux plages : 18 h – 20 h et 23 h – 6 h
# =============================================================================================


@pytest.mark.parametrize("heure, minute, dedans", [
    (17, 59, False), (18, 0, True), (20, 0, False), (22, 59, False), (23, 0, True),
    (0, 0, True), (5, 59, True), (6, 0, False),
])
def test_bornes_des_deux_plages(heure, minute, dedans):
    assert plage.dans_la_plage(ParametresIA.charger(), local(heure, minute)) is dedans


def test_textes_et_reprise():
    p = ParametresIA.charger()
    p.fournisseur = Fournisseur.MAISON  # D132 : les heures ne valent que pour la maison
    assert plage.texte_plage(p) == "de 18 h à 20 h et de 23 h à 6 h"
    assert plage.texte_reprise(p, local(10)) == "L'assistant reprendra à 18 h"
    assert plage.texte_reprise(p, local(20, 30)) == "L'assistant reprendra à 23 h"
    assert plage.texte_reprise(p, local(6)) == "L'assistant reprendra à 18 h"
    assert plage.texte_reprise(p, local(0, 30)) == ""
    p.heure_debut_2 = None
    assert plage.texte_plage(p) == "de 18 h à 20 h"
    assert plage.texte_reprise(p, local(20, 30)) == "L'assistant reprendra demain à 18 h"
    assert plage.texte_plage(ParametresIA(heure_debut=22, heure_fin=24, heure_debut_2=0,
                                          heure_fin_2=6)) == "de 22 h à minuit et de minuit à 6 h"


def test_file_ouverte_la_nuit(horloge, tache):
    from .conftest import CODE

    essais.allumer(fournisseur=Fournisseur.MAISON, a_toute_heure=False)  # D132
    horloge.instant = local(21)
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    with essais.reponses_simulees({CODE: {"libelle": "Lu la nuit"}}) as client:
        assert services.traiter_file() == 0
        horloge.instant = local(23, 30)
        assert services.traiter_file() == 1
    assert len(client.requetes) == 1


def test_ecran_deux_lignes_de_reglage(connecte):
    ParametresIA.objects.update_or_create(pk=1, defaults={"fournisseur": Fournisseur.MAISON})
    page = _page(connecte)
    for nom in ("heure_debut", "heure_fin", "heure_debut_2", "heure_fin_2"):
        assert f'name="{nom}"' in page
    assert "L'assistant travaille de" in page and "Et aussi de (facultatif)" in page
    assert '<option value="23" selected>23 h</option>' in page
    assert '<option value="">aucune</option>' in page
    assert "<strong>Heures de travail :</strong> de 18 h à 20 h et de 23 h à 6 h" in page
    reponse = connecte.post(reverse("assistant:parametre", args=["heure_debut_2"]),
                            {"heure_debut_2": ""}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and ParametresIA.charger().heure_debut_2 is None
    assert plage.texte_plage() == "de 18 h à 20 h"
    reponse = connecte.post(reverse("assistant:parametre", args=["heure_debut_2"]),
                            {"heure_debut_2": "22"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and plage.texte_plage() == "de 18 h à 20 h et de 22 h à 6 h"
    reponse = connecte.post(reverse("assistant:parametre", args=["heure_fin_2"]),
                            {"heure_fin_2": "30"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422 and ParametresIA.charger().heure_fin_2 == 6


def test_maison_d_abord_payant_hors_des_deux_plages(horloge, coffre, monkeypatch):
    faux = faux_anthropic.fabriquer()
    monkeypatch.setitem(sys.modules, "anthropic", faux)
    coffre.ecrire(cle_payant.NOM_COFFRE, CLE)
    p = essais.allumer(fournisseur=Fournisseur.REPLI, a_toute_heure=False,
                       url="http://192.168.1.134:1234", modele="m")
    for heure, maison in ((10, False), (19, True), (21, False), (23, True), (3, True),
                          (6, False)):
        horloge.instant = local(heure)
        assert plage.file_ouverte(p)  # payant prêt : la file part à toute heure
        assert services.construire_client(p, bibliotheque=faux).essayer_maison is maison
    coffre.effacer(cle_payant.NOM_COFFRE)
    horloge.instant = local(21)
    assert not plage.file_ouverte(p)  # sans clé : on attend la maison, à 23 h
    assert plage.texte_reprise(p) == "L'assistant reprendra à 23 h"


def test_etat_maison_d_abord(connecte, horloge):
    horloge.instant = local(10)
    essais.allumer(fournisseur=Fournisseur.REPLI, a_toute_heure=False,
                   url="http://192.168.1.134:1234", modele="m")
    page = _page(connecte, reverse("assistant:ecran") + "?fragment=etat")
    assert ("de 18 h à 20 h et de 23 h à 6 h pour le modèle de la maison ; en dehors, le "
            "modèle payant prend le relais") in page


# =============================================================================================
# Migration de données (D121, D122) et D122 — aides affichées
# =============================================================================================


def test_migration_installation_existante():
    migration = importlib.import_module("apps.assistant.migrations.0007_cle_plages_aides")
    ParametresIA.objects.update_or_create(pk=1, defaults={
        "heure_debut": 17, "heure_fin": 21, "heure_debut_2": None, "heure_fin_2": None,
        "a_toute_heure": True, "aides_a_la_demande": False})
    migration.appliquer_decisions(registre_django, None)
    p = ParametresIA.charger()
    assert (p.heure_debut, p.heure_fin, p.heure_debut_2, p.heure_fin_2) == (18, 20, 23, 6)
    assert p.a_toute_heure is False and p.aides_a_la_demande is True


def test_aides_affichees_par_defaut():
    assert ParametresIA().aides_a_la_demande is True
    p = ParametresIA.charger()
    p.active = True
    p.save()
    assert services.aides_a_la_demande() is True
