"""Autres numéros de téléphone d'une fiche de contact ou de lieu (décision D124 du
22/11/2026) : modèle, forme, doublons, retrait (archivé, jamais supprimé), écrans, fenêtre
du « + », reconnaissance par le numéro, export. Données fictives seulement.
"""
import json
import re
import zipfile

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.referentiels import export, fiches_proposees, telephones
from apps.referentiels.models import (
    Contact,
    ContactLieu,
    ContactPatient,
    Lieu,
    NumeroTelephone,
    Patient,
    RoleContact,
    SorteNumero,
    TypeContact,
    TypeLieu,
)
from apps.referentiels.normalisation import telephone_comparable
from apps.socle.models import Journal, Tache

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
FIXE = "01 00 00 00 21"
FIXE_2 = "01 00 00 00 22"
PORTABLE = "06 00 00 00 23"


@pytest.fixture
def lieu():
    return Lieu.objects.create(nom_affichage="Résidence fictive des Numéros",
                               type=TypeLieu.EHPAD, telephone=FIXE)


@pytest.fixture
def contact():
    return Contact.objects.create(type=TypeContact.IDEC, nom="Fictifone", prenom="Lise",
                                  telephone_fixe=FIXE)


def _journal_texte() -> str:
    return json.dumps(list(Journal.objects.values("action", "detail")), ensure_ascii=False,
                      default=str)


# --- Forme et comparaison ---------------------------------------------------------------------


@pytest.mark.parametrize("ecriture", ["01 00 00 00 21", "0100000021", "01.00.00.00.21",
                                      "+33 1 00 00 00 21", "0033 1 00 00 00 21",
                                      "+33 (0)1 00 00 00 21", "01-00-00-00-21"])
def test_ecritures_du_meme_numero(ecriture):
    assert telephone_comparable(ecriture) == "0100000021"
    assert telephones.normaliser(ecriture) == "01 00 00 00 21"


@pytest.mark.parametrize("ecriture", ["", "   ", "01 00 00 00 2", "12345", "appeler Marie",
                                      "01 00 00 00 21 poste 3", "+33"])
def test_numero_mal_forme_refuse(ecriture):
    with pytest.raises(ValidationError):
        telephones.normaliser(ecriture)


def test_numero_etranger_garde_tel_quel():
    assert telephones.normaliser("+41 22 000 00 00") == "+41 22 000 00 00"


@pytest.mark.parametrize("numero, sorte", [("06 00 00 00 01", "portable"),
                                           ("+33 7 00 00 00 01", "portable"),
                                           ("01 00 00 00 01", "fixe"),
                                           ("09 00 00 00 01", "fixe")])
def test_sorte_selon_le_numero(numero, sorte):
    assert telephones.sorte_selon_numero(numero) == sorte


# --- Modèle ------------------------------------------------------------------------------------


def test_un_numero_appartient_a_une_seule_fiche(lieu, contact):
    with pytest.raises(IntegrityError), transaction.atomic():
        NumeroTelephone.objects.create(lieu=lieu, contact=contact, numero=FIXE_2)
    with pytest.raises(IntegrityError), transaction.atomic():
        NumeroTelephone.objects.create(numero=FIXE_2)


def test_jamais_supprime(lieu):
    ajout = telephones.ajouter(lieu, FIXE_2)
    with pytest.raises(ValidationError):
        ajout.autre.delete()
    with pytest.raises(ValidationError):
        NumeroTelephone.objects.all().delete()


def test_ajout_autant_de_numeros_que_necessaire(contact):
    telephones.ajouter(contact, FIXE_2, note="accueil de nuit")
    telephones.ajouter(contact, "01 00 00 00 24", sorte=SorteNumero.SECRETARIAT,
                       note="ligne directe")
    telephones.ajouter(contact, PORTABLE)
    numeros = contact.tous_les_numeros
    assert [n.numero for n in numeros] == [FIXE, FIXE_2, "01 00 00 00 24", PORTABLE]
    assert [n.sorte for n in numeros] == ["fixe", "fixe", "secretariat", "portable"]
    assert [n.note for n in numeros] == ["", "accueil de nuit", "ligne directe", ""]
    assert contact.telephone_fixe == FIXE                    # le principal ne bouge pas
    assert contact.a_un_portable


@pytest.mark.parametrize("ecriture", ["+33 1 00 00 00 21", "0100000021", "01.00.00.00.21"])
def test_pas_de_doublon_avec_le_numero_principal(contact, ecriture):
    with pytest.raises(telephones.NumeroEnDouble, match="déjà sur la fiche"):
        telephones.ajouter(contact, ecriture)
    assert not contact.autres_numeros.exists()


def test_pas_de_doublon_entre_autres_numeros(lieu):
    telephones.ajouter(lieu, FIXE_2)
    with pytest.raises(telephones.NumeroEnDouble):
        telephones.ajouter(lieu, "+33 1 00 00 00 22")
    assert lieu.autres_numeros.count() == 1


def test_le_meme_numero_sur_deux_fiches_est_permis(lieu, contact):
    telephones.ajouter(lieu, FIXE_2)
    telephones.ajouter(contact, FIXE_2)
    assert NumeroTelephone.objects.count() == 2


def test_fiche_archivee_refusee(contact):
    contact.archiver()
    with pytest.raises(ValidationError, match="archivée"):
        telephones.ajouter(contact, FIXE_2)


def test_ajout_journalise_sans_le_numero(contact, utilisateur):
    ajout = telephones.ajouter(contact, FIXE_2, note="accueil de nuit", utilisateur=utilisateur)
    trace = Journal.objects.get(action="telephone_ajoute")
    assert trace.objet_id == contact.pk and trace.detail["numero_id"] == ajout.autre.pk
    assert "0100000022" not in _journal_texte() and FIXE_2 not in _journal_texte()
    assert "accueil de nuit" not in _journal_texte()


def test_retrait_archive_et_journalise_sans_le_numero(contact, utilisateur):
    ajout = telephones.ajouter(contact, FIXE_2)
    assert telephones.retirer(ajout.autre, utilisateur)
    autre = NumeroTelephone.objects.get(pk=ajout.autre.pk)      # toujours en base
    assert autre.archive_le is not None
    assert [n.numero for n in contact.tous_les_numeros] == [FIXE]
    trace = Journal.objects.get(action="telephone_retire")
    assert trace.detail == {"numero_id": autre.pk}
    assert FIXE_2 not in _journal_texte()
    # Retiré, il peut revenir : nouvel ajout, ou « Remettre ».
    telephones.ajouter(contact, FIXE_2)
    with pytest.raises(telephones.NumeroEnDouble):
        telephones.remettre(autre, utilisateur)
    assert NumeroTelephone.objects.filter(contact=contact).count() == 2


def test_remettre_un_numero_retire(lieu):
    ajout = telephones.ajouter(lieu, FIXE_2)
    telephones.retirer(ajout.autre)
    assert telephones.remettre(ajout.autre)
    assert [n.numero for n in lieu.tous_les_numeros] == [FIXE, FIXE_2]


@pytest.mark.parametrize("regle, champ_attendu", [
    (telephones.EMPLACEMENT, "telephone_portable"),   # emplacement « portable » vide
    (telephones.SI_AUCUN, ""),                        # la fiche a déjà un numéro
    (telephones.AUTRES, ""),
])
def test_regles_de_placement(contact, regle, champ_attendu):
    ajout = telephones.ajouter(contact, PORTABLE, regle=regle)
    assert ajout.champ == champ_attendu
    contact.refresh_from_db()
    assert (contact.telephone_portable == PORTABLE) is bool(champ_attendu)


def test_apprendre_ne_leve_jamais(contact):
    assert telephones.apprendre(contact, FIXE, source="essai") is None          # déjà là
    assert telephones.apprendre(contact, "n'importe quoi", source="essai") is None
    assert telephones.apprendre(None, FIXE_2, source="essai") is None


# --- Reconnaissance par le numéro ---------------------------------------------------------------


def test_lieux_et_contacts_du_numero(lieu, contact):
    telephones.ajouter(lieu, FIXE_2)
    telephones.ajouter(contact, PORTABLE)
    assert telephones.lieux_du_numero("+33 1 00 00 00 21") == [lieu]       # principal
    assert telephones.lieux_du_numero("01.00.00.00.22") == [lieu]          # autre numéro
    assert telephones.contacts_du_numero("0033 6 00 00 00 23") == [contact]
    assert telephones.contacts_du_numero("01 00 00 00 21") == [contact]
    archive = Lieu.objects.create(nom_affichage="Ancien site fictif", type=TypeLieu.EHPAD,
                                  telephone=FIXE_2)
    archive.archiver()
    assert telephones.lieux_du_numero(FIXE_2) == [lieu]


def test_homonymes_lieu_par_un_autre_numero(lieu):
    telephones.ajouter(lieu, FIXE_2)
    trouves = fiches_proposees.homonymes_lieu({"nom": "Nom sans rapport",
                                               "telephone": "+33 1 00 00 00 22"})
    assert [h.objet for h in trouves] == [lieu]
    assert trouves[0].certain and trouves[0].raison == "même téléphone"
    assert any("01 00 00 00 21, 01 00 00 00 22" in d for d in trouves[0].details)


def test_homonymes_contact_par_un_de_ses_numeros(contact):
    telephones.ajouter(contact, PORTABLE)
    trouves = fiches_proposees.homonymes_contact({"nom": "Autrenom",
                                                  "telephone_portable": "06.00.00.00.23"})
    assert [h.objet for h in trouves] == [contact]
    assert not trouves[0].certain and trouves[0].raison == "même téléphone"


# --- Écrans -------------------------------------------------------------------------------------


def test_fiche_contact_liste_avec_appeler(connecte, contact):
    telephones.ajouter(contact, FIXE_2, note="accueil de nuit")
    telephones.ajouter(contact, PORTABLE)
    page = connecte.get(reverse("referentiels:contact", args=[contact.pk])).content.decode()
    assert "Autres numéros" in page
    assert 'href="tel:0100000022"' in page and 'href="tel:0600000023"' in page
    assert "accueil de nuit" in page
    assert page.count(">Appeler</a>") == 2
    assert page.count(">Retirer</button>") == 2
    assert "Ajouter ce numéro" in page


def test_fiche_lieu_trois_numeros(connecte, lieu):
    telephones.ajouter(lieu, FIXE_2, note="accueil de nuit")
    telephones.ajouter(lieu, PORTABLE, note="cadre de santé")
    page = connecte.get(reverse("referentiels:lieu", args=[lieu.pk])).content.decode()
    assert f"Appeler {FIXE}" in page
    assert 'href="tel:0100000022"' in page and 'href="tel:0600000023"' in page
    assert "telephone_2" not in page and "Second téléphone" not in page


def test_ajouter_puis_retirer_depuis_la_fiche(connecte, contact):
    url = reverse("referentiels:numero_ajouter", args=["contact", contact.pk])
    reponse = connecte.post(url, {"numero": "+33 1 00 00 00 22", "sorte": "",
                                  "note": "  accueil   de nuit "}, **HX)
    assert reponse.status_code == 200
    texte = reponse.content.decode()
    assert "Numéro 01 00 00 00 22 ajouté." in texte
    autre = contact.autres_numeros.get()
    assert (autre.numero, autre.sorte, autre.note) == (FIXE_2, "fixe", "accueil de nuit")
    # Doublon : refusé, message simple, saisie conservée.
    reponse = connecte.post(url, {"numero": "0100000022"}, **HX)
    assert reponse.status_code == 422
    assert "déjà sur la fiche" in reponse.content.decode()
    # Mal formé.
    reponse = connecte.post(url, {"numero": "12"}, **HX)
    assert reponse.status_code == 422 and "10 chiffres" in reponse.content.decode()
    # Retrait : disparaît de l'écran, reste en base, « Remettre » proposé.
    reponse = connecte.post(reverse("referentiels:numero_retirer", args=[autre.pk]), **HX)
    texte = reponse.content.decode()
    assert "retiré de la fiche" in texte and "Remettre ce numéro" in texte
    assert 'href="tel:0100000022"' not in texte
    autre.refresh_from_db()
    assert autre.archive_le is not None
    reponse = connecte.post(reverse("referentiels:numero_remettre", args=[autre.pk]), **HX)
    assert 'href="tel:0100000022"' in reponse.content.decode()


def test_sans_htmx_retour_sur_la_fiche(connecte, lieu):
    reponse = connecte.post(reverse("referentiels:numero_ajouter", args=["lieu", lieu.pk]),
                            {"numero": FIXE_2})
    assert reponse.status_code == 302
    assert reponse.url == reverse("referentiels:lieu", args=[lieu.pk]) + f"#numeros-lieu-{lieu.pk}"
    assert lieu.autres_numeros.get().numero == FIXE_2


def test_fiche_archivee_ni_ajout_ni_retrait(connecte, contact):
    ajout = telephones.ajouter(contact, FIXE_2)
    contact.archiver()
    page = connecte.get(reverse("referentiels:contact", args=[contact.pk])).content.decode()
    assert "Ajouter ce numéro" not in page and ">Retirer</button>" not in page
    reponse = connecte.post(reverse("referentiels:numero_retirer", args=[ajout.autre.pk]), **HX)
    assert reponse.status_code == 422
    assert reponse.status_code == 422 and contact.autres_numeros.actifs().count() == 1


def test_modele_inconnu(connecte):
    assert connecte.post(reverse("referentiels:numero_ajouter", args=["patient", 1]),
                         {"numero": FIXE}).status_code == 404


def test_medecins_a_appeler_montre_tous_les_numeros(connecte, lieu):
    medecin = Contact.objects.create(type=TypeContact.MEDECIN, nom="Appelfictif",
                                     telephone_secretariat=FIXE)
    telephones.ajouter(medecin, FIXE_2, note="ligne directe")
    Patient.objects.create(nom="Fictivon", prenom="Rose", lieu_de_vie=lieu,
                           medecin_traitant=medecin)
    page = connecte.get(reverse("referentiels:medecins_a_appeler")).content.decode()
    assert 'href="tel:0100000021"' in page and 'href="tel:0100000022"' in page
    assert "ligne directe" in page


def test_portable_parmi_les_autres_numeros_clot_la_tache_trouver(contact):
    """« Trouver le téléphone ou l'e-mail de … » : un portable parmi les autres numéros
    suffit, comme le portable principal."""
    from apps.referentiels import coordonnees

    regle = lambda c: True  # noqa: E731 (relance due pour ce contact, simulée)
    coordonnees.enregistrer_regle_relance(regle)
    try:
        coordonnees.verifier_contact(contact)
        cle = coordonnees.cle_payeur(contact.pk)
        assert Tache.objects.get(cle=cle).statut == Tache.Statut.A_FAIRE
        telephones.ajouter(contact, PORTABLE)
        assert Tache.objects.get(cle=cle).statut == Tache.Statut.FAITE
    finally:
        coordonnees._REGLES_RELANCE.remove(regle)


# --- Fenêtre du « + » ---------------------------------------------------------------------------


def _ajout_rapide(connecte, donnees):
    return connecte.post(reverse("referentiels:ajout_rapide", args=["contact"]), donnees, **HX)


def test_plus_utiliser_celui_ci_emplacement_occupe_va_dans_autres(connecte, contact, lieu):
    reponse = _ajout_rapide(connecte, {"nom": "Fictifone", "prenom": "Lise",
                                       "type": TypeContact.IDEC, "telephone": FIXE_2,
                                       "utiliser": contact.pk, "ctx_rattacher": lieu.pk})
    assert reponse.status_code == 200
    contact.refresh_from_db()
    assert contact.telephone_fixe == FIXE                     # jamais écrasé
    assert contact.autres_numeros.get().numero == FIXE_2      # jamais perdu
    assert "numéro ajouté à ses autres numéros" in reponse.content.decode()
    assert ContactLieu.objects.filter(contact=contact, lieu=lieu).exists()


def test_plus_utiliser_celui_ci_emplacement_libre(connecte, contact):
    _ajout_rapide(connecte, {"nom": "Fictifone", "type": TypeContact.IDEC,
                             "telephone": "07 00 00 00 25", "utiliser": contact.pk})
    contact.refresh_from_db()
    assert contact.telephone_portable == "07 00 00 00 25"
    assert not contact.autres_numeros.exists()


def test_plus_utiliser_celui_ci_meme_numero_rien_ne_change(connecte, contact):
    _ajout_rapide(connecte, {"nom": "Fictifone", "type": TypeContact.IDEC,
                             "telephone": "+33 1 00 00 00 21", "utiliser": contact.pk})
    contact.refresh_from_db()
    assert contact.telephone_fixe == FIXE and not contact.autres_numeros.exists()


def test_plus_numero_mal_forme_refuse(connecte):
    reponse = _ajout_rapide(connecte, {"nom": "Nouveaufictif", "type": TypeContact.IDEC,
                                       "telephone": "12 34"})
    assert reponse.status_code == 422 and not Contact.objects.exists()


def test_plus_creation_numero_mis_en_forme(connecte):
    _ajout_rapide(connecte, {"nom": "Nouveaufictif", "type": TypeContact.IDEC,
                             "telephone": "+33 6 00 00 00 26"})
    assert Contact.objects.get().telephone_portable == "06 00 00 00 26"


def test_mention_decision_provisoire_retiree():
    from apps.referentiels import forms

    source = forms.AjoutRapideContactForm.__doc__
    assert "D124" in source and "DÉCISION PROVISOIRE" not in source


# --- Export des données d'un patient ------------------------------------------------------------


def test_export_reprend_les_autres_numeros_du_contact(tmp_path, lieu, contact):
    patient = Patient.objects.create(nom="Fictivon", prenom="Rose", lieu_de_vie=lieu)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    garde = telephones.ajouter(contact, FIXE_2, note="accueil de nuit")
    retire = telephones.ajouter(contact, PORTABLE)
    telephones.retirer(retire.autre)
    chemin = export.exporter_patient(patient, tmp_path)
    with zipfile.ZipFile(chemin) as archive:
        donnees = json.loads(archive.read(export.NOM_DONNEES))
    contacts = next(s for s in donnees["references"] if s["modele"] == "referentiels.contact")
    fiche = next(o for o in contacts["objets"] if o["id"] == contact.pk)
    numeros = fiche["champs"]["Autres numéros de téléphone"]
    assert [(n["Numéro"], n["Note"], n["Retiré le"] is None) for n in numeros] == [
        (FIXE_2, "accueil de nuit", True), (PORTABLE, "", False)]
    assert garde.autre.pk
    assert re.search(r"Autres numéros", json.dumps(donnees, ensure_ascii=False))
