"""Modèles des paiements : aucune suppression, pièces figées, contraintes, migrations."""
from datetime import date
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

from apps.paiements import rapprochement
from apps.paiements.models import (
    Allocation,
    LigneReleve,
    ModePaiement,
    Paiement,
    ParametresPaiements,
    PieceFigee,
    ReleveBancaire,
    RemiseCheques,
    TropPercu,
)
from apps.paiements.releves import importer_releve
from apps.socle.edition import config_pour
from regles.rapprochement import ParametresRapprochement

from .conftest import D, creance_payeur, ofx

pytestmark = pytest.mark.django_db


@pytest.fixture
def paiement(acte_d, utilisateur):
    importer_releve(ofx([(date(2026, 3, 9), "40.00", "VIR DIVERS", "M1")]), nom="r.ofx")
    return rapprochement.rapprocher_manuellement(
        LigneReleve.objects.get(), [(creance_payeur(acte_d), D("35.35"))], utilisateur)


def test_aucune_suppression(paiement):
    objets = [paiement, paiement.allocations.get(), paiement.trop_percus.get(),
              paiement.ligne_releve, paiement.ligne_releve.releve, ParametresPaiements.charger(),
              RemiseCheques.objects.create(date=date(2026, 3, 9))]
    for objet in objets:
        with pytest.raises(ValidationError):
            objet.delete()
    for modele in (Paiement, Allocation, TropPercu, LigneReleve, ReleveBancaire, RemiseCheques):
        with pytest.raises(ValidationError):
            modele.objects.all().delete()
    assert Paiement.objects.count() == 1


def test_pieces_figees(paiement):
    paiement.montant = D("1.00")
    with pytest.raises(PieceFigee):
        paiement.save()
    allocation = paiement.allocations.get()
    allocation.montant = D("1.00")
    with pytest.raises(PieceFigee):
        allocation.save()
    with pytest.raises(PieceFigee):
        Allocation.objects.update(montant=D("1.00"))
    ligne = LigneReleve.objects.get()
    ligne.montant = D("1.00")
    with pytest.raises(PieceFigee):
        ligne.save()
    with pytest.raises(PieceFigee):
        Paiement.objects.update(montant=D("2.00"))


def test_allocation_bornee_par_le_paiement_et_la_creance(actes_d, utilisateur):
    _, (a1, a2, _) = actes_d
    p = Paiement.objects.create(date=date(2026, 3, 9), montant=D("50.00"),
                                mode=ModePaiement.VIREMENT)
    Allocation.objects.create(paiement=p, creance=creance_payeur(a1), montant=D("35.35"))
    with pytest.raises(ValidationError):  # 35,35 + 20 > 50
        Allocation.objects.create(paiement=p, creance=creance_payeur(a2), montant=D("20.00"))
    autre = Paiement.objects.create(date=date(2026, 3, 9), montant=D("50.00"),
                                    mode=ModePaiement.VIREMENT)
    with pytest.raises(ValidationError):  # la créance n'a plus de solde
        Allocation.objects.create(paiement=autre, creance=creance_payeur(a1), montant=D("1.00"))


def test_parametres_par_defaut_et_conversion():
    parametres = ParametresPaiements.charger()
    assert parametres.motifs_cpam == ["CPAM", "C.P.A.M", "ASSURANCE MALADIE"]
    assert parametres.vers_parametres_rapprochement() == ParametresRapprochement(
        ("CPAM", "C.P.A.M", "ASSURANCE MALADIE"), 40)
    profil = parametres.vers_profil_csv()
    assert (profil.separateur, profil.colonne_libelle, profil.colonne_montant) == (";", 1, 2)
    parametres.motifs_cpam = ["", "CPAM"]
    with pytest.raises(ValidationError):
        parametres.full_clean()
    assert config_pour("paiements", "parametrespaiements") is not None


def test_motifs_cpam_parametrables(actes_d, utilisateur):
    ancre, _ = actes_d
    creance = ancre.creances.get(debiteur="cpam")
    importer_releve(ofx([(date(2026, 3, 9), f"{creance.montant:.2f}", "VIR SECU FICTIVE", "P1")]),
                    nom="r.ofx")
    ligne = LigneReleve.objects.get()
    assert rapprochement.propositions(ligne) == []
    parametres = ParametresPaiements.charger()
    parametres.motifs_cpam = ["SECU"]
    parametres.save()
    (proposition,) = rapprochement.propositions(ligne)
    assert proposition.type == "cpam_groupee"


def test_migrations_a_jour():
    call_command("makemigrations", "paiements", "--check", "--dry-run", stdout=StringIO())
