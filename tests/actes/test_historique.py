"""Les actes apparaissent dans l'historique de la fiche patient, sans donnée clinique."""
from datetime import date

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.actes import services
from apps.actes.models import Acte, Nomenclature, NoteSeance, TypeActe
from apps.referentiels.models import Lieu, Patient
from apps.referentiels.views import historique_patient

pytestmark = pytest.mark.django_db


@pytest.fixture
def acte():
    call_command("charger_grille", verbosity=0)
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive", km_aller_retour=30)
    patient = Patient.objects.create(nom="Testard", prenom="Odette", lieu_de_vie=lieu)
    acte = Acte(
        patient=patient,
        date=date(2026, 3, 1),
        type=TypeActe.BILAN_INITIAL,
        nomenclature=Nomenclature.objects.get(code="BILAN_OMF_ORALITE"),
    )
    return services.enregistrer_acte(acte)


def test_l_acte_figure_dans_l_historique_du_patient(acte):
    NoteSeance.objects.create(acte=acte, texte="observation confidentielle fictive")
    elements = historique_patient(acte.patient)
    assert len(elements) == 1
    quand, libelle, url = elements[0]
    assert quand == date(2026, 3, 1)
    assert "Bilan des fonctions oro-myo-faciales" in libelle
    assert "confidentielle" not in libelle
    assert url == reverse("actes:acte", args=[acte.pk])


def test_un_autre_patient_n_a_pas_cet_historique(acte):
    autre = Patient.objects.create(nom="Exemple", prenom="Marcel", lieu_de_vie=acte.patient.lieu_de_vie)
    assert historique_patient(autre) == []


def test_le_lien_visites_est_dans_la_navigation(acte, client, django_user_model):
    utilisateur = django_user_model.objects.create_user("essai", password="motdepasse-fictif-1")
    client.force_login(utilisateur)
    reponse = client.get(reverse("referentiels:patient", args=[acte.patient.pk]))
    assert reponse.status_code == 200
    contenu = reponse.content.decode()
    assert reverse("actes:visites") in contenu
    assert reverse("actes:acte", args=[acte.pk]) in contenu
