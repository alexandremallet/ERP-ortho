"""Arrêts et suspensions (brief §6.7 « Arrêts », §7 Règles de relance, règles 2, 3 et 7) :
paiement, contestation, décès, avoir ; alerte de prescription."""
from datetime import date

import pytest

from apps.documents.models import StatutEnvoi
from apps.facturation import services as facturation
from apps.relances import services
from apps.relances.models import ParametresRelances, Relance, StatutRelance
from apps.socle.models import Tache

from .conftest import D

pytestmark = pytest.mark.django_db


def _preparer_due(facture, utilisateur, generer_pdf=None):
    (due,) = [d for d in services.relances_dues() if d.facture.pk == facture.pk]
    return services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                     utilisateur=utilisateur, generer_pdf=generer_pdf)


def test_contestation_suspend_puis_reprise(facture, horloge, utilisateur):
    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    with pytest.raises(ValueError):
        services.contester(facture, "  ", utilisateur)
    suivi = services.contester(facture, "Le payeur conteste le nombre d'actes", utilisateur)
    assert suivi.contestee
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ANNULEE and relance.motif_annulation == "contestation"
    assert all(e.statut == StatutEnvoi.ANNULE for e in relance.envois.all())
    tache = Tache.objects.get(cle=f"relance:{facture.pk}:contestation")
    assert tache.ouverte and facture.patient.nom not in tache.libelle
    assert services.relances_dues() == []
    (decision,) = services.decisions_dues()
    assert decision.motif == "suspendue_contestation"
    # Une relance préparée avant la contestation ne partirait pas.
    assert services.contester(facture, "autre motif", utilisateur) == suivi  # idempotent

    horloge.jour(40)
    services.lever_contestation(facture, utilisateur)
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    (due,) = services.relances_dues()
    assert due.code == "relance_1"
    with pytest.raises(services.ErreurRelance):
        services.lever_contestation(facture, utilisateur)


def test_relance_preparee_puis_contestee_ecartee_du_lot(facture, horloge, utilisateur):
    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    services.contester(facture, "contestation", utilisateur)
    rapport = services.valider_lot([relance], utilisateur)
    assert rapport.ecartees == [(relance.pk, "annulee")] and not rapport.envois.envoyes


def test_deces_suspend_et_ouvre_une_tache_de_decision(facture, horloge, utilisateur):
    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    patient = facture.patient
    patient.date_deces = date(2026, 3, 30)
    patient.save()
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ANNULEE and relance.motif_annulation == "deces"
    (tache,) = Tache.objects.filter(cle=f"relance:{facture.pk}:deces")
    assert tache.ouverte and patient.nom not in tache.libelle
    patient.save()  # idempotent
    assert Tache.objects.filter(cle=f"relance:{facture.pk}:deces").count() == 1
    assert services.relances_dues() == []
    assert [d.motif for d in services.decisions_dues()] == ["suspendue_deces"]
    with pytest.raises(services.EtapeNonDue):
        services.preparer_relance(facture, "relance_1", [facture.destinataire])


def test_avoir_annule_les_relances(facture, horloge, utilisateur, faux_pdf):
    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    facturation.emettre_avoir(facture, "Bascule vers l'Assurance Maladie", utilisateur,
                              generer_pdf=faux_pdf)
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ANNULEE and relance.motif_annulation == "avoir"
    assert services.relances_dues() == []
    faits = services.faits_de(facture)
    assert faits.basculee_assurance_maladie


def test_paiement_clot_la_tache_d_appel(facture, avancer_jusqua, utilisateur, payer,
                                        pdf_relances):
    avancer_jusqua(facture, "relance_3")
    relance = _preparer_due(facture, utilisateur, pdf_relances)
    tache = relance.tache_appel
    assert tache.ouverte
    payer(facture, D("35.35"))
    tache.refresh_from_db()
    relance.refresh_from_db()
    assert tache.statut == Tache.Statut.ANNULEE
    assert relance.statut == StatutRelance.ANNULEE


def test_relance_envoyee_ne_s_annule_plus(facture, horloge, utilisateur):
    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    services.valider_lot([relance], utilisateur)
    with pytest.raises(services.ErreurRelance):
        services.annuler_relance(relance, utilisateur)


def test_hors_ligne_la_relance_attend_le_reseau(facture, horloge, utilisateur, settings):
    from apps.documents import envois as service_envois
    from connecteurs import registre
    from connecteurs.simulation import MessagerieSimulee

    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    messagerie = MessagerieSimulee(settings.DATA_DIR)
    messagerie.hors_ligne = True
    with registre.remplacer(messagerie=messagerie):
        rapport = services.valider_lot([relance], utilisateur)
    assert rapport.en_attente == [relance.pk]
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.A_CONFIRMER and relance.validee_le
    horloge.jour(32)
    assert service_envois.expedier_en_attente() == 1
    assert services.synchroniser_envois() == 1
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ENVOYEE
    assert relance.envoyee_le.date().isoformat() == "2026-04-03"  # date du départ réel


def test_alerte_de_prescription(facture, utilisateur):
    parametres = ParametresRelances.charger()
    parametres.duree_prescription_jours = 100
    parametres.preavis_prescription_jours = 10
    parametres.save()
    assert services.alertes_prescription(date(2026, 5, 30)) == []  # émise le 02/03 : J+89
    (tache,) = services.alertes_prescription(date(2026, 5, 31))  # 10 jours avant le 10/06
    assert tache.cle == f"relance:{facture.pk}:prescription"
    assert tache.echeance == date(2026, 6, 10)
    assert facture.patient.nom not in tache.libelle
    assert services.alertes_prescription(date(2026, 6, 2)) == [tache]  # idempotent


def test_preavis_superieur_a_la_duree_refuse(db):
    from django.core.exceptions import ValidationError

    parametres = ParametresRelances.charger()
    parametres.duree_prescription_jours = 10
    parametres.preavis_prescription_jours = 20
    with pytest.raises(ValidationError):
        parametres.save()


def test_relances_non_annulees_une_seule_par_etape(facture, horloge, utilisateur):
    from django.db import IntegrityError, transaction

    horloge.jour(30)
    relance = _preparer_due(facture, utilisateur)
    with pytest.raises(IntegrityError), transaction.atomic():
        Relance.objects.create(facture=facture, etape="relance_1", date_due=relance.date_due,
                               montant=relance.montant)
