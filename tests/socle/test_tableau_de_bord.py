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

    def _creer(montant, emission, statut=StatutFacture.ENVOYEE, creance=True, reference=None,
               envoyee_le=None):
        n = next(compteur)
        patient = Patient.objects.create(nom=f"FICTIF{n}", prenom=f"Prenom{n}",
                                         lieu_de_vie=lieu, ald=ALD.NON)
        numero = "" if statut == StatutFacture.BROUILLON else f"TDB-{n:04d}"
        facture = Facture.objects.create(
            numero=numero, type=TypeFacture.REPRISE, origine=OrigineFacture.CLASSEUR,
            patient=patient,
            reference_paiement=f"FICTIF{n} Prenom{n} – {numero}" if reference is None else numero,
            date_emission=emission, echeance=emission + timedelta(days=30), total=D(montant),
            statut=statut, envoyee_le=envoyee_le)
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
    assert [x.code for x in t.tranches] == ["non_envoyee", "moins_30", "30_60", "plus_60"]
    assert [x.montant for x in t.tranches] == [D("0.00")] * 4
    assert [x.pourcentage for x in t.tranches] == [0, 0, 0, 0]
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


def test_facture_faite_pas_encore_envoyee_compte_en_attente(creer_facture):
    """Décision D95 : une facture faite mais pas encore envoyée compte dans « En attente
    de paiement », à part dans l'ancienneté (« Pas encore envoyées »), avec 0 jour."""
    emise = creer_facture("35.35", jours_avant(40), StatutFacture.EMISE)  # pas encore envoyée
    envoyee = creer_facture("88.37", jours_avant(3), StatutFacture.ENVOYEE)
    creer_facture("70.00", jours_avant(3), StatutFacture.BROUILLON, creance=False)
    t = tdb.calculer()
    assert t.en_attente == t.en_attente_factures == D("123.72")
    assert t.nombre_factures_en_attente == 2
    par_code = {x.code: x for x in t.tranches}
    assert par_code["non_envoyee"].montant == D("35.35")
    assert par_code["non_envoyee"].nombre_factures == 1
    assert par_code["moins_30"].montant == D("88.37")
    assert par_code["plus_60"].montant == par_code["30_60"].montant == D("0.00")
    impayes = {i.facture_id: i for i in t.plus_gros_impayes}
    assert set(impayes) == {emise.pk, envoyee.pk}
    assert (impayes[emise.pk].envoyee, impayes[emise.pk].anciennete_jours) == (False, 0)
    assert (impayes[envoyee.pk].envoyee, impayes[envoyee.pk].anciennete_jours) == (True, 3)


def test_anciennete_depuis_l_envoi_et_non_la_date_de_facture(creer_facture):
    """Décision D95 : facture du 20/02 envoyée le 21/03 → 10 jours au 31/03, pas 39."""
    facture = creer_facture("50.00", jours_avant(39),
                            envoyee_le=datetime(2026, 3, 21, 9, 0, tzinfo=tz.utc))
    t = tdb.calculer()
    (impaye,) = t.plus_gros_impayes
    assert impaye.facture_id == facture.pk and impaye.anciennete_jours == 10
    assert {x.code: x.montant for x in t.tranches}["moins_30"] == D("50.00")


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
    assert par_code["non_envoyee"].montant == D("0.00")
    assert par_code["moins_30"].montant == D("3.00") and par_code["moins_30"].nombre_factures == 2
    assert par_code["30_60"].montant == D("12.00") and par_code["30_60"].nombre_factures == 2
    assert par_code["plus_60"].montant == D("16.00") and par_code["plus_60"].nombre_factures == 1
    assert t.en_attente == D("31.00")
    assert [x.pourcentage for x in t.tranches] == [0, 10, 39, 52]  # arrondis à l'entier


def test_l_horloge_simulee_fait_vieillir_les_factures(creer_facture, horloge):
    creer_facture("10.00", date(2026, 3, 2))   # 29 jours au 31/03

    def montant(code):
        return {x.code: x.montant for x in tdb.calculer().tranches}[code]

    assert montant("moins_30") == D("10.00")
    horloge.instant += timedelta(days=1)       # 30 jours
    assert montant("30_60") == D("10.00")
    horloge.instant += timedelta(days=31)      # 61 jours
    assert montant("plus_60") == D("10.00")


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
    assert {x.code: x.nombre_cpam for x in t.tranches} == {"non_envoyee": 0, "moins_30": 0,
                                                          "30_60": 1, "plus_60": 0}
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


def test_accueil_facture_pas_encore_envoyee(connecte, creer_facture):
    """Décision D95 à l'écran : tranche « Pas encore envoyées », âge « pas encore envoyée »."""
    creer_facture("42.00", jours_avant(5), StatutFacture.EMISE)
    page = connecte.get("/").content.decode()
    bloc = page.split('id="titre-anciennete"', 1)[1].split("Comment ces chiffres", 1)[0]
    assert "Pas encore envoyées" in bloc and "pas encore envoyée" in bloc
    assert "42,00 €" in bloc
    assert "depuis l&#x27;envoi" in bloc or "depuis l'envoi" in bloc


# --- Bloc « Aujourd'hui » (décision D75) ---------------------------------------------------


def _bilans_du_jour(lieu, nombre, jour=AUJOURD_HUI, moment=None):
    from apps.actes import demandes as dem
    from apps.actes.models import NOM_A_IDENTIFIER, CanalDemande

    bilan, _ = Nomenclature.objects.get_or_create(
        code="BILAN-FICTIF-TDB", defaults={"libelle": "Bilan fictif", "type": "bilan"})
    demandes = [dem.creer_demande(date=jour - timedelta(days=3), canal=CanalDemande.REPONDEUR,
                                  nom_patient_libre=f"{NOM_A_IDENTIFIER} ({n} sur {nombre})",
                                  lieu=lieu, nomenclature_prevue=bilan)
                for n in range(1, nombre + 1)]
    return dem.planifier(demandes, jour, lieu, demi_journee=moment)


def test_accueil_aujourdhui_absent_sans_visite_du_jour(connecte, lieu):
    _bilans_du_jour(lieu, 2, jour=AUJOURD_HUI + timedelta(days=1))
    page = connecte.get("/").content.decode()
    assert 'id="aujourdhui"' not in page


def test_accueil_aujourdhui_lieu_moment_bilans_et_lien(connecte, lieu):
    visite = _bilans_du_jour(lieu, 3, moment="matin")
    autre = Lieu.objects.create(nom_affichage="Domicile fictif du Tableau", nom_simple="Dom",
                                type=TypeLieu.DOMICILE, km_aller_retour=D("12"))
    _bilans_du_jour(autre, 1)
    page = connecte.get("/").content.decode()
    bloc = page.split('id="aujourdhui"', 1)[1].split("</section>", 1)[0]
    assert "Aujourd&#x27;hui" in bloc or "Aujourd'hui" in bloc
    assert "Résidence fictive du Tableau" in bloc and "Matin · 3 bilans" in bloc
    assert "Domicile fictif du Tableau" in bloc and "1 bilan" in bloc
    assert f'href="/actes/journee/2026-03-31/#visite-{visite.pk}"' in bloc
    assert "Ouvrir Ma journée" in bloc
    # En haut de l'accueil : avant le tableau de bord du mois.
    assert page.index('id="aujourdhui"') < page.index('id="titre-tableau-de-bord"')
