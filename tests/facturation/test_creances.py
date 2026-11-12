"""Créances nées des actes (brief §6.5, §6.6, §7 circuits) — données fictives."""
from datetime import date

import pytest
from django.core.exceptions import ValidationError

from apps.actes.models import Acte, EtatOrdonnance, Realisation, ZoneALDOrdonnance
from apps.actes.services import enregistrer_acte
from apps.facturation.creances import (
    MOTIF_CIRCUIT_MODIFIE,
    cle_tache_facturer,
    synchroniser_creances,
)
from apps.facturation.models import (
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    StatutAttestation,
    StatutCreance,
    StatutFacture,
)
from apps.facturation.services import preparer_brouillons
from apps.referentiels.models import ALD, ModeFacturation
from apps.socle.models import Tache

from .conftest import D

pytestmark = pytest.mark.django_db


def _creances(acte, **filtres):
    return {c.debiteur: c for c in Creance.objects.filter(acte=acte, **filtres)
            .exclude(statut=StatutCreance.ANNULEE)}


def _relire(acte):
    return Acte.objects.get(pk=acte.pk)


# --- Critères du lot 3 -------------------------------------------------------------


def test_circuit_c_aucune_facture_et_creance_cpam_totale(lieu, ancrer, creer_acte,
                                                         creer_patient, cabinet):
    ancrer(lieu)
    acte = creer_acte(creer_patient(lieu, ald=ALD.OUI), zone_ald_ordonnance=ZoneALDOrdonnance.ALD)
    assert acte.circuit == "C" and not acte.porte_deplacement
    creances = _creances(acte)
    assert set(creances) == {Debiteur.CPAM}
    assert creances[Debiteur.CPAM].montant == D("88.37")
    assert creances[Debiteur.CPAM].payeur is None
    assert not Tache.objects.filter(cle=cle_tache_facturer(acte.pk)).exists()
    brouillons = preparer_brouillons(patient=acte.patient)
    assert brouillons == []
    assert not Facture.objects.filter(patient=acte.patient).exists()


def test_circuit_d_creance_cpam_et_creance_payeur(acte_d):
    creances = _creances(acte_d)
    assert creances[Debiteur.CPAM].montant == D("53.02")
    assert creances[Debiteur.PAYEUR].montant == D("35.35")
    assert creances[Debiteur.PAYEUR].payeur == acte_d.patient.destinataire_facture()
    assert creances[Debiteur.PAYEUR].facture is None
    tache = Tache.objects.get(cle=cle_tache_facturer(acte_d.pk))
    assert tache.type == Tache.Type.ACTE_A_FACTURER and tache.ouverte
    assert acte_d.patient.nom not in tache.libelle


def test_circuit_f_creance_payeur_totale_et_demande_d_attestation(acte_f):
    creances = _creances(acte_f)
    assert set(creances) == {Debiteur.PAYEUR}
    assert creances[Debiteur.PAYEUR].montant == D("88.37")
    demande = DemandeAttestation.objects.get(acte=acte_f)
    assert demande.statut == StatutAttestation.DEMANDEE
    assert demande.payeur == acte_f.patient.destinataire_facture()


def test_circuit_f_apres_delai_avec_vitale_sans_demande_d_attestation(lieu, ancrer, creer_acte,
                                                                       creer_patient):
    ancrer(lieu)
    acte = creer_acte(creer_patient(lieu), etat_ordonnance=EtatOrdonnance.ABSENTE,
                      zone_ald_ordonnance=ZoneALDOrdonnance.VIDE, bascule_payeur_decidee=True)
    assert acte.circuit == "F"
    assert _creances(acte)[Debiteur.PAYEUR].montant == D("88.37")
    assert not DemandeAttestation.objects.filter(acte=acte).exists()


@pytest.mark.parametrize(
    ("mode", "champs"),
    [
        (ModeFacturation.ASSURANCE_MALADIE,
         {"etat_ordonnance": EtatOrdonnance.ABSENTE, "zone_ald_ordonnance": ""}),
        # Circuits A et B : créance établissement depuis le lot 6
        # (tests/facturation/test_etablissements.py).
        (ModeFacturation.ASSURANCE_MALADIE, {"realisation": Realisation.ANNULE}),
        (ModeFacturation.ASSURANCE_MALADIE, {"realisation": Realisation.MANQUE}),
    ],
    ids=["E", "annule", "manque"],
)
def test_sans_creance(creer_lieu, creer_acte, creer_patient, mode, champs):
    acte = creer_acte(creer_patient(creer_lieu(mode=mode)), **champs)
    assert not Creance.objects.filter(acte=acte).exists()
    assert not Tache.objects.filter(cle=cle_tache_facturer(acte.pk)).exists()


def test_synchronisation_idempotente(acte_d):
    avant = list(Creance.objects.filter(acte=acte_d).values())
    taches = Tache.objects.count()
    synchroniser_creances(acte_d)
    synchroniser_creances(acte_d)
    assert list(Creance.objects.filter(acte=acte_d).values()) == avant
    assert Tache.objects.count() == taches


def test_changement_de_circuit_avant_facturation(acte_d):
    acte = _relire(acte_d)
    cpam_avant = _creances(acte)[Debiteur.CPAM]
    acte.carte_vitale = False
    acte = enregistrer_acte(acte)
    assert acte.circuit == "F"

    cpam_avant.refresh_from_db()
    assert cpam_avant.statut == StatutCreance.ANNULEE
    assert cpam_avant.motif == MOTIF_CIRCUIT_MODIFIE
    creances = _creances(acte)
    assert set(creances) == {Debiteur.PAYEUR}
    assert creances[Debiteur.PAYEUR].montant == D("88.37")
    assert DemandeAttestation.objects.filter(acte=acte).exists()

    # Retour en attente (ordonnance déclarée non conforme, carte relue) : plus rien de dû.
    acte.carte_vitale = True
    acte.etat_ordonnance = EtatOrdonnance.NON_CONFORME
    acte = enregistrer_acte(acte)
    assert acte.circuit == "E"
    assert _creances(acte) == {}
    tache = Tache.objects.filter(cle=cle_tache_facturer(acte.pk)).order_by("-pk").first()
    assert tache.statut == Tache.Statut.ANNULEE


def test_changement_de_circuit_abandonne_le_brouillon(acte_d):
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    acte = _relire(acte_d)
    acte.carte_vitale = False
    enregistrer_acte(acte)
    brouillon.refresh_from_db()
    assert brouillon.statut == StatutFacture.ANNULEE and brouillon.numero == ""
    assert not brouillon.creances.exists()
    (nouveau,) = preparer_brouillons(patient=acte_d.patient)
    assert nouveau.pk != brouillon.pk and nouveau.total == D("88.37")


def test_anciennete(acte_d):
    creance = _creances(acte_d)[Debiteur.CPAM]
    assert creance.anciennete(date(2026, 3, 31)) == 30
    assert creance.anciennete(date(2026, 2, 1)) == 0
    assert creance.anciennete() == 1  # horloge simulée : 2 mars 2026


def test_une_creance_par_acte_et_par_debiteur(acte_d):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        Creance.objects.create(debiteur=Debiteur.CPAM, patient=acte_d.patient, acte=acte_d,
                               montant=D("1.00"))


def test_creance_ne_se_supprime_pas(acte_d):
    creance = Creance.objects.filter(acte=acte_d).first()
    with pytest.raises(ValidationError):
        creance.delete()
    with pytest.raises(ValidationError):
        Creance.objects.all().delete()
    with pytest.raises(ValidationError):
        DemandeAttestation.objects.all().delete()
