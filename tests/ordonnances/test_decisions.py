"""Décisions de l'utilisateur du 13/11/2026 appliquées aux ordonnances (docs/DECISIONS.md) :

- D10 et D90 : la mention « à domicile » est demandée pour l'acte qui porte le
  déplacement, même en attente (D90 : il le porte en attendant) ; jamais en dotation
  globale ;
- D20 : une ordonnance corrigée datée après le bilan est acceptée par défaut ;
- D21 : un acte ne part jamais vers l'Assurance Maladie tant que son ordonnance n'est pas
  conforme ;
- D22 : chaque médecin a son ordre de moyens de contact ; par défaut e-mail, Apicrypt,
  MSSanté, courrier ;
- courrier pour des patients vus chez eux : pas de « à la demande de ».

Données fictives seulement ; envois en simulation ; PDF par un générateur simulé.
"""
import importlib
from datetime import date
from pathlib import Path

import pytest

from django.urls import reverse
from django.utils.html import escape

from apps.actes.models import Acte
from apps.documents import envois
from apps.documents.models import Envoi, StatutEnvoi
from apps.ordonnances import demandes, services, signals
from apps.ordonnances.models import (
    DemandeMedecin,
    Ordonnance,
    ParametresOrdonnances,
    StatutDemande,
    Verdict,
)
from apps.referentiels.models import ALD, TypeLieu
from apps.socle.journal import tracer
from apps.socle.models import Journal, Tache
from regles.demandes_medecin import CanalMedecin
from regles.ordonnances import NonConformite
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import DATE_ACTE, IMAGE, renseigner

PDF_FICTIF = b"%PDF-1.4\n% lettre fictive\n%%EOF\n"
HX = {"HTTP_HX_REQUEST": "true"}


def _acte(acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


class FauxPDF:
    """Générateur de PDF simulé : garde le HTML reçu, écrit un faux PDF."""

    def __init__(self):
        self.html: list[str] = []

    def __call__(self, html: str, destination: Path) -> None:
        self.html.append(html)
        Path(destination).write_bytes(PDF_FICTIF)


@pytest.fixture
def faux_pdf(settings):
    generateur = FauxPDF()
    settings.ORDONNANCES_GENERATEUR_PDF = generateur
    return generateur


def _adresse_postale(**autres):
    return {"adresse_numero": "3", "adresse_rue": "rue des Essais fictifs",
            "code_postal": "00000", "ville": "Villefictive", **autres}


def _envoyer(demande, utilisateur):
    demande = DemandeMedecin.objects.get(pk=demande.pk)
    envoi = demande.envoi or demandes.preparer_envoi(demande, utilisateur)
    envois.expedier(envois.confirmer(envoi, utilisateur))
    demandes.synchroniser_envois()
    return DemandeMedecin.objects.get(pk=demande.pk)


# --- A. « À domicile » pour l'acte EN ATTENTE qui portera le déplacement -----------------------


def test_a_domicile_demandee_pour_l_acte_en_attente_qui_portera_le_deplacement(
        lieu, creer_patient, creer_acte, ordonnance_controlee):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    premier = creer_acte(p1)   # premier saisi : il portera le déplacement
    second = creer_acte(p2)
    # Les deux ordonnances sont sans signature et sans « à domicile » : les deux actes
    # restent en attente (circuit E). Décision D90 : le premier, dont on demande la
    # mention, porte le déplacement en attendant ; le second ne le porte pas.
    _, r1 = ordonnance_controlee(p1, actes=[premier], signature_presente=False,
                                 mention_a_domicile=False)
    _, r2 = ordonnance_controlee(p2, actes=[second], signature_presente=False,
                                 mention_a_domicile=False)
    premier, second = _acte(premier), _acte(second)
    assert premier.circuit == second.circuit == "E"
    assert premier.porte_deplacement and not second.porte_deplacement
    assert premier.visite.acte_porteur_prevu_id == premier.pk
    assert premier.visite.acte_porteur_id == premier.pk
    # La mention est demandée pour le premier (porteur prévu), pas pour le second.
    assert NonConformite.MENTION_A_DOMICILE_ABSENTE in r1.non_conformites
    assert NonConformite.MENTION_A_DOMICILE_ABSENTE not in r2.non_conformites
    assert services.mention_a_domicile_exigee(premier)
    assert not services.mention_a_domicile_exigee(second)


def test_a_domicile_demandee_pour_l_acte_en_attente_sans_ordonnance(
        lieu, creer_patient, creer_acte, medecin):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    premier = creer_acte(p1, prescripteur=medecin)
    creer_acte(p2, prescripteur=medecin)
    demande = demandes.preparer_demandes()[0]
    points = {p.acte_id: p.non_conformites for p in demande.points.all()}
    assert points[premier.pk] == [NonConformite.MENTION_A_DOMICILE_ABSENTE.value]
    assert [v for k, v in points.items() if k != premier.pk] == [[]]


# --- B. D20 : ordonnance corrigée datée après le bilan acceptée -------------------------------


def test_d20_reglage_par_defaut_vrai():
    assert ParametresOrdonnances.charger().regularisation_posterieure_acceptee is True
    assert ParametresOrdonnances._meta.get_field(
        "regularisation_posterieure_acceptee").default is True


def test_d20_bout_en_bout_ordonnance_corrigee_datee_apres_le_bilan(
        horloge, lieu, creer_patient, creer_acte, medecin, ordonnance_controlee, utilisateur,
        donnees):
    """Ordonnance non signée → demande au médecin → ordonnance corrigée datée après le
    bilan → contrôlée conforme → l'acte part vers l'Assurance Maladie. Aucun acte ne reste
    « en attente de la décision de la CPAM »."""
    patient = creer_patient(lieu, ald=ALD.NON)
    acte = creer_acte(patient, prescripteur=medecin)
    initiale, resultat = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                                              signature_presente=False)
    assert resultat.non_conformites == (NonConformite.SIGNATURE_ABSENTE,)
    assert _acte(acte).circuit == "E"

    (demande,) = demandes.preparer_demandes(utilisateur)
    demande = _envoyer(demande, utilisateur)
    assert demande.statut == StatutDemande.ENVOYEE
    point = demande.points.get()

    horloge.avancer(days=14)  # le 16/03, le médecin renvoie une ordonnance du jour
    corrigee = demandes.recevoir_ordonnance_corrigee(
        point, IMAGE + b" corrigee", nom="corrigee.png", date_ordonnance=date(2026, 3, 16),
        utilisateur=utilisateur)
    assert corrigee.date_ordonnance > _acte(acte).date
    renseigner(corrigee)
    resultat = services.controler(corrigee, utilisateur)

    assert resultat.conforme and resultat.non_conformites == ()
    acte = _acte(acte)
    assert acte.circuit == "D"  # Assurance Maladie (part obligatoire) + ticket modérateur
    assert acte.part_cpam > 0
    assert services.motifs_attente_cpam(acte) == ()
    assert services.actes_en_attente_cpam() == []
    assert not Tache.objects.filter(cle=services.cle_tache_regularisation(acte.pk)).exists()
    assert not Tache.objects.get(cle=services.cle_tache_ordonnance(acte.pk)).ouverte
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ORDONNANCE_RECUE
    assert not any(d.attente_cpam for d in demandes.actions_dues(date(2026, 4, 30)))
    Ordonnance.objects.get(pk=initiale.pk)  # l'ordonnance initiale reste intacte


def test_d20_ecran_demandes_sans_zone_attente_cpam_par_defaut(connecte):  # noqa: F811
    page = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert 'id="attente-cpam"' not in page
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(regularisation_posterieure_acceptee=False)
    page = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert 'id="attente-cpam"' in page


def test_d20_ecran_parametres_explique_le_reglage(connecte):  # noqa: F811
    page = connecte.get(reverse("ordonnances:parametres")).content.decode()
    assert "ccepter une ordonnance datée après le bilan" in page
    assert "par exemple, un bilan fait le 2 mars" in page


MIGRATION_D20 = ("ordonnances", "0003_decisions_d20_d22_donnees")


def _migration_d20():
    return importlib.import_module("apps.ordonnances.migrations.0003_decisions_d20_d22_donnees")


def _modeles_historiques():
    """Modèles tels que la migration les voit (aucun signal de l'application)."""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    return MigrationExecutor(connection).loader.project_state(MIGRATION_D20).apps


def test_d20_d22_migration_de_donnees_base_restee_aux_anciens_defauts(
        lieu, creer_patient, creer_acte, ordonnance_controlee):
    """Base existante restée aux anciennes valeurs par défaut : le réglage passe à oui,
    l'ordre devient e-mail, Apicrypt, MSSanté, courrier ; les ordonnances concernées sont
    recontrôlées après la migration et les actes débloqués."""
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(regularisation_posterieure_acceptee=False,
                                         ordre_canaux=["apicrypt", "email"])
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    ordonnance, _ = ordonnance_controlee(patient, actes=[acte],
                                         date_ordonnance=date(2026, 3, 10))
    assert ordonnance.verdict == Verdict.NON_CONFORME and _acte(acte).circuit == "E"

    _migration_d20().appliquer(_modeles_historiques(), None)
    parametres = ParametresOrdonnances.charger()
    assert parametres.regularisation_posterieure_acceptee is True
    assert parametres.ordre_canaux == ["email", "apicrypt", "mssante", "courrier"]
    assert parametres.recontroles_a_faire == [["regularisation_posterieure_acceptee", False, True]]
    assert _acte(acte).circuit == "E"  # la migration elle-même ne recontrôle rien

    # Après la migration (signal post_migrate) : recontrôle par le service existant.
    (resultat,) = signals.executer_recontroles_en_attente()
    assert resultat.actes_debloques == (acte.pk,)
    assert _acte(acte).circuit == "D"
    assert Ordonnance.objects.get(pk=ordonnance.pk).verdict == Verdict.CONFORME
    assert ParametresOrdonnances.charger().recontroles_a_faire == []
    assert signals.executer_recontroles_en_attente() == []  # idempotent
    assert Journal.objects.filter(action="parametre_controle_modifie").count() == 1


def test_d20_d22_migration_garde_un_choix_fait_a_la_main():
    parametres = ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(regularisation_posterieure_acceptee=False,
                                         ordre_canaux=["apicrypt", "email"])
    tracer("modification", parametres, champ="regularisation_posterieure_acceptee")
    tracer("modification", parametres, champ="ordre_canaux")
    _migration_d20().appliquer(_modeles_historiques(), None)
    parametres = ParametresOrdonnances.charger()
    assert parametres.regularisation_posterieure_acceptee is False
    assert parametres.ordre_canaux == ["apicrypt", "email"]
    assert parametres.recontroles_a_faire == []


# --- D21 : jamais vers l'Assurance Maladie sans ordonnance conforme ---------------------------


@pytest.mark.parametrize("cases", [
    {"signature_presente": False},
    {"libelle_conforme": False},
    {"prescripteur_identifie": False},
    {"patient_identifie": False},
    {"mention_a_domicile": False},
])
def test_d21_ordonnance_non_conforme_jamais_vers_l_assurance_maladie(
        lieu, creer_patient, creer_acte, ordonnance_controlee, cases):
    patient = creer_patient(lieu, ald=ALD.OUI)
    acte = creer_acte(patient)  # carte Vitale lue
    assert _acte(acte).circuit == "E"  # ordonnance absente : en attente
    _, resultat = ordonnance_controlee(patient, actes=[acte], zone_ald="ald", **cases)
    assert not resultat.conforme
    acte = _acte(acte)
    assert acte.circuit == "E" and acte.part_cpam == 0
    assert acte.circuit not in ("C", "D")


# --- C. D22 : ordre des moyens de contact propre à chaque médecin -----------------------------


def test_d22_ordre_propre_au_medecin(creer_medecin):
    medecin = creer_medecin(email="a@exemple.invalid", apicrypt="a@apicrypt.invalid",
                            adresse_mssante="a@mssante.invalid", **_adresse_postale())
    assert demandes.canal_pour(medecin) is CanalMedecin.EMAIL  # ordre par défaut
    medecin.ordre_canaux = ["mssante", "courrier", "email", "apicrypt"]
    medecin.save()
    assert demandes.canal_pour(medecin) is CanalMedecin.MSSANTE
    medecin.ordre_canaux = ["courrier", "mssante", "email", "apicrypt"]
    medecin.save()
    assert demandes.canal_pour(medecin) is CanalMedecin.COURRIER


def test_d22_premier_moyen_disponible(creer_medecin):
    medecin = creer_medecin(email="b@exemple.invalid",
                            ordre_canaux=["apicrypt", "mssante", "courrier", "email"])
    assert demandes.canal_pour(medecin) is CanalMedecin.EMAIL  # seul moyen renseigné
    # Adresse postale incomplète (sans ville) : le courrier n'est pas possible.
    sans_ville = creer_medecin(ordre_canaux=["courrier", "email"],
                               **_adresse_postale(ville=""))
    assert demandes.canal_pour(sans_ville) is None
    complete = creer_medecin(ordre_canaux=["apicrypt", "courrier"], **_adresse_postale())
    assert demandes.canal_pour(complete) is CanalMedecin.COURRIER


def test_d22_courrier_postal_simule_avec_sa_lettre_pdf(creer_medecin, en_attente_courrier,
                                                      faux_pdf, utilisateur, donnees):
    medecin, acte = en_attente_courrier
    (demande,) = demandes.preparer_demandes(utilisateur)
    envoi = demandes.preparer_envoi(demande, utilisateur)
    assert envoi.canal == "courrier_simple" and envoi.statut == StatutEnvoi.A_CONFIRMER
    assert "VILLEFICTIVE" in envoi.adresse
    (piece,) = envoi.pieces.all()
    assert piece.type == "courrier" and piece.nom_fichier.endswith(".pdf")
    assert acte.patient.nom not in piece.nom_fichier  # aucun nom de patient dans le fichier
    # La lettre reprend le texte composé par les règles, et l'ordonnance en annexe.
    (html,) = faux_pdf.html
    demande.refresh_from_db()
    for paragraphe in demande.corps.split("\n\n"):
        assert escape(paragraphe) in html
    assert "data:image/png;base64," in html
    assert "Annexe 1" in html
    assert "répondre par courrier" in demande.corps
    boite = donnees / "simulation" / "boite_envoi"
    assert not boite.exists() or not any(boite.iterdir())  # rien n'est parti

    demande = _envoyer(demande, utilisateur)
    assert demande.statut == StatutDemande.ENVOYEE and demande.canal == "courrier"
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule


def test_d22_courrier_relance_reprend_la_lettre(horloge, en_attente_courrier, faux_pdf,
                                               utilisateur):
    _, _ = en_attente_courrier
    (demande,) = demandes.preparer_demandes(utilisateur)
    demande = _envoyer(demande, utilisateur)
    (due,) = demandes.actions_dues(date(2026, 3, 13))
    assert due.envoi.canal == "courrier_simple"
    assert list(due.envoi.pieces.all()) == list(demande.envoi.pieces.all())


@pytest.fixture
def en_attente_courrier(creer_medecin, lieu, creer_patient, creer_acte, ordonnance_controlee):
    medecin = creer_medecin(adeli="123456789", **_adresse_postale())
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
    return medecin, acte


def test_d22_mssante_note_envoye_a_la_main(creer_medecin, en_attente_mssante, utilisateur,
                                          connecte, donnees):  # noqa: F811
    medecin, _ = en_attente_mssante
    (demande,) = demandes.preparer_demandes(utilisateur)
    envoi = demandes.preparer_envoi(demande, utilisateur)
    assert envoi.canal == "mssante" and "répondre par messagerie MSSanté" in envoi.corps
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert "Je l'ai envoyé depuis ma messagerie MSSanté" in page
    reponse = connecte.post(reverse("ordonnances:envoi_manuel", args=[demande.pk, envoi.pk]))
    assert reponse.status_code == 302
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.detail == "manuel"
    assert DemandeMedecin.objects.get(pk=demande.pk).statut == StatutDemande.ENVOYEE
    boite = donnees / "simulation" / "boite_envoi"
    assert not boite.exists() or not any(boite.iterdir())  # aucun envoi automatique


@pytest.fixture
def en_attente_mssante(creer_medecin, lieu, creer_patient, creer_acte, ordonnance_controlee):
    medecin = creer_medecin(adeli="123456789", adresse_mssante="dr.fictif@mssante.invalid")
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
    return medecin, acte


def test_d22_aucun_moyen_tache_d_appel_puis_adresse_postale(
        creer_medecin, lieu, creer_patient, creer_acte, ordonnance_controlee, faux_pdf,
        utilisateur):
    medecin = creer_medecin(adeli="123456789")
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
    (demande,) = demandes.preparer_demandes(utilisateur)
    assert demandes.preparer_envoi(demande, utilisateur) is None
    tache = Tache.objects.get(cle=demandes.cle_appel(medecin.pk))
    assert tache.ouverte and "adresse postale" in tache.libelle
    assert not Envoi.objects.exists()

    # Adresse postale obtenue pendant l'appel : l'envoi par courrier est préparé.
    for champ, valeur in _adresse_postale().items():
        setattr(medecin, champ, valeur)
    medecin.save()
    demande.refresh_from_db()
    assert demande.envoi is not None and demande.envoi.canal == "courrier_simple"
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE


def test_d22_parametres_monter_descendre(connecte):  # noqa: F811
    url = reverse("ordonnances:ordre_canaux")
    page = connecte.get(reverse("ordonnances:parametres")).content.decode()
    assert "Monter" in page and 'id="ordre-canaux"' in page
    reponse = connecte.post(url, {"canal": "courrier", "sens": "monter"}, **HX)
    assert reponse.status_code == 200 and "Enregistré" in reponse.content.decode()
    assert ParametresOrdonnances.charger().ordre_canaux == [
        "email", "apicrypt", "courrier", "mssante"]
    connecte.post(url, {"canal": "email", "sens": "descendre"})
    assert ParametresOrdonnances.charger().ordre_canaux == [
        "apicrypt", "email", "courrier", "mssante"]
    assert connecte.post(url, {"canal": "fax", "sens": "monter"}, **HX).status_code == 422
    assert Journal.objects.filter(action="modification",
                                  objet_type="ordonnances.parametresordonnances").count() == 2


# --- D. Courrier pour des patients vus chez eux ----------------------------------------------


def test_patient_a_domicile_introduction_sans_a_la_demande_de(
        creer_lieu, creer_patient, creer_acte, medecin, ordonnance_controlee):
    domicile = creer_lieu(type=TypeLieu.DOMICILE)
    patient = creer_patient(domicile)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
    (demande,) = demandes.preparer_demandes()
    courrier, signalements = demandes.composer_avec_signalements(demande)
    assert "à la demande de" not in courrier.corps.lower()
    assert domicile.nom_affichage not in courrier.corps
    assert "J'ai réalisé à domicile les bilans orthophoniques ci-dessous." in courrier.corps
    assert "ordonnance de régularisation, datée du jour où vous la rédigez" in courrier.corps
    assert demandes.SIGNAL_DOMICILE in signalements


def test_courrier_mixte_cite_seulement_les_etablissements(
        lieu, creer_lieu, creer_patient, creer_acte, medecin, ordonnance_controlee):
    domicile = creer_lieu(type=TypeLieu.DOMICILE)
    for endroit in (lieu, domicile):
        patient = creer_patient(endroit)
        acte = creer_acte(patient, prescripteur=medecin)
        ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                             signature_presente=False)
    (demande,) = demandes.preparer_demandes()
    corps = demandes.composer(demande).corps
    assert f"À la demande de {lieu.nom_affichage}," in corps
    assert domicile.nom_affichage not in corps


D89_A_VENIR = ("Je vais réaliser à domicile dans les prochains jours les bilans "
               "orthophoniques ci-dessous.")


def test_d89_bilan_pas_encore_fait_a_domicile(creer_lieu, creer_patient, importer, medecin,
                                              grille):
    """Décision D89 : ordonnance reçue avant la visite, patient chez lui, bilan pas encore
    fait. Le courrier annonce le bilan des prochains jours, sans dire qu'il est déjà fait
    et sans imposer de date au médecin."""
    from apps.actes.models import Nomenclature

    patient = creer_patient(creer_lieu(type=TypeLieu.DOMICILE))
    ordonnance = importer(patient, prescripteur=medecin)
    ordonnance.nomenclature_prevue = Nomenclature.objects.get(code="BILAN_OMF_ORALITE")
    renseigner(ordonnance, signature_presente=False)
    services.controler(ordonnance)
    (demande,) = demandes.preparer_demandes()
    corps = demandes.composer(demande).corps
    assert D89_A_VENIR in corps
    assert "à la demande de" not in corps.lower()
    assert "déjà" not in corps and "réalisé le" not in corps and "J'ai réalisé" not in corps
    for interdit in ("datée du 0", "datée du 1", "datée du 2", "datée du 3", "antidat",
                     "datée d'avant", "antérieure à l'acte"):
        assert interdit not in corps
    # Seules dates citées : la naissance et l'ordonnance actuelle.
    import re

    autorisees = {patient.date_naissance.strftime("%d/%m/%Y"),
                  ordonnance.date_ordonnance.strftime("%d/%m/%Y")}
    assert set(re.findall(r"\d{2}/\d{2}/\d{4}", corps)) <= autorisees


def test_d89_texte_par_defaut_et_parametrable():
    parametres = ParametresOrdonnances.charger()
    assert parametres.introduction_domicile_a_venir == (
        "Je vais réaliser {etablissement} dans les prochains jours les bilans "
        "orthophoniques ci-dessous.")
    parametres.introduction_domicile_a_venir = "Je passerai {etablissement} bientôt."
    parametres.full_clean()


MIGRATION_D89 = ("ordonnances", "0004_decision_d89")


def _migration_d89():
    return importlib.import_module("apps.ordonnances.migrations.0004_decision_d89")


def _modeles_d89():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    return MigrationExecutor(connection).loader.project_state(MIGRATION_D89).apps


def test_d89_migration_remplace_seulement_l_ancien_texte_par_defaut():
    migration = _migration_d89()
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(introduction_domicile_a_venir=migration.ANCIENNE)
    migration.appliquer(_modeles_d89(), None)
    assert ParametresOrdonnances.charger().introduction_domicile_a_venir == migration.NOUVELLE
    assert migration.NOUVELLE.format(etablissement="à domicile") == D89_A_VENIR

    # Un texte modifié par l'utilisateur est gardé.
    ParametresOrdonnances.objects.update(introduction_domicile_a_venir="Texte à moi {etablissement}.")
    migration.appliquer(_modeles_d89(), None)
    assert ParametresOrdonnances.charger().introduction_domicile_a_venir == \
        "Texte à moi {etablissement}."


def test_d90_dotation_globale_mention_jamais_demandee(lieu, creer_patient, creer_acte, medecin,
                                                      ordonnance_controlee):
    from apps.referentiels.models import Lieu, ModeFacturation

    Lieu.objects.filter(pk=lieu.pk).update(
        mode_facturation=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    patients = [creer_patient(lieu) for _ in range(2)]
    actes = [creer_acte(p, prescripteur=medecin) for p in patients]
    resultats = [ordonnance_controlee(p, actes=[a], prescripteur=medecin,
                                      mention_a_domicile=False)[1]
                 for p, a in zip(patients, actes, strict=True)]
    for resultat in resultats:
        assert NonConformite.MENTION_A_DOMICILE_ABSENTE not in resultat.non_conformites
        assert resultat.conforme
    for acte in actes:
        acte = _acte(acte)
        assert acte.circuit == "A" and not services.mention_a_domicile_exigee(acte)
    assert not _acte(actes[0]).visite.mention_a_domicile_a_demander
    assert demandes.preparer_demandes() == []


def test_textes_domicile_parametrables_et_controles():
    from django.core.exceptions import ValidationError

    parametres = ParametresOrdonnances.charger()
    parametres.designation_domicile = "chez eux"
    parametres.full_clean()
    parametres.introduction_domicile_realises = "J'ai réalisé ces bilans."  # sans {etablissement}
    with pytest.raises(ValidationError):
        parametres.full_clean()


def test_dates_du_courrier_inchangees(lieu, creer_patient, creer_acte, medecin,
                                     ordonnance_controlee):
    """La règle « jamais de date imposée au médecin » vaut aussi pour le courrier postal."""
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
    corps = demandes.composer(demandes.preparer_demandes()[0], "courrier").corps
    assert DATE_ACTE.strftime("%d/%m/%Y") in corps
    assert "datée du jour où vous la rédigez" in corps


@pytest.mark.navigateur
def _png_fictif(largeur=60, hauteur=80) -> bytes:
    """Petite image PNG valide (gris clair, traits foncés) : une ordonnance fictive."""
    import struct
    import zlib

    fonce, clair = bytes([64, 64, 64]), bytes([240, 240, 240])
    lignes = b""
    for y in range(hauteur):
        ligne = bytearray()
        for x in range(largeur):
            bord = x < 2 or y < 2 or x >= largeur - 2 or y >= hauteur - 2 or y % 12 == 6
            ligne += fonce if bord else clair
        lignes += bytes([0]) + bytes(ligne)

    def bloc(nom, donnees):
        return (struct.pack(">I", len(donnees)) + nom + donnees
                + struct.pack(">I", zlib.crc32(nom + donnees) & 0xFFFFFFFF))

    entete = bytes([137, 80, 78, 71, 13, 10, 26, 10])
    return (entete + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(lignes)) + bloc(b"IEND", b""))


def test_d22_vraie_lettre_pdf_du_courrier_postal(creer_medecin, lieu, creer_patient, creer_acte,
                                                 importer, utilisateur, settings):
    """Vrai PDF de la lettre au médecin (navigateur du poste), patient et cabinet FICTIFS :
    copie dans sorties/courrier-medecin-fictif.pdf."""
    import re as re_mod
    import shutil

    from apps.documents.navigateur import trouver_navigateur
    from apps.documents.stockage import ouvrir

    if trouver_navigateur() is None:
        pytest.skip("aucun navigateur Edge ou Chrome installé")
    settings.ORDONNANCES_GENERATEUR_PDF = None
    medecin = creer_medecin(adeli="123456789", **_adresse_postale())
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin, contenu=_png_fictif(),
                          nom="ordonnance-fictive.png")
    renseigner(ordonnance, signature_presente=False)
    services.controler(ordonnance)
    (demande,) = demandes.preparer_demandes(utilisateur)
    envoi = demandes.preparer_envoi(demande, utilisateur)
    (piece,) = envoi.pieces.all()
    contenu = ouvrir(piece).read_bytes()
    assert contenu.startswith(b"%PDF-")
    assert len(re_mod.findall(rb"/Type\s*/Page[^s]", contenu)) == 2  # lettre + annexe
    sorties = Path(settings.BASE_DIR) / "sorties"
    sorties.mkdir(exist_ok=True)
    shutil.copyfile(ouvrir(piece), sorties / "courrier-medecin-fictif.pdf")
