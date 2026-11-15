"""Boîte de réception (décisions D74, D75) : lecture des .eml, boîte simulée, IMAP en LECTURE
SEULE (faux objet IMAP injecté : aucune commande d'écriture n'est émise), registre,
transcription simulée, recherche d'établissement simulée. Données fictives, aucun réseau."""
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

import pytest

from connecteurs import boite_reception as br
from connecteurs import registre
from connecteurs.base import ErreurConnecteur, ErreurReseau
from connecteurs.transcription import (
    ErreurTranscription,
    MoteurAbsent,
    TranscriptionIndisponible,
    TranscriptionSimulee,
    empreinte,
)

MOT_DE_PASSE = "mot-de-passe-fictif-0000"
LE_14 = datetime(2026, 11, 14, 8, 0, tzinfo=timezone.utc)


def courriel(*, message_id="<m1@exemple.invalid>", expediteur="IDEC Fictive <idec@exemple.invalid>",
             objet="Demande de bilan", texte="Bonjour, un bilan svp.", date=LE_14,
             pieces=(), html=None) -> bytes:
    m = EmailMessage()
    m["From"] = expediteur
    m["To"] = "cabinet@exemple.invalid"
    m["Subject"] = objet
    if date is not None:
        m["Date"] = format_datetime(date)
    if message_id:
        m["Message-ID"] = message_id
    m.set_content(texte)
    if html:
        m.add_alternative(html, subtype="html")
    for nom, type_mime, contenu in pieces:
        principal, secondaire = type_mime.split("/")
        m.add_attachment(contenu, maintype=principal, subtype=secondaire, filename=nom)
    return bytes(m)


@pytest.fixture
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.CONNECTEURS_MODE_SIMULATION = True
    return Path(settings.DATA_DIR)


def deposer(donnees: Path, nom: str, octets: bytes) -> Path:
    dossier = br.dossier_simule(donnees)
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / nom).write_bytes(octets)
    return dossier / nom


# --- Lecture d'un message -------------------------------------------------------------------


def test_lire_message_texte_pieces_et_identifiant():
    lu = br.lire_message(courriel(pieces=[("vocal.mp3", "audio/mpeg", b"ID3-faux-mp3"),
                                          ("ordo.png", "image/png", b"\x89PNG\r\n\x1a\nxx")]))
    assert lu.identifiant == "mid:m1@exemple.invalid"
    assert lu.expediteur_adresse == "idec@exemple.invalid"
    assert lu.expediteur_nom == "IDEC Fictive"
    assert lu.objet == "Demande de bilan" and "un bilan svp" in lu.texte
    assert lu.date == LE_14
    assert [(p.nom, p.type_mime) for p in lu.pieces] == [("vocal.mp3", "audio/mpeg"),
                                                         ("ordo.png", "image/png")]
    assert "IDEC" not in repr(lu) and "bilan" not in repr(lu)  # jamais de contenu


def test_identifiant_sans_message_id_stable():
    octets = courriel(message_id=None)
    assert br.lire_message(octets).identifiant == br.lire_message(octets).identifiant
    assert br.lire_message(octets).identifiant.startswith("sha:")


def test_html_seul_et_piece_trop_lourde(monkeypatch):
    monkeypatch.setattr(br, "TAILLE_PIECE_MAX", 10)
    m = EmailMessage()
    m["From"] = "x@exemple.invalid"
    m["Message-ID"] = "<h@exemple.invalid>"
    m.set_content("<p>Bonjour<br>un <b>bilan</b></p><script>alert(1)</script>", subtype="html")
    m.add_attachment(b"0123456789ABCDEF", maintype="application", subtype="pdf",
                     filename="gros.pdf")
    lu = br.lire_message(bytes(m))
    assert "Bonjour" in lu.texte and "bilan" in lu.texte and "alert" not in lu.texte
    assert lu.pieces == () and lu.pieces_ecartees == ("gros.pdf",)


def test_en_tete_avec_retour_a_la_ligne_neutralise():
    lu = br.lire_message(courriel(objet="Objet\x07 piégé"))
    assert "\x07" not in lu.objet


# --- Boîte simulée ------------------------------------------------------------------------


def test_boite_simulee_idempotente_et_depuis(donnees):
    deposer(donnees, "1.eml", courriel(message_id="<a@exemple.invalid>"))
    deposer(donnees, "2.eml", courriel(message_id="<b@exemple.invalid>",
                                       date=datetime(2026, 10, 1, tzinfo=timezone.utc)))
    boite = br.BoiteReceptionSimulee(donnees)
    lus = boite.relever(datetime(2026, 11, 13, 20, tzinfo=timezone.utc), set())
    assert [m.identifiant for m in lus] == ["mid:a@exemple.invalid"]  # le 1/10 est trop ancien
    assert boite.relever(None, {"mid:a@exemple.invalid", "mid:b@exemple.invalid"}) == []
    assert len(boite.relever(None, set())) == 2
    assert sorted(p.name for p in br.dossier_simule(donnees).iterdir()) == ["1.eml", "2.eml"]


def test_boite_simulee_pannes(donnees):
    boite = br.BoiteReceptionSimulee(donnees)
    assert boite.relever(None, set()) == []  # dossier absent : rien
    boite.hors_ligne = True
    with pytest.raises(ErreurReseau):
        boite.relever(None, set())
    boite.hors_ligne, boite.refuser = False, True
    with pytest.raises(ErreurConnecteur):
        boite.relever(None, set())


# --- IMAP en lecture seule (faux objet) ------------------------------------------------------


class FauxImap:
    """Faux serveur IMAP : note chaque appel ; toute méthode d'écriture fait échouer le test."""

    ECRITURES = ("store", "copy", "move", "expunge", "append", "delete", "create", "rename",
                 "close", "subscribe", "setflags")

    def __init__(self, messages: dict[bytes, bytes], *, refuser_login=False):
        self.messages = messages
        self.appels: list = []
        self.refuser_login = refuser_login

    def __getattr__(self, nom):
        if nom.lower() in self.ECRITURES:
            raise AssertionError(f"Commande d'écriture IMAP émise : {nom}")
        raise AttributeError(nom)

    def login(self, identifiant, mot_de_passe):
        self.appels.append(("login", identifiant))
        assert mot_de_passe == MOT_DE_PASSE
        if self.refuser_login:
            import imaplib

            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] texte du serveur idec@exemple")
        return "OK", [b"connecte"]

    def select(self, dossier, readonly=False):
        self.appels.append(("select", dossier, readonly))
        return "OK", [str(len(self.messages)).encode()]

    def uid(self, commande, *arguments):
        self.appels.append(("uid", commande.upper(), *arguments))
        assert commande.upper() in ("SEARCH", "FETCH"), commande
        if commande.upper() == "SEARCH":
            return "OK", [b" ".join(self.messages)]
        uid, articles = arguments[0].encode(), arguments[1]
        assert "PEEK" in articles or articles == "(RFC822.SIZE)"
        octets = self.messages[uid]
        if "HEADER.FIELDS" in articles:
            entete = b"\r\n".join(l for l in octets.split(b"\n") if l.lower().startswith(
                b"message-id")) + b"\r\n\r\n"
            return "OK", [(uid + b" (RFC822.SIZE %d BODY[HEADER.FIELDS (MESSAGE-ID)] {%d}"
                           % (len(octets), len(entete)), entete), b")"]
        return "OK", [(uid + b" (BODY[] {%d}" % len(octets), octets), b")"]

    def logout(self):
        self.appels.append(("logout",))
        return "BYE", [b""]


def _imap(faux, **options):
    return br.BoiteReceptionImap(hote="imap.exemple.invalid", identifiant="cabinet@exemple.invalid",
                                 mot_de_passe=lambda: MOT_DE_PASSE,
                                 ouvrir=lambda hote, port, contexte, delai: faux, **options)


def test_imap_lecture_seule_et_deja_vus():
    faux = FauxImap({b"7": courriel(message_id="<a@exemple.invalid>"),
                     b"8": courriel(message_id="<b@exemple.invalid>",
                                    pieces=[("v.mp3", "audio/mpeg", b"ID3")])})
    lus = _imap(faux).relever(LE_14, {"mid:a@exemple.invalid"})
    assert [m.identifiant for m in lus] == ["mid:b@exemple.invalid"]
    assert lus[0].pieces[0].nom == "v.mp3"
    assert ("select", "INBOX", True) in faux.appels          # EXAMINE : lecture seule
    commandes = [a for a in faux.appels if a[0] == "uid"]
    assert commandes[0][1:] == ("SEARCH", "SINCE", "14-Nov-2026")
    for appel in commandes[1:]:
        assert appel[1] == "FETCH" and "BODY.PEEK[" in appel[3]
    # Le message déjà vu n'est lu que par son en-tête Message-ID.
    assert not any(a[1] == "FETCH" and a[2] == "7" and "BODY.PEEK[]" in a[3] for a in commandes)
    assert faux.appels[-1] == ("logout",)


def test_imap_refus_traduit_sans_texte_du_serveur():
    faux = FauxImap({}, refuser_login=True)
    with pytest.raises(ErreurConnecteur) as erreur:
        _imap(faux).relever(None, set())
    assert "idec@exemple" not in str(erreur.value) and "mot de passe" in str(erreur.value)
    assert faux.appels[-1] == ("logout",)


@pytest.mark.parametrize("commande, articles", [
    ("STORE", "+FLAGS (\\Seen)"), ("COPY", "Corbeille"), ("EXPUNGE", ""), ("MOVE", "x"),
    ("FETCH", "(BODY[])"), ("FETCH", "(RFC822)"), ("FETCH", "(RFC822.TEXT)"),
])
def test_commandes_d_ecriture_refusees(commande, articles):
    with pytest.raises(br.LectureSeuleViolee):
        br.controler_commande(commande, articles)


def test_imap_controles_de_configuration():
    with pytest.raises(ValueError):
        br.BoiteReceptionImap(hote="imap exemple", identifiant="x", mot_de_passe=lambda: "y")
    with pytest.raises(ValueError):
        br.BoiteReceptionImap(hote="imap.exemple.invalid", identifiant="x", mot_de_passe="clair")
    boite = _imap(FauxImap({}))
    assert MOT_DE_PASSE not in repr(boite) and "cabinet@" not in repr(boite)


# --- Registre ---------------------------------------------------------------------------------


def test_registre_simulation_par_defaut(donnees):
    assert isinstance(registre.boite_reception(), br.BoiteReceptionSimulee)
    assert registre.boite_reception().dossier == br.dossier_simule(donnees)
    assert isinstance(registre.transcription(), TranscriptionSimulee)
    assert isinstance(registre.recherche_etablissement(), br.RechercheEtablissementSimulee)


def test_registre_reel_seulement_avec_un_fournisseur(donnees, settings):
    settings.CONNECTEURS_MODE_SIMULATION = False
    try:
        assert isinstance(registre.boite_reception(), br.BoiteReceptionSimulee)  # aucun fournisseur
        assert isinstance(registre.transcription(), TranscriptionIndisponible)
        assert isinstance(registre.recherche_etablissement(),
                          br.RechercheEtablissementIndisponible)
        reelle = _imap(FauxImap({}))
        registre.definir_fournisseur_boite(lambda: reelle)
        assert registre.boite_reception() is reelle
        settings.CONNECTEURS_MODE_SIMULATION = True
        assert isinstance(registre.boite_reception(), br.BoiteReceptionSimulee)  # garde-fou
    finally:
        registre.definir_fournisseur_boite(None)


def test_registre_remplacer(donnees):
    faux = br.BoiteReceptionSimulee(donnees)
    with registre.remplacer(boite_reception=faux):
        assert registre.boite_reception() is faux
    assert registre.boite_reception() is not faux


# --- Transcription et recherche -------------------------------------------------------------


def test_transcription_simulee(donnees):
    audio = b"RIFF-faux-wav"
    simulee = TranscriptionSimulee(donnees, textes={empreinte(audio): "Bonjour, trois bilans."})
    assert simulee.transcrire(audio, "v.wav") == "Bonjour, trois bilans."
    with pytest.raises(MoteurAbsent):
        simulee.transcrire(b"autre", "v.wav")
    fichier = br.dossier_simule(donnees) / "transcriptions" / f"{empreinte(b'autre')}.txt"
    fichier.parent.mkdir(parents=True)
    fichier.write_text("Texte de démonstration", encoding="utf-8")
    assert simulee.transcrire(b"autre", "v.wav") == "Texte de démonstration"
    simulee.echec = True
    with pytest.raises(ErreurTranscription):
        simulee.transcrire(audio, "v.wav")
    with pytest.raises(MoteurAbsent):
        TranscriptionIndisponible().transcrire(audio, "v.wav")


def test_recherche_simulee():
    reponse = br.RenseignementsEtablissement(adresse="1 rue Fictive", ville="Villefictive")
    recherche = br.RechercheEtablissementSimulee(reponses={"ehpad les exemples": reponse})
    assert recherche.rechercher_etablissement("EHPAD Les Exemples") == reponse
    assert recherche.rechercher_etablissement("Autre") is None
    assert br.RechercheEtablissementIndisponible().rechercher_etablissement("x") is None
