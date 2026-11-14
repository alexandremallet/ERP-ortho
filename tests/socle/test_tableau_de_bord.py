"""Tableau de bord du mois (apps/socle/tableau_de_bord.py) : table de cas sur le module
pur, puis l'écran d'accueil. Données fictives seulement."""
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import transaction

from apps.actes.models import (Acte, BasePriseEnCharge, EtatOrdonnance, Nomenclature,
                               TypeActe, ZoneALDOrdonnance)
from apps.actes.services import enregistrer_acte
from apps.facturation.models import (Creance, Debiteur, Facture, OrigineFacture,
                                     StatutFacture, TypeFacture)
from apps.paiements.models import ModePaiement, Paiement
from apps.paiements.operations import annuler_paiement, enregistrer_paiement
from apps.referentiels.models import ALD, Lieu, ModeFacturation, Patient, TypeLieu
from apps.socle import tableau_de_bord as tdb
from apps.socle.models import Tache

D = Decimal
AUJOURD_HUI = date(2026, 3, 31)
pytestmark = pytest.mark.django_db


class Horloge:
    def __init__(self, instant):
        self.instant = instant

    def __call__(self):
        return self.instant


@pytest.fixture(autouse=True)
def horloge(monkeypatch, settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    h = Horloge(datetime(2026, 3, 31, 10, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


@pytest.fixture
def lieu():
    return Lieu.objects.create(nom_affichage="Résidence fictive du Tableau", nom_simple="Tableau",
                               type=TypeLieu.EHPAD, code_postal="00000",
                               mode_facturation=ModeFacturation.ASSURANCE_MALADIE,
                               km_aller_retour=D("30"))


@pytest.fixture
def creer_facture(lieu):
    """Facture fictive (forme « reprise » : une créance payeur, sans acte)."""
    compteur = iter(range(1, 1000))

    def _creer(montant, emission, statut=StatutFacture.ENVOYEE, creance=True, reference=None):
        n = next(compteur)
        patient = Patient.objects.create(nom=f"FICTIF{n}", prenom=f"Prenom{n}",
                                         lieu_de_vie=lieu, ald=ALD.NON)
        numero = "" if statut == StatutFacture.BROUILLON else f"TDB-{n:04d}"
        facture = Facture.objects.create(
            numero=numero, type=TypeFacture.REPRISE, origine=OrigineFacture.CLASSEUR,
            patient=patient,
            reference_paiement=f"FICTIF{n} Prenom{n} – {numero}" if reference is None else numero,
            date_emission=emission, echeance=emission + timedelta(days=30), total=D(montant),
            statut=statut)
        if creance:
            Creance.objects.create(debiteur=Debiteur.PAYEUR, patient=patient, facture=facture,
                                   montant=D(montant), echeance=facture.echeance,
                                   origine=OrigineFacture.CLASSEUR)
        return facture

    return _creer


def payer(facture, montant, jour=date(2026, 3, 20)):
    creance = Creance.objects.get(facture=facture)
    with transaction.atomic():
        return enregistrer_paiement(date=jour, montant=D(montant), mode=ModePaiement.VIREMENT,
                                    repartition=[(creance, D(montant))], utilisateur=None)


def jours_avant(n):
    return AUJOURD_HUI - timedelta(days=n)


# --- Mois ------------------------------------------------------------------------------


@pytest.mark.parametrize("texte, attendu", [
    ("2026-11", date(2026, 11, 1)),
    ("2026-1", date(2026, 1, 1)),
    ("", date(2026, 3, 1)),
    (None, date(2026, 3, 1)),
    ("n'importe quoi", date(2026, 3, 1)),
    ("2026-13", date(2026, 3, 1)),
    ("1800-01", date(2026, 3, 1)),
])
def test_lire_mois(texte, attendu):
    assert tdb.lire_mois(texte, AUJOURD_HUI) == attendu


@pytest.mark.parametrize("mois, decalage, attendu", [
    (date(2026, 1, 1), -1, date(2025, 12, 1)),
    (date(2026, 12, 1), 1, date(2027, 1, 1)),
    (date(2026, 3, 1), 0, date(2026, 3, 1)),
])
def test_mois_decale(mois, decalage, attendu):
    assert tdb.mois_decale(mois, decalage) == attendu


@pytest.mark.parametrize("jours, tranche", [
    (0, "moins_30"), (29, "moins_30"), (30, "30_60"), (60, "30_60"), (61, "plus_60"),
    (400, "plus_60"),
])
def test_tranches_aux_bornes(jours, tranche):
    assert tdb.tranche_de(jours) == tranche


# --- Table de cas ------------------------------------------------------------------------


def test_mois_sans_rien():
    Tache.objects.create(type=Tache.Type.LIBRE, libelle="Tâche fictive ouverte")
    Tache.objects.create(type=Tache.Type.LIBRE, libelle="Tâche fictive close",
                         statut=Tache.Statut.FAITE)
    t = tdb.calculer()
    assert t.mois == date(2026, 3, 1) and t.est_mois_courant
    assert (t.facture, t.encaisse, t.en_attente, t.en_attente_cpam) == (D("0.00"),) * 4
    assert t.nombre_factures_emises == t.nombre_paiements == 0
    assert t.taches_ouvertes == 1
    assert [x.montant for x in t.tranches] == [D("0.00")] * 3
    assert [x.pourcentage for x in t.tranches] == [0, 0, 0]
    assert t.plus_gros_impayes == ()
    assert (t.mois_precedent, t.mois_suivant) == (date(2026, 2, 1), date(2026, 4, 1))


def test_facture_hors_brouillons_et_annulees(creer_facture):
    creer_facture("35.35", date(2026, 3, 2), StatutFacture.EMISE)
    creer_facture("88.37", date(2026, 3, 5), StatutFacture.ENVOYEE)
    creer_facture("10.00", date(2026, 3, 6), StatutFacture.PAYEE, creance=False)
    creer_facture("50.00", date(2026, 3, 7), StatutFacture.ANNULEE, creance=False)
    creer_facture("70.00", date(2026, 3, 8), StatutFacture.BROUILLON, creance=False)
    creer_facture("20.00", date(2026, 2, 28), StatutFacture.ENVOYEE)   # mois précédent
    creer_facture("30.00", date(2026, 4, 1), StatutFacture.ENVOYEE)    # mois suivant
    t = tdb.calculer(date(2026, 3, 1))
    assert t.facture == D("133.72")  # 35,35 + 88,37 + 10
    assert t.nombre_factures_emises == 3
    assert tdb.calculer(date(2026, 2, 1)).facture == D("20.00")


def test_en_attente_seulement_les_factures_envoyees(creer_facture):
    creer_facture("35.35", jours_avant(3), StatutFacture.EMISE)     # pas encore envoyée
    envoyee = creer_facture("88.37", jours_avant(3), StatutFacture.ENVOYEE)
    t = tdb.calculer()
    assert t.en_attente == t.en_attente_factures == D("88.37")
    assert t.nombre_factures_en_attente == 1
    assert [i.facture_id for i in t.plus_gros_impayes] == [envoyee.pk]


def test_paiement_partiel_puis_annule(creer_facture):
    facture = creer_facture("100.00", jours_avant(10))
    paiement = payer(facture, "40.00")
    t = tdb.calculer()
    assert t.encaisse == D("40.00") and t.nombre_paiements == 1
    assert t.en_attente == D("60.00")
    assert t.plus_gros_impayes[0].reste == D("60.00")

    annuler_paiement(paiement, "Saisie fictive en double", None)
    t = tdb.calculer()
    assert t.encaisse == D("0.00") and t.nombre_paiements == 0
    assert t.en_attente == D("100.00")


def test_facture_soldee_ne_reste_pas_en_attente(creer_facture):
    facture = creer_facture("35.35", jours_avant(5))
    payer(facture, "35.35")
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    t = tdb.calculer()
    assert t.en_attente == D("0.00") and t.plus_gros_impayes == ()
    assert t.encaisse == D("35.35")


def test_encaisse_par_date_du_paiement():
    Paiement.objects.create(date=date(2026, 3, 1), montant=D("12.50"), mode=ModePaiement.CHEQUE)
    Paiement.objects.create(date=date(2026, 3, 31), montant=D("7.50"), mode=ModePaiement.CPAM)
    Paiement.objects.create(date=date(2026, 4, 1), montant=D("99.00"), mode=ModePaiement.CHEQUE)
    Paiement.objects.create(date=date(2026, 3, 15), montant=D("50.00"), mode=ModePaiement.CHEQUE,
                            annule_le=datetime(2026, 3, 16, tzinfo=tz.utc),
                            motif_annulation="Fictif")
    t = tdb.calculer(date(2026, 3, 1))
    assert t.encaisse == D("20.00") and t.nombre_paiements == 2


def test_tranches_d_anciennete_aux_bornes(creer_facture):
    for jours, montant in ((0, "1.00"), (29, "2.00"), (30, "4.00"), (60, "8.00"),
                           (61, "16.00")):
        creer_facture(montant, jours_avant(jours))
    t = tdb.calculer()
    par_code = {x.code: x for x in t.tranches}
    assert par_code["moins_30"].montant == D("3.00") and par_code["moins_30"].nombre_factures == 2
    assert par_code["30_60"].montant == D("12.00") and par_code["30_60"].nombre_factures == 2
    assert par_code["plus_60"].montant == D("16.00") and par_code["plus_60"].nombre_factures == 1
    assert t.en_attente == D("31.00")
    assert [x.pourcentage for x in t.tranches] == [10, 39, 52]  # arrondis à l'entier


def test_l_horloge_simulee_fait_vieillir_les_factures(creer_facture, horloge):
    creer_facture("10.00", date(2026, 3, 2))   # 29 jours au 31/03
    assert tdb.calculer().tranches[0].montant == D("10.00")
    horloge.instant += timedelta(days=1)       # 30 jours
    assert tdb.calculer().tranches[1].montant == D("10.00")
    horloge.instant += timedelta(days=31)      # 61 jours
    assert tdb.calculer().tranches[2].montant == D("10.00")


def test_cinq_plus_gros_impayes_tries(creer_facture):
    montants = ["5.00", "80.00", "20.00", "80.00", "61.85", "35.35", "88.37"]
    factures = [creer_facture(m, jours_avant(i * 3)) for i, m in enumerate(montants)]
    t = tdb.calculer()
    assert len(t.plus_gros_impayes) == 5
    assert [i.reste for i in t.plus_gros_impayes] == [D("88.37"), D("80.00"), D("80.00"),
                                                      D("61.85"), D("35.35")]
    # À montant égal, la plus ancienne d'abord.
    assert t.plus_gros_impayes[1].facture_id == factures[3].pk
    assert t.plus_gros_impayes[1].anciennete_jours == 9
    premier = t.plus_gros_impayes[0]
    assert premier.reference == factures[6].reference_paiement
    assert " – TDB-" in premier.reference


def test_reference_sans_nom_complete_par_le_destinataire(creer_facture):
    facture = creer_facture("120.00", jours_avant(2), reference="numero")
    assert facture.reference_paiement == facture.numero
    (impaye,) = tdb.calculer().plus_gros_impayes
    assert impaye.reference.endswith(f" – {facture.numero}")
    assert impaye.reference.startswith(facture.patient.nom)


@pytest.fixture
def acte_ald(lieu):
    """Bilan en ALD avec carte Vitale (circuit C) : une créance de l'Assurance Maladie."""
    call_command("charger_grille", stdout=StringIO())
    patient = Patient.objects.create(nom="FICTIFALD", prenom="Paulette", lieu_de_vie=lieu,
                                     ald=ALD.OUI)
    return enregistrer_acte(Acte(
        patient=patient, date=date(2026, 3, 1), type=TypeActe.BILAN_INITIAL,
        nomenclature=Nomenclature.objects.get(code="BILAN_OMF_ORALITE"),
        base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
        etat_ordonnance=EtatOrdonnance.CONFORME, zone_ald_ordonnance=ZoneALDOrdonnance.ALD,
        carte_vitale=True))


def test_part_de_l_assurance_maladie_comptee_a_part(acte_ald, creer_facture):
    cpam = Creance.objects.get(acte=acte_ald, debiteur=Debiteur.CPAM)
    creer_facture("35.35", jours_avant(40))
    t = tdb.calculer()
    assert t.en_attente_cpam == cpam.montant
    assert t.nombre_cpam_en_attente == 1
    assert t.en_attente_factures == D("35.35")
    assert t.en_attente == D("35.35") + cpam.montant
    # Ancienneté de la part CPAM : depuis la date de l'acte (01/03 → 30 jours).
    assert {x.code: x.nombre_cpam for x in t.tranches} == {"moins_30": 0, "30_60": 1,
                                                          "plus_60": 0}
    # Jamais dans les plus gros impayés (ce ne sont pas des factures).
    assert len(t.plus_gros_impayes) == 1


# --- Écran d'accueil ---------------------------------------------------------------------


def test_accueil_affiche_les_tuiles_et_les_definitions(connecte, creer_facture):
    creer_facture("1234.50", jours_avant(3))
    page = connecte.get("/").content.decode()
    for texte in ("Facturé ce mois", "Encaissé ce mois", "En attente de paiement", "À faire",
                  "dont Assurance Maladie", "En attente par ancienneté",
                  "Les cinq plus gros impayés", "Moins de 30 jours", "30 à 60 jours",
                  "Plus de 60 jours", "Comment ces chiffres sont calculés",
                  tdb.DEFINITIONS["facture"]):
        assert texte in page, texte
    assert "1 234,50\xa0€" in page          # montant à la française
    assert "<meter" in page and 'style="' not in page.split("tableau-de-bord", 1)[1].split(
        "liste-a-faire", 1)[0]                     # barre sans style en ligne
    assert 'id="liste-a-faire"' in page and "ajout-tache" in page  # la liste des tâches reste


def test_accueil_change_de_mois(connecte, creer_facture):
    creer_facture("20.00", date(2026, 2, 10))
    page = connecte.get("/").content.decode()
    assert "Mars 2026" in page and 'href="?mois=2026-02"' in page
    assert 'href="?mois=2026-04"' in page and "Revenir à ce mois-ci" not in page
    page = connecte.get("/?mois=2026-02").content.decode()
    assert "Février 2026" in page and "Facturé en février" in page
    assert "20,00\xa0€" in page and "Revenir à ce mois-ci" in page
    # Un mois illisible ne casse rien : retour au mois courant.
    assert "Mars 2026" in connecte.get("/?mois=abc").content.decode()
