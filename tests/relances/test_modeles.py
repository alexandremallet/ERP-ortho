"""Garde-fous transversaux : aucune suppression, journal et tâches sans nom de patient,
paramètres éditables en ligne, migrations à jour (brief §7 « Données », §10)."""
import json
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

from apps.referentiels.models import Contact
from apps.relances.models import ParametresRelances, Relance, SuiviRecouvrement
from apps.socle.edition import config_pour
from apps.socle.models import Journal, Tache

pytestmark = pytest.mark.django_db


def test_aucune_suppression(facture, horloge, traiter_jour, utilisateur):
    from apps.relances import services

    horloge.jour(30)
    traiter_jour(facture)
    services.contester(facture, "motif fictif", utilisateur)
    relance = Relance.objects.get()
    suivi = SuiviRecouvrement.objects.get()
    for objet in (relance, suivi, ParametresRelances.charger()):
        with pytest.raises(ValidationError):
            objet.delete()
    for modele in (Relance, SuiviRecouvrement, ParametresRelances):
        with pytest.raises(ValidationError):
            modele.objects.all().delete()
    assert Relance.objects.count() == 1


def test_journal_et_taches_sans_nom(facture, avancer_jusqua, traiter_jour, utilisateur, payer,
                                    horloge):
    from apps.relances import services

    avancer_jusqua(facture, "rappel")
    traiter_jour(facture)
    services.contester(facture, "motif fictif", utilisateur)
    services.lever_contestation(facture, utilisateur)
    services.alertes_prescription()  # gardée (plus appelée par l'application, D43)
    services.arreter_relances(facture, "", utilisateur)
    services.reprendre_relances(facture, utilisateur)
    patient = facture.patient
    patient.date_deces = horloge.instant.date()
    patient.save()  # tâche « Renseigner le notaire chargé de la succession »
    noms = {facture.patient.nom, facture.patient.prenom}
    noms |= {c.nom for c in Contact.objects.all()}
    for entree in Journal.objects.all():
        texte = json.dumps(entree.detail, default=str)
        assert not any(nom in texte for nom in noms), entree.action
    taches = Tache.objects.filter(cle__startswith="relance:")
    assert taches.count() >= 3
    assert taches.filter(cle=services.cle_notaire(patient.pk)).exists()
    for tache in taches:
        assert not any(nom in tache.libelle for nom in noms), tache.libelle
    for relance in Relance.objects.all():
        assert not any(nom in str(relance) for nom in noms)


def test_parametres_editables_en_ligne(db):
    config = config_pour("relances", "parametresrelances")
    assert config is not None
    assert {"calendrier", "seuil_mise_en_demeure", "sms_actif", "telephone_rappel",
            "corps_relance_1", "texte_sms"} <= set(config.champs)
    parametres = ParametresRelances.charger()
    assert parametres.pk == 1 and ParametresRelances.charger() == parametres
    assert not parametres.sms_actif


def test_migrations_a_jour(db):
    sortie = StringIO()
    call_command("makemigrations", "relances", "--check", "--dry-run", stdout=sortie)
