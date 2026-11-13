"""Connecteur SMTP contre un faux serveur local : message, TLS, authentification, pannes.

Aucune connexion hors de 127.0.0.1 (fixture `_reseau_local_seulement`)."""
import hashlib
import logging
import socket
from email import message_from_bytes, policy

import pytest

from connecteurs.base import ErreurConnecteur, ErreurReseau, MessageSortant
from connecteurs.smtp import MessagerieSmtp, est_boucle_locale, valider_hote

from .faux_smtp import port_ferme

MDP = "mdp-fictif-Tr3s-secret"
IDENT = "cabinet@exemple.invalid"
PDF = b"%PDF-1.4\n% facture fictive \xe2\x82\xac\n" + bytes(range(256)) * 20 + b"\n%%EOF\n"
CORPS = "Bonjour,\nVeuillez trouver la facture : 35,35 € à régler. Échéance à 30 jours.\n"
OBJET = "FICTIF Élodie – F-2026-0001"


@pytest.fixture
def pdf(tmp_path):
    chemin = tmp_path / "F-2026-0001.pdf"
    chemin.write_bytes(PDF)
    return chemin


def _message(pdf=None, **autres):
    valeurs = dict(canal="email", adresse="payeur.fictif@exemple.invalid", objet=OBJET,
                   corps=CORPS, pieces=((("Facture F-2026-0001.pdf", pdf),) if pdf else ()),
                   reference="envoi-42")
    valeurs.update(autres)
    return MessageSortant(**valeurs)


def _connecteur(serveur, certificats, **autres):
    valeurs = dict(hote="127.0.0.1", port=serveur.port, securite=serveur.reglages.tls,
                   expediteur_adresse=IDENT, expediteur_nom="Cabinet d'orthophonie fictif",
                   repondre_a="reponses@exemple.invalid", identifiant=IDENT,
                   mot_de_passe=serveur.reglages.mot_de_passe, delai_s=5,
                   autorites=certificats.autorite)
    valeurs.update(autres)
    return MessagerieSmtp(**valeurs)


# --- Message reçu --------------------------------------------------------------------


@pytest.mark.parametrize("tls", ["starttls", "ssl"])
def test_message_recu_complet(faux_serveur, certificats, pdf, tls):
    serveur = faux_serveur(tls=tls, mot_de_passe=MDP)
    resultat = _connecteur(serveur, certificats).envoyer(_message(pdf))
    assert resultat.simule is False
    assert resultat.identifiant_externe.startswith("<") \
        and resultat.identifiant_externe.endswith("@exemple.invalid>")
    assert "envoi-42" in resultat.identifiant_externe
    (recu,) = serveur.messages
    assert recu.tls is True and recu.identifiant == IDENT
    assert recu.expediteur == IDENT and recu.destinataires == ["payeur.fictif@exemple.invalid"]
    assert serveur.authentifications == [(IDENT, MDP)]
    assert serveur.deconnexions_propres == 1
    courriel = message_from_bytes(recu.donnees, policy=policy.default)
    assert courriel["Subject"] == OBJET
    assert courriel["To"] == "payeur.fictif@exemple.invalid"
    assert courriel["From"].addresses[0].addr_spec == IDENT
    assert courriel["From"].addresses[0].display_name == "Cabinet d'orthophonie fictif"
    assert courriel["Reply-To"] == "reponses@exemple.invalid"
    assert courriel["Message-ID"] == resultat.identifiant_externe
    assert courriel["Date"]
    corps = courriel.get_body(("plain",))
    assert corps.get_content_charset() == "utf-8"
    assert corps.get_content().replace("\r\n", "\n") == CORPS
    (jointe,) = courriel.iter_attachments()
    assert jointe.get_filename() == "Facture F-2026-0001.pdf"
    assert jointe.get_content_type() == "application/pdf"
    assert hashlib.sha256(jointe.get_content()).hexdigest() == hashlib.sha256(PDF).hexdigest()
    # Le nom du poste n'est pas annoncé au serveur.
    assert set(serveur.ehlo) == {"localhost"}


def test_pieces_jointes_images_et_nom_accentue(faux_serveur, certificats, tmp_path):
    image = tmp_path / "ordo.jpg"
    image.write_bytes(b"\xff\xd8\xff fausse image")
    serveur = faux_serveur(mot_de_passe=MDP)
    _connecteur(serveur, certificats).envoyer(_message(pieces=(("Ordonnance é.jpg", image),)))
    courriel = message_from_bytes(serveur.messages[0].donnees, policy=policy.default)
    (jointe,) = courriel.iter_attachments()
    assert jointe.get_filename() == "Ordonnance é.jpg"
    assert jointe.get_content_type() == "image/jpeg"


def test_copie_cachee_a_soi(faux_serveur, certificats):
    serveur = faux_serveur(mot_de_passe=MDP)
    _connecteur(serveur, certificats, copie_cachee_a_soi=True).envoyer(_message())
    (recu,) = serveur.messages
    assert recu.destinataires == ["payeur.fictif@exemple.invalid", IDENT]
    courriel = message_from_bytes(recu.donnees, policy=policy.default)
    assert courriel["Bcc"] is None and IDENT not in courriel["To"]


def test_tester_connexion_sans_envoi(faux_serveur, certificats):
    serveur = faux_serveur(mot_de_passe=MDP)
    texte = _connecteur(serveur, certificats).tester_connexion()
    assert "Aucun message" in texte
    assert serveur.messages == [] and serveur.authentifications == [(IDENT, MDP)]
    assert not any(c.upper().startswith(("MAIL", "RCPT", "DATA")) for c in serveur.commandes)
    assert serveur.deconnexions_propres == 1


def test_sans_securite_seulement_en_boucle_locale(faux_serveur, certificats):
    serveur = faux_serveur(tls="aucune", mot_de_passe=MDP)
    _connecteur(serveur, certificats, securite="aucune").envoyer(_message())
    assert serveur.messages[0].tls is False
    with pytest.raises(ValueError, match="boucle"):
        MessagerieSmtp(hote="smtp.exemple.invalid", port=25, securite="aucune",
                       expediteur_adresse=IDENT, identifiant=IDENT, mot_de_passe=MDP)
    assert est_boucle_locale("localhost") and est_boucle_locale("127.0.0.2")
    assert est_boucle_locale("::1") and not est_boucle_locale("smtp.exemple.fr")


def test_starttls_obligatoire_jamais_de_repli_en_clair(faux_serveur, certificats):
    serveur = faux_serveur(annoncer_starttls=False, mot_de_passe=MDP)
    with pytest.raises(ErreurConnecteur, match="STARTTLS"):
        _connecteur(serveur, certificats).envoyer(_message())
    assert serveur.messages == [] and serveur.authentifications == []


def test_certificat_non_reconnu_refuse(faux_serveur, certificats):
    serveur = faux_serveur(mot_de_passe=MDP)
    with pytest.raises(ErreurConnecteur, match="Certificat"):
        _connecteur(serveur, certificats, autorites=None).envoyer(_message())
    assert serveur.messages == [] and serveur.authentifications == []


def test_nom_d_hote_verifie(faux_serveur, certificats, monkeypatch):
    # Le certificat vaut pour 127.0.0.1 et localhost : un autre nom, même aiguillé vers
    # le faux serveur, est refusé à la négociation TLS.
    serveur = faux_serveur(mot_de_passe=MDP)
    garde = socket.create_connection
    monkeypatch.setattr(socket, "create_connection",
                        lambda adresse, *a, **k: garde(("127.0.0.1", adresse[1]), *a, **k))
    connecteur = _connecteur(serveur, certificats, hote="smtp.autre-nom.invalid")
    with pytest.raises(ErreurConnecteur, match="Certificat"):
        connecteur.envoyer(_message())
    assert serveur.messages == [] and serveur.authentifications == []


def test_aucune_option_pour_desactiver_la_verification():
    import inspect

    parametres = set(inspect.signature(MessagerieSmtp).parameters)
    assert not parametres & {"verifier", "verify", "contexte", "context", "insecure"}


# --- Injection d'en-têtes et adresses -------------------------------------------------


@pytest.mark.parametrize("champ, valeur", [
    ("objet", "Facture\r\nBcc: espion@exemple.invalid"),
    ("objet", "Facture\nX-Autre: 1"),
    ("adresse", "payeur@exemple.invalid\r\nBcc: espion@exemple.invalid"),
    ("adresse", "payeur@exemple.invalid, espion@exemple.invalid"),
    ("adresse", "Payeur <payeur@exemple.invalid>"),
    ("adresse", "payeur@@exemple.invalid"),
    ("adresse", "payeur@exemple"),
    ("adresse", "pay eur@exemple.invalid"),
    ("adresse", ".payeur@exemple.invalid"),
    ("adresse", "pâyeur@exemple.invalid"),
])
def test_injection_et_adresses_refusees(faux_serveur, certificats, champ, valeur):
    serveur = faux_serveur(mot_de_passe=MDP)
    with pytest.raises(ErreurConnecteur) as erreur:
        _connecteur(serveur, certificats).envoyer(_message(**{champ: valeur}))
    assert "espion" not in str(erreur.value) and "payeur" not in str(erreur.value)
    assert serveur.messages == [] and serveur.commandes == []


@pytest.mark.parametrize("parametre, valeur", [
    ("expediteur_nom", "Cabinet\r\nBcc: x@exemple.invalid"),
    ("expediteur_adresse", "cabinet@exemple.invalid\nBcc: x@exemple.invalid"),
    ("repondre_a", "a@exemple.invalid\r\n"),
    ("identifiant", "cabinet\r\nAUTH"),
    ("hote", "smtp.exemple.invalid\r\nX"),
])
def test_parametres_avec_retour_a_la_ligne_refuses(parametre, valeur):
    valeurs = dict(hote="127.0.0.1", port=587, securite="starttls", expediteur_adresse=IDENT,
                   identifiant=IDENT, mot_de_passe=MDP)
    valeurs[parametre] = valeur
    with pytest.raises(ValueError):
        MessagerieSmtp(**valeurs)


def test_valider_hote():
    assert valider_hote("smtp.exemple.fr") == "smtp.exemple.fr"
    assert valider_hote("127.0.0.1") == "127.0.0.1"
    for mauvais in ("", "smtp exemple.fr", "-smtp.fr", "smtp..fr", "a" * 300):
        with pytest.raises(ValueError):
            valider_hote(mauvais)


def test_apicrypt_et_mssante_jamais_par_smtp(faux_serveur, certificats):
    serveur = faux_serveur(mot_de_passe=MDP)
    connecteur = _connecteur(serveur, certificats)
    for canal in ("apicrypt", "mssante"):
        with pytest.raises(ErreurConnecteur, match="Apicrypt"):
            connecteur.envoyer(_message(canal=canal))
    assert serveur.messages == [] and serveur.commandes == []


def test_piece_jointe_absente(faux_serveur, certificats, tmp_path):
    serveur = faux_serveur(mot_de_passe=MDP)
    with pytest.raises(ErreurConnecteur, match="introuvable"):
        _connecteur(serveur, certificats).envoyer(
            _message(pieces=(("absente.pdf", tmp_path / "absente.pdf"),)))
    assert serveur.commandes == []


# --- Classement des pannes -------------------------------------------------------------


def test_connexion_refusee_reseau(certificats):
    connecteur = MessagerieSmtp(hote="127.0.0.1", port=port_ferme(), securite="starttls",
                                expediteur_adresse=IDENT, identifiant=IDENT, mot_de_passe=MDP,
                                delai_s=5, autorites=certificats.autorite)
    with pytest.raises(ErreurReseau, match="refusée"):
        connecteur.envoyer(_message())


def test_resolution_de_nom_reseau(monkeypatch):
    def introuvable(adresse, *args, **kwargs):
        raise socket.gaierror(11001, "getaddrinfo failed")

    monkeypatch.setattr(socket, "create_connection", introuvable)
    connecteur = MessagerieSmtp(hote="smtp.exemple.invalid", port=587, securite="starttls",
                                expediteur_adresse=IDENT, identifiant=IDENT, mot_de_passe=MDP)
    with pytest.raises(ErreurReseau, match="introuvable"):
        connecteur.envoyer(_message())
    with pytest.raises(ErreurReseau):
        connecteur.tester_connexion()


def test_delai_depasse_reseau(faux_serveur, certificats):
    serveur = faux_serveur(muet=True)
    with pytest.raises(ErreurReseau, match="Délai dépassé"):
        _connecteur(serveur, certificats, delai_s=0.3).envoyer(_message())


def test_coupure_pendant_l_envoi_reseau(faux_serveur, certificats):
    serveur = faux_serveur(couper_pendant_data=True, mot_de_passe=MDP)
    with pytest.raises(ErreurReseau, match="interrompue"):
        _connecteur(serveur, certificats).envoyer(_message())
    assert serveur.messages == []


def test_authentification_refusee_definitive(faux_serveur, certificats):
    serveur = faux_serveur(refuser_auth=True, mot_de_passe=MDP)
    with pytest.raises(ErreurConnecteur, match="Authentification refusée") as erreur:
        _connecteur(serveur, certificats).envoyer(_message())
    assert MDP not in str(erreur.value) and "mot de passe d'application" in str(erreur.value)
    with pytest.raises(ErreurConnecteur):
        _connecteur(serveur, certificats).tester_connexion()
    assert serveur.messages == []


@pytest.mark.parametrize("reglage, code, attendu", [
    ("code_rcpt", 550, ErreurConnecteur),
    ("code_rcpt", 450, ErreurReseau),
    ("code_data", 554, ErreurConnecteur),
    ("code_data", 451, ErreurReseau),
    ("code_mail", 553, ErreurConnecteur),
    ("code_mail", 421, ErreurReseau),
])
def test_refus_du_serveur_classes(faux_serveur, certificats, reglage, code, attendu):
    serveur = faux_serveur(mot_de_passe=MDP, **{reglage: code})
    with pytest.raises(attendu) as erreur:
        _connecteur(serveur, certificats).envoyer(_message())
    assert type(erreur.value) is attendu
    assert str(code) in str(erreur.value)
    assert "payeur" not in str(erreur.value) and "TEXTE-SERVEUR" not in str(erreur.value)
    assert serveur.messages == []


# --- Secrets et journal technique ------------------------------------------------------


def test_mot_de_passe_et_contenu_absents_des_journaux(faux_serveur, certificats, pdf, caplog):
    with caplog.at_level(logging.DEBUG):
        bon = faux_serveur(mot_de_passe=MDP)
        _connecteur(bon, certificats).envoyer(_message(pdf))
        _connecteur(bon, certificats).tester_connexion()
        mauvais = faux_serveur(refuser_auth=True, mot_de_passe=MDP)
        for appel in (lambda c: c.envoyer(_message(pdf)), lambda c: c.tester_connexion()):
            with pytest.raises(ErreurConnecteur) as erreur:
                appel(_connecteur(mauvais, certificats))
            assert MDP not in str(erreur.value)
            assert erreur.value.__cause__ is None and erreur.value.__suppress_context__
        refus = faux_serveur(mot_de_passe=MDP, code_rcpt=550)
        with pytest.raises(ErreurConnecteur):
            _connecteur(refus, certificats).envoyer(_message())
    texte = caplog.text
    assert "reference=envoi-42" in texte and "hote=127.0.0.1" in texte
    for interdit in (MDP, "payeur", "FICTIF", "Élodie", "35,35", "Facture F-2026", IDENT):
        assert interdit not in texte, interdit
    assert MDP not in repr(_connecteur(bon, certificats))
