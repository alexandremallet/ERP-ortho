"""Assistant des demandes et des visites (décision D60) : e-mail collé → demandes de bilan ;
photo de l'agenda → visites.

Aucun appel réseau : réponses simulées (``apps.assistant.essais``) ou exemples du mode
simulé. Données fictives seulement (lieux, patients, e-mails et images inventés ; les
images sont fabriquées par le test).
"""
import json
import re
import logging
from datetime import date, datetime, timezone as tz
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes import ia, ia_dates
from apps.actes.models import Acte, CanalDemande, Demande, StatutDemande, Visite
from apps.assistant import essais
from apps.assistant import services as assistant
from apps.assistant.images import reducteur_impose
from apps.assistant.models import DemandeIA, Proposition, StatutDemande as StatutIA
from apps.assistant.models import StatutProposition
from apps.documents.models import Document
from apps.referentiels.models import (
    Contact,
    ContactLieu,
    Lieu,
    Patient,
    TypeContact,
    TypeLieu,
)
from apps.socle.models import Journal, Tache
from connecteurs.ia import ImageIA, valider_schema
from tests.interface.outils import png_fictif
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db

AUJOURD_HUI = date(2026, 11, 14)  # samedi
HX = {"HTTP_HX_REQUEST": "true"}
TEMOIN = "TEMOIN-EMAIL-confidentiel-8812"
EMAIL = ("Bonjour, je suis Mme Coordfictive, IDEC de la Résidence fictive des Tilleuls. "
         "Pourriez-vous passer pour un bilan de déglutition pour Mme TESTARD Hélène et "
         "M. EXEMPLE Paul ? Fausses routes aux liquides. Ordonnances en pièce jointe. "
         + TEMOIN)

# Adresses ajoutées par ce module (le contrôle de session de chaque URL de l'application
# est vérifié ici, dans test_ecrans.py, test_ecrans_demandes.py ou test_journee.py).
NOMS_URL_IA = {
    "assistant_email", "assistant_email_lire", "assistant_email_creer",
    "assistant_email_ignorer", "assistant_email_tout_creer", "agenda", "agenda_page",
    "agenda_tableau", "agenda_image", "agenda_creer", "agenda_fermer", "assistant_relancer",
    "assistant_abandonner",
}


@pytest.fixture(autouse=True)
def _reseau_interdit(monkeypatch):
    """Garde-fou : aucune connexion sortante pendant ces tests."""
    import socket

    def refuser(adresse, *args, **kwargs):
        raise AssertionError(f"Connexion réseau interdite pendant les tests : {adresse!r}")

    monkeypatch.setattr(socket, "create_connection", refuser)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    instant = datetime(2026, 11, 14, 9, 0, tzinfo=tz.utc)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: instant)
    return instant


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture
def allume(db):
    return essais.allumer()


def _lieu(nom, type_=TypeLieu.EHPAD, simple=""):
    return Lieu.objects.create(nom_affichage=nom, nom_simple=simple, type=type_,
                               code_postal="00000")


@pytest.fixture
def tilleuls(db):
    return _lieu("Résidence fictive des Tilleuls")


@pytest.fixture
def clinique(db):
    return _lieu("Clinique fictive des Tilleuls", TypeLieu.CLINIQUE)


@pytest.fixture
def glycines(db):
    return _lieu("Maison fictive Les Glycines")


@pytest.fixture
def idec(tilleuls):
    contact = Contact.objects.create(type=TypeContact.IDEC, nom="Coordfictive", prenom="Alix")
    ContactLieu.objects.create(contact=contact, lieu=tilleuls)
    return contact


def _patient(nom, prenom, lieu, naissance=None):
    return Patient.objects.create(nom=nom, prenom=prenom, lieu_de_vie=lieu,
                                  date_naissance=naissance)


def _reponse_email(patients, etablissement="Résidence fictive des Tilleuls", **autres):
    reponse = {"demandeur": "Mme Coordfictive", "fonction": "IDEC",
               "etablissement": etablissement,
               "patients": [{"nom": n, "prenom": p, "naissance": None} for n, p in patients],
               "motif": "bilan de déglutition", "date_email": None,
               "ordonnance_jointe": "oui"}
    reponse.update(autres)
    return reponse


def _email_de(reponse) -> str:
    """Un e-mail fictif qui contient bien tout ce que la réponse simulée a « lu »."""
    morceaux = [reponse.get("demandeur"), reponse.get("fonction"),
                reponse.get("etablissement"), reponse.get("motif"), reponse.get("date_email")]
    morceaux += [f"{p['nom']} {p['prenom'] or ''}" for p in reponse.get("patients", [])]
    return "Bonjour. " + ". ".join(m for m in morceaux if m) + "."


def _projets(reponse, texte=None):
    return ia.projets_email(reponse, AUJOURD_HUI, texte if texte is not None
                            else _email_de(reponse))


def _lire_email(utilisateur, reponse, texte=None):  # noqa: F811
    texte = texte if texte is not None else f"{EMAIL}\n{_email_de(reponse)}"
    demande = ia.demander_email(texte, utilisateur)
    assert demande is not None
    with essais.reponses_simulees({ia.CODE_EMAIL: reponse}) as client:
        assistant.traiter(demande)
    demande.refresh_from_db()
    return demande, client


def _ouvertes(code=ia.CODE_EMAIL):
    return list(Proposition.objects.filter(demande__competence=code,
                                           statut=StatutProposition.PROPOSEE).order_by("id"))


# =============================================================================================
# Dates écrites → dates (fonctions pures)
# =============================================================================================


@pytest.mark.parametrize("ecrit, attendu, sure", [
    ("mardi 17", date(2026, 11, 17), True),
    ("Mardi 17 novembre", date(2026, 11, 17), True),
    ("17/11", date(2026, 11, 17), True),
    ("17-11-26", date(2026, 11, 17), True),
    ("17 novembre", date(2026, 11, 17), True),
    ("17 nov.", date(2026, 11, 17), True),
    ("demain", date(2026, 11, 15), True),
    ("après-demain", date(2026, 11, 16), True),
    ("mardi", date(2026, 11, 17), True),
    ("samedi", date(2026, 11, 14), True),          # aujourd'hui compris
    ("jeudi 17", date(2026, 12, 17), True),        # le prochain 17 qui tombe un jeudi
    ("05/01", date(2027, 1, 5), True),             # année sous-entendue : la suivante
    ("12/11", date(2026, 11, 12), True),           # photo prise deux jours après
    ("17/11/2025", date(2025, 11, 17), False),     # date passée de l'an dernier
    ("lundi 17/11", date(2026, 11, 17), False),    # le 17/11 n'est pas un lundi
    ("20", date(2026, 11, 20), False),             # mois non écrit
    ("???", None, False),
    ("14h30", None, False),
    ("", None, False),
    (None, None, False),
])
def test_dates_de_l_agenda(ecrit, attendu, sure):
    lue = ia_dates.lire_date(ecrit, AUJOURD_HUI, ia_dates.AVENIR)
    assert lue.date == attendu
    assert lue.sure is sure
    if not sure:
        assert lue.explication


@pytest.mark.parametrize("ecrit, attendu", [
    ("jeu. 12 nov. 2026 à 09:14", date(2026, 11, 12)),
    ("12/11/2026 09:14", date(2026, 11, 12)),
    ("hier", date(2026, 11, 13)),
    ("10 novembre", date(2026, 11, 10)),
    ("17/11", date(2025, 11, 17)),                 # un e-mail n'est jamais daté du futur
])
def test_dates_d_un_email(ecrit, attendu):
    assert ia_dates.lire_date(ecrit, AUJOURD_HUI, ia_dates.PASSE).date == attendu


# =============================================================================================
# Rapprochement avec la base
# =============================================================================================


def test_lieu_trouve_sans_accents_ni_casse(tilleuls, clinique, glycines):
    lieux = ia.lieux_actifs()
    assert ia.rapprocher_lieu("RESIDENCE FICTIVE DES TILLEULS", lieux)[0] == tilleuls
    assert ia.rapprocher_lieu("ehpad Glycines", lieux)[0] == glycines


def test_lieu_deux_candidats(tilleuls, clinique, glycines):
    sur, candidats = ia.rapprocher_lieu("Les Tilleuls", ia.lieux_actifs())
    assert sur is None
    assert set(candidats) == {tilleuls, clinique}


def test_lieu_inconnu_et_domicile(tilleuls):
    assert ia.rapprocher_lieu("Résidence du Lac imaginaire", ia.lieux_actifs()) == (None, [])
    assert ia.rapprocher_lieu("domicile", ia.lieux_actifs()) == (None, [])
    assert ia.est_domicile("Au domicile du patient")


def test_un_lieu_archive_n_est_jamais_propose(tilleuls):
    tilleuls.archiver()
    assert ia.rapprocher_lieu("Résidence fictive des Tilleuls", ia.lieux_actifs()) == (None, [])


@pytest.mark.parametrize("texte, nom, prenom", [
    ("Mme Claire FICTIVE", "FICTIVE", "Claire"),
    ("Mme Fictive", "Fictive", ""),
    ("Docteur Jean Exemplaire", "Exemplaire", "Jean"),
    ("", "", ""),
])
def test_decouper_le_nom_du_demandeur(texte, nom, prenom):
    assert ia.decouper_nom(texte) == (nom, prenom)


@pytest.mark.parametrize("fonction, attendu", [
    ("IDEC", TypeContact.IDEC), ("infirmière coordinatrice", TypeContact.IDEC),
    ("infirmière", TypeContact.INFIRMIERE), ("secrétaire", TypeContact.SECRETARIAT),
    ("sa fille", TypeContact.AIDANT), ("mandataire judiciaire", TypeContact.TUTEUR_CURATEUR),
    ("", TypeContact.AUTRE),
])
def test_fonction_du_demandeur(fonction, attendu):
    assert ia.type_demandeur(fonction) == attendu


# =============================================================================================
# E-mail → demandes
# =============================================================================================


def test_rien_en_file_si_l_assistant_est_eteint(utilisateur):  # noqa: F811
    assert ia.demander_email(EMAIL, utilisateur) is None
    assert not DemandeIA.objects.exists()


def test_mise_en_file_idempotente_et_texte_garde_en_base_locale(utilisateur, allume):  # noqa: F811
    premiere = ia.demander_email(EMAIL, utilisateur)
    assert premiere.entree["texte"] == EMAIL.strip()
    assert premiere.entree["recu_le"] == "2026-11-14"
    assert ia.demander_email(EMAIL, utilisateur) == premiere
    with pytest.raises(ValueError):
        ia.demander_email("   ", utilisateur)
    with pytest.raises(ValueError):
        ia.demander_email("x" * (ia.LONGUEUR_EMAIL_MAX + 1), utilisateur)


def test_preparer_consigne_courte_schema_et_texte(utilisateur, allume):  # noqa: F811
    demande = ia.demander_email(EMAIL, utilisateur)
    requete = ia.preparer_email(demande)
    assert len(requete.systeme) < 600
    assert "null" in requete.systeme and "N'invente rien" in requete.systeme
    assert requete.schema == ia.SCHEMA_EMAIL
    assert EMAIL.strip() in requete.utilisateur
    assert not requete.images
    assert requete.max_jetons == ia.JETONS_EMAIL
    # Une réponse conforme passe le schéma ; une réponse hors liste non.
    assert not valider_schema(_reponse_email([("TESTARD", "Hélène")]), ia.SCHEMA_EMAIL)
    assert valider_schema(_reponse_email([], ordonnance_jointe="peut-être"), ia.SCHEMA_EMAIL)


def test_deux_patients_deux_cartes_trouve_dans_le_lieu_ailleurs_inconnu(
        tilleuls, glycines, idec):
    testard = _patient("Testard", "Hélène", tilleuls)
    exemple = _patient("Exemple", "Paul", glycines)
    projets = _projets(_reponse_email(
        [("TESTARD", "Hélène"), ("EXEMPLE", "Paul"), ("INCONNUFICTIF", "Zoé")]))
    assert len(projets) == 3
    v1, v2, v3 = (p.valeur for p in projets)
    assert v1["patient_choix"] == f"id:{testard.pk}" and v1["patient_trouve"] == "lieu"
    assert v1["lieu_id"] == tilleuls.pk and not v1["lieu_a_choisir"]
    assert v1["demandeur_choix"] == f"id:{idec.pk}"
    assert v2["patient_choix"] == f"id:{exemple.pk}" and v2["patient_trouve"] == "ailleurs"
    assert v2["lieu_id"] == tilleuls.pk  # le lieu qui demande
    assert v3["patient_choix"] == "a_identifier" and v3["patient_trouve"] == "inconnu"
    assert v3["patient_lu"] == "INCONNUFICTIF Zoé"
    for v in (v1, v2, v3):
        assert v["motif"] == "bilan de déglutition"
        assert v["date"] == "2026-11-14"
        assert v["date_explication"] == "date du jour (l'e-mail n'en donne pas)"
        assert v["ordonnance_jointe"] == "oui"


def test_nom_et_prenom_inverses_ou_ensemble(tilleuls):
    testard = _patient("Testard", "Hélène", tilleuls)
    for patients in ([("Hélène", "TESTARD")], [("TESTARD Hélène", None)]):
        (projet,) = _projets(_reponse_email(patients))
        assert projet.valeur["patient_choix"] == f"id:{testard.pk}"


def test_date_de_naissance_ecrite_departage(tilleuls):
    _patient("Testard", "Hélène", tilleuls, date(1931, 3, 2))
    deuxieme = _patient("Testard", "Hélène", tilleuls, date(1940, 6, 9))
    donnees = _reponse_email([("TESTARD", "Hélène")])
    (projet,) = _projets(donnees)
    assert projet.valeur["patient_trouve"] == "plusieurs"
    assert projet.valeur["patient_choix"] == "a_identifier"
    donnees["patients"][0]["naissance"] = "09/06/1940"
    (projet,) = _projets(donnees)
    assert projet.valeur["patient_choix"] == f"id:{deuxieme.pk}"
    assert projet.valeur["patient_naissance"] == "1940-06-09"


def test_lieu_ambigu_tranche_par_le_patient_sinon_a_choisir(tilleuls, clinique):
    testard = _patient("Testard", "Hélène", clinique)
    (trouve, inconnu) = _projets(
        _reponse_email([("TESTARD", "Hélène"), ("INCONNUFICTIF", "Zoé")],
                       etablissement="Les Tilleuls"))
    assert trouve.valeur["lieu_id"] == clinique.pk and not trouve.valeur["lieu_a_choisir"]
    assert trouve.valeur["patient_choix"] == f"id:{testard.pk}"
    assert inconnu.valeur["lieu_id"] is None and inconnu.valeur["lieu_a_choisir"]
    assert set(inconnu.valeur["lieux_candidats"]) == {tilleuls.pk, clinique.pk}


def test_domicile_lieu_de_vie_du_patient(tilleuls):
    maison = _lieu("Domicile fictif Exemple", TypeLieu.DOMICILE)
    exemple = _patient("Exemple", "Paul", maison)
    (projet,) = _projets(_reponse_email([("EXEMPLE", "Paul")],
                                                etablissement="domicile",
                                                demandeur="Mme Exemple", fonction="sa fille"),
                                 )
    v = projet.valeur
    assert v["domicile"] and v["lieu_id"] == maison.pk
    assert v["patient_choix"] == f"id:{exemple.pk}"
    assert v["demandeur_choix"] == "aucun" and v["demandeur_type"] == TypeContact.AIDANT


def test_date_de_l_email_lue(tilleuls):
    (projet,) = _projets(_reponse_email([("TESTARD", "Hélène")],
                                                date_email="jeu. 12 nov. 2026 à 09:14"),
                                 )
    assert projet.valeur["date"] == "2026-11-12"
    assert projet.valeur["date_explication"] == "date de l'e-mail"


# --- Garde-fous : le modèle remplit et déduit quand le texte ne dit rien ----------------------

SANS_DEMANDE = ("Bonjour, merci pour votre passage de mardi à la Résidence fictive des "
                "Tilleuls. Bonne journée.")


def test_email_sans_demande_patients_inventes_aucune_carte(utilisateur, allume, tilleuls):  # noqa: F811
    _patient("Testard", "Hélène", tilleuls)
    demande, _ = _lire_email(utilisateur, _reponse_email(
        [("TESTARD", "Hélène"), ("EXEMPLE", "Paul")]), texte=SANS_DEMANDE)
    assert demande.statut == StatutIA.TERMINEE
    assert not _ouvertes()


def test_un_patient_invente_parmi_deux_une_seule_carte(utilisateur, allume, tilleuls):  # noqa: F811
    texte = ("Bonjour, je suis Mme Coordfictive, IDEC de la Résidence fictive des Tilleuls. "
             "Pourriez-vous voir Mme TESTARD Hélène pour un bilan de déglutition ?")
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène"), ("EXEMPLE", "Paul")]),
                texte=texte)
    (proposition,) = _ouvertes()
    assert proposition.valeur["patient_nom"] == "TESTARD"
    assert proposition.valeur["passage"] == ("Pourriez-vous voir Mme TESTARD Hélène pour un "
                                             "bilan de déglutition ?")


def test_etablissement_demandeur_et_motif_non_ecrits_laisses_vides(tilleuls, idec):
    texte = "Bonjour, merci de voir M. EXEMPLE Paul. Cordialement."
    (projet,) = _projets(_reponse_email([("EXEMPLE", "Paul")],
                                        motif="dysphagie sévère avec pneumopathie"), texte)
    v = projet.valeur
    assert v["lieu_lu"] == "" and v["lieu_id"] is None and not v["lieux_candidats"]
    assert v["demandeur_lu"] == "" and v["demandeur_fonction"] == ""
    assert v["demandeur_choix"] == "aucun"
    assert v["motif"] == ""
    assert v["passage"] == "Bonjour, merci de voir M. EXEMPLE Paul."
    # Motif fait de mots de l'e-mail : gardé.
    texte = "Bonjour, bilan de déglutition pour M. EXEMPLE Paul."
    (projet,) = _projets(_reponse_email([("EXEMPLE", "Paul")], motif="bilan déglutition"),
                         texte)
    assert projet.valeur["motif"] == "bilan déglutition"


def test_le_passage_s_affiche_sur_la_carte(connecte, utilisateur, allume, tilleuls):  # noqa: F811
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")]), texte=EMAIL)
    html = connecte.get(reverse("actes:assistant_email")).content.decode()
    assert "Dans l&#x27;e-mail : « " in html or "Dans l'e-mail : « " in html
    assert "TESTARD Hélène et M. EXEMPLE Paul ?" in html


def test_aucun_patient_rien_n_est_propose_et_un_message_le_dit(connecte, utilisateur,  # noqa: F811
                                                               allume, tilleuls):
    demande, _ = _lire_email(utilisateur, _reponse_email([]))
    assert demande.statut == StatutIA.TERMINEE
    assert not Proposition.objects.filter(demande=demande).exists()
    html = connecte.get(reverse("actes:assistant_email")).content.decode()
    assert "aucune demande de bilan" in html


def test_rien_n_est_cree_avant_le_geste(utilisateur, allume, tilleuls, idec):  # noqa: F811
    _patient("Testard", "Hélène", tilleuls)
    avant = (Demande.objects.count(), Patient.objects.count(), Contact.objects.count())
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène"), ("EXEMPLE", "Paul")]))
    assert len(_ouvertes()) == 2
    assert (Demande.objects.count(), Patient.objects.count(), Contact.objects.count()) == avant


def test_creer_la_demande_par_le_service_existant(connecte, utilisateur, allume,  # noqa: F811
                                                  tilleuls, idec, grille):
    testard = _patient("Testard", "Hélène", tilleuls)
    # E-mail ancien : la tâche « demande en attente » s'ouvre comme pour une saisie à la main.
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")], date_email="02/10/2026"))
    (proposition,) = _ouvertes()
    reponse = connecte.post(reverse("actes:assistant_email_creer", args=[proposition.pk]), **HX)
    assert reponse.status_code == 204
    demande = Demande.objects.get()
    assert reponse["HX-Redirect"] == reverse("actes:demande", args=[demande.pk])
    assert demande.patient == testard and demande.lieu == tilleuls
    assert demande.demandeur == idec and demande.canal == CanalDemande.EMAIL
    assert demande.statut == StatutDemande.A_PLANIFIER
    assert demande.date == date(2026, 10, 2) and demande.motif == "bilan de déglutition"
    assert "assistant" in demande.note
    assert Tache.objects.filter(cle=dem.cle_tache(demande), statut=Tache.Statut.A_FAIRE).exists()
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.ACCEPTEE
    assert Journal.objects.filter(action="demande_creee", objet_id=demande.pk).exists()
    # Écran habituel : la demande, avec le message qui rappelle l'ordonnance jointe.
    html = connecte.get(reponse["HX-Redirect"]).content.decode()
    assert "ordonnance jointe" in html


def test_patient_inconnu_demande_a_identifier(utilisateur, allume, tilleuls):  # noqa: F811
    _lire_email(utilisateur, _reponse_email([("INCONNUFICTIF", "Zoé")], demandeur="Mme Autre",
                                            fonction="secrétaire"))
    (proposition,) = _ouvertes()
    assistant.accepter(proposition, utilisateur)
    demande = Demande.objects.get()
    assert demande.patient is None and demande.nom_patient_libre == "INCONNUFICTIF Zoé"
    assert demande.lieu == tilleuls and demande.demandeur is None
    assert "Demandeur indiqué : Mme Autre (secrétaire)" in demande.note
    assert not Patient.objects.exists()


def test_patient_et_demandeur_inconnus_fiches_a_relire(connecte, utilisateur, allume,  # noqa: F811
                                                       tilleuls):
    """Décision D79 : jamais créés d'office ; une fiche à relire chacun, sur la demande."""
    from apps.referentiels import fiches_proposees

    _lire_email(utilisateur, _reponse_email([("INCONNUFICTIF", "Zoé")],
                                            demandeur="Mme Autrefictive", fonction="IDEC"))
    (proposition,) = _ouvertes()
    assistant.accepter(proposition, utilisateur)
    demande = Demande.objects.get()
    assert demande.patient is None and demande.demandeur is None
    assert not Patient.objects.exists() and not Contact.objects.exists()
    fiches = {p.champ: p for p in _ouvertes(fiches_proposees.CODE)}
    assert set(fiches) == {"fiche:patient:patient", "fiche:contact:demandeur"}
    patient, demandeur = fiches["fiche:patient:patient"], fiches["fiche:contact:demandeur"]
    assert (patient.objet_type, patient.objet_id) == ("actes.demande", demande.pk)
    assert patient.valeur["valeurs"]["nom"] == "INCONNUFICTIF"
    assert patient.valeur["cibles"] == {"lieu": tilleuls.pk, "demande": demande.pk}
    assert demandeur.valeur["valeurs"] == {"type": "idec", "nom": "Autrefictive", "prenom": ""}
    # Écran des demandes : les fiches à relire, avec « Relire la fiche ».
    html = connecte.get(reverse("actes:demandes")).content.decode()
    assert "fiches à relire" in html and html.count("Relire la fiche") == 2
    # Le patient relu devient le patient de la demande.
    connecte.post(reverse("referentiels:fiche_a_relire_creer", args=[patient.pk]), {
        "fiche-nom": "Inconnufictif", "fiche-prenom": "Zoé", "fiche-lieu_de_vie": tilleuls.pk})
    demande.refresh_from_db()
    assert demande.patient.nom == "Inconnufictif" and demande.patient.lieu_de_vie == tilleuls
    # La personne qui a écrit : rattachée à l'établissement et demandeur de la demande.
    connecte.post(reverse("referentiels:fiche_a_relire_creer", args=[demandeur.pk]), {
        "fiche-type": "idec", "fiche-nom": "Autrefictive", "fiche-prenom": "Claire"})
    demande.refresh_from_db()
    assert (demande.demandeur.nom, demande.demandeur.prenom) == ("Autrefictive", "Claire")
    assert ContactLieu.objects.filter(contact=demande.demandeur, lieu=tilleuls).exists()
    assert not _ouvertes(fiches_proposees.CODE)


def test_patient_ou_demandeur_crees_en_corrigeant_pas_de_fiche(utilisateur, allume,  # noqa: F811
                                                               tilleuls, idec):
    from apps.referentiels import fiches_proposees

    testard = _patient("Testard", "Hélène", tilleuls)
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")]))
    (proposition,) = _ouvertes()
    assistant.accepter(proposition, utilisateur)
    assert Demande.objects.get().patient == testard
    assert not _ouvertes(fiches_proposees.CODE)  # patient et IDEC trouvés : rien à relire


def test_lieu_a_choisir_refuse_sans_correction(utilisateur, allume, tilleuls, clinique):  # noqa: F811
    _lire_email(utilisateur, _reponse_email([("INCONNUFICTIF", "Zoé")],
                                            etablissement="Les Tilleuls"))
    (proposition,) = _ouvertes()
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError, match="Plusieurs lieux"):
        assistant.accepter(proposition, utilisateur)
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.PROPOSEE
    assert not Demande.objects.exists()


def test_corriger_puis_creer(connecte, utilisateur, allume, tilleuls, clinique, grille):  # noqa: F811
    _lire_email(utilisateur, _reponse_email([("INCONNUFICTIF", "Zoé")],
                                            etablissement="Les Tilleuls"))
    (proposition,) = _ouvertes()
    html = connecte.get(reverse("actes:assistant_email")).content.decode()
    assert "Plusieurs lieux possibles" in html and "Corriger" in html
    url = reverse("actes:assistant_email_creer", args=[proposition.pk])
    champs = {"corriger": "1", "lieu": str(clinique.pk), "patient": "nouveau",
              "patient_nom": "Inconnufictif", "patient_prenom": "Zoé",
              "patient_naissance": "1938-04-05", "demandeur": "nouveau",
              "demandeur_nom": "Coordfictive", "demandeur_prenom": "Alix",
              "demandeur_type": TypeContact.IDEC, "motif": "bilan", "date": "2026-11-13"}
    # Correction incomplète : refusée, rien n'est créé, les champs restent remplis.
    reponse = connecte.post(url, {**champs, "patient_prenom": ""}, **HX)
    assert reponse.status_code == 422
    assert "Nom et prénom du patient" in reponse.content.decode()
    assert 'value="Inconnufictif"' in reponse.content.decode()
    assert not Demande.objects.exists() and not Patient.objects.exists()
    reponse = connecte.post(url, champs, **HX)
    assert reponse.status_code == 204, re.findall(r"<ul class=\"erreurs\">.*?</ul>", reponse.content.decode(), re.S)
    demande = Demande.objects.get()
    assert demande.lieu == clinique and demande.date == date(2026, 11, 13)
    assert demande.patient.nom == "Inconnufictif" and demande.patient.lieu_de_vie == clinique
    assert demande.patient.date_naissance == date(1938, 4, 5)
    assert demande.demandeur.type == TypeContact.IDEC
    assert ContactLieu.objects.filter(contact=demande.demandeur, lieu=clinique).exists()
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.CORRIGEE


def test_ignorer(connecte, utilisateur, allume, tilleuls):  # noqa: F811
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")]))
    (proposition,) = _ouvertes()
    reponse = connecte.post(reverse("actes:assistant_email_ignorer", args=[proposition.pk]), **HX)
    assert reponse.status_code == 200
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.IGNOREE
    assert not Demande.objects.exists()


def test_tout_creer(connecte, utilisateur, allume, tilleuls, idec, grille):  # noqa: F811
    _patient("Testard", "Hélène", tilleuls)
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène"), ("EXEMPLE", "Paul")]))
    html = connecte.get(reverse("actes:demandes")).content.decode()
    assert "Tout créer (2 demandes)" in html
    reponse = connecte.post(reverse("actes:assistant_email_tout_creer"), **HX)
    assert reponse.status_code == 204 and reponse["HX-Redirect"] == reverse("actes:demandes")
    assert Demande.objects.count() == 2
    assert set(Demande.objects.values_list("canal", flat=True)) == {CanalDemande.EMAIL}
    assert not _ouvertes()


def test_doublon_signale_sans_bloquer(connecte, utilisateur, allume, tilleuls):  # noqa: F811
    testard = _patient("Testard", "Hélène", tilleuls)
    dem.creer_demande(date=date(2026, 11, 2), canal=CanalDemande.TELEPHONE, patient=testard)
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")]))
    html = connecte.get(reverse("actes:assistant_email")).content.decode()
    assert "Une demande est déjà ouverte pour ce patient depuis le 02/11/2026" in html
    (proposition,) = _ouvertes()
    assistant.accepter(proposition, utilisateur)
    assert Demande.objects.filter(patient=testard).count() == 2


def test_le_meme_email_colle_deux_fois_ne_double_pas_les_cartes(utilisateur, allume,  # noqa: F811
                                                                tilleuls):
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")]))
    _lire_email(utilisateur, _reponse_email([("TESTARD", "Hélène")]))
    assert len(_ouvertes()) == 1


def test_journal_et_journaux_techniques_sans_contenu(connecte, utilisateur, allume, tilleuls,  # noqa: F811
                                                    caplog, grille):
    caplog.set_level(logging.DEBUG)
    nom_lu = "TEMOINNOMFICTIF"
    _lire_email(utilisateur, _reponse_email([(nom_lu, "Zoé")], demandeur="Mme Temoindemandeur"))
    (proposition,) = _ouvertes()
    connecte.post(reverse("actes:assistant_email_creer", args=[proposition.pk]), **HX)
    assert Demande.objects.count() == 1
    for entree in Journal.objects.all():
        texte = json.dumps([entree.action, entree.objet_type, entree.detail], ensure_ascii=False)
        for interdit in (TEMOIN, nom_lu, "Temoindemandeur", "Fausses routes"):
            assert interdit not in texte, entree.action
    for enregistrement in caplog.records:
        message = enregistrement.getMessage()
        for interdit in (TEMOIN, nom_lu, "Temoindemandeur", "Fausses routes"):
            assert interdit not in message


def test_exemple_du_mode_simule_tire_du_lieu_cite(utilisateur, allume, tilleuls, idec):  # noqa: F811
    for n in range(3):
        _patient(f"Fictifexemple{n}", "Anne", tilleuls)
    _patient("Testard", "Hélène", tilleuls)
    _patient("Exemple", "Paul", tilleuls)
    demande = ia.demander_email(EMAIL, utilisateur)
    exemple = ia.exemple_email(demande)
    assert not valider_schema(exemple, ia.SCHEMA_EMAIL)
    assert exemple["etablissement"] == tilleuls.nom_affichage
    # Seulement les patients que l'e-mail nomme (jamais un autre patient du lieu).
    assert {p["nom"] for p in exemple["patients"]} == {"TESTARD", "EXEMPLE"}
    assert exemple["demandeur"] == "Mme Coordfictive" and exemple["ordonnance_jointe"] == "oui"
    # Sans lieu reconnu ni patient nommé : aucune demande.
    vide = ia.demander_email("Bonjour, merci pour votre passage.", utilisateur)
    assert ia.exemple_email(vide)["patients"] == []
    # Mode simulé de bout en bout (exemple du registre) : deux cartes.
    assistant.traiter(demande)
    assert len(_ouvertes()) == 2


# =============================================================================================
# Photo de l'agenda → visites
# =============================================================================================


def _importer(client, contenu=None, nom="agenda.png"):  # noqa: F811
    contenu = contenu if contenu is not None else png_fictif(1200, 900)
    return client.post(reverse("actes:agenda"),
                       {"photo": SimpleUploadedFile(nom, contenu, content_type="image/png")})


def _lignes(*lignes):
    return {"lignes": [{"date": d, "lieu": l, "heure": h, "texte": t, "barree": b}
                       for d, l, h, t, b in lignes]}


def _lire_agenda(connecte, reponse):  # noqa: F811
    with reducteur_impose(lambda contenu, mime, cote: ImageIA(b"\x89PNG\r\n\x1a\nreduit",
                                                              "image/png")):
        assert _importer(connecte).status_code == 302
        with essais.reponses_simulees({ia.CODE_AGENDA: reponse}) as client:
            assert assistant.traiter_file() == 1
    document = Document.objects.get()
    return document, client


def test_import_refuse_si_l_assistant_est_eteint(connecte):  # noqa: F811
    reponse = _importer(connecte)
    assert reponse.status_code == 302
    assert not Document.objects.exists() and not DemandeIA.objects.exists()


def test_import_refuse_un_fichier_qui_n_est_pas_une_image(connecte, allume):  # noqa: F811
    reponse = _importer(connecte, b"%PDF-1.4 fictif", "agenda.pdf")
    assert reponse.status_code == 302
    assert not Document.objects.exists()


def test_image_reduite_et_jamais_dans_la_demande(connecte, allume, tilleuls):  # noqa: F811
    recues = []

    def faux_reducteur(contenu, mime, cote):
        recues.append((len(contenu), mime, cote))
        return ImageIA(b"\x89PNG\r\n\x1a\nreduit", "image/png")

    image = png_fictif(1200, 900)
    with reducteur_impose(faux_reducteur):
        assert _importer(connecte, image).status_code == 302
        with essais.reponses_simulees({ia.CODE_AGENDA: _lignes()}) as client:
            assistant.traiter_file()
    assert recues == [(len(image), "image/png", 800)]
    (requete,) = client.requetes
    assert requete.images[0].contenu == b"\x89PNG\r\n\x1a\nreduit"
    assert requete.systeme == ia.SYSTEME_AGENDA and len(requete.systeme) < 500
    assert requete.max_jetons == ia.JETONS_AGENDA and requete.schema == ia.SCHEMA_AGENDA
    demande = DemandeIA.objects.get()
    assert demande.entree == {"date_photo": "2026-11-14"}
    document = Document.objects.get()
    assert document.chemin_relatif.startswith("_cabinet/autre/agenda-2026-11-14")
    assert document.patient is None and document.lieu is None
    assert demande.objet() == document
    # L'image se consulte pour vérifier, sans cache.
    reponse = connecte.get(reverse("actes:agenda_image", args=[document.pk]))
    assert reponse.status_code == 200 and reponse.content == image
    assert reponse["Cache-Control"] == "private, no-store"


def test_l_image_d_un_autre_document_ne_se_lit_pas_par_l_agenda(connecte, allume):  # noqa: F811
    from apps.documents import stockage

    autre = stockage.ranger(png_fictif(), type="ordonnance", nom="ordonnance.png")
    assert connecte.get(reverse("actes:agenda_image", args=[autre.pk])).status_code == 404
    assert connecte.get(reverse("actes:agenda_page", args=[autre.pk])).status_code == 404


def test_lignes_dates_lieux_existant_et_barree(connecte, allume, tilleuls, clinique,  # noqa: F811
                                              glycines):
    Visite.objects.create(date=date(2026, 11, 18), lieu=glycines)
    document, _ = _lire_agenda(connecte, _lignes(
        ("mardi 17", "Résidence fictive des Tilleuls", "9h30", "Tilleuls 3 bilans", False),
        ("18/11", "Glycines", None, "Glycines", False),
        ("19 novembre", "Les Tilleuls", None, "Tilleuls ?", False),
        ("illisible", "Lac imaginaire", None, "??", False),
        ("20/11", "Glycines", None, "Glycines annulé", True),
    ))
    propositions = list(Proposition.objects.filter(demande__competence=ia.CODE_AGENDA)
                        .order_by("id"))
    assert len(propositions) == 4  # la ligne barrée est écartée
    sure, existante, ambigue, inconnue = (p.valeur for p in propositions)
    assert sure["date"] == "2026-11-17" and sure["date_sure"]
    assert sure["lieu_id"] == tilleuls.pk and sure["lieu_sur"] and sure["heure"] == "9h30"
    assert existante["lieu_id"] == glycines.pk
    assert ambigue["lieu_id"] is None and set(ambigue["lieux_candidats"]) == {tilleuls.pk,
                                                                               clinique.pk}
    assert inconnue["date"] is None and inconnue["lieu_id"] is None
    html = connecte.get(reverse("actes:agenda_page", args=[document.pk])).content.decode()
    assert "déjà dans le logiciel" in html
    assert "plusieurs lieux possibles" in html and "lieu inconnu" in html
    # « mardi 17 » : jour et mois pas tous deux écrits → pas cochée d'office.
    assert not sure["cocher"]
    assert f'name="creer" value="{propositions[0].pk}" aria-label' in html
    assert f'name="creer" value="{propositions[2].pk}" aria-label' in html  # décochée
    assert "9h30" in html


@pytest.mark.parametrize("date_ecrite, lieu_ecrit, cochee", [
    ("mardi 17/11", "Résidence fictive des Tilleuls", True),   # exact, complète, à venir
    ("17 novembre", "RESIDENCE FICTIVE DES TILLEULS", True),   # même nom normalisé
    ("17/11", "Tilleuls bleus", False),                        # nom simple différent
    ("17/11", "Res. fictive Tilleuls", False),                 # rapprochement non exact
    ("mardi 17", "Résidence fictive des Tilleuls", False),     # mois non écrit
    ("demain", "Résidence fictive des Tilleuls", False),       # date relative
    ("12/11", "Résidence fictive des Tilleuls", False),        # date passée
])
def test_cochee_d_office_seulement_si_lieu_exact_et_date_complete_a_venir(
        tilleuls, date_ecrite, lieu_ecrit, cochee):
    tilleuls.nom_simple = "Tilleuls fictifs"
    tilleuls.save()
    (projet,) = ia.projets_agenda(_lignes((date_ecrite, lieu_ecrit, None, "x", False)),
                                  AUJOURD_HUI)
    assert projet.valeur["cocher"] is cochee


def test_nom_simple_identique_suffit(tilleuls):
    tilleuls.nom_simple = "Tilleuls fictifs"
    tilleuls.save()
    (projet,) = ia.projets_agenda(_lignes(("17/11", "tilleuls fictifs", None, "x", False)),
                                  AUJOURD_HUI)
    assert projet.valeur["lieu_exact"] and projet.valeur["cocher"]


def test_lignes_en_double_et_plafond(tilleuls):
    doubles = _lignes(("17/11", "Résidence fictive des Tilleuls", "9h", "a", False),
                      ("17 novembre", "residence fictive des tilleuls", "14h", "b", False),
                      ("18/11", "Résidence fictive des Tilleuls", None, "c", False))
    assert len(ia.projets_agenda(doubles, AUJOURD_HUI)) == 2
    beaucoup = _lignes(*[(f"{1 + n % 28}/12", f"Lieu imaginaire {n}", None, "x", False)
                         for n in range(45)])
    assert len(beaucoup["lignes"]) == 45
    assert valider_schema(beaucoup, ia.SCHEMA_AGENDA)  # le schéma refuse plus de 25 lignes
    assert len(ia.projets_agenda(beaucoup, AUJOURD_HUI)) == ia.LIGNES_AGENDA_MAX == 25
    assert "rends une liste vide" in ia.SYSTEME_AGENDA
    assert "recopie seulement ce qui est écrit" in ia.SYSTEME_AGENDA.lower()


def test_un_nom_de_patient_ecrit_a_la_place_du_lieu(connecte, allume, tilleuls):  # noqa: F811
    maison = _lieu("Domicile fictif Exemple", TypeLieu.DOMICILE)
    _patient("Exemplaire", "Paul", maison)
    _lire_agenda(connecte, _lignes(("demain", "M. EXEMPLAIRE", None, "Exemplaire", False)))
    (proposition,) = _ouvertes(ia.CODE_AGENDA)
    assert proposition.valeur["lieu_id"] == maison.pk
    assert proposition.valeur["lieu_explication"] == "lieu de vie du patient écrit"


def test_creer_les_seules_lignes_cochees_idempotent_sans_acte_ni_patient(  # noqa: F811
        connecte, allume, tilleuls, glycines, clinique):
    document, _ = _lire_agenda(connecte, _lignes(
        ("mardi 17", "Résidence fictive des Tilleuls", None, "Tilleuls", False),
        ("18/11", "Glycines", None, "Glycines", False),
        ("19/11", "Les Tilleuls", None, "Tilleuls ?", False),
    ))
    p1, p2, p3 = _ouvertes(ia.CODE_AGENDA)
    avant = (Acte.objects.count(), Patient.objects.count(), Demande.objects.count())
    url = reverse("actes:agenda_creer", args=[document.pk])
    reponse = connecte.post(url, {
        "creer": [str(p1.pk), str(p3.pk)],
        f"date-{p1.pk}": "2026-11-17", f"lieu-{p1.pk}": str(tilleuls.pk),
        f"date-{p2.pk}": "2026-11-18", f"lieu-{p2.pk}": str(glycines.pk),
        # Ligne 3 corrigée à la main : lieu choisi parmi les candidats.
        f"date-{p3.pk}": "2026-11-19", f"lieu-{p3.pk}": str(clinique.pk),
    })
    assert reponse.status_code == 302
    assert set(Visite.objects.values_list("date", "lieu")) == {
        (date(2026, 11, 17), tilleuls.pk), (date(2026, 11, 19), clinique.pk)}
    for p, statut in ((p1, StatutProposition.ACCEPTEE), (p2, StatutProposition.PROPOSEE),
                      (p3, StatutProposition.CORRIGEE)):
        p.refresh_from_db()
        assert p.statut == statut
    assert (Acte.objects.count(), Patient.objects.count(), Demande.objects.count()) == avant
    assert Journal.objects.filter(action="visite_creee").count() == 2
    # Idempotent : la même visite créée à la main entre-temps n'est jamais doublée.
    Visite.objects.create(date=date(2026, 11, 18), lieu=glycines)
    reponse = connecte.post(url, {"creer": [str(p2.pk)], f"date-{p2.pk}": "2026-11-18",
                                  f"lieu-{p2.pk}": str(glycines.pk)})
    assert reponse.status_code == 302
    assert Visite.objects.filter(date=date(2026, 11, 18), lieu=glycines).count() == 1
    p2.refresh_from_db()
    assert p2.statut == StatutProposition.ACCEPTEE
    assert Journal.objects.filter(action="visite_creee").count() == 2


def test_ligne_cochee_sans_lieu_refusee_les_autres_creees(connecte, allume, tilleuls):  # noqa: F811
    document, _ = _lire_agenda(connecte, _lignes(
        ("mardi 17", "Résidence fictive des Tilleuls", None, "Tilleuls", False),
        ("18/11", "Lac imaginaire", None, "Lac", False),
    ))
    p1, p2 = _ouvertes(ia.CODE_AGENDA)
    reponse = connecte.post(reverse("actes:agenda_creer", args=[document.pk]), {
        "creer": [str(p1.pk), str(p2.pk)],
        f"date-{p1.pk}": "2026-11-17", f"lieu-{p1.pk}": str(tilleuls.pk),
        f"date-{p2.pk}": "2026-11-18", f"lieu-{p2.pk}": "",
    })
    assert reponse.status_code == 422
    assert "Choisissez le lieu de la visite." in reponse.content.decode()
    assert Visite.objects.count() == 1
    p2.refresh_from_db()
    assert p2.statut == StatutProposition.PROPOSEE


def test_ignorer_les_lignes_restantes(connecte, allume, tilleuls):  # noqa: F811
    document, _ = _lire_agenda(connecte, _lignes(
        ("mardi 17", "Résidence fictive des Tilleuls", None, "Tilleuls", False)))
    reponse = connecte.post(reverse("actes:agenda_fermer", args=[document.pk]))
    assert reponse.status_code == 302
    assert not _ouvertes(ia.CODE_AGENDA) and not Visite.objects.exists()


def test_dates_de_l_agenda_par_rapport_au_jour_de_la_photo(connecte, allume, tilleuls,  # noqa: F811
                                                           glycines, monkeypatch):
    """Horloge simulée : la photo est prise un lundi ; « mardi » est le lendemain."""
    instant = datetime(2026, 11, 16, 9, 0, tzinfo=tz.utc)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: instant)
    _lire_agenda(connecte, _lignes(("mardi", "Résidence fictive des Tilleuls", None, "x", False),
                                   ("demain", "Maison fictive Les Glycines", None, "y", False),
                                   ("17/11", "Maison fictive Les Glycines", None, "z", False)))
    # La troisième ligne (même date, même lieu que la deuxième) n'en fait qu'une.
    dates = [p.valeur["date"] for p in _ouvertes(ia.CODE_AGENDA)]
    assert dates == ["2026-11-17", "2026-11-17"]


def test_echec_reessayer_et_laisser_tomber(connecte, allume, tilleuls):  # noqa: F811
    from connecteurs.ia import ReponseIAInvalide

    def panne(requete):
        raise ReponseIAInvalide("Réponse illisible (essai).")

    with reducteur_impose(lambda c, m, k: ImageIA(c, m)):
        _importer(connecte)
        with essais.reponses_simulees({ia.CODE_AGENDA: panne}):
            for _ in range(5):
                assistant.traiter_file()
    demande = DemandeIA.objects.get()
    assert demande.statut == StatutIA.ECHEC
    document = Document.objects.get()
    html = connecte.get(reverse("actes:agenda_page", args=[document.pk])).content.decode()
    assert "n'a pas pu lire cette photo" in html and "Réessayer" in html
    connecte.post(reverse("actes:assistant_relancer", args=[demande.pk]))
    demande.refresh_from_db()
    assert demande.statut == StatutIA.EN_ATTENTE
    connecte.post(reverse("actes:assistant_abandonner", args=[demande.pk]))
    demande.refresh_from_db()
    assert demande.statut == StatutIA.ANNULEE


def test_exemple_agenda_trois_lignes_a_venir_sur_des_lieux_existants(utilisateur, allume,  # noqa: F811
                                                                     tilleuls, glycines,
                                                                     clinique):
    from apps.documents import stockage

    document = stockage.ranger(png_fictif(), type="autre", nom="agenda.png")
    demande = assistant.demander(ia.CODE_AGENDA, objet=document,
                                 entree={"date_photo": "2026-11-14"}, utilisateur=utilisateur)
    exemple = ia.exemple_agenda(demande)
    assert not valider_schema(exemple, ia.SCHEMA_AGENDA)
    projets = ia.projets_agenda(exemple, AUJOURD_HUI)
    assert len(projets) == 3
    for projet in projets:
        assert projet.valeur["date_sure"] and projet.valeur["lieu_sur"]
        assert projet.valeur["cocher"]
        assert date.fromisoformat(projet.valeur["date"]) > AUJOURD_HUI


# =============================================================================================
# Écrans
# =============================================================================================


def test_blocs_presents_assistant_allume_absents_eteint(connecte, utilisateur, tilleuls):  # noqa: F811
    pages = {reverse("actes:demandes"): "Coller un e-mail reçu",
             reverse("actes:visites"): "Lire une page de l'agenda papier",
             reverse("actes:journee"): "Photographier une page de l'agenda"}
    for url, texte in pages.items():
        assert texte not in connecte.get(url).content.decode(), url
    # D74 : assistant allumé mais aides « à la demande » masquées (réglage par défaut).
    essais.allumer(aides_a_la_demande=False)
    for url, texte in pages.items():
        assert texte not in connecte.get(url).content.decode(), url
    essais.allumer()
    for url, texte in pages.items():
        html = connecte.get(url).content.decode()
        assert texte in html, url
    html = connecte.get(reverse("actes:demandes")).content.decode()
    assert "Préparer les demandes avec l'assistant" in html
    assert "L'assistant prépare une demande par patient ; vous vérifiez." in html
    html = connecte.get(reverse("actes:visites")).content.decode()
    assert 'accept="image/*" capture="environment"' in html


def test_coller_un_email_par_l_ecran(connecte, allume, tilleuls):  # noqa: F811
    reponse = connecte.post(reverse("actes:assistant_email_lire"), {"texte": EMAIL})
    assert reponse.status_code == 302
    demande = DemandeIA.objects.get(competence=ia.CODE_EMAIL)
    assert demande.entree["texte"] == EMAIL.strip()
    html = connecte.get(reverse("actes:demandes")).content.decode()
    assert "en file d&#x27;attente" in html and 'hx-trigger="every 3s"' in html
    connecte.post(reverse("actes:assistant_email_lire"), {"texte": ""})
    assert DemandeIA.objects.count() == 1


def test_les_nouvelles_adresses_exigent_une_session(client, utilisateur, allume):  # noqa: F811
    from apps.actes import urls as urls_actes

    noms = {m.name for m in urls_actes.urlpatterns}
    assert NOMS_URL_IA <= noms
    adresses = [
        ("get", reverse("actes:assistant_email")),
        ("post", reverse("actes:assistant_email_lire")),
        ("post", reverse("actes:assistant_email_creer", args=[1])),
        ("post", reverse("actes:assistant_email_ignorer", args=[1])),
        ("post", reverse("actes:assistant_email_tout_creer")),
        ("get", reverse("actes:agenda")),
        ("post", reverse("actes:agenda")),
        ("get", reverse("actes:agenda_page", args=[1])),
        ("get", reverse("actes:agenda_tableau", args=[1])),
        ("get", reverse("actes:agenda_image", args=[1])),
        ("post", reverse("actes:agenda_creer", args=[1])),
        ("post", reverse("actes:agenda_fermer", args=[1])),
        ("post", reverse("actes:assistant_relancer", args=[1])),
        ("post", reverse("actes:assistant_abandonner", args=[1])),
    ]
    from django.urls import resolve

    assert {resolve(u).url_name for _, u in adresses} == NOMS_URL_IA
    for methode, url in adresses:
        reponse = getattr(client, methode)(url, {"texte": EMAIL})
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    assert not DemandeIA.objects.exists()


def test_actions_en_get_refusees(connecte, allume):  # noqa: F811
    for nom, args in (("assistant_email_lire", []), ("assistant_email_tout_creer", []),
                      ("agenda_creer", [1]), ("agenda_fermer", [1]),
                      ("assistant_relancer", [1]), ("assistant_abandonner", [1])):
        assert connecte.get(reverse(f"actes:{nom}", args=args)).status_code == 405


def test_pages_sans_objet_de_l_assistant_introuvables(connecte, allume):  # noqa: F811
    assert connecte.post(reverse("actes:assistant_email_creer", args=[999])).status_code == 404
    assert connecte.get(reverse("actes:agenda_page", args=[999])).status_code == 404
    assert connecte.post(reverse("actes:assistant_relancer", args=[999])).status_code == 404
    assert connecte.get(reverse("actes:agenda")).status_code == 200


@pytest.mark.parametrize("nom, prenom, attendu", [
    ("CHIMÉRINETTE Mireille", "Mireille", ("CHIMÉRINETTE", "Mireille")),   # vu sur le vrai modèle
    ("Mireille CHIMÉRINETTE", "mireille", ("CHIMÉRINETTE", "mireille")),
    ("DE LA FICTION Jean Paul", "Jean Paul", ("DE LA FICTION", "Jean Paul")),
    ("TESTARD", "Hélène", ("TESTARD", "Hélène")),
    ("Hélène", "Hélène", ("Hélène", "Hélène")),                             # rien à retirer
    ("TESTARD Hélène", "", ("TESTARD Hélène", "")),
])
def test_prenom_repete_dans_le_nom(nom, prenom, attendu):
    assert ia.sans_prenom_repete(nom, prenom) == attendu


def test_a_verifier_mene_a_des_pages_entieres(connecte, allume):  # noqa: F811
    """Vu sur la démonstration : « Ouvrir » menait au fragment de suivi de l'e-mail, une page
    sans mise en forme. Les liens des deux compétences mènent à des pages entières."""
    from apps.assistant import registre

    url = registre.competence(ia.CODE_EMAIL).url_objet(None)
    assert url == reverse("actes:demandes") + "#assistant-email"
    page = connecte.get(url.split("#")[0]).content.decode()
    assert "<!doctype html>" in page.lower() and 'id="assistant-email"' in page
