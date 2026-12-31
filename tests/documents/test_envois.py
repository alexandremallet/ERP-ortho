"""Service d'envois : aperçu, confirmation, expédition simulée, attente du réseau, journal."""
import json
import logging
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest
from django.db import transaction

from apps.documents import envois
from apps.documents.envois import (
    AdresseInvalide,
    AdresseManquante,
    ContenuInvalide,
    EnvoiNonConfirme,
    TransitionInterdite,
)
from apps.documents.models import ContenuFige, Envoi, StatutEnvoi, SuppressionInterdite
from apps.documents.stockage import ranger
from apps.referentiels.models import Contact, Lieu, Patient, TypeContact
from apps.socle.models import Journal
from connecteurs import registre
from connecteurs.base import ConnecteurReelIndisponible
from connecteurs.simulation import CourrierSimule, MessagerieSimulee

PDF = b"%PDF-1.4\n% facture fictive\n%%EOF\n"
CORPS = "Bonjour, voici la facture FICTIF Alice - F-0001. Corps confidentiel."
INSTANT = datetime(2026, 3, 2, 9, 30, tzinfo=timezone.utc)


@pytest.fixture
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    return Path(settings.DATA_DIR)


@pytest.fixture
def boite(donnees):
    return donnees / "simulation" / "boite_envoi"


@pytest.fixture
def horloge_fixe(monkeypatch):
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: INSTANT)
    return INSTANT


@pytest.fixture
def patient(db):
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive", nom_simple="Fictive",
                               code_postal="00000")
    return Patient.objects.create(nom="Fictif", prenom="Alice", lieu_de_vie=lieu)


@pytest.fixture
def payeur(db):
    return Contact.objects.create(
        type=TypeContact.AIDANT, civilite="Mme", nom="Aidante", prenom="Claire",
        email="claire.aidante@exemple.invalid", adresse_apicrypt="claire@apicrypt.invalid",
        adresse_mssante="claire@mssante.invalid", telephone_portable="06 00 00 00 00",
        adresse_numero="3", adresse_rue="allée des Essais", adresse_complement="Bâtiment B",
        code_postal="00100", ville="Ville-Test",
    )


@pytest.fixture
def contact_vide(db):
    return Contact.objects.create(type=TypeContact.AIDANT, nom="Injoignable", prenom="Paul")


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="gestionnaire-test",
                                                 password="mot-de-passe-fictif")


@pytest.fixture
def facture_pdf(donnees, patient):
    return ranger(PDF, type="facture", nom="F-0001.pdf", patient=patient)


@pytest.fixture
def envoi_email(payeur, facture_pdf):
    return envois.preparer(canal="email", destinataire=payeur, objet="FICTIF Alice – F-0001",
                           corps=CORPS, pieces=[facture_pdf])


def _eml(boite):
    fichiers = sorted(boite.glob("*.eml"))
    return [BytesParser(policy=policy.default).parsebytes(f.read_bytes()) for f in fichiers]


# --- Rien ne part sans confirmation ---------------------------------------------


def test_rien_ne_part_sans_confirmation(envoi_email, boite):
    assert envoi_email.statut == StatutEnvoi.A_CONFIRMER
    assert not boite.exists()
    with pytest.raises(EnvoiNonConfirme):
        envois.expedier(envoi_email)
    assert not boite.exists()
    envoi_email.refresh_from_db()
    assert envoi_email.statut == StatutEnvoi.A_CONFIRMER and envoi_email.tentatives == 0


def test_apercu_fidele(envoi_email, facture_pdf, payeur):
    assert envois.apercu(envoi_email) == {
        "id": envoi_email.pk,
        "canal": "email",
        "canal_libelle": "E-mail",
        "statut": "a_confirmer",
        "destinataire": str(payeur),
        "adresse": "claire.aidante@exemple.invalid",
        "objet": "FICTIF Alice – F-0001",
        "corps": CORPS,
        "pieces": [{"id": facture_pdf.pk, "nom": "F-0001.pdf", "taille": len(PDF)}],
        "simulation": True,
        # Décision D100 : vide quand le texte vient du modèle par défaut.
        "texte_personnalise": "",
    }


def test_confirmation_tracee(envoi_email, utilisateur, horloge_fixe):
    envoi = envois.confirmer(envoi_email, utilisateur)
    assert envoi.statut == StatutEnvoi.CONFIRME
    assert envoi.confirme_le == horloge_fixe and envoi.confirme_par == utilisateur
    trace = Journal.objects.get(action="envoi_confirme")
    assert (trace.objet_type, trace.objet_id, trace.utilisateur) == \
        ("documents.envoi", envoi.pk, utilisateur)
    assert trace.detail == {"canal": "email"}
    # Reconfirmer ne change rien et ne trace pas une seconde fois.
    envois.confirmer(envoi, utilisateur)
    assert Journal.objects.filter(action="envoi_confirme").count() == 1


def test_confirmation_exige_un_utilisateur(envoi_email):
    with pytest.raises(ValueError):
        envois.confirmer(envoi_email, None)


# --- Expédition simulée --------------------------------------------------------------


def test_succes_simule_eml_avec_piece(envoi_email, utilisateur, boite, horloge_fixe):
    envoi = envois.expedier(envois.confirmer(envoi_email, utilisateur))
    assert envoi.statut == StatutEnvoi.ENVOYE
    assert envoi.simule is True
    assert envoi.identifiant_externe == "SIMU-MSG-000001"
    assert envoi.envoye_le == horloge_fixe and envoi.tentatives == 1
    (courriel,) = _eml(boite)
    assert courriel["To"] == "claire.aidante@exemple.invalid"
    assert courriel["Subject"] == "FICTIF Alice – F-0001"
    assert courriel["X-Ortho-Reference"] == f"envoi-{envoi.pk}"
    (jointe,) = courriel.iter_attachments()
    assert jointe.get_filename() == "F-0001.pdf" and jointe.get_content() == PDF
    assert Journal.objects.filter(action="envoi_expedie", objet_id=envoi.pk).exists()


def test_double_expedition_un_seul_envoi(envoi_email, utilisateur, boite, donnees):
    faux = MessagerieSimulee(donnees)
    with registre.remplacer(messagerie=faux):
        envoi = envois.confirmer(envoi_email, utilisateur)
        envois.expedier(envoi)
        envois.expedier(envoi)
        envois.expedier(Envoi.objects.get(pk=envoi.pk))
    assert len(faux.envoyes) == 1 and len(_eml(boite)) == 1
    assert Envoi.objects.get(pk=envoi.pk).tentatives == 1


def test_hors_ligne_puis_retour_du_reseau(envoi_email, utilisateur, donnees, boite):
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        envoi = envois.expedier(envois.confirmer(envoi_email, utilisateur))
        assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU
        assert envoi.tentatives == 1 and envoi.erreur
        assert not boite.exists()
        assert envois.expedier_en_attente() == 0  # toujours hors ligne
        faux.hors_ligne = False
        assert envois.expedier_en_attente() == 1
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.tentatives == 3 and envoi.erreur == ""
    assert len(_eml(boite)) == 1
    assert envois.expedier_en_attente() == 0


def test_attente_reseau_s_arrete_au_premier_echec(payeur, utilisateur, donnees):
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        lot = [envois.expedier(envois.confirmer(
            envois.preparer(canal="email", destinataire=payeur, corps="x"), utilisateur))
            for _ in range(3)]
        assert envois.expedier_en_attente() == 0
    tentatives = [Envoi.objects.get(pk=e.pk).tentatives for e in lot]
    assert tentatives == [2, 1, 1]


def test_refus_definitif(envoi_email, utilisateur, donnees):
    faux = MessagerieSimulee(donnees)
    faux.refuser = True
    with registre.remplacer(messagerie=faux):
        envoi = envois.expedier(envois.confirmer(envoi_email, utilisateur))
        assert envoi.statut == StatutEnvoi.ECHEC and "refusé" in envoi.erreur
        faux.refuser = False
        with pytest.raises(TransitionInterdite):
            envois.expedier(envoi)
        assert envois.expedier_en_attente() == 0
    assert faux.envoyes == []
    assert Journal.objects.get(action="envoi_echec").detail["motif"] == "refus_service"


def test_piece_alteree_apres_confirmation(envoi_email, utilisateur, facture_pdf, boite):
    envoi = envois.confirmer(envoi_email, utilisateur)
    facture_pdf.chemin_absolu.write_bytes(b"%PDF-falsifie")
    envoi = envois.expedier(envoi)
    assert envoi.statut == StatutEnvoi.ECHEC
    assert not boite.exists()


def test_courrier_recommande(payeur, patient, utilisateur, boite):
    lettre = ranger(PDF, type="courrier", nom="mise-en-demeure.pdf", patient=patient)
    envoi = envois.preparer(canal="recommande_ar", destinataire=payeur, objet="Mise en demeure",
                            pieces=[lettre])
    assert envoi.adresse == "Mme Claire AIDANTE\nBâtiment B\n3 allée des Essais\n00100 VILLE-TEST"
    envoi = envois.expedier(envois.confirmer(envoi, utilisateur))
    assert envoi.identifiant_externe == "SIMU-COURRIER-000001"
    trace = json.loads((boite / "SIMU-COURRIER-000001.json").read_text(encoding="utf-8"))
    assert trace["recommande"] and trace["avis_de_reception"]
    assert (boite / "SIMU-COURRIER-000001.pdf").read_bytes() == PDF


def test_courrier_exige_un_seul_pdf(payeur, patient, facture_pdf):
    with pytest.raises(ContenuInvalide):
        envois.preparer(canal="courrier_simple", destinataire=payeur)
    autre = ranger(PDF, type="facture", nom="F-0002.pdf", patient=patient)
    with pytest.raises(ContenuInvalide):
        envois.preparer(canal="courrier_simple", destinataire=payeur, pieces=[facture_pdf, autre])
    image = ranger(b"\xff\xd8", type="ordonnance", nom="ordo.jpg", patient=patient)
    with pytest.raises(ContenuInvalide):
        envois.preparer(canal="courrier_simple", destinataire=payeur, pieces=[image])


def test_sms(payeur, utilisateur, boite, settings, facture_pdf):
    settings.ENVOIS_SMS_LONGUEUR_MAX = 30
    with pytest.raises(ContenuInvalide):
        envois.preparer(canal="sms", destinataire=payeur, corps="x" * 31)
    with pytest.raises(ContenuInvalide):
        envois.preparer(canal="sms", destinataire=payeur, corps="court", pieces=[facture_pdf])
    envoi = envois.preparer(canal="sms", destinataire=payeur, corps="x" * 30)
    envoi = envois.expedier(envois.confirmer(envoi, utilisateur))
    assert envoi.identifiant_externe == "SIMU-SMS-000001"
    trace = json.loads((boite / "SIMU-SMS-000001.json").read_text(encoding="utf-8"))
    assert trace["numero"] == "06 00 00 00 00"


def test_sms_longueur_par_defaut(payeur):
    with pytest.raises(ContenuInvalide):
        envois.preparer(canal="sms", destinataire=payeur, corps="x" * 161)
    envois.preparer(canal="sms", destinataire=payeur, corps="x" * 160)


# --- Contenu figé ---------------------------------------------------------------------


def test_contenu_modifiable_avant_confirmation_fige_apres(envoi_email, utilisateur, patient):
    envoi_email.objet = "Objet corrigé"
    envoi_email.save()
    envoi = envois.confirmer(envoi_email, utilisateur)
    for champ, valeur in (("objet", "autre"), ("corps", "autre"), ("adresse", "x@y.invalid"),
                          ("canal", "sms")):
        modifie = Envoi.objects.get(pk=envoi.pk)
        setattr(modifie, champ, valeur)
        with pytest.raises(ContenuFige):
            modifie.save()
    with pytest.raises(ContenuFige):
        Envoi.objects.filter(pk=envoi.pk).update(corps="autre")
    autre = ranger(PDF, type="facture", nom="F-0009.pdf", patient=patient)
    # Django modifie les M2M dans un atomic sans point de sauvegarde : chaque tentative
    # est isolée pour ne pas invalider la transaction du test.
    for tentative in (lambda: envoi.pieces.add(autre), envoi.pieces.clear,
                      lambda: envoi.pieces.remove(*envoi.pieces.all()),
                      lambda: autre.envois.add(envoi)):
        with pytest.raises(ContenuFige), transaction.atomic():
            tentative()
    envoi.refresh_from_db()
    assert envoi.objet == "Objet corrigé" and envoi.pieces.count() == 1


def test_suppression_refusee(envoi_email):
    with pytest.raises(SuppressionInterdite):
        envoi_email.delete()
    with pytest.raises(SuppressionInterdite):
        Envoi.objects.all().delete()


# --- Adresses ------------------------------------------------------------------------------


@pytest.mark.parametrize("canal, attendu", [
    ("email", "claire.aidante@exemple.invalid"),
    ("apicrypt", "claire@apicrypt.invalid"),
    ("mssante", "claire@mssante.invalid"),
    ("courrier_simple", "Mme Claire AIDANTE\nBâtiment B\n3 allée des Essais\n00100 VILLE-TEST"),
    ("recommande_ar", "Mme Claire AIDANTE\nBâtiment B\n3 allée des Essais\n00100 VILLE-TEST"),
    ("sms", "06 00 00 00 00"),
])
def test_adresse_deduite_du_contact(payeur, patient, canal, attendu):
    pieces = [ranger(PDF, type="courrier", nom="c.pdf", patient=patient)] \
        if canal in ("courrier_simple", "recommande_ar") else []
    envoi = envois.preparer(canal=canal, destinataire=payeur, corps="texte", pieces=pieces)
    assert envoi.adresse == attendu


@pytest.mark.parametrize("canal", ["email", "apicrypt", "mssante", "courrier_simple",
                                   "recommande_ar", "sms"])
def test_adresse_manquante(contact_vide, canal, donnees):
    with pytest.raises(AdresseManquante):
        envois.preparer(canal=canal, destinataire=contact_vide, corps="texte")
    assert not Envoi.objects.exists()


def test_sans_destinataire_ni_adresse(db):
    with pytest.raises(AdresseManquante):
        envois.preparer(canal="email", corps="texte")


def test_adresse_saisie_prioritaire_et_controlee(payeur):
    envoi = envois.preparer(canal="email", destinataire=payeur,
                            adresse=" secretariat@exemple.invalid ", corps="x")
    assert envoi.adresse == "secretariat@exemple.invalid"
    with pytest.raises(AdresseInvalide):
        envois.preparer(canal="email", adresse="pas-une-adresse", corps="x")
    with pytest.raises(AdresseInvalide):
        envois.preparer(canal="sms", adresse="abc", corps="x")


def test_canal_inconnu(payeur):
    with pytest.raises(ValueError):
        envois.preparer(canal="fax", destinataire=payeur)


def test_objet_lie(payeur, patient):
    lieu = patient.lieu_de_vie
    envoi = envois.preparer(canal="email", destinataire=payeur, corps="x", objet_lie=lieu)
    assert (envoi.objet_type, envoi.objet_id) == ("referentiels.lieu", lieu.pk)
    assert envoi.objet_lie == lieu


# --- Lot, envoi manuel, annulation -----------------------------------------------------


def test_lot(payeur, utilisateur, donnees, boite):
    choisis = [envois.preparer(canal="email", destinataire=payeur, corps=f"relance {i}")
               for i in range(3)]
    envois.annuler(choisis[2], utilisateur)
    rapport = envois.confirmer_et_expedier_lot(choisis, utilisateur)
    assert rapport.envoyes == [choisis[0].pk, choisis[1].pk]
    assert rapport.ecartes == [(choisis[2].pk, "TransitionInterdite")]
    assert rapport.total == 3
    assert len(_eml(boite)) == 2
    assert Journal.objects.get(action="envoi_lot").detail["envoyes"] == 2


def test_lot_hors_ligne_et_refus(payeur, utilisateur, donnees):
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        rapport = envois.confirmer_et_expedier_lot(
            [envois.preparer(canal="email", destinataire=payeur, corps="x")], utilisateur)
    assert len(rapport.en_attente_reseau) == 1
    faux.hors_ligne, faux.refuser = False, True
    with registre.remplacer(messagerie=faux):
        rapport = envois.confirmer_et_expedier_lot(
            [envois.preparer(canal="email", destinataire=payeur, corps="x")], utilisateur)
    assert len(rapport.echecs) == 1


def test_envoi_manuel(payeur, utilisateur, boite, horloge_fixe):
    envoi = envois.preparer(canal="apicrypt", destinataire=payeur, objet="Demande", corps="x")
    envoi = envois.enregistrer_envoi_manuel(envoi, utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE
    assert envoi.detail == "manuel" and envoi.simule is False
    assert envoi.envoye_le == horloge_fixe and envoi.confirme_par == utilisateur
    assert envoi.tentatives == 0 and not boite.exists()
    assert envois.enregistrer_envoi_manuel(envoi, utilisateur).envoye_le == horloge_fixe
    assert Journal.objects.filter(action="envoi_manuel").count() == 1
    envois.expedier(envoi)  # déjà envoyé : rien ne repart
    assert not boite.exists()


def test_annulation(envoi_email, payeur, utilisateur, boite):
    envoi = envois.annuler(envois.confirmer(envoi_email, utilisateur), utilisateur)
    assert envoi.statut == StatutEnvoi.ANNULE
    with pytest.raises(TransitionInterdite):
        envois.expedier(envoi)
    with pytest.raises(TransitionInterdite):
        envois.confirmer(envoi, utilisateur)
    with pytest.raises(TransitionInterdite):
        envois.enregistrer_envoi_manuel(envoi, utilisateur)
    assert not boite.exists()
    parti = envois.preparer(canal="email", destinataire=payeur, corps="x")
    parti = envois.expedier(envois.confirmer(parti, utilisateur))
    with pytest.raises(TransitionInterdite):
        envois.annuler(parti, utilisateur)


def test_annulation_automatique_sans_utilisateur(envoi_email, payeur, utilisateur, boite,
                                                 donnees):
    with pytest.raises(ValueError):
        envois.annuler_automatiquement(envoi_email, "  ")
    envoi = envois.annuler_automatiquement(envoi_email, "paiement")
    assert envoi.statut == StatutEnvoi.ANNULE
    assert envois.annuler_automatiquement(envoi, "paiement").statut == StatutEnvoi.ANNULE
    entree = Journal.objects.get(action="envoi_annule", objet_id=envoi.pk)
    assert entree.utilisateur is None
    assert entree.detail == {"canal": "email", "automatique": True, "motif": "paiement"}
    with pytest.raises(TransitionInterdite):
        envois.expedier(envoi)
    # Confirmé puis en attente du réseau : encore annulable ; parti : refusé.
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        attente = envois.preparer(canal="email", destinataire=payeur, corps="x")
        attente = envois.expedier(envois.confirmer(attente, utilisateur))
        assert attente.statut == StatutEnvoi.EN_ATTENTE_RESEAU
        assert envois.annuler_automatiquement(attente, "avoir").statut == StatutEnvoi.ANNULE
        faux.hors_ligne = False
        assert envois.expedier_en_attente() == 0
    parti = envois.preparer(canal="email", destinataire=payeur, corps="x")
    parti = envois.expedier(envois.confirmer(parti, utilisateur))
    with pytest.raises(TransitionInterdite):
        envois.annuler_automatiquement(parti, "paiement")
    assert Envoi.objects.get(pk=parti.pk).statut == StatutEnvoi.ENVOYE


def test_annulation_pendant_l_attente_du_reseau(envoi_email, utilisateur, donnees):
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        envoi = envois.expedier(envois.confirmer(envoi_email, utilisateur))
        envois.annuler(envoi, utilisateur)
        faux.hors_ligne = False
        assert envois.expedier_en_attente() == 0
    assert faux.envoyes == []


# --- Mode réel, journal ----------------------------------------------------------------------


def test_mode_reel_rien_ne_part(payeur, utilisateur, settings, donnees):
    """Garde-fou coupé : un canal sans connecteur réel (ici Apicrypt) ne part pas ; l'envoi
    reste confirmé (l'e-mail, lui, est couvert par tests/documents/test_messagerie.py)."""
    settings.CONNECTEURS_MODE_SIMULATION = False
    envoi_apicrypt = envois.preparer(canal="apicrypt", destinataire=payeur, objet="Demande",
                                     corps=CORPS)
    assert envois.apercu(envoi_apicrypt)["simulation"] is False
    envoi = envois.confirmer(envoi_apicrypt, utilisateur)
    with pytest.raises(ConnecteurReelIndisponible):
        envois.expedier(envoi)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.CONFIRME and envoi.tentatives == 0
    rapport = envois.confirmer_et_expedier_lot([envoi], utilisateur)
    assert rapport.ecartes == [(envoi.pk, "ConnecteurReelIndisponible")]
    assert not (donnees / "simulation").exists()


def test_journal_sans_adresse_ni_corps(payeur, patient, utilisateur, donnees, caplog):
    lettre = ranger(PDF, type="courrier", nom="relance.pdf", patient=patient)
    faux = MessagerieSimulee(donnees)
    with caplog.at_level(logging.DEBUG):
        preparés = [
            envois.preparer(canal="email", destinataire=payeur, objet="FICTIF Alice", corps=CORPS),
            envois.preparer(canal="sms", destinataire=payeur, corps="Rappel FICTIF Alice"),
            envois.preparer(canal="courrier_simple", destinataire=payeur, pieces=[lettre],
                            corps=CORPS),
        ]
        envois.confirmer_et_expedier_lot(preparés, utilisateur)
        faux.hors_ligne = True
        with registre.remplacer(messagerie=faux, courrier=CourrierSimule(donnees)):
            envois.confirmer_et_expedier_lot(
                [envois.preparer(canal="email", destinataire=payeur, corps=CORPS)], utilisateur)
            faux.refuser, faux.hors_ligne = True, False
            envois.expedier_en_attente()
        envois.enregistrer_envoi_manuel(
            envois.preparer(canal="apicrypt", destinataire=payeur, corps=CORPS), utilisateur)
    traces = Journal.objects.filter(action__startswith="envoi_")
    actions = set(traces.values_list("action", flat=True))
    assert {"envoi_prepare", "envoi_confirme", "envoi_expedie", "envoi_en_attente_reseau",
            "envoi_echec", "envoi_manuel", "envoi_lot"} <= actions
    texte = json.dumps(list(traces.values_list("detail", flat=True)), ensure_ascii=False)
    texte += caplog.text
    for interdit in ("claire", "aidante", "06 00", "allée", "00100", "fictif", "confidentiel",
                     "rappel", "Tilleuls", "Fictive/"):
        assert interdit.lower() not in texte.lower(), interdit
