"""Messagerie réelle derrière `apps.documents.envois` : règle d'activation, envoi SMTP
contre un faux serveur local, attente du réseau, brouillons, tâches, avertissements.

CoffreMemoire partout ; aucune connexion hors de 127.0.0.1 (tests/connecteurs/fixtures_messagerie).
"""
import hashlib
import json
import logging
from datetime import timedelta
from email import message_from_bytes, policy
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.documents import envois, messagerie
from apps.documents.envois import EnvoiNonConfirme
from apps.documents.models import Envoi, ModeMessagerie, ParametresMessagerie, StatutEnvoi
from apps.documents.stockage import ranger
from apps.referentiels.models import Contact, TypeContact
from apps.sauvegarde.coffre import CoffreMemoire
from apps.socle import controles as controles_socle
from apps.socle.models import Journal, Tache
from connecteurs import brouillon as module_brouillon
from connecteurs import registre
from connecteurs.base import ConnecteurReelIndisponible
from connecteurs.simulation import MessagerieSimulee
from connecteurs.smtp import MessagerieSmtp
from tests.connecteurs.faux_smtp import port_ferme

MDP = "Mdp-fictif-tres-secret-42"
IDENT = "cabinet@exemple.invalid"
PDF = b"%PDF-1.4\n% facture fictive\n" + bytes(range(256)) * 4 + b"\n%%EOF\n"
CORPS = "Bonjour, voici la facture FICTIF Alice – F-0001 : 35,35 € (confidentiel)."

pytestmark = pytest.mark.django_db


@pytest.fixture
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    return Path(settings.DATA_DIR)


@pytest.fixture
def coffre(monkeypatch):
    c = CoffreMemoire({messagerie.NOM_MOT_DE_PASSE: MDP})
    monkeypatch.setattr(messagerie, "_coffre", lambda: c)
    return c


@pytest.fixture
def serveur(faux_serveur):
    return faux_serveur(identifiant=IDENT, mot_de_passe=MDP)


@pytest.fixture
def parametres(donnees, coffre, serveur, certificats, settings):
    settings.MESSAGERIE_SMTP_AUTORITES = str(certificats.autorite)
    p = ParametresMessagerie.charger()
    p.mode = ModeMessagerie.SMTP
    p.expediteur_nom = "Cabinet fictif"
    p.expediteur_adresse = IDENT
    p.smtp_hote = "127.0.0.1"
    p.smtp_port = serveur.port
    p.smtp_securite = "starttls"
    p.smtp_identifiant = IDENT
    p.smtp_delai_s = 5
    p.save()
    return p


@pytest.fixture
def reel(parametres, settings):
    """Les trois conditions réunies : garde-fou coupé, mode smtp, configuration complète."""
    settings.CONNECTEURS_MODE_SIMULATION = False
    return parametres


@pytest.fixture
def payeur(db):
    return Contact.objects.create(type=TypeContact.AIDANT, nom="Aidante", prenom="Claire",
                                  email="claire.aidante@exemple.invalid",
                                  adresse_apicrypt="claire@apicrypt.invalid",
                                  adresse_mssante="claire@mssante.invalid")


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="gestion-fictive",
                                                 password="mot-de-passe-fictif")


@pytest.fixture
def facture_pdf(donnees):
    return ranger(PDF, type="facture", nom="F-0001.pdf")


def _envoi(payeur, pieces=(), canal="email"):
    return envois.preparer(canal=canal, destinataire=payeur, objet="FICTIF Alice – F-0001",
                           corps=CORPS, pieces=pieces)


# --- Règle d'activation ------------------------------------------------------------------


def test_simulation_par_defaut(donnees, coffre):
    diagnostic = messagerie.diagnostiquer()
    assert diagnostic.simulation and diagnostic.garde_fou
    assert messagerie.RAISON_GARDE_FOU in diagnostic.raisons
    assert messagerie.RAISON_MODE in diagnostic.raisons
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)
    assert registre.simulation_active("email") is True


def test_reel_seulement_si_les_trois_conditions(reel, settings, serveur):
    diagnostic = messagerie.diagnostiquer()
    assert diagnostic.reel and diagnostic.raisons == ()
    assert isinstance(registre.pour_canal("email"), MessagerieSmtp)
    assert registre.simulation_active("email") is False
    # 1. garde-fou global
    settings.CONNECTEURS_MODE_SIMULATION = True
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)
    assert messagerie.diagnostiquer().raisons == (messagerie.RAISON_GARDE_FOU,)
    settings.CONNECTEURS_MODE_SIMULATION = False
    # 2. mode
    reel.mode = ModeMessagerie.SIMULATION
    reel.save()
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)
    assert messagerie.diagnostiquer().raisons == (messagerie.RAISON_MODE,)
    reel.mode = ModeMessagerie.SMTP
    reel.save()
    assert isinstance(registre.pour_canal("email"), MessagerieSmtp)
    assert serveur.commandes == []  # choisir le connecteur ne se connecte pas


@pytest.mark.parametrize("changements, attendu", [
    ({"expediteur_adresse": ""}, "adresse de l'expéditeur"),
    ({"smtp_hote": ""}, "serveur d'envoi"),
    # Hors boucle locale, l'identifiant est obligatoire (aucune connexion n'est tentée).
    ({"smtp_identifiant": "", "smtp_hote": "smtp.exemple.invalid"}, "identifiant du compte"),
    ({"smtp_hote": "smtp.exemple.invalid", "smtp_securite": "aucune"},
     "« aucune » n'est admise que vers 127.0.0.1"),
    ({"expediteur_adresse": "pas une adresse"}, "valeurs invalides : adresse de l'expéditeur"),
])
def test_configuration_incomplete_simulation_et_raison(reel, serveur, changements, attendu):
    for champ, valeur in changements.items():
        setattr(reel, champ, valeur)
    reel.save()
    diagnostic = messagerie.diagnostiquer()
    assert diagnostic.simulation
    assert any(attendu in r for r in diagnostic.raisons), diagnostic.raisons
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)
    assert registre.simulation_active("email") is True
    assert serveur.commandes == []


def test_relais_local_sans_identifiant(reel, faux_serveur):
    relais = faux_serveur(exiger_auth=False)
    reel.smtp_identifiant, reel.smtp_port = "", relais.port
    reel.save()
    assert messagerie.diagnostiquer().reel


def test_mot_de_passe_absent_simulation(reel, coffre):
    messagerie.oublier_mot_de_passe(coffre)
    diagnostic = messagerie.diagnostiquer()
    assert diagnostic.simulation and diagnostic.mot_de_passe == messagerie.ETAT_ABSENT
    assert any("mot de passe (non défini)" in r for r in diagnostic.raisons)
    assert isinstance(registre.pour_canal("email"), MessagerieSimulee)


def test_mot_de_passe_jamais_en_base(reel):
    noms = {f.name for f in ParametresMessagerie._meta.get_fields()}
    assert not any("passe" in n or "password" in n for n in noms)
    ligne = json.dumps(list(ParametresMessagerie.objects.values()), default=str)
    assert MDP not in ligne


def test_aucune_securite_admise_sur_la_boucle_locale(reel, faux_serveur, coffre):
    clair = faux_serveur(tls="aucune", identifiant=IDENT, mot_de_passe=MDP)
    reel.smtp_securite, reel.smtp_port = "aucune", clair.port
    reel.save()
    assert messagerie.diagnostiquer().reel


# --- Envoi réel, de bout en bout ---------------------------------------------------------


def test_envoi_reel_bout_en_bout(reel, serveur, payeur, utilisateur, facture_pdf):
    envoi = _envoi(payeur, [facture_pdf])
    assert envois.apercu(envoi)["simulation"] is False
    with pytest.raises(EnvoiNonConfirme):
        envois.expedier(envoi)
    assert serveur.commandes == []  # rien ne part sans confirmation
    envoi = envois.expedier(envois.confirmer(envoi, utilisateur))
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule is False
    (recu,) = serveur.messages
    courriel = message_from_bytes(recu.donnees, policy=policy.default)
    assert envoi.identifiant_externe == courriel["Message-ID"]
    assert courriel["Subject"] == "FICTIF Alice – F-0001"
    assert recu.destinataires == ["claire.aidante@exemple.invalid"]
    (jointe,) = courriel.iter_attachments()
    assert hashlib.sha256(jointe.get_content()).hexdigest() == facture_pdf.empreinte
    # Jamais deux fois.
    envois.expedier(envoi)
    envois.expedier(Envoi.objects.get(pk=envoi.pk))
    assert envois.expedier_en_attente() == 0
    assert len(serveur.messages) == 1
    assert Envoi.objects.get(pk=envoi.pk).tentatives == 1


@pytest.mark.parametrize("canal", ["apicrypt", "mssante"])
def test_apicrypt_mssante_jamais_par_smtp_en_mode_reel(reel, serveur, payeur, utilisateur, canal):
    envoi = envois.confirmer(_envoi(payeur, canal=canal), utilisateur)
    with pytest.raises(ConnecteurReelIndisponible):
        envois.expedier(envoi)
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.CONFIRME
    assert serveur.commandes == [] and serveur.messages == []
    # Envoi manuel depuis la messagerie sécurisée, noté d'un clic.
    assert envois.enregistrer_envoi_manuel(envoi, utilisateur).statut == StatutEnvoi.ENVOYE
    assert serveur.commandes == []


def test_reseau_coupe_puis_retour(reel, serveur, payeur, utilisateur):
    reel.smtp_port = port_ferme()
    reel.save()
    envoi = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
    assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU and "attend" in envoi.erreur
    assert envois.expedier_en_attente() == 0
    reel.smtp_port = serveur.port  # la connexion revient
    reel.save()
    assert envois.expedier_en_attente() == 1
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.erreur == "" and not envoi.simule
    assert len(serveur.messages) == 1


def test_refus_definitif_sans_mot_de_passe_nulle_part(reel, faux_serveur, payeur, utilisateur,
                                                     caplog):
    refus = faux_serveur(identifiant=IDENT, mot_de_passe=MDP, refuser_auth=True)
    reel.smtp_port = refus.port
    reel.save()
    with caplog.at_level(logging.DEBUG):
        envoi = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
    assert envoi.statut == StatutEnvoi.ECHEC
    assert "Authentification refusée" in envoi.erreur and MDP not in envoi.erreur
    audit = json.dumps(list(Journal.objects.values("action", "detail")), ensure_ascii=False)
    for texte in (caplog.text, audit):
        for interdit in (MDP, "claire", "FICTIF", "35,35", "confidentiel"):
            assert interdit.lower() not in texte.lower(), interdit
    assert envois.expedier_en_attente() == 0 and refus.messages == []


def test_destinataire_refuse_echec(reel, faux_serveur, payeur, utilisateur):
    refus = faux_serveur(identifiant=IDENT, mot_de_passe=MDP, code_rcpt=550)
    reel.smtp_port = refus.port
    reel.save()
    envoi = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
    assert envoi.statut == StatutEnvoi.ECHEC and "destinataire refusée" in envoi.erreur
    assert "claire" not in envoi.erreur


# --- Brouillons ------------------------------------------------------------------------


@pytest.fixture
def lanceur(monkeypatch):
    lances = []
    monkeypatch.setattr(module_brouillon, "ouvrir_avec_le_logiciel_par_defaut", lances.append)
    return lances


@pytest.fixture
def mode_brouillon(reel, tmp_path):
    reel.mode = ModeMessagerie.BROUILLON
    reel.dossier_brouillons = str(tmp_path / "brouillons")
    reel.save()
    return reel


def test_brouillon_reste_a_envoyer_jusqu_au_clic(mode_brouillon, lanceur, serveur, payeur,
                                                utilisateur, facture_pdf, tmp_path):
    assert messagerie.diagnostiquer().reel
    assert registre.simulation_active("email") is False
    envoi = envois.expedier(envois.confirmer(_envoi(payeur, [facture_pdf]), utilisateur))
    assert envoi.statut == StatutEnvoi.CONFIRME and envoi.brouillon_cree
    assert envoi.simule is False and envoi.envoye_le is None
    fichier = tmp_path / "brouillons" / f"envoi-{envoi.pk}.eml"
    assert lanceur == [fichier]
    courriel = message_from_bytes(fichier.read_bytes(), policy=policy.default)
    assert courriel["X-Unsent"] == "1" and courriel["Message-ID"] == envoi.identifiant_externe
    (jointe,) = courriel.iter_attachments()
    assert hashlib.sha256(jointe.get_content()).hexdigest() == facture_pdf.empreinte
    # Ni deuxième brouillon, ni envoi par le serveur.
    envois.expedier(envoi)
    assert envois.expedier_en_attente() == 0
    assert len(lanceur) == 1 and serveur.commandes == []
    assert Journal.objects.filter(action="envoi_brouillon", objet_id=envoi.pk).count() == 1
    # « Je l'ai envoyé » : même mécanisme que l'envoi manuel Apicrypt.
    envoi = envois.enregistrer_envoi_manuel(envoi, utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.detail == "manuel"
    assert not envoi.brouillon_cree
    # Rouvrir un brouillon existant.
    assert messagerie.rouvrir_brouillon(envoi) is True and len(lanceur) == 2


def test_brouillon_dans_un_lot(mode_brouillon, lanceur, payeur, utilisateur):
    rapport = envois.confirmer_et_expedier_lot([_envoi(payeur), _envoi(payeur)], utilisateur)
    assert len(rapport.brouillons) == 2 and rapport.envoyes == [] and rapport.total == 2
    assert Journal.objects.get(action="envoi_lot").detail["brouillons"] == 2


def test_entretien_n_ouvre_jamais_de_brouillon(reel, lanceur, payeur, utilisateur, tmp_path):
    reel.smtp_port = port_ferme()
    reel.save()
    envoi = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
    assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU
    reel.mode = ModeMessagerie.BROUILLON
    reel.dossier_brouillons = str(tmp_path / "b")
    reel.save()
    assert envois.expedier_en_attente() == 0
    assert lanceur == [] and Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.EN_ATTENTE_RESEAU
    # « Réessayer » à la demande de l'utilisatrice : le brouillon s'ouvre.
    assert envois.expedier(envoi).brouillon_cree and len(lanceur) == 1


# --- Tâche des envois en attente ---------------------------------------------------------


def test_tache_envoi_en_attente_trop_longtemps(donnees, coffre, payeur, utilisateur):
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        envoi = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
        recent = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
    assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU
    Envoi.objects.filter(pk=envoi.pk).update(confirme_le=envoi.confirme_le - timedelta(days=4))
    with registre.remplacer(messagerie=faux):
        assert envois.expedier_en_attente() == 0
        envois.expedier_en_attente()  # idempotent
    (tache,) = Tache.objects.filter(cle__startswith="envoi:")
    assert tache.cle == f"envoi:{envoi.pk}:attente" and tache.ouverte
    assert tache.objet_id == envoi.pk and tache.url_cible.startswith("/envois/")
    for interdit in ("claire", "aidante", "@", "FICTIF"):
        assert interdit.lower() not in tache.libelle.lower()
    assert not Tache.objects.filter(cle=f"envoi:{recent.pk}:attente").exists()
    # Paramètre N : à 2 jours, l'envoi de 4 jours a sa tâche, le récent toujours pas.
    p = ParametresMessagerie.charger()
    p.alerte_attente_jours = 2
    p.save()
    with registre.remplacer(messagerie=faux):
        envois.expedier_en_attente()
    assert Tache.objects.filter(cle__startswith="envoi:").count() == 1
    # Retour du réseau : l'envoi part, la tâche se clôt.
    faux.hors_ligne = False
    with registre.remplacer(messagerie=faux):
        assert envois.expedier_en_attente() == 2
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE


def test_tache_close_a_la_main_pas_rouverte(donnees, coffre, payeur, utilisateur):
    from apps.socle import taches

    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        envoi = envois.expedier(envois.confirmer(_envoi(payeur), utilisateur))
    Envoi.objects.filter(pk=envoi.pk).update(confirme_le=envoi.confirme_le - timedelta(days=10))
    envois.signaler_attentes_anciennes()
    tache = Tache.objects.get(cle=f"envoi:{envoi.pk}:attente")
    taches.changer_statut(tache, Tache.Statut.FAITE)
    envois.signaler_attentes_anciennes()
    assert Tache.objects.filter(cle=f"envoi:{envoi.pk}:attente").count() == 1


# --- Avertissement d'accueil --------------------------------------------------------------


def test_avertissements_coherents_avec_le_socle(parametres, settings):
    # Garde-fou actif : seul le socle parle (« Mode simulation »).
    assert messagerie.avertissement_messagerie() is None
    assert "simulation" in controles_socle.mode_des_envois().message.lower()
    settings.CONNECTEURS_MODE_SIMULATION = False
    assert controles_socle.mode_des_envois() is None
    a = messagerie.avertissement_messagerie()
    assert a.message == ("Messagerie réelle active : les messages confirmés partent "
                         "vraiment.") and a.url == "/envois/messagerie/"
    parametres.smtp_hote = ""
    parametres.save()
    a = messagerie.avertissement_messagerie()
    assert a.message.startswith("Messagerie en simulation") and "serveur" in a.message
    parametres.smtp_hote, parametres.mode = "127.0.0.1", ModeMessagerie.BROUILLON
    parametres.save()
    assert "brouillons" in messagerie.avertissement_messagerie().message


def test_avertissement_enregistre():
    from apps.socle import avertissements

    assert messagerie.avertissement_messagerie in avertissements._registre


# --- Modèle ---------------------------------------------------------------------------------


def test_regle_aucune_securite_rattachee_au_champ_edite(db):
    from django.core.exceptions import ValidationError

    p = ParametresMessagerie(smtp_hote="smtp.exemple.invalid", smtp_securite="aucune")
    with pytest.raises(ValidationError) as erreur:
        p.full_clean()
    assert "smtp_securite" in erreur.value.error_dict
    exclus = [f.name for f in ParametresMessagerie._meta.fields if f.name != "smtp_hote"]
    with pytest.raises(ValidationError) as erreur:
        p.clean_fields(exclude=exclus)
    assert list(erreur.value.error_dict) == ["smtp_hote"]
    ParametresMessagerie(smtp_hote="127.0.0.1", smtp_securite="aucune").clean_fields()
    with pytest.raises(ValidationError):
        ParametresMessagerie(expediteur_adresse="a@b.fr\r\nBcc: x@y.fr").clean_fields()


def test_singleton(db):
    a = ParametresMessagerie.charger()
    ParametresMessagerie(mode="smtp").save()
    assert ParametresMessagerie.objects.count() == 1 and a.pk == 1
    assert ParametresMessagerie.charger().mode == "smtp"


def test_reprise_hors_transaction():
    """L'entretien ne garde pas la base verrouillée pendant l'attente du serveur."""
    assert envois.expedier_en_attente.entretien_sans_transaction is True


def test_migrations_a_jour(db):
    call_command("makemigrations", "documents", "--check", "--dry-run", verbosity=0)
