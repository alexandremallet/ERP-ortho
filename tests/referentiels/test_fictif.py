"""Jeu de données fictives (brief §10 « Développement »)."""
from datetime import date

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.referentiels import fictif
from apps.referentiels.models import (
    ALD,
    Contact,
    ContactPatient,
    EntiteFacturation,
    Lieu,
    MesureProtection,
    Patient,
    TypeContact,
    TypeLieu,
)


def test_generation_deterministe():
    assert fictif.generer(1) == fictif.generer(1)
    assert fictif.generer(1) != fictif.generer(2)
    assert fictif.lignes_csv(fictif.generer(3)) == fictif.lignes_csv(fictif.generer(3))


def test_contenu_du_jeu():
    jeu = fictif.generer(1)
    assert 7 <= len(jeu.lieux) <= 10
    assert 12 <= len(jeu.contacts) <= 20
    assert 20 <= len(jeu.patients) <= 30
    types = [l.champs["type"] for l in jeu.lieux]
    assert types.count(TypeLieu.DOMICILE) == 2 and TypeLieu.ESAD in types and TypeLieu.SMR in types
    assert any(len(l.entites) == 2 for l in jeu.lieux)
    assert len({l.champs["mode_facturation"] for l in jeu.lieux}) == 3
    assert {p.champs["ald"] for p in jeu.patients} == set(ALD.values)
    assert any(p.champs["mesure_protection"] == MesureProtection.TUTELLE for p in jeu.patients)
    assert any(p.champs["date_deces"] for p in jeu.patients)
    medecins = [c.champs for c in jeu.contacts if c.champs["type"] == TypeContact.MEDECIN]
    assert any(not (m["email"] or m["adresse_apicrypt"]) for m in medecins)
    assert any(not m["adeli"] for m in medecins) and any(m["adeli"] for m in medecins)


def test_coordonnees_visiblement_fictives():
    jeu = fictif.generer(1)
    adresses = [c.champs[k] for c in jeu.contacts for k in ("email", "adresse_apicrypt")]
    adresses += [l.champs[k] for l in jeu.lieux for k in ("email", "email_facturation")]
    adresses = [a for a in adresses if a]
    assert adresses and all(a.endswith(".invalid") for a in adresses)
    assert all(l.champs["code_postal"].startswith("99") for l in jeu.lieux)
    telephones = [l.champs["telephone"] for l in jeu.lieux if l.champs["telephone"]]
    telephones += [c.champs["telephone_fixe"] for c in jeu.contacts if c.champs["telephone_fixe"]]
    assert telephones and all(t.startswith("01 99 00 ") for t in telephones)
    assert all("fictif" in l.champs["nom_affichage"].lower().replace("fictive", "fictif")
               for l in jeu.lieux)
    assert all(l.champs["notes"] == fictif.MARQUEUR_FICTIF for l in jeu.lieux)


@pytest.mark.django_db
def test_enregistrer_est_idempotent():
    jeu = fictif.generer(1)
    crees = fictif.enregistrer(jeu)
    assert crees["patients"] == len(jeu.patients) == Patient.objects.count()
    assert Lieu.objects.count() == len(jeu.lieux)
    assert Contact.objects.count() == len(jeu.contacts)
    assert EntiteFacturation.objects.count() == 2
    assert fictif.enregistrer(jeu) == dict.fromkeys(crees, 0)
    assert Patient.objects.count() == len(jeu.patients)


@pytest.mark.django_db
def test_payeurs_et_representant_legal():
    fictif.enregistrer(fictif.generer(1))
    protege = Patient.objects.get(mesure_protection=MesureProtection.TUTELLE)
    assert protege.destinataire_facture().type == TypeContact.TUTEUR_CURATEUR
    payeurs = [p.payeur_par_defaut() for p in Patient.objects.all() if p.payeur_par_defaut()]
    assert any(p.joignable_comme_payeur for p in payeurs)
    assert any(not p.joignable_comme_payeur for p in payeurs)
    assert ContactPatient.objects.filter(role="referent_familial").exists()


@pytest.mark.django_db
def test_commande_refuse_une_base_avec_d_autres_patients():
    lieu = Lieu.objects.create(nom_affichage="Lieu saisi à la main (fictif)", code_postal="99999")
    Patient.objects.create(nom="Horsjeu", prenom="Test", date_naissance=date(1940, 1, 1),
                           lieu_de_vie=lieu)
    with pytest.raises(CommandError):
        call_command("donnees_fictives", "--graine", "1")
    assert Patient.objects.count() == 1
    call_command("donnees_fictives", "--graine", "1", "--forcer")
    assert Patient.objects.count() == 1 + len(fictif.generer(1).patients)


@pytest.mark.django_db
def test_commande_idempotente_et_dry_run(capsys):
    call_command("donnees_fictives", "--dry-run")
    assert Patient.objects.count() == 0
    call_command("donnees_fictives")
    nombre = Patient.objects.count()
    assert nombre > 0
    call_command("donnees_fictives")
    assert Patient.objects.count() == nombre
    assert "simulation" in capsys.readouterr().out


def test_commande_export_csv(tmp_path):
    call_command("donnees_fictives", "--exporter-csv", str(tmp_path / "dry"), "--dry-run")
    assert not (tmp_path / "dry").exists()
    call_command("donnees_fictives", "--exporter-csv", str(tmp_path / "csv"))
    noms = sorted(p.name for p in (tmp_path / "csv").iterdir())
    assert noms == ["contacts.csv", "etablissements.csv", "patients.csv"]
    en_tete = (tmp_path / "csv" / "patients.csv").read_text(encoding="utf-8").splitlines()[0]
    assert en_tete == ",".join(fictif.COLONNES_PATIENTS)


def test_export_sans_doublons(tmp_path):
    jeu = fictif.generer(1)
    fictif.exporter_csv(jeu, tmp_path, avec_doublons=False)
    lignes = (tmp_path / "patients.csv").read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 1 + len(jeu.patients)
