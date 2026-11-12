"""Critère du brief §12, lot 4 : « avec une horloge simulée, les relances suivent le
calendrier et s'arrêtent au paiement ». Calendrier d'exemple du brief §7 : J+30, J+45,
J+60, J+75 (mise en demeure), J+90 (fin de la procédure amiable)."""
import pytest
from django.core.exceptions import ValidationError

from apps.documents.models import StatutEnvoi
from apps.facturation.messages import euros
from apps.facturation.models import StatutFacture
from apps.relances import services
from apps.relances.models import ParametresRelances, Relance, StatutRelance
from apps.socle.models import Tache

from .conftest import J0, D

pytestmark = pytest.mark.django_db


def test_les_etapes_suivent_le_calendrier_jour_apres_jour(facture, horloge, traiter_jour):
    traitees = []
    for n in range(0, 96):
        horloge.jour(n)
        traitees += [(n, code) for code in traiter_jour(facture)]
    assert traitees == [
        (30, "relance_1"), (45, "relance_2"), (60, "relance_3"),
        (75, "mise_en_demeure"), (90, "fin_amiable"),
    ]
    envoyees = Relance.objects.filter(facture=facture, statut=StatutRelance.ENVOYEE)
    assert {r.etape: (r.envoyee_le - J0).days
            for r in envoyees} == {"relance_1": 30, "relance_2": 45, "relance_3": 60,
                                   "mise_en_demeure": 75, "fin_amiable": 90}
    # Fin de procédure : une tâche de décision, plus rien n'est dû ensuite.
    decision = Tache.objects.get(cle=services.cle_decision(facture.pk))
    assert decision.type == Tache.Type.MISE_EN_DEMEURE and decision.ouverte
    assert not services.relances_dues() and not services.decisions_dues()


def test_un_paiement_rapproche_a_j50_arrete_tout(facture, horloge, traiter_jour, payer):
    for n in range(0, 50):
        horloge.jour(n)
        # À partir de J+45, la relance 2 est préparée mais pas validée.
        traiter_jour(facture, valider=(n < 45))
    relance_2 = Relance.objects.get(facture=facture, etape="relance_2")
    assert relance_2.statut == StatutRelance.A_CONFIRMER
    envois = list(relance_2.envois.all())
    assert envois and all(e.statut == StatutEnvoi.A_CONFIRMER for e in envois)

    horloge.jour(50)
    payer(facture, D("35.35"))
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE

    relance_2.refresh_from_db()
    assert relance_2.statut == StatutRelance.ANNULEE and relance_2.motif_annulation == "paiement"
    assert all(e.statut == StatutEnvoi.ANNULE for e in relance_2.envois.all())
    for n in range(50, 96):
        horloge.jour(n)
        assert traiter_jour(facture) == []
    assert list(Relance.objects.filter(facture=facture, statut=StatutRelance.ENVOYEE)
                .values_list("etape", flat=True)) == ["relance_1"]


def test_paiement_partiel_la_relance_suivante_porte_le_solde(facture, horloge, traiter_jour,
                                                             payer, utilisateur):
    for n in range(0, 40):
        horloge.jour(n)
        traiter_jour(facture)
    payer(facture, D("10.00"))
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ENVOYEE
    horloge.jour(45)
    (due,) = services.relances_dues()
    assert due.code == "relance_2" and due.montant == D("25.35")
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    assert relance.montant == D("25.35")
    (envoi,) = relance.envois.all()
    assert euros(D("25.35")) in envoi.corps and euros(D("35.35")) in envoi.corps


def test_paiement_partiel_apres_preparation_rend_la_relance_perimee(
        facture, horloge, utilisateur, payer):
    horloge.jour(30)
    (due,) = services.relances_dues()
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    payer(facture, D("5.00"))
    rapport = services.valider_lot([relance], utilisateur)
    assert rapport.ecartees == [(relance.pk, "solde_modifie")] and not rapport.envoyees
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ANNULEE
    assert all(e.statut == StatutEnvoi.ANNULE for e in relance.envois.all())
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.montant == D("30.35")


def test_revue_en_retard_ecart_minimal_respecte(facture, horloge, traiter_jour):
    # Personne n'ouvre l'application avant J+50 : la relance 1 part en retard.
    horloge.jour(50)
    assert traiter_jour(facture) == ["relance_1"]
    for n in range(51, 57):
        horloge.jour(n)
        assert services.relances_dues() == []
    horloge.jour(57)  # 50 + écart minimal de 7 jours, et non J+45
    (due,) = services.relances_dues()
    assert due.code == "relance_2" and due.retard_jours == 0


def test_une_seule_etape_a_la_fois(facture, horloge):
    horloge.jour(80)
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.retard_jours == 50


def test_calendrier_modifie_pris_en_compte(facture, horloge):
    parametres = ParametresRelances.charger()
    calendrier = parametres.calendrier
    calendrier[0]["jour"] = 20
    parametres.calendrier = calendrier
    parametres.save()
    horloge.jour(19)
    assert services.relances_dues() == []
    horloge.jour(20)
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.date_due.isoformat() == "2026-03-22"


@pytest.mark.parametrize("calendrier", [
    [{"code": "relance_1", "jour": 30, "canaux": ["email"]},
     {"code": "relance_2", "jour": 30, "canaux": ["email"]}],               # jours non croissants
    [{"code": "relance_1", "jour": 30, "canaux": ["pigeon"]}],              # canal inconnu
    [{"code": "relance_9", "jour": 30, "canaux": ["email"]}],               # code inconnu
    [{"code": "relance_1", "jour": 30, "canaux": []}],                      # aucun canal
    [{"code": "relance_2", "jour": 30, "canaux": ["email"]},
     {"code": "relance_1", "jour": 40, "canaux": ["email"]}],               # ordre inversé
    [],                                                                     # vide
    "J+30",                                                                 # pas une liste
])
def test_calendrier_invalide_refuse(db, calendrier):
    parametres = ParametresRelances.charger()
    parametres.calendrier = calendrier
    with pytest.raises(ValidationError):
        parametres.full_clean()
    with pytest.raises(ValidationError):
        parametres.save()
    assert ParametresRelances.objects.get().calendrier[0]["jour"] == 30


def test_calendrier_par_defaut_est_celui_du_brief(db):
    calendrier = ParametresRelances.charger().vers_calendrier()
    assert [(e.code.value, e.jour) for e in calendrier.etapes] == [
        ("relance_1", 30), ("relance_2", 45), ("relance_3", 60),
        ("mise_en_demeure", 75), ("fin_amiable", 90),
    ]
    assert calendrier.echeance_jours == 30
    assert calendrier.delai_mise_en_demeure_jours == 15
    assert calendrier.seuil_mise_en_demeure == D("0.00")
    assert calendrier.ecart_minimal_jours == 7


def test_facture_non_envoyee_ni_relancee(ancre, creer_acte, creer_patient, utilisateur,
                                         faux_pdf, horloge):
    from apps.facturation import services as facturation

    acte = creer_acte(creer_patient())
    (brouillon,) = facturation.preparer_brouillons(patient=acte.patient)
    facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    horloge.jour(60)
    assert services.relances_dues() == []


def test_facture_d_etablissement_hors_du_circuit_des_patients(facture, lieu, horloge):
    """Lot 6 : une facture d'établissement (sans patient ni contact destinataire) ne fait
    pas échouer l'examen ; sa relance n'est pas encore branchée."""
    from apps.facturation.models import Facture, TypeFacture

    etablissement = Facture.objects.create(
        type=TypeFacture.ETABLISSEMENT, lieu=lieu, numero="ETAB-FICTIVE-1",
        statut=StatutFacture.ENVOYEE, envoyee_le=J0, total=D("100.00"),
        reference_paiement="ETAB-FICTIVE-1",
    )
    horloge.jour(30)
    assert [d.facture for d in services.relances_dues()] == [facture]
    assert not services.faits_de(etablissement).patient_decede
    with pytest.raises(services.ErreurRelance):
        services.preparer_relance(etablissement, "relance_1", [])
