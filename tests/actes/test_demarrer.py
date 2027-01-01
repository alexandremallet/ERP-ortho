"""« Démarrer l'acte » depuis la fiche du patient (refonte D141) ; données fictives."""
from datetime import date

import pytest
from django.urls import reverse

from apps.actes.models import Acte, EtatOrdonnance, Nomenclature, ParametresDemandes, TypeActe
from apps.bilans.models import Bilan
from apps.referentiels.models import ALD, Contact, ModeFacturation, TypeContact
from tests.actes.conftest import CODE_BILAN
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db
JOUR = date(2026, 3, 2)


@pytest.fixture
def patient(grille, lieu, creer_patient):
    return creer_patient(lieu, ald=ALD.INCONNUE)


def _donnees(**extra):
    return {"date": JOUR.isoformat(), "type": TypeActe.BILAN_INITIAL,
            "nomenclature": Nomenclature.objects.get(code=CODE_BILAN).pk,
            "etat_ordonnance": EtatOrdonnance.CONFORME, "zone_ald_ordonnance": "hors_ald",
            "ald": ALD.NON, "carte_vitale": "on", **extra}


def test_ecran_tout_sur_une_page(connecte, patient):  # noqa: F811
    page = connecte.get(reverse("actes:demarrer", args=[patient.pk])).content.decode()
    for texte in ("Type de consultation", "Carte Vitale présente", "Prescripteur",
                  "Patient en ALD", "Ordonnance", "Facturer le déplacement",
                  "OK, ouvrir la trame"):
        assert texte in page, texte
    assert 'aria-label="Où suis-je"' in page
    assert "accès direct" not in page  # réglage désactivé par défaut


def test_ok_cree_l_acte_et_ouvre_la_trame(connecte, patient):  # noqa: F811
    medecin = Contact.objects.create(nom="Prescrit", prenom="Fictif", type=TypeContact.MEDECIN)
    reponse = connecte.post(reverse("actes:demarrer", args=[patient.pk]),
                            _donnees(prescripteur=medecin.pk, deplacement_choisi="on"))
    acte = Acte.objects.get()
    bilan = Bilan.objects.get(acte=acte)
    assert reponse.status_code == 302 and reponse.url == reverse("bilans:bilan", args=[bilan.pk])
    assert acte.patient == patient and acte.date == JOUR
    assert acte.visite.lieu == patient.lieu_de_vie and acte.visite.date == JOUR
    assert acte.carte_vitale and not acte.attestation_droits and acte.deplacement_choisi
    assert acte.prescripteur == medecin and acte.etat_ordonnance == EtatOrdonnance.CONFORME
    assert acte.circuit  # calculé par le même chemin que les autres écrans
    # L'ALD dite à l'écran va sur la fiche du patient.
    patient.refresh_from_db()
    assert patient.ald == ALD.NON
    # La trame s'ouvre, avec le fil d'Ariane et « Terminer ».
    page = connecte.get(reponse.url).content.decode()
    assert "Terminer le compte rendu" in page and 'aria-label="Où suis-je"' in page
    # L'acte figure dans le dossier du patient.
    dossier = connecte.get(reverse("referentiels:patient", args=[patient.pk])).content.decode()
    assert "Continuer le compte rendu" in dossier and reponse.url in dossier


def test_une_seance_ouvre_la_fiche_de_l_acte(connecte, patient):  # noqa: F811
    seance = Nomenclature.objects.filter(type="seance", archive_le__isnull=True).first()
    reponse = connecte.post(reverse("actes:demarrer", args=[patient.pk]),
                            _donnees(type=TypeActe.SEANCE, nomenclature=seance.pk))
    acte = Acte.objects.get()
    assert reponse.url == reverse("actes:acte", args=[acte.pk]) and not Bilan.objects.exists()


def test_saisie_incomplete_rien_n_est_cree(connecte, patient):  # noqa: F811
    donnees = _donnees()
    del donnees["type"]
    reponse = connecte.post(reverse("actes:demarrer", args=[patient.pk]), donnees)
    assert reponse.status_code == 422 and not Acte.objects.exists()
    # Type et acte de la nomenclature incohérents : refus du modèle, affiché sur le champ.
    seance = Nomenclature.objects.filter(type="seance", archive_le__isnull=True).first()
    reponse = connecte.post(reverse("actes:demarrer", args=[patient.pk]),
                            _donnees(nomenclature=seance.pk))
    assert reponse.status_code == 422 and not Acte.objects.exists()
    patient.refresh_from_db()
    assert patient.ald == ALD.INCONNUE  # rien n'a été écrit sur la fiche non plus


def test_ordonnance_absente_ignore_zone_et_mention(connecte, patient):  # noqa: F811
    connecte.post(reverse("actes:demarrer", args=[patient.pk]),
                  _donnees(etat_ordonnance=EtatOrdonnance.ABSENTE, zone_ald_ordonnance="ald",
                           mention_a_domicile="on"))
    acte = Acte.objects.get()
    assert acte.etat_ordonnance == EtatOrdonnance.ABSENTE
    assert acte.zone_ald_ordonnance == "" and not acte.mention_a_domicile


def test_etablissement_qui_paie_pas_de_question_sur_l_ald(connecte, grille, creer_lieu,  # noqa: F811
                                                          creer_patient):
    patient = creer_patient(creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL),
                            ald=ALD.INCONNUE)
    page = connecte.get(reverse("actes:demarrer", args=[patient.pk])).content.decode()
    assert "Patient en ALD" not in page and "l&#x27;acte est écrit en" not in page
    donnees = _donnees()
    del donnees["ald"], donnees["zone_ald_ordonnance"]
    connecte.post(reverse("actes:demarrer", args=[patient.pk]), donnees)
    patient.refresh_from_db()
    assert Acte.objects.count() == 1 and patient.ald == ALD.INCONNUE


def test_acces_direct_propose_seulement_si_le_reglage_l_ouvre(connecte, patient):  # noqa: F811
    parametres = ParametresDemandes.charger()
    parametres.acces_direct_propose = True
    parametres.save()
    page = connecte.get(reverse("actes:demarrer", args=[patient.pk])).content.decode()
    assert "accès direct" in page


def test_patient_archive_ou_decede_refuse(connecte, patient):  # noqa: F811
    patient.date_deces = date(2026, 1, 1)
    patient.save()
    reponse = connecte.post(reverse("actes:demarrer", args=[patient.pk]), _donnees())
    assert reponse.url == reverse("referentiels:patient", args=[patient.pk])
    assert not Acte.objects.exists()


def test_session_exigee(client, patient):
    reponse = client.get(reverse("actes:demarrer", args=[patient.pk]))
    assert reponse.status_code == 302 and "demarrer" not in reponse.url.split("?")[0]
