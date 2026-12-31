"""Contrôle des ordonnances (brief §6.3 « Contrôle dès réception », §7 « Contrôle des
ordonnances » règles 1 à 4 et tableau de concordance ALD, §14). Dates fixes, sans patient."""

from dataclasses import FrozenInstanceError, replace
from datetime import date

import pytest

from regles.circuits import (
    ALDPatient,
    Circuit,
    EtatBase,
    FaitsActe,
    ModeFacturationLieu,
    ZoneALD,
    determiner_circuit,
)
from regles.deplacement import ActeDeVisite, choisir_acte_porteur
from regles.ordonnances import (
    FaitsOrdonnance,
    NonConformite,
    ParametresControle,
    ResultatControle,
    controler,
    libelle,
)

ACTE = date(2026, 3, 10)
AVANT = date(2026, 3, 2)
APRES = date(2026, 3, 16)
OUI, NON, INCONNUE = ALDPatient.OUI, ALDPatient.NON, ALDPatient.INCONNUE
NC = NonConformite


def faits(**changements) -> FaitsOrdonnance:
    """Ordonnance conforme, hors ALD, fiche ALD non, acte porteur avec la mention."""
    base = FaitsOrdonnance(
        signature_presente=True,
        date_ordonnance=AVANT,
        date_acte=ACTE,
        prescripteur_identifie=True,
        patient_identifie=True,
        libelle_conforme=True,
        zone_ald=ZoneALD.HORS_ALD,
        ald_patient=NON,
        mention_a_domicile=True,
        mention_a_domicile_exigee=True,
    )
    return replace(base, **changements)


def test_ordonnance_conforme(parametres_controle):
    resultat = controler(faits(), parametres_controle)
    assert resultat == ResultatControle(
        non_conformites=(),
        question_ald=False,
        conforme=True,
        etat_base=EtatBase.ORDONNANCE_CONFORME,
        ald_patient_deduite=None,
    )


# --- Chaque non-conformité isolée -----------------------------------------------------


@pytest.mark.parametrize(
    ("changements", "attendue"),
    [
        ({"signature_presente": False}, NC.SIGNATURE_ABSENTE),
        ({"date_ordonnance": None}, NC.DATE_ABSENTE),
        ({"date_ordonnance": APRES}, NC.DATE_POSTERIEURE_A_L_ACTE),
        ({"prescripteur_identifie": False}, NC.PRESCRIPTEUR_NON_IDENTIFIE),
        ({"patient_identifie": False}, NC.PATIENT_NON_IDENTIFIE),
        ({"libelle_conforme": False}, NC.LIBELLE_ABSENT_OU_INEXACT),
        ({"mention_a_domicile": False}, NC.MENTION_A_DOMICILE_ABSENTE),
    ],
)
def test_chaque_non_conformite_isolee(parametres_controle, changements, attendue):
    resultat = controler(faits(**changements), parametres_controle)
    assert resultat.non_conformites == (attendue,)
    assert resultat.conforme is False
    assert resultat.etat_base is EtatBase.ORDONNANCE_NON_CONFORME
    assert resultat.question_ald is False


def test_date_du_jour_refusee_si_parametre(parametres_controle):
    refuse = replace(parametres_controle, ordonnance_du_jour_acceptee=False)
    resultat = controler(faits(date_ordonnance=ACTE), refuse)
    assert resultat.non_conformites == (NC.DATE_DU_JOUR_DE_L_ACTE,)


def test_date_du_jour_acceptee_si_parametre(parametres_controle):
    accepte = replace(parametres_controle, ordonnance_du_jour_acceptee=True)
    assert controler(faits(date_ordonnance=ACTE), accepte).conforme is True


def test_date_posterieure_acceptee_si_regularisation_admise(parametres_controle):
    admise = replace(parametres_controle, regularisation_posterieure_acceptee=True)
    assert controler(faits(date_ordonnance=APRES), admise).conforme is True


def test_date_posterieure_refusee_par_defaut(parametres_controle):
    assert controler(faits(date_ordonnance=APRES), parametres_controle).non_conformites == (
        NC.DATE_POSTERIEURE_A_L_ACTE,
    )


def test_toutes_ensemble_dans_l_ordre_de_l_enum(parametres_controle):
    resultat = controler(
        faits(
            mention_a_domicile=False,
            libelle_conforme=False,
            patient_identifie=False,
            prescripteur_identifie=False,
            date_ordonnance=APRES,
            signature_presente=False,
            zone_ald=ZoneALD.ALD,
        ),
        parametres_controle,
    )
    assert resultat.non_conformites == (
        NC.SIGNATURE_ABSENTE,
        NC.DATE_POSTERIEURE_A_L_ACTE,
        NC.PRESCRIPTEUR_NON_IDENTIFIE,
        NC.PATIENT_NON_IDENTIFIE,
        NC.LIBELLE_ABSENT_OU_INEXACT,
        NC.MENTION_A_DOMICILE_ABSENTE,
    )
    assert resultat.question_ald is True  # listée avec le reste, mais à part


def test_toutes_ensemble_avec_date_absente(parametres_controle):
    resultat = controler(
        faits(signature_presente=False, date_ordonnance=None, libelle_conforme=False),
        parametres_controle,
    )
    assert resultat.non_conformites == (
        NC.SIGNATURE_ABSENTE,
        NC.DATE_ABSENTE,
        NC.LIBELLE_ABSENT_OU_INEXACT,
    )


# --- Règle 4 : « à domicile » seulement pour l'acte porteur ----------------------------


def test_mention_non_exigee_quand_un_autre_acte_porte_le_deplacement(parametres_controle):
    resultat = controler(
        faits(mention_a_domicile=False, mention_a_domicile_exigee=False), parametres_controle
    )
    assert NC.MENTION_A_DOMICILE_ABSENTE not in resultat.non_conformites
    assert resultat.conforme is True


def test_mention_exigee_calculee_avec_le_porteur_du_deplacement(parametres_controle):
    """Visite à deux actes : l'un a la mention, il porte le déplacement ; l'autre n'est
    pas contrôlé sur la mention. Sans aucune mention, le porteur la doit."""
    avec = choisir_acte_porteur(
        [ActeDeVisite("a1", True, False, 1), ActeDeVisite("a2", True, True, 2)]
    )
    assert avec.identifiant == "a2" and avec.mention_a_demander is False
    exigee_a1 = avec.mention_a_demander and avec.identifiant == "a1"
    assert controler(
        faits(mention_a_domicile=False, mention_a_domicile_exigee=exigee_a1), parametres_controle
    ).conforme

    sans = choisir_acte_porteur(
        [ActeDeVisite("a1", True, False, 1), ActeDeVisite("a2", True, False, 2)]
    )
    exigee_a1 = sans.mention_a_demander and sans.identifiant == "a1"
    exigee_a2 = sans.mention_a_demander and sans.identifiant == "a2"
    assert controler(
        faits(mention_a_domicile=False, mention_a_domicile_exigee=exigee_a1), parametres_controle
    ).non_conformites == (NC.MENTION_A_DOMICILE_ABSENTE,)
    assert controler(
        faits(mention_a_domicile=False, mention_a_domicile_exigee=exigee_a2), parametres_controle
    ).conforme


# --- Règle 3 : tableau de concordance ALD ---------------------------------------------


@pytest.mark.parametrize(
    ("zone", "ald_patient", "question"),
    [
        (ZoneALD.ALD, OUI, False),
        (ZoneALD.ALD, NON, True),
        (ZoneALD.ALD, INCONNUE, True),
        (ZoneALD.HORS_ALD, OUI, True),
        (ZoneALD.HORS_ALD, NON, False),
        (ZoneALD.HORS_ALD, INCONNUE, True),
    ],
)
def test_tableau_ald(parametres_controle, zone, ald_patient, question):
    resultat = controler(faits(zone_ald=zone, ald_patient=ald_patient), parametres_controle)
    assert resultat.question_ald is question
    assert resultat.ald_patient_deduite is None
    # La question ALD seule ne rend pas l'ordonnance non conforme.
    assert resultat.conforme is True
    assert resultat.etat_base is EtatBase.ORDONNANCE_CONFORME


def test_question_ald_seule_laisse_l_acte_en_attente_dans_les_circuits(parametres_controle):
    resultat = controler(faits(zone_ald=ZoneALD.ALD, ald_patient=NON), parametres_controle)
    circuit = determiner_circuit(
        FaitsActe(
            mode_facturation_lieu=ModeFacturationLieu.ASSURANCE_MALADIE,
            vitale_ou_attestation=True,
            etat_base=resultat.etat_base,
            zone_ald_ordonnance=ZoneALD.ALD,
            ald_patient=NON,
        )
    )
    assert circuit.circuit is Circuit.E


@pytest.mark.parametrize(
    ("zone", "deduite", "circuit"),
    [(ZoneALD.ALD, OUI, Circuit.C), (ZoneALD.HORS_ALD, NON, Circuit.D)],
)
def test_ald_inconnue_suit_l_ordonnance_si_parametre(parametres_controle, zone, deduite, circuit):
    suit = replace(parametres_controle, ald_inconnue_suit_ordonnance=True)
    resultat = controler(faits(zone_ald=zone, ald_patient=INCONNUE), suit)
    assert resultat.question_ald is False
    assert resultat.ald_patient_deduite is deduite
    assert resultat.conforme is True
    assert (
        determiner_circuit(
            FaitsActe(
                mode_facturation_lieu=ModeFacturationLieu.ASSURANCE_MALADIE,
                vitale_ou_attestation=True,
                etat_base=resultat.etat_base,
                zone_ald_ordonnance=zone,
                ald_patient=resultat.ald_patient_deduite,
            )
        ).circuit
        is circuit
    )


@pytest.mark.parametrize(("zone", "ald_patient"), [(ZoneALD.ALD, NON), (ZoneALD.HORS_ALD, OUI)])
def test_parametre_ald_inconnue_sans_effet_sur_une_fiche_connue(parametres_controle, zone, ald_patient):
    suit = replace(parametres_controle, ald_inconnue_suit_ordonnance=True)
    resultat = controler(faits(zone_ald=zone, ald_patient=ald_patient), suit)
    assert resultat.question_ald is True
    assert resultat.ald_patient_deduite is None


# --- Décision D102 : établissement qui paie lui-même, zone ALD facultative -------------
#
# ``ald_exigee`` se calcule avec ``regles.circuits.ald_et_prescripteur_exiges``.


@pytest.mark.parametrize(
    ("mode", "zone", "ald_patient", "question"),
    [
        # L'établissement paie lui-même : jamais de question ALD, zone renseignée ou non.
        (ModeFacturationLieu.ETABLISSEMENT_PAR_PATIENT, None, INCONNUE, False),
        (ModeFacturationLieu.ETABLISSEMENT_PAR_PATIENT, ZoneALD.ALD, NON, False),
        (ModeFacturationLieu.ETABLISSEMENT_MENSUEL, None, OUI, False),
        (ModeFacturationLieu.ETABLISSEMENT_MENSUEL, ZoneALD.HORS_ALD, INCONNUE, False),
        # Assurance Maladie (établissement ou domicile) : tableau de concordance inchangé.
        (ModeFacturationLieu.ASSURANCE_MALADIE, ZoneALD.ALD, NON, True),
        (ModeFacturationLieu.ASSURANCE_MALADIE, ZoneALD.HORS_ALD, INCONNUE, True),
        (ModeFacturationLieu.ASSURANCE_MALADIE, ZoneALD.HORS_ALD, NON, False),
        (ModeFacturationLieu.ASSURANCE_MALADIE, ZoneALD.ALD, OUI, False),
    ],
)
def test_d102_question_ald_selon_le_mode_du_lieu(parametres_controle, mode, zone, ald_patient,
                                                 question):
    from regles.circuits import ald_et_prescripteur_exiges

    resultat = controler(
        faits(zone_ald=zone, ald_patient=ald_patient,
              ald_exigee=ald_et_prescripteur_exiges(mode)),
        parametres_controle,
    )
    assert resultat.question_ald is question
    assert resultat.conforme is True
    assert resultat.ald_patient_deduite is None


def test_d102_ald_inconnue_suit_ordonnance_sans_effet_quand_l_etablissement_paie(
        parametres_controle):
    suit = replace(parametres_controle, ald_inconnue_suit_ordonnance=True)
    resultat = controler(faits(zone_ald=ZoneALD.ALD, ald_patient=INCONNUE, ald_exigee=False),
                         suit)
    assert resultat.question_ald is False and resultat.ald_patient_deduite is None


def test_d102_les_autres_defauts_restent_controles(parametres_controle):
    resultat = controler(faits(zone_ald=None, ald_exigee=False, signature_presente=False),
                         parametres_controle)
    assert resultat.non_conformites == (NC.SIGNATURE_ABSENTE,)
    assert resultat.question_ald is False


def test_d102_zone_vide_refusee_quand_l_ald_compte():
    with pytest.raises(TypeError):
        faits(zone_ald=None)
    with pytest.raises(TypeError):
        faits(zone_ald=None, ald_exigee=True)


# --- Décision D115 : à domicile, la mention est exigée pour chacun ----------------------


@pytest.mark.parametrize(
    ("domicile", "exigee_a1", "exigee_a2"),
    [pytest.param(True, True, True, id="domicile-chacun"),
     pytest.param(False, True, False, id="etablissement-un-seul")],
)
def test_d115_mention_exigee_pour_chacun_a_domicile(parametres_controle, domicile, exigee_a1,
                                                    exigee_a2):
    choix = choisir_acte_porteur(
        [ActeDeVisite("a1", True, False, 1), ActeDeVisite("a2", True, False, 2)],
        domicile=domicile,
    )
    assert ("a1" in choix.mention_demandee_pour, "a2" in choix.mention_demandee_pour) == (
        exigee_a1, exigee_a2)
    for identifiant, exigee in (("a1", exigee_a1), ("a2", exigee_a2)):
        resultat = controler(
            faits(mention_a_domicile=False,
                  mention_a_domicile_exigee=identifiant in choix.mention_demandee_pour),
            parametres_controle,
        )
        assert (NC.MENTION_A_DOMICILE_ABSENTE in resultat.non_conformites) is exigee


# --- Ordonnance reçue avant la visite ---------------------------------------------------


@pytest.mark.parametrize("date_ordonnance", [AVANT, ACTE, APRES])
def test_controle_avant_la_visite_sans_date_relative(parametres_controle, date_ordonnance):
    stricts = replace(parametres_controle, ordonnance_du_jour_acceptee=False)
    resultat = controler(faits(date_acte=None, date_ordonnance=date_ordonnance), stricts)
    assert resultat.conforme is True


def test_controle_avant_la_visite_trouve_les_autres_defauts(parametres_controle):
    resultat = controler(
        faits(date_acte=None, date_ordonnance=None, signature_presente=False), parametres_controle
    )
    assert resultat.non_conformites == (NC.SIGNATURE_ABSENTE, NC.DATE_ABSENTE)


# --- Libellés, types, immutabilité -----------------------------------------------------


def test_chaque_non_conformite_a_un_libelle_francais_distinct():
    libelles = [libelle(nc) for nc in NonConformite]
    assert all(isinstance(t, str) and t.strip() for t in libelles)
    assert len(set(libelles)) == len(libelles)
    assert libelle(NC.MENTION_A_DOMICILE_ABSENTE) == "mention « à domicile » absente"
    assert libelle(NC.SIGNATURE_ABSENTE) == "signature du prescripteur absente"


@pytest.mark.parametrize(
    "changements",
    [
        {"signature_presente": 1},
        {"date_ordonnance": "2026-03-02"},
        {"date_acte": "2026-03-10"},
        {"zone_ald": "ald"},
        {"ald_patient": "oui"},
        {"mention_a_domicile_exigee": None},
        {"ald_exigee": 0},
        {"zone_ald": "ald", "ald_exigee": False},
    ],
)
def test_faits_mal_types_refuses(changements):
    with pytest.raises(TypeError):
        faits(**changements)


def test_parametres_mal_types_refuses():
    with pytest.raises(TypeError):
        ParametresControle(
            ordonnance_du_jour_acceptee="oui",
            regularisation_posterieure_acceptee=False,
            ald_inconnue_suit_ordonnance=False,
        )


def test_resultat_gele(parametres_controle):
    resultat = controler(faits(), parametres_controle)
    with pytest.raises(FrozenInstanceError):
        resultat.conforme = False


# --- Pureté -------------------------------------------------------------------------------


@pytest.mark.parametrize("nom", ["ordonnances.py", "demandes_medecin.py"])
def test_modules_du_lot_5_purs(nom):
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
