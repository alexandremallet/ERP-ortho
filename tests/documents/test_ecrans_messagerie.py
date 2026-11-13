"""Écrans « Messagerie » et « Envois » : session exigée, mot de passe jamais renvoyé ni
journalisé, test de connexion sans envoi, message d'essai vers l'expéditeur seulement et
après confirmation, journal des envois, réessayer, annuler, « Je l'ai envoyé ».

CoffreMemoire partout ; faux serveur SMTP local ; aucune connexion hors de 127.0.0.1."""
import json
import logging
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.documents import envois, messagerie
from apps.documents.models import Envoi, ModeMessagerie, ParametresMessagerie, StatutEnvoi
from apps.referentiels.models import Contact, TypeContact
from apps.sauvegarde.coffre import CoffreMemoire
from apps.socle.edition import url_edition
from apps.socle.models import Journal
from connecteurs import brouillon as module_brouillon
from connecteurs import registre
from connecteurs.simulation import MessagerieSimulee
from tests.connecteurs.faux_smtp import port_ferme

pytestmark = pytest.mark.django_db

MOT_DE_PASSE_COMPTE = "Fictif-mot-de-passe-2026"
MDP = "Mdp-messagerie-fictif-Zebre-77"
AUTRE_MDP = "Autre-mdp-fictif-Okapi-88"
IDENT = "cabinet@exemple.invalid"


@pytest.fixture
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    return Path(settings.DATA_DIR)


@pytest.fixture
def coffre(monkeypatch):
    c = CoffreMemoire()
    monkeypatch.setattr(messagerie, "_coffre", lambda: c)
    return c


@pytest.fixture
def utilisateur(db):
    compte = get_user_model().objects.create_user(username="gestion-fictive",
                                                  password=MOT_DE_PASSE_COMPTE)
    compte.groups.add(Group.objects.get(name="Gestionnaire"))
    return compte


@pytest.fixture
def connecte(client, utilisateur, donnees, coffre):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE_COMPTE)
    return client


@pytest.fixture
def serveur(faux_serveur):
    return faux_serveur(identifiant=IDENT, mot_de_passe=MDP)


@pytest.fixture
def parametres(donnees, serveur, certificats, settings):
    settings.MESSAGERIE_SMTP_AUTORITES = str(certificats.autorite)
    p = ParametresMessagerie.charger()
    p.mode = ModeMessagerie.SMTP
    p.expediteur_adresse = IDENT
    p.smtp_hote = "127.0.0.1"
    p.smtp_port = serveur.port
    p.smtp_identifiant = IDENT
    p.smtp_delai_s = 5
    p.save()
    return p


@pytest.fixture
def payeur(db):
    return Contact.objects.create(type=TypeContact.AIDANT, nom="Aidante", prenom="Claire",
                                  email="claire.aidante@exemple.invalid")


def _journal() -> str:
    return json.dumps(list(Journal.objects.values("action", "detail")), ensure_ascii=False)


def _page(reponse) -> str:
    return reponse.content.decode()


# --- Session -----------------------------------------------------------------------------


def test_session_exigee(client, utilisateur, donnees, coffre, payeur):
    envoi = envois.preparer(canal="email", destinataire=payeur, corps="x")
    connexion = reverse("socle:connexion")
    for methode, nom, kwargs, donnees_post in (
            ("get", "envois", {}, None), ("get", "messagerie", {}, None),
            ("post", "mot_de_passe", {}, {"mot_de_passe": MDP, "confirmation": MDP}),
            ("post", "oublier_mot_de_passe", {}, {}), ("post", "tester", {}, {}),
            ("post", "preparer_essai", {}, {}), ("get", "essai", {"pk": envoi.pk}, None),
            ("post", "confirmer_essai", {"pk": envoi.pk}, {"confirme": "on"}),
            ("post", "reessayer", {"pk": envoi.pk}, {}), ("post", "annuler", {"pk": envoi.pk}, {}),
            ("post", "noter_envoye", {"pk": envoi.pk}, {}),
            ("post", "rouvrir", {"pk": envoi.pk}, {})):
        reponse = getattr(client, methode)(reverse(f"documents:{nom}", kwargs=kwargs),
                                           donnees_post)
        assert reponse.status_code == 302 and reponse["Location"].startswith(connexion), nom
    assert coffre.lire(messagerie.NOM_MOT_DE_PASSE) is None
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.A_CONFIRMER


# --- Écran Messagerie ----------------------------------------------------------------------


def test_ecran_initial_simulation_et_raisons(connecte):
    page = _page(connecte.get(reverse("documents:messagerie")))
    assert "SIMULATION : aucun message ne quitte le poste" in page
    assert "Garde-fou global actif" in page and "ORTHO_CONNECTEURS_REELS" in page
    assert "Mode « Simulation » choisi" in page
    assert "non défini" in page
    assert "mot de passe d&#x27;application" in page or "mot de passe d'application" in page
    assert "confirmation supplémentaire" in page
    assert 'hx-post="/edition/documents/parametresmessagerie/1/smtp_hote/"' in page
    assert 'name="mot_de_passe"' in page and "Tester la connexion" in page


def test_ecran_configuration_incomplete(connecte, settings):
    settings.CONNECTEURS_MODE_SIMULATION = False
    p = ParametresMessagerie.charger()
    p.mode = ModeMessagerie.SMTP
    p.save()
    page = _page(connecte.get(reverse("documents:messagerie")))
    assert "SIMULATION" in page and "Configuration incomplète" in page
    assert "Garde-fou global actif" not in page
    assert "adresse de l&#x27;expéditeur" in page or "adresse de l'expéditeur" in page


def test_ecran_reel(connecte, parametres, coffre, settings):
    coffre.ecrire(messagerie.NOM_MOT_DE_PASSE, MDP)
    settings.CONNECTEURS_MODE_SIMULATION = False
    page = _page(connecte.get(reverse("documents:messagerie")))
    assert "MESSAGERIE RÉELLE" in page and "SIMULATION : aucun" not in page
    assert MDP not in page


def test_mot_de_passe_range_jamais_renvoye_ni_journalise(connecte, coffre, caplog):
    with caplog.at_level(logging.DEBUG):
        reponse = connecte.post(reverse("documents:mot_de_passe"),
                                {"mot_de_passe": MDP, "confirmation": MDP}, follow=True)
    assert coffre.lire(messagerie.NOM_MOT_DE_PASSE) == MDP
    page = _page(reponse)
    assert "défini" in page and "non défini" not in page and MDP not in page
    # Remplacement, puis saisies différentes : rien ne change, rien n'est renvoyé.
    with caplog.at_level(logging.DEBUG):
        reponse = connecte.post(reverse("documents:mot_de_passe"),
                                {"mot_de_passe": AUTRE_MDP, "confirmation": AUTRE_MDP + "x"})
    assert reponse.status_code == 422 and AUTRE_MDP not in _page(reponse)
    assert "diffèrent" in _page(reponse)
    assert coffre.lire(messagerie.NOM_MOT_DE_PASSE) == MDP
    assert MDP not in _journal() and AUTRE_MDP not in _journal()
    assert MDP not in caplog.text and AUTRE_MDP not in caplog.text
    assert Journal.objects.filter(action="messagerie_mot_de_passe").count() == 1
    assert MDP not in _page(connecte.get(reverse("documents:messagerie")))


def test_oublier_le_mot_de_passe(connecte, coffre):
    coffre.ecrire(messagerie.NOM_MOT_DE_PASSE, MDP)
    page = _page(connecte.post(reverse("documents:oublier_mot_de_passe"), follow=True))
    assert coffre.lire(messagerie.NOM_MOT_DE_PASSE) is None
    assert "effacé" in page and "non défini" in page
    page = _page(connecte.post(reverse("documents:oublier_mot_de_passe"), follow=True))
    assert "Aucun mot de passe n&#x27;était défini" in page or "Aucun mot de passe" in page
    assert Journal.objects.filter(action="messagerie_mot_de_passe_oublie").count() == 2


def test_coffre_indisponible(connecte, monkeypatch):
    from apps.sauvegarde.coffre import ErreurCoffre

    class CoffreEnPanne:
        def lire(self, nom):
            raise ErreurCoffre("panne")

        def ecrire(self, nom, valeur):
            raise ErreurCoffre("panne")

    monkeypatch.setattr(messagerie, "_coffre", lambda: CoffreEnPanne())
    page = _page(connecte.get(reverse("documents:messagerie")))
    assert "ne répond pas" in page
    page = _page(connecte.post(reverse("documents:mot_de_passe"),
                               {"mot_de_passe": MDP, "confirmation": MDP}, follow=True))
    assert "a refusé" in page and MDP not in page


def test_tester_connexion_refuse_sous_le_garde_fou(connecte, parametres, coffre, serveur):
    coffre.ecrire(messagerie.NOM_MOT_DE_PASSE, MDP)
    page = _page(connecte.post(reverse("documents:tester"), follow=True))
    assert "Aucune connexion n&#x27;est tentée" in page or "Aucune connexion" in page
    assert serveur.commandes == []


def test_tester_connexion_sans_envoi(connecte, parametres, coffre, serveur, settings):
    coffre.ecrire(messagerie.NOM_MOT_DE_PASSE, MDP)
    settings.CONNECTEURS_MODE_SIMULATION = False
    page = _page(connecte.post(reverse("documents:tester"), follow=True))
    assert "Test réussi" in page and "Aucun message n&#x27;a été envoyé" in page
    assert serveur.messages == [] and serveur.authentifications == [(IDENT, MDP)]
    assert not any(c.startswith(("MAIL", "RCPT", "DATA")) for c in serveur.commandes)
    assert Journal.objects.get(action="messagerie_test_connexion").detail == {"issue": "ok"}
    # Mode « simulation » : le test se fait quand même, avant d'activer.
    parametres.mode = ModeMessagerie.SIMULATION
    parametres.save()
    assert "Test réussi" in _page(connecte.post(reverse("documents:tester"), follow=True))


def test_tester_connexion_echecs_en_clair(connecte, parametres, coffre, faux_serveur, settings,
                                          caplog):
    settings.CONNECTEURS_MODE_SIMULATION = False
    coffre.ecrire(messagerie.NOM_MOT_DE_PASSE, AUTRE_MDP)  # mauvais mot de passe
    with caplog.at_level(logging.DEBUG):
        page = _page(connecte.post(reverse("documents:tester"), follow=True))
    assert "Échec du test" in page and "Authentification refusée" in page
    assert AUTRE_MDP not in page and AUTRE_MDP not in caplog.text and AUTRE_MDP not in _journal()
    parametres.smtp_port = port_ferme()
    parametres.save()
    page = _page(connecte.post(reverse("documents:tester"), follow=True))
    assert "Échec du test" in page and "Connexion refusée" in page
    issues = list(Journal.objects.filter(action="messagerie_test_connexion")
                  .order_by("pk").values_list("detail__issue", flat=True))
    assert issues == ["refus", "reseau"]


def test_edition_en_ligne_regle_aucune_securite(connecte):
    p = ParametresMessagerie.charger()
    p.smtp_hote = "smtp.exemple.invalid"
    p.save()
    reponse = connecte.post(url_edition(p, "smtp_securite"), {"smtp_securite": "aucune"})
    assert reponse.status_code == 422 and "127.0.0.1" in _page(reponse)
    assert ParametresMessagerie.charger().smtp_securite == "starttls"
    p.smtp_hote = "127.0.0.1"
    p.save()
    assert connecte.post(url_edition(p, "smtp_securite"),
                         {"smtp_securite": "aucune"}).status_code == 200
    reponse = connecte.post(url_edition(p, "smtp_hote"), {"smtp_hote": "smtp.exemple.invalid"})
    assert reponse.status_code == 422 and "127.0.0.1" in _page(reponse)
    reponse = connecte.post(url_edition(p, "expediteur_adresse"),
                            {"expediteur_adresse": "a@exemple.invalid\r\nBcc: b@exemple.invalid"})
    assert reponse.status_code == 422
    assert connecte.post(url_edition(p, "expediteur_adresse"),
                         {"expediteur_adresse": IDENT}).status_code == 200
    assert ParametresMessagerie.charger().expediteur_adresse == IDENT


# --- Message d'essai -------------------------------------------------------------------------


def test_essai_seulement_vers_l_expediteur_et_apres_confirmation(connecte, donnees):
    p = ParametresMessagerie.charger()
    p.expediteur_adresse = IDENT
    p.save()
    reponse = connecte.post(reverse("documents:preparer_essai"),
                            {"adresse": "autre@exemple.invalid"})
    envoi = Envoi.objects.get()
    assert reponse["Location"] == reverse("documents:essai", kwargs={"pk": envoi.pk})
    assert envoi.adresse == IDENT and envoi.statut == StatutEnvoi.A_CONFIRMER
    boite = donnees / "simulation" / "boite_envoi"
    page = _page(connecte.get(reponse["Location"]))
    assert IDENT in page and "SIMULATION" in page and "Confirmer et envoyer" in page
    assert not boite.exists()
    # Sans la case cochée : rien ne part.
    reponse = connecte.post(reverse("documents:confirmer_essai", kwargs={"pk": envoi.pk}), {})
    assert reponse.status_code == 422 and not boite.exists()
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.A_CONFIRMER
    # Confirmé : part (en simulation ici).
    page = _page(connecte.post(reverse("documents:confirmer_essai", kwargs={"pk": envoi.pk}),
                               {"confirme": "on"}, follow=True))
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    assert len(list(boite.glob("*.eml"))) == 1 and "simulation" in page
    # Deuxième confirmation : rien ne repart.
    connecte.post(reverse("documents:confirmer_essai", kwargs={"pk": envoi.pk}),
                  {"confirme": "on"})
    assert len(list(boite.glob("*.eml"))) == 1


def test_essai_reel_recu_par_l_expediteur(connecte, parametres, coffre, serveur, settings):
    coffre.ecrire(messagerie.NOM_MOT_DE_PASSE, MDP)
    settings.CONNECTEURS_MODE_SIMULATION = False
    envoi_url = connecte.post(reverse("documents:preparer_essai"))["Location"]
    assert serveur.commandes == []
    assert "ENVOI RÉEL" in _page(connecte.get(envoi_url))
    pk = Envoi.objects.get().pk
    connecte.post(reverse("documents:confirmer_essai", kwargs={"pk": pk}), {"confirme": "on"})
    (recu,) = serveur.messages
    assert recu.destinataires == [IDENT]
    envoi = Envoi.objects.get(pk=pk)
    assert envoi.statut == StatutEnvoi.ENVOYE and not envoi.simule


def test_essai_annule_si_l_expediteur_change(connecte, donnees):
    p = ParametresMessagerie.charger()
    p.expediteur_adresse = IDENT
    p.save()
    connecte.post(reverse("documents:preparer_essai"))
    envoi = Envoi.objects.get()
    p.expediteur_adresse = "autre@exemple.invalid"
    p.save()
    assert "a changé" in _page(connecte.get(reverse("documents:essai", kwargs={"pk": envoi.pk})))
    connecte.post(reverse("documents:confirmer_essai", kwargs={"pk": envoi.pk}),
                  {"confirme": "on"})
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.ANNULE
    assert not (donnees / "simulation").exists()


def test_essai_sans_expediteur(connecte):
    page = _page(connecte.post(reverse("documents:preparer_essai"), follow=True))
    assert "Renseignez d&#x27;abord" in page or "Renseignez d'abord" in page
    assert not Envoi.objects.exists()


def test_essai_page_refuse_un_autre_envoi(connecte, payeur):
    envoi = envois.preparer(canal="email", destinataire=payeur, corps="x")
    assert connecte.get(reverse("documents:essai", kwargs={"pk": envoi.pk})).status_code == 404
    reponse = connecte.post(reverse("documents:confirmer_essai", kwargs={"pk": envoi.pk}),
                            {"confirme": "on"})
    assert reponse.status_code == 404
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.A_CONFIRMER


# --- Écran Envois ---------------------------------------------------------------------------


def test_journal_des_envois_et_filtres(connecte, payeur, utilisateur, donnees):
    a = envois.preparer(canal="email", destinataire=payeur, objet="FICTIF Alice – F-0001",
                        corps="x")
    b = envois.expedier(envois.confirmer(
        envois.preparer(canal="email", destinataire=payeur, objet="Relance FICTIF", corps="y"),
        utilisateur))
    page = _page(connecte.get(reverse("documents:envois")))
    assert "claire.aidante@exemple.invalid" in page and "FICTIF Alice – F-0001" in page
    assert "SIMULATION : aucun message ne quitte le poste" in page
    assert "simulé" in page and f"envoi-{a.pk}" in page and f"envoi-{b.pk}" in page
    page = _page(connecte.get(reverse("documents:envois") + "?statut=envoye"))
    assert f'id="envoi-{b.pk}"' in page and f'id="envoi-{a.pk}"' not in page
    page = _page(connecte.get(reverse("documents:envois") + "?canal=sms"))
    assert "Aucun envoi" in page
    # Adresse et objet : sur l'écran, jamais au journal d'audit.
    assert "claire" not in _journal().lower() and "FICTIF" not in _journal()


def test_reessayer_un_envoi_en_attente(connecte, payeur, utilisateur, donnees):
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        envoi = envois.expedier(envois.confirmer(
            envois.preparer(canal="email", destinataire=payeur, corps="x"), utilisateur))
        assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU
        page = _page(connecte.get(reverse("documents:envois")))
        assert "En attente du réseau" in page and "Réessayer" in page and "injoignable" in page
        page = _page(connecte.post(reverse("documents:reessayer", kwargs={"pk": envoi.pk}),
                                   {"suite": "?statut=en_attente_reseau"}, follow=True))
        assert "toujours pas de connexion" in page
        faux.hors_ligne = False
        reponse = connecte.post(reverse("documents:reessayer", kwargs={"pk": envoi.pk}),
                                {"suite": "?statut=en_attente_reseau"})
        assert reponse["Location"] == reverse("documents:envois") + "?statut=en_attente_reseau"
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.ENVOYE
    assert len(faux.envoyes) == 1
    # Déjà parti : rien à réessayer.
    with registre.remplacer(messagerie=faux):
        connecte.post(reverse("documents:reessayer", kwargs={"pk": envoi.pk}))
    assert len(faux.envoyes) == 1


def test_annuler_avant_envoi(connecte, payeur, utilisateur, donnees):
    envoi = envois.preparer(canal="email", destinataire=payeur, corps="x")
    page = _page(connecte.post(reverse("documents:annuler", kwargs={"pk": envoi.pk}),
                               follow=True))
    assert "annulé" in page and Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.ANNULE
    parti = envois.expedier(envois.confirmer(
        envois.preparer(canal="email", destinataire=payeur, corps="x"), utilisateur))
    connecte.post(reverse("documents:annuler", kwargs={"pk": parti.pk}))
    assert Envoi.objects.get(pk=parti.pk).statut == StatutEnvoi.ENVOYE


def test_redirection_suite_reste_locale(connecte, payeur):
    envoi = envois.preparer(canal="email", destinataire=payeur, corps="x")
    reponse = connecte.post(reverse("documents:annuler", kwargs={"pk": envoi.pk}),
                            {"suite": "//exemple.invalid/"})
    assert reponse["Location"] == reverse("documents:envois")


def test_brouillon_je_l_ai_envoye(connecte, parametres, payeur, utilisateur, settings,
                                  monkeypatch, tmp_path):
    lances = []
    monkeypatch.setattr(module_brouillon, "ouvrir_avec_le_logiciel_par_defaut", lances.append)
    settings.CONNECTEURS_MODE_SIMULATION = False
    parametres.mode = ModeMessagerie.BROUILLON
    parametres.dossier_brouillons = str(tmp_path / "brouillons")
    parametres.save()
    envoi = envois.expedier(envois.confirmer(
        envois.preparer(canal="email", destinataire=payeur, corps="x"), utilisateur))
    assert envoi.brouillon_cree and len(lances) == 1
    page = _page(connecte.get(reverse("documents:envois")))
    assert "À envoyer depuis la messagerie" in page and "Je l'ai envoyé" in page
    assert "Réessayer" not in page
    connecte.post(reverse("documents:rouvrir", kwargs={"pk": envoi.pk}))
    assert len(lances) == 2
    connecte.post(reverse("documents:noter_envoye", kwargs={"pk": envoi.pk}))
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.detail == "manuel"
    # Hors brouillon : refusé.
    autre = envois.preparer(canal="email", destinataire=payeur, corps="x")
    connecte.post(reverse("documents:noter_envoye", kwargs={"pk": autre.pk}))
    assert Envoi.objects.get(pk=autre.pk).statut == StatutEnvoi.A_CONFIRMER
