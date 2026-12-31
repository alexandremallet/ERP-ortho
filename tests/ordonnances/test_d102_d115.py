"""Décisions du 22/11/2026 appliquées aux ordonnances (données fictives seulement) :

- suite de D102 : dans un établissement qui paie lui-même (facture par patient ou
  mensuelle), la zone ALD de l'ordonnance est facultative et aucune question ALD ne part
  au médecin ; rien ne change pour l'Assurance Maladie (établissement ou domicile) ;
- D115 (question 33, réponse « b ») : visite à domicile de plusieurs patients sans aucune
  mention « à domicile » : la mention est demandée pour chacun ; le déplacement reste
  facturé une seule fois. En EHPAD hors dotation globale, un seul patient (D90) ;
- D126 (question 46, point 6) : à domicile, chaque ordonnance doit porter la mention,
  même si une autre de la visite l'a déjà ; l'acte sans la mention attend.
"""
from datetime import date

import pytest
from django.urls import reverse

from apps.actes.models import Acte
from apps.actes.services import actes_mention_a_demander
from apps.ordonnances import demandes, services
from apps.ordonnances.models import Ordonnance, PointDemande, Verdict
from apps.ordonnances.views import AIDE_ZONE_ALD_FACULTATIVE, rendre_case
from apps.referentiels.models import ALD, Lieu, ModeFacturation, TypeLieu
from regles.ordonnances import NonConformite
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import renseigner

DOTATION = [ModeFacturation.ETABLISSEMENT_PAR_PATIENT, ModeFacturation.ETABLISSEMENT_MENSUEL]
MENTION = NonConformite.MENTION_A_DOMICILE_ABSENTE


def _acte(acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


@pytest.fixture
def nomenclature_bilan(grille):
    from apps.actes.models import Nomenclature

    from .conftest import CODE_BILAN

    return Nomenclature.objects.get(code=CODE_BILAN)


def _mode(lieu, mode):
    Lieu.objects.filter(pk=lieu.pk).update(mode_facturation=mode)
    lieu.refresh_from_db()
    return lieu


# --- Suite de D102 : zone ALD facultative quand l'établissement paie lui-même ----------------


@pytest.mark.parametrize("mode", DOTATION)
def test_d102_controle_termine_sans_zone_ald(lieu, creer_patient, creer_acte, medecin,
                                              importer, mode):
    _mode(lieu, mode)
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    renseigner(ordonnance, zone_ald="")
    assert ordonnance.zone_ald_exigee is False
    assert ordonnance.cases_renseignees is True

    resultat = services.controler(ordonnance)
    ordonnance.refresh_from_db()
    assert resultat.conforme and resultat.question_ald is False
    assert ordonnance.verdict == Verdict.CONFORME and ordonnance.question_ald is False
    acte = _acte(acte)
    assert acte.circuit in ("A", "B") and acte.zone_ald_ordonnance == ""
    assert demandes.preparer_demandes() == []
    assert services.verdict_perime(ordonnance) is False


@pytest.mark.parametrize("mode", DOTATION)
def test_d102_zone_discordante_sans_question_ald(lieu, creer_patient, creer_acte, medecin,
                                                  ordonnance_controlee, mode):
    _mode(lieu, mode)
    patient = creer_patient(lieu, ald=ALD.NON)
    acte = creer_acte(patient, prescripteur=medecin)
    _, resultat = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                                       zone_ald="ald")
    assert resultat.question_ald is False and resultat.conforme
    assert demandes.preparer_demandes() == []


@pytest.mark.parametrize("mode", DOTATION)
def test_d102_ordonnance_sans_acte_patient_d_un_etablissement_qui_paie(
        lieu, creer_patient, medecin, importer, nomenclature_bilan, mode):
    """Ordonnance reçue avant la visite : le lieu de vie du patient décide."""
    _mode(lieu, mode)
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    ordonnance = importer(patient, prescripteur=medecin)
    ordonnance.nomenclature_prevue = nomenclature_bilan
    renseigner(ordonnance, zone_ald="")
    assert ordonnance.cases_renseignees
    resultat = services.controler(ordonnance)
    assert resultat.conforme and resultat.question_ald is False
    # Même avec une zone renseignée et discordante : aucune question ALD, aucun courrier.
    renseigner(ordonnance, zone_ald="hors_ald")
    assert services.controler(ordonnance).question_ald is False
    assert demandes.preparer_demandes() == []


@pytest.mark.parametrize("type_lieu", [TypeLieu.EHPAD, TypeLieu.DOMICILE])
def test_d102_assurance_maladie_inchangee(creer_lieu, creer_patient, creer_acte, medecin,
                                          importer, type_lieu):
    """Assurance Maladie, établissement ou domicile : zone ALD exigée, question ALD posée."""
    lieu = creer_lieu(type=type_lieu)
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    renseigner(ordonnance, zone_ald="")
    assert ordonnance.zone_ald_exigee is True
    assert ordonnance.cases_renseignees is False
    with pytest.raises(services.ControleIncomplet, match="zone ALD"):
        services.controler(ordonnance)

    renseigner(ordonnance, zone_ald="hors_ald")
    resultat = services.controler(ordonnance)
    assert resultat.question_ald is True
    assert _acte(acte).circuit == "E"
    demande = demandes.preparer_demandes()[0]
    assert [p.question_ald for p in demande.points.all()] == [True]


def test_d102_sans_acte_assurance_maladie_question_posee(lieu, creer_patient, medecin, importer,
                                                         nomenclature_bilan):
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    ordonnance = importer(patient, prescripteur=medecin)
    ordonnance.nomenclature_prevue = nomenclature_bilan
    renseigner(ordonnance, zone_ald="")
    assert not ordonnance.cases_renseignees
    renseigner(ordonnance, zone_ald="hors_ald")
    assert services.controler(ordonnance).question_ald is True
    demande = demandes.preparer_demandes()[0]
    assert [p.question_ald for p in demande.points.all()] == [True]


def test_d102_question_deja_notee_n_est_plus_posee_si_le_lieu_paie(
        lieu, creer_patient, medecin, importer, nomenclature_bilan):
    """Point préparé quand le lieu de vie relevait de l'Assurance Maladie, puis le lieu
    passe en facture par patient : la question ALD ne compte plus et n'est plus attendue."""
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    ordonnance = importer(patient, prescripteur=medecin)
    ordonnance.nomenclature_prevue = nomenclature_bilan
    renseigner(ordonnance, zone_ald="hors_ald", signature_presente=False)
    services.controler(ordonnance)
    demande = demandes.preparer_demandes()[0]
    point = demande.points.get()
    assert point.question_ald and demandes._question_ald_utile(point)
    assert "en rapport avec une ALD" in demandes.composer(demande).corps

    _mode(lieu, ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    point = PointDemande.objects.get(pk=point.pk)
    assert not demandes._question_ald_utile(point)
    corps = demandes.composer(demande).corps
    assert "signature" in corps.lower()  # les autres points du courrier restent
    assert "en rapport avec une ALD" not in corps


@pytest.mark.parametrize(("mode", "facultatif"), [
    (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, True),
    (ModeFacturation.ETABLISSEMENT_MENSUEL, True),
    (ModeFacturation.ASSURANCE_MALADIE, False),
])
def test_d102_case_zone_ald_a_l_ecran(lieu, creer_patient, creer_acte, importer, mode,
                                      facultatif):
    _mode(lieu, mode)
    patient = creer_patient(lieu)
    ordonnance = importer(patient, actes=[creer_acte(patient)])
    html = str(rendre_case(Ordonnance.objects.get(pk=ordonnance.pk), "zone_ald"))
    ouverture = html.split(">", 1)[0]
    assert ("case-vide" in ouverture) is not facultatif
    assert ("À renseigner" in html) is not facultatif
    assert (AIDE_ZONE_ALD_FACULTATIVE.split(" :")[0] in html) is facultatif
    # Les autres cases du contrôle restent signalées.
    assert "case-vide" in str(rendre_case(ordonnance, "signature_presente")).split(">", 1)[0]


# --- D115 : à domicile, la mention est demandée pour chacun ---------------------------------


@pytest.fixture
def domicile(creer_lieu):
    return creer_lieu(type=TypeLieu.DOMICILE)


def test_d115_couple_a_domicile_mention_demandee_pour_les_deux(
        domicile, creer_patient, creer_acte, medecin, ordonnance_controlee):
    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    _, r1 = ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    _, r2 = ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=False)
    a1, a2 = _acte(a1), _acte(a2)
    assert MENTION in r1.non_conformites and MENTION in r2.non_conformites
    assert services.mention_a_domicile_exigee(a1) and services.mention_a_domicile_exigee(a2)
    assert actes_mention_a_demander(a1.visite) == {a1.pk, a2.pk}
    # Un seul déplacement : porté par le premier saisi, pas par le second.
    assert a1.circuit == a2.circuit == "E"
    assert a1.porte_deplacement and not a2.porte_deplacement
    assert a1.visite.mention_a_domicile_a_demander

    # Un seul courrier au médecin, la mention demandée pour chacun.
    demande = demandes.preparer_demandes()[0]
    assert sorted(p.non_conformites for p in demande.points.all()) == [
        [MENTION.value], [MENTION.value]]


def test_d115_couple_a_domicile_ordonnances_absentes(domicile, creer_patient, creer_acte,
                                                     medecin):
    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    demande = demandes.preparer_demandes()[0]
    points = {p.acte_id: p.non_conformites for p in demande.points.all()}
    assert points == {a1.pk: [MENTION.value], a2.pk: [MENTION.value]}


def test_d115_ehpad_hors_dotation_un_seul_patient(lieu, creer_patient, creer_acte, medecin,
                                                  ordonnance_controlee):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    _, r1 = ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    _, r2 = ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=False)
    assert MENTION in r1.non_conformites and MENTION not in r2.non_conformites
    assert actes_mention_a_demander(_acte(a1).visite) == {a1.pk}
    assert _acte(a2).circuit == "D"


@pytest.mark.parametrize("type_lieu", [TypeLieu.DOMICILE, TypeLieu.EHPAD])
def test_d115_dotation_globale_jamais_demandee(creer_lieu, creer_patient, creer_acte, medecin,
                                               ordonnance_controlee, type_lieu):
    lieu = _mode(creer_lieu(type=type_lieu), ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    patients = [creer_patient(lieu) for _ in range(2)]
    actes = [creer_acte(p, prescripteur=medecin) for p in patients]
    for p, a in zip(patients, actes, strict=True):
        _, resultat = ordonnance_controlee(p, actes=[a], prescripteur=medecin,
                                           mention_a_domicile=False)
        assert MENTION not in resultat.non_conformites
    assert actes_mention_a_demander(_acte(actes[0]).visite) == frozenset()


def test_d126_retour_d_une_ordonnance_avec_la_mention(domicile, creer_patient, creer_acte,
                                                      medecin, ordonnance_controlee, importer):
    """D126 (question 46, point 6) : le premier patient revient avec la mention, il est
    facturable et porte le déplacement ; pour le second, la mention reste exigée : il
    attend son ordonnance corrigée. Quand elle revient, un seul déplacement."""
    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    o1, _ = ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    o2, _ = ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=False)
    corrigee = importer(p1, actes=[a1], prescripteur=medecin, remplace=o1,
                        date_ordonnance=date(2026, 3, 5))
    renseigner(corrigee, mention_a_domicile=True)
    services.controler(corrigee)
    a1, a2 = _acte(a1), _acte(a2)
    assert a1.circuit == "D" and a2.circuit == "E"
    assert a1.porte_deplacement and not a2.porte_deplacement
    assert not services.mention_a_domicile_exigee(a1)
    assert services.mention_a_domicile_exigee(a2)
    assert actes_mention_a_demander(a1.visite) == {a2.pk}
    assert a1.visite.mention_a_domicile_a_demander
    # Le courrier au médecin demande encore la mention pour le second patient seulement.
    points = [p for d in demandes.preparer_demandes() for p in d.points.all()]
    assert {p.acte_id: p.non_conformites for p in points if p.acte_id} == {
        a2.pk: [MENTION.value]}

    # La seconde ordonnance revient avec la mention : les deux sont facturables, un seul
    # déplacement, sur le premier.
    corrigee2 = importer(p2, actes=[a2], prescripteur=medecin, remplace=o2,
                         date_ordonnance=date(2026, 3, 6))
    renseigner(corrigee2, mention_a_domicile=True)
    services.controler(corrigee2)
    a1, a2 = _acte(a1), _acte(a2)
    assert a1.circuit == a2.circuit == "D"
    assert a1.porte_deplacement and not a2.porte_deplacement
    assert actes_mention_a_demander(a1.visite) == frozenset()
    assert not a1.visite.mention_a_domicile_a_demander


def test_d126_domicile_une_ordonnance_avec_la_mention_des_le_depart(
        domicile, creer_patient, creer_acte, medecin, ordonnance_controlee):
    """Couple à domicile, seule la seconde ordonnance porte la mention : elle porte le
    déplacement et part ; la première attend et la mention est demandée à son médecin."""
    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    _, r1 = ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    _, r2 = ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=True)
    a1, a2 = _acte(a1), _acte(a2)
    assert MENTION in _acte_resultat(a1) and MENTION not in r2.non_conformites
    assert a1.circuit == "E" and a2.circuit == "D"
    assert a2.porte_deplacement and not a1.porte_deplacement
    assert actes_mention_a_demander(a1.visite) == {a1.pk}


def _acte_resultat(acte):
    """Non-conformités du dernier contrôle de l'ordonnance courante de l'acte."""
    ordonnance = services.ordonnance_courante(acte)
    return [NonConformite(v) for v in ordonnance.controles[str(acte.pk)]["non_conformites"]]


def test_d126_ehpad_hors_dotation_inchange(lieu, creer_patient, creer_acte, medecin,
                                            ordonnance_controlee):
    """En établissement hors dotation globale, rien ne change : une ordonnance porte la
    mention, l'autre n'a pas à la porter (elle ne porte pas le déplacement)."""
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=True)
    a1, a2 = _acte(a1), _acte(a2)
    assert MENTION not in _acte_resultat(a1)
    assert a1.circuit == a2.circuit == "D"
    assert a2.porte_deplacement and not a1.porte_deplacement
    assert actes_mention_a_demander(a1.visite) == frozenset()


def test_d115_ecran_de_la_visite_explique_la_demande_pour_chacun(
        connecte, domicile, creer_patient, creer_acte, medecin, ordonnance_controlee):  # noqa: F811
    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=False)
    page = connecte.get(reverse("actes:visite", args=[_acte(a1).visite_id])).content.decode()
    assert "mention-chacun" in page
    assert f"demandée au médecin de {p1.reference} et de {p2.reference}" in page
    assert "qu'une fois" in page


def test_d126_ecran_de_la_visite_une_ordonnance_revenue(
        connecte, domicile, creer_patient, creer_acte, medecin, ordonnance_controlee):  # noqa: F811
    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=True)
    ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=False)
    page = connecte.get(reverse("actes:visite", args=[_acte(a1).visite_id])).content.decode()
    assert "mention-chacun" in page
    assert f"demandée au médecin de {p2.reference} :" in page
    assert f"avec l'acte de {p1.reference}." in page
    assert "chaque patient" in page


def test_d115_fiche_soins2000_mention_pour_chacun_deplacement_sur_un_seul(
        domicile, creer_patient, creer_acte, medecin, ordonnance_controlee):
    from apps.soins2000 import fiche

    p1, p2 = creer_patient(domicile), creer_patient(domicile)
    a1, a2 = creer_acte(p1, prescripteur=medecin), creer_acte(p2, prescripteur=medecin)
    ordonnance_controlee(p1, actes=[a1], prescripteur=medecin, mention_a_domicile=False)
    ordonnance_controlee(p2, actes=[a2], prescripteur=medecin, mention_a_domicile=False)
    a1, a2 = _acte(a1), _acte(a2)
    assert fiche.MANQUE_MENTION_A_DOMICILE in fiche.ce_qui_manque(a1)
    assert fiche.MANQUE_MENTION_A_DOMICILE in fiche.ce_qui_manque(a2)
    assert fiche.MENTION_DEPLACEMENT_EN_ATTENTE in fiche.note_attente(a1)
    assert fiche.MENTION_DEPLACEMENT_EN_ATTENTE not in fiche.note_attente(a2)
