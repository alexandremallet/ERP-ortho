"""Déplacement (brief §4 IF/IK, §7 « Déplacement », contrôle des ordonnances règle 4)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from regles.circuits import Circuit, repartir
from regles.deplacement import (
    ActeDeVisite,
    ChoixPorteur,
    Deplacement,
    TypeIF,
    calculer_deplacement,
    choisir_acte_porteur,
    indemnite_kilometrique,
    montant_indemnite_forfaitaire,
    type_indemnite_forfaitaire,
)
from regles.tarifs import montant_acte, parts_acte

DATE_ACTE = date(2026, 3, 1)


# --- Indemnité kilométrique ----------------------------------------------------------


@pytest.mark.parametrize(
    ("km", "attendu"),
    [
        (Decimal("30"), "9.88"),  # 26 × 0,38, §7 Déplacement règle 3
        (30, "9.88"),
        (Decimal("3"), "0.00"),  # sous l'abattement
        (Decimal("4"), "0.00"),  # égal à l'abattement
        (Decimal("0"), "0.00"),
        (Decimal("5"), "0.38"),
        (Decimal("12.5"), "3.23"),  # 8,5 × 0,38 = 3,23
    ],
)
def test_indemnite_kilometrique(grille_2026, km, attendu):
    assert indemnite_kilometrique(km, grille_2026) == Decimal(attendu)


@pytest.mark.parametrize(("km", "erreur"), [(30.0, TypeError), (Decimal("-1"), ValueError)])
def test_indemnite_kilometrique_refuse(grille_2026, km, erreur):
    with pytest.raises(erreur):
        indemnite_kilometrique(km, grille_2026)


# --- Indemnité forfaitaire -----------------------------------------------------------


@pytest.mark.parametrize(
    ("coefficient", "sortie_hospitalisation", "attendu"),
    [
        ("33.99", None, TypeIF.IFD),
        ("15.6", None, TypeIF.IFN),
        ("15.60", None, TypeIF.IFN),
        ("15.7", None, TypeIF.IFN),
        ("15.5", None, TypeIF.IFD),
        ("33.99", DATE_ACTE, TypeIF.IFS),  # jour de sortie
        ("33.99", DATE_ACTE - timedelta(days=35), TypeIF.IFS),  # 35e jour : oui
        ("33.99", DATE_ACTE - timedelta(days=36), TypeIF.IFD),  # 36e jour : non
        ("33.99", DATE_ACTE + timedelta(days=1), TypeIF.IFD),  # sortie après l'acte
        ("15.6", DATE_ACTE - timedelta(days=10), TypeIF.IFN),  # IFN prioritaire (provisoire)
    ],
)
def test_type_indemnite_forfaitaire(grille_2026, coefficient, sortie_hospitalisation, attendu):
    assert (
        type_indemnite_forfaitaire(
            Decimal(coefficient),
            DATE_ACTE,
            grille_2026,
            date_sortie_hospitalisation=sortie_hospitalisation,
        )
        is attendu
    )


@pytest.mark.parametrize(
    ("type_if", "attendu"),
    [(TypeIF.IFD, "2.50"), (TypeIF.IFN, "4.00"), (TypeIF.IFS, "4.00")],
)
def test_montant_indemnite_forfaitaire(grille_2026, type_if, attendu):
    assert montant_indemnite_forfaitaire(type_if, grille_2026) == Decimal(attendu)


def test_calculer_deplacement(grille_2026):
    deplacement = calculer_deplacement(Decimal("30"), TypeIF.IFD, grille_2026)
    assert deplacement == Deplacement(TypeIF.IFD, Decimal("2.50"), Decimal("9.88"))
    assert deplacement.total == Decimal("12.38")


# --- Acte porteur du déplacement ------------------------------------------------------


def _acte(identifiant, *, realise=True, mention=False, ordre=None, attente=False, choisi=False):
    return ActeDeVisite(
        identifiant=identifiant,
        realise=realise,
        mention_a_domicile=mention,
        ordre=identifiant if ordre is None else ordre,
        en_attente=attente,
        choisi=choisi,
    )


@pytest.mark.parametrize(
    ("actes", "attendu"),
    [
        pytest.param([], ChoixPorteur(None, False), id="aucun-acte"),
        pytest.param(
            [_acte(1, realise=False, mention=True), _acte(2, realise=False)],
            ChoixPorteur(None, False),
            id="aucun-acte-realise",
        ),
        pytest.param(
            [_acte(1), _acte(2), _acte(3)],
            ChoixPorteur(1, True),
            id="sans-mention-premier-saisi-et-mention-a-demander",
        ),
        pytest.param(
            [_acte(1), _acte(2, mention=True), _acte(3, mention=True)],
            ChoixPorteur(2, False),
            id="premier-acte-avec-mention",
        ),
        pytest.param(
            [_acte(1, mention=True, realise=False), _acte(2), _acte(3)],
            ChoixPorteur(2, True),
            id="mention-sur-acte-non-realise-ne-compte-pas",
        ),
        pytest.param(
            [_acte("c", ordre=3), _acte("a", ordre=1), _acte("b", ordre=2)],
            ChoixPorteur("a", True),
            id="ordre-de-saisie-pas-ordre-de-liste",
        ),
        pytest.param(
            [_acte("c", ordre=3, mention=True), _acte("a", ordre=1), _acte("b", ordre=2, mention=True)],
            ChoixPorteur("b", False),
            id="mention-la-plus-tot-saisie",
        ),
    ],
)
def test_choisir_acte_porteur(actes, attendu):
    assert choisir_acte_porteur(actes) == attendu


def test_choisir_acte_porteur_accepte_un_generateur():
    assert choisir_acte_porteur(a for a in [_acte(1), _acte(2, mention=True)]) == ChoixPorteur(2, False)


# --- Décision Q6 : jamais un acte en attente (circuit E), case « Facturer les IK/IF » ----


@pytest.mark.parametrize(
    ("actes", "attendu"),
    [
        pytest.param(
            [_acte(1, mention=True, attente=True), _acte(2)],
            ChoixPorteur(2, False),
            id="attente-jamais-porteur-meme-seul-avec-mention",
        ),
        pytest.param(
            [_acte(1, attente=True), _acte(2), _acte(3, mention=True)],
            ChoixPorteur(3, False),
            id="attente-ecarte-mention-preferee-parmi-les-autres",
        ),
        pytest.param(
            [_acte(1, attente=True, choisi=True, mention=True), _acte(2), _acte(3, mention=True)],
            ChoixPorteur(3, False, choix_refuse=True),
            id="attente-coche-refuse-choix-automatique",
        ),
        pytest.param(
            [_acte(1, mention=True), _acte(2, choisi=True)],
            ChoixPorteur(2, False, manuel=True),
            id="case-cochee-prioritaire-sur-la-mention",
        ),
        pytest.param(
            [_acte(1), _acte(2, choisi=True, mention=True)],
            ChoixPorteur(2, False, manuel=True),
            id="case-cochee-avec-mention",
        ),
        pytest.param(
            [_acte(1), _acte(2, choisi=True)],
            ChoixPorteur(2, True, manuel=True),
            id="case-cochee-aucune-mention-dans-la-visite",
        ),
        pytest.param(
            [_acte(1, attente=True), _acte(2, attente=True, mention=True)],
            ChoixPorteur(None, False, tous_en_attente=True),
            id="tous-en-attente-aucun-porteur",
        ),
        pytest.param(
            [_acte(1, attente=True), _acte(2, attente=True)],
            ChoixPorteur(1, True, attend_ordonnance=True),
            id="tous-en-attente-sans-mention-d90-premier-porte-en-attente",
        ),
        pytest.param(
            [_acte(1, attente=True, choisi=True), _acte(2, attente=True)],
            ChoixPorteur(1, True, manuel=True, attend_ordonnance=True),
            id="tous-en-attente-sans-mention-d90-case-cochee-gardee",
        ),
        pytest.param(
            [_acte(1, attente=True, choisi=True), _acte(2, attente=True, mention=True)],
            ChoixPorteur(None, False, choix_refuse=True, tous_en_attente=True),
            id="tous-en-attente-case-cochee-refusee",
        ),
        pytest.param(
            [_acte(1), _acte(2, choisi=True), _acte(3, choisi=True, mention=True)],
            ChoixPorteur(2, False, manuel=True, choix_multiple=True),
            id="deux-cases-cochees-premiere-saisie-et-signalement",
        ),
        pytest.param(
            [_acte(1, choisi=True, attente=True), _acte(2), _acte(3, choisi=True, mention=True)],
            ChoixPorteur(3, False, choix_refuse=True, choix_multiple=True),
            id="deux-cases-premiere-en-attente-refusee",
        ),
        pytest.param(
            [_acte(1, realise=False, choisi=True), _acte(2), _acte(3, mention=True)],
            ChoixPorteur(3, False),
            id="acte-annule-coche-ignore",
        ),
        pytest.param(
            [_acte(1, realise=False, choisi=True, mention=True), _acte(2), _acte(3)],
            ChoixPorteur(2, True),
            id="acte-annule-coche-avec-mention-ne-compte-pas",
        ),
    ],
)
def test_choisir_acte_porteur_decision_q6(actes, attendu):
    assert choisir_acte_porteur(actes) == attendu


def test_un_acte_qui_sort_de_l_attente_devient_porteur():
    avant = choisir_acte_porteur([_acte(1, attente=True), _acte(2, attente=True, mention=True)])
    assert avant.identifiant is None and avant.tous_en_attente
    # L'ordonnance du second acte arrive conforme : il sort de l'attente.
    apres = choisir_acte_porteur([_acte(1, attente=True), _acte(2, mention=True)])
    assert apres == ChoixPorteur(2, False)
    # Puis le premier sort aussi : la mention garde la préférence.
    assert choisir_acte_porteur([_acte(1), _acte(2, mention=True)]) == ChoixPorteur(2, False)


def test_valeurs_par_defaut_inchangees():
    acte = ActeDeVisite(identifiant=1, realise=True, mention_a_domicile=False, ordre=1)
    assert acte.en_attente is False and acte.choisi is False
    choix = choisir_acte_porteur([acte])
    assert choix == ChoixPorteur(1, True)
    assert (choix.manuel, choix.choix_refuse, choix.choix_multiple, choix.tous_en_attente) == (
        False,
        False,
        False,
        False,
    )


@pytest.mark.parametrize("champ", ["en_attente", "choisi"])
def test_acte_de_visite_refuse_un_non_booleen(champ):
    with pytest.raises(TypeError):
        ActeDeVisite(1, True, False, 1, **{champ: 1})


# --- Critère d'acceptation du lot 2 : trois bilans, une visite, 30 km A/R -------------


def test_trois_bilans_meme_jour_meme_lieu(grille_2026, coefficient_bilan):
    """§12 lot 2 : trois bilans le même jour dans un lieu à 30 km A/R = 277,49 €."""
    actes = [_acte(1), _acte(2), _acte(3)]
    porteur = choisir_acte_porteur(actes)
    deplacement = calculer_deplacement(
        Decimal("30"),
        type_indemnite_forfaitaire(coefficient_bilan, DATE_ACTE, grille_2026),
        grille_2026,
    )

    total = Decimal("0")
    nombre_ifd = nombre_ik = 0
    for acte in actes:
        tarif = montant_acte(coefficient_bilan, grille_2026)
        porte = acte.identifiant == porteur.identifiant
        deplacement_acte = deplacement.total if porte else Decimal("0")
        if porte:
            nombre_ifd += deplacement.type_if is TypeIF.IFD
            nombre_ik += deplacement.indemnite_kilometrique > 0
        parts = parts_acte(tarif, grille_2026, ald_en_rapport=False)
        total += repartir(Circuit.F, parts, deplacement_acte, grille_2026).total

    assert total == Decimal("277.49")  # 3 × 88,37 + 2,50 + 9,88
    assert nombre_ifd == 1
    assert nombre_ik == 1


# --- Décision D90 : aucune ordonnance de la visite ne porte « à domicile » ---------------
#
# Dans la visite, l'acte dont on demande la mention au médecin attend son ordonnance
# (circuit E : l'ordonnance sans la mention est non conforme). Les faits ci-dessous sont
# ceux que voit la règle une fois les ordonnances contrôlées.


@pytest.mark.parametrize(
    ("actes", "dotation", "attendu"),
    [
        # Lieu en dotation globale (circuits A et B) : jamais demandée, rien n'attend.
        pytest.param([_acte(1)], True, ChoixPorteur(1, False), id="dotation-1-acte"),
        pytest.param([_acte(1), _acte(2), _acte(3)], True, ChoixPorteur(1, False),
                     id="dotation-3-actes"),
        pytest.param([_acte(1), _acte(2, choisi=True), _acte(3)], True,
                     ChoixPorteur(2, False, manuel=True), id="dotation-case-cochee"),
        # Établissement hors dotation globale : la mention est demandée pour UN acte, qui
        # attend et porte le déplacement ; les autres partent sans déplacement.
        pytest.param([_acte(1, attente=True)], False,
                     ChoixPorteur(1, True, attend_ordonnance=True), id="ehpad-1-acte"),
        pytest.param([_acte(1, attente=True), _acte(2)], False,
                     ChoixPorteur(1, True, attend_ordonnance=True), id="ehpad-2-actes"),
        pytest.param([_acte(1, attente=True), _acte(2), _acte(3)], False,
                     ChoixPorteur(1, True, attend_ordonnance=True), id="ehpad-3-actes"),
        # Case D11 cochée : c'est à ce patient qu'on demande la mention, il porte.
        pytest.param([_acte(1), _acte(2, attente=True, choisi=True), _acte(3)], False,
                     ChoixPorteur(2, True, manuel=True, attend_ordonnance=True),
                     id="ehpad-3-actes-case-cochee-en-attente"),
        pytest.param([_acte(1, attente=True), _acte(2, choisi=True), _acte(3)], False,
                     ChoixPorteur(2, True, manuel=True), id="ehpad-case-cochee-pas-en-attente"),
        # Le premier saisi attend aussi pour une autre raison : rien ne change, il porte.
        pytest.param([_acte(1, attente=True), _acte(2, attente=True), _acte(3)], False,
                     ChoixPorteur(1, True, attend_ordonnance=True),
                     id="ehpad-deux-en-attente-premier-porte"),
        # Domicile individuel : la demande est systématique, l'acte attend et porte.
        pytest.param([_acte(1, attente=True)], False,
                     ChoixPorteur(1, True, attend_ordonnance=True), id="domicile"),
        # Retour de l'ordonnance avec la mention : il porte, facturable tout de suite.
        pytest.param([_acte(1, mention=True), _acte(2), _acte(3)], False,
                     ChoixPorteur(1, False), id="retour-ordonnance-avec-mention"),
        # Ordonnance jamais revenue, bascule vers une facture totale au payeur (circuit F,
        # plus en attente) : le déplacement suit l'acte.
        pytest.param([_acte(1), _acte(2), _acte(3)], False, ChoixPorteur(1, True),
                     id="bascule-payeur-le-deplacement-suit"),
        # Une seule ordonnance porte la mention : rien n'est demandé, elle porte (D10
        # inchangée pour les autres cas : un acte en attente ne porte pas).
        pytest.param([_acte(1, attente=True), _acte(2), _acte(3, mention=True)], False,
                     ChoixPorteur(3, False), id="une-mention-rien-ne-change"),
        pytest.param([_acte(1, attente=True, mention=True), _acte(2), _acte(3)], False,
                     ChoixPorteur(2, False), id="mention-sur-acte-en-attente-autre-raison-d10"),
    ],
)
def test_d90_choix_du_porteur(actes, dotation, attendu):
    assert choisir_acte_porteur(actes, dotation_globale=dotation) == attendu


def test_d90_ordre_de_saisie_pas_ordre_de_liste():
    actes = [_acte("c", ordre=3), _acte("a", ordre=1, attente=True), _acte("b", ordre=2)]
    assert choisir_acte_porteur(actes) == ChoixPorteur("a", True, attend_ordonnance=True)


def test_d90_dotation_globale_doit_etre_un_booleen():
    with pytest.raises(TypeError):
        choisir_acte_porteur([_acte(1)], dotation_globale=1)


def test_d90_montants_avant_et_apres_le_retour_de_l_ordonnance(grille_2026, coefficient_bilan):
    """Trois bilans 33,99 le même jour, 30 km aller-retour, aucune mention « à domicile » :
    avant le retour de l'ordonnance, deux actes sont facturables à 88,37 € chacun et le
    troisième attend avec ses 12,38 € de déplacement ; une fois les trois facturés, le
    total reste 277,49 € (un seul IFD, une seule IK)."""
    deplacement = calculer_deplacement(
        Decimal("30"),
        type_indemnite_forfaitaire(coefficient_bilan, DATE_ACTE, grille_2026),
        grille_2026,
    )
    assert deplacement.total == Decimal("12.38")
    tarif = montant_acte(coefficient_bilan, grille_2026)
    parts = parts_acte(tarif, grille_2026, ald_en_rapport=False)

    def facturable(actes, circuits):
        porteur = choisir_acte_porteur(actes)
        lignes = {}
        for acte in actes:
            porte = acte.identifiant == porteur.identifiant
            lignes[acte.identifiant] = (
                repartir(circuits[acte.identifiant], parts,
                         deplacement.total if porte else Decimal("0"), grille_2026).total,
                deplacement.total if porte else Decimal("0"),
            )
        return porteur, lignes

    # Avant : l'acte 1 attend la mention (E), les deux autres partent (D, hors ALD).
    porteur, avant = facturable([_acte(1, attente=True), _acte(2), _acte(3)],
                                {1: Circuit.E, 2: Circuit.D, 3: Circuit.D})
    assert porteur.identifiant == 1 and porteur.attend_ordonnance
    assert avant[2] == avant[3] == (Decimal("88.37"), Decimal("0"))
    assert avant[1] == (Decimal("0"), Decimal("12.38"))  # rien de dû, déplacement porté

    # Après : l'ordonnance revient avec la mention, l'acte 1 part avec le déplacement.
    porteur, apres = facturable([_acte(1, mention=True), _acte(2), _acte(3)],
                                {1: Circuit.D, 2: Circuit.D, 3: Circuit.D})
    assert porteur == ChoixPorteur(1, False)
    assert apres[1] == (Decimal("100.75"), Decimal("12.38"))
    assert sum(du for du, _ in apres.values()) == Decimal("277.49")

    # Bascule vers le payeur : la facture totale de l'acte 1 comprend le déplacement.
    porteur, bascule = facturable([_acte(1), _acte(2), _acte(3)],
                                  {1: Circuit.F, 2: Circuit.D, 3: Circuit.D})
    assert porteur.identifiant == 1
    assert bascule[1] == (Decimal("100.75"), Decimal("12.38"))
    assert sum(du for du, _ in bascule.values()) == Decimal("277.49")
