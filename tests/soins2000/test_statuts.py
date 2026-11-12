"""Statuts de la saisie Soins 2000 et tâches (brief §6.10, §6.11) — données fictives."""
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.actes.models import Acte, Realisation
from apps.actes.services import enregistrer_acte
from apps.facturation.models import Creance, Debiteur, StatutCreance
from apps.paiements.models import ModePaiement
from apps.paiements.operations import annuler_paiement, enregistrer_paiement
from apps.soins2000 import services
from apps.soins2000.models import SaisieSoins2000, StatutSaisie
from apps.socle.models import Journal, Tache

pytestmark = pytest.mark.django_db


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="gestion-fictive",
                                                 password="mot-de-passe-fictif")


@pytest.fixture
def acte_e(lieu, creer_patient, creer_acte, medecin_complet):
    """Carte Vitale lue, ordonnance pas encore reçue : circuit E."""
    return creer_acte(creer_patient(lieu), prescripteur=medecin_complet)


@pytest.fixture
def acte_d(acte_e, ordonnance_controlee, medecin_complet):
    """La même, ordonnance conforme hors ALD reçue : circuit D, prêt à facturer."""
    ordonnance_controlee(acte_e.patient, actes=[acte_e], prescripteur=medecin_complet)
    acte_e.refresh_from_db()
    assert acte_e.circuit == "D"
    return acte_e


def _saisie(acte) -> SaisieSoins2000:
    return SaisieSoins2000.objects.get(acte=acte)


def _tache(acte, cle=services.cle_tache_saisie):
    return Tache.objects.filter(cle=cle(acte.pk)).order_by("-cree_le", "-id").first()


def _creance_cpam(acte) -> Creance:
    return Creance.objects.get(acte=acte, debiteur=Debiteur.CPAM, statut__in=["ouverte", "soldee"])


# --- Calcul automatique ------------------------------------------------------------------


def test_carte_lue_sans_ordonnance_puis_pret_a_facturer(acte_e, ordonnance_controlee,
                                                         medecin_complet):
    saisie = _saisie(acte_e)
    assert saisie.statut == StatutSaisie.CARTE_LUE_SANS_ORDONNANCE and saisie.dans_la_liste
    assert _tache(acte_e) is None

    ordonnance_controlee(acte_e.patient, actes=[acte_e], prescripteur=medecin_complet)
    saisie.refresh_from_db()
    assert saisie.statut == StatutSaisie.PRET_A_FACTURER
    tache = _tache(acte_e)
    assert tache.statut == Tache.Statut.A_FAIRE and tache.type == Tache.Type.SOINS2000
    assert tache.libelle.startswith("Fiche Soins 2000 à saisir")
    assert tache.url_cible == reverse("soins2000:fiche", args=[acte_e.pk])
    assert (tache.objet_type, tache.objet_id) == ("actes.acte", acte_e.pk)


def test_circuit_c_d_concernes_mais_pas_e_sans_carte_ni_f(lieu, creer_patient, creer_acte):
    sans_carte = creer_acte(creer_patient(lieu), carte_vitale=False, attestation_droits=True)
    assert sans_carte.circuit == "E"
    assert not SaisieSoins2000.objects.filter(acte=sans_carte).exists()
    total = creer_acte(creer_patient(lieu), carte_vitale=False)
    assert total.circuit == "F"
    assert services.synchroniser(total) is None
    assert not SaisieSoins2000.objects.filter(acte=total).exists()


def test_acte_qui_sort_des_circuits_quitte_la_liste_sans_suppression(acte_d):
    saisie = _saisie(acte_d)
    assert _tache(acte_d).ouverte
    acte_d.realisation = Realisation.ANNULE
    enregistrer_acte(acte_d)
    saisie.refresh_from_db()
    assert not saisie.dans_la_liste
    assert _tache(acte_d).statut == Tache.Statut.ANNULEE
    # Le retour de l'acte le remet dans la liste, tâche rouverte.
    acte_d.realisation = Realisation.REALISE
    enregistrer_acte(acte_d)
    saisie.refresh_from_db()
    assert saisie.dans_la_liste and saisie.statut == StatutSaisie.PRET_A_FACTURER
    assert _tache(acte_d).ouverte
    assert Tache.objects.filter(cle=services.cle_tache_saisie(acte_d.pk),
                                statut=Tache.Statut.A_FAIRE).count() == 1


def test_synchroniser_idempotent(acte_d):
    services.synchroniser(acte_d)
    avant = (list(SaisieSoins2000.objects.values()), Tache.objects.count(),
             Journal.objects.count())
    for _ in range(3):
        services.synchroniser(acte_d)
        enregistrer_acte(Acte.objects.get(pk=acte_d.pk))
        assert services.actualiser_paiements() == 0
    assert (list(SaisieSoins2000.objects.values()), Tache.objects.count(),
            Journal.objects.count()) == avant
    assert SaisieSoins2000.objects.filter(acte=acte_d).count() == 1


def test_aucune_suppression(acte_d):
    saisie = _saisie(acte_d)
    with pytest.raises(ValidationError):
        saisie.delete()
    with pytest.raises(ValidationError):
        SaisieSoins2000.objects.all().delete()


# --- Gestes de l'utilisatrice -----------------------------------------------------------


def test_marquer_facture_clot_la_tache(acte_d, utilisateur, horloge):
    saisie = services.marquer_facture(_saisie(acte_d), utilisateur)
    assert saisie.statut == StatutSaisie.FACTURE
    assert saisie.facture_le == horloge.instant
    assert _tache(acte_d).statut == Tache.Statut.FAITE
    entree = Journal.objects.filter(action="soins2000_statut").latest("pk")
    assert entree.detail["vers"] == StatutSaisie.FACTURE and entree.utilisateur == utilisateur
    # Idempotent ; l'acte réenregistré ne rouvre rien.
    services.marquer_facture(saisie, utilisateur)
    enregistrer_acte(Acte.objects.get(pk=acte_d.pk))
    assert _saisie(acte_d).statut == StatutSaisie.FACTURE
    assert not Tache.objects.filter(cle=services.cle_tache_saisie(acte_d.pk),
                                    statut=Tache.Statut.A_FAIRE).exists()


def test_marquer_facture_refuse_sans_ordonnance(acte_e, utilisateur):
    with pytest.raises(services.SaisieImpossible):
        services.marquer_facture(_saisie(acte_e), utilisateur)
    assert _saisie(acte_e).statut == StatutSaisie.CARTE_LUE_SANS_ORDONNANCE


@pytest.mark.parametrize("motif", ["", "   ", None])
def test_rejet_exige_un_motif(acte_d, utilisateur, motif):
    services.marquer_facture(_saisie(acte_d), utilisateur)
    with pytest.raises(ValidationError):
        services.marquer_rejete(_saisie(acte_d), motif, utilisateur)
    assert _saisie(acte_d).statut == StatutSaisie.FACTURE
    assert _tache(acte_d, services.cle_tache_rejet) is None


def test_rejet_ouvre_une_tache_puis_nouvelle_facturation_la_clot(acte_d, utilisateur):
    services.marquer_facture(_saisie(acte_d), utilisateur)
    saisie = services.marquer_rejete(_saisie(acte_d), "Motif fictif de rejet", utilisateur)
    assert saisie.statut == StatutSaisie.REJETE and saisie.motif_rejet == "Motif fictif de rejet"
    rejet = _tache(acte_d, services.cle_tache_rejet)
    assert rejet.ouverte and rejet.type == Tache.Type.SOINS2000
    assert rejet.url_cible == reverse("soins2000:fiche", args=[acte_d.pk])
    # Le motif saisi n'entre jamais au journal.
    assert not any("Motif fictif" in str(e.detail) for e in Journal.objects.all())
    # Réenregistrer l'acte ne crée pas de seconde tâche de rejet.
    enregistrer_acte(Acte.objects.get(pk=acte_d.pk))
    assert Tache.objects.filter(cle=services.cle_tache_rejet(acte_d.pk)).count() == 1

    services.marquer_facture(_saisie(acte_d), utilisateur)
    assert _saisie(acte_d).statut == StatutSaisie.FACTURE
    assert _tache(acte_d, services.cle_tache_rejet).statut == Tache.Statut.FAITE


def test_rejet_refuse_sur_carte_lue_sans_ordonnance(acte_e, utilisateur):
    with pytest.raises(services.SaisieImpossible):
        services.marquer_rejete(_saisie(acte_e), "Motif fictif", utilisateur)


# --- Paiement ---------------------------------------------------------------------------


def test_paye_quand_la_creance_cpam_est_soldee_par_un_paiement(acte_d, utilisateur):
    services.marquer_facture(_saisie(acte_d), utilisateur)
    creance = _creance_cpam(acte_d)
    with transaction.atomic():
        paiement = enregistrer_paiement(
            date=date(2026, 3, 20), montant=creance.montant, mode=ModePaiement.CPAM,
            repartition=[(creance, creance.montant)], utilisateur=utilisateur,
        )
    creance.refresh_from_db()
    assert creance.statut == StatutCreance.SOLDEE
    saisie = _saisie(acte_d)
    assert saisie.statut == StatutSaisie.PAYE and saisie.paye_le is not None
    assert services.actualiser_paiements() == 0  # idempotent

    # Paiement annulé : la saisie redevient « facturé ».
    annuler_paiement(paiement, "Annulation fictive", utilisateur)
    assert _saisie(acte_d).statut == StatutSaisie.FACTURE
    assert _saisie(acte_d).paye_le is None


def test_actualiser_paiements_rattrape_un_solde_direct(acte_d, utilisateur):
    services.marquer_facture(_saisie(acte_d), utilisateur)
    # Créance soldée sans passer par son save() : actualiser_paiements la rattrape.
    Creance.objects.filter(pk=_creance_cpam(acte_d).pk).update(statut=StatutCreance.SOLDEE)
    assert _saisie(acte_d).statut == StatutSaisie.FACTURE
    assert services.actualiser_paiements() == 1
    assert _saisie(acte_d).statut == StatutSaisie.PAYE
    assert services.actualiser_paiements() == 0


def test_paye_aussi_si_la_saisie_n_a_pas_ete_notee(acte_d):
    creance = _creance_cpam(acte_d)
    creance.statut = StatutCreance.SOLDEE
    creance.save()
    assert _saisie(acte_d).statut == StatutSaisie.PAYE
    assert _tache(acte_d).statut == Tache.Statut.FAITE


# --- Confidentialité --------------------------------------------------------------------


def test_taches_et_journal_sans_nom_de_patient(acte_d, utilisateur):
    services.marquer_facture(_saisie(acte_d), utilisateur)
    services.marquer_rejete(_saisie(acte_d), "Motif fictif", utilisateur)
    patient = acte_d.patient
    interdits = [patient.nom.lower(), patient.prenom.lower()]
    for entree in Journal.objects.all():
        texte = f"{entree.action} {entree.detail}".lower()
        assert not any(i in texte for i in interdits), entree.action
    for libelle in Tache.objects.values_list("libelle", flat=True):
        assert not any(i in libelle.lower() for i in interdits), libelle
    assert patient.nom not in str(_saisie(acte_d))
