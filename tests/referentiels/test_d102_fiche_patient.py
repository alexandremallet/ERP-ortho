"""Suite de la décision D102 (22/11/2026) sur la fiche patient — données fictives.

Un patient qui vit dans un établissement qui paie lui-même ses soins (facture par patient
ou mensuelle) : une ALD « inconnue » et un médecin manquant ne sont plus signalés en gris.
Partout ailleurs (Assurance Maladie, domicile), rien ne change.
"""
from datetime import date

import pytest
from django.urls import reverse

from apps.referentiels.models import ALD, Lieu, ModeFacturation, Patient, TypeLieu
from apps.referentiels.views import importants

pytestmark = pytest.mark.django_db

CHAMPS = ("ald",)


def _patient(mode, type_lieu=TypeLieu.EHPAD):
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive D102", nom_simple="Fictive D102",
                               type=type_lieu, code_postal="99000", mode_facturation=mode)
    return Patient.objects.create(nom="Fictivepatient", prenom="Alix",
                                  date_naissance=date(1938, 5, 6), lieu_de_vie=lieu,
                                  ald=ALD.INCONNUE)


def _classe_du_bloc(html, objet, champ):
    ident = f'id="champ-referentiels-{objet._meta.model_name}-{objet.pk}-{champ}"'
    debut = html.index(ident)
    return html[html.rindex("<div", 0, debut):debut]


@pytest.mark.parametrize(("mode", "type_lieu", "signale"), [
    (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, TypeLieu.EHPAD, False),
    (ModeFacturation.ETABLISSEMENT_MENSUEL, TypeLieu.SMR, False),
    (ModeFacturation.ASSURANCE_MALADIE, TypeLieu.EHPAD, True),
    (ModeFacturation.ASSURANCE_MALADIE, TypeLieu.DOMICILE, True),
])
def test_ald_inconnue_et_medecin_manquant_signales_selon_le_lieu(connecte, mode, type_lieu,
                                                                 signale):
    patient = _patient(mode, type_lieu)
    assert patient.ald_et_prescripteur_exiges is signale
    for champ in CHAMPS:
        assert (champ in importants(patient)) is signale
    page = connecte.get(reverse("referentiels:patient", args=[patient.pk])).content.decode()
    for champ in CHAMPS:
        if signale:
            assert "champ-vide-important" in _classe_du_bloc(page, patient, champ), champ
        else:
            # Refonte D141 : l'établissement paie lui-même, l'ALD n'est plus proposée du tout.
            assert f"-{patient.pk}-{champ}\"" not in page, champ
    # Les autres champs importants restent signalés (ici, aucun n'est vide sauf ceux-là).
    assert "nom" in importants(patient) and "lieu_de_vie" in importants(patient)
    # Le médecin traitant reçoit le compte rendu : il reste signalé partout.
    assert "medecin_traitant" in importants(patient)


def test_le_signalement_revient_si_le_lieu_repasse_a_l_assurance_maladie(connecte):
    patient = _patient(ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    assert "ald" not in importants(patient)
    Lieu.objects.filter(pk=patient.lieu_de_vie_id).update(
        mode_facturation=ModeFacturation.ASSURANCE_MALADIE)
    patient = Patient.objects.get(pk=patient.pk)
    assert "ald" in importants(patient) and "medecin_traitant" in importants(patient)
