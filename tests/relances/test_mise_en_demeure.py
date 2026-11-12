"""Mise en demeure (brief §6.7, §7 Règles de relance, règles 5 et 6) : validation
explicite hors lot, mentions obligatoires, numéro de suivi et avis de réception ; sous le
seuil, abandon proposé ; décision de fin de procédure."""
import html
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from django.conf import settings

from apps.documents.models import CanalEnvoi, StatutEnvoi
from apps.documents.navigateur import trouver_navigateur
from apps.documents.stockage import ouvrir
from apps.facturation.messages import euros
from apps.facturation.models import StatutCreance
from apps.referentiels.models import ContactPatient, MesureProtection, RoleContact
from apps.relances import services
from apps.relances.models import (
    DecisionFinale,
    ParametresRelances,
    Relance,
    StatutRelance,
    SuiviRecouvrement,
)
from apps.socle.models import Journal, Tache

from .conftest import D, creance_payeur

pytestmark = pytest.mark.django_db


@pytest.fixture
def a_j75(facture, avancer_jusqua):
    n = avancer_jusqua(facture, "mise_en_demeure")
    assert n == 75
    return facture


def test_mise_en_demeure_refusee_dans_un_lot_et_sans_confirmation(a_j75, utilisateur,
                                                                   pdf_relances):
    facture = a_j75
    relance = services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
    assert relance.statut == StatutRelance.A_CONFIRMER
    with pytest.raises(services.MiseEnDemeureHorsLot):
        services.valider_lot([relance], utilisateur)
    for confirmation in (False, None, "oui", 1):
        with pytest.raises(services.ConfirmationRequise):
            services.valider_mise_en_demeure(relance, utilisateur, confirmation=confirmation)
    assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in relance.envois.all())
    relance = services.valider_mise_en_demeure(relance, utilisateur, confirmation=True)
    assert relance.statut == StatutRelance.ENVOYEE


def test_lettre_porte_toutes_les_mentions_de_la_regle_6(a_j75, cabinet, pdf_relances):
    facture = a_j75
    relance = services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
    lettre = html.unescape(pdf_relances.htmls[-1])
    debiteur = facture.destinataire
    assert relance.date_lettre.isoformat() == "2026-05-16"
    assert relance.date_limite.isoformat() == "2026-05-31"
    for mention in (
        "16/05/2026",                                           # date
        "Mme Camille Orthofictive", "1 rue de l'Exemple", "00000 Ville-Fictive",  # créancier
        debiteur.nom.upper(), "3 allée des Essais", "00100 VILLE-TEST",           # débiteur
        "MISE EN DEMEURE",                                      # mention
        facture.reference_paiement, facture.numero, "02/03/2026", euros(D("35.35")),  # créance
        "je vous mets en demeure de me régler la somme de",    # demande de paiement
        "15 jours", "au plus tard le 31/05/2026",              # délai précis, date en clair
        "procédure de recouvrement judiciaire",                # suite envisagée
        "Lettre recommandée avec avis de réception",
    ):
        assert mention in lettre, mention
    # Signature après le corps de la lettre.
    assert lettre.rindex("Camille Orthofictive") > lettre.index("MISE EN DEMEURE")
    intitule = facture.creances.get().acte.nomenclature.libelle
    assert intitule not in lettre


def test_envois_numero_de_suivi_et_avis_de_reception(a_j75, utilisateur, pdf_relances):
    facture = a_j75
    relance = services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
    envois = {e.canal: e for e in relance.envois.all()}
    assert set(envois) == {CanalEnvoi.RECOMMANDE_AR, CanalEnvoi.EMAIL}
    assert list(envois[CanalEnvoi.RECOMMANDE_AR].pieces.all()) == [relance.document]
    assert facture.reference_paiement in envois[CanalEnvoi.EMAIL].objet
    assert set(envois[CanalEnvoi.EMAIL].pieces.all()) == {relance.document, facture.document}

    with pytest.raises(services.ErreurRelance):  # pas avant l'envoi
        services.enregistrer_avis_reception(relance, b"%PDF-1.4 avis", "Avis.pdf")
    relance = services.valider_mise_en_demeure(relance, utilisateur, confirmation=True)
    recommande = relance.envois.get(canal=CanalEnvoi.RECOMMANDE_AR)
    assert recommande.statut == StatutEnvoi.ENVOYE and recommande.simule
    assert relance.numero_suivi == recommande.identifiant_externe
    assert relance.numero_suivi.startswith("SIMU-COURRIER-")

    relance = services.enregistrer_avis_reception(relance, b"%PDF-1.4 avis fictif",
                                                  "Avis de reception.pdf", utilisateur)
    assert relance.avis_reception.type == "preuve_envoi"
    assert relance.avis_reception.patient == facture.patient
    assert ouvrir(relance.avis_reception).read_bytes() == b"%PDF-1.4 avis fictif"
    with pytest.raises(services.ErreurRelance):
        services.enregistrer_avis_reception(relance, b"%PDF-1.4 autre", "Avis 2.pdf")
    assert Journal.objects.filter(action="avis_reception", objet_id=relance.pk).exists()


def test_lettre_d_un_autre_jour_perimee(a_j75, utilisateur, horloge, pdf_relances):
    relance = services.preparer_mise_en_demeure(a_j75, generer_pdf=pdf_relances)
    horloge.jour(76)
    with pytest.raises(services.LettrePerimee):
        services.valider_mise_en_demeure(relance, utilisateur, confirmation=True)
    services.annuler_relance(relance, utilisateur)
    nouvelle = services.preparer_mise_en_demeure(a_j75, generer_pdf=pdf_relances)
    assert nouvelle.date_limite.isoformat() == "2026-06-01"
    services.valider_mise_en_demeure(nouvelle, utilisateur, confirmation=True)


def test_sous_protection_au_representant_legal(ancre, creer_acte, creer_patient, creer_contact,
                                               emettre_et_envoyer, avancer_jusqua,
                                               pdf_relances):
    patient = creer_patient(mesure_protection=MesureProtection.HABILITATION_FAMILIALE)
    tuteur = creer_contact()
    ContactPatient.objects.create(patient=patient, contact=tuteur,
                                  role=RoleContact.REPRESENTANT_LEGAL)
    aidant = creer_contact()
    ContactPatient.objects.create(patient=patient, contact=aidant, role=RoleContact.AIDANT)
    facture = emettre_et_envoyer(creer_acte(patient))
    avancer_jusqua(facture, "mise_en_demeure")
    (due,) = services.relances_dues()
    assert due.mise_en_demeure and due.destinataires_coches == [tuteur]
    assert aidant.pk not in {d.contact.pk for d in due.destinataires}
    with pytest.raises(services.DestinataireInvalide):
        services.preparer_mise_en_demeure(facture, aidant, generer_pdf=pdf_relances)
    relance = services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
    assert list(relance.destinataires.all()) == [tuteur]


def test_sans_adresse_postale_pas_de_mise_en_demeure(ancre, creer_acte, creer_patient,
                                                    creer_contact, emettre_et_envoyer,
                                                    avancer_jusqua, pdf_relances, utilisateur):
    payeur = creer_contact(adresse=False)
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    avancer_jusqua(facture, "relance_3")
    # Relance 3 : ni courrier ni téléphone, la tâche d'appel est ouverte quand même.
    relance = services.preparer_relance(facture, "relance_3", [payeur], utilisateur=utilisateur)
    services.valider_lot([relance], utilisateur)
    avancer_jusqua(facture, "mise_en_demeure", depuis=61)
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
    assert not Relance.objects.filter(etape="mise_en_demeure").exists()


# --- Seuil, abandon, décision -------------------------------------------------------------------


def test_sous_le_seuil_tache_d_abandon_au_lieu_de_la_mise_en_demeure(
        facture, avancer_jusqua, utilisateur, pdf_relances):
    parametres = ParametresRelances.charger()
    parametres.seuil_mise_en_demeure = D("50.00")
    parametres.save()
    n = avancer_jusqua(facture, "abandon_a_proposer")
    assert n == 75
    assert services.relances_dues() == []
    with pytest.raises(services.EtapeNonDue):
        services.preparer_mise_en_demeure(facture, generer_pdf=pdf_relances)
    (tache,) = services.ouvrir_taches_decision(utilisateur=utilisateur)
    assert tache.type == Tache.Type.MISE_EN_DEMEURE
    assert tache.cle == f"relance:{facture.pk}:abandon"
    assert facture.patient.nom not in tache.libelle
    assert services.ouvrir_taches_decision(utilisateur=utilisateur) == [tache]  # idempotent

    with pytest.raises(services.DecisionInvalide):
        services.decider(facture, DecisionFinale.ABANDON, "", utilisateur)
    suivi = services.decider(facture, DecisionFinale.ABANDON, "montant inférieur au coût du recommandé",
                             utilisateur)
    assert suivi.decision_finale == DecisionFinale.ABANDON and suivi.abandonnee_le
    creance = creance_payeur(facture)
    assert creance.statut == StatutCreance.ABANDONNEE
    assert creance.motif.startswith("Abandon de créance : montant inférieur")
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    assert services.relances_dues() == [] and services.decisions_dues() == []
    with pytest.raises(services.DecisionInvalide):
        services.decider(facture, DecisionFinale.ACTION_EN_JUSTICE, "", utilisateur)


def test_fin_de_procedure_action_en_justice(facture, avancer_jusqua, horloge, traiter_jour,
                                            utilisateur):
    n = avancer_jusqua(facture, "fin_procedure")
    assert n == 90
    traiter_jour(facture)
    tache = Tache.objects.get(cle=f"relance:{facture.pk}:decision")
    assert tache.ouverte and tache.type == Tache.Type.MISE_EN_DEMEURE
    suivi = services.decider(facture, DecisionFinale.ACTION_EN_JUSTICE, "", utilisateur)
    assert suivi.decision_finale == DecisionFinale.ACTION_EN_JUSTICE
    assert creance_payeur(facture).statut == StatutCreance.OUVERTE  # rien d'autre
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    horloge.jour(120)
    assert services.relances_dues() == [] and services.decisions_dues() == []
    with pytest.raises(services.DecisionInvalide):
        services.decider(facture, "transaction", "x", utilisateur)


def test_decision_inconnue_refusee(facture, utilisateur):
    with pytest.raises(services.DecisionInvalide):
        services.decider(facture, "", "motif", utilisateur)
    assert not SuiviRecouvrement.objects.filter(decision_finale__gt="").exists()


# --- Vrai PDF ---------------------------------------------------------------------------------


@pytest.mark.navigateur
@pytest.mark.skipif(trouver_navigateur() is None, reason="aucun navigateur Edge ou Chrome installé")
def test_vrai_pdf_de_mise_en_demeure(a_j75, cabinet):
    relance = services.preparer_mise_en_demeure(a_j75)  # générateur par défaut : Edge
    contenu = ouvrir(relance.document).read_bytes()
    assert contenu.startswith(b"%PDF-") and b"%%EOF" in contenu[-1024:]
    sorties = Path(settings.BASE_DIR) / "sorties"
    sorties.mkdir(exist_ok=True)
    destination = sorties / "lot4-mise-en-demeure-fictive.pdf"
    fd, temporaire = tempfile.mkstemp(dir=sorties, prefix=".lot4-", suffix=".partiel")
    with os.fdopen(fd, "wb") as sortie, open(ouvrir(relance.document), "rb") as entree:
        shutil.copyfileobj(entree, sortie)
    os.replace(temporaire, destination)
    assert destination.read_bytes() == contenu
