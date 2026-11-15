"""Relances (brief §6.7, §7 « Calendrier de relance », « Règles de relance »,
« Référence de paiement », §12 lot 4). Données fictives, dates fixes, horloge simulée."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from regles.relances import (
    CalendrierInvalide,
    Canal,
    CodeEtape,
    CodeRappel,
    Decision,
    EtapeCalendrier,
    FaitsFacture,
    HistoriqueIncoherent,
    alerte_prescription,
    code_etape,
    date_echeance,
    date_limite_mise_en_demeure,
    est_jour_d_envoi,
    prochain_jour_d_envoi,
    prochaine_action,
    reference_paiement,
)

DIMANCHE = 6
GRATUITS = {Canal.EMAIL, Canal.TACHE_APPEL}

ENVOI = date(2026, 3, 2)
MONTANT = Decimal("88.37")
ORDRE = (
    CodeEtape.RELANCE_1,
    CodeEtape.RELANCE_2,
    CodeEtape.RELANCE_3,
    CodeEtape.MISE_EN_DEMEURE,
    CodeEtape.FIN_AMIABLE,
)


def j(n: int) -> date:
    """Date J+n après l'envoi de la facture."""
    return ENVOI + timedelta(days=n)


def faits(**changements) -> FaitsFacture:
    base = FaitsFacture(
        date_envoi=ENVOI,
        montant=MONTANT,
        solde=MONTANT,
        etapes_faites=(),
        contestee=False,
        patient_decede=False,
        basculee_assurance_maladie=False,
    )
    return replace(base, **changements)


def faites(*jours: int) -> tuple[tuple[CodeEtape, date], ...]:
    """Les premières étapes du calendrier, faites aux jours donnés."""
    return tuple((ORDRE[i], j(n)) for i, n in enumerate(jours))


def simuler(calendrier, *, jours_de_revue, solde_le=lambda n: MONTANT, **autres):
    """Horloge simulée : chaque jour de revue, l'étape due est marquée faite le jour même.

    Rend la liste (code, jour, montant relancé) des étapes envoyées et la dernière décision.
    """
    envoyees = []
    historique = ()
    decision = None
    for n in jours_de_revue:
        resultat = prochaine_action(
            faits(etapes_faites=historique, solde=solde_le(n), **autres), calendrier, j(n)
        )
        decision = resultat.decision
        if decision is Decision.ETAPE_DUE:
            envoyees.append((resultat.etape.code, n, resultat.montant_a_relancer))
            historique += ((resultat.etape.code, j(n)),)
    return envoyees, decision


# --- Critère du lot 4 : le calendrier suivi jour par jour ------------------------------
# Les tests qui reçoivent ``calendrier_relance_brief`` vérifient le comportement d'avant
# les décisions Q9 (nouveaux paramètres à leur valeur par défaut, écart de 7 jours) :
# c'est celui des applications tant qu'elles ne passent pas les nouveaux paramètres.


def test_horloge_simulee_les_relances_suivent_le_calendrier(calendrier_relance_brief):
    calendrier_relance = calendrier_relance_brief  # rappel_periode_jours=None
    envoyees, derniere = simuler(calendrier_relance, jours_de_revue=range(0, 96))
    assert [(code, n) for code, n, _ in envoyees] == [
        (CodeEtape.RELANCE_1, 30),
        (CodeEtape.RELANCE_2, 45),
        (CodeEtape.RELANCE_3, 60),
        (CodeEtape.MISE_EN_DEMEURE, 75),
        (CodeEtape.FIN_AMIABLE, 90),
    ]
    assert all(montant == MONTANT for _, _, montant in envoyees)
    assert derniere is Decision.RIEN  # procédure amiable terminée


def test_paiement_total_a_j50_arrete_toutes_les_etapes(calendrier_relance):
    envoyees, derniere = simuler(
        calendrier_relance,
        jours_de_revue=range(0, 96),
        solde_le=lambda n: MONTANT if n < 50 else Decimal("0.00"),
    )
    assert [(code, n) for code, n, _ in envoyees] == [
        (CodeEtape.RELANCE_1, 30),
        (CodeEtape.RELANCE_2, 45),
    ]
    assert derniere is Decision.ARRETEE_PAYEE


def test_paiement_partiel_ne_relance_que_le_solde(calendrier_relance_brief):
    envoyees, _ = simuler(
        calendrier_relance_brief,
        jours_de_revue=range(0, 96),
        solde_le=lambda n: MONTANT if n < 50 else Decimal("35.35"),
    )
    assert [(code, n, m) for code, n, m in envoyees] == [
        (CodeEtape.RELANCE_1, 30, MONTANT),
        (CodeEtape.RELANCE_2, 45, MONTANT),
        (CodeEtape.RELANCE_3, 60, Decimal("35.35")),
        (CodeEtape.MISE_EN_DEMEURE, 75, Decimal("35.35")),
        (CodeEtape.FIN_AMIABLE, 90, Decimal("35.35")),
    ]


def test_trop_percu_arrete_les_relances(calendrier_relance):
    resultat = prochaine_action(faits(solde=Decimal("-5.00")), calendrier_relance, j(40))
    assert resultat.decision is Decision.ARRETEE_PAYEE
    assert resultat.montant_a_relancer == 0


# --- Revue en retard : rattrapage sans saut ni doublon --------------------------------


@pytest.mark.parametrize(
    ("jour", "decision"),
    [
        (45, Decision.RIEN),
        (50, Decision.RIEN),
        (51, Decision.ETAPE_DUE),  # J+44 + 7 jours d'écart minimal
        (60, Decision.ETAPE_DUE),
    ],
)
def test_relance_1_en_retard_decale_la_relance_2(calendrier_relance_brief, jour, decision):
    resultat = prochaine_action(
        faits(etapes_faites=faites(44)), calendrier_relance_brief, j(jour)
    )
    assert resultat.decision is decision
    assert resultat.etape.code is CodeEtape.RELANCE_2
    assert resultat.date_due == j(51)


@pytest.mark.parametrize(
    ("jour", "decision"),
    [
        (51, Decision.RIEN),
        (53, Decision.RIEN),
        (54, Decision.ETAPE_DUE),  # J+44 + 10 jours calendaires (décision Q9), un samedi
        (60, Decision.ETAPE_DUE),
    ],
)
def test_relance_1_en_retard_ecart_de_10_jours(calendrier_relance, jour, decision):
    resultat = prochaine_action(faits(etapes_faites=faites(44)), calendrier_relance, j(jour))
    assert resultat.decision is decision
    assert resultat.etape.code is CodeEtape.RELANCE_2
    assert resultat.date_due == j(54)


def test_premiere_revue_tres_tardive_une_etape_a_la_fois(calendrier_relance_brief):
    # Aucune revue avant J+100, puis une revue par jour : jamais de saut, jamais deux
    # étapes le même jour.
    envoyees, _ = simuler(calendrier_relance_brief, jours_de_revue=range(100, 160))
    assert [(code, n) for code, n, _ in envoyees] == [
        (CodeEtape.RELANCE_1, 100),
        (CodeEtape.RELANCE_2, 107),
        (CodeEtape.RELANCE_3, 114),
        (CodeEtape.MISE_EN_DEMEURE, 121),
        (CodeEtape.FIN_AMIABLE, 136),  # pas avant la fin du délai de 15 jours
    ]


@pytest.mark.parametrize("premier_jour", range(0, 7))
def test_revue_hebdomadaire_ordre_respecte_et_jours_distincts(
    calendrier_relance_brief, premier_jour
):
    calendrier_relance = calendrier_relance_brief
    envoyees, _ = simuler(calendrier_relance, jours_de_revue=range(premier_jour, 200, 7))
    codes = [code for code, _, _ in envoyees]
    jours = [n for _, n, _ in envoyees]
    assert tuple(codes) == ORDRE
    assert len(set(jours)) == len(jours)
    assert all(b - a >= calendrier_relance.ecart_minimal_jours for a, b in zip(jours, jours[1:]))
    for (code, n, _), etape in zip(envoyees, calendrier_relance.etapes):
        assert n >= etape.jour  # jamais avant la date du calendrier


def test_jamais_deux_etapes_le_meme_jour(calendrier_relance_brief):
    # R1 envoyée en retard à J+90 : le même jour, rien d'autre n'est dû.
    resultat = prochaine_action(
        faits(etapes_faites=faites(90)), calendrier_relance_brief, j(90)
    )
    assert resultat.decision is Decision.RIEN
    assert resultat.etape.code is CodeEtape.RELANCE_2
    assert resultat.date_due == j(97)


def test_fin_amiable_attend_la_fin_du_delai_de_mise_en_demeure(calendrier_relance):
    historique = faites(30, 45, 60, 80)  # mise en demeure partie à J+80
    assert prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(94)).decision is (
        Decision.RIEN
    )
    resultat = prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(95))
    assert resultat.decision is Decision.ETAPE_DUE
    assert resultat.etape.code is CodeEtape.FIN_AMIABLE
    assert resultat.etape.canaux == (Canal.TACHE_DECISION,)


def test_avant_l_echeance_rien_mais_date_connue(calendrier_relance):
    resultat = prochaine_action(faits(), calendrier_relance, j(10))
    assert resultat.decision is Decision.RIEN
    assert resultat.etape.code is CodeEtape.RELANCE_1
    assert resultat.date_due == j(30)
    assert resultat.montant_a_relancer == MONTANT


def test_etapes_de_l_echelle(calendrier_relance):
    resultat = prochaine_action(faits(etapes_faites=faites(30)), calendrier_relance, j(45))
    assert resultat.etape.canaux == (Canal.EMAIL, Canal.SMS)
    assert resultat.etape.ton == "ferme"
    resultat = prochaine_action(faits(etapes_faites=faites(30, 45, 60)), calendrier_relance, j(75))
    assert resultat.etape.code is CodeEtape.MISE_EN_DEMEURE
    assert Canal.RECOMMANDE_AR in resultat.etape.canaux


# --- Historique incohérent -------------------------------------------------------------


@pytest.mark.parametrize(
    "historique",
    [
        ((CodeEtape.RELANCE_2, j(45)),),  # saut de la relance 1
        ((CodeEtape.RELANCE_1, j(30)), (CodeEtape.RELANCE_3, j(60))),  # saut
        ((CodeEtape.RELANCE_2, j(30)), (CodeEtape.RELANCE_1, j(45))),  # désordre
        ((CodeEtape.RELANCE_1, j(30)), (CodeEtape.RELANCE_1, j(45))),  # doublon
        ((CodeEtape.RELANCE_1, j(-1)),),  # avant l'envoi
        ((CodeEtape.RELANCE_1, j(45)), (CodeEtape.RELANCE_2, j(40))),  # dates à rebours
    ],
)
def test_historique_incoherent_refuse(calendrier_relance, historique):
    with pytest.raises(HistoriqueIncoherent):
        prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(100))


def test_etapes_faites_sans_envoi_refusees(calendrier_relance):
    with pytest.raises(HistoriqueIncoherent):
        prochaine_action(
            faits(date_envoi=None, etapes_faites=faites(30)), calendrier_relance, j(100)
        )


# --- Arrêts, suspensions et priorités ---------------------------------------------------


@pytest.mark.parametrize(
    ("changements", "attendu"),
    [
        ({"date_envoi": None}, Decision.NON_ENVOYEE),
        ({"solde": Decimal("0.00")}, Decision.ARRETEE_PAYEE),
        ({"basculee_assurance_maladie": True}, Decision.ARRETEE_BASCULE),
        ({"abandonnee": True}, Decision.ARRETEE_ABANDON),
        ({"contestee": True}, Decision.SUSPENDUE_CONTESTATION),
        ({"patient_decede": True}, Decision.SUSPENDUE_DECES),
        # Priorités, dans l'ordre : non envoyée, payée, bascule, abandon, contestation, décès.
        ({"date_envoi": None, "solde": Decimal("0.00")}, Decision.NON_ENVOYEE),
        ({"solde": Decimal("0.00"), "basculee_assurance_maladie": True}, Decision.ARRETEE_PAYEE),
        ({"basculee_assurance_maladie": True, "abandonnee": True}, Decision.ARRETEE_BASCULE),
        ({"abandonnee": True, "contestee": True}, Decision.ARRETEE_ABANDON),
        ({"contestee": True, "patient_decede": True}, Decision.SUSPENDUE_CONTESTATION),
        (
            {
                "solde": Decimal("0.00"),
                "basculee_assurance_maladie": True,
                "abandonnee": True,
                "contestee": True,
                "patient_decede": True,
            },
            Decision.ARRETEE_PAYEE,
        ),
    ],
)
def test_arrets_et_suspensions(calendrier_relance, changements, attendu):
    resultat = prochaine_action(faits(**changements), calendrier_relance, j(50))
    assert resultat.decision is attendu
    assert resultat.etape is None
    assert resultat.date_due is None


@pytest.mark.parametrize("motif", ["contestee", "patient_decede", "basculee_assurance_maladie"])
def test_suspension_en_cours_de_procedure(calendrier_relance, motif):
    # Suspendue après la relance 1 : plus rien n'est proposé ensuite.
    historique = faites(30)
    for n in range(31, 120):
        resultat = prochaine_action(
            faits(etapes_faites=historique, **{motif: True}), calendrier_relance, j(n)
        )
        assert resultat.decision is not Decision.ETAPE_DUE


# --- Seuil de mise en demeure (règle 5), ancien comportement ---------------------------
# Sans canaux gratuits (valeur par défaut), l'abandon est encore proposé : les
# applications en dépendent tant qu'elles n'ont pas été rebranchées (décision Q9).


@pytest.mark.parametrize(
    ("solde", "attendu"),
    [
        (Decimal("5.00"), Decision.PROPOSER_ABANDON),
        (Decimal("8.31"), Decision.PROPOSER_ABANDON),
        (Decimal("8.32"), Decision.ETAPE_DUE),  # « sous ce montant » : strictement
        (Decimal("35.35"), Decision.ETAPE_DUE),
    ],
)
def test_sous_le_seuil_abandon_propose_au_lieu_de_la_mise_en_demeure(
    calendrier_relance_brief, solde, attendu
):
    resultat = prochaine_action(
        faits(solde=solde, etapes_faites=faites(30, 45, 60)), calendrier_relance_brief, j(75)
    )
    assert resultat.decision is attendu
    assert resultat.etape.code is CodeEtape.MISE_EN_DEMEURE
    assert resultat.montant_a_relancer == solde


def test_sous_le_seuil_les_relances_1_a_3_partent_puis_abandon(calendrier_relance_brief):
    calendrier_relance = calendrier_relance_brief
    envoyees, derniere = simuler(
        calendrier_relance, jours_de_revue=range(0, 96), solde_le=lambda n: Decimal("5.00")
    )
    assert [code for code, _, _ in envoyees] == list(ORDRE[:3])
    assert derniere is Decision.PROPOSER_ABANDON
    # Une fois l'abandon décidé, la procédure s'arrête.
    resultat = prochaine_action(
        faits(solde=Decimal("5.00"), etapes_faites=faites(30, 45, 60), abandonnee=True),
        calendrier_relance,
        j(80),
    )
    assert resultat.decision is Decision.ARRETEE_ABANDON


def test_avant_la_date_de_mise_en_demeure_rien_meme_sous_le_seuil(calendrier_relance_brief):
    resultat = prochaine_action(
        faits(solde=Decimal("5.00"), etapes_faites=faites(30, 45, 60)),
        calendrier_relance_brief,
        j(70),
    )
    assert resultat.decision is Decision.RIEN
    assert resultat.date_due == j(75)


# --- Calendrier et faits invalides ------------------------------------------------------


def test_calendrier_gele(calendrier_relance):
    with pytest.raises(FrozenInstanceError):
        calendrier_relance.echeance_jours = 15


@pytest.mark.parametrize(
    "etapes",
    [
        (  # jours non croissants
            EtapeCalendrier(CodeEtape.RELANCE_1, 45, (Canal.EMAIL,)),
            EtapeCalendrier(CodeEtape.RELANCE_2, 30, (Canal.EMAIL,)),
        ),
        (  # jours égaux
            EtapeCalendrier(CodeEtape.RELANCE_1, 30, (Canal.EMAIL,)),
            EtapeCalendrier(CodeEtape.RELANCE_2, 30, (Canal.EMAIL,)),
        ),
        (  # code en double
            EtapeCalendrier(CodeEtape.RELANCE_1, 30, (Canal.EMAIL,)),
            EtapeCalendrier(CodeEtape.RELANCE_1, 45, (Canal.EMAIL,)),
        ),
        (),  # vide
    ],
)
def test_calendrier_invalide_refuse(calendrier_relance, etapes):
    with pytest.raises(CalendrierInvalide):
        replace(calendrier_relance, etapes=etapes)


@pytest.mark.parametrize(
    ("champ", "valeur", "erreur"),
    [
        ("seuil_mise_en_demeure", 8.32, TypeError),
        ("seuil_mise_en_demeure", Decimal("-1"), ValueError),
        ("ecart_minimal_jours", 0, ValueError),  # deux étapes le même jour : interdit
        ("echeance_jours", Decimal("30"), TypeError),
        ("delai_mise_en_demeure_jours", -15, ValueError),
    ],
)
def test_calendrier_refuse_les_valeurs_invalides(calendrier_relance, champ, valeur, erreur):
    with pytest.raises(erreur):
        replace(calendrier_relance, **{champ: valeur})


@pytest.mark.parametrize(
    ("args", "erreur"),
    [
        ((CodeEtape.RELANCE_1, 30, ()), TypeError),  # aucun canal
        ((CodeEtape.RELANCE_1, 30, [Canal.EMAIL]), TypeError),  # liste et non tuple
        ((CodeEtape.RELANCE_1, 30, ("email",)), TypeError),
        (("relance_1", 30, (Canal.EMAIL,)), TypeError),
        ((CodeEtape.RELANCE_1, -1, (Canal.EMAIL,)), ValueError),
        ((CodeEtape.RELANCE_1, True, (Canal.EMAIL,)), TypeError),
    ],
)
def test_etape_invalide_refusee(args, erreur):
    with pytest.raises(erreur):
        EtapeCalendrier(*args)


@pytest.mark.parametrize(
    ("changements", "erreur"),
    [
        ({"montant": 88.37}, TypeError),
        ({"solde": 88.37}, TypeError),
        ({"solde": Decimal("100.00")}, ValueError),  # solde > montant
        ({"montant": Decimal("-1"), "solde": Decimal("-1")}, ValueError),
        ({"contestee": 1}, TypeError),
        ({"etapes_faites": [(CodeEtape.RELANCE_1, ENVOI)]}, TypeError),
        ({"etapes_faites": (("relance_1", ENVOI),)}, TypeError),
    ],
)
def test_faits_invalides_refuses(changements, erreur):
    with pytest.raises(erreur):
        faits(**changements)


# --- Dates d'échéance et de mise en demeure ---------------------------------------------


def test_date_echeance(calendrier_relance):
    assert date_echeance(ENVOI, calendrier_relance) == j(30)


def test_date_limite_mise_en_demeure(calendrier_relance):
    assert date_limite_mise_en_demeure(j(75), calendrier_relance) == j(90)


def test_date_limite_mise_en_demeure_court_depuis_la_validation_de_l_envoi(calendrier_relance):
    """Décision Q9 : le délai court depuis le jour où l'utilisatrice appuie sur le bouton
    d'envoi. Lettre préparée à J+75, envoi validé à J+78 : fin du délai à J+93."""
    preparee_le, validee_le = j(75), j(78)
    assert date_limite_mise_en_demeure(validee_le, calendrier_relance) == j(93)
    assert date_limite_mise_en_demeure(validee_le, calendrier_relance) != (
        date_limite_mise_en_demeure(preparee_le, calendrier_relance)
    )
    # La règle de relance compte de même depuis la date inscrite dans l'historique.
    historique = faites(30, 45, 60, 78)
    resultat = prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(92))
    assert resultat.decision is Decision.RIEN
    assert resultat.etape.code is CodeEtape.FIN_AMIABLE
    assert resultat.date_due == j(93)


# --- Décisions Q9 : écart de 10 jours, pas d'envoi le dimanche, voies gratuites, rappels
# sans fin, notaire --------------------------------------------------------------------


def parcourir(calendrier, *, jours_de_revue, solde_le=lambda n: MONTANT, faits_le=lambda n: {}):
    """Horloge simulée qui garde chaque résultat : rend la liste (jour, résultat) des
    étapes envoyées, la liste de toutes les décisions et la dernière décision."""
    envoyees, decisions = [], []
    historique, historique_notaire = (), ()
    for n in jours_de_revue:
        autres = dict(faits_le(n))
        historique_famille = autres.pop("etapes_faites", historique)
        resultat = prochaine_action(
            faits(etapes_faites=historique_famille, etapes_succession=historique_notaire,
                  solde=solde_le(n), **autres),
            calendrier, j(n)
        )
        decisions.append(resultat.decision)
        if resultat.decision is Decision.ETAPE_DUE:
            envoyees.append((n, resultat))
            # Décision D91 : les étapes envoyées au notaire forment leur propre historique.
            if resultat.vers_succession:
                historique_notaire += ((resultat.etape.code, j(n)),)
            else:
                historique += ((resultat.etape.code, j(n)),)
    return envoyees, decisions


def test_envoi_de_reference_un_lundi():
    assert ENVOI.weekday() == 0  # les jours J+n se lisent ainsi : J+6, J+90… = dimanche


def test_horloge_simulee_parametres_utilisatrice_sans_rappel(calendrier_relance):
    calendrier = replace(calendrier_relance, rappel_periode_jours=None)
    envoyees, derniere = simuler(calendrier, jours_de_revue=range(0, 96))
    assert [(code, n) for code, n, _ in envoyees] == [
        (CodeEtape.RELANCE_1, 30),
        (CodeEtape.RELANCE_2, 45),
        (CodeEtape.RELANCE_3, 60),
        (CodeEtape.MISE_EN_DEMEURE, 75),
        (CodeEtape.FIN_AMIABLE, 91),  # J+90 est un dimanche : reportée au lundi
    ]
    assert derniere is Decision.RIEN


def test_parcours_long_au_dessus_du_seuil(calendrier_relance):
    envoyees, decisions = parcourir(calendrier_relance, jours_de_revue=range(0, 401))
    codes = [r.etape.code for _, r in envoyees]
    jours = [n for n, _ in envoyees]
    assert codes[:5] == list(ORDRE)
    assert set(codes[5:]) == {CodeEtape.RAPPEL}
    assert len(codes[5:]) >= 9  # rappels sans fin : J+91 → J+400, un par période environ
    assert all(j(n).weekday() != DIMANCHE for n in jours)
    assert all(b - a >= 10 for a, b in zip(jours, jours[1:]))
    mise_en_demeure = jours[codes.index(CodeEtape.MISE_EN_DEMEURE)]
    assert mise_en_demeure == 75
    # Rappels : une période après l'étape précédente, un jour de plus si dimanche.
    for a, b in zip(jours[4:], jours[5:]):
        assert b - a in (30, 31)
    assert Decision.PROPOSER_ABANDON not in decisions
    assert all(r.canaux == r.etape.canaux for _, r in envoyees)  # rien n'est restreint
    rappel = envoyees[5][1]
    assert rappel.etape.canaux == (Canal.EMAIL,)
    assert rappel.montant_a_relancer == MONTANT


def test_parcours_long_arret_au_paiement(calendrier_relance):
    envoyees, decisions = parcourir(
        calendrier_relance,
        jours_de_revue=range(0, 401),
        solde_le=lambda n: MONTANT if n < 250 else Decimal("0.00"),
    )
    assert max(n for n, _ in envoyees) < 250
    assert envoyees[-1][1].etape.code is CodeEtape.RAPPEL
    assert set(decisions[250:]) == {Decision.ARRETEE_PAYEE}


def test_parcours_long_arret_a_l_abandon_decide(calendrier_relance):
    envoyees, decisions = parcourir(
        calendrier_relance,
        jours_de_revue=range(0, 401),
        faits_le=lambda n: {"abandonnee": n >= 200},
    )
    assert max(n for n, _ in envoyees) < 200
    assert set(decisions[200:]) == {Decision.ARRETEE_ABANDON}


def test_fin_amiable_n_arrete_plus_rien(calendrier_relance):
    historique = faites(30, 45, 60, 75, 91)
    resultat = prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(121))
    assert resultat.decision is Decision.ETAPE_DUE
    assert resultat.etape.code is CodeEtape.RAPPEL
    assert resultat.date_due == j(121)
    assert resultat.canaux == (Canal.EMAIL,)
    # La veille : rien, mais la date est connue.
    resultat = prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(120))
    assert (resultat.decision, resultat.date_due) == (Decision.RIEN, j(121))


@pytest.mark.parametrize("solde", [Decimal("5.00"), Decimal("8.31")])
def test_parcours_long_sous_le_seuil_voies_gratuites_sans_fin(calendrier_relance, solde):
    envoyees, decisions = parcourir(
        calendrier_relance, jours_de_revue=range(0, 401), solde_le=lambda n: solde
    )
    codes = [r.etape.code for _, r in envoyees]
    jours = [n for n, _ in envoyees]
    assert codes[:3] == [CodeEtape.RELANCE_1, CodeEtape.RELANCE_2, CodeEtape.RELANCE_3]
    assert set(codes[3:]) == {CodeEtape.RAPPEL}
    assert len(codes[3:]) >= 10  # sans fin
    assert CodeEtape.MISE_EN_DEMEURE not in codes and CodeEtape.FIN_AMIABLE not in codes
    assert Decision.PROPOSER_ABANDON not in decisions
    for _, resultat in envoyees:
        assert resultat.canaux
        assert set(resultat.canaux) <= GRATUITS
        assert Canal.RECOMMANDE_AR not in resultat.canaux
        assert Canal.COURRIER_SIMPLE not in resultat.canaux
        assert Canal.SMS not in resultat.canaux
        assert resultat.montant_a_relancer == solde
    assert envoyees[0][1].canaux == (Canal.EMAIL,)  # relance 1 : le SMS est payant
    assert envoyees[2][1].canaux == (Canal.TACHE_APPEL,)  # relance 3 : sans courrier
    assert all(j(n).weekday() != DIMANCHE for n in jours)
    assert all(b - a >= 10 for a, b in zip(jours, jours[1:]))


@pytest.mark.parametrize(
    ("solde", "code", "canaux", "date_due"),
    [
        # Sous le seuil : ni mise en demeure ni fin amiable (aucun canal gratuit) ; le
        # rappel est dû une période après la relance 3 (J+60 + 30).
        (Decimal("8.31"), CodeEtape.RAPPEL, (Canal.EMAIL,), j(90 + 1)),  # J+90 : dimanche
        (Decimal("8.32"), CodeEtape.MISE_EN_DEMEURE, (Canal.RECOMMANDE_AR, Canal.EMAIL), j(75)),
    ],
)
def test_seuil_avec_canaux_gratuits(calendrier_relance, solde, code, canaux, date_due):
    resultat = prochaine_action(
        faits(solde=solde, etapes_faites=faites(30, 45, 60)), calendrier_relance, j(75)
    )
    assert resultat.etape.code is code
    assert resultat.canaux == canaux
    assert resultat.date_due == date_due
    assert resultat.decision is (Decision.ETAPE_DUE if date_due == j(75) else Decision.RIEN)


def test_paiement_partiel_passe_sous_le_seuil_apres_la_relance_3(calendrier_relance):
    envoyees, decisions = parcourir(
        calendrier_relance,
        jours_de_revue=range(0, 200),
        solde_le=lambda n: MONTANT if n < 65 else Decimal("5.00"),
    )
    codes = [r.etape.code for _, r in envoyees]
    assert codes[:3] == [CodeEtape.RELANCE_1, CodeEtape.RELANCE_2, CodeEtape.RELANCE_3]
    assert set(codes[3:]) == {CodeEtape.RAPPEL}
    assert Decision.PROPOSER_ABANDON not in decisions


def test_sous_le_seuil_rappel_sans_canal_gratuit_rien(calendrier_relance):
    calendrier = replace(calendrier_relance, rappel_canaux=(Canal.SMS,))
    resultat = prochaine_action(
        faits(solde=Decimal("5.00"), etapes_faites=faites(30, 45, 60)), calendrier, j(200)
    )
    assert resultat.decision is Decision.RIEN
    assert resultat.etape is None and resultat.date_due is None and resultat.canaux == ()


def test_canaux_non_restreints_au_dessus_du_seuil(calendrier_relance):
    resultat = prochaine_action(faits(), calendrier_relance, j(30))
    assert resultat.decision is Decision.ETAPE_DUE
    assert resultat.canaux == (Canal.EMAIL, Canal.SMS) == resultat.etape.canaux


def test_ancien_comportement_canaux_toujours_renseignes(calendrier_relance_brief):
    resultat = prochaine_action(faits(), calendrier_relance_brief, j(30))
    assert resultat.canaux == resultat.etape.canaux
    assert resultat.vers_succession is False
    termine = prochaine_action(
        faits(etapes_faites=faites(30, 45, 60, 75, 90)), calendrier_relance_brief, j(300)
    )
    assert (termine.decision, termine.etape, termine.canaux) == (Decision.RIEN, None, ())


# Jours sans envoi


@pytest.mark.parametrize(
    ("jour", "attendu"),
    [(j(0), True), (j(5), True), (j(6), False), (j(7), True), (j(90), False)],
)
def test_est_jour_d_envoi(calendrier_relance, jour, attendu):
    assert est_jour_d_envoi(jour, calendrier_relance) is attendu


def test_est_jour_d_envoi_sans_jour_interdit(calendrier_relance_brief):
    assert all(est_jour_d_envoi(j(n), calendrier_relance_brief) for n in range(7))


def test_prochain_jour_d_envoi(calendrier_relance):
    assert prochain_jour_d_envoi(j(6), calendrier_relance) == j(7)
    assert prochain_jour_d_envoi(j(5), calendrier_relance) == j(5)
    samedi_et_dimanche = replace(calendrier_relance, jours_sans_envoi=frozenset({5, 6}))
    assert prochain_jour_d_envoi(j(5), samedi_et_dimanche) == j(7)


def test_date_due_un_dimanche_reportee_au_lundi(calendrier_relance):
    vendredi = ENVOI + timedelta(days=4)
    resultat = prochaine_action(faits(date_envoi=vendredi), calendrier_relance, j(10))
    assert vendredi + timedelta(days=30) == j(34)  # un dimanche
    assert resultat.decision is Decision.RIEN
    assert resultat.date_due == j(35)
    assert prochaine_action(faits(date_envoi=vendredi), calendrier_relance, j(34)).decision is (
        Decision.RIEN
    )
    assert prochaine_action(faits(date_envoi=vendredi), calendrier_relance, j(35)).decision is (
        Decision.ETAPE_DUE
    )


def test_revue_un_dimanche_rien_et_date_reportee(calendrier_relance):
    # Relance 1 due le mercredi J+30 ; revue le dimanche J+34 : rien, dû lundi J+35.
    resultat = prochaine_action(faits(), calendrier_relance, j(34))
    assert resultat.decision is Decision.RIEN
    assert resultat.etape.code is CodeEtape.RELANCE_1
    assert resultat.date_due == j(35)


@pytest.mark.parametrize("premier_jour", [0, 1, 2, 3, 4, 5])
def test_revue_hebdomadaire_parametres_utilisatrice(calendrier_relance, premier_jour):
    envoyees, _ = parcourir(calendrier_relance, jours_de_revue=range(premier_jour, 400, 7))
    codes = [r.etape.code for _, r in envoyees]
    jours = [n for n, _ in envoyees]
    assert tuple(codes[:5]) == ORDRE and set(codes[5:]) == {CodeEtape.RAPPEL}
    assert all(b - a >= 10 for a, b in zip(jours, jours[1:]))
    assert all(j(n).weekday() != DIMANCHE for n in jours)


def test_revue_toujours_le_dimanche_n_envoie_jamais(calendrier_relance):
    envoyees, decisions = parcourir(calendrier_relance, jours_de_revue=range(6, 400, 7))
    assert envoyees == []
    assert Decision.ETAPE_DUE not in decisions


# Décès : notaire


def test_deces_sans_notaire_suspendu(calendrier_relance):
    resultat = prochaine_action(faits(patient_decede=True), calendrier_relance, j(30))
    assert resultat.decision is Decision.SUSPENDUE_DECES
    assert resultat.vers_succession is False


DECES_NOTAIRE = {"patient_decede": True, "destinataire_succession_connu": True}


@pytest.mark.parametrize("jour, decision, date_due", [
    (10, Decision.DECLARATION_DUE, j(10)),   # avant l'échéance : déclarer tout de suite
    (30, Decision.DECLARATION_DUE, j(30)),
    (6, Decision.RIEN, j(7)),                # dimanche : rien, prévue lundi
])
def test_deces_avec_notaire_declaration_de_creance_d_abord(calendrier_relance, jour,
                                                            decision, date_due):
    """Décision du 14/11/2026 : le premier message au notaire est la déclaration de
    créance à la succession ; aucune étape du calendrier avant elle."""
    resultat = prochaine_action(faits(**DECES_NOTAIRE), calendrier_relance, j(jour))
    assert (resultat.decision, resultat.etape, resultat.date_due) == (decision, None, date_due)
    assert resultat.vers_succession is True


def test_apres_la_declaration_le_calendrier_ordinaire_repart_d_elle(calendrier_relance):
    apres = {**DECES_NOTAIRE, "declaration_succession_le": j(40)}
    assert prochaine_action(faits(**apres), calendrier_relance, j(69)).decision is Decision.RIEN
    envoyees, _ = parcourir(calendrier_relance, jours_de_revue=range(40, 260),
                            faits_le=lambda n: apres)
    assert [(n, r.etape.code) for n, r in envoyees][:5] == [
        (70, CodeEtape.RELANCE_1), (85, CodeEtape.RELANCE_2), (100, CodeEtape.RELANCE_3),
        (115, CodeEtape.MISE_EN_DEMEURE), (130, CodeEtape.FIN_AMIABLE)]
    assert all(r.vers_succession for _, r in envoyees)


def test_declaration_apres_des_relances_a_la_famille_reprise_de_zero(calendrier_relance):
    """Décision D91 : les étapes faites vers la famille avant le décès ne comptent plus ;
    le notaire repart de la relance 1, comptée depuis la déclaration."""
    base = faits(**DECES_NOTAIRE, etapes_faites=faites(30), declaration_succession_le=j(50))
    assert prochaine_action(base, calendrier_relance, j(79)).decision is Decision.RIEN
    resultat = prochaine_action(base, calendrier_relance, j(80))
    assert (resultat.decision, resultat.etape.code, resultat.date_due) == \
        (Decision.ETAPE_DUE, CodeEtape.RELANCE_1, j(80))
    assert resultat.vers_succession


ETAPES_NOTAIRE = (
    EtapeCalendrier(CodeEtape.RELANCE_1, 10, (Canal.EMAIL,), "courtois"),
    EtapeCalendrier(CodeEtape.RELANCE_2, 20, (Canal.EMAIL,), "ferme"),
    EtapeCalendrier(CodeEtape.RELANCE_3, 30, (Canal.COURRIER_SIMPLE, Canal.TACHE_APPEL)),
    EtapeCalendrier(CodeEtape.MISE_EN_DEMEURE, 40, (Canal.RECOMMANDE_AR, Canal.EMAIL)),
)


@pytest.fixture
def calendrier_avec_notaire(calendrier_relance):
    """Décision D91 : calendrier propre au notaire (valeurs par défaut provisoires : J+10,
    J+20, J+30, mise en demeure à J+40 après la déclaration)."""
    notaire = replace(calendrier_relance, etapes=ETAPES_NOTAIRE)
    return replace(calendrier_relance, succession=notaire)


def test_notaire_calendrier_propre_et_nouvelle_mise_en_demeure(calendrier_avec_notaire):
    """La famille avait reçu relances 1 à 3 et la mise en demeure avant le décès ; après
    la déclaration (J+150, un lundi), tout reprend avec le notaire, plus vite, avec une
    NOUVELLE mise en demeure, puis des rappels tous les 30 jours."""
    famille = faites(30, 45, 60, 75)
    apres = {**DECES_NOTAIRE, "etapes_faites": famille, "declaration_succession_le": j(156)}
    envoyees, _ = parcourir(calendrier_avec_notaire, jours_de_revue=range(156, 300),
                            faits_le=lambda n: apres)
    assert [(n - 156, r.etape.code) for n, r in envoyees][:6] == [
        (10, CodeEtape.RELANCE_1), (20, CodeEtape.RELANCE_2), (30, CodeEtape.RELANCE_3),
        (40, CodeEtape.MISE_EN_DEMEURE), (70, CodeEtape.RAPPEL), (100, CodeEtape.RAPPEL)]
    assert all(r.vers_succession for _, r in envoyees)
    jours = [n for n, _ in envoyees]
    assert all(b - a >= 10 for a, b in zip(jours, jours[1:]))
    assert all(j(n).weekday() != DIMANCHE for n in jours)


def test_notaire_dimanche_et_ecart_minimal(calendrier_avec_notaire):
    """Déclaration un lundi (J+154) : la relance 2 tomberait un dimanche (J+174), elle est
    proposée le lundi ; la relance 3 garde dix jours d'écart avec elle, et la mise en
    demeure, qui tomberait à son tour un dimanche (J+195), part le lundi."""
    apres = {**DECES_NOTAIRE, "declaration_succession_le": j(154)}
    envoyees, _ = parcourir(calendrier_avec_notaire, jours_de_revue=range(154, 220),
                            faits_le=lambda n: apres)
    assert [(n - 154, r.etape.code) for n, r in envoyees][:4] == [
        (10, CodeEtape.RELANCE_1), (21, CodeEtape.RELANCE_2), (31, CodeEtape.RELANCE_3),
        (42, CodeEtape.MISE_EN_DEMEURE)]


def test_etapes_au_notaire_sans_declaration_incoherent(calendrier_avec_notaire):
    with pytest.raises(HistoriqueIncoherent):
        prochaine_action(faits(**DECES_NOTAIRE, etapes_succession=((CodeEtape.RELANCE_1,
                                                                      j(40)),)),
                         calendrier_avec_notaire, j(50))


def test_calendrier_du_notaire_sans_sous_calendrier(calendrier_avec_notaire):
    with pytest.raises(CalendrierInvalide):
        replace(calendrier_avec_notaire.succession, succession=calendrier_avec_notaire)


def test_deces_avec_notaire_petite_somme_sans_mise_en_demeure(calendrier_relance):
    apres = {**DECES_NOTAIRE, "declaration_succession_le": j(40)}
    envoyees, _ = parcourir(calendrier_relance, jours_de_revue=range(40, 260),
                            solde_le=lambda n: Decimal("5.00"), faits_le=lambda n: apres)
    codes = [r.etape.code for _, r in envoyees]
    assert CodeEtape.MISE_EN_DEMEURE not in codes and codes[0] is CodeEtape.RELANCE_1


def test_notaire_connu_sans_deces_sans_effet(calendrier_relance):
    resultat = prochaine_action(
        faits(destinataire_succession_connu=True), calendrier_relance, j(30)
    )
    assert (resultat.decision, resultat.vers_succession) == (Decision.ETAPE_DUE, False)


@pytest.mark.parametrize("notaire", [False, True])
def test_contestation_toujours_suspensive(calendrier_relance, notaire):
    resultat = prochaine_action(
        faits(contestee=True, patient_decede=True, destinataire_succession_connu=notaire),
        calendrier_relance,
        j(30),
    )
    assert resultat.decision is Decision.SUSPENDUE_CONTESTATION
    envoyees, _ = parcourir(
        calendrier_relance, jours_de_revue=range(0, 300), faits_le=lambda n: {"contestee": True}
    )
    assert envoyees == []


# Historique avec rappels


def test_historique_avec_plusieurs_rappels_accepte(calendrier_relance):
    historique = faites(30, 45, 60, 75, 91) + (
        (CodeEtape.RAPPEL, j(121)),
        (CodeEtape.RAPPEL, j(151)),
    )
    resultat = prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(160))
    assert resultat.decision is Decision.RIEN
    assert resultat.etape.code is CodeEtape.RAPPEL
    assert resultat.date_due == j(182)  # J+151 + 30 = J+181, un dimanche


def test_historique_sous_le_seuil_saute_mise_en_demeure_et_fin(calendrier_relance):
    historique = faites(30, 45, 60) + ((CodeEtape.RAPPEL, j(91)),)
    resultat = prochaine_action(
        faits(solde=Decimal("5.00"), etapes_faites=historique), calendrier_relance, j(121)
    )
    assert (resultat.decision, resultat.etape.code) == (Decision.ETAPE_DUE, CodeEtape.RAPPEL)


def test_historique_avec_rappel_accepte_meme_sans_rappel_periodique(calendrier_relance_brief):
    # Paramètre changé après coup : l'historique reste lisible, plus rien n'est proposé.
    historique = faites(30, 45, 60, 75, 90) + ((CodeEtape.RAPPEL, j(120)),)
    resultat = prochaine_action(faits(etapes_faites=historique), calendrier_relance_brief, j(300))
    assert (resultat.decision, resultat.etape) == (Decision.RIEN, None)


@pytest.mark.parametrize(
    "historique",
    [
        ((CodeEtape.RELANCE_2, j(45)),),  # saut de la relance 1 (canal gratuit)
        ((CodeEtape.RELANCE_1, j(30)), (CodeEtape.RELANCE_3, j(60))),  # saut de la relance 2
        ((CodeEtape.RELANCE_2, j(30)), (CodeEtape.RELANCE_1, j(45))),  # désordre
        ((CodeEtape.RELANCE_1, j(30)), (CodeEtape.RAPPEL, j(60)), (CodeEtape.RELANCE_1, j(90))),
        ((CodeEtape.RELANCE_1, j(30)), (CodeEtape.RAPPEL, j(20))),  # rappel daté à rebours
        ((CodeEtape.RAPPEL, j(-1)),),  # rappel avant l'envoi
    ],
)
def test_historique_incoherent_refuse_avec_rappels(calendrier_relance, historique):
    with pytest.raises(HistoriqueIncoherent):
        prochaine_action(faits(etapes_faites=historique), calendrier_relance, j(300))


def test_saut_de_la_mise_en_demeure_refuse_sans_canaux_gratuits(calendrier_relance_brief):
    historique = faites(30, 45, 60) + ((CodeEtape.FIN_AMIABLE, j(90)),)
    with pytest.raises(HistoriqueIncoherent):
        prochaine_action(faits(etapes_faites=historique), calendrier_relance_brief, j(300))


# Nouveaux paramètres invalides


@pytest.mark.parametrize(
    ("changements", "erreur"),
    [
        ({"jours_sans_envoi": {6}}, TypeError),  # set et non frozenset
        ({"jours_sans_envoi": frozenset({7})}, ValueError),
        ({"jours_sans_envoi": frozenset({-1})}, ValueError),
        ({"jours_sans_envoi": frozenset({True})}, TypeError),
        ({"jours_sans_envoi": frozenset(range(7))}, CalendrierInvalide),
        ({"canaux_gratuits": {Canal.EMAIL}}, TypeError),
        ({"canaux_gratuits": frozenset({"email"})}, TypeError),
        ({"rappel_periode_jours": 0}, ValueError),
        ({"rappel_periode_jours": Decimal("30")}, TypeError),
        ({"rappel_canaux": ()}, CalendrierInvalide),  # rappel sans canal
        ({"rappel_canaux": [Canal.EMAIL]}, TypeError),
        ({"rappel_canaux": ("email",)}, TypeError),
    ],
)
def test_nouveaux_parametres_invalides(calendrier_relance, changements, erreur):
    with pytest.raises(erreur):
        replace(calendrier_relance, **changements)


def test_rappel_interdit_comme_etape_du_calendrier(calendrier_relance):
    with pytest.raises(CalendrierInvalide):
        replace(
            calendrier_relance,
            etapes=calendrier_relance.etapes + (EtapeCalendrier(CodeEtape.RAPPEL, 120, (Canal.EMAIL,)),),
        )


def test_etape_rappel(calendrier_relance, calendrier_relance_brief):
    assert calendrier_relance.etape_rappel == EtapeCalendrier(CodeEtape.RAPPEL, 30, (Canal.EMAIL,))
    assert calendrier_relance_brief.etape_rappel is None


def test_rappel_hors_de_l_enumeration_des_etapes_du_calendrier():
    # Les écrans qui parcourent CodeEtape (paramètres du calendrier, choix en base) ne
    # voient pas le rappel ; il reste accessible sous CodeEtape.RAPPEL.
    assert tuple(CodeEtape) == ORDRE
    assert CodeEtape.RAPPEL is CodeRappel.RAPPEL
    assert CodeEtape.RAPPEL.value == "rappel"
    assert code_etape("rappel") is CodeEtape.RAPPEL
    assert code_etape("relance_2") is CodeEtape.RELANCE_2
    assert code_etape(CodeEtape.RAPPEL) is CodeEtape.RAPPEL
    with pytest.raises(ValueError):
        code_etape("inconnu")


def test_faits_destinataire_succession_booleen():
    with pytest.raises(TypeError):
        faits(destinataire_succession_connu=1)


# --- Prescription (règle 7, durée à confirmer) ------------------------------------------


@pytest.mark.parametrize(
    ("aujourd_hui", "attendu"),
    [
        (date(2026, 1, 15), False),
        (date(2027, 11, 13), False),  # veille du préavis
        (date(2027, 11, 14), True),  # 730 − 60 = 670 jours après la facture
        (date(2028, 2, 1), True),  # déjà prescrite : l'alerte reste
    ],
)
def test_alerte_prescription(aujourd_hui, attendu):
    assert (
        alerte_prescription(
            date(2026, 1, 13), aujourd_hui, duree_prescription_jours=730, preavis_jours=60
        )
        is attendu
    )


def test_alerte_prescription_refuse_un_preavis_trop_long():
    with pytest.raises(ValueError):
        alerte_prescription(
            date(2026, 1, 13), date(2026, 2, 1), duree_prescription_jours=30, preavis_jours=60
        )


# --- Référence de paiement --------------------------------------------------------------


@pytest.mark.parametrize(
    ("nom", "prenom", "numero", "attendu"),
    [
        ("Testard", "Odette", "2026-0042", "TESTARD Odette – 2026-0042"),
        ("TESTARD", "Odette", "2026-0042", "TESTARD Odette – 2026-0042"),
        ("  Lefèvre-Fictif ", "Élise", "F12", "LEFÈVRE-FICTIF Élise – F12"),
        ("Le  Fictif", "Jean Marc", "7", "LE FICTIF Jean Marc – 7"),
    ],
)
def test_reference_paiement(nom, prenom, numero, attendu):
    assert reference_paiement(nom, prenom, numero) == attendu


def test_reference_paiement_exemple_du_brief():
    assert reference_paiement("Testard", "Odette", "2026-0042") == "TESTARD Odette – 2026-0042"


@pytest.mark.parametrize(
    ("args", "erreur"),
    [(("", "Odette", "1"), ValueError), (("Testard", " ", "1"), ValueError), (("T", "O", 42), TypeError)],
)
def test_reference_paiement_refuse(args, erreur):
    with pytest.raises(erreur):
        reference_paiement(*args)


# --- Pureté des modules du lot 4 --------------------------------------------------------
# Le test global de tests/regles/test_tarifs.py parcourt déjà regles/*.py ; celui-ci
# garantit que les trois modules du lot 4 sont bien présents et purs.


@pytest.mark.parametrize("nom", ["relances.py", "rapprochement.py", "releves.py"])
def test_modules_du_lot_4_purs(nom):
    import ast
    import sys
    from pathlib import Path

    chemin = Path(__file__).resolve().parents[2] / "regles" / nom
    arbre = ast.parse(chemin.read_text(encoding="utf-8"))
    for noeud in ast.walk(arbre):
        modules = []
        if isinstance(noeud, ast.Import):
            modules = [alias.name for alias in noeud.names]
        elif isinstance(noeud, ast.ImportFrom):
            modules = [noeud.module or ""]
        for module in modules:
            racine = module.split(".")[0]
            assert racine != "django", f"{nom} importe Django"
            assert racine == "regles" or racine in sys.stdlib_module_names, f"{nom} : {module}"
        if isinstance(noeud, ast.Attribute):
            assert noeud.attr not in {"today", "now", "utcnow", "time"}, f"{nom} lit l'horloge"
        if isinstance(noeud, ast.Name):
            assert noeud.id not in {"float", "open"}, f"{nom} utilise {noeud.id}"
