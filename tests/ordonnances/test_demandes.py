"""Lot 5 : demandes aux médecins (brief §6.3, §6.11 « Tâche d'appel », §7 règle 5,
§12 ligne 5, annexe G)."""
import re
from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from apps.actes.models import Acte
from apps.documents import envois
from apps.documents.models import Envoi, StatutEnvoi
from apps.ordonnances import demandes, services
from apps.ordonnances.models import (
    DemandeMedecin,
    Ordonnance,
    ParametresOrdonnances,
    PointDemande,
    Resolution,
    StatutDemande,
    Verdict,
)
from apps.referentiels.models import ALD
from apps.socle.models import Journal, Tache
from regles.demandes_medecin import ActionDemande, CanalMedecin

from .conftest import DATE_ACTE, renseigner

DATE_ORDONNANCE = date(2026, 2, 20)


def _acte(acte):
    return Acte.objects.get(pk=acte.pk)


def _envoyer(demande, utilisateur):
    """Aperçu confirmé puis expédition simulée, comme depuis l'écran."""
    demande = DemandeMedecin.objects.get(pk=demande.pk)
    envoi = demande.envoi or demandes.preparer_envoi(demande, utilisateur)
    envois.expedier(envois.confirmer(envoi, utilisateur))
    demandes.synchroniser_envois()
    return DemandeMedecin.objects.get(pk=demande.pk)


def _reglage_non():
    """Réglage « accepter une ordonnance datée après le bilan » remis à « non » (D20 :
    oui par défaut), avant toute ordonnance : l'ancien comportement reste testé."""
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(regularisation_posterieure_acceptee=False)


def _boite_vide(donnees):
    boite = donnees / "simulation" / "boite_envoi"
    return not boite.exists() or not any(boite.iterdir())


@pytest.fixture
def en_attente(lieu, creer_patient, creer_acte, ordonnance_controlee):
    """Un acte du médecin donné, ordonnance sans signature : en attente (E)."""

    def _faire(medecin, *, patient=None, **cases):
        patient = patient or creer_patient(lieu)
        acte = creer_acte(patient, prescripteur=medecin)
        cases = {"signature_presente": False, **cases}
        ordonnance, _ = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, **cases)
        return _acte(acte), ordonnance

    return _faire


# --- Critère du brief §12, lot 5 --------------------------------------------------------------


def test_trois_patients_un_seul_courrier(lieu, creer_patient, creer_acte, creer_medecin,
                                         ordonnance_controlee, donnees):
    medecin = creer_medecin(email="dr.unique@exemple.invalid")  # sans ADELI
    p_domicile = creer_patient(lieu, ald=ALD.NON)
    p_signature = creer_patient(lieu, ald=ALD.NON)
    p_ald = creer_patient(lieu, ald=ALD.OUI)
    # Le premier acte saisi porte le déplacement ; aucune ordonnance n'a « à domicile ».
    a_domicile = creer_acte(p_domicile, prescripteur=medecin)
    a_signature = creer_acte(p_signature, prescripteur=medecin)
    a_ald = creer_acte(p_ald, prescripteur=medecin)
    ordonnance_controlee(p_domicile, actes=[a_domicile], prescripteur=medecin,
                         mention_a_domicile=False)
    ordonnance_controlee(p_signature, actes=[a_signature], prescripteur=medecin,
                         signature_presente=False, mention_a_domicile=False)
    ordonnance_controlee(p_ald, actes=[a_ald], prescripteur=medecin, zone_ald="hors_ald",
                         mention_a_domicile=False)
    assert {_acte(a).circuit for a in (a_domicile, a_signature, a_ald)} == {"E"}
    # Décision D90 : aucune ordonnance n'a la mention ; l'acte dont on la demande porte
    # le déplacement en attendant, il le facturera au retour de l'ordonnance.
    visite = _acte(a_domicile).visite
    assert _acte(a_domicile).porte_deplacement
    assert not _acte(a_signature).porte_deplacement and not _acte(a_ald).porte_deplacement
    assert visite.acte_porteur_id == visite.acte_porteur_prevu_id == a_domicile.pk
    assert visite.mention_a_domicile_a_demander

    touchees = demandes.preparer_demandes()
    assert len(touchees) == 1
    assert DemandeMedecin.objects.count() == 1
    demande = touchees[0]
    assert demande.medecin_id == medecin.pk and demande.statut == StatutDemande.A_ENVOYER
    assert demande.points.filter(actif=True).count() == 3
    assert demande.demande_adeli

    courrier = demandes.composer(demande)
    corps = courrier.corps
    lignes = {p.reference: next(l for l in corps.splitlines() if p.reference in l)
              for p in (p_domicile, p_signature, p_ald)}
    assert "mention « à domicile »" in lignes[p_domicile.reference]
    assert "signature" in lignes[p_signature.reference]
    assert "à domicile" not in lignes[p_signature.reference]  # pas porteur du déplacement
    assert "ALD" in lignes[p_ald.reference]
    assert "à domicile" not in lignes[p_ald.reference]
    assert "ordonnance de régularisation, datée du jour où vous la rédigez" in corps
    assert "numéro ADELI" in corps
    assert lieu.nom_affichage in corps

    autorisees = {DATE_ACTE.strftime("%d/%m/%Y"), DATE_ORDONNANCE.strftime("%d/%m/%Y")}
    autorisees |= {p.date_naissance.strftime("%d/%m/%Y") for p in (p_domicile, p_signature, p_ald)}
    assert set(re.findall(r"\d{2}/\d{2}/\d{4}", corps)) <= autorisees
    assert not re.search(r"\d{4}-\d{2}-\d{2}", corps)

    envoi = demandes.preparer_envoi(demande)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER and envoi.canal == "email"
    assert envoi.pieces.count() == 3
    demande.refresh_from_db()
    assert demande.corps == envoi.corps and demande.objet == envoi.objet
    assert _boite_vide(donnees)  # rien n'est parti


def test_a_domicile_non_demandee_si_un_autre_acte_porte_le_deplacement(
        lieu, creer_patient, creer_acte, medecin, ordonnance_controlee):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    a1 = creer_acte(p1, prescripteur=medecin)
    a2 = creer_acte(p2, prescripteur=medecin)
    ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False,
                         signature_presente=False)
    ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=True)
    demande = demandes.preparer_demandes()[0]
    point = demande.points.get()
    assert point.acte_id == a1.pk
    assert point.non_conformites == ["signature_absente"]
    assert "à domicile" not in demandes.composer(demande).corps


# --- Canal et tâche d'appel ------------------------------------------------------------------


def test_sans_email_ni_apicrypt_tache_d_appel_puis_envoi_apres_saisie(
        creer_medecin, en_attente, utilisateur, donnees):
    medecin = creer_medecin(adeli="123456789")
    acte, _ = en_attente(medecin)
    demande = demandes.preparer_demandes()[0]

    assert demandes.preparer_envoi(demande) is None
    assert not Envoi.objects.exists()
    tache = Tache.objects.get(cle=demandes.cle_appel(medecin.pk), statut=Tache.Statut.A_FAIRE)
    assert tache.type == Tache.Type.APPEL and tache.url_cible == ""
    assert acte.patient.nom.lower() not in tache.libelle.lower()
    demande.refresh_from_db()
    assert demande.tache_appel_id == tache.pk
    assert demandes.preparer_envoi(demande) is None  # idempotent
    assert Tache.objects.filter(cle=demandes.cle_appel(medecin.pk)).count() == 1
    fiche = demandes.fiche_appel(demande)
    assert fiche["numero"] == medecin.telephone_secretariat
    assert fiche["patients"] == [acte.patient.reference]
    assert list(demandes.medecins_a_appeler()) == [medecin]

    # Adresse obtenue pendant l'appel, saisie sur la fiche du médecin.
    medecin.email = "secretariat.fictif@exemple.invalid"
    medecin.save()
    demande.refresh_from_db()
    assert demande.envoi is not None and demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    assert demande.canal == "email"
    assert _boite_vide(donnees)
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    valider = Tache.objects.get(cle=demandes.cle_valider(demande.pk))
    assert valider.ouverte and valider.type == Tache.Type.DEMANDE_MEDECIN

    demande = _envoyer(demande, utilisateur)
    assert demande.statut == StatutDemande.ENVOYEE and demande.envoyee_le is not None
    valider.refresh_from_db()
    assert not valider.ouverte
    assert not _boite_vide(donnees)  # parti en simulation


def test_email_avant_apicrypt_par_defaut(creer_medecin):
    """Décision D22 : par défaut, e-mail, Apicrypt, MSSanté, puis courrier."""
    medecin = creer_medecin(email="a@exemple.invalid", apicrypt="a@apicrypt.invalid")
    assert demandes.canal_pour(medecin) is CanalMedecin.EMAIL
    assert demandes.ordre_du_medecin(medecin) == (
        CanalMedecin.EMAIL, CanalMedecin.APICRYPT, CanalMedecin.MSSANTE, CanalMedecin.COURRIER)


def test_canal_prefere_respecte(creer_medecin):
    medecin = creer_medecin(email="a@exemple.invalid", apicrypt="a@apicrypt.invalid",
                            canal_prefere="email")
    assert demandes.canal_pour(medecin) is CanalMedecin.EMAIL
    # Canal préféré sans adresse : l'ordre des paramètres s'applique.
    sans = creer_medecin(email="b@exemple.invalid", canal_prefere="apicrypt")
    assert demandes.canal_pour(sans) is CanalMedecin.EMAIL


def test_ordre_des_canaux_modifiable(creer_medecin, en_attente):
    parametres = ParametresOrdonnances.charger()
    parametres.ordre_canaux = ["apicrypt", "email", "mssante", "courrier"]
    parametres.full_clean()
    parametres.save()
    medecin = creer_medecin(email="a@exemple.invalid", apicrypt="a@apicrypt.invalid",
                            adeli="123456789")
    assert demandes.canal_pour(medecin) is CanalMedecin.APICRYPT
    # Un ordre incomplet est complété par les moyens manquants (ordre de la décision D22).
    parametres.ordre_canaux = ["email", "apicrypt"]
    parametres.full_clean()
    parametres.save()
    assert demandes.ordre_par_defaut() == ["email", "apicrypt", "mssante", "courrier"]
    assert demandes.canal_pour(medecin) is CanalMedecin.EMAIL
    en_attente(medecin)
    envoi = demandes.preparer_envoi(demandes.preparer_demandes()[0])
    assert envoi.canal == "email"
    assert "répondre par e-mail" in envoi.corps


def test_envoi_apicrypt_note_a_la_main(creer_medecin, en_attente, utilisateur):
    medecin = creer_medecin(apicrypt="dr@apicrypt.invalid", adeli="123456789")
    en_attente(medecin)
    demande = demandes.preparer_demandes()[0]
    envoi = demandes.preparer_envoi(demande)
    assert envoi.canal == "apicrypt" and "répondre par Apicrypt" in envoi.corps
    envois.enregistrer_envoi_manuel(envoi, utilisateur)  # envoyé depuis APImail
    assert demandes.marquer_envoyee(demande).statut == StatutDemande.ENVOYEE


# --- ADELI -----------------------------------------------------------------------------------


def test_demande_d_adeli_seule(creer_medecin):
    medecin = creer_medecin(email="dr@exemple.invalid")
    demande = demandes.preparer_demande_adeli(medecin)
    assert demande.demande_adeli and not demande.points.exists()
    assert demandes.preparer_demande_adeli(medecin).pk == demande.pk
    courrier = demandes.composer(demande)
    assert courrier.objet == ParametresOrdonnances.charger().objet_adeli_seul
    assert "Pourriez-vous me communiquer votre numéro ADELI" in courrier.corps
    assert demandes.preparer_envoi(demande).statut == StatutEnvoi.A_CONFIRMER

    avec = creer_medecin(email="x@exemple.invalid", adeli="123456789")
    assert demandes.preparer_demande_adeli(avec) is None


def test_adeli_ajoutee_a_une_demande_de_corrections(creer_medecin, en_attente):
    medecin = creer_medecin(email="dr@exemple.invalid")
    en_attente(medecin)
    demande = demandes.preparer_demandes()[0]
    assert demande.demande_adeli
    assert "aussi me communiquer votre numéro ADELI" in demandes.composer(demande).corps
    # Une demande d'ADELI seule complète la même demande, sans doublon.
    assert demandes.preparer_demande_adeli(medecin).pk == demande.pk
    assert DemandeMedecin.objects.count() == 1


def test_adeli_saisi_entre_temps_retire(creer_medecin, en_attente, donnees):
    medecin = creer_medecin(email="dr@exemple.invalid")
    en_attente(medecin)
    demande = demandes.preparer_demandes()[0]
    ancien = demandes.preparer_envoi(demande)
    assert "ADELI" in ancien.corps

    medecin.adeli = "987654321"
    medecin.save()
    demande.refresh_from_db()
    ancien.refresh_from_db()
    assert not demande.demande_adeli
    assert ancien.statut == StatutEnvoi.ANNULE
    assert demande.envoi_id != ancien.pk and demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    assert "ADELI" not in demande.envoi.corps
    assert Tache.objects.get(cle=demandes.cle_valider(demande.pk)).ouverte
    assert _boite_vide(donnees)


def test_adeli_seule_saisie_avant_envoi_annule_la_demande(creer_medecin):
    medecin = creer_medecin(email="dr@exemple.invalid")
    demande = demandes.preparer_demande_adeli(medecin)
    medecin.adeli = "987654321"
    medecin.save()
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ANNULEE


# --- Pas de doublon ---------------------------------------------------------------------------


def test_pas_de_doublon_et_demande_completee(lieu, creer_patient, medecin, en_attente, utilisateur):
    a1, _ = en_attente(medecin)
    premiere = demandes.preparer_demandes()
    assert demandes.preparer_demandes() == []
    assert DemandeMedecin.objects.count() == 1
    assert PointDemande.objects.count() == 1

    a2, _ = en_attente(medecin)
    completee = demandes.preparer_demandes()
    assert [d.pk for d in completee] == [premiere[0].pk]
    assert DemandeMedecin.objects.count() == 1
    assert PointDemande.objects.filter(demande=premiere[0]).count() == 2

    # Courrier déjà préparé puis complété : l'envoi périmé est annulé et refait.
    demande = DemandeMedecin.objects.get()
    ancien = demandes.preparer_envoi(demande)
    a3, _ = en_attente(medecin)
    demandes.preparer_demandes(utilisateur)
    ancien.refresh_from_db()
    demande.refresh_from_db()
    assert ancien.statut == StatutEnvoi.ANNULE
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    assert all(_acte(a).patient.reference in demande.envoi.corps for a in (a1, a2, a3))

    # Après l'envoi, un nouvel acte part dans une nouvelle demande ; les anciens n'y sont pas.
    _envoyer(demande, utilisateur)
    a4, _ = en_attente(medecin)
    nouvelle = demandes.preparer_demandes()
    assert len(nouvelle) == 1 and nouvelle[0].pk != demande.pk
    assert list(nouvelle[0].points.values_list("acte_id", flat=True)) == [a4.pk]
    for acte in (a1, a2, a3, a4):
        assert PointDemande.objects.filter(acte=acte, actif=True).count() == 1


def test_un_acte_dans_une_seule_demande_ouverte_contrainte(medecin, creer_medecin, en_attente):
    acte, _ = en_attente(medecin)
    demandes.preparer_demandes()
    autre = DemandeMedecin.objects.create(medecin=creer_medecin(email="z@exemple.invalid"))
    with pytest.raises(IntegrityError), transaction.atomic():
        PointDemande.objects.create(demande=autre, patient=acte.patient, acte=acte)
    assert not demandes.actes_en_attente().filter(pk=acte.pk).exists()


def test_acte_sans_medecin_tache_prescripteur(lieu, creer_patient, creer_acte, ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    ordonnance_controlee(patient, actes=[acte], signature_presente=False)
    assert demandes.preparer_demandes() == []
    tache = Tache.objects.get(cle=demandes.cle_prescripteur(acte.pk))
    assert tache.type == Tache.Type.ORDONNANCE and tache.ouverte


def test_ordonnance_absente_demande_une_ordonnance(lieu, creer_patient, creer_acte, medecin):
    patient = creer_patient(lieu, medecin=medecin)
    acte = creer_acte(patient)  # aucune ordonnance : médecin traitant à défaut
    demande = demandes.preparer_demandes()[0]
    assert demande.medecin_id == medecin.pk
    point = demande.points.get()
    assert point.ordonnance is None and point.demande_ordonnance
    corps = demandes.composer(demande).corps
    assert "sans ordonnance" in corps
    assert "Bilan des fonctions oro-myo-faciales" in corps
    assert "à domicile" in corps  # seul acte de la visite, porteur sans mention
    assert acte.pk == point.acte_id


def test_ordonnance_non_controlee_pas_de_demande(lieu, creer_patient, creer_acte, importer, medecin):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    importer(patient, actes=[acte])  # à contrôler
    assert demandes.preparer_demandes() == []


def test_seul_defaut_de_date_relative_rien_a_demander(lieu, creer_patient, creer_acte, medecin,
                                                     ordonnance_controlee):
    _reglage_non()
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                         date_ordonnance=date(2026, 3, 10))
    assert _acte(acte).circuit == "E"
    assert demandes.preparer_demandes() == []  # jamais demander d'antidater


# --- Suivi avec une horloge simulée -----------------------------------------------------------


def test_suivi_relance_puis_proposition_jamais_de_bascule_automatique(
        horloge, medecin, en_attente, utilisateur):
    acte, _ = en_attente(medecin)
    demande = _envoyer(demandes.preparer_demandes()[0], utilisateur)
    assert demande.statut == StatutDemande.ENVOYEE

    assert demandes.actions_dues(date(2026, 3, 5)) == []

    dues = demandes.actions_dues(date(2026, 3, 12))
    assert [d.action for d in dues] == [ActionDemande.RELANCER]
    relance = dues[0].envoi
    assert relance.statut == StatutEnvoi.A_CONFIRMER
    assert relance.objet.startswith("Relance :") and relance.corps == demande.corps
    assert relance.pieces.count() == demande.envoi.pieces.count()
    assert dues[0].tache.cle == demandes.cle_relance(demande.pk)
    # Idempotent : pas de seconde relance préparée.
    assert demandes.actions_dues(date(2026, 3, 13))[0].envoi.pk == relance.pk
    assert Envoi.objects.count() == 2

    horloge.avancer(days=11)
    envois.expedier(envois.confirmer(relance, utilisateur))
    demandes.synchroniser_envois()
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.RELANCEE
    assert demandes.actions_dues(date(2026, 3, 20)) == []

    dues = demandes.actions_dues(date(2026, 4, 1))
    assert [d.action for d in dues] == [ActionDemande.PROPOSER_FACTURE_TOTALE]
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.SANS_REPONSE
    decision = Tache.objects.get(cle=demandes.cle_decision(demande.pk))
    assert decision.ouverte
    acte = _acte(acte)
    assert acte.circuit == "E" and not acte.bascule_payeur_decidee  # proposé, pas décidé

    with pytest.raises(ValueError):
        demandes.basculer_vers_payeur(acte, None)
    acte = demandes.basculer_vers_payeur(acte, utilisateur)
    assert acte.circuit == "F"
    assert acte.part_payeur == acte.montant_acte + acte.indemnite_forfaitaire + acte.indemnite_kilometrique
    point = PointDemande.objects.get(acte=acte)
    assert not point.actif and point.resolution == Resolution.BASCULE_PAYEUR
    decision.refresh_from_db()
    assert not decision.ouverte
    assert Journal.objects.filter(action="acte_bascule_payeur", objet_id=acte.pk).exists()


# --- Réception --------------------------------------------------------------------------------


def test_reponse_ald_met_a_jour_la_fiche_et_debloque(lieu, creer_patient, creer_acte, medecin,
                                                    ordonnance_controlee, utilisateur):
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, zone_ald="ald")
    assert _acte(acte).circuit == "E"
    demande = _envoyer(demandes.preparer_demandes()[0], utilisateur)
    point = demande.points.get()
    assert point.question_ald and not point.demande_ordonnance

    demandes.repondre_ald(point, True, utilisateur)
    patient.refresh_from_db()
    assert patient.ald == ALD.OUI
    assert _acte(acte).circuit == "C"
    point.refresh_from_db()
    assert not point.actif and point.resolution == Resolution.REPONDU
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ORDONNANCE_RECUE
    entree = Journal.objects.get(action="patient_ald_renseignee")
    assert "oui" not in str(entree.detail).lower()


def test_ordonnance_corrigee_conforme_resout_le_point(medecin, en_attente, utilisateur):
    parametres = ParametresOrdonnances.charger()
    parametres.regularisation_posterieure_acceptee = True  # CPAM qui accepte (§14)
    parametres.save()
    acte, initiale = en_attente(medecin)
    demande = _envoyer(demandes.preparer_demandes()[0], utilisateur)
    point = demande.points.get()
    avant = Ordonnance.objects.filter(pk=initiale.pk).values().get()

    corrigee = demandes.recevoir_ordonnance_corrigee(
        point, b"\x89PNG corrigee fictive", nom="corrigee.png", date_ordonnance=date(2026, 3, 20),
        utilisateur=utilisateur,
    )
    assert corrigee.pk != initiale.pk and corrigee.remplace_id == initiale.pk
    assert corrigee.verdict == Verdict.A_CONTROLER
    point.refresh_from_db()
    assert point.actif  # pas encore contrôlée

    renseigner(corrigee)
    services.controler(corrigee, utilisateur)
    assert _acte(acte).circuit == "D"
    point.refresh_from_db()
    assert not point.actif and point.ordonnance_recue_id == corrigee.pk
    assert point.resolution == Resolution.REPONDU
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ORDONNANCE_RECUE
    apres = Ordonnance.objects.filter(pk=initiale.pk).values().get()
    assert {k: v for k, v in apres.items() if k != "modifie_le"} == \
        {k: v for k, v in avant.items() if k != "modifie_le"}


def test_ordonnance_corrigee_datee_apres_l_acte_reste_en_attente_si_reglage_non(
        medecin, en_attente, utilisateur):
    _reglage_non()
    acte, _ = en_attente(medecin)
    demande = _envoyer(demandes.preparer_demandes()[0], utilisateur)
    point = demande.points.get()
    corrigee = demandes.recevoir_ordonnance_corrigee(
        point, b"\x89PNG corrigee", nom="corrigee.png", date_ordonnance=date(2026, 3, 20))
    renseigner(corrigee)
    resultat = services.controler(corrigee)
    assert resultat.non_conformites == (services.NonConformite.DATE_POSTERIEURE_A_L_ACTE,)
    assert _acte(acte).circuit == "E"  # en attente de la décision CPAM (§6.3, §14)
    point.refresh_from_db()
    assert not point.actif
    assert DemandeMedecin.objects.get(pk=demande.pk).statut == StatutDemande.ORDONNANCE_RECUE
    assert demandes.preparer_demandes() == []


def test_ordonnance_avant_visite_demandee_avec_l_acte_prevu(lieu, creer_patient, importer, medecin,
                                                          grille):
    from apps.actes.models import Nomenclature

    patient = creer_patient(lieu)
    ordonnance = importer(patient, prescripteur=medecin)
    renseigner(ordonnance, signature_presente=False)
    services.controler(ordonnance)
    assert demandes.preparer_demandes() == []
    assert Tache.objects.get(cle=demandes.cle_acte_prevu(ordonnance.pk)).ouverte

    ordonnance.refresh_from_db()
    ordonnance.nomenclature_prevue = Nomenclature.objects.get(code="BILAN_OMF_ORALITE")
    ordonnance.save(update_fields=["nomenclature_prevue"])
    demande = demandes.preparer_demandes()[0]
    point = demande.points.get()
    assert point.acte is None and point.ordonnance_id == ordonnance.pk
    corps = demandes.composer(demande).corps
    assert "je vais réaliser dans les prochains jours" in corps and "bilan à réaliser" in corps
    # Décision D114 : « une ordonnance de régularisation », sans date imposée ni « déjà fait ».
    assert "une ordonnance de régularisation ?" in corps
    assert "nouvelle ordonnance" not in corps
    assert "datée" not in corps and "déjà" not in corps


# --- Libellés, journal, migrations ------------------------------------------------------------


def test_libelles_et_journal_sans_nom_de_patient(creer_medecin, en_attente, utilisateur, horloge):
    medecin = creer_medecin()
    acte, _ = en_attente(medecin)
    demande = demandes.preparer_demandes()[0]
    demandes.preparer_envoi(demande)
    medecin.email = "dr@exemple.invalid"
    medecin.save()
    _envoyer(demande, utilisateur)
    demandes.actions_dues(date(2026, 3, 13))
    demandes.actions_dues(date(2026, 4, 2))
    patient = acte.patient
    for libelle in Tache.objects.values_list("libelle", flat=True):
        assert patient.nom.lower() not in libelle.lower()
        assert patient.prenom.lower() not in libelle.lower()
    for entree in Journal.objects.all():
        texte = f"{entree.action} {entree.detail}".lower()
        assert patient.nom.lower() not in texte and patient.prenom.lower() not in texte


def test_suppression_refusee(medecin, en_attente):
    from django.core.exceptions import ValidationError

    en_attente(medecin)
    demande = demandes.preparer_demandes()[0]
    with pytest.raises(ValidationError):
        demande.delete()
    with pytest.raises(ValidationError):
        demande.points.get().delete()
    with pytest.raises(ValidationError):
        DemandeMedecin.objects.all().delete()


def test_migrations_a_jour(db):
    call_command("makemigrations", "ordonnances", check=True, dry_run=True, stdout=StringIO())
