"""Scénario de bout en bout : tous les lots s'enchaînent (brief §2 « Résultats attendus »,
§11 « Tests », §12 critères d'acceptation des lots 0 à 8).

L'histoire suit, jour après jour avec une horloge simulée, une orthophoniste fictive :
mise en place, une journée de visites dans un EHPAD, l'ordonnance non signée à faire
régulariser, les factures, le compte rendu, la liste du soir Soins 2000, les revues
hebdomadaires, les relances d'une famille qui ne paie pas (mise en demeure datée du jour
de l'envoi, puis rappels sans fin jusqu'à la décision de l'utilisatrice), un site EHPAD +
SMR facturé au mois, une facture fausse annulée puis refaite, une petite somme relancée
seulement par des moyens gratuits jusqu'à l'arrêt décidé par l'utilisatrice, puis la
clôture (sauvegarde, restauration, export, entretien, confidentialité).

Décisions de l'utilisateur appliquées (docs/DECISIONS.md) : D30 (jamais d'avoir), D40 à
D46 (dix jours entre deux relances, rien le dimanche, petites sommes, rappels sans fin,
mise en demeure datée du jour de l'envoi).

Tout est inventé : noms, établissements, adresses en « .invalid ». Les envois partent
vers les connecteurs de simulation ; les PDF sortent d'un faux générateur.

Les écarts trouvés en route sont montrés à part, par des tests ``xfail(strict=True)``
(fin de fichier) : le scénario principal n'affirme que ce qui marche.
"""
from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.apps import apps as registre_apps
from django.conf import settings
from django.core.management import call_command
from django.db import connection

from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    GrilleTarifaire,
    Nomenclature,
    NoteSeance,
    TypeActe,
)
from apps.actes.services import enregistrer_acte, total_visite, visite_pour
from apps.bilans import fiche as fiche_bilan
from apps.bilans import services as bilans
from apps.bilans.models import StatutBilan
from apps.documents import envois as service_envois
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation import etablissements as facturation_etab
from apps.facturation import services as facturation
from apps.facturation.models import (
    Compteur,
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    StatutAttestation,
    StatutCreance,
    StatutFacture,
    TypeFacture,
)
from apps.ordonnances import demandes as demandes_medecin
from apps.ordonnances import services as ordonnances
from apps.ordonnances.models import (
    DemandeMedecin,
    ParametresOrdonnances,
    StatutDemande,
    Verdict,
)
from apps.paiements import cheques, rapprochement, soldes
from apps.paiements.models import LigneReleve, Paiement
from apps.paiements.releves import importer_releve
from apps.referentiels import fictif, importation
from apps.referentiels.export import exporter_patient
from apps.referentiels.models import (
    ALD,
    Canal,
    Contact,
    ContactPatient,
    EntiteFacturation,
    Lieu,
    ModeFacturation,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from apps.relances import dossier as dossier_relances
from apps.relances import revue
from apps.relances import services as relances
from apps.relances.models import Relance, StatutRelance
from apps.sauvegarde import service as sauvegarde
from apps.sauvegarde.chiffrement import ParametresScrypt
from apps.socle import entretien
from apps.socle.models import Journal, ParametresCabinet, Tache
from apps.soins2000 import fiche as fiche_soins2000
from apps.soins2000 import services as soins2000
from apps.soins2000.models import STATUTS_A_PASSER, SaisieSoins2000, StatutSaisie

from .conftest import FauxPDF, ofx

pytestmark = pytest.mark.django_db

D = Decimal
J_VISITE = date(2026, 3, 2)  # lundi
CODE_BILAN = "BILAN_OMF_ORALITE"
IBAN_FICTIF = "FR7630006000011234567890189"  # exemple de documentation, aucun compte réel
IMAGE = b"\x89PNG\r\n\x1a\n ordonnance fictive du scenario "
NOTE_CLINIQUE = "NOTE-CLINIQUE-FICTIVE fausses routes aux liquides"
CONCLUSION_CLINIQUE = "CONCLUSION-CLINIQUE-FICTIVE dysphagie oropharyngée modérée"
MARQUEURS_CLINIQUES = ("NOTE-CLINIQUE-FICTIVE", "CONCLUSION-CLINIQUE-FICTIVE")
PHRASE = "phrase de sauvegarde fictive du scénario, assez longue"

CASES_CONFORMES = {
    "signature_presente": True,
    "prescripteur_identifie": True,
    "patient_identifie": True,
    "libelle_conforme": True,
    "zone_ald": "hors_ald",
    "mention_a_domicile": False,
}

# Stratégies d'adaptation retenues au bilan, et pictogrammes que la fiche doit entourer
# (mêmes correspondances que tests/bilans/test_fiche.py, annexe C).
STRATEGIES = {
    "texture": {"choix": "texture_hachee"},
    "hydratation": {"choix": ["eau_gelifiee"]},
    "pain": {"choix": ["pas_de_pain"]},
    "postures": {"choix": ["tete_flechie"]},
    "autres_strategies": {"choix": ["sous_surveillance"]},
    "installation": {"choix": "assis_fauteuil"},  # hors stratégies : n'entoure rien
}
PICTOS_ATTENDUS = {"texture_hachee", "eau_gelifiee", "pas_de_pain", "tete_flechie",
                   "sous_surveillance"}


def euros_texte(montant: Decimal) -> str:
    return f"{montant:.2f}".replace(".", ",")


def renseigner(ordonnance, **cases):
    """Coche les cases du contrôle, comme à l'écran (conformes par défaut)."""
    for nom, valeur in {**CASES_CONFORMES, **cases}.items():
        setattr(ordonnance, nom, valeur)
    ordonnance.save()
    return ordonnance


def boite_envoi() -> list[Path]:
    dossier = Path(settings.DATA_DIR) / "simulation" / "boite_envoi"
    return sorted(p for p in dossier.rglob("*") if p.is_file()) if dossier.exists() else []


class Monde:
    """Ce que l'histoire a créé : utile aux étapes suivantes."""

    def __init__(self, horloge, utilisateur, tmp_path):
        self.h = horloge
        self.u = utilisateur
        self.tmp = tmp_path
        self.pdf_factures = FauxPDF()
        self.pdf_relances = FauxPDF()
        self.pdf_bilans = FauxPDF()
        self.releves = 0

    # --- Outils de la revue hebdomadaire -------------------------------------------

    def importer_releve(self, operations) -> list[LigneReleve]:
        """Relevé OFX fictif de la semaine ; ``operations`` = [(montant, libellé)]."""
        self.releves += 1
        jour = self.h.jour
        transactions = [(jour, f"{montant:.2f}", libelle, f"S{self.releves}-{rang}")
                        for rang, (montant, libelle) in enumerate(operations, start=1)]
        importer_releve(ofx(transactions), nom=f"releve-{self.releves}.ofx",
                        utilisateur=self.u)
        return [LigneReleve.objects.get(identifiant_banque=t[3]) for t in transactions]

    def releve_neutre(self) -> None:
        """Relevé de la semaine sans rapport avec les factures (rien à rapprocher)."""
        (ligne,) = self.importer_releve([(D("1.23"), "VIR SANS RAPPORT FICTIF")])
        rapprochement.ignorer(ligne, "Virement sans rapport (fictif).", self.u)

    def dues(self, facture) -> list:
        return [d for d in revue.etat_revue(self.h.jour).relances_proposables
                if d.facture.pk == facture.pk]

    def revue_exige_le_releve(self, facture, code: str):
        """Règle 1 : la relance due n'est proposée qu'après l'import du relevé de la semaine."""
        assert code in [d.code for d in relances.relances_dues() if d.facture.pk == facture.pk]
        assert not revue.releve_de_la_semaine(self.h.jour)
        assert self.dues(facture) == []
        self.releve_neutre()
        (due,) = self.dues(facture)
        assert due.code == code
        return due

    def valider_relance(self, due):
        relance = relances.preparer_relance(due.facture, due.code, due.destinataires_coches,
                                            utilisateur=self.u, generer_pdf=self.pdf_relances)
        assert relance.statut == StatutRelance.A_CONFIRMER
        assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in relance.envois.all())
        rapport = relances.valider_lot([relance], self.u)
        assert rapport.envoyees == [relance.pk]
        relance.refresh_from_db()
        assert relance.statut == StatutRelance.ENVOYEE
        return relance


# =========================================================================================
# Le scénario
# =========================================================================================


def test_parcours_complet(horloge, utilisateur, tmp_path, client):
    m = Monde(horloge, utilisateur, tmp_path)
    etape_1_mise_en_place(m)
    etape_2_journee_de_visites(m)
    etape_3a_ordonnance_non_signee(m)
    etape_4_facturation(m)
    etape_5_compte_rendu(m)
    etape_6_soins2000(m, client)
    etape_7_revue_de_la_semaine_suivante(m)
    etape_3b_relance_et_ordonnance_corrigee(m)
    etape_9a_visites_du_site_ehpad_smr(m)
    etape_9b_factures_mensuelles(m)
    etape_8_relances_de_la_famille_qui_ne_paie_pas(m)
    etape_8b_facture_annulee_puis_petite_somme(m)
    etape_10_cloture(m)


# --- 1. Mise en place (lot 0 et lot 1) --------------------------------------------------


def etape_1_mise_en_place(m: Monde):
    m.h.le(date(2026, 3, 1))
    call_command("charger_grille", stdout=StringIO())
    grille = GrilleTarifaire.objects.get(date_effet=date(2026, 2, 23))
    assert grille.valeur_lettre_cle_amo == D("2.60")

    cabinet = ParametresCabinet.charger()
    for champ, valeur in {
        "civilite": "Mme", "prenom": "Camille", "nom": "Orthofictive",
        "adresse_ligne1": "1 rue de l'Exemple", "code_postal": "99100",
        "ville": "Villefictive", "telephone": "01 99 00 00 01",
        "email": "cabinet@exemple.invalid", "iban": IBAN_FICTIF, "bic": "ABCDFRPPXXX",
        "ordre_cheques": "Camille Orthofictive",
        "pied_de_page_factures": "Cabinet fictif — pied de page de démonstration",
        "mention_confidentialite": "Document confidentiel (mention fictive).",
        "signature_comptes_rendus": "Camille Orthofictive, orthophoniste (fictive)",
    }.items():
        setattr(cabinet, champ, valeur)
    cabinet.full_clean()
    cabinet.save()

    # Import du Google Sheet fictif, doublons compris : aucun doublon en base (lot 1).
    jeu = fictif.generer(7)
    csv = fictif.lignes_csv(jeu, avec_doublons=True)
    arguments = dict(etablissements=csv[fictif.ETABLISSEMENTS_CSV],
                     contacts=csv[fictif.CONTACTS_CSV], patients=csv[fictif.PATIENTS_CSV])
    rapport = importation.importer(**arguments)
    assert Lieu.objects.count() == len(jeu.lieux)
    assert Contact.objects.count() == len(jeu.contacts)
    for onglet in importation.ONGLETS:
        compteur = rapport.onglets[onglet]
        assert compteur.doublons >= 1 and compteur.crees + compteur.doublons + compteur.ecartes \
            == compteur.lues
    # Seules les deux lignes piégées du jeu sont écartées (date illisible, lieu inconnu).
    ecartees = [l.motif for l in rapport.filtrer(onglet=importation.PATIENTS,
                                                 niveau=importation.ECARTE)]
    assert len(ecartees) == 2 and not any("Date_Deces" in motif for motif in ecartees)
    assert Patient.objects.count() == len(jeu.patients)
    second = importation.importer(**arguments)
    assert all(c.crees == 0 and c.completes == 0 for c in second.onglets.values())
    assert Patient.objects.count() == len(jeu.patients)

    # L'EHPAD importé, hors dotation : sa distance se complète une fois pour toutes.
    ehpad = Lieu.objects.get(nom_simple="Quatre Vents")
    assert ehpad.type == TypeLieu.EHPAD and not ehpad.en_dotation_globale
    ehpad.km_aller_retour = D("30")
    ehpad.save()
    m.ehpad = ehpad
    m.nb_patients_importes = len(jeu.patients)


# --- 2. Une journée de visites (lot 2) --------------------------------------------------


def _patient(m: Monde, nom: str, prenom: str, naissance: date, ald: str) -> Patient:
    """Patient de l'EHPAD et son payeur (un enfant, même nom de famille), joignable."""
    patient = Patient.objects.create(nom=nom, prenom=prenom, date_naissance=naissance,
                                     lieu_de_vie=m.ehpad, ald=ald,
                                     medecin_traitant=m.medecin)
    payeur = Contact.objects.create(
        type=TypeContact.AIDANT, civilite="Mme", nom=nom, prenom="Claire",
        email=f"claire.{nom.lower()}@exemple.invalid", telephone_fixe="01 99 00 70 01",
        adresse_numero="3", adresse_rue="allée des Essais", code_postal="99200",
        ville="Testeville", canal_prefere=Canal.EMAIL,
    )
    ContactPatient.objects.create(patient=patient, contact=payeur, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    return patient


def _bilan(m: Monde, patient: Patient, *, carte_vitale: bool) -> Acte:
    """Bilan saisi sur place : l'ordonnance photographiée n'est pas encore contrôlée."""
    return enregistrer_acte(Acte(
        patient=patient, date=J_VISITE, visite=m.visite, type=TypeActe.BILAN_INITIAL,
        nomenclature=m.bilan_omf, prescripteur=m.medecin,
        base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
        etat_ordonnance=EtatOrdonnance.ABSENTE, carte_vitale=carte_vitale,
    ))


def _capturer_et_controler(m: Monde, acte: Acte, *, nom_fichier: str,
                           date_ordonnance=date(2026, 2, 25), indication="", **cases):
    ordonnance = ordonnances.importer_ordonnance(
        IMAGE + nom_fichier.encode(), nom=nom_fichier, patient=acte.patient,
        prescripteur=m.medecin, actes=[acte], date_ordonnance=date_ordonnance,
        utilisateur=m.u,
    )
    ordonnance.indication = indication
    renseigner(ordonnance, **cases)
    resultat = ordonnances.controler(ordonnance, m.u)
    ordonnance.refresh_from_db()
    acte.refresh_from_db()
    return ordonnance, resultat


def etape_2_journee_de_visites(m: Monde):
    m.h.le(J_VISITE, heure=8)
    m.bilan_omf = Nomenclature.objects.get(code=CODE_BILAN)
    # Médecin prescripteur des quatre bilans : Apicrypt connu, pas de numéro ADELI.
    m.medecin = Contact.objects.create(
        type=TypeContact.MEDECIN, civilite="Dr", nom="Docfictif", prenom="Alexis",
        email="dr.docfictif@exemple.invalid",
        adresse_apicrypt="alexis.docfictif@medecin.apicrypt.invalid",
        canal_prefere=Canal.APICRYPT, rpps="99000000001",
        telephone_secretariat="01 99 00 90 01",
    )
    m.p1 = _patient(m, "Fictivaldi", "Odette", date(1931, 4, 12), ALD.OUI)
    m.p2 = _patient(m, "Maquetteau", "Lucien", date(1938, 9, 3), ALD.NON)
    m.p3 = _patient(m, "Simulot", "Germaine", date(1935, 1, 27), ALD.NON)
    m.p4 = _patient(m, "Essayard", "Raymond", date(1940, 6, 18), ALD.NON)

    m.visite = visite_pour(J_VISITE, m.ehpad)
    m.a1 = _bilan(m, m.p1, carte_vitale=True)
    m.a2 = _bilan(m, m.p2, carte_vitale=True)
    m.a3 = _bilan(m, m.p3, carte_vitale=False)  # ni carte Vitale ni attestation
    m.a4 = _bilan(m, m.p4, carte_vitale=True)
    NoteSeance.objects.create(acte=m.a3, texte=NOTE_CLINIQUE)

    # Ordonnances photographiées et contrôlées sur place (patients 1 à 3).
    m.o1, r1 = _capturer_et_controler(m, m.a1, nom_fichier="ordonnance-p1.png",
                                      zone_ald="ald", mention_a_domicile=True,
                                      indication="Bilan de la déglutition (prescription fictive)")
    m.o2, r2 = _capturer_et_controler(m, m.a2, nom_fichier="ordonnance-p2.png")
    m.o3, r3 = _capturer_et_controler(m, m.a3, nom_fichier="ordonnance-p3.png")
    assert r1.conforme and r2.conforme and r3.conforme

    for acte in (m.a1, m.a2, m.a3, m.a4):
        acte.refresh_from_db()
    assert [m.a1.circuit, m.a2.circuit, m.a3.circuit, m.a4.circuit] == ["C", "D", "F", "E"]
    assert all(a.montant_acte == D("88.37") for a in (m.a1, m.a2, m.a3, m.a4))
    assert (m.a2.part_obligatoire, m.a2.ticket_moderateur) == (D("53.02"), D("35.35"))

    # Un seul déplacement pour la visite, porté par l'acte dont l'ordonnance dit
    # « à domicile » : IFD 2,50 € et IK (30 − 4) × 0,38 = 9,88 €.
    m.visite.refresh_from_db()
    assert m.visite.acte_porteur_id == m.a1.pk
    assert not m.visite.mention_a_domicile_a_demander
    assert [a.porte_deplacement for a in (m.a1, m.a2, m.a3, m.a4)] == [True, False, False, False]
    assert (m.a1.type_if, m.a1.indemnite_forfaitaire, m.a1.indemnite_kilometrique) == \
        ("IFD", D("2.50"), D("9.88"))
    # Critère du lot 2 : trois bilans facturables le même jour = 277,49 € ; le quatrième,
    # en attente d'ordonnance, compte au total de la visite sans second déplacement.
    facturables = [a for a in (m.a1, m.a2, m.a3) if a.circuit in "CDF"]
    assert sum((a.montant_acte + a.total_deplacement for a in facturables), D(0)) == D("277.49")
    assert total_visite(m.visite) == D("365.86")
    assert m.a1.part_cpam == D("100.75")


# --- 3. Ordonnance non signée : un seul courrier au médecin (lot 5) ---------------------


def etape_3a_ordonnance_non_signee(m: Monde):
    m.h.le(J_VISITE, heure=11)
    m.o4, resultat = _capturer_et_controler(m, m.a4, nom_fichier="ordonnance-p4.png",
                                            signature_presente=False)
    assert not resultat.conforme and m.o4.verdict == Verdict.NON_CONFORME
    assert "signature_absente" in m.o4.non_conformites
    assert m.a4.circuit == "E" and m.a4.etat_ordonnance == EtatOrdonnance.NON_CONFORME
    tache = Tache.objects.get(cle=ordonnances.cle_tache_ordonnance(m.a4.pk))
    assert tache.ouverte

    (demande,) = demandes_medecin.preparer_demandes(m.u)
    assert demandes_medecin.preparer_demandes(m.u) == []  # jamais deux demandes
    assert DemandeMedecin.objects.count() == 1
    assert demande.medecin_id == m.medecin.pk and demande.demande_adeli
    (point,) = demande.points.filter(actif=True)
    assert point.acte_id == m.a4.pk and point.demande_ordonnance

    courrier = demandes_medecin.composer(demande)
    assert m.p4.reference in courrier.corps
    assert "votre signature" in courrier.corps and "ADELI" in courrier.corps
    assert "datée du jour où vous la rédigez" in courrier.corps
    assert "02/03/2026" in courrier.corps and "25/02/2026" in courrier.corps
    # Aucune date imposée au médecin (brief §1, §6.3).
    assert not re.search(r"dat\w*\s+(du|le|au)\s+\d", courrier.corps)
    for autre in (m.p1, m.p2, m.p3):
        assert autre.nom.upper() not in courrier.corps

    envoi = demandes_medecin.preparer_envoi(demande, m.u)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER and envoi.canal == CanalEnvoi.APICRYPT
    assert list(envoi.pieces.all()) == [m.o4.document]  # photo de l'ordonnance actuelle
    apercu = service_envois.apercu(envoi)
    assert apercu["simulation"] and apercu["corps"] == courrier.corps
    assert boite_envoi() == []  # rien n'est parti sans confirmation
    with pytest.raises(service_envois.EnvoiNonConfirme):
        service_envois.expedier(envoi)
    envoi = service_envois.expedier(service_envois.confirmer(envoi, m.u))
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    demandes_medecin.synchroniser_envois()
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ENVOYEE
    m.demande = demande


# --- 4. Facturation des patients (lot 3) -----------------------------------------------


def _emettre_et_envoyer(m: Monde, brouillon: Facture) -> Facture:
    assert facturation.apercu(brouillon)["numero"] is None  # aperçu avant tout numéro
    facture = facturation.emettre(brouillon, m.u, generer_pdf=m.pdf_factures)
    envoi = facturation.preparer_envoi(facture)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    assert facture.reference_paiement in envoi.objet
    assert facture.reference_paiement in envoi.corps
    facture = facturation.envoyer(facture, envoi, m.u)
    assert facture.statut == StatutFacture.ENVOYEE
    return Facture.objects.get(pk=facture.pk)


def etape_4_facturation(m: Monde):
    m.h.le(J_VISITE, heure=18)
    brouillons = facturation.preparer_brouillons()
    assert {b.patient_id: (b.type, b.total) for b in brouillons} == {
        m.p2.pk: (TypeFacture.TICKET_MODERATEUR, D("35.35")),
        m.p3.pk: (TypeFacture.TOTAL, D("88.37")),
    }
    assert facturation.preparer_brouillons() == brouillons  # idempotent
    b2 = next(b for b in brouillons if b.patient_id == m.p2.pk)
    b3 = next(b for b in brouillons if b.patient_id == m.p3.pk)
    m.f2 = _emettre_et_envoyer(m, b2)
    m.f3 = _emettre_et_envoyer(m, b3)
    assert (m.f2.numero, m.f3.numero) == ("2026-0001", "2026-0002")
    assert m.f2.reference_paiement == "MAQUETTEAU Lucien – 2026-0001"
    assert m.f3.reference_paiement == "SIMULOT Germaine – 2026-0002"

    # Patient en ALD avec carte Vitale : aucune facture, une créance CPAM de 100 %.
    assert not Facture.objects.filter(patient=m.p1).exists()
    cpam_p1 = Creance.objects.get(acte=m.a1, debiteur=Debiteur.CPAM)
    assert cpam_p1.montant == D("100.75") and cpam_p1.statut == StatutCreance.OUVERTE
    assert Creance.objects.get(acte=m.a2, debiteur=Debiteur.CPAM).montant == D("53.02")
    # Circuit F : demande d'attestation suivie en parallèle.
    attestation = DemandeAttestation.objects.get(acte=m.a3)
    assert attestation.statut == StatutAttestation.DEMANDEE
    # En attente (E) : rien à facturer.
    assert not Creance.objects.filter(acte=m.a4).exists()
    m.a2.refresh_from_db()
    assert m.a2.est_fige


# --- 5. Compte rendu et fiche-patient (lot 7) ------------------------------------------


def etape_5_compte_rendu(m: Monde):
    m.h.le(date(2026, 3, 3))
    bilan = bilans.creer_pour_acte(m.a1, m.u)
    # Saisie une seule fois : les indications viennent de l'ordonnance, le destinataire
    # est le prescripteur de l'acte.
    assert bilan.indications == "Bilan de la déglutition (prescription fictive)"
    assert bilan.destinataire_id == m.medecin.pk
    for code, valeur in STRATEGIES.items():
        bilans.enregistrer_rubrique(bilan, code, valeur, m.u)
    bilan.conclusion = CONCLUSION_CLINIQUE
    bilan.save()
    bilan = bilans.finaliser(bilan, m.u, generer_pdf=m.pdf_bilans)
    assert bilan.statut == StatutBilan.FINALISE and bilan.document_id
    assert CONCLUSION_CLINIQUE in m.pdf_bilans.html[-1]  # le CRBO, pour le médecin

    document = bilans.generer_fiche(bilan, m.u, generer_pdf=m.pdf_bilans)
    assert document.patient_id == m.p1.pk
    assert fiche_bilan.pictogrammes_retenus(bilan) == PICTOS_ATTENDUS
    retenus = set(re.findall(r'data-picto="([^"]+)" data-retenu="oui"', m.pdf_bilans.html[-1]))
    assert retenus == PICTOS_ATTENDUS
    assert CONCLUSION_CLINIQUE not in m.pdf_bilans.html[-1]  # la fiche va aux aidants

    possibles = [c.canal for c in bilans.canaux_possibles(bilan)]
    assert possibles[0] == CanalEnvoi.APICRYPT
    envoi = bilans.preparer_envoi(bilan, CanalEnvoi.APICRYPT)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    envoi = bilans.envoyer(bilan, envoi, m.u)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.ENVOYE
    assert not Tache.objects.filter(cle=bilans.cle_tache_envoyer(bilan.pk),
                                    statut=Tache.Statut.A_FAIRE).exists()
    m.bilan = bilan


# --- 6. Préparation de Soins 2000 (lot 8) ----------------------------------------------


def etape_6_soins2000(m: Monde, client):
    m.h.le(date(2026, 3, 3), heure=19)
    a_passer = SaisieSoins2000.objects.filter(dans_la_liste=True, statut__in=STATUTS_A_PASSER)
    actes = set(a_passer.values_list("acte_id", flat=True))
    assert {m.a1.pk, m.a2.pk} <= actes  # circuits C et D
    assert m.a3.pk not in actes  # F : facturé au payeur, pas dans Soins 2000
    assert SaisieSoins2000.objects.get(acte=m.a4).statut == StatutSaisie.CARTE_LUE_SANS_ORDONNANCE

    etapes = fiche_soins2000.etapes(m.a1)
    assert [e.numero for e in etapes] == list(range(1, 15))
    textes = " ".join(v.texte for e in etapes for v in e.valeurs)
    assert m.p1.nom.upper() in textes and "Docfictif".upper() in textes.upper()
    assert fiche_soins2000.total_attendu(m.a1) == D("100.75")

    client.force_login(m.u)
    page = client.get("/soins2000/")
    assert page.status_code == 200
    html = page.content.decode().split('<main class="detail"', 1)[1]  # hors arborescence
    assert m.p1.reference in html and m.p2.reference in html
    assert m.p3.reference not in html

    for acte in (m.a1, m.a2):
        saisie = soins2000.marquer_facture(SaisieSoins2000.objects.get(acte=acte), m.u)
        assert saisie.statut == StatutSaisie.FACTURE


# --- 7. Semaine suivante : revue hebdomadaire (lot 4) ----------------------------------


def etape_7_revue_de_la_semaine_suivante(m: Monde):
    m.h.le(date(2026, 3, 9))  # lundi
    etat = revue.etat_revue(m.h.jour)
    assert not etat.releve_importe and etat.relances_proposables == ()
    famille, cpam = m.importer_releve([
        (D("35.35"), f"VIR SEPA CLAIRE MAQUETTEAU REF {m.f2.reference_paiement}"),
        (D("153.77"), "VIR CPAM DU FICTIF REMBOURSEMENT SOINS"),
    ])
    en_attente = rapprochement.propositions_en_attente()
    (directe, *_) = en_attente[famille]
    assert directe.type == "directe" and directe.factures == (m.f2,)
    (groupee, *_) = en_attente[cpam]
    assert groupee.type == "cpam_groupee"
    assert {c.acte_id for c in groupee.creances} == {m.a1.pk, m.a2.pk}
    # Rien n'est rapproché sans validation.
    assert not Paiement.objects.exists()
    rapprochement.valider(famille, directe, m.u)
    rapprochement.valider(cpam, groupee, m.u)

    m.f2.refresh_from_db()
    assert m.f2.statut == StatutFacture.PAYEE
    assert soldes.solde_facture(m.f2) == D("0.00")
    for acte in (m.a1, m.a2):
        assert Creance.objects.get(acte=acte, debiteur=Debiteur.CPAM).statut == \
            StatutCreance.SOLDEE
        assert SaisieSoins2000.objects.get(acte=acte).statut == StatutSaisie.PAYE
    etat = revue.etat_revue(m.h.jour)
    assert etat.releve_importe and etat.etape(2).faite
    assert all(d.facture.pk != m.f2.pk for d in etat.relances_proposables)


# --- 3 (suite). Relance du médecin, ordonnance de régularisation ----------------------


def etape_3b_relance_et_ordonnance_corrigee(m: Monde):
    # Relance du médecin après le délai paramétré (10 jours par défaut).
    delais = ParametresOrdonnances.charger().vers_delais()
    m.h.le(date(2026, 3, 11))
    assert demandes_medecin.actions_dues() == []
    m.h.le(date(2026, 3, 2 + delais.relance_jours))
    (action,) = demandes_medecin.actions_dues()
    assert action.action.value == "relancer" and action.envoi.statut == StatutEnvoi.A_CONFIRMER
    service_envois.expedier(service_envois.confirmer(action.envoi, m.u))
    demandes_medecin.synchroniser_envois()
    m.demande.refresh_from_db()
    assert m.demande.statut == StatutDemande.RELANCEE

    # Le médecin renvoie une ordonnance de régularisation, datée du jour où il la rédige.
    m.h.le(date(2026, 3, 16))
    (point,) = m.demande.points.filter(actif=True)
    nouvelle = demandes_medecin.recevoir_ordonnance_corrigee(
        point, IMAGE + b" corrigee", nom="ordonnance-p4-corrigee.png",
        date_ordonnance=date(2026, 3, 16), utilisateur=m.u)
    assert nouvelle.remplace_id == m.o4.pk and nouvelle.verdict == Verdict.A_CONTROLER
    renseigner(nouvelle)

    # Réglage par défaut (DÉCISION PROVISOIRE, brief §14) : la CPAM n'accepte pas une
    # ordonnance datée après l'acte. Le médecin a fait exactement ce qu'on lui demandait,
    # la demande est close comme « répondue » et l'acte reste en attente (E)… mais avec
    # une issue : « en attente de la décision de la CPAM », tâche explicite et facture
    # totale au payeur proposée (jamais exécutée sans confirmation).
    parametres = ParametresOrdonnances.charger()
    assert parametres.regularisation_posterieure_acceptee is False
    resultat = ordonnances.controler(nouvelle, m.u)
    assert not resultat.conforme
    assert [nc.value for nc in resultat.non_conformites] == ["date_posterieure_a_l_acte"]
    m.a4.refresh_from_db()
    assert m.a4.circuit == "E"
    assert ordonnances.en_attente_cpam(m.a4)
    m.demande.refresh_from_db()
    assert not m.demande.points.filter(actif=True).exists()  # point « répondu »
    assert m.demande.statut == StatutDemande.RELANCEE  # le numéro ADELI reste attendu
    # Le médecin a joint son numéro ADELI : saisi sur sa fiche, la demande est répondue.
    m.medecin.adeli = "990000001"
    m.medecin.save()
    m.demande.refresh_from_db()
    assert m.demande.statut == StatutDemande.ORDONNANCE_RECUE
    assert demandes_medecin.preparer_demandes(m.u) == []  # rien de plus à demander
    (proposition,) = demandes_medecin.actions_dues()  # aucune relance au médecin
    assert proposition.attente_cpam and proposition.acte.pk == m.a4.pk
    assert proposition.action.value == "proposer_facture_totale"
    assert proposition.demande.pk == m.demande.pk and proposition.envoi is None
    m.a4.refresh_from_db()
    assert m.a4.circuit == "E" and not m.a4.bascule_payeur_decidee  # proposé, pas décidé
    attente = Tache.objects.get(cle=ordonnances.cle_tache_regularisation(m.a4.pk))
    assert attente.ouverte and attente.url_cible.endswith(f"/{nouvelle.pk}/")
    assert not Tache.objects.get(cle=ordonnances.cle_tache_ordonnance(m.a4.pk)).ouverte
    assert not Creance.objects.filter(acte=m.a4).exists()

    # Réponse positive de la CPAM : le paramètre change, l'ordonnance est recontrôlée à
    # l'enregistrement, sans nouvelle saisie, et l'acte se débloque.
    parametres.regularisation_posterieure_acceptee = True
    parametres.full_clean()
    parametres.save()
    (recontrole,) = parametres._recontroles
    assert recontrole.ordonnances == (nouvelle.pk,)
    assert recontrole.actes_debloques == (m.a4.pk,)
    nouvelle.refresh_from_db()
    assert nouvelle.verdict == Verdict.CONFORME
    m.a4.refresh_from_db()
    assert m.a4.circuit == "D"
    assert not Tache.objects.get(cle=ordonnances.cle_tache_ordonnance(m.a4.pk)).ouverte
    assert not Tache.objects.get(cle=ordonnances.cle_tache_regularisation(m.a4.pk)).ouverte
    assert demandes_medecin.actions_dues() == []
    assert {c.debiteur: c.montant for c in Creance.objects.filter(acte=m.a4)} == {
        Debiteur.CPAM: D("53.02"), Debiteur.PAYEUR: D("35.35")}
    assert SaisieSoins2000.objects.get(acte=m.a4).statut == StatutSaisie.PRET_A_FACTURER

    (brouillon,) = facturation.preparer_brouillons(patient=m.p4)
    m.f4 = _emettre_et_envoyer(m, brouillon)
    assert m.f4.numero == "2026-0003" and m.f4.total == D("35.35")


# --- 9. Site EHPAD + SMR facturé au mois (lot 6) --------------------------------------


def etape_9a_visites_du_site_ehpad_smr(m: Monde):
    site = Lieu.objects.create(
        nom_affichage="Site fictif des Glycines", nom_simple="Glycines", type=TypeLieu.EHPAD,
        adresse_ligne1="12 chemin du Brouillon", code_postal="99300", ville="Fauxmont",
        telephone="01 99 00 80 01", email_facturation="facturation.glycines@exemple.invalid",
        mode_facturation=ModeFacturation.ETABLISSEMENT_MENSUEL, km_aller_retour=D("24"),
    )
    ehpad = EntiteFacturation.objects.create(
        lieu=site, nom="EHPAD des Glycines (fictif)",
        email_facturation="compta.ehpad.glycines@exemple.invalid")
    smr = EntiteFacturation.objects.create(
        lieu=site, nom="SMR des Glycines (fictif)",
        email_facturation="compta.smr.glycines@exemple.invalid")
    residents = [
        Patient.objects.create(nom="Glycinard", prenom="Paulette", date_naissance=date(1933, 2, 2),
                               lieu_de_vie=site, entite_facturation=ehpad, ald=ALD.NON),
        Patient.objects.create(nom="Pergolot", prenom="Fernand", date_naissance=date(1936, 3, 3),
                               lieu_de_vie=site, entite_facturation=ehpad, ald=ALD.INCONNUE),
        Patient.objects.create(nom="Treillard", prenom="Simone", date_naissance=date(1939, 4, 4),
                               lieu_de_vie=site, entite_facturation=smr, ald=ALD.OUI),
    ]

    def bilan(patient, jour, type_acte=TypeActe.BILAN_INITIAL):
        m.h.le(jour)
        return enregistrer_acte(Acte(
            patient=patient, date=jour, type=type_acte, nomenclature=m.bilan_omf,
            visite=visite_pour(jour, site), base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
            prescripteur=m.medecin,
        ))

    # 05/03 : un résident de l'EHPAD (porte le déplacement) et une patiente du SMR ;
    # 19/03 : un renouvellement à l'EHPAD.
    actes = [bilan(residents[0], date(2026, 3, 5)), bilan(residents[2], date(2026, 3, 5)),
             bilan(residents[1], date(2026, 3, 19), TypeActe.BILAN_RENOUVELLEMENT)]
    assert [a.circuit for a in actes] == ["B", "B", "B"]
    assert [a.porte_deplacement for a in actes] == [True, False, True]
    m.site, m.entite_ehpad, m.entite_smr = site, ehpad, smr


def etape_9b_factures_mensuelles(m: Monde):
    m.h.le(date(2026, 4, 1))
    brouillons = facturation_etab.preparer_brouillons_etablissement(
        m.site, date(2026, 3, 1), date(2026, 3, 31))
    # Totaux calculés à la main : déplacement (24 − 4) × 0,38 + 2,50 = 10,10 € par date.
    #   EHPAD : 88,37 + 10,10 (05/03) + 61,85 + 10,10 (19/03) = 170,42 €
    #   SMR   : 88,37 (05/03, déplacement déjà porté par l'acte de l'EHPAD)
    totaux = {b.entite_id: b.total for b in brouillons}
    assert totaux == {m.entite_ehpad.pk: D("170.42"), m.entite_smr.pk: D("88.37")}
    factures = {}
    for brouillon in brouillons:
        facture = facturation.emettre(brouillon, m.u, generer_pdf=m.pdf_factures)
        assert facture.numero in facture.reference_paiement
        envoi = facturation.preparer_envoi(facture)
        assert facture.numero in envoi.objet and facture.numero in envoi.corps
        assert envoi.adresse.startswith("compta.")
        factures[facture.entite_id] = facturation.envoyer(facture, envoi, m.u)
    m.f_ehpad = Facture.objects.get(pk=factures[m.entite_ehpad.pk].pk)
    m.f_smr = Facture.objects.get(pk=factures[m.entite_smr.pk].pk)
    assert {m.f_ehpad.numero, m.f_smr.numero} == {"2026-0004", "2026-0005"}
    assert m.f_ehpad.statut == m.f_smr.statut == StatutFacture.ENVOYEE


# --- 8. Relances de la famille qui ne paie pas (lot 4) ---------------------------------


def etape_8_relances_de_la_famille_qui_ne_paie_pas(m: Monde):
    f3, envoyee_le = m.f3, m.f3.envoyee_le.date()
    assert envoyee_le == J_VISITE

    # J+30 (01/04) : relance 1, proposée seulement après l'import du relevé de la semaine.
    # Le relevé porte aussi le virement de la famille du patient 4 : réglé, jamais relancé.
    m.h.le(date(2026, 4, 1), heure=10)
    assert "relance_1" in [d.code for d in relances.relances_dues() if d.facture.pk == f3.pk]
    assert m.dues(f3) == []
    (ligne,) = m.importer_releve([(D("35.35"), f"VIREMENT ESSAYARD {m.f4.numero}")])
    (directe, *_) = rapprochement.propositions(ligne)
    rapprochement.valider(ligne, directe, m.u)
    m.f4.refresh_from_db()
    assert m.f4.statut == StatutFacture.PAYEE
    (due,) = m.dues(f3)
    assert due.code == "relance_1" and due.montant == D("88.37")
    assert [d.contact.pk for d in due.destinataires if d.coche] == [f3.destinataire_id]
    assert all(d.facture.pk not in (m.f2.pk, m.f4.pk) for d in
               revue.etat_revue(m.h.jour).relances_proposables)
    r1 = m.valider_relance(due)
    (envoi,) = r1.envois.all()
    assert envoi.canal == CanalEnvoi.EMAIL and f3.reference_paiement in envoi.objet
    assert "88,37" in envoi.corps

    # 08/04 : virement partiel de la famille (30 €), rapproché à la main ; la même semaine,
    # l'EHPAD des Glycines règle sa facture mensuelle en citant son numéro.
    m.h.le(date(2026, 4, 8))
    partiel, glycines = m.importer_releve([
        (D("30.00"), "VIR SEPA FAMILLE SIMULOT ACOMPTE"),
        (D("170.42"), f"VIR EHPAD GLYCINES FACTURE {m.f_ehpad.numero}"),
    ])
    assert rapprochement.propositions(partiel) == []  # file « à expliquer »
    assert partiel in rapprochement.lignes_a_expliquer()
    creance_f3 = Creance.objects.get(facture=f3, debiteur=Debiteur.PAYEUR)
    rapprochement.rapprocher_manuellement(partiel, [(creance_f3, D("30.00"))], m.u)
    # La facture mensuelle porte une créance par acte : le virement qui cite son numéro
    # et son total est proposé pour la facture entière, validé d'un clic.
    (proposition, *_) = rapprochement.propositions(glycines)
    assert proposition.type == "facture_entiere" and proposition.factures == (m.f_ehpad,)
    assert {c.pk for c in proposition.creances} == set(
        Creance.objects.filter(facture=m.f_ehpad).values_list("pk", flat=True))
    rapprochement.valider(glycines, proposition, m.u)
    m.f_ehpad.refresh_from_db()
    f3.refresh_from_db()
    assert m.f_ehpad.statut == StatutFacture.PAYEE
    assert f3.statut == StatutFacture.ENVOYEE and soldes.solde_facture(f3) == D("58.37")

    # J+45 (16/04) : relance 2, ton ferme, pour le seul solde.
    m.h.le(date(2026, 4, 16))
    due = m.revue_exige_le_releve(f3, "relance_2")
    assert due.montant == D("58.37")
    r2 = m.valider_relance(due)
    assert all("58,37" in e.corps for e in r2.envois.all())

    # J+60 (01/05) : relance 3 par courrier simple et tâche d'appel. La facture du SMR,
    # envoyée le 01/04, arrive à sa relance 1 (e-mail de facturation de l'entité).
    m.h.le(date(2026, 5, 1))
    due = m.revue_exige_le_releve(f3, "relance_3")
    r3 = m.valider_relance(due)
    assert [e.canal for e in r3.envois.all()] == [CanalEnvoi.COURRIER_SIMPLE]
    appel = Tache.objects.get(cle=relances.cle_appel(f3.pk))
    assert appel.type == Tache.Type.APPEL and appel.ouverte
    assert appel.champs_saisis["telephone"] == "01 99 00 70 01"
    (due_smr,) = m.dues(m.f_smr)
    assert due_smr.code == "relance_1" and due_smr.etablissement
    r_smr = m.valider_relance(due_smr)
    assert [e.adresse for e in r_smr.envois.all()] == ["compta.smr.glycines@exemple.invalid"]

    # 06/05 : le SMR règle par chèque ; chèque saisi puis remis en banque.
    m.h.le(date(2026, 5, 6))
    creance_smr = Creance.objects.get(facture=m.f_smr, debiteur=Debiteur.ETABLISSEMENT)
    cheque = cheques.saisir_cheque(date=m.h.jour, montant=D("88.37"), payeur=None,
                                   creances=[creance_smr], numero_cheque="0000001",
                                   utilisateur=m.u)
    remise = cheques.creer_remise([cheque], m.h.jour, m.u)
    m.f_smr.refresh_from_db()
    assert m.f_smr.statut == StatutFacture.PAYEE

    # J+75 (samedi 16/05) : la mise en demeure se prépare, et se valide à part, jamais
    # dans un lot. Le relevé de la semaine porte la remise de chèques.
    m.h.le(date(2026, 5, 16))
    assert "mise_en_demeure" in [d.code for d in relances.relances_dues()
                                 if d.facture.pk == f3.pk]
    assert m.dues(f3) == []
    (ligne_remise,) = m.importer_releve([(D("88.37"), "REMISE CHEQUES N 0001")])
    (proposition, *_) = rapprochement.propositions(ligne_remise)
    assert proposition.type == "remise_cheques" and proposition.remise == remise
    rapprochement.valider(ligne_remise, proposition, m.u)
    (due,) = m.dues(f3)
    assert due.mise_en_demeure and due.montant == D("58.37")
    med = relances.preparer_mise_en_demeure(f3, utilisateur=m.u, generer_pdf=m.pdf_relances)
    with pytest.raises(relances.MiseEnDemeureHorsLot):
        relances.valider_lot([med], m.u)
    with pytest.raises(relances.ConfirmationRequise):
        relances.valider_mise_en_demeure(med, m.u, confirmation=False)
    lettre = m.pdf_relances.html[-1]
    assert "mise en demeure" in lettre.lower() and "58,37" in lettre
    assert "16/05/2026" in lettre and med.date_lettre == date(2026, 5, 16)

    # Dimanche 17/05 : rien ne part (D41).
    m.h.le(date(2026, 5, 17))
    with pytest.raises(relances.JourSansEnvoi, match="Pas d'envoi le dimanche : revenez lundi"):
        relances.valider_mise_en_demeure(med, m.u, confirmation=True)
    med.refresh_from_db()
    assert med.statut == StatutRelance.A_CONFIRMER

    # Lundi 18/05 : la lettre est refaite à la date du jour où l'utilisatrice appuie sur
    # « Envoyer » (D46) ; le délai de 15 jours court depuis ce jour.
    m.h.le(date(2026, 5, 18))
    med = relances.valider_mise_en_demeure(med, m.u, confirmation=True,
                                           generer_pdf=m.pdf_relances)
    assert med.statut == StatutRelance.ENVOYEE and med.numero_suivi.startswith("SIMU-")
    assert (med.date_lettre, med.date_limite) == (date(2026, 5, 18), date(2026, 6, 2))
    lettre = m.pdf_relances.html[-1]
    assert "18/05/2026" in lettre and "02/06/2026" in lettre and "16/05/2026" not in lettre
    assert CanalEnvoi.RECOMMANDE_AR in [e.canal for e in med.envois.all()]
    relances.enregistrer_avis_reception(med, b"%PDF-1.4\n% avis fictif\n%%EOF\n",
                                        "avis-de-reception.pdf", m.u)

    # Plus de « fin de la procédure amiable » (D43) : à la fin du délai, rien n'est décidé
    # à la place de l'utilisatrice, aucun abandon proposé.
    m.h.le(date(2026, 6, 3))
    assert [d for d in relances.decisions_dues() if d.facture.pk == f3.pk] == []
    assert relances.ouvrir_taches_decision(utilisateur=m.u) == []
    assert not Tache.objects.filter(cle__in=[relances.cle_decision(f3.pk),
                                             relances.cle_abandon(f3.pk)]).exists()

    # 17/06 (30 jours après la mise en demeure) : premier rappel, par e-mail, proposé
    # après le relevé de la semaine ; les rappels continueraient ainsi sans fin.
    m.h.le(date(2026, 6, 17))
    due = m.revue_exige_le_releve(f3, "rappel")
    assert due.montant == D("58.37") and not due.petite_somme
    rappel = m.valider_relance(due)
    (envoi,) = rappel.envois.all()
    assert envoi.canal == CanalEnvoi.EMAIL and f3.reference_paiement in envoi.objet
    assert relances.prochaine_action(f3).date_due == date(2026, 7, 17)

    # L'utilisatrice décide d'agir en justice ; le dossier est exporté.
    relances.decider(f3, "action_en_justice", "", m.u)
    archive = dossier_relances.exporter_dossier(f3, m.tmp / "dossiers", m.u)
    with zipfile.ZipFile(archive) as z:
        noms = z.namelist()
        preuves = z.read(next(n for n in noms if n.endswith("preuves.csv"))).decode("utf-8")
    assert any(n.endswith(".pdf") and m.f3.numero in n for n in noms)
    assert any("-rappel-" in n for n in noms)
    assert "recommande_ar" in preuves and med.numero_suivi in preuves
    assert not any(marqueur in preuves for marqueur in MARQUEURS_CLINIQUES)
    m.archive_dossier = archive


# --- 8b. Facture fausse annulée puis refaite ; petite somme relancée gratuitement ------------


def _renouvellement(m: Monde, patient: Patient, jour: date, *, ald: bool) -> Acte:
    """Bilan de renouvellement à l'EHPAD, ordonnance conforme contrôlée, carte Vitale lue."""
    acte = enregistrer_acte(Acte(
        patient=patient, date=jour, visite=visite_pour(jour, m.ehpad),
        type=TypeActe.BILAN_RENOUVELLEMENT, nomenclature=m.bilan_omf, prescripteur=m.medecin,
        base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
        etat_ordonnance=EtatOrdonnance.ABSENTE, carte_vitale=True,
    ))
    cases = {"zone_ald": "ald", "mention_a_domicile": True} if ald else {}
    _, resultat = _capturer_et_controler(m, acte, nom_fichier=f"ordonnance-{patient.nom}-{jour}.png",
                                         date_ordonnance=date(2026, 6, 15), **cases)
    assert resultat.conforme
    acte.refresh_from_db()
    return acte


def etape_8b_facture_annulee_puis_petite_somme(m: Monde):
    # Lundi 22/06 : deux renouvellements à l'EHPAD. Le patient en ALD porte le déplacement ;
    # le ticket modérateur du renouvellement de M. Maquetteau est une petite somme.
    m.h.le(date(2026, 6, 22), heure=9)
    a5 = _renouvellement(m, m.p1, date(2026, 6, 22), ald=True)
    a6 = _renouvellement(m, m.p2, date(2026, 6, 22), ald=False)
    assert (a5.circuit, a6.circuit) == ("C", "D")
    assert a5.porte_deplacement and not a6.porte_deplacement
    assert (a6.montant_acte, a6.part_obligatoire, a6.ticket_moderateur) == \
        (D("61.85"), D("37.11"), D("24.74"))
    (brouillon,) = facturation.preparer_brouillons(patient=m.p2)
    f6 = _emettre_et_envoyer(m, brouillon)
    assert f6.numero == "2026-0006" and f6.total == D("24.74")
    assert f6.destinataire.prenom == "Claire"

    # Mercredi 24/06 : la famille signale que la facture doit aller au fils, Bernard. Une
    # facture émise ne se modifie pas : elle est ANNULÉE (D30, jamais d'avoir), garde son
    # numéro, et ses actes se refacturent sous un nouveau numéro.
    m.h.le(date(2026, 6, 24), heure=10)
    bernard = Contact.objects.create(
        type=TypeContact.AIDANT, civilite="M.", nom="Maquetteau", prenom="Bernard",
        email="bernard.maquetteau@exemple.invalid", telephone_portable="06 99 00 70 02",
        adresse_numero="8", adresse_rue="rue des Essais", code_postal="99200",
        ville="Testeville")
    ContactPatient.objects.create(patient=m.p2, contact=bernard,
                                  role=RoleContact.PAYEUR).definir_payeur_par_defaut()
    with pytest.raises(ValueError):
        facturation.annuler_facture(f6, "   ", m.u)  # motif obligatoire
    f6 = facturation.annuler_facture(f6, "Mauvais payeur : la facture va au fils (fictif)",
                                     m.u)
    assert f6.statut == StatutFacture.ANNULEE and f6.numero == "2026-0006"
    assert not f6.avoirs.exists() and not Compteur.objects.filter(serie="avoir").exists()
    a6.refresh_from_db()
    assert not a6.est_fige
    assert Creance.objects.get(facture=f6).statut == StatutCreance.ANNULEE
    (brouillon,) = facturation.preparer_brouillons(patient=m.p2)
    f7 = _emettre_et_envoyer(m, brouillon)
    assert f7.numero == "2026-0007" and f7.total == D("24.74")
    assert f7.destinataire == bernard and f7.reference_paiement == "MAQUETTEAU Lucien – 2026-0007"
    assert relances.prochaine_action(f6).decision.value.startswith("arretee")  # plus relancée

    # Petite somme (24,74 € < 25,00 €, D42) : relances par e-mail et appel seulement.
    # J+30 (24/07) : relance 1 par e-mail.
    m.h.le(date(2026, 7, 24))
    due = m.revue_exige_le_releve(f7, "relance_1")
    assert due.petite_somme and due.montant == D("24.74")
    assert [d.contact for d in due.destinataires if d.coche] == [bernard]
    r1 = m.valider_relance(due)
    assert [e.canal for e in r1.envois.all()] == [CanalEnvoi.EMAIL]

    # J+45 (samedi 08/08) : relance 2 par e-mail.
    m.h.le(date(2026, 8, 8))
    r2 = m.valider_relance(m.revue_exige_le_releve(f7, "relance_2"))
    assert [e.canal for e in r2.envois.all()] == [CanalEnvoi.EMAIL]

    # J+60 tombe un dimanche (23/08) : rien ; lundi 24/08, relance 3 = tâche d'appel seule,
    # sans courrier (payant).
    m.h.le(date(2026, 8, 23))
    assert date(2026, 8, 23).isoweekday() == 7
    assert [d for d in relances.relances_dues() if d.facture.pk == f7.pk] == []
    m.h.le(date(2026, 8, 24))
    due = m.revue_exige_le_releve(f7, "relance_3")
    assert [c.value for c in due.etape.canaux] == ["tache_appel"]
    r3 = m.valider_relance(due)
    assert not r3.envois.exists()
    appel = Tache.objects.get(cle=relances.cle_appel(f7.pk))
    assert appel.ouverte and appel.champs_saisis["telephone"] == "06 99 00 70 02"

    # J+75 (07/09) : jamais de mise en demeure pour une petite somme, ni d'abandon proposé.
    m.h.le(date(2026, 9, 7))
    assert [d for d in relances.relances_dues() if d.facture.pk == f7.pk] == []
    assert relances.decisions_dues() == []

    # Rappels tous les 30 jours après la relance 3, par e-mail : 23/09, puis 23/10.
    for jour in (date(2026, 9, 23), date(2026, 10, 23)):
        m.h.le(jour - timedelta(days=1))
        assert [d for d in relances.relances_dues() if d.facture.pk == f7.pk] == []
        m.h.le(jour)
        rappel = m.valider_relance(m.revue_exige_le_releve(f7, "rappel"))
        assert [e.canal for e in rappel.envois.all()] == [CanalEnvoi.EMAIL]
    canaux = set(Envoi.objects.filter(objet_type="relances.relance", relances__facture=f7)
                 .values_list("canal", flat=True))
    assert canaux == {CanalEnvoi.EMAIL}  # ni courrier ni recommandé, en tout

    # Lundi 26/10 : l'utilisatrice arrête les relances de cette facture (sa décision, D43).
    m.h.le(date(2026, 10, 26))
    relances.arreter_relances(f7, "Petite somme : famille prévenue par téléphone (fictif)",
                              m.u)
    assert Creance.objects.get(facture=f7).statut == StatutCreance.ABANDONNEE
    for jour in (date(2026, 11, 23), date(2026, 12, 21)):
        m.h.le(jour)
        assert [d for d in relances.relances_dues() if d.facture.pk == f7.pk] == []
    assert Relance.objects.filter(facture=f7, statut=StatutRelance.ENVOYEE).count() == 5
    m.f6, m.f7 = f6, f7


# --- 10. Clôture (lot 0, confidentialité, journal) --------------------------------------


def _compter(cursor) -> dict[str, int]:
    tables = [t for t in connection.introspection.table_names() if not t.startswith("sqlite_")]
    resultat = {}
    for table in sorted(tables):
        cursor.execute(f'SELECT COUNT(*) FROM "{table}"')
        resultat[table] = cursor.fetchone()[0]
    return resultat


def etape_10_cloture(m: Monde):
    m.h.le(date(2027, 1, 4))

    # Sauvegarde chiffrée puis restauration dans un dossier vide : base identique.
    # La base des tests vit en mémoire, dans la transaction du test : on en écrit une copie
    # fichier (l'API backup de SQLite attendrait sans fin le verrou de cette transaction).
    base = m.tmp / "copie-base.sqlite3"
    connection.ensure_connection()
    script = "\n".join(connection.connection.iterdump())
    with closing(sqlite3.connect(base)) as copie:
        copie.executescript(script)
    support = m.tmp / "support-externe"
    support.mkdir()
    fichier = sauvegarde.sauvegarder(
        base=base, documents=Path(settings.DOCUMENTS_DIR), destination=support,
        phrase=PHRASE, maintenant=datetime(2027, 1, 4, 20, 0, tzinfo=tz.utc),
        parametres=ParametresScrypt(log2_n=12))
    rapport = sauvegarde.restaurer(fichier=fichier, phrase=PHRASE, vers=m.tmp / "restauree")
    assert rapport.integrite_base == "ok"
    with connection.cursor() as cursor:
        attendus = _compter(cursor)
    with closing(sqlite3.connect(rapport.base)) as restauree:
        obtenus = _compter(restauree.cursor())
    assert obtenus == attendus
    for modele in registre_apps.get_models():
        with closing(sqlite3.connect(rapport.base)) as restauree:
            (n,) = restauree.execute(f'SELECT COUNT(*) FROM "{modele._meta.db_table}"').fetchone()
        assert n == modele._base_manager.count(), modele._meta.label
    documents = [p for p in Path(settings.DOCUMENTS_DIR).rglob("*") if p.is_file()]
    assert rapport.nombre_documents == len(documents) > 20

    # Export des données du patient 1 (demande d'accès).
    (m.tmp / "exports").mkdir()
    export = exporter_patient(m.p1, m.tmp / "exports", m.u)
    with zipfile.ZipFile(export) as z:
        assert z.namelist()

    # Entretien périodique : chaque fonction passe sans erreur.
    rapport_entretien = entretien.executer_tout()
    assert rapport_entretien.reussi, [(r.chemin, r.erreur) for r in rapport_entretien.en_echec]

    # Journal d'audit : chaque envoi, émission, paiement et export y figure.
    def journalise(actions, objet) -> bool:
        return Journal.objects.filter(action__in=actions, objet_type=objet._meta.label_lower,
                                      objet_id=objet.pk).exists()

    partis = Envoi.objects.filter(statut=StatutEnvoi.ENVOYE)
    assert partis.count() >= 12
    for envoi in partis:
        assert journalise(("envoi_expedie", "envoi_manuel"), envoi), envoi.pk
    numerotees = Facture.objects.exclude(numero="")
    for facture in numerotees:
        assert journalise(("emission_facture",), facture), facture.numero
    paiements = Paiement.objects.all()
    assert paiements.count() == 6  # 3 virements nominatifs, 1 CPAM, 1 acompte, 1 chèque
    for paiement in paiements:
        assert journalise(("rapprochement_valide", "rapprochement_manuel", "cheque_saisi"),
                          paiement), paiement.pk
    assert journalise(("export_patient",), m.p1)
    assert journalise(("export_dossier_recouvrement",), m.f3)

    # Numérotation continue, sans trou ni doublon ; la facture annulée garde son numéro
    # (jamais réutilisé) et aucune pièce d'une autre série n'existe (D30).
    numeros = sorted(numerotees.values_list("numero", flat=True))
    assert numeros == [f"2026-{n:04d}" for n in range(1, len(numeros) + 1)] and len(numeros) == 7
    assert Facture.objects.get(numero="2026-0006").statut == StatutFacture.ANNULEE
    assert not Compteur.objects.filter(serie="avoir").exists()

    # Confidentialité : aucun texte clinique dans les tâches, le journal ni les messages
    # aux familles et aux établissements ; aucun nom de patient dans les tâches et le
    # journal. Les factures et les relances (PDF) ne portent aucun texte clinique.
    libelles = list(Tache.objects.values_list("libelle", flat=True))
    details = [json.dumps(d, ensure_ascii=False) for d in Journal.objects.values_list("detail",
                                                                                      flat=True)]
    for texte in libelles + details:
        assert not any(marqueur in texte for marqueur in MARQUEURS_CLINIQUES), texte
    messages = Envoi.objects.exclude(destinataire__type=TypeContact.MEDECIN)
    assert messages.filter(destinataire__isnull=True).exists()  # établissements
    for envoi in messages:
        assert not any(marqueur in envoi.objet + envoi.corps for marqueur in MARQUEURS_CLINIQUES)
    for html in m.pdf_factures.html + m.pdf_relances.html:
        assert not any(marqueur in html for marqueur in MARQUEURS_CLINIQUES)
    noms = {p.nom.upper() for p in Patient.objects.all()}
    for texte in libelles + details:
        assert not [nom for nom in noms if nom in texte.upper()], texte


# =========================================================================================
# Écarts d'enchaînement trouvés par le scénario : chacun montré par un test qui échoue
# aujourd'hui (xfail strict) — à corriger dans l'application concernée, pas ici.
# =========================================================================================


def _socle_minimal(horloge, jour=date(2026, 3, 2)):
    horloge.le(jour)
    call_command("charger_grille", stdout=StringIO())
    cabinet = ParametresCabinet.charger()
    cabinet.prenom, cabinet.nom, cabinet.iban = "Camille", "Orthofictive", IBAN_FICTIF
    cabinet.bic, cabinet.ordre_cheques = "ABCDFRPPXXX", "Camille Orthofictive"
    cabinet.save()
    return Nomenclature.objects.get(code=CODE_BILAN)


def test_jeu_fictif_importable_a_la_date_du_scenario():
    csv = fictif.lignes_csv(fictif.generer(7), avec_doublons=True)
    rapport = importation.importer(
        etablissements=csv[fictif.ETABLISSEMENTS_CSV], contacts=csv[fictif.CONTACTS_CSV],
        patients=csv[fictif.PATIENTS_CSV], aujourd_hui=date(2026, 3, 1))
    assert rapport.onglets[importation.PATIENTS].ecartes == 2


def test_virement_d_une_facture_a_plusieurs_actes_trouve_sa_facture(horloge, utilisateur):
    bilan = _socle_minimal(horloge)
    site = Lieu.objects.create(nom_affichage="Site fictif du Rapprochement",
                               email_facturation="compta.rapprochement@exemple.invalid",
                               mode_facturation=ModeFacturation.ETABLISSEMENT_MENSUEL,
                               km_aller_retour=D("24"))
    patient = Patient.objects.create(nom="Rapprochard", prenom="Lucienne", lieu_de_vie=site,
                                     date_naissance=date(1934, 5, 5))
    for jour in (date(2026, 3, 5), date(2026, 3, 19)):
        horloge.le(jour)
        enregistrer_acte(Acte(patient=patient, date=jour, visite=visite_pour(jour, site),
                              type=TypeActe.BILAN_INITIAL, nomenclature=bilan))
    horloge.le(date(2026, 4, 1))
    (brouillon,) = facturation_etab.preparer_brouillons_etablissement(
        site, date(2026, 3, 1), date(2026, 3, 31))
    facture = facturation.emettre(brouillon, utilisateur, generer_pdf=FauxPDF())
    facture = facturation.envoyer(facture, facturation.preparer_envoi(facture), utilisateur)
    assert Creance.objects.filter(facture=facture).count() == 2
    horloge.le(date(2026, 4, 8))
    importer_releve(ofx([(horloge.jour, f"{facture.total:.2f}",
                          f"VIR SITE FICTIF FACTURE {facture.numero}", "XF1")]),
                    nom="releve-xfail.ofx", utilisateur=utilisateur)
    ligne = LigneReleve.objects.get(identifiant_banque="XF1")
    assert any(set(p.factures) == {facture} for p in rapprochement.propositions(ligne))


def test_tache_coordonnees_du_payeur_sans_nom_de_patient(horloge):
    _socle_minimal(horloge)
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Coordonnées")
    patient = Patient.objects.create(nom="Coordonnier", prenom="Gaston", lieu_de_vie=lieu,
                                     date_naissance=date(1930, 1, 1))
    fille = Contact.objects.create(type=TypeContact.AIDANT, nom="Coordonnier", prenom="Claire")
    ContactPatient.objects.create(patient=patient, contact=fille, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    libelles = list(Tache.objects.filter(type=Tache.Type.COORDONNEES_MANQUANTES)
                    .values_list("libelle", flat=True))
    assert libelles  # la tâche « obtenir les coordonnées du payeur » existe
    assert not any(patient.nom.upper() in libelle.upper() for libelle in libelles)


def test_acte_regularise_apres_coup_garde_une_issue(horloge, utilisateur):
    bilan = _socle_minimal(horloge)
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive de la Régularisation",
                               km_aller_retour=D("30"))
    medecin = Contact.objects.create(type=TypeContact.MEDECIN, nom="Regulfictif",
                                     prenom="Alexis", email="dr.regul@exemple.invalid",
                                     adeli="990000002")
    patient = Patient.objects.create(nom="Attentiste", prenom="Marcel", lieu_de_vie=lieu,
                                     date_naissance=date(1932, 2, 2), ald=ALD.NON)
    acte = enregistrer_acte(Acte(
        patient=patient, date=J_VISITE, visite=visite_pour(J_VISITE, lieu),
        type=TypeActe.BILAN_INITIAL, nomenclature=bilan, prescripteur=medecin,
        etat_ordonnance=EtatOrdonnance.ABSENTE, carte_vitale=True))
    ordonnance = ordonnances.importer_ordonnance(IMAGE, nom="o.png", patient=patient,
                                                 prescripteur=medecin, actes=[acte],
                                                 date_ordonnance=date(2026, 2, 25))
    renseigner(ordonnance, signature_presente=False)
    ordonnances.controler(ordonnance, utilisateur)
    (demande,) = demandes_medecin.preparer_demandes(utilisateur)
    envoi = demandes_medecin.preparer_envoi(demande, utilisateur)
    service_envois.expedier(service_envois.confirmer(envoi, utilisateur))
    demandes_medecin.synchroniser_envois()

    horloge.le(date(2026, 3, 16))
    (point,) = demande.points.filter(actif=True)
    nouvelle = demandes_medecin.recevoir_ordonnance_corrigee(
        point, IMAGE + b"2", nom="o2.png", date_ordonnance=date(2026, 3, 16))
    renseigner(nouvelle)
    ordonnances.controler(nouvelle, utilisateur)
    acte.refresh_from_db()
    assert acte.circuit == "E"

    horloge.le(date(2026, 4, 15))  # au-delà du second délai (30 jours après l'envoi)
    dues = demandes_medecin.actions_dues()
    propose = any(a.action.value == "proposer_facture_totale" for a in dues) or \
        Tache.objects.filter(cle=demandes_medecin.cle_decision(demande.pk),
                             statut=Tache.Statut.A_FAIRE).exists()
    assert propose
