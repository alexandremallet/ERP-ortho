"""Factures d'établissement (brief §6.8, §7 circuits A et B, « Déplacement » règle 5,
« Factures », « Référence de paiement » règle 3, §12 lot 6) — données fictives, faux
générateur de PDF, envois en simulation.

Montants attendus écrits en dur à partir de la grille FNO au 23/02/2026 : bilan 33,99
× 2,60 = 88,37 € ; renouvellement 23,79 × 2,60 = 61,85 € ; IFD 2,50 € ; IK pour un lieu
à 30 km aller-retour = (30 − 4) × 0,38 = 9,88 € ; déplacement d'une visite = 12,38 €.
"""
import os
import re
import tempfile
from datetime import date, datetime, timezone as tz
from pathlib import Path

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.actes.models import Acte, NoteSeance, Realisation, TypeActe
from apps.documents.models import Envoi, StatutEnvoi
from apps.documents.navigateur import trouver_navigateur
from apps.documents.stockage import ouvrir
from apps.facturation import etablissements as etab
from apps.facturation.creances import cle_tache_facturer, synchroniser_creances
from apps.facturation.models import (
    Compteur,
    ContenuFige,
    Creance,
    Debiteur,
    Facture,
    LigneFacture,
    NatureLigne,
    StatutCreance,
    StatutFacture,
    TypeFacture,
)
from apps.facturation.services import (
    BrouillonPerime,
    emettre,
    annuler_facture,
    envoyer,
    preparer_brouillons,
    preparer_envoi,
    rendre_html,
)
from apps.paiements import rapprochement
from apps.paiements.models import LigneReleve
from apps.paiements.releves import importer_releve
from apps.referentiels.models import EntiteFacturation, ModeFacturation
from apps.socle.models import Journal, Tache

from .conftest import D, acte_sans_rattachement

pytestmark = pytest.mark.django_db

MARS = (date(2026, 3, 1), date(2026, 3, 31))
BILAN = D("88.37")
RENOUVELLEMENT = D("61.85")
IFD = D("2.50")
IK_30_KM = D("9.88")
DEPLACEMENT = IFD + IK_30_KM  # 12,38 €
SECRET = "Observation confidentielle fictive 7373"


@pytest.fixture(autouse=True)
def avril(horloge):
    """On facture en avril le mois de mars (mois précédent par défaut)."""
    horloge.instant = datetime(2026, 4, 2, 9, 0, tzinfo=tz.utc)
    return horloge


@pytest.fixture
def site(creer_lieu, cabinet):
    """Site fictif EHPAD + SMR, facture mensuelle, 30 km aller-retour."""
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL, km=D("30"))
    lieu.adresse_ligne1 = "2 avenue des Essais"
    lieu.ville = "Villefictive"
    lieu.email_facturation = "compta-site@exemple.invalid"
    lieu.save()
    ehpad = EntiteFacturation.objects.create(
        lieu=lieu, nom="EHPAD Les Tilleuls Fictifs", email_facturation="compta-ehpad@exemple.invalid",
        adresse_ligne1="2 avenue des Essais", code_postal="00000", ville="Villefictive")
    smr = EntiteFacturation.objects.create(
        lieu=lieu, nom="SMR Les Tilleuls Fictifs", email_facturation="compta-smr@exemple.invalid")
    return lieu, ehpad, smr


def _resident(creer_patient, lieu, entite=None):
    return creer_patient(lieu, payeur=None, entite_facturation=entite)


def _bilan(creer_acte, patient, jour, **kwargs):
    return creer_acte(patient, date=jour, carte_vitale=False, **kwargs)


def _renouvellement(creer_acte, patient, jour, **kwargs):
    return creer_acte(patient, date=jour, carte_vitale=False,
                      type=TypeActe.BILAN_RENOUVELLEMENT, **kwargs)


@pytest.fixture
def mois_fictif(site, creer_patient, creer_acte):
    """Mars 2026 sur le site EHPAD + SMR : trois dates de visite, des résidents des deux
    entités, plusieurs actes le même jour, un acte annulé, un acte hors période."""
    lieu, ehpad, smr = site
    e1, e2, e3 = (_resident(creer_patient, lieu, ehpad) for _ in range(3))
    s1, s2 = (_resident(creer_patient, lieu, smr) for _ in range(2))
    actes = {
        # 27/02 : hors période.
        "hors_periode": _bilan(creer_acte, s1, date(2026, 2, 27)),
        # 03/03 : le premier acte saisi (EHPAD) porte le déplacement.
        "e1_0303": _bilan(creer_acte, e1, date(2026, 3, 3)),
        "s1_0303": _bilan(creer_acte, s1, date(2026, 3, 3)),
        "e2_0303": _renouvellement(creer_acte, e2, date(2026, 3, 3)),
        # 10/03 : un acte annulé saisi en premier ; le déplacement passe au SMR.
        "annule_1003": _bilan(creer_acte, e1, date(2026, 3, 10), realisation=Realisation.ANNULE),
        "s2_1003": _bilan(creer_acte, s2, date(2026, 3, 10)),
        "e3_1003": _bilan(creer_acte, e3, date(2026, 3, 10)),
        # 24/03 : un seul acte, qui porte le déplacement.
        "e3_2403": _renouvellement(creer_acte, e3, date(2026, 3, 24)),
    }
    actes = {k: Acte.objects.get(pk=a.pk) for k, a in actes.items()}
    porteurs = {k for k, a in actes.items() if a.porte_deplacement}
    assert porteurs == {"hors_periode", "e1_0303", "s2_1003", "e3_2403"}
    assert all(a.circuit == "B" for k, a in actes.items() if k != "annule_1003")
    return lieu, ehpad, smr, actes


# --- Créances d'établissement ------------------------------------------------------------


def test_circuit_b_cree_une_creance_etablissement(mois_fictif):
    *_, actes = mois_fictif
    porteur = actes["e1_0303"]
    (creance,) = Creance.objects.filter(acte=porteur)
    assert creance.debiteur == Debiteur.ETABLISSEMENT
    assert creance.montant == porteur.part_etablissement == BILAN + DEPLACEMENT
    assert creance.payeur is None and creance.facture is None
    assert Creance.objects.get(acte=actes["e2_0303"]).montant == RENOUVELLEMENT
    assert not Creance.objects.filter(acte=actes["annule_1003"]).exists()
    assert Tache.objects.get(cle=cle_tache_facturer(porteur.pk)).ouverte


def test_creance_etablissement_idempotente_et_suit_l_acte(mois_fictif):
    *_, actes = mois_fictif
    acte = actes["s1_0303"]
    avant = list(Creance.objects.filter(acte=acte).values())
    synchroniser_creances(acte)
    synchroniser_creances(acte)
    assert list(Creance.objects.filter(acte=acte).values()) == avant
    # Annulé avant facturation : la créance est annulée.
    acte.realisation = Realisation.ANNULE
    acte.save()
    from apps.actes.services import recalculer_visite

    recalculer_visite(acte.visite)
    assert Creance.objects.get(acte=acte).statut == StatutCreance.ANNULEE


def test_lieu_passe_a_l_assurance_maladie_creance_annulee(creer_lieu, creer_patient,
                                                         creer_acte, cabinet):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    acte = _bilan(creer_acte, _resident(creer_patient, lieu), date(2026, 3, 3))
    assert Creance.objects.get(acte=acte).debiteur == Debiteur.ETABLISSEMENT
    lieu.mode_facturation = ModeFacturation.ASSURANCE_MALADIE
    lieu.save()
    from apps.actes.services import recalculer_visite

    recalculer_visite(acte.visite)
    etats = dict(Creance.objects.filter(acte=acte).values_list("debiteur", "statut"))
    assert etats[Debiteur.ETABLISSEMENT] == StatutCreance.ANNULEE


# --- Critère du lot 6 ---------------------------------------------------------------------


def test_critere_mois_ehpad_et_smr_deux_factures_aux_totaux_exacts(mois_fictif):
    lieu, ehpad, smr, actes = mois_fictif
    factures = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert len(factures) == 2
    par_entite = {f.entite_id: f for f in factures}
    assert set(par_entite) == {ehpad.pk, smr.pk}
    for facture in factures:
        assert facture.type == TypeFacture.ETABLISSEMENT
        assert facture.patient is None and facture.lieu == lieu
        assert (facture.periode_debut, facture.periode_fin) == MARS

    # Calcul indépendant, acte par acte.
    total_ehpad = (
        (BILAN + DEPLACEMENT)        # 03/03 E1, porte le déplacement
        + RENOUVELLEMENT             # 03/03 E2
        + BILAN                      # 10/03 E3 (le déplacement est au SMR)
        + (RENOUVELLEMENT + DEPLACEMENT)  # 24/03 E3, seul acte du jour
    )
    total_smr = BILAN + (BILAN + DEPLACEMENT)  # 03/03 S1 ; 10/03 S2, porte le déplacement
    assert total_ehpad == D("325.20") and total_smr == D("189.12")
    assert par_entite[ehpad.pk].total == total_ehpad
    assert par_entite[smr.pk].total == total_smr

    # Invariants : total = somme des lignes = somme des part_etablissement de la période.
    periode = Acte.objects.filter(visite__lieu=lieu, date__range=MARS,
                                  realisation=Realisation.REALISE)
    assert periode.count() == 6
    attendu = sum((a.part_etablissement for a in periode), D("0"))
    assert total_ehpad + total_smr == attendu == D("514.32")
    for facture in factures:
        assert sum((l.montant_du for l in facture.lignes.all()), D("0")) == facture.total
        assert facture.lignes.filter(nature=NatureLigne.ACTE).count() == facture.creances.count()

    # Ni l'acte annulé ni l'acte hors période.
    facturees = set(Creance.objects.filter(facture__in=factures).values_list("acte_id", flat=True))
    assert actes["annule_1003"].pk not in facturees
    assert actes["hors_periode"].pk not in facturees
    assert len(facturees) == 6


def test_un_seul_deplacement_par_date_de_visite(mois_fictif):
    lieu, ehpad, smr, _actes = mois_fictif
    factures = etab.preparer_brouillons_etablissement(lieu, *MARS)
    forfaits = LigneFacture.objects.filter(facture__in=factures,
                                           nature=NatureLigne.INDEMNITE_FORFAITAIRE)
    kilometres = LigneFacture.objects.filter(facture__in=factures,
                                             nature=NatureLigne.INDEMNITE_KILOMETRIQUE)
    dates = [date(2026, 3, 3), date(2026, 3, 10), date(2026, 3, 24)]
    assert sorted(forfaits.values_list("date_acte", flat=True)) == dates
    assert sorted(kilometres.values_list("date_acte", flat=True)) == dates
    assert {l.montant_du for l in forfaits} == {IFD}
    assert {l.montant_du for l in kilometres} == {IK_30_KM}
    # Le 10/03, le déplacement suit l'acte porteur (SMR) : rien sur la facture de l'EHPAD.
    ehpad_facture = next(f for f in factures if f.entite_id == ehpad.pk)
    assert not ehpad_facture.lignes.filter(date_acte=date(2026, 3, 10)).exclude(
        nature=NatureLigne.ACTE).exists()
    rangees = etab.rangees(ehpad_facture)
    assert [r["date"] for r in rangees] == ["03/03/2026", "03/03/2026", "10/03/2026", "24/03/2026"]
    assert sum(1 for r in rangees if r["if"] is not None) == 2


def test_lieu_par_patient_une_facture_par_patient(creer_lieu, creer_patient, creer_acte, cabinet):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT, km=D("30"))
    p1, p2 = _resident(creer_patient, lieu), _resident(creer_patient, lieu)
    _bilan(creer_acte, p1, date(2026, 3, 3))           # porte le déplacement du 03/03
    _bilan(creer_acte, p2, date(2026, 3, 3))
    _renouvellement(creer_acte, p1, date(2026, 3, 17))  # porte le déplacement du 17/03
    factures = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert len(factures) == 2
    par_patient = {f.patient_id: f for f in factures}
    assert par_patient[p1.pk].total == (BILAN + DEPLACEMENT) + (RENOUVELLEMENT + DEPLACEMENT)
    assert par_patient[p1.pk].lignes.filter(nature=NatureLigne.ACTE).count() == 2
    assert par_patient[p2.pk].total == BILAN
    assert all(f.entite_id is None for f in factures)
    assert {l.resident for l in par_patient[p1.pk].lignes.all()} == {p1.reference}


def test_patient_non_rattache_hors_facture_et_tache(site, creer_patient, creer_acte):
    lieu, ehpad, _smr = site
    rattache = _resident(creer_patient, lieu, ehpad)
    orphelin = _resident(creer_patient, lieu)
    _bilan(creer_acte, rattache, date(2026, 3, 3))
    acte = acte_sans_rattachement(creer_acte, orphelin, date=date(2026, 3, 3),
                                  carte_vitale=False)
    assert etab.est_a_rattacher(acte) and etab.entite_de(acte) is None
    cle = etab.cle_tache_rattachement(lieu.pk, orphelin.pk)
    tache = Tache.objects.get(cle=cle)
    assert tache.ouverte and orphelin.nom not in tache.libelle
    assert tache.url_cible == reverse("referentiels:patient", args=[orphelin.pk])

    (facture,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert facture.entite == ehpad
    assert not Creance.objects.filter(acte=acte, facture__isnull=False).exists()
    groupes, a_rattacher = etab.resume_a_facturer(lieu, *MARS)
    assert [l["acte"].pk for l in a_rattacher] == [acte.pk]

    # Rattaché : la préparation suivante le facture et clôt la tâche.
    orphelin.entite_facturation = ehpad
    orphelin.save()
    (facture,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert facture.total == BILAN + DEPLACEMENT + BILAN
    assert not Tache.objects.get(pk=tache.pk).ouverte


def test_lieu_sans_entite_une_seule_facture_au_nom_du_lieu(creer_lieu, creer_patient,
                                                          creer_acte, cabinet):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL, km=D("30"))
    for jour in (date(2026, 3, 3), date(2026, 3, 3), date(2026, 3, 12)):
        _bilan(creer_acte, _resident(creer_patient, lieu), jour)
    (facture,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert facture.entite is None and facture.patient is None
    assert facture.nom_affiche == lieu.nom_affichage
    assert facture.total == 3 * BILAN + 2 * DEPLACEMENT


def test_lieu_a_une_seule_entite_la_recoit(creer_lieu, creer_patient, creer_acte, cabinet):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    unique = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD unique fictif")
    acte = _bilan(creer_acte, _resident(creer_patient, lieu), date(2026, 3, 3))
    assert etab.entite_de(acte) == unique and not etab.est_a_rattacher(acte)
    (facture,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert facture.entite == unique


# --- Idempotence ------------------------------------------------------------------------------


def test_preparation_idempotente(mois_fictif, creer_patient, creer_acte):
    lieu, ehpad, _smr, _actes = mois_fictif
    premiers = etab.preparer_brouillons_etablissement(lieu, *MARS)
    lignes = list(LigneFacture.objects.values())
    seconds = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert [f.pk for f in seconds] == [f.pk for f in premiers]
    assert list(LigneFacture.objects.values()) == lignes
    assert Facture.objects.count() == 2

    # Un acte ajouté rend faux le brouillon de son entité seulement.
    _bilan(creer_acte, _resident(creer_patient, lieu, ehpad), date(2026, 3, 24))
    troisiemes = etab.preparer_brouillons_etablissement(lieu, *MARS)
    ancien_ehpad = next(f for f in premiers if f.entite_id == ehpad.pk)
    ancien_ehpad.refresh_from_db()
    assert ancien_ehpad.statut == StatutFacture.ANNULEE and ancien_ehpad.numero == ""
    nouveau = next(f for f in troisiemes if f.entite_id == ehpad.pk)
    assert nouveau.total == D("325.20") + BILAN
    garde = next(f for f in troisiemes if f.entite_id != ehpad.pk)
    assert garde.pk in {f.pk for f in premiers}


def test_preparation_des_factures_patients_ne_touche_pas_l_etablissement(mois_fictif):
    lieu, *_ = mois_fictif
    factures = etab.preparer_brouillons_etablissement(lieu, *MARS)
    assert preparer_brouillons() == []
    for facture in factures:
        facture.refresh_from_db()
        assert facture.statut == StatutFacture.BROUILLON


# --- Émission et avoir ---------------------------------------------------------------------


def test_emission_numero_de_la_serie_commune_sans_trou(mois_fictif, acte_d, utilisateur,
                                                       faux_pdf):
    lieu, *_ = mois_fictif
    (patient,) = preparer_brouillons(patient=acte_d.patient)
    numeros = [emettre(patient, utilisateur, generer_pdf=faux_pdf).numero]
    for brouillon in etab.preparer_brouillons_etablissement(lieu, *MARS):
        numeros.append(emettre(brouillon, utilisateur, generer_pdf=faux_pdf).numero)
    assert numeros == ["2026-0001", "2026-0002", "2026-0003"]
    assert Compteur.objects.get(serie="facture").dernier_numero == 3


def test_emission_fige_la_facture_et_les_actes(mois_fictif, utilisateur, faux_pdf):
    lieu, ehpad, _smr, actes = mois_fictif
    brouillon = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                     if f.entite_id == ehpad.pk)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert facture.statut == StatutFacture.EMISE
    assert facture.reference_paiement == facture.numero  # facture mensuelle
    assert facture.destinataire_nom == ehpad.nom
    assert facture.destinataire_email == ehpad.email_facturation
    assert facture.echeance == date(2026, 5, 2)
    ids = list(facture.creances.values_list("acte_id", flat=True))
    assert all(Acte.objects.get(pk=i).est_fige for i in ids)
    assert not any(Tache.objects.get(cle=cle_tache_facturer(i)).ouverte for i in ids)
    assert all(c.echeance == facture.echeance for c in facture.creances.all())
    # PDF rangé dans le dossier du lieu, sans patient.
    document = facture.document
    assert document.patient is None and document.lieu == lieu
    assert document.chemin_relatif.split("/")[1] == "facture"
    # Figée.
    facture.total = D("1.00")
    with pytest.raises(ContenuFige):
        facture.save()
    ligne = facture.lignes.first()
    with pytest.raises(ContenuFige):
        ligne.save()
    # Plus de nouvelle préparation pour ces actes.
    assert all(f.entite_id != ehpad.pk
               for f in etab.preparer_brouillons_etablissement(lieu, *MARS))


def test_emission_refusee_si_le_brouillon_est_perime(mois_fictif, utilisateur, faux_pdf):
    lieu, ehpad, smr, actes = mois_fictif
    brouillon = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                     if f.entite_id == ehpad.pk)
    patient = actes["e2_0303"].patient
    patient.entite_facturation = smr
    patient.save()
    with pytest.raises(BrouillonPerime):
        emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    brouillon.refresh_from_db()
    assert brouillon.numero == "" and not Compteur.objects.filter(dernier_numero__gt=0).exists()


def test_facture_par_patient_reference_nom_prenom_et_numero(creer_lieu, creer_patient,
                                                            creer_acte, cabinet, utilisateur,
                                                            faux_pdf):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    patient = _resident(creer_patient, lieu)
    _bilan(creer_acte, patient, date(2026, 3, 3))
    (brouillon,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert facture.reference_paiement == f"{patient.nom.upper()} {patient.prenom} – 2026-0001"


def test_annulation_defige_et_refacture_sous_un_nouveau_numero(mois_fictif, utilisateur,
                                                               faux_pdf):
    """Décision D30 : une facture d'établissement fausse s'annule (sans avoir) et se refait."""
    lieu, ehpad, _smr, _actes = mois_fictif
    brouillon = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                     if f.entite_id == ehpad.pk)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    numero = facture.numero
    ids = list(facture.creances.values_list("acte_id", flat=True))
    appels = faux_pdf.appels
    annuler_facture(facture, "Erreur de période (fictif)", utilisateur)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ANNULEE and facture.total == D("325.20")
    assert facture.numero == numero and faux_pdf.appels == appels
    assert not facture.avoirs.exists()
    assert not any(Acte.objects.get(pk=i).est_fige for i in ids)
    assert all(c.statut == StatutCreance.ANNULEE for c in facture.creances.all())
    # Les actes se refacturent : de nouvelles créances, un nouveau brouillon du même total.
    refaite = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                   if f.entite_id == ehpad.pk)
    assert refaite.pk != facture.pk and refaite.total == D("325.20")
    refaite = emettre(refaite, utilisateur, generer_pdf=faux_pdf)
    assert refaite.numero != numero and refaite.numero > numero


# --- Contenu du PDF -----------------------------------------------------------------------------


def test_pdf_sans_donnee_clinique_ni_colonnes_de_l_ancien_modele(mois_fictif, utilisateur,
                                                                faux_pdf):
    lieu, ehpad, _smr, actes = mois_fictif
    NoteSeance.objects.create(acte=actes["e1_0303"], texte=SECRET)
    brouillon = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                     if f.entite_id == ehpad.pk)
    apercu = rendre_html(brouillon)
    assert "BROUILLON" in apercu and "attribué à l'émission" in apercu
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    (html,) = faux_pdf.html
    assert html == rendre_html(facture)
    for attendu in ("EHPAD Les Tilleuls Fictifs", "2026-0001", "du 01/03/2026 au 31/03/2026",
                    "NOM RÉSIDENT / PATIENT", "TYPE DE PRESTATION", "COTATION NGAP",
                    "MONTANT TOTAL À PAYER", "325,20", "1 AMO 33,99 + 1 IFD + 1 IK 26",
                    "1 AMO 23,79", "Bilan (renouvellement)", "30 jours", "02/05/2026", "FR76 3000 6000 0112 3456 7890 189",
                    "Camille ORTHOFICTIVE", "Pied de page fictif des factures",
                    "indiquer le numéro de facture"):
        assert attendu in html, attendu
    assert actes["e1_0303"].patient.reference in html
    assert actes["s1_0303"].patient.reference not in html  # résident du SMR
    for interdit in (SECRET, "Part Sécurité sociale", "part mutuelle", "Passage Vitale",
                     "Prescripteur", "né(e) le"):
        assert interdit.lower() not in html.lower(), interdit
    for externe in ("http://", "https://", "<link", "<script", "@import"):
        assert externe not in html


# --- Envoi -----------------------------------------------------------------------------------------


@pytest.fixture
def facture_ehpad(mois_fictif, utilisateur, faux_pdf):
    lieu, ehpad, _smr, _actes = mois_fictif
    brouillon = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                     if f.entite_id == ehpad.pk)
    return emettre(brouillon, utilisateur, generer_pdf=faux_pdf)


def _boite(donnees):
    dossier = donnees / "simulation" / "boite_envoi"
    return sorted(dossier.glob("*")) if dossier.exists() else []


def test_envoi_a_l_adresse_de_l_entite_apres_confirmation(facture_ehpad, utilisateur, donnees):
    envoi = preparer_envoi(facture_ehpad)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    assert envoi.adresse == "compta-ehpad@exemple.invalid" and envoi.destinataire is None
    assert facture_ehpad.numero in envoi.objet and facture_ehpad.numero in envoi.corps
    assert "325,20" in envoi.corps and "02/05/2026" in envoi.corps
    assert "FR76 3000 6000 0112 3456 7890 189" in envoi.corps
    assert list(envoi.pieces.all()) == [facture_ehpad.document]
    assert preparer_envoi(facture_ehpad).pk == envoi.pk  # pas de doublon
    assert _boite(donnees) == []  # rien n'est parti sans confirmation
    facture_ehpad.refresh_from_db()
    assert facture_ehpad.statut == StatutFacture.EMISE

    facture = envoyer(facture_ehpad, envoi, utilisateur)
    assert facture.statut == StatutFacture.ENVOYEE
    assert len(_boite(donnees)) >= 1


def test_envoi_a_l_adresse_du_lieu_a_defaut_de_l_entite(facture_ehpad, mois_fictif):
    _lieu, ehpad, *_ = mois_fictif
    ehpad.email_facturation = ""
    ehpad.save()
    envoi = preparer_envoi(facture_ehpad)
    assert envoi.adresse == "compta-site@exemple.invalid"


def test_copie_figee_de_l_adresse_a_defaut_d_adresse_actuelle(facture_ehpad, mois_fictif):
    lieu, ehpad, *_ = mois_fictif
    ehpad.email_facturation = ""
    ehpad.save()
    lieu.email_facturation = ""
    lieu.save()
    facture_ehpad.refresh_from_db()
    assert preparer_envoi(facture_ehpad).adresse == "compta-ehpad@exemple.invalid"
    # La copie figée ne se modifie plus.
    facture_ehpad.destinataire_email = ""
    with pytest.raises(ContenuFige):
        facture_ehpad.save()


def test_aucune_adresse_tache_coordonnees(creer_lieu, creer_patient, creer_acte, cabinet,
                                          utilisateur, faux_pdf):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    _bilan(creer_acte, _resident(creer_patient, lieu), date(2026, 3, 3))
    (brouillon,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert preparer_envoi(facture) is None
    tache = Tache.objects.get(cle=f"coordonnees:facturation:lieu:{lieu.pk}")
    assert tache.type == Tache.Type.COORDONNEES_MANQUANTES and tache.ouverte
    assert not Envoi.objects.filter(objet_id=facture.pk).exists()
    # L'adresse obtenue débloque l'envoi et clôt la tâche.
    lieu.email_facturation = "compta-lieu@exemple.invalid"
    lieu.save()
    envoi = preparer_envoi(facture)
    assert envoi.adresse == "compta-lieu@exemple.invalid"
    assert not Tache.objects.get(pk=tache.pk).ouverte


def test_destinataire_relance(facture_ehpad):
    assert etab.destinataire_relance(facture_ehpad) == (
        "EHPAD Les Tilleuls Fictifs", "compta-ehpad@exemple.invalid")


# --- Paiement par apps.paiements --------------------------------------------------------------------


def _ofx(transactions) -> str:
    blocs = "".join(
        "<STMTTRN>\n<TRNTYPE>CREDIT\n"
        f"<DTPOSTED>{jour:%Y%m%d}\n<TRNAMT>{montant}\n<FITID>{fitid}\n<NAME>{libelle}\n"
        "</STMTTRN>\n"
        for jour, montant, libelle, fitid in transactions
    )
    return (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n"
        "<OFX>\n<BANKMSGSRSV1>\n<STMTTRNRS>\n<STMTRS>\n<BANKTRANLIST>\n"
        f"{blocs}</BANKTRANLIST>\n</STMTRS>\n</STMTTRNRS>\n</BANKMSGSRSV1>\n</OFX>\n"
    )


def test_paiement_d_une_facture_mensuelle_par_le_rapprochement(facture_ehpad, utilisateur):
    importer_releve(_ofx([(date(2026, 4, 20), f"{facture_ehpad.total:.2f}",
                           f"VIR EHPAD FICTIF FACT {facture_ehpad.numero}", "E1")]),
                    nom="releve.ofx")
    (ligne,) = LigneReleve.objects.all()
    paiement = rapprochement.valider(ligne, list(facture_ehpad.creances.all()), utilisateur)
    assert paiement.montant == D("325.20")
    facture_ehpad.refresh_from_db()
    assert facture_ehpad.statut == StatutFacture.PAYEE
    assert all(c.statut == StatutCreance.SOLDEE for c in facture_ehpad.creances.all())


def test_paiement_direct_d_une_facture_par_patient_portant_le_numero(
        creer_lieu, creer_patient, creer_acte, cabinet, utilisateur, faux_pdf):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    _bilan(creer_acte, _resident(creer_patient, lieu), date(2026, 3, 3))
    (brouillon,) = etab.preparer_brouillons_etablissement(lieu, *MARS)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    importer_releve(_ofx([(date(2026, 4, 20), f"{facture.total:.2f}",
                           f"VIR RESIDENCE FACTURE {facture.numero}", "P1")]), nom="r.ofx")
    (ligne,) = LigneReleve.objects.all()
    (proposition, *_) = rapprochement.propositions(ligne)
    assert proposition.type == "directe" and "numéro de facture" in proposition.explication
    rapprochement.valider(ligne, proposition, utilisateur)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE


# --- Modèle -------------------------------------------------------------------------------------------


def test_contraintes_patient_et_lieu(lieu):
    with pytest.raises(IntegrityError), transaction.atomic():
        Facture.objects.create(type=TypeFacture.TOTAL)
    with pytest.raises(IntegrityError), transaction.atomic():
        Facture.objects.create(type=TypeFacture.ETABLISSEMENT)
    assert Facture.objects.create(type=TypeFacture.ETABLISSEMENT, lieu=lieu).patient is None


def test_journal_sans_nom_de_patient(facture_ehpad, mois_fictif):
    *_, actes = mois_fictif
    noms = {a.patient.nom for a in actes.values()}
    for entree in Journal.objects.filter(action__in=("brouillon_prepare", "emission_facture")):
        assert not any(nom in str(entree.detail) for nom in noms)


# --- Vrai PDF (preuve du lot 6) ------------------------------------------------------------------


@pytest.mark.navigateur
@pytest.mark.skipif(trouver_navigateur() is None, reason="aucun navigateur Edge ou Chrome installé")
def test_vrai_pdf_de_facture_mensuelle(mois_fictif, utilisateur, settings):
    lieu, ehpad, _smr, _actes = mois_fictif
    brouillon = next(f for f in etab.preparer_brouillons_etablissement(lieu, *MARS)
                     if f.entite_id == ehpad.pk)
    facture = emettre(brouillon, utilisateur)  # générateur par défaut : Edge sans interface
    contenu = ouvrir(facture.document).read_bytes()
    assert contenu.startswith(b"%PDF-") and b"%%EOF" in contenu[-1024:]
    assert re.search(rb"/MediaBox\s*\[0 0 59[45](\.\d+)? 84[12](\.\d+)?\]", contenu)
    sorties = Path(settings.BASE_DIR) / "sorties"
    sorties.mkdir(exist_ok=True)
    destination = sorties / "lot6-facture-mensuelle-fictive.pdf"
    fd, temporaire = tempfile.mkstemp(dir=sorties, prefix=".lot6-", suffix=".partiel")
    with os.fdopen(fd, "wb") as sortie:
        sortie.write(contenu)
    os.replace(temporaire, destination)
    assert destination.read_bytes() == contenu


def test_historique_du_patient_cite_la_facture_mensuelle(facture_ehpad, mois_fictif):
    from apps.facturation.historique import factures_du_patient

    *_, actes = mois_fictif
    (element,) = factures_du_patient(actes["e1_0303"].patient)
    assert facture_ehpad.numero in element[1] and "EHPAD Les Tilleuls Fictifs" in element[1]
    assert factures_du_patient(actes["s1_0303"].patient) == []  # résident du SMR, non émise
