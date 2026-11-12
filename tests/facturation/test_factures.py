"""Brouillons, émission, numérotation et figement des factures (brief §6.5, §7 Factures,
§12 lot 3) — données fictives, faux générateur de PDF."""
from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction

from apps.actes.models import Acte, NoteSeance
from apps.actes.services import enregistrer_acte, recalculer_visite
from apps.documents.models import Document
from apps.documents.stockage import ouvrir
from apps.facturation import numerotation
from apps.facturation.creances import cle_tache_facturer
from apps.facturation.models import (
    Compteur,
    ContenuFige,
    Creance,
    Debiteur,
    Facture,
    LigneFacture,
    NatureLigne,
    ParametresFacturation,
    StatutFacture,
    TypeFacture,
)
from apps.facturation.services import (
    BrouillonPerime,
    DestinataireManquant,
    apercu,
    brouillons_a_preparer,
    emettre,
    preparer_brouillons,
    rendre_html,
)
from apps.referentiels.models import ContactPatient, MesureProtection, RoleContact
from apps.socle.models import Journal, Tache

from .conftest import DATE_ACTE, D, FauxPDF

pytestmark = pytest.mark.django_db


def _brouillon(patient) -> Facture:
    (facture,) = preparer_brouillons(patient=patient)
    return facture


# --- Critères du lot 3 -------------------------------------------------------------------


def test_circuit_d_facture_du_ticket_moderateur(acte_d, utilisateur, faux_pdf):
    brouillon = _brouillon(acte_d.patient)
    assert brouillon.statut == StatutFacture.BROUILLON and brouillon.numero == ""
    assert brouillon.type == TypeFacture.TICKET_MODERATEUR
    assert brouillon.total == D("35.35")
    (ligne,) = brouillon.lignes.all()
    assert (ligne.nature, ligne.tarif, ligne.part_cpam, ligne.montant_du) == (
        NatureLigne.ACTE, D("88.37"), D("53.02"), D("35.35"))
    assert ligne.cotation == "AMO 33,99"
    assert ligne.libelle == acte_d.nomenclature.libelle

    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert facture.statut == StatutFacture.EMISE
    assert facture.numero == "2026-0001"
    assert facture.total == D("35.35")
    assert facture.date_emission == date(2026, 3, 2)
    assert facture.echeance == date(2026, 4, 1)
    reference = f"{acte_d.patient.nom.upper()} {acte_d.patient.prenom} – 2026-0001"
    assert facture.reference_paiement == reference
    cpam = Creance.objects.get(acte=acte_d, debiteur=Debiteur.CPAM)
    assert cpam.montant == D("53.02") and cpam.facture is None
    payeur = Creance.objects.get(acte=acte_d, debiteur=Debiteur.PAYEUR)
    assert payeur.facture == facture and payeur.echeance == facture.echeance


def test_circuit_f_facture_du_montant_total(acte_f, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_f.patient), utilisateur, generer_pdf=faux_pdf)
    assert facture.type == TypeFacture.TOTAL
    assert facture.total == D("88.37")
    (ligne,) = facture.lignes.all()
    assert (ligne.tarif, ligne.part_cpam, ligne.montant_du) == (D("88.37"), D("0"), D("88.37"))
    assert acte_f.demande_attestation.statut == "demandee"


def test_reference_patient_dans_le_html_de_la_facture(acte_d, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    (html,) = faux_pdf.html
    assert facture.reference_paiement in html
    assert "recopier cette référence" in html
    assert "FR76 3000 6000 0112 3456 7890 189" in html and "ABCDFRPPXXX" in html
    assert "Camille Orthofictive" in html
    assert "Pied de page fictif des factures" in html
    assert "35,35" in html and "01/04/2026" in html
    assert acte_d.patient.date_naissance.strftime("%d/%m/%Y") in html
    assert html == rendre_html(facture)  # le PDF archivé reprend l'aperçu
    for externe in ("http://", "https://", "<link", "<script", "@import"):
        assert externe not in html


def test_pdf_archive_avec_son_empreinte(acte_d, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    document = facture.document
    assert document.type == "facture" and document.patient == acte_d.patient
    assert facture.empreinte_pdf == document.empreinte
    assert ouvrir(document).read_bytes().startswith(b"%PDF-")
    entree = Journal.objects.get(action="emission_facture")
    assert entree.objet_id == facture.pk and entree.detail["numero"] == "2026-0001"
    assert acte_d.patient.nom not in str(entree.detail)


# --- Numérotation --------------------------------------------------------------------------


def _dix_actes(lieu, ancrer, creer_acte, creer_patient):
    ancrer(lieu)
    return [creer_acte(creer_patient(lieu)) for _ in range(10)]


def test_dix_emissions_dix_numeros_consecutifs(lieu, ancrer, creer_acte, creer_patient,
                                               cabinet, utilisateur, faux_pdf):
    actes = _dix_actes(lieu, ancrer, creer_acte, creer_patient)
    numeros = [emettre(_brouillon(a.patient), utilisateur, generer_pdf=faux_pdf).numero
               for a in actes]
    assert numeros == [f"2026-{n:04d}" for n in range(1, 11)]
    assert Compteur.objects.get(serie="facture").dernier_numero == 10


def test_echec_du_pdf_ne_consomme_pas_de_numero(lieu, ancrer, creer_acte, creer_patient,
                                                 cabinet, utilisateur):
    actes = _dix_actes(lieu, ancrer, creer_acte, creer_patient)
    generateur = FauxPDF(echouer_au={4})
    numeros = []
    for acte in actes:
        brouillon = _brouillon(acte.patient)
        try:
            numeros.append(emettre(brouillon, utilisateur, generer_pdf=generateur).numero)
        except RuntimeError:
            brouillon.refresh_from_db()
            assert brouillon.statut == StatutFacture.BROUILLON and brouillon.numero == ""
            assert not Acte.objects.get(pk=acte.pk).est_fige
            assert Creance.objects.get(acte=acte, debiteur=Debiteur.PAYEUR).echeance is None
            assert Tache.objects.get(cle=cle_tache_facturer(acte.pk)).ouverte
            documents = Document.objects.count()
            # Nouvel essai : le même brouillon reçoit le numéro qui n'a pas été consommé.
            numeros.append(emettre(brouillon, utilisateur, generer_pdf=generateur).numero)
            assert Document.objects.count() == documents + 1
    assert numeros == [f"2026-{n:04d}" for n in range(1, 11)]
    assert Journal.objects.filter(action="emission_facture").count() == 10


def test_numero_de_depart_et_format_lus_dans_les_parametres(acte_d, utilisateur, faux_pdf):
    parametres = ParametresFacturation.charger()
    parametres.format_numero = "F{annee}/{sequence:05d}"
    parametres.numero_depart = 137
    parametres.save()
    assert numerotation.apercu_suivant("facture") == "F2026/00137"
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    assert facture.numero == "F2026/00137"
    assert numerotation.apercu_suivant("facture") == "F2026/00138"
    # Le numéro de départ ne compte plus une fois la série commencée.
    parametres.numero_depart = 1
    parametres.save()
    assert numerotation.apercu_suivant("facture") == "F2026/00138"


def test_annee_d_emission_et_sequence_continue(lieu, ancrer, creer_acte, creer_patient,
                                               cabinet, utilisateur, faux_pdf, horloge):
    ancrer(lieu)
    premier = creer_acte(creer_patient(lieu))
    second = creer_acte(creer_patient(lieu))
    assert emettre(_brouillon(premier.patient), utilisateur, generer_pdf=faux_pdf).numero == "2026-0001"
    horloge.avancer(days=320)  # janvier 2027
    assert emettre(_brouillon(second.patient), utilisateur, generer_pdf=faux_pdf).numero == "2027-0002"


def test_numero_unique(acte_d, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    with pytest.raises(IntegrityError), transaction.atomic():
        Facture.objects.create(type=TypeFacture.TOTAL, patient=acte_d.patient,
                               numero=facture.numero, statut=StatutFacture.EMISE)


def test_format_de_numero_invalide_refuse(db):
    parametres = ParametresFacturation.charger()
    for invalide in ("{annee}", "{sequence}-{inconnue}", "{sequence"):
        parametres.format_numero = invalide
        with pytest.raises(ValidationError):
            parametres.full_clean()


@pytest.mark.django_db(transaction=True)
def test_numero_hors_transaction_refuse():
    with pytest.raises(numerotation.NumerotationHorsTransaction):
        numerotation.suivant("facture")


# --- Déplacement et regroupement ---------------------------------------------------------


def test_circuit_d_avec_deplacement_30_km(lieu, creer_acte, creer_patient, cabinet,
                                          utilisateur, faux_pdf):
    acte = creer_acte(creer_patient(lieu))
    assert acte.porte_deplacement and acte.part_payeur == D("40.30")
    facture = emettre(_brouillon(acte.patient), utilisateur, generer_pdf=faux_pdf)
    lignes = list(facture.lignes.order_by("ordre"))
    assert [l.nature for l in lignes] == [
        NatureLigne.ACTE, NatureLigne.INDEMNITE_FORFAITAIRE, NatureLigne.INDEMNITE_KILOMETRIQUE]
    acte_l, if_l, ik_l = lignes
    assert (acte_l.tarif, acte_l.part_cpam, acte_l.montant_du) == (D("88.37"), D("53.02"), D("35.35"))
    assert if_l.libelle == "Indemnité forfaitaire de déplacement (IFD)"
    assert (if_l.tarif, if_l.part_cpam, if_l.montant_du) == (D("2.50"), D("1.50"), D("1.00"))
    assert ik_l.libelle == "Indemnité kilométrique (26 km)"
    assert (ik_l.tarif, ik_l.part_cpam, ik_l.montant_du) == (D("9.88"), D("5.93"), D("3.95"))
    # Invariants au centime : lignes = part du payeur ; parts CPAM = part CPAM de l'acte.
    assert sum(l.montant_du for l in lignes) == acte.part_payeur == facture.total
    assert sum(l.part_cpam for l in lignes) == acte.part_cpam == D("60.45")
    assert Creance.objects.get(acte=acte, debiteur=Debiteur.CPAM).montant == D("60.45")


def test_circuit_f_avec_deplacement(lieu, creer_acte, creer_patient, cabinet, utilisateur,
                                    faux_pdf):
    acte = creer_acte(creer_patient(lieu), carte_vitale=False)
    facture = emettre(_brouillon(acte.patient), utilisateur, generer_pdf=faux_pdf)
    assert facture.total == D("100.75") == acte.part_payeur
    assert all(l.part_cpam == 0 for l in facture.lignes.all())


@pytest.mark.parametrize("km", ["0", "4", "4.5", "31", "77"])
def test_invariant_au_centime_quel_que_soit_le_km(creer_lieu, creer_acte, creer_patient, km):
    acte = creer_acte(creer_patient(creer_lieu(km=D(km))))
    brouillon = _brouillon(acte.patient)
    lignes = list(brouillon.lignes.all())
    assert sum(l.montant_du for l in lignes) == acte.part_payeur == brouillon.total
    assert sum(l.part_cpam for l in lignes) == acte.part_cpam
    assert all(l.tarif == l.part_cpam + l.montant_du for l in lignes)


def test_regroupement_de_deux_actes_du_meme_patient(lieu, ancrer, creer_acte, creer_patient,
                                                     cabinet, utilisateur, faux_pdf):
    parametres = ParametresFacturation.charger()
    parametres.regroupement_jours = 7
    parametres.save()
    patient = creer_patient(lieu)
    ancrer(lieu, DATE_ACTE)
    ancrer(lieu, DATE_ACTE + timedelta(days=5))
    ancrer(lieu, DATE_ACTE + timedelta(days=9))
    a1 = creer_acte(patient)
    a2 = creer_acte(patient, date=DATE_ACTE + timedelta(days=5))
    a3 = creer_acte(patient, date=DATE_ACTE + timedelta(days=9))  # hors fenêtre
    premiere, seconde = preparer_brouillons(patient=patient)
    assert [l.acte_id for l in premiere.lignes.order_by("ordre")] == [a1.pk, a2.pk]
    assert premiere.total == D("70.70")
    assert [l.acte_id for l in seconde.lignes.all()] == [a3.pk]
    facture = emettre(premiere, utilisateur, generer_pdf=faux_pdf)
    assert facture.total == D("70.70")


def test_sans_regroupement_une_facture_par_jour(lieu, ancrer, creer_acte, creer_patient, cabinet):
    patient = creer_patient(lieu)
    ancrer(lieu, DATE_ACTE)
    ancrer(lieu, DATE_ACTE + timedelta(days=1))
    creer_acte(patient)
    creer_acte(patient, date=DATE_ACTE + timedelta(days=1))
    assert len(preparer_brouillons(patient=patient)) == 2


def test_jamais_deux_types_sur_une_facture(lieu, ancrer, creer_acte, creer_patient, cabinet):
    parametres = ParametresFacturation.charger()
    parametres.regroupement_jours = 30
    parametres.save()
    patient = creer_patient(lieu)
    ancrer(lieu, DATE_ACTE)
    ancrer(lieu, DATE_ACTE + timedelta(days=2))
    creer_acte(patient)
    creer_acte(patient, date=DATE_ACTE + timedelta(days=2), carte_vitale=False)
    brouillons = preparer_brouillons(patient=patient)
    assert sorted(f.type for f in brouillons) == [TypeFacture.TICKET_MODERATEUR, TypeFacture.TOTAL]


def test_preparer_brouillons_idempotent(acte_d, acte_f):
    premiers = preparer_brouillons()
    lignes = LigneFacture.objects.count()
    seconds = preparer_brouillons()
    assert [f.pk for f in seconds] == [f.pk for f in premiers]
    assert Facture.objects.count() == len(premiers) == 2
    assert LigneFacture.objects.count() == lignes


def test_nouvel_acte_refait_le_brouillon_du_groupe(lieu, ancrer, creer_acte, creer_patient,
                                                    cabinet):
    parametres = ParametresFacturation.charger()
    parametres.regroupement_jours = 7
    parametres.save()
    patient = creer_patient(lieu)
    ancrer(lieu, DATE_ACTE)
    ancrer(lieu, DATE_ACTE + timedelta(days=3))
    creer_acte(patient)
    (ancien,) = preparer_brouillons(patient=patient)
    creer_acte(patient, date=DATE_ACTE + timedelta(days=3))
    (nouveau,) = preparer_brouillons(patient=patient)
    ancien.refresh_from_db()
    assert ancien.statut == StatutFacture.ANNULEE and ancien.numero == ""
    assert nouveau.total == D("70.70")


def test_brouillons_a_preparer_selon_la_periode(lieu, ancrer, creer_acte, creer_patient, cabinet):
    parametres = ParametresFacturation.charger()
    parametres.regroupement_jours = 7
    parametres.save()
    ancrer(lieu)
    creer_acte(creer_patient(lieu))
    assert brouillons_a_preparer(DATE_ACTE + timedelta(days=6)) == []
    assert len(brouillons_a_preparer(DATE_ACTE + timedelta(days=7))) == 1


def test_apercu_d_un_brouillon_sans_numero(acte_d):
    contenu = apercu(_brouillon(acte_d.patient))
    assert contenu["est_brouillon"] and contenu["numero"] is None
    assert contenu["reference_paiement"] is None
    assert contenu["total"] == D("35.35")
    assert contenu["destinataire"]["nom"].endswith(acte_d.patient.destinataire_facture().nom.upper())
    assert contenu["lignes"][0]["cotation"] == "AMO 33,99"
    assert Compteur.objects.count() == 0  # l'aperçu ne réserve aucun numéro


# --- Facture figée -------------------------------------------------------------------------


def test_facture_emise_figee(acte_d, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    for champ, valeur in (("total", D("1.00")), ("numero", "2026-9999"),
                          ("echeance", date(2027, 1, 1)), ("destinataire_nom", "Autre")):
        copie = Facture.objects.get(pk=facture.pk)
        setattr(copie, champ, valeur)
        with pytest.raises(ContenuFige):
            copie.save()
    with pytest.raises(ContenuFige):
        Facture.objects.filter(pk=facture.pk).update(total=D("1.00"))
    ligne = facture.lignes.get()
    ligne.montant_du = D("1.00")
    with pytest.raises(ContenuFige):
        ligne.save()
    with pytest.raises(ContenuFige):
        LigneFacture.objects.create(facture=facture, ordre=2, nature=NatureLigne.ACTE,
                                    date_acte=DATE_ACTE, libelle="ajout", tarif=D("1"),
                                    montant_du=D("1"))
    with pytest.raises(ContenuFige):
        LigneFacture.objects.filter(facture=facture).update(montant_du=D("0"))
    # Le suivi évolue encore.
    facture.statut = StatutFacture.ENVOYEE
    facture.save()


def test_actes_figes_a_l_emission_et_non_recalcules(acte_d, lieu, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    acte = Acte.objects.get(pk=acte_d.pk)
    assert acte.est_fige
    assert not Tache.objects.get(cle=cle_tache_facturer(acte.pk)).ouverte
    lieu.km_aller_retour = D("80")
    lieu.save()
    acte.carte_vitale = False
    acte.save()
    recalculer_visite(acte.visite)
    acte.refresh_from_db()
    assert (acte.circuit, acte.part_payeur) == ("D", D("35.35"))
    assert Creance.objects.get(acte=acte, debiteur=Debiteur.PAYEUR).facture == facture
    assert preparer_brouillons(patient=acte.patient) == []


def test_brouillon_perime_refuse_a_l_emission(acte_d, utilisateur, faux_pdf):
    brouillon = _brouillon(acte_d.patient)
    # Modification hors signal (mise à jour en masse) : le brouillon ne suit plus l'acte.
    Acte.objects.filter(pk=acte_d.pk).update(prescripteur=acte_d.patient.destinataire_facture())
    with pytest.raises(BrouillonPerime):
        emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert Compteur.objects.filter(dernier_numero__gt=0).count() == 0


# --- Destinataire --------------------------------------------------------------------------


def test_sous_mesure_de_protection_la_facture_va_au_representant_legal(
        lieu, ancrer, creer_acte, creer_patient, creer_contact, cabinet, utilisateur, faux_pdf):
    ancrer(lieu)
    patient = creer_patient(lieu, mesure_protection=MesureProtection.TUTELLE)
    tuteur = creer_contact(type="tuteur_curateur")
    ContactPatient.objects.create(patient=patient, contact=tuteur,
                                  role=RoleContact.REPRESENTANT_LEGAL)
    creer_acte(patient)
    facture = emettre(_brouillon(patient), utilisateur, generer_pdf=faux_pdf)
    assert facture.destinataire == tuteur
    assert tuteur.nom.upper() in facture.destinataire_nom
    assert "allée des Essais" in facture.destinataire_adresse


def test_sans_destinataire_l_emission_est_refusee(lieu, ancrer, creer_acte, creer_patient,
                                                  cabinet, utilisateur, faux_pdf):
    ancrer(lieu)
    patient = creer_patient(lieu, payeur=None)
    creer_acte(patient)
    brouillon = _brouillon(patient)
    assert brouillon.destinataire is None
    with pytest.raises(DestinataireManquant):
        emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    brouillon.refresh_from_db()
    assert brouillon.statut == StatutFacture.BROUILLON and brouillon.numero == ""
    assert Compteur.objects.filter(dernier_numero__gt=0).count() == 0
    assert faux_pdf.appels == 0


def test_payeur_renseigne_ensuite_refait_le_brouillon(lieu, ancrer, creer_acte, creer_patient,
                                                      creer_contact, cabinet, utilisateur,
                                                      faux_pdf):
    ancrer(lieu)
    patient = creer_patient(lieu, payeur=None)
    creer_acte(patient)
    ancien = _brouillon(patient)
    payeur = creer_contact()
    ContactPatient.objects.create(patient=patient, contact=payeur, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    nouveau = _brouillon(patient)
    assert nouveau.pk != ancien.pk and nouveau.destinataire == payeur
    assert emettre(nouveau, utilisateur, generer_pdf=faux_pdf).numero == "2026-0001"


# --- Confidentialité et suppression ----------------------------------------------------------


def test_aucune_note_de_seance_sur_la_facture(acte_d, utilisateur, faux_pdf):
    secret = "Observation confidentielle fictive 4242"
    NoteSeance.objects.create(acte=acte_d, texte=secret)
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    assert all(secret not in str(v) for l in facture.lignes.values() for v in l.values())
    assert secret not in faux_pdf.html[0]
    assert secret not in str(apercu(facture))


def test_suppression_refusee_partout(acte_d, utilisateur, faux_pdf):
    facture = emettre(_brouillon(acte_d.patient), utilisateur, generer_pdf=faux_pdf)
    for objet in (facture, facture.lignes.first(), ParametresFacturation.charger(),
                  Compteur.objects.first()):
        with pytest.raises(ValidationError):
            objet.delete()
    for modele in (Facture, LigneFacture, Compteur, ParametresFacturation):
        with pytest.raises(ValidationError):
            modele.objects.all().delete()


def test_migrations_a_jour(db):
    call_command("makemigrations", "facturation", "--check", "--dry-run", verbosity=0)


def test_enregistrer_acte_reste_compatible(acte_d):
    """Un acte réenregistré sans changement ne touche ni créances ni tâches."""
    avant = list(Creance.objects.values())
    enregistrer_acte(Acte.objects.get(pk=acte_d.pk))
    assert list(Creance.objects.values()) == avant


# --- Vrai PDF ------------------------------------------------------------------------------

from apps.documents.navigateur import trouver_navigateur  # noqa: E402


@pytest.mark.navigateur
@pytest.mark.skipif(trouver_navigateur() is None, reason="aucun navigateur Edge ou Chrome installé")
def test_vrai_pdf_de_facture(lieu, creer_acte, creer_patient, cabinet, utilisateur):
    import re

    acte = creer_acte(creer_patient(lieu))
    facture = emettre(_brouillon(acte.patient), utilisateur)  # générateur par défaut : Edge
    contenu = ouvrir(facture.document).read_bytes()
    assert contenu.startswith(b"%PDF-") and b"%%EOF" in contenu[-1024:]
    assert len(re.findall(rb"/Type\s*/Page[^s]", contenu)) == 1
    assert re.search(rb"/MediaBox\s*\[0 0 59[45](\.\d+)? 84[12](\.\d+)?\]", contenu)
