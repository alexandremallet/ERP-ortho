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
    Decision,
    EtapeCalendrier,
    FaitsFacture,
    HistoriqueIncoherent,
    alerte_prescription,
    date_echeance,
    date_limite_mise_en_demeure,
    prochaine_action,
    reference_paiement,
)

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


def test_horloge_simulee_les_relances_suivent_le_calendrier(calendrier_relance):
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


def test_paiement_partiel_ne_relance_que_le_solde(calendrier_relance):
    envoyees, _ = simuler(
        calendrier_relance,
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
def test_relance_1_en_retard_decale_la_relance_2(calendrier_relance, jour, decision):
    resultat = prochaine_action(faits(etapes_faites=faites(44)), calendrier_relance, j(jour))
    assert resultat.decision is decision
    assert resultat.etape.code is CodeEtape.RELANCE_2
    assert resultat.date_due == j(51)


def test_premiere_revue_tres_tardive_une_etape_a_la_fois(calendrier_relance):
    # Aucune revue avant J+100, puis une revue par jour : jamais de saut, jamais deux
    # étapes le même jour.
    envoyees, _ = simuler(calendrier_relance, jours_de_revue=range(100, 160))
    assert [(code, n) for code, n, _ in envoyees] == [
        (CodeEtape.RELANCE_1, 100),
        (CodeEtape.RELANCE_2, 107),
        (CodeEtape.RELANCE_3, 114),
        (CodeEtape.MISE_EN_DEMEURE, 121),
        (CodeEtape.FIN_AMIABLE, 136),  # pas avant la fin du délai de 15 jours
    ]


@pytest.mark.parametrize("premier_jour", range(0, 7))
def test_revue_hebdomadaire_ordre_respecte_et_jours_distincts(calendrier_relance, premier_jour):
    envoyees, _ = simuler(calendrier_relance, jours_de_revue=range(premier_jour, 200, 7))
    codes = [code for code, _, _ in envoyees]
    jours = [n for _, n, _ in envoyees]
    assert tuple(codes) == ORDRE
    assert len(set(jours)) == len(jours)
    assert all(b - a >= calendrier_relance.ecart_minimal_jours for a, b in zip(jours, jours[1:]))
    for (code, n, _), etape in zip(envoyees, calendrier_relance.etapes):
        assert n >= etape.jour  # jamais avant la date du calendrier


def test_jamais_deux_etapes_le_meme_jour(calendrier_relance):
    # R1 envoyée en retard à J+90 : le même jour, rien d'autre n'est dû.
    resultat = prochaine_action(faits(etapes_faites=faites(90)), calendrier_relance, j(90))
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


# --- Seuil de mise en demeure (règle 5) -------------------------------------------------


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
    calendrier_relance, solde, attendu
):
    resultat = prochaine_action(
        faits(solde=solde, etapes_faites=faites(30, 45, 60)), calendrier_relance, j(75)
    )
    assert resultat.decision is attendu
    assert resultat.etape.code is CodeEtape.MISE_EN_DEMEURE
    assert resultat.montant_a_relancer == solde


def test_sous_le_seuil_les_relances_1_a_3_partent_puis_abandon(calendrier_relance):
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


def test_avant_la_date_de_mise_en_demeure_rien_meme_sous_le_seuil(calendrier_relance):
    resultat = prochaine_action(
        faits(solde=Decimal("5.00"), etapes_faites=faites(30, 45, 60)), calendrier_relance, j(70)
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
