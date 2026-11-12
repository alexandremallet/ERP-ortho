"""Vérification des créances CPAM dans Soins 2000 (brief §6.6 « Paiements CPAM ») et vues
de synthèse : ancienneté, encaissements par mois, export CSV (brief §6.6 « Vues »)."""
import csv
import io
import json
from datetime import date

import pytest

from apps.facturation.models import Creance, Debiteur, StatutCreance
from apps.paiements import cheques, rapprochement, vues_donnees
from apps.paiements.cpam import verifier_creances_cpam
from apps.paiements.models import LigneReleve, ParametresPaiements
from apps.paiements.releves import importer_releve
from apps.paiements.soldes import cle_tache_cpam
from apps.socle.models import Journal, Tache

from .conftest import D, creance_cpam, creance_payeur, montant_ofx, ofx

pytestmark = pytest.mark.django_db


# --- Créances CPAM ---------------------------------------------------------------------


def test_tache_soins2000_apres_le_delai_puis_close_au_paiement(actes_d, utilisateur):
    ancre, actes = actes_d
    cpam = list(Creance.objects.filter(debiteur=Debiteur.CPAM).order_by("pk"))
    assert len(cpam) == 4
    assert verifier_creances_cpam(date(2026, 3, 21)) == 0  # 20 jours après l'acte
    assert verifier_creances_cpam(date(2026, 3, 22)) == 4  # délai de 21 jours atteint
    assert verifier_creances_cpam(date(2026, 3, 23)) == 0  # idempotente
    # Seules les tâches de vérification CPAM comptent ici : chaque acte a aussi sa tâche
    # « fiche Soins 2000 à saisir », ouverte par apps.soins2000.
    taches = Tache.objects.filter(type=Tache.Type.SOINS2000, statut="a_faire",
                                  cle__startswith="cpam:creance:")
    assert taches.count() == 4
    noms = {a.patient.nom for a in (ancre, *actes)}
    for tache in taches:
        assert not any(nom in tache.libelle for nom in noms)
        assert "Soins 2000" in tache.libelle

    creance = creance_cpam(actes[0])
    importer_releve(ofx([(date(2026, 3, 24), montant_ofx(creance.montant), "VIR CPAM FICTIF", "C1")]),
                    nom="releve.ofx")
    ligne = LigneReleve.objects.get()
    rapprochement.valider(ligne, [creance], utilisateur)
    tache = Tache.objects.filter(cle=cle_tache_cpam(creance.pk)).get()
    assert tache.statut == "faite"
    assert verifier_creances_cpam(date(2026, 3, 30)) == 0
    assert Tache.objects.filter(type=Tache.Type.SOINS2000, statut="a_faire",
                                cle__startswith="cpam:creance:").count() == 3


def test_delai_cpam_parametrable(actes_d):
    parametres = ParametresPaiements.charger()
    parametres.delai_verification_cpam_jours = 5
    parametres.save()
    assert verifier_creances_cpam(date(2026, 3, 6)) == 4


def test_tache_close_quand_la_creance_n_est_plus_ouverte(actes_d):
    verifier_creances_cpam(date(2026, 3, 22))
    creance = Creance.objects.filter(debiteur=Debiteur.CPAM).first()
    Creance.objects.filter(pk=creance.pk).update(statut=StatutCreance.ANNULEE)
    verifier_creances_cpam(date(2026, 3, 23))
    assert Tache.objects.get(cle=cle_tache_cpam(creance.pk)).statut == "annulee"


# --- Ancienneté --------------------------------------------------------------------------


def test_creances_par_payeur_et_anciennete(actes_d, facturer, lieu, creer_acte, creer_patient,
                                           ancrer, utilisateur):
    ancre, actes = actes_d
    facturer(actes[0])
    ancrer(lieu, date(2026, 4, 20))
    recent = creer_acte(creer_patient(lieu), date=date(2026, 4, 20))
    synthese = vues_donnees.creances_par_payeur_et_anciennete(date(2026, 5, 15))
    par_cle = {l.cle: l for l in synthese.lignes}

    cpam = par_cle["cpam"]
    anciennes = sum((creance_cpam(a).montant for a in (ancre, *actes)), D("0"))
    assert cpam.tranches["61-90"] == anciennes  # actes du 01/03 : 75 jours
    assert cpam.tranches["0-30"] > 0  # actes du 20/04 : 25 jours
    payeur = creance_payeur(actes[0])
    ligne = par_cle[f"payeur:{payeur.payeur_id}"]
    assert ligne.tranches["61-90"] == D("35.35") and ligne.total == D("35.35")
    assert ligne.nombre == 1 and ligne.creances == [payeur.pk]
    assert par_cle[f"payeur:{creance_payeur(recent).payeur_id}"].tranches["0-30"] == D("35.35")
    assert synthese.total == sum(synthese.totaux.values(), D("0"))
    assert synthese.total == sum((l.total for l in synthese.lignes), D("0"))
    assert vues_donnees.tranche_de(0) == "0-30" and vues_donnees.tranche_de(30) == "0-30"
    assert vues_donnees.tranche_de(31) == "31-60" and vues_donnees.tranche_de(91) == "> 90"


# --- Encaissements -----------------------------------------------------------------------


@pytest.fixture
def encaissements(actes_d, facturer, utilisateur):
    ancre, actes = actes_d
    for acte in actes:
        facturer(acte)
    cpam = [creance_cpam(ancre), creance_cpam(actes[0]), creance_cpam(actes[1])]
    total_cpam = sum((c.montant for c in cpam), D("0"))
    importer_releve(ofx([
        (date(2026, 3, 9), "35.35", "VIR DIVERS", "E1"),
        (date(2026, 3, 11), montant_ofx(total_cpam), "VIR CPAM FICTIF", "E2"),
        (date(2026, 3, 12), "40.00", "VIR DIVERS BIS", "E3"),
    ]), nom="releve.ofx")
    lignes = {l.identifiant_banque: l for l in LigneReleve.objects.all()}
    rapprochement.valider(lignes["E1"], [creance_payeur(actes[0])], utilisateur)
    rapprochement.valider(lignes["E2"], cpam, utilisateur)
    rapprochement.rapprocher_manuellement(lignes["E3"], [(creance_payeur(actes[1]), D("35.35"))],
                                          utilisateur)
    cheque = cheques.saisir_cheque(date=date(2026, 4, 2), montant=D("35.35"),
                                   payeur=creance_payeur(actes[2]).payeur,
                                   creances=[creance_payeur(actes[2])], utilisateur=utilisateur)
    return {"actes": actes, "total_cpam": total_cpam, "cheque": cheque, "ancre": ancre}


def test_encaissements_par_mois(encaissements):
    actes = encaissements["actes"]
    annee = vues_donnees.encaissements_par_mois(2026)
    par_cle = {l.cle: l for l in annee.lignes}
    assert annee.lignes[0].cle == "cpam"
    assert par_cle["cpam"].par_mois[3] == encaissements["total_cpam"]
    p1 = creance_payeur(actes[0]).payeur
    assert par_cle[f"payeur:{p1.pk}"].par_mois[3] == D("35.35")
    p2 = creance_payeur(actes[1]).payeur
    assert par_cle[f"payeur:{p2.pk}"].par_mois[3] == D("40.00")  # trop-perçu compris
    p3 = creance_payeur(actes[2]).payeur
    assert par_cle[f"payeur:{p3.pk}"].par_mois[4] == D("35.35")
    assert annee.totaux_par_mois[4] == D("35.35")
    assert annee.total == encaissements["total_cpam"] + D("35.35") + D("40.00") + D("35.35")
    assert vues_donnees.encaissements_par_mois(2025).lignes == []


def test_paiement_annule_hors_encaissements(encaissements, utilisateur):
    cheques.annuler_cheque(encaissements["cheque"], "chèque refusé", utilisateur)
    annee = vues_donnees.encaissements_par_mois(2026)
    assert annee.totaux_par_mois[4] == D("0.00")


def test_export_csv_des_encaissements(encaissements, utilisateur):
    texte = vues_donnees.exporter_encaissements_csv(2026, utilisateur)
    assert texte.startswith("date;mode;payeur;patient;numero_facture;montant\r\n")
    lignes = list(csv.reader(io.StringIO(texte), delimiter=";"))[1:]
    # E1 : 1 ligne ; E2 : 3 actes ; E3 : 1 allocation + 1 trop-perçu ; chèque : 1.
    assert len(lignes) == 7
    cpam = [l for l in lignes if l[2] == "CPAM"]
    assert len(cpam) == 3 and all(l[4] == "" for l in cpam)
    assert sum((D(l[5].replace(",", ".")) for l in cpam), D("0")) == encaissements["total_cpam"]
    actes = encaissements["actes"]
    premiere = [l for l in lignes if l[3] == actes[0].patient.reference and l[2] != "CPAM"]
    (premiere,) = premiere
    assert premiere[0] == "09/03/2026" and premiere[5] == "35,35"
    assert premiere[4] == creance_payeur(actes[0]).facture.numero
    assert ["12/03/2026", "Virement", str(creance_payeur(actes[1]).payeur), "", "", "4,65"] in lignes
    total = sum((D(l[5].replace(",", ".")) for l in lignes), D("0"))
    assert total == vues_donnees.encaissements_par_mois(2026).total
    (trace,) = Journal.objects.filter(action="export_encaissements")
    assert trace.detail["annee"] == 2026 and trace.detail["lignes"] == 7
    noms = {a.patient.nom for a in actes}
    assert not any(nom in json.dumps(trace.detail, default=str) for nom in noms)
