"""Lot 5 : capture et contrôle des ordonnances (brief §6.3, §7 « Contrôle des ordonnances »)."""
from datetime import date, datetime, timezone as tz
from decimal import Decimal as D
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

from apps.actes.models import Acte, BasePriseEnCharge, EtatOrdonnance, Realisation
from apps.actes.services import enregistrer_acte
from apps.documents.models import Document
from apps.documents.stockage import ouvrir
from apps.documents.pdf import empreinte_fichier
from apps.ordonnances import services
from apps.ordonnances.models import Ordonnance, ParametresOrdonnances, Verdict
from apps.referentiels.models import ALD
from apps.socle.models import Journal, Tache
from regles.circuits import ALDPatient
from regles.ordonnances import NonConformite

from .conftest import IMAGE, renseigner
from apps.actes.reglages import regler_acces_direct


def _acte(acte):
    return Acte.objects.get(pk=acte.pk)


# --- Capture : le scan d'origine n'est jamais modifié ---------------------------------------


def test_import_range_le_scan_tel_quel(lieu, creer_patient, importer, medecin):
    patient = creer_patient(lieu)
    ordonnance = importer(patient, prescripteur=medecin)
    assert ordonnance.verdict == Verdict.A_CONTROLER
    assert ordonnance.document.type == "ordonnance"
    assert ordonnance.document.patient_id == patient.pk
    chemin = ouvrir(ordonnance.document)
    assert chemin.read_bytes() == IMAGE
    assert patient.reference in chemin.as_posix()  # rangé dans le dossier du patient
    assert Journal.objects.filter(action="ordonnance_importee", objet_id=ordonnance.pk).exists()


def test_scan_jamais_modifie_controle_export_correction(lieu, creer_patient, creer_acte, importer,
                                                        medecin):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    empreinte = ordonnance.document.empreinte
    chemin = ordonnance.document.chemin_absolu

    renseigner(ordonnance, signature_presente=False)
    services.controler(ordonnance)
    export = services.enregistrer_export(ordonnance, b"\x89PNG redressee", nom="scor.png")
    ordonnance.refresh_from_db()
    assert ordonnance.document_export_id == export.pk != ordonnance.document_id
    assert export.empreinte != empreinte

    corrigee = importer(patient, actes=[acte], prescripteur=medecin, contenu=b"\x89PNG corrigee",
                        remplace=ordonnance)
    renseigner(corrigee)
    services.controler(corrigee)

    document = Document.objects.get(pk=ordonnance.document_id)
    assert document.empreinte == empreinte
    assert empreinte_fichier(chemin) == empreinte
    assert ouvrir(document).read_bytes() == IMAGE
    assert corrigee.pk != ordonnance.pk and corrigee.remplace_id == ordonnance.pk
    assert corrigee.document_id != ordonnance.document_id


def test_le_fichier_d_un_scan_ne_se_reecrit_pas(lieu, creer_patient, importer):
    ordonnance = importer(creer_patient(lieu))
    document = ordonnance.document
    document.empreinte = "0" * 64
    with pytest.raises(ValidationError):
        document.save()


def test_suppression_refusee(lieu, creer_patient, importer):
    ordonnance = importer(creer_patient(lieu))
    with pytest.raises(ValidationError):
        ordonnance.delete()
    with pytest.raises(ValidationError):
        Ordonnance.objects.all().delete()


# --- Contrôle -------------------------------------------------------------------------------


def test_cases_incompletes_refusees(lieu, creer_patient, creer_acte, importer):
    patient = creer_patient(lieu)
    ordonnance = importer(patient, actes=[creer_acte(patient)])
    with pytest.raises(services.ControleIncomplet):
        services.controler(ordonnance)
    renseigner(ordonnance, zone_ald="")
    with pytest.raises(services.ControleIncomplet):
        services.controler(ordonnance)
    renseigner(ordonnance, libelle_conforme=None)
    with pytest.raises(services.ControleIncomplet):
        services.controler(ordonnance)
    ordonnance.refresh_from_db()
    assert ordonnance.verdict == Verdict.A_CONTROLER


def test_conforme_hors_ald_passe_de_e_a_d(lieu, creer_patient, creer_acte, ordonnance_controlee,
                                         medecin):
    patient = creer_patient(lieu, ald=ALD.NON)
    acte = creer_acte(patient, prescripteur=medecin)
    assert acte.circuit == "E" and acte.part_cpam == D("0")
    ordonnance, resultat = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin)
    assert resultat.conforme and ordonnance.verdict == Verdict.CONFORME
    acte = _acte(acte)
    assert acte.etat_ordonnance == EtatOrdonnance.CONFORME
    assert acte.zone_ald_ordonnance == "hors_ald"
    assert acte.mention_a_domicile is True
    assert acte.circuit == "D"
    assert acte.montant_acte == D("88.37")
    assert acte.part_cpam > 0 and acte.part_payeur > 0


def test_conforme_ald_concordante_passe_en_c(lieu, creer_patient, creer_acte, ordonnance_controlee):
    patient = creer_patient(lieu, ald=ALD.OUI)
    acte = creer_acte(patient)
    ordonnance_controlee(patient, actes=[acte], zone_ald="ald")
    acte = _acte(acte)
    assert acte.circuit == "C"
    assert acte.part_cpam == acte.montant_acte + acte.indemnite_forfaitaire + acte.indemnite_kilometrique


def test_non_conforme_reste_en_e_avec_tous_les_motifs(lieu, creer_patient, creer_acte,
                                                     ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    ordonnance, resultat = ordonnance_controlee(
        patient, actes=[acte], signature_presente=False, libelle_conforme=False,
        mention_a_domicile=False,
    )
    assert resultat.non_conformites == (
        NonConformite.SIGNATURE_ABSENTE,
        NonConformite.LIBELLE_ABSENT_OU_INEXACT,
        NonConformite.MENTION_A_DOMICILE_ABSENTE,  # seul acte de la visite : porteur
    )
    assert ordonnance.verdict == Verdict.NON_CONFORME
    assert ordonnance.non_conformites == [nc.value for nc in resultat.non_conformites]
    acte = _acte(acte)
    assert acte.circuit == "E" and acte.etat_ordonnance == EtatOrdonnance.NON_CONFORME
    tache = Tache.objects.get(cle=services.cle_tache_ordonnance(acte.pk))
    assert tache.ouverte and tache.type == Tache.Type.ORDONNANCE


def test_ald_discordante_question_et_reste_en_e(lieu, creer_patient, creer_acte,
                                               ordonnance_controlee):
    patient = creer_patient(lieu, ald=ALD.OUI)
    acte = creer_acte(patient)
    ordonnance, resultat = ordonnance_controlee(patient, actes=[acte], zone_ald="hors_ald")
    assert resultat.conforme and resultat.question_ald
    assert ordonnance.question_ald
    assert _acte(acte).circuit == "E"


def test_tache_ordonnance_close_quand_l_acte_sort_de_l_attente(lieu, creer_patient, creer_acte,
                                                              ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    cle = services.cle_tache_ordonnance(acte.pk)
    assert Tache.objects.get(cle=cle).ouverte
    ordonnance_controlee(patient, actes=[acte])
    assert Tache.objects.get(cle=cle).statut == Tache.Statut.FAITE


def test_acte_fige_non_modifie(lieu, creer_patient, creer_acte, importer):
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    Acte.objects.filter(pk=acte.pk).update(fige_le=datetime(2026, 3, 5, tzinfo=tz.utc))
    avant = Acte.objects.filter(pk=acte.pk).values().get()
    ordonnance = importer(patient, actes=[acte])
    renseigner(ordonnance)
    resultat = services.controler(ordonnance)
    assert resultat.actes_figes == (acte.pk,)
    assert services.SIGNAL_ACTE_FIGE in resultat.signalements
    apres = Acte.objects.filter(pk=acte.pk).values().get()
    assert apres == avant


def test_ordonnance_recue_avant_la_visite_controlee_sans_acte(lieu, creer_patient, importer):
    patient = creer_patient(lieu)
    ordonnance = importer(patient, date_ordonnance=date(2026, 2, 25))
    renseigner(ordonnance, signature_presente=False, mention_a_domicile=False)
    resultat = services.controler(ordonnance)
    # Sans acte : pas de date relative contrôlée, pas de mention « à domicile » exigée.
    assert resultat.non_conformites == (NonConformite.SIGNATURE_ABSENTE,)
    assert set(resultat.par_acte) == {None}
    ordonnance.refresh_from_db()
    assert ordonnance.controles == {services.CLE_SANS_ACTE: {
        "non_conformites": ["signature_absente"], "question_ald": False}}


def test_lier_acte_apres_coup_relance_le_controle(lieu, creer_patient, creer_acte, importer):
    patient = creer_patient(lieu)
    ordonnance = importer(patient, date_ordonnance=date(2026, 2, 25))
    renseigner(ordonnance)
    services.controler(ordonnance)
    acte = creer_acte(patient)
    assert _acte(acte).circuit == "E"
    resultat = services.lier_acte(ordonnance, acte)
    assert resultat is not None and resultat.conforme
    assert _acte(acte).circuit == "D"


def test_lier_acte_d_un_autre_patient_refuse(lieu, creer_patient, creer_acte, importer):
    ordonnance = importer(creer_patient(lieu))
    with pytest.raises(services.OrdonnanceInvalide):
        services.lier_acte(ordonnance, creer_acte(creer_patient(lieu)))


def test_ordonnance_datee_apres_l_acte_acceptee_par_defaut(lieu, creer_patient, creer_acte,
                                                          ordonnance_controlee):
    """Décision D20 : une ordonnance datée après le bilan est acceptée par défaut."""
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    _, resultat = ordonnance_controlee(patient, actes=[acte], date_ordonnance=date(2026, 3, 10))
    assert resultat.conforme and resultat.non_conformites == ()
    assert _acte(acte).circuit == "D"
    assert services.motifs_attente_cpam(_acte(acte)) == ()


def test_ordonnance_datee_apres_l_acte_non_conforme_si_reglage_non(
        lieu, creer_patient, creer_acte, ordonnance_controlee):
    """Réglage remis à « non » : l'ancien comportement reste en place."""
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(regularisation_posterieure_acceptee=False)
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    _, resultat = ordonnance_controlee(patient, actes=[acte], date_ordonnance=date(2026, 3, 10))
    assert resultat.non_conformites == (NonConformite.DATE_POSTERIEURE_A_L_ACTE,)
    assert _acte(acte).circuit == "E"

    parametres = ParametresOrdonnances.charger()
    parametres.regularisation_posterieure_acceptee = True
    parametres.save()
    resultat = services.controler(Ordonnance.objects.get(pk=resultat.ordonnance.pk))
    assert resultat.conforme
    assert _acte(acte).circuit == "D"


def test_ald_inconnue_suit_ordonnance_ne_modifie_pas_la_fiche(lieu, creer_patient, creer_acte,
                                                             ordonnance_controlee):
    parametres = ParametresOrdonnances.charger()
    parametres.ald_inconnue_suit_ordonnance = True
    parametres.save()
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    acte = creer_acte(patient)
    _, resultat = ordonnance_controlee(patient, actes=[acte], zone_ald="ald")
    assert resultat.ald_deduite is ALDPatient.OUI
    assert services.SIGNAL_ALD_DEDUITE in resultat.signalements
    patient.refresh_from_db()
    assert patient.ald == ALD.INCONNUE


# --- « À domicile » : seulement pour l'acte porteur (§7 règle 4) ------------------------------


def test_a_domicile_non_demandee_si_un_autre_acte_porte_le_deplacement(
        lieu, creer_patient, creer_acte, ordonnance_controlee):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    premier = creer_acte(p1)  # premier saisi : porteur par défaut
    second = creer_acte(p2)

    # L'ordonnance du premier n'a pas la mention : il porte le déplacement → mention exigée.
    ord1, r1 = ordonnance_controlee(p1, actes=[premier], mention_a_domicile=False)
    assert NonConformite.MENTION_A_DOMICILE_ABSENTE in r1.non_conformites

    # L'ordonnance du second a la mention : il porte désormais le déplacement, et le premier
    # est recontrôlé sans exiger la mention.
    _, r2 = ordonnance_controlee(p2, actes=[second], mention_a_domicile=True)
    assert r2.conforme
    second, premier = _acte(second), _acte(premier)
    assert second.porte_deplacement and not premier.porte_deplacement
    ord1.refresh_from_db()
    assert ord1.verdict == Verdict.CONFORME
    assert premier.circuit == "D" and second.circuit == "D"


def test_a_domicile_deja_portee_avant_controle(lieu, creer_patient, creer_acte,
                                              ordonnance_controlee):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    a1 = creer_acte(p1)
    a2 = creer_acte(p2)
    ordonnance_controlee(p1, actes=[a1], mention_a_domicile=True)
    _, resultat = ordonnance_controlee(p2, actes=[a2], mention_a_domicile=False)
    assert NonConformite.MENTION_A_DOMICILE_ABSENTE not in resultat.non_conformites
    assert resultat.conforme


# --- Accès direct (§6.3) ---------------------------------------------------------------------


def _taches_acces_direct(acte):
    return {
        cle: list(Tache.objects.filter(cle=cle).values_list("statut", flat=True))
        for cle in (services.cle_tache_crbo(acte.pk), services.cle_tache_dmp(acte.pk))
    }


def test_acces_direct_ouvre_crbo_et_dmp_idempotent(lieu, creer_patient, creer_acte):
    regler_acces_direct(True)
    patient = creer_patient(lieu)
    acte = creer_acte(patient, base_prise_en_charge=BasePriseEnCharge.ACCES_DIRECT)
    assert _taches_acces_direct(acte) == {
        services.cle_tache_crbo(acte.pk): ["a_faire"],
        services.cle_tache_dmp(acte.pk): ["a_faire"],
    }
    assert Tache.objects.get(cle=services.cle_tache_crbo(acte.pk)).type == Tache.Type.CRBO
    assert Tache.objects.get(cle=services.cle_tache_dmp(acte.pk)).type == Tache.Type.DMP
    enregistrer_acte(_acte(acte))
    services.synchroniser_taches_acte(_acte(acte))
    assert all(len(v) == 1 for v in _taches_acces_direct(acte).values())
    assert not Tache.objects.filter(cle=services.cle_tache_ordonnance(acte.pk)).exists()


def test_acces_direct_taches_closes_si_retour_sur_ordonnance_ou_annule(lieu, creer_patient,
                                                                      creer_acte):
    regler_acces_direct(True)
    patient = creer_patient(lieu)
    acte = creer_acte(patient, base_prise_en_charge=BasePriseEnCharge.ACCES_DIRECT)
    acte = _acte(acte)
    acte.base_prise_en_charge = BasePriseEnCharge.ORDONNANCE
    enregistrer_acte(acte)
    assert set(sum(_taches_acces_direct(acte).values(), [])) == {"annulee"}

    autre = _acte(creer_acte(creer_patient(lieu), base_prise_en_charge=BasePriseEnCharge.ACCES_DIRECT))
    autre.realisation = Realisation.ANNULE
    enregistrer_acte(autre)
    assert set(sum(_taches_acces_direct(autre).values(), [])) == {"annulee"}

    # Retour en accès direct : les tâches obligatoires reviennent.
    acte = _acte(acte)
    acte.base_prise_en_charge = BasePriseEnCharge.ACCES_DIRECT
    enregistrer_acte(acte)
    for cle in (services.cle_tache_crbo(acte.pk), services.cle_tache_dmp(acte.pk)):
        assert Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).count() == 1


# --- Paramètres ------------------------------------------------------------------------------


def test_parametres_par_defaut_et_validation():
    parametres = ParametresOrdonnances.charger()
    controle = parametres.vers_parametres_controle()
    assert controle.ordonnance_du_jour_acceptee is True
    assert controle.regularisation_posterieure_acceptee is True  # décision D20
    assert controle.ald_inconnue_suit_ordonnance is False
    assert (parametres.relance_jours, parametres.bascule_jours) == (10, 30)
    # Décision D22 : e-mail, Apicrypt, MSSanté, puis courrier.
    assert [c.value for c in parametres.vers_ordre_canaux()] == [
        "email", "apicrypt", "mssante", "courrier"]
    parametres.vers_modele_courrier()  # le modèle par défaut est valide
    parametres.full_clean()

    parametres.phrase_regularisation = "Datez-la du {date_acte}, merci."
    with pytest.raises(ValidationError):
        parametres.full_clean()
    parametres = ParametresOrdonnances.charger()
    parametres.bascule_jours = 5
    with pytest.raises(ValidationError):
        parametres.full_clean()
    parametres = ParametresOrdonnances.charger()
    parametres.ordre_canaux = ["fax"]
    with pytest.raises(ValidationError):
        parametres.full_clean()


def test_parametres_editables_en_ligne():
    from apps.socle.edition import config_pour

    config = config_pour("ordonnances", "parametresordonnances")
    assert config is not None
    assert {"ordre_canaux", "relance_jours", "bascule_jours", "mode_libelle"} <= set(config.champs)


# --- Journal ---------------------------------------------------------------------------------


def test_journal_sans_nom_de_patient(lieu, creer_patient, creer_acte, ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    ordonnance_controlee(patient, actes=[acte], signature_presente=False)
    for entree in Journal.objects.all():
        texte = f"{entree.action} {entree.detail}".lower()
        assert patient.nom.lower() not in texte and patient.prenom.lower() not in texte
    for libelle in Tache.objects.values_list("libelle", flat=True):
        assert patient.nom.lower() not in libelle.lower()
