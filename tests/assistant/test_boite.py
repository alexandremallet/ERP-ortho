"""Boîte de réception relevée par l'assistant (décisions D74 et D75 du 15/11/2026).

Scénario cible : un message vocal (MP3 joint à un e-mail) demande trois bilans dans un EHPAD
inconnu ; il est transcrit, lu, et les trois demandes « patient à identifier » sont créées
sans geste, avec la fiche de l'EHPAD (téléphone de l'appelant) et la tâche « Compléter la
fiche ». Aussi : idempotence de la relève, établissement connu ou au nom proche, réponse du
notaire, transcription impossible puis texte tapé, ordonnance jointe, erreur isolée, bloc de
l'accueil, écrans, démonstration.

Boîte, transcription et recherche SIMULÉES ; faux modèle (``apps.assistant.essais``) ou
exemples du mode simulé. Données fictives seulement. Aucun réseau.
"""
import json
from datetime import datetime, timedelta, timezone as tz
from decimal import Decimal
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.actes.models import CanalDemande, Demande, StatutDemande
from apps.assistant import boite, essais, services
from apps.assistant.models import (
    DemandeIA,
    DemandeRecue,
    EtatMessage,
    EtatPiece,
    GenreMessage,
    MessageRecu,
    ParametresIA,
    Proposition,
    StatutProposition,
)
from apps.referentiels import fiches_proposees as fiches
from apps.referentiels.models import Contact, ContactLieu, Lieu, Patient, TypeContact, TypeLieu
from apps.socle.models import Incident, Journal, Tache
from connecteurs import registre
from connecteurs.boite_reception import (
    BoiteReceptionSimulee,
    RechercheEtablissementSimulee,
    RenseignementsEtablissement,
    dossier_simule,
)
from connecteurs.transcription import TranscriptionSimulee
from tests.interface.outils import png_fictif

pytestmark = pytest.mark.django_db

TEMOIN = "Temoinboite"  # nom fictif qui ne doit jamais aller au journal
VOCAL = ("Bonjour, ici Madame Exempla, infirmière coordinatrice de l'EHPAD Les Exemples "
         "Fictifs. Je vous appelle pour une demande de trois bilans de déglutition pour des "
         "résidents. Vous pouvez me rappeler au 01 23 45 67 89. Merci, au revoir.")
LECTURE_VOCAL = {
    "demande_de_bilan": "oui", "citation": "une demande de trois bilans de déglutition",
    "demandeur": "Madame Exempla", "fonction": "infirmière coordinatrice",
    "etablissement": "EHPAD Les Exemples Fictifs", "telephone": "01 23 45 67 89",
    "patients": [], "nombre_bilans": 3, "motif": "bilans de déglutition"}
LE_14 = datetime(2026, 11, 14, 8, 0, tzinfo=tz.utc)
NOM_EHPAD = "EHPAD Les Exemples Fictifs"


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path, horloge):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)
    return Path(settings.DATA_DIR)


@pytest.fixture
def transcription():
    simulee = TranscriptionSimulee(texte=VOCAL)
    with registre.remplacer(transcription=simulee):
        yield simulee


@pytest.fixture
def recherche():
    simulee = RechercheEtablissementSimulee(reponse=RenseignementsEtablissement(
        adresse="1 rue des Exemples", code_postal="99001", ville="Villefictive",
        email="accueil@ehpad-exemples.invalid"))
    with registre.remplacer(recherche_etablissement=simulee):
        yield simulee


@pytest.fixture
def allume(db):
    return essais.allumer()


_compteur = iter(range(1, 10_000))


def deposer(donnees: Path, *, expediteur="Messagerie vocale <vocal@operateur.invalid>",
            objet="Nouveau message vocal", texte="Vous avez reçu un message vocal.",
            pieces=(), date=LE_14) -> Path:
    n = next(_compteur)
    m = EmailMessage()
    m["From"] = expediteur
    m["To"] = "cabinet@exemple.invalid"
    m["Subject"] = objet
    m["Date"] = format_datetime(date)
    m["Message-ID"] = f"<essai-{n}@exemple.invalid>"
    m.set_content(texte)
    for nom, type_mime, contenu in pieces:
        principal, secondaire = type_mime.split("/")
        m.add_attachment(contenu, maintype=principal, subtype=secondaire, filename=nom)
    dossier = dossier_simule(donnees)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"{n:05d}.eml"
    chemin.write_bytes(bytes(m))
    return chemin


def deposer_vocal(donnees):
    return deposer(donnees, pieces=[("message.mp3", "audio/mpeg", b"ID3-faux-mp3-fictif")])


def lire(reponse):
    with essais.reponses_simulees({boite.CODE_LECTURE: reponse}) as client:
        services.traiter_file()
    return client


def demandes():
    return list(Demande.objects.order_by("pk"))


def _journal_sans(*textes):
    contenu = json.dumps(list(Journal.objects.values("action", "detail")), ensure_ascii=False,
                         default=str)
    for texte in textes:
        assert texte not in contenu


# --- Relève -----------------------------------------------------------------------------------


def test_releve_idempotente_et_tri(donnees, allume):
    deposer(donnees, expediteur="Inconnu <x@exemple.invalid>", objet="Facture",
            texte="Votre facture d'électricité est disponible.")
    deposer(donnees, expediteur="Inconnu <y@exemple.invalid>", objet="Demande",
            texte=f"Bonjour, pourriez-vous faire un bilan pour {TEMOIN} ?")
    rapport = boite.relever()
    assert rapport.nouveaux == 2 and rapport.motif == "ok"
    assert boite.relever().nouveaux == 0
    assert MessageRecu.objects.count() == 2
    facture, demande = MessageRecu.objects.order_by("pk")
    # Décision D111 (« Lis tout ») : même sans mot comme « bilan », l'e-mail est lu.
    assert facture.etat == EtatMessage.EN_LECTURE and facture.demande_ia is not None
    assert demande.etat == EtatMessage.EN_LECTURE and demande.demande_ia is not None
    assert ParametresIA.charger().derniere_releve_le is not None
    _journal_sans(TEMOIN, "x@exemple.invalid")


def test_boite_injoignable(donnees):
    simulee = BoiteReceptionSimulee(donnees)
    simulee.hors_ligne = True
    with registre.remplacer(boite_reception=simulee):
        rapport = boite.relever()
    assert rapport.motif == "reseau"
    p = ParametresIA.charger()
    assert p.derniere_releve_le is None and "n'a pas abouti" in p.releve_message


def test_relever_si_du(donnees, horloge):
    simulee = BoiteReceptionSimulee(donnees)
    with registre.remplacer(boite_reception=simulee):
        boite.relever_si_du()
        assert simulee.releves == 0               # relève coupée par défaut
        p = ParametresIA.charger()
        p.releve_active = True
        p.save()
        boite.relever_si_du()
        assert simulee.releves == 1
        horloge.avancer(minutes=60)
        boite.relever_si_du()
        assert simulee.releves == 1               # toutes les 2 heures par défaut
        horloge.avancer(minutes=61)
        boite.relever_si_du()
        assert simulee.releves == 2
    assert boite.relever_si_du.entretien_sans_transaction is True


def test_relever_si_du_est_une_fonction_d_entretien(settings):
    assert "apps.assistant.boite.relever_si_du" in settings.ENTRETIEN_FONCTIONS
    assert settings.ENTRETIEN_INTERVALLE_MINUTES <= 120


# --- Scénario du message vocal ------------------------------------------------------------------


def test_message_vocal_trois_demandes_lieu_cree_et_tache(donnees, allume, transcription,
                                                          recherche, utilisateur):
    deposer_vocal(donnees)
    boite.relever()
    message = MessageRecu.objects.get()
    assert message.genre == GenreMessage.VOCAL and message.etat == EtatMessage.EN_LECTURE
    assert message.transcription == VOCAL and not message.transcription_tapee
    client = lire(LECTURE_VOCAL)
    assert "trois bilans" in client.requetes[0].utilisateur
    message.refresh_from_db()
    assert message.etat == EtatMessage.TRAITE
    assert message.telephone == "01 23 45 67 89" and message.nombre_bilans == 3

    lieu = Lieu.objects.get()
    assert lieu.nom_affichage == NOM_EHPAD and lieu.type == TypeLieu.EHPAD
    assert lieu.telephone == "01 23 45 67 89" and message.lieu == lieu and message.lieu_cree
    assert lieu.adresse_ligne1 == "" and lieu.email == ""      # rien d'écrit d'office

    creees = demandes()
    assert [d.nom_patient_libre for d in creees] == [
        "Patient à identifier (1 sur 3)", "Patient à identifier (2 sur 3)",
        "Patient à identifier (3 sur 3)"]
    assert all(d.lieu == lieu and d.canal == CanalDemande.REPONDEUR and d.patient is None
               and d.statut == StatutDemande.A_PLANIFIER for d in creees)
    assert "Numéro à rappeler : 01 23 45 67 89" in creees[0].note
    assert DemandeRecue.objects.filter(message=message).count() == 3

    tache = Tache.objects.get(cle=boite.cle_tache_lieu(lieu))
    assert tache.libelle.startswith(f"Compléter la fiche de {NOM_EHPAD} : e-mail, contact")
    assert "1 rue des Exemples" in tache.libelle
    assert tache.url_cible == reverse("referentiels:lieu", args=[lieu.pk])

    # La personne qui demande : fiche à relire, puis demandeur des trois demandes.
    fiche = fiches.ouvertes(objet=message).get()
    assert fiche.valeur["valeurs"]["nom"] == "Exempla"
    assert fiche.valeur["valeurs"]["type"] == TypeContact.IDEC
    assert fiche.valeur["valeurs"]["telephone_fixe"] == "01 23 45 67 89"
    services.accepter(fiche, utilisateur, {"geste": fiches.GESTE_CREER, "valeurs": {
        "type": TypeContact.IDEC, "nom": "Exempla", "prenom": "",
        "telephone_fixe": "01 23 45 67 89"}}, relue=True)
    contact = Contact.objects.get(nom="Exempla")
    assert all(d.demandeur == contact for d in demandes())
    assert ContactLieu.objects.filter(contact=contact, lieu=lieu).exists()

    # Renseignements proposés : recopiés seulement sur geste, dans les champs vides.
    assert boite.recopier_renseignements(message, utilisateur) == [
        "adresse_ligne1", "code_postal", "ville", "email"]
    lieu.refresh_from_db()
    assert lieu.ville == "Villefictive" and lieu.telephone == "01 23 45 67 89"
    _journal_sans("Exempla", "trois bilans", "01 23 45 67 89")


def test_annuler_d_un_toucher(donnees, allume, transcription, utilisateur, connecte):
    deposer_vocal(donnees)
    boite.relever()
    lire(LECTURE_VOCAL)
    message = MessageRecu.objects.get()
    premiere = demandes()[0]
    reponse = connecte.post(reverse("assistant:message_annuler", args=[message.pk]),
                            {"demande": premiere.pk})
    assert reponse.status_code == 302
    assert [d.statut for d in demandes()] == [StatutDemande.ANNULEE, StatutDemande.A_PLANIFIER,
                                               StatutDemande.A_PLANIFIER]
    connecte.post(reverse("assistant:message_annuler", args=[message.pk]))
    assert all(d.statut == StatutDemande.ANNULEE for d in demandes())
    lieu = Lieu.objects.get()
    assert lieu.archive_le is not None                       # archivé, jamais supprimé
    assert Tache.objects.get(cle=boite.cle_tache_lieu(lieu)).statut == Tache.Statut.ANNULEE
    assert Demande.objects.count() == 3


def test_lieu_connu_reutilise(donnees, allume, transcription):
    lieu = Lieu.objects.create(nom_affichage="Ehpad les exemples fictifs", type=TypeLieu.EHPAD)
    deposer_vocal(donnees)
    boite.relever()
    lire(LECTURE_VOCAL)
    assert Lieu.objects.count() == 1
    assert {d.lieu_id for d in demandes()} == {lieu.pk} and len(demandes()) == 3
    assert not Tache.objects.filter(cle__startswith="boite:lieu:").exists()


def test_homonyme_fiche_a_relire_puis_demandes(donnees, allume, transcription, utilisateur,
                                               connecte):
    proche = Lieu.objects.create(nom_affichage="EHPAD Les Exemples", type=TypeLieu.EHPAD)
    Lieu.objects.create(nom_affichage="Clinique fictive du Parc", type=TypeLieu.CLINIQUE)
    deposer_vocal(donnees)
    boite.relever()
    lire(LECTURE_VOCAL)
    message = MessageRecu.objects.get()
    assert message.etat == EtatMessage.LIEU_A_CHOISIR and Demande.objects.count() == 0
    fiche = fiches.ouvertes(objet=message).get(champ="fiche:lieu:lieu")
    page = connecte.get(reverse("referentiels:fiche_a_relire", args=[fiche.pk])).content.decode()
    assert "C'est cet établissement" in page and "EHPAD Les Exemples" in page
    reponse = connecte.post(reverse("referentiels:fiche_a_relire_reprendre", args=[fiche.pk]),
                            {"existant": proche.pk})
    assert reponse.status_code == 302
    message.refresh_from_db()
    assert message.etat == EtatMessage.TRAITE and message.lieu == proche
    assert len(demandes()) == 3 and {d.lieu_id for d in demandes()} == {proche.pk}
    assert Lieu.objects.count() == 2


def test_reponse_du_notaire_notee(donnees, utilisateur):
    from apps.relances.models import DeclarationCreance, StatutRelance

    lieu = Lieu.objects.create(nom_affichage="Résidence fictive", type=TypeLieu.EHPAD)
    patient = Patient.objects.create(nom="Defunt", prenom="Fictif", lieu_de_vie=lieu)
    notaire = Contact.objects.create(type=TypeContact.AUTRE, nom="Notairefictif",
                                     email="etude@notaire-fictif.invalid")
    declaration = DeclarationCreance.objects.create(
        patient=patient, notaire=notaire, montant=Decimal("88.37"),
        statut=StatutRelance.ENVOYEE, envoyee_le=LE_14 - timedelta(days=3))
    deposer(donnees, expediteur="Étude fictive <Etude@Notaire-Fictif.invalid>",
            objet="Re: déclaration de créance", texte="Bien reçu, nous revenons vers vous.")
    boite.relever()
    message = MessageRecu.objects.get()
    assert message.genre == GenreMessage.NOTAIRE and message.etat == EtatMessage.TRAITE
    declaration.refresh_from_db()
    assert declaration.reponse_recue_le == LE_14.date()
    assert not DemandeIA.objects.exists()


def test_transcription_indisponible_puis_texte_tape(donnees, allume, transcription, connecte):
    transcription.indisponible = True
    deposer_vocal(donnees)
    boite.relever()
    message = MessageRecu.objects.get()
    assert message.etat == EtatMessage.A_ECOUTER and message.transcription == ""
    tache = Tache.objects.get(cle=boite.cle_tache_ecoute(message))
    assert tache.libelle.startswith("Écouter le message vocal reçu le 14/11/2026")
    assert tache.url_cible == reverse("assistant:message", args=[message.pk])
    page = connecte.get(tache.url_cible).content.decode()
    assert "<audio" in page and 'name="texte"' in page
    piece = message.pieces.get()
    son = connecte.get(reverse("assistant:piece", args=[piece.pk]))
    assert son.status_code == 200 and son["Content-Type"] == "audio/mpeg"
    reponse = connecte.post(reverse("assistant:message_transcrire", args=[message.pk]),
                            {"texte": VOCAL})
    assert reponse.status_code == 302
    message.refresh_from_db()
    assert message.transcription_tapee and message.etat == EtatMessage.EN_LECTURE
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    lire(LECTURE_VOCAL)
    assert len(demandes()) == 3


def test_ordonnance_jointe_rattachee(donnees, allume):
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Saules", type=TypeLieu.EHPAD)
    patient = Patient.objects.create(nom="Fictive", prenom="Jeanne", lieu_de_vie=lieu)
    texte = ("Bonjour, veuillez trouver ci-joint l'ordonnance pour le bilan de déglutition de "
             "Mme FICTIVE Jeanne, à la Résidence fictive des Saules.")
    deposer(donnees, expediteur="IDEC <idec@saules.invalid>", objet="Ordonnance", texte=texte,
            pieces=[("ordonnance.png", "image/png", png_fictif())])
    boite.relever()
    message = MessageRecu.objects.get()
    assert message.genre == GenreMessage.ORDONNANCE
    lire({"demande_de_bilan": "oui", "citation": "l'ordonnance pour le bilan de déglutition",
          "demandeur": None, "fonction": None, "etablissement": "Résidence fictive des Saules",
          "telephone": None, "patients": [{"nom": "FICTIVE", "prenom": "Jeanne",
                                           "naissance": None}],
          "nombre_bilans": None, "motif": "bilan de déglutition"})
    demande = Demande.objects.get()
    assert demande.patient == patient and demande.ordonnance is not None
    piece = message.pieces.get()
    assert piece.etat == EtatPiece.CLASSEE and piece.ordonnance_pk == demande.ordonnance_id


def test_pieces_a_classer_puis_c_est_l_ordonnance_de(donnees, allume, connecte):
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Saules", type=TypeLieu.EHPAD)
    patient = Patient.objects.create(nom="Fictive", prenom="Jeanne", lieu_de_vie=lieu)
    from apps.actes import demandes as dem

    demande = dem.creer_demande(date=LE_14.date(), canal=CanalDemande.EMAIL, patient=patient)
    deposer(donnees, expediteur="IDEC <idec@saules.invalid>", objet="Documents",
            texte="Voici les documents.", pieces=[("a.png", "image/png", png_fictif()),
                                                   ("b.png", "image/png", png_fictif(60, 40))])
    boite.relever()
    lire({"demande_de_bilan": "non", "citation": None, "demandeur": None, "fonction": None,
          "etablissement": None, "telephone": None, "patients": [], "nombre_bilans": None,
          "motif": None})
    message = MessageRecu.objects.get()
    assert message.etat == EtatMessage.A_TRIER
    a, b = message.pieces.order_by("pk")
    assert a.etat == b.etat == EtatPiece.A_CLASSER
    page = connecte.get(reverse("assistant:message", args=[message.pk])).content.decode()
    assert "C&#x27;est l&#x27;ordonnance de" in page or "C'est l'ordonnance de" in page
    assert "Pièces reçues à classer" in connecte.get(reverse("assistant:boite")).content.decode()
    connecte.post(reverse("assistant:piece_classer", args=[a.pk]), {"demande": demande.pk})
    connecte.post(reverse("assistant:piece_ignorer", args=[b.pk]))
    a.refresh_from_db(), b.refresh_from_db(), demande.refresh_from_db()
    assert a.etat == EtatPiece.CLASSEE and demande.ordonnance_id == a.ordonnance_pk
    assert b.etat == EtatPiece.IGNOREE


def test_erreur_sur_un_message_sans_blocage(donnees, allume, monkeypatch):
    origine = boite.demander_lecture

    def en_panne(message, utilisateur=None):
        if message.objet == "panne":
            raise RuntimeError(f"panne fictive {TEMOIN}")
        return origine(message, utilisateur)

    monkeypatch.setattr(boite, "demander_lecture", en_panne)
    deposer(donnees, expediteur="A <a@exemple.invalid>", objet="panne", texte="Un bilan svp.")
    deposer(donnees, expediteur="B <b@exemple.invalid>", objet="normal", texte="Un bilan svp.")
    boite.relever()
    panne, normal = MessageRecu.objects.order_by("pk")
    assert panne.etat == EtatMessage.A_REPRENDRE and panne.erreur
    assert normal.etat == EtatMessage.EN_LECTURE
    incident = Incident.objects.get()
    assert incident.type_exception.endswith("RuntimeError") and TEMOIN not in incident.pile


def test_erreur_a_l_application_de_la_lecture(donnees, allume, transcription, monkeypatch):
    def casse(*args, **kwargs):
        raise ValueError("lecture cassée")

    monkeypatch.setattr(boite, "creer_demandes", casse)
    deposer_vocal(donnees)
    boite.relever()
    lire(LECTURE_VOCAL)
    message = MessageRecu.objects.get()
    assert message.etat == EtatMessage.A_REPRENDRE and Demande.objects.count() == 0
    assert Lieu.objects.count() == 0                     # tout ou rien
    assert DemandeIA.objects.get(competence=boite.CODE_LECTURE).statut == "terminee"


# --- Accueil et écrans -----------------------------------------------------------------------


def test_bloc_de_l_accueil(donnees, allume, transcription, connecte):
    accueil = reverse("socle:accueil")
    assert "Demandes reçues" not in connecte.get(accueil).content.decode()
    deposer_vocal(donnees)
    boite.relever()
    html = connecte.get(accueil).content.decode()
    assert "Demandes reçues" in html and "en attente de lecture" in html
    lire(LECTURE_VOCAL)
    html = connecte.get(accueil).content.decode()
    assert f"Demande de 3 bilans — {NOM_EHPAD}" in html
    assert "message vocal du 14/11" in html and "Écouter / lire" in html
    assert "Choisir le jour" in html, html[html.find("demandes-recues"):][:3000]
    assert "Fiche de l'établissement" in html
    assert "Relire : EXEMPLA" in html
    message = MessageRecu.objects.get()
    connecte.post(reverse("assistant:message_traite", args=[message.pk]), {"suite": "accueil"})
    assert "Demandes reçues" not in connecte.get(accueil).content.decode()


def test_assistant_eteint_le_message_attend(donnees, connecte):
    deposer(donnees, expediteur="IDEC <idec@exemple.invalid>", objet="Demande",
            texte="Bonjour, un bilan de déglutition à la Résidence fictive.")
    boite.relever()
    message = MessageRecu.objects.get()
    assert message.etat == EtatMessage.EN_LECTURE and message.demande_ia is None
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "en attente de lecture" in html
    page = connecte.get(reverse("assistant:message", args=[message.pk])).content.decode()
    assert "Saisir une demande à la main" in page and "éteint" in page
    essais.allumer()
    boite.relever_si_du()                              # relève coupée : lecture redemandée
    message.refresh_from_db()
    assert message.demande_ia is not None


def test_ecrans_et_acces(donnees, client, utilisateur, connecte):
    assert connecte.get(reverse("assistant:boite")).status_code == 200
    assert "Boîte de réception" in connecte.get(reverse("assistant:ecran")).content.decode()
    deposer(donnees, objet="Essai")
    reponse = connecte.post(reverse("assistant:boite_relever"))
    assert reponse.status_code == 302
    message = MessageRecu.objects.get()
    assert connecte.get(reverse("assistant:message", args=[message.pk])).status_code == 200
    for nom in ("boite_relever",):
        assert connecte.get(reverse(f"assistant:{nom}")).status_code == 405
    for nom in ("message_transcrire", "message_annuler", "message_traite", "message_reprendre",
                "message_recopier", "piece_classer", "piece_ignorer"):
        assert connecte.get(reverse(f"assistant:{nom}", args=[1])).status_code == 405
    connecte.logout()
    for nom, args in (("boite", []), ("boite_relever", []), ("message", [message.pk]),
                      ("piece", [1]), ("message_transcrire", [message.pk])):
        reponse = client.get(reverse(f"assistant:{nom}", args=args))
        assert reponse.status_code == 302 and "/connexion/" in reponse["Location"]


# --- Démonstration -------------------------------------------------------------------------


def test_commande_de_demonstration(donnees, allume, tmp_path):
    image = tmp_path / "ordonnance-fictive.png"
    image.write_bytes(png_fictif())
    call_command("deposer_message_fictif", ordonnance=image, relever=True)
    vocal = MessageRecu.objects.get(genre=GenreMessage.VOCAL)
    assert "trois bilans" in vocal.transcription
    services.traiter_file()          # exemples du mode simulé : aucun appel réseau
    vocal.refresh_from_db()
    assert vocal.etat == EtatMessage.TRAITE
    lieu = Lieu.objects.get(nom_affichage=NOM_EHPAD)
    assert lieu.type == TypeLieu.EHPAD and lieu.telephone == "01 23 45 67 89"
    # Le vocal (relevé le premier) : 3 demandes ; l'e-mail avec l'ordonnance : 1 de plus,
    # pour la patiente nommée (fiche à relire), l'ordonnance restant à classer.
    assert Demande.objects.filter(lieu=lieu).count() == 4
    ordonnance = MessageRecu.objects.get(genre=GenreMessage.ORDONNANCE)
    assert ordonnance.lieu == lieu and ordonnance.pieces.get().etat == EtatPiece.A_CLASSER
    assert not Proposition.objects.filter(statut=StatutProposition.ACCEPTEE).exists()
