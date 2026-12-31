"""Numéros appris par la boîte de réception (décisions D124 et D125 du 22/11/2026).

- Message vocal d'un établissement ou d'une personne déjà connus : le numéro de l'appelant
  (une donnée du message) est AJOUTÉ d'office à la fiche s'il n'y est pas : numéro principal
  si la fiche n'en a aucun, sinon dans « Autres numéros » avec la note « message vocal du
  JJ/MM/AAAA ». Toujours noté aussi sur la demande ; journal sans le numéro.
- E-mail : le numéro lu par l'assistant n'est jamais écrit tout seul ; il devient une
  proposition « Ajouter le … à la fiche de … ? » dans « À vérifier », acceptée ou ignorée.
  Il doit figurer tel quel (aux séparateurs près) dans le texte, sinon il est écarté.

Boîte, transcription SIMULÉES ; faux modèle. Données fictives seulement. Aucun réseau.
"""
import json

import pytest
from django.urls import reverse

from apps.actes.models import Demande
from apps.assistant import boite, services
from apps.assistant.models import EtatMessage, MessageRecu, Proposition, StatutProposition
from apps.referentiels import fiches_proposees as fiches
from apps.referentiels import telephones
from apps.referentiels.models import (
    Contact,
    ContactLieu,
    Lieu,
    NumeroTelephone,
    SorteNumero,
    TypeContact,
    TypeLieu,
)
from apps.socle.models import Journal
from connecteurs import registre
from connecteurs.transcription import TranscriptionSimulee
from tests.assistant.test_boite import (  # noqa: F401 (fixtures)
    allume,
    deposer,
    deposer_vocal,
    donnees,
    lire,
)

pytestmark = pytest.mark.django_db

NOM_EHPAD = "EHPAD fictif des Numéros"
APPELANT = "01 00 00 00 41"        # numéro dit dans le message vocal fictif
NUMERO_FICHE = "01 00 00 00 05"    # numéro fictif déjà sur la fiche
VOCAL = ("Bonjour, ici Madame Numerica, infirmière coordinatrice de l'EHPAD fictif des "
         "Numéros. Je vous appelle pour une demande de deux bilans de déglutition. Vous "
         "pouvez me rappeler au 01 00 00 00 41. Merci.")
LECTURE_VOCAL = {
    "demande_de_bilan": "oui", "citation": "une demande de deux bilans de déglutition",
    "demandeur": "Madame Numerica", "fonction": "infirmière coordinatrice",
    "etablissement": NOM_EHPAD, "telephone": APPELANT, "patients": [],
    "nombre_bilans": 2, "motif": "bilans de déglutition"}
NOTE_VOCAL = "message vocal du 14/11/2026"


@pytest.fixture
def transcription():
    with registre.remplacer(transcription=TranscriptionSimulee(texte=VOCAL)):
        yield


def _journal_texte() -> str:
    return json.dumps(list(Journal.objects.values("action", "detail")), ensure_ascii=False,
                      default=str)


def _recevoir_vocal(donnees, lecture=LECTURE_VOCAL):
    deposer_vocal(donnees)
    boite.relever()
    lire(lecture)
    return MessageRecu.objects.get()


def _ehpad(**champs):
    return Lieu.objects.create(nom_affichage=NOM_EHPAD, type=TypeLieu.EHPAD, **champs)


# --- Message vocal : fiche de l'établissement ------------------------------------------------


def test_vocal_fiche_sans_numero_devient_le_numero_principal(donnees, allume, transcription):
    lieu = _ehpad()
    message = _recevoir_vocal(donnees)
    lieu.refresh_from_db()
    assert message.lieu == lieu and not message.lieu_cree
    assert lieu.telephone == APPELANT
    assert not NumeroTelephone.objects.exists()
    assert message.telephone == APPELANT                       # noté sur le message
    assert all(f"Numéro à rappeler : {APPELANT}" in d.note for d in Demande.objects.all())
    assert "numéro principal" in message.resume
    trace = Journal.objects.get(action="modification", objet_id=lieu.pk,
                                objet_type="referentiels.lieu")
    assert trace.detail["champs"] == ["telephone"] and trace.detail["source"] == "boite"
    assert APPELANT not in _journal_texte() and "0100000041" not in _journal_texte()


@pytest.mark.parametrize("ecriture", ["+33 1 00 00 00 41", "0100000041", "01.00.00.00.41",
                                      "0033 1 00 00 00 41"])
def test_vocal_meme_numero_autre_ecriture_rien_ne_change(donnees, allume, transcription,
                                                         ecriture):
    lieu = _ehpad(telephone=ecriture)
    message = _recevoir_vocal(donnees)
    lieu.refresh_from_db()
    assert message.lieu == lieu
    assert lieu.telephone == ecriture and not NumeroTelephone.objects.exists()
    assert not Journal.objects.filter(objet_type="referentiels.lieu", objet_id=lieu.pk,
                                      action__in=("modification", "telephone_ajoute")).exists()


def test_vocal_autre_numero_ajoute_dans_autres_numeros(donnees, allume, transcription):
    lieu = _ehpad(telephone=NUMERO_FICHE)
    message = _recevoir_vocal(donnees)
    lieu.refresh_from_db()
    assert lieu.telephone == NUMERO_FICHE                    # le principal ne bouge pas
    (autre,) = lieu.autres_numeros.all()
    assert (autre.numero, autre.sorte, autre.note) == (APPELANT, SorteNumero.FIXE, NOTE_VOCAL)
    assert [n.numero for n in lieu.tous_les_numeros] == [NUMERO_FICHE, APPELANT]
    assert all(f"Numéro à rappeler : {APPELANT}" in d.note for d in Demande.objects.all())
    assert "Autres numéros" in message.resume
    trace = Journal.objects.get(action="telephone_ajoute", objet_id=lieu.pk)
    assert trace.detail == {"numero_id": autre.pk, "sorte": "fixe", "source": "boite",
                            "message": message.pk}
    assert APPELANT not in _journal_texte()


def test_vocal_troisieme_numero_sans_limite(donnees, allume, transcription):
    lieu = _ehpad(telephone=NUMERO_FICHE)
    telephones.ajouter(lieu, "01 00 00 00 06", note="accueil de nuit")
    _recevoir_vocal(donnees)
    assert [n.numero for n in lieu.tous_les_numeros] == [NUMERO_FICHE, "01 00 00 00 06",
                                                         APPELANT]


def test_vocal_numero_deja_dans_les_autres_rien_ne_change(donnees, allume, transcription):
    lieu = _ehpad(telephone=NUMERO_FICHE)
    telephones.ajouter(lieu, "+33 1 00 00 00 41")
    _recevoir_vocal(donnees)
    assert lieu.autres_numeros.count() == 1


def test_lieu_reconnu_par_un_de_ses_autres_numeros(donnees, allume, transcription):
    """Nom lu introuvable, mais le numéro de l'appelant est l'un des « Autres numéros »
    d'une fiche : c'est cet établissement."""
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive Clair-Matin",
                               type=TypeLieu.EHPAD, telephone=NUMERO_FICHE)
    telephones.ajouter(lieu, APPELANT)
    assert boite._lieux_du_telephone("+33 1 00 00 00 41") == [lieu]
    message = _recevoir_vocal(donnees, {**LECTURE_VOCAL, "etablissement": None})
    assert message.lieu == lieu and not message.lieu_cree


def test_un_numero_retire_ne_reconnait_plus_le_lieu(donnees):
    lieu = _ehpad(telephone=NUMERO_FICHE)
    ajout = telephones.ajouter(lieu, APPELANT)
    telephones.retirer(ajout.autre)
    assert boite._lieux_du_telephone(APPELANT) == []


def test_vocal_etablissement_choisi_apres_relecture(donnees, allume, transcription, connecte):
    proche = Lieu.objects.create(nom_affichage="EHPAD Numéros", type=TypeLieu.EHPAD,
                                 telephone=NUMERO_FICHE)
    Lieu.objects.create(nom_affichage="Clinique fictive du Parc", type=TypeLieu.CLINIQUE)
    message = _recevoir_vocal(donnees)
    assert message.etat == EtatMessage.LIEU_A_CHOISIR
    assert not proche.autres_numeros.exists()                # rien avant le choix
    fiche = fiches.ouvertes(objet=message).get(champ="fiche:lieu:lieu")
    connecte.post(reverse("referentiels:fiche_a_relire_reprendre", args=[fiche.pk]),
                  {"existant": proche.pk})
    assert MessageRecu.objects.get().lieu == proche
    assert [n.numero for n in proche.tous_les_numeros] == [NUMERO_FICHE, APPELANT]


# --- Message vocal : fiche de la personne qui appelle ----------------------------------------


def test_vocal_personne_connue_recoit_le_numero(donnees, allume, transcription):
    lieu = _ehpad(telephone=APPELANT)
    idec = Contact.objects.create(type=TypeContact.IDEC, nom="Numerica",
                                  telephone_portable="06 00 00 00 42")
    ContactLieu.objects.create(contact=idec, lieu=lieu)
    message = _recevoir_vocal(donnees)
    assert all(d.demandeur == idec for d in Demande.objects.all())
    (autre,) = idec.autres_numeros.all()
    assert (autre.numero, autre.note) == (APPELANT, NOTE_VOCAL)
    assert idec.telephone_portable == "06 00 00 00 42"
    assert not lieu.autres_numeros.exists()                  # déjà le numéro du lieu
    assert "personne qui appelle" in message.resume


def test_vocal_personne_reconnue_par_son_numero(donnees, allume, transcription):
    """Personne qui appelle reconnue par l'un de ses numéros (pas par son nom)."""
    lieu = _ehpad(telephone=NUMERO_FICHE)
    idec = Contact.objects.create(type=TypeContact.IDEC, nom="Autrenom")
    telephones.ajouter(idec, APPELANT, note="ligne directe")
    _recevoir_vocal(donnees)
    assert {d.demandeur_id for d in Demande.objects.all()} == {idec.pk}
    assert idec.autres_numeros.count() == 1
    lieu.refresh_from_db()
    assert lieu.autres_numeros.get().numero == APPELANT


# --- E-mail : proposition, jamais d'écriture d'office ----------------------------------------

SIGNATURE = ("Bonjour,\nPourriez-vous m'envoyer la facture du mois ?\n\nCordialement,\n"
             "Mme Signa, secrétariat\nLigne directe : 06.00.00.00.43\n")
LECTURE_SANS_DEMANDE = {
    "demande_de_bilan": "non", "citation": None, "demandeur": None, "fonction": None,
    "etablissement": None, "telephone": "06 00 00 00 43", "patients": [],
    "nombre_bilans": None, "motif": None}


def _email_de(donnees, contact, texte=SIGNATURE, lecture=LECTURE_SANS_DEMANDE):
    deposer(donnees, expediteur=f"Signa <{contact.email}>", objet="Facture", texte=texte)
    boite.relever()
    lire(lecture)
    return MessageRecu.objects.order_by("-pk").first()


def _propositions():
    return Proposition.objects.filter(demande__competence=telephones.CODE)


def test_email_numero_lu_propose_jamais_ecrit(donnees, allume):
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid",
                                     telephone_fixe=NUMERO_FICHE)
    _email_de(donnees, contact)
    contact.refresh_from_db()
    assert not contact.autres_numeros.exists() and contact.telephone_portable == ""
    (proposition,) = _propositions()
    assert proposition.objet() == contact and proposition.ouverte
    assert proposition.libelle == "Ajouter le 06 00 00 00 43 à la fiche de SIGNA ?"
    assert proposition.valeur == "06 00 00 00 43"
    assert "06 00 00 00 43" not in _journal_texte()


def test_email_proposition_acceptee_ajoute_le_numero(donnees, allume, utilisateur):
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid",
                                     telephone_fixe=NUMERO_FICHE)
    _email_de(donnees, contact)
    services.accepter(_propositions().get(), utilisateur)
    (autre,) = contact.autres_numeros.all()
    assert (autre.numero, autre.sorte, autre.note) == ("06 00 00 00 43", SorteNumero.PORTABLE,
                                                       "e-mail du 14/11/2026")
    assert contact.a_un_portable


def test_email_proposition_acceptee_fiche_sans_numero_principal(donnees, allume, utilisateur):
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid")
    _email_de(donnees, contact)
    services.accepter(_propositions().get(), utilisateur)
    contact.refresh_from_db()
    assert contact.telephone_portable == "06 00 00 00 43"
    assert not contact.autres_numeros.exists()


def test_email_proposition_ignoree_n_est_pas_reproposee(donnees, allume, utilisateur):
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid")
    _email_de(donnees, contact)
    services.ignorer(_propositions().get(), utilisateur)
    _email_de(donnees, contact)
    assert _propositions().count() == 1
    assert not contact.autres_numeros.exists()


def test_email_numero_deja_sur_la_fiche_rien_propose(donnees, allume):
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid",
                                     telephone_portable="+33 6 00 00 00 43")
    _email_de(donnees, contact)
    assert not _propositions().exists()


def test_email_numero_absent_du_texte_ecarte(donnees, allume):
    """Garde-fou : un numéro qui ne figure pas tel quel dans le message n'est jamais
    proposé, même si le modèle le rend."""
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid")
    texte = "Bonjour,\nMerci pour votre passage.\nMme Signa\n"
    _email_de(donnees, contact, texte=texte)
    assert not _propositions().exists()
    assert telephones.proposer_numero(contact, "06 00 00 00 99", texte=SIGNATURE) is None
    assert telephones.proposer_numero(contact, "06 00 00 00 43",
                                      texte="tel 06 00 00 00 431") is None
    assert telephones.proposer_numero(contact, "06 00 00 00 43",
                                      texte="tel +33 6 00 00 00 43") is not None


def test_email_etablissement_expediteur_recoit_la_proposition(donnees, allume):
    lieu = _ehpad(telephone=NUMERO_FICHE, email="accueil@ehpad-numeros.invalid")
    deposer(donnees, expediteur=f"Accueil <{lieu.email}>", objet="Question",
            texte="Bonjour,\nAccueil : 01 00 00 00 44\n")
    boite.relever()
    lire({**LECTURE_SANS_DEMANDE, "telephone": "01 00 00 00 44"})
    (proposition,) = _propositions()
    assert proposition.objet() == lieu
    assert proposition.libelle == f"Ajouter le 01 00 00 00 44 à la fiche de l'établissement {NOM_EHPAD} ?"
    lieu.refresh_from_db()
    assert not lieu.autres_numeros.exists()


def test_email_proposition_visible_dans_a_verifier_et_sur_la_fiche(donnees, allume, connecte):
    contact = Contact.objects.create(type=TypeContact.SECRETARIAT, nom="Signa",
                                     email="signa@exemple.invalid")
    _email_de(donnees, contact)
    page = connecte.get(reverse("assistant:a_verifier")).content.decode()
    assert "Ajouter le 06 00 00 00 43 à la fiche de SIGNA ?" in page
    fiche = connecte.get(reverse("referentiels:contact", args=[contact.pk])).content.decode()
    assert "Ajouter le 06 00 00 00 43 à la fiche de SIGNA ?" in fiche
    proposition = _propositions().get()
    assert proposition.statut == StatutProposition.PROPOSEE
