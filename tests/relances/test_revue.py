"""Revue hebdomadaire (brief §6.6) : cinq étapes dans l'ordre ; aucune relance proposable
avant l'import du relevé de la semaine (§7 Règles de relance, règle 1)."""
import pytest

from apps.paiements import rapprochement
from apps.paiements.models import LigneReleve
from apps.relances import revue, services
from apps.socle.models import Tache

from .conftest import releve_neutre

pytestmark = pytest.mark.django_db


def test_cinq_etapes_dans_l_ordre(facture, horloge):
    horloge.jour(30)
    etat = revue.etat_revue()
    assert [e.code for e in etat.etapes] == ["releve", "rapprochements", "cheques", "relances",
                                             "appels"]
    assert [e.numero for e in etat.etapes] == [1, 2, 3, 4, 5]
    assert etat.cle == "revue:2026-S14" and etat.debut_semaine.isoformat() == "2026-03-30"


def test_pas_de_relance_proposable_avant_l_import_du_releve(facture, horloge, utilisateur):
    horloge.jour(30)
    etat = revue.etat_revue()
    assert not etat.releve_importe and not etat.etape(1).faite
    assert etat.relances_proposables == ()
    assert etat.etape(4).compteurs["relances_dues"] == 1 and not etat.etape(4).faite
    # Choix explicite : forcer.
    force = revue.etat_revue(forcer=True)
    assert force.force and [d.facture for d in force.relances_proposables] == [facture]

    releve_neutre(utilisateur, horloge, "R1")
    etat = revue.etat_revue()
    assert etat.releve_importe and etat.etape(1).faite and not etat.force
    (due,) = etat.relances_proposables
    assert due.facture == facture and due.code == "relance_1"


def test_un_releve_d_une_semaine_passee_ne_compte_pas(facture, horloge, utilisateur):
    horloge.jour(22)  # mardi de la semaine précédente
    releve_neutre(utilisateur, horloge, "ANCIEN")
    horloge.jour(30)
    assert not revue.etat_revue().releve_importe


def test_le_virement_de_la_semaine_annule_la_relance(facture, horloge, payer):
    horloge.jour(31)
    payer(facture, facture.total)
    etat = revue.etat_revue()
    assert etat.releve_importe and etat.relances_proposables == ()
    assert etat.etape(4).faite


def test_compteurs_des_etapes_2_3_et_5(facture, horloge, utilisateur):
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "R2")
    etat = revue.etat_revue()
    assert etat.etape(2).compteurs == {"lignes_a_rapprocher": 1, "avec_proposition": 0,
                                      "sans_proposition": 1, "a_expliquer": 0}
    assert not etat.etape(2).faite
    assert etat.etape(3).faite and etat.etape(3).compteurs["cheques_hors_remise"] == 0
    assert etat.etape(5).faite
    rapprochement.classer_a_expliquer(LigneReleve.objects.get(identifiant_banque="R2"),
                                      "à voir avec la banque", utilisateur)
    etat = revue.etat_revue()
    assert etat.etape(2).faite and etat.etape(2).compteurs["a_expliquer"] == 1


def test_tache_hebdomadaire_idempotente_et_close_quand_tout_est_traite(facture, horloge,
                                                                      utilisateur):
    horloge.jour(30)
    tache = revue.ouvrir_tache_revue()
    assert tache.type == Tache.Type.REVUE_HEBDOMADAIRE and tache.ouverte
    assert tache.cle == "revue:2026-S14" and tache.echeance.isoformat() == "2026-04-05"
    assert revue.ouvrir_tache_revue() == tache
    assert Tache.objects.filter(cle="revue:2026-S14").count() == 1

    releve_neutre(utilisateur, horloge, "R3")
    rapprochement.classer_a_expliquer(LigneReleve.objects.get(identifiant_banque="R3"), "",
                                      utilisateur)
    assert revue.ouvrir_tache_revue().ouverte  # étape 4 : une relance reste due
    (due,) = revue.etat_revue().relances_proposables
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    assert not revue.etat_revue().etape(4).faite  # préparée n'est pas validée
    services.valider_lot([relance], utilisateur)
    assert revue.etat_revue().terminee
    tache = revue.ouvrir_tache_revue()
    assert tache.statut == Tache.Statut.FAITE
    assert revue.ouvrir_tache_revue() == tache
    assert Tache.objects.filter(cle="revue:2026-S14").count() == 1

    horloge.jour(37)
    suivante = revue.ouvrir_tache_revue()
    assert suivante.cle == "revue:2026-S15" and suivante.ouverte
