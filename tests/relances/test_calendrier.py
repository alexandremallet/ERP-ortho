"""Critère du brief §12, lot 4 : « avec une horloge simulée, les relances suivent le
calendrier et s'arrêtent au paiement ». Calendrier d'exemple du brief §7 (J+30, J+45,
J+60, J+75 pour la mise en demeure), adapté par les décisions de l'utilisateur :

- D40 : dix jours au moins entre deux relances ;
- D41 : rien ne part le dimanche (une échéance du dimanche passe au lundi) ;
- D42 : sous le montant minimal, seulement l'e-mail et l'appel, jamais de courrier ;
- D43 : après la mise en demeure, un rappel tous les 30 jours, sans fin, jusqu'au paiement
  ou jusqu'à l'arrêt décidé par l'utilisatrice ; plus de fin de procédure ni d'abandon
  proposés.

J0 = lundi 2 mars 2026 ; J+90 = dimanche 31 mai ; J+195 = dimanche 13 septembre.
"""
from datetime import date

import pytest
from django.core.exceptions import ValidationError

from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation.messages import euros
from apps.facturation.models import StatutFacture
from apps.relances import services
from apps.relances.models import ParametresRelances, Relance, StatutRelance
from apps.socle.models import Tache
from regles.relances import Canal

from .conftest import J0, D

pytestmark = pytest.mark.django_db

# Jours (après J0) où une étape part, au-dessus du montant minimal, sans paiement.
CALENDRIER_ATTENDU = [
    (30, "relance_1"), (45, "relance_2"), (60, "relance_3"), (75, "mise_en_demeure"),
    # Rappels : 30 jours après la dernière relance faite, et pas avant la fin du délai de
    # la mise en demeure ; J+195 est un dimanche → lundi J+196.
    (105, "rappel"), (135, "rappel"), (165, "rappel"), (196, "rappel"), (226, "rappel"),
]


def test_les_etapes_suivent_le_calendrier_puis_les_rappels_sans_fin(facture, horloge,
                                                                    traiter_jour):
    traitees = []
    for n in range(0, 230):
        horloge.jour(n)
        traitees += [(n, code) for code in traiter_jour(facture)]
    assert traitees == CALENDRIER_ATTENDU
    envoyees = Relance.objects.filter(facture=facture, statut=StatutRelance.ENVOYEE)
    assert sorted((r.envoyee_le - J0).days for r in envoyees) == [n for n, _ in
                                                                  CALENDRIER_ATTENDU]
    # Les rappels partent par e-mail, avec leur propre texte.
    for rappel in envoyees.filter(etape="rappel"):
        (envoi,) = rappel.envois.all()
        assert envoi.canal == CanalEnvoi.EMAIL and envoi.statut == StatutEnvoi.ENVOYE
        assert envoi.objet == f"Nouveau rappel : facture {facture.reference_paiement}"
    # Plus de fin de procédure, plus de tâche de décision ni d'abandon proposé.
    assert not Relance.objects.filter(facture=facture, etape="fin_amiable").exists()
    assert not Tache.objects.filter(cle__in=[services.cle_decision(facture.pk),
                                             services.cle_abandon(facture.pk)]).exists()
    assert services.decisions_dues() == []


def test_rien_ne_part_le_dimanche(facture, horloge, utilisateur):
    parametres = ParametresRelances.charger()
    calendrier = parametres.calendrier
    calendrier[0]["jour"] = 34  # J+34 = dimanche 5 avril
    parametres.calendrier = calendrier
    parametres.save()
    horloge.jour(34)
    assert horloge.instant.date().isoweekday() == 7
    assert services.relances_dues() == []
    # Aucune préparation ni validation un dimanche.
    with pytest.raises(services.JourSansEnvoi) as refus:
        services.preparer_relance(facture, "relance_1", [facture.destinataire])
    assert str(refus.value) == "Pas d'envoi le dimanche : revenez lundi."
    horloge.jour(35)
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.date_due == date(2026, 4, 6) and due.retard_jours == 0
    relance = services.preparer_relance(facture, "relance_1", due.destinataires_coches,
                                        utilisateur=utilisateur)
    # Préparée le lundi, laissée en attente : la validation est refusée le dimanche suivant.
    horloge.jour(41)
    with pytest.raises(services.JourSansEnvoi):
        services.valider_lot([relance], utilisateur)
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.A_CONFIRMER
    assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in relance.envois.all())
    horloge.jour(42)
    assert services.valider_lot([relance], utilisateur).envoyees == [relance.pk]


def test_jour_sans_envoi_parametrable(facture, horloge):
    parametres = ParametresRelances.charger()
    parametres.jours_sans_envoi = [2, 6]  # mercredi et dimanche
    parametres.save()
    horloge.jour(30)  # mercredi 1er avril
    assert services.relances_dues() == []
    horloge.jour(31)
    (due,) = services.relances_dues()
    assert due.date_due == date(2026, 4, 2)
    with pytest.raises(ValidationError):
        parametres.jours_sans_envoi = list(range(7))  # il faut au moins un jour d'envoi
        parametres.save()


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
    for n in range(50, 140):
        horloge.jour(n)
        assert traiter_jour(facture) == []
    assert list(Relance.objects.filter(facture=facture, statut=StatutRelance.ENVOYEE)
                .values_list("etape", flat=True)) == ["relance_1"]


def test_un_paiement_arrete_aussi_les_rappels(facture, horloge, traiter_jour, payer):
    for n in range(0, 136):
        horloge.jour(n)
        traiter_jour(facture)
    assert Relance.objects.filter(facture=facture, etape="rappel",
                                  statut=StatutRelance.ENVOYEE).count() == 2
    horloge.jour(140)
    payer(facture, D("35.35"))
    for n in range(140, 260):
        horloge.jour(n)
        assert traiter_jour(facture) == []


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


def test_revue_en_retard_ecart_minimal_de_dix_jours(facture, horloge, traiter_jour):
    # Personne n'ouvre l'application avant J+50 : la relance 1 part en retard.
    horloge.jour(50)
    assert traiter_jour(facture) == ["relance_1"]
    for n in range(51, 60):
        horloge.jour(n)
        assert services.relances_dues() == []
    horloge.jour(60)  # 50 + écart minimal de 10 jours (D40), et non J+45
    (due,) = services.relances_dues()
    assert due.code == "relance_2" and due.retard_jours == 0
    assert due.date_due == date(2026, 5, 1)


def test_une_seule_etape_a_la_fois(facture, horloge):
    horloge.jour(80)
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.retard_jours == 50


def test_calendrier_modifie_pris_en_compte_et_dimanche_reporte(facture, horloge):
    parametres = ParametresRelances.charger()
    calendrier = parametres.calendrier
    calendrier[0]["jour"] = 20  # J+20 = dimanche 22 mars
    parametres.calendrier = calendrier
    parametres.save()
    horloge.jour(19)
    assert services.relances_dues() == []
    horloge.jour(20)
    assert services.relances_dues() == []  # dimanche : rien
    horloge.jour(21)
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.date_due.isoformat() == "2026-03-23"


@pytest.mark.parametrize("calendrier", [
    [{"code": "relance_1", "jour": 30, "canaux": ["email"]},
     {"code": "relance_2", "jour": 30, "canaux": ["email"]}],               # jours non croissants
    [{"code": "relance_1", "jour": 30, "canaux": ["pigeon"]}],              # canal inconnu
    [{"code": "relance_9", "jour": 30, "canaux": ["email"]}],               # code inconnu
    [{"code": "rappel", "jour": 30, "canaux": ["email"]}],                  # le rappel n'est pas une étape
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


def test_calendrier_par_defaut_et_decisions(db):
    calendrier = ParametresRelances.charger().vers_calendrier()
    assert [(e.code.value, e.jour) for e in calendrier.etapes] == [
        ("relance_1", 30), ("relance_2", 45), ("relance_3", 60), ("mise_en_demeure", 75),
    ]
    assert calendrier.echeance_jours == 30
    assert calendrier.delai_mise_en_demeure_jours == 15
    assert calendrier.seuil_mise_en_demeure == D("20.00")    # D42, montant fixé le 14/11/2026
    assert calendrier.ecart_minimal_jours == 10              # D40
    assert calendrier.jours_sans_envoi == frozenset({6})     # D41 : dimanche
    assert calendrier.canaux_gratuits == frozenset({Canal.EMAIL, Canal.TACHE_APPEL})  # D42
    assert calendrier.rappel_periode_jours == 30             # D43, DÉCISION PROVISOIRE
    assert calendrier.rappel_canaux == (Canal.EMAIL,)


@pytest.mark.parametrize("champ, valeur", [
    ("jours_sans_envoi", [7]), ("jours_sans_envoi", "dimanche"),
    ("canaux_gratuits", ["pigeon"]), ("rappel_canaux", []), ("rappel_periode_jours", 0),
])
def test_reglages_invalides_refuses(db, champ, valeur):
    parametres = ParametresRelances.charger()
    setattr(parametres, champ, valeur)
    with pytest.raises(ValidationError):
        parametres.save()


def test_facture_non_envoyee_ni_relancee(ancre, creer_acte, creer_patient, utilisateur,
                                         faux_pdf, horloge):
    from apps.facturation import services as facturation

    acte = creer_acte(creer_patient())
    (brouillon,) = facturation.preparer_brouillons(patient=acte.patient)
    facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    horloge.jour(60)
    assert services.relances_dues() == []
    assert not Envoi.objects.filter(objet_type="relances.relance").exists()
