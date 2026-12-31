"""Demande au médecin (brief §6.3, §7 contrôle des ordonnances règle 5, §12 lot 5,
annexe G, §14). Patients fictifs, dates fixes, aucun envoi."""

import re
from dataclasses import FrozenInstanceError, replace
from datetime import date, timedelta

import pytest

from regles.circuits import ALDPatient, ZoneALD
from regles.demandes_medecin import (
    NON_CONFORMITES_NON_DEMANDABLES,
    ActionDemande,
    CanalMedecin,
    Courrier,
    DelaisMedecin,
    FaitsDemande,
    ModeleInvalide,
    ModeLibelle,
    PointPatient,
    RienADemander,
    StatutDemande,
    a_demander,
    choisir_canal,
    composer_courrier,
    libelle_demande,
    regrouper_par_medecin,
    suivi,
)
from regles.ordonnances import FaitsOrdonnance, NonConformite, controler

NC = NonConformite
INTITULE = "Bilan des fonctions oro-myo-faciales et de l'oralité"
ACTE = date(2026, 3, 10)
ORDO = date(2026, 3, 2)
ETABLISSEMENT = "l'EHPAD Les Tilleuls Fictifs"
CANAL = "Apicrypt"
SIGNATURE = "Orthophoniste Fictive"
REGULARISATION = "datée du jour où vous la rédigez"
DATE_TEXTE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b")


def point(reference="DUPONTEL Jeanne", **changements) -> PointPatient:
    base = PointPatient(
        reference_patient=reference,
        date_naissance=date(1936, 5, 4),
        date_acte=ACTE,
        date_ordonnance_initiale=ORDO,
        intitule_acte=INTITULE,
        non_conformites=(NC.SIGNATURE_ABSENTE,),
        question_ald=False,
    )
    return replace(base, **changements)


def composer(modele, points, *, adeli_manquant=False, etablissements=(ETABLISSEMENT,)):
    return composer_courrier(
        etablissements=etablissements,
        points=tuple(points),
        adeli_manquant=adeli_manquant,
        canal_reponse=CANAL,
        modele=modele,
        signature=SIGNATURE,
    )


def ligne_de(corps: str, reference: str) -> str:
    lignes = [ligne for ligne in corps.splitlines() if ligne.startswith(f"- {reference}")]
    assert len(lignes) == 1, lignes
    return lignes[0]


def ordonnance(**changements) -> FaitsOrdonnance:
    base = FaitsOrdonnance(
        signature_presente=True,
        date_ordonnance=ORDO,
        date_acte=ACTE,
        prescripteur_identifie=True,
        patient_identifie=True,
        libelle_conforme=True,
        zone_ald=ZoneALD.HORS_ALD,
        ald_patient=ALDPatient.NON,
        mention_a_domicile=True,
        mention_a_domicile_exigee=False,
    )
    return replace(base, **changements)


# --- Critère du lot 5 (§12) ---------------------------------------------------------------


@pytest.fixture
def trois_patients(parametres_controle):
    """Trois patients du même médecin : signature, « à domicile », ALD en défaut."""
    cas = [
        ("MARTINOT Paul", date(1940, 1, 15), ordonnance(signature_presente=False)),
        (
            "BERNARDIN Lucie",
            date(1938, 7, 2),
            ordonnance(mention_a_domicile=False, mention_a_domicile_exigee=True),
        ),
        ("AUBRAC Henri", date(1931, 11, 30), ordonnance(zone_ald=ZoneALD.ALD)),
    ]
    elements = []
    for reference, naissance, faits in cas:
        resultat = controler(faits, parametres_controle)
        elements.append(
            (
                "medecin-1",
                PointPatient(
                    reference_patient=reference,
                    date_naissance=naissance,
                    date_acte=faits.date_acte,
                    date_ordonnance_initiale=faits.date_ordonnance,
                    intitule_acte=INTITULE,
                    non_conformites=resultat.non_conformites,
                    question_ald=resultat.question_ald,
                ),
            )
        )
    # Un patient d'un autre médecin ne doit pas apparaître dans le courrier.
    elements.insert(1, ("medecin-2", point("ZOLA Émile")))
    return elements


def test_lot5_un_seul_courrier_pour_les_trois_patients(modele_courrier, trois_patients):
    groupes = regrouper_par_medecin(trois_patients)
    assert set(groupes) == {"medecin-1", "medecin-2"}
    assert len(groupes["medecin-1"]) == 3

    courrier = composer(modele_courrier, groupes["medecin-1"])
    assert isinstance(courrier, Courrier)
    assert courrier.patients == ("AUBRAC Henri", "BERNARDIN Lucie", "MARTINOT Paul")
    corps = courrier.corps
    assert "ZOLA" not in corps

    assert "signature du prescripteur absente" in ligne_de(corps, "MARTINOT Paul")
    assert "votre signature" in ligne_de(corps, "MARTINOT Paul")
    assert "la mention « à domicile »" in ligne_de(corps, "BERNARDIN Lucie")
    assert modele_courrier.question_ald in ligne_de(corps, "AUBRAC Henri")
    # La question ALD seule ne demande pas de nouvelle ordonnance pour ce patient.
    assert "À porter" not in ligne_de(corps, "AUBRAC Henri")
    # Patients triés par nom.
    assert corps.index("AUBRAC") < corps.index("BERNARDIN") < corps.index("MARTINOT")

    # Demande de régularisation, à la demande de l'établissement, intérêt du patient.
    assert REGULARISATION in corps
    assert corps.count(REGULARISATION) == 1
    assert f"À la demande de {ETABLISSEMENT}" in corps
    assert "dans l'intérêt immédiat et unique de chaque patient" in corps
    assert "bilan réalisé le 10/03/2026" in ligne_de(corps, "MARTINOT Paul")
    assert "ordonnance du 02/03/2026" in ligne_de(corps, "MARTINOT Paul")


def test_lot5_aucune_date_imposee_a_la_nouvelle_ordonnance(modele_courrier, trois_patients):
    points = regrouper_par_medecin(trois_patients)["medecin-1"]
    corps = composer(modele_courrier, points, adeli_manquant=True).corps
    fournies = {d.strftime("%d/%m/%Y") for p in points for d in (p.date_naissance, p.date_acte, p.date_ordonnance_initiale)}
    assert set(DATE_TEXTE.findall(corps)) <= fournies
    # Aucune formule ne fixe la date de la nouvelle ordonnance à autre chose que sa rédaction.
    for interdit in ("datée du 1", "datée du 0", "datée du 2", "datée du 3", "antidat", "datée d'avant", "antérieure à l'acte"):
        assert interdit not in corps
    # Chaque « datée » du corps est la formule de régularisation.
    assert corps.count("datée") == corps.count(REGULARISATION)


D89_A_VENIR = (
    "Je vais réaliser {etablissement} dans les prochains jours les bilans orthophoniques "
    "ci-dessous."
)
D89_REALISES = (
    "J'ai réalisé {etablissement} les bilans orthophoniques ci-dessous. Ces actes ont "
    "déjà été effectués, dans l'intérêt immédiat et unique de chaque patient."
)


def test_d89_bilan_pas_encore_fait_aucune_date_imposee(modele_courrier):
    """Décision D89 (patients vus chez eux) : « Je vais réaliser à domicile dans les
    prochains jours… ». La règle sans exception tient aussi pour ce texte : aucune date
    imposée au médecin, rien ne dit que le bilan à venir est déjà fait."""
    modele = replace(modele_courrier, introduction_actes_a_venir=D89_A_VENIR,
                     introduction_actes_realises=D89_REALISES)
    a_venir = point("ARNOUX Berthe", date_acte=None,
                    non_conformites=(NC.MENTION_A_DOMICILE_ABSENTE, NC.SIGNATURE_ABSENTE))
    corps = composer(modele, [a_venir], adeli_manquant=True,
                     etablissements=("à domicile",)).corps
    assert ("Je vais réaliser à domicile dans les prochains jours les bilans "
            "orthophoniques ci-dessous.") in corps
    assert modele.phrase_nouvelle_ordonnance in corps
    assert "déjà" not in corps and "réalisé le" not in corps
    assert "la mention « à domicile »" in ligne_de(corps, "ARNOUX Berthe")
    fournies = {d.strftime("%d/%m/%Y") for d in (a_venir.date_naissance,
                                                 a_venir.date_ordonnance_initiale)}
    assert set(DATE_TEXTE.findall(corps)) <= fournies
    for interdit in ("datée du 1", "datée du 0", "datée du 2", "datée du 3", "antidat",
                     "datée d'avant", "antérieure à l'acte"):
        assert interdit not in corps

    # Courrier mêlant un bilan fait et un bilan à venir : chaque texte à sa place.
    fait = point("BARRAL Odette")
    corps = composer(modele, [fait, a_venir], etablissements=("à domicile",)).corps
    assert corps.index("J'ai réalisé à domicile") < corps.index("Je vais réaliser à domicile")
    assert corps.count(REGULARISATION) == 1 and corps.count("datée") == 1


D114_A_VENIR = "pourriez-vous établir pour chaque patient concerné une ordonnance de régularisation ?"


def test_d114_bilan_pas_encore_fait_ordonnance_de_regularisation(modele_courrier):
    """Décision D114 : bilan pas encore fait, le courrier demande « une ordonnance de
    régularisation » (et plus « une nouvelle ordonnance »), sans aucune date imposée ; le
    courrier du bilan déjà fait garde sa phrase « datée du jour où vous la rédigez »."""
    assert D114_A_VENIR in modele_courrier.phrase_nouvelle_ordonnance
    a_venir = point("ARNOUX Berthe", date_acte=None)
    corps = composer(modele_courrier, [a_venir], adeli_manquant=True).corps
    assert D114_A_VENIR in corps
    assert "nouvelle ordonnance" not in corps
    assert "datée" not in corps and "déjà" not in corps and "réalisé le" not in corps
    fournies = {d.strftime("%d/%m/%Y") for d in (a_venir.date_naissance,
                                                 a_venir.date_ordonnance_initiale)}
    assert set(DATE_TEXTE.findall(corps)) <= fournies

    # Bilan fait et bilan à venir dans le même courrier : chaque demande à sa place, une
    # seule formule de date, celle du jour de rédaction.
    corps = composer(modele_courrier, [point("BARRAL Odette"), a_venir]).corps
    assert corps.count(modele_courrier.phrase_regularisation) == 1
    assert corps.count(modele_courrier.phrase_nouvelle_ordonnance) == 1
    assert corps.index(modele_courrier.phrase_regularisation) < corps.index(D114_A_VENIR)
    assert corps.count("datée") == corps.count(REGULARISATION) == 1


def test_lot5_mention_non_demandee_si_un_autre_acte_porte_le_deplacement(
    modele_courrier, parametres_controle
):
    faits = ordonnance(signature_presente=False, mention_a_domicile=False, mention_a_domicile_exigee=False)
    resultat = controler(faits, parametres_controle)
    assert NC.MENTION_A_DOMICILE_ABSENTE not in resultat.non_conformites
    courrier = composer(modele_courrier, [point(non_conformites=resultat.non_conformites)])
    assert "à domicile" not in courrier.corps


def test_le_modele_refuse_une_date_dans_la_phrase_de_regularisation(modele_courrier):
    with pytest.raises(ModeleInvalide):
        replace(modele_courrier, phrase_regularisation="Merci de la dater du {date_acte}.")
    with pytest.raises(ModeleInvalide):
        replace(modele_courrier, phrase_nouvelle_ordonnance="Datée du {date_ordonnance}.")


@pytest.mark.parametrize("non_conformite", sorted(NON_CONFORMITES_NON_DEMANDABLES, key=lambda nc: nc.value))
def test_le_modele_refuse_une_correction_de_date_relative(modele_courrier, non_conformite):
    with pytest.raises(ModeleInvalide):
        replace(
            modele_courrier,
            corrections=modele_courrier.corrections + ((non_conformite, "une date antérieure"),),
        )


@pytest.mark.parametrize("non_conformite", sorted(NON_CONFORMITES_NON_DEMANDABLES, key=lambda nc: nc.value))
def test_defaut_de_date_relative_jamais_demande(modele_courrier, non_conformite):
    seul = point(non_conformites=(non_conformite,))
    assert a_demander(seul) is False
    with pytest.raises(RienADemander):
        composer(modele_courrier, [seul])
    avec_signature = point(non_conformites=(NC.SIGNATURE_ABSENTE, non_conformite))
    corps = composer(modele_courrier, [avec_signature]).corps
    assert "datée après" not in corps and "datée du jour de l'acte" not in corps
    assert "votre signature" in corps


# --- Contenu des blocs -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "attendu"),
    [
        (ModeLibelle.INTITULE_ACTE, f"« {INTITULE} »"),
        (ModeLibelle.LIBELLE_NGAP, "« Bilan orthophonique avec rééducation si nécessaire »"),
        (
            ModeLibelle.LES_DEUX,
            f"« Bilan orthophonique avec rééducation si nécessaire : {INTITULE} »",
        ),
    ],
)
def test_libelle_demande_selon_le_mode(modele_courrier, mode, attendu):
    modele = replace(modele_courrier, mode_libelle=mode)
    assert libelle_demande(INTITULE, modele) == attendu
    corps = composer(modele, [point(non_conformites=(NC.LIBELLE_ABSENT_OU_INEXACT,))]).corps
    assert f"l'intitulé {attendu}" in corps


def test_mode_ngap_sans_libelle_ngap_refuse(modele_courrier):
    with pytest.raises(ModeleInvalide):
        replace(modele_courrier, mode_libelle=ModeLibelle.LIBELLE_NGAP, libelle_ngap=" ")


def test_intitule_non_cite_sans_defaut_de_libelle(modele_courrier):
    corps = composer(modele_courrier, [point()]).corps
    assert INTITULE not in corps


def test_ordonnance_absente_demande_l_intitule(modele_courrier):
    corps = composer(
        modele_courrier,
        [point(ordonnance_absente=True, date_ordonnance_initiale=None, non_conformites=())],
    ).corps
    ligne = ligne_de(corps, "DUPONTEL Jeanne")
    assert "sans ordonnance" in ligne
    assert f"l'intitulé « {INTITULE} »" in ligne
    assert "Constaté" not in ligne
    assert REGULARISATION in corps


def test_sans_ordonnance_initiale_ni_naissance(modele_courrier):
    corps = composer(
        modele_courrier, [point(date_naissance=None, date_ordonnance_initiale=None)]
    ).corps
    ligne = ligne_de(corps, "DUPONTEL Jeanne")
    assert ligne.startswith("- DUPONTEL Jeanne : bilan réalisé le 10/03/2026.")
    assert "ordonnance du" not in ligne and "né(e)" not in ligne


def test_plusieurs_defauts_listes_ensemble(modele_courrier):
    p = point(
        non_conformites=(NC.SIGNATURE_ABSENTE, NC.LIBELLE_ABSENT_OU_INEXACT, NC.MENTION_A_DOMICILE_ABSENTE),
        question_ald=True,
    )
    ligne = ligne_de(composer(modele_courrier, [p]).corps, "DUPONTEL Jeanne")
    assert (
        "Constaté : signature du prescripteur absente, libellé de la prescription absent ou "
        "inexact et mention « à domicile » absente." in ligne
    )
    assert (
        f"À porter sur l'ordonnance : votre signature, l'intitulé « {INTITULE} » et la "
        "mention « à domicile »." in ligne
    )
    assert ligne.endswith(modele_courrier.question_ald)


def test_question_ald_seule_sans_regularisation(modele_courrier):
    corps = composer(modele_courrier, [point(non_conformites=(), question_ald=True)]).corps
    assert REGULARISATION not in corps
    assert modele_courrier.question_ald in corps


def test_ordonnance_controlee_avant_la_visite(modele_courrier):
    """Acte pas encore réalisé : nouvelle ordonnance, sans régularisation (§6.3)."""
    corps = composer(modele_courrier, [point(date_acte=None)]).corps
    assert REGULARISATION not in corps
    assert "déjà été effectués" not in corps
    assert modele_courrier.phrase_nouvelle_ordonnance in corps
    assert "bilan à réaliser" in ligne_de(corps, "DUPONTEL Jeanne")


def test_actes_realises_puis_a_venir(modele_courrier):
    courrier = composer(
        modele_courrier, [point("ALBERT Zoé", date_acte=None), point("ZIMMER Yves")]
    )
    assert courrier.patients == ("ZIMMER Yves", "ALBERT Zoé")
    assert courrier.corps.index(REGULARISATION) < courrier.corps.index("ZIMMER")
    assert courrier.corps.index("ZIMMER") < courrier.corps.index("ALBERT")


def test_tri_par_nom_stable(modele_courrier):
    a = point("MARTIN Anne", date_acte=date(2026, 3, 9))
    b = point("MARTIN Anne", date_acte=date(2026, 3, 11))
    c = point("barre Claire")
    courrier = composer(modele_courrier, [a, b, c])
    assert courrier.patients == ("barre Claire", "MARTIN Anne", "MARTIN Anne")
    assert courrier.corps.index("09/03/2026") < courrier.corps.index("11/03/2026")


def test_plusieurs_etablissements_cites(modele_courrier):
    corps = composer(
        modele_courrier, [point()], etablissements=("l'EHPAD A", "le SMR B", "l'EHPAD A")
    ).corps
    assert "À la demande de l'EHPAD A et le SMR B," in corps


def test_etablissement_requis(modele_courrier):
    with pytest.raises(ValueError):
        composer(modele_courrier, [point()], etablissements=())


# --- ADELI, objet, rien à demander ------------------------------------------------------


def test_adeli_seul(modele_courrier):
    courrier = composer(modele_courrier, [], adeli_manquant=True, etablissements=())
    assert courrier.objet == modele_courrier.objet_adeli_seul
    assert courrier.patients == ()
    assert courrier.corps == "\n\n".join(
        [
            "Docteur,",
            "Pourriez-vous me communiquer votre numéro ADELI ?",
            f"Vous pouvez me répondre par {CANAL}, en rappelant les noms des patients.",
            "Avec mes remerciements,",
            SIGNATURE,
        ]
    )


def test_adeli_ajoute_a_un_courrier_de_corrections(modele_courrier):
    courrier = composer(modele_courrier, [point()], adeli_manquant=True)
    assert courrier.objet == modele_courrier.objet
    assert modele_courrier.demande_adeli in courrier.corps
    assert courrier.corps.index("DUPONTEL") < courrier.corps.index("ADELI ?")


def test_adeli_seul_si_les_points_n_ont_rien_a_demander(modele_courrier):
    courrier = composer(
        modele_courrier, [point(non_conformites=(NC.DATE_POSTERIEURE_A_L_ACTE,))], adeli_manquant=True
    )
    assert courrier.patients == ()
    assert modele_courrier.demande_adeli_seule in courrier.corps


def test_rien_a_demander(modele_courrier):
    with pytest.raises(RienADemander):
        composer(modele_courrier, [], adeli_manquant=False)


def test_objet_sans_nom_de_patient(modele_courrier, trois_patients):
    points = regrouper_par_medecin(trois_patients)["medecin-1"]
    for adeli in (True, False):
        courrier = composer(modele_courrier, points, adeli_manquant=adeli)
        for reference in courrier.patients:
            for morceau in reference.split():
                assert morceau not in courrier.objet


def test_texte_patient_non_interprete(modele_courrier):
    corps = composer(modele_courrier, [point("ACCOLADE {etablissement} Test")]).corps
    assert "- ACCOLADE {etablissement} Test" in corps


# --- Modèle et points invalides ---------------------------------------------------------


@pytest.mark.parametrize(
    "changements",
    [
        {"introduction_actes_realises": "J'ai réalisé les bilans."},  # {etablissement} manquant
        {"gabarit_acte_realise": "bilan réalisé"},  # {date_acte} manquant
        {"gabarit_reponse": "Répondez {canal} {patient}"},  # champ en trop
        {"appel": ""},
        {"objet": "Pour {patient}"},  # jamais de nom de patient dans l'objet
        {"gabarit_identite": "{patient:>10}, {date_naissance}"},
        {"question_ald": "ALD ? {"},
        {"corrections": ()},
        {"mode_libelle": "les_deux"},
        {"format_date": ""},
    ],
)
def test_modele_invalide(modele_courrier, changements):
    with pytest.raises(ModeleInvalide):
        replace(modele_courrier, **changements)


def test_correction_du_libelle_doit_citer_l_intitule(modele_courrier):
    corrections = tuple(
        (nc, "l'intitulé exact" if nc is NC.LIBELLE_ABSENT_OU_INEXACT else texte)
        for nc, texte in modele_courrier.corrections
    )
    with pytest.raises(ModeleInvalide):
        replace(modele_courrier, corrections=corrections)


@pytest.mark.parametrize(
    ("changements", "erreur"),
    [
        ({"reference_patient": " "}, ValueError),
        ({"intitule_acte": ""}, ValueError),
        ({"non_conformites": [NC.SIGNATURE_ABSENTE]}, TypeError),
        ({"non_conformites": (NC.SIGNATURE_ABSENTE, NC.SIGNATURE_ABSENTE)}, ValueError),
        ({"ordonnance_absente": True}, ValueError),  # avec une date d'ordonnance initiale
        ({"date_acte": "2026-03-10"}, TypeError),
        ({"question_ald": 0}, TypeError),
    ],
)
def test_point_invalide(changements, erreur):
    with pytest.raises(erreur):
        point(**changements)


def test_regrouper_conserve_l_ordre_et_refuse_les_intrus():
    a, b, c = point("A A"), point("B B"), point("C C")
    groupes = regrouper_par_medecin([("m2", a), ("m1", b), ("m2", c)])
    assert list(groupes) == ["m2", "m1"]
    assert groupes == {"m2": (a, c), "m1": (b,)}
    with pytest.raises(TypeError):
        regrouper_par_medecin([("m1", "pas un point")])


def test_courrier_gele(modele_courrier):
    courrier = composer(modele_courrier, [point()])
    with pytest.raises(FrozenInstanceError):
        courrier.corps = ""


# --- Canal d'envoi (§6.3 Envoi) ---------------------------------------------------------

A, E, M, P = CanalMedecin.APICRYPT, CanalMedecin.EMAIL, CanalMedecin.MSSANTE, CanalMedecin.COURRIER


@pytest.mark.parametrize(
    ("prefere", "disponibles", "attendu"),
    [
        (E, {A, E}, E),  # préféré joignable
        (P, {A, P}, P),
        (M, {A, E}, A),  # préféré non joignable → ordre par défaut
        (M, {E}, E),
        (None, {A, E}, A),
        (None, {E, P}, E),
        (None, {P}, None),  # courrier postal hors de l'ordre par défaut
        (A, set(), None),  # aucun → annuaire puis tâche d'appel
        (None, set(), None),
    ],
)
def test_choisir_canal(ordre_canaux_medecin, prefere, disponibles, attendu):
    assert (
        choisir_canal(
            canal_prefere=prefere,
            adresses_disponibles=frozenset(disponibles),
            ordre_par_defaut=ordre_canaux_medecin,
        )
        is attendu
    )


def test_ordre_des_canaux_est_un_parametre():
    assert (
        choisir_canal(
            canal_prefere=None,
            adresses_disponibles=frozenset({A, E}),
            ordre_par_defaut=(E, A),
        )
        is E
    )


@pytest.mark.parametrize(
    "arguments",
    [
        {"canal_prefere": "email", "adresses_disponibles": frozenset(), "ordre_par_defaut": ()},
        {"canal_prefere": None, "adresses_disponibles": {A}, "ordre_par_defaut": ()},
        {"canal_prefere": None, "adresses_disponibles": frozenset(), "ordre_par_defaut": [A]},
    ],
)
def test_choisir_canal_refuse_les_mauvais_types(arguments):
    with pytest.raises(TypeError):
        choisir_canal(**arguments)


def test_choisir_canal_refuse_un_ordre_en_double():
    with pytest.raises(ValueError):
        choisir_canal(canal_prefere=None, adresses_disponibles=frozenset(), ordre_par_defaut=(A, A))


# --- Suivi (§6.3 Suivi) -----------------------------------------------------------------

ENVOI = date(2026, 3, 12)


def jour(n: int) -> date:
    return ENVOI + timedelta(days=n)


@pytest.mark.parametrize(
    ("date_relance", "n", "statut", "action", "date_due"),
    [
        (None, 0, StatutDemande.ENVOYEE, ActionDemande.RIEN, jour(10)),
        (None, 9, StatutDemande.ENVOYEE, ActionDemande.RIEN, jour(10)),
        (None, 10, StatutDemande.ENVOYEE, ActionDemande.RELANCER, jour(10)),
        (None, 29, StatutDemande.ENVOYEE, ActionDemande.RELANCER, jour(10)),
        (jour(10), 10, StatutDemande.RELANCEE, ActionDemande.RIEN, jour(30)),
        (jour(10), 29, StatutDemande.RELANCEE, ActionDemande.RIEN, jour(30)),
        (jour(10), 30, StatutDemande.SANS_REPONSE, ActionDemande.PROPOSER_FACTURE_TOTALE, jour(30)),
        (jour(10), 60, StatutDemande.SANS_REPONSE, ActionDemande.PROPOSER_FACTURE_TOTALE, jour(30)),
        (None, 30, StatutDemande.SANS_REPONSE, ActionDemande.PROPOSER_FACTURE_TOTALE, jour(30)),
    ],
)
def test_suivi_avant_apres_chaque_delai(delais_medecin, date_relance, n, statut, action, date_due):
    resultat = suivi(
        FaitsDemande(date_envoi=ENVOI, date_relance=date_relance, reponse_recue=False),
        delais_medecin,
        jour(n),
    )
    assert (resultat.statut, resultat.action, resultat.date_due) == (statut, action, date_due)


def test_suivi_a_envoyer(delais_medecin):
    resultat = suivi(FaitsDemande(None, None, False), delais_medecin, ENVOI)
    assert (resultat.statut, resultat.action) == (StatutDemande.A_ENVOYER, ActionDemande.ENVOYER)


@pytest.mark.parametrize("date_relance", [None, jour(10)])
@pytest.mark.parametrize("n", [5, 31, 365])
def test_suivi_reponse_recue(delais_medecin, date_relance, n):
    resultat = suivi(FaitsDemande(ENVOI, date_relance, True), delais_medecin, jour(n))
    assert (resultat.statut, resultat.action, resultat.date_due) == (
        StatutDemande.ORDONNANCE_RECUE,
        ActionDemande.RIEN,
        None,
    )


def test_suivi_delais_parametres():
    resultat = suivi(FaitsDemande(ENVOI, None, False), DelaisMedecin(3, 5), jour(3))
    assert resultat.action is ActionDemande.RELANCER


@pytest.mark.parametrize(
    ("relance", "bascule", "erreur"),
    [
        (10, 10, ValueError),
        (30, 10, ValueError),
        (0, 10, ValueError),
        (True, 10, TypeError),
        (10, "30", TypeError),
    ],
)
def test_delais_invalides_refuses(relance, bascule, erreur):
    with pytest.raises(erreur):
        DelaisMedecin(relance_jours=relance, bascule_jours=bascule)


@pytest.mark.parametrize(
    ("envoi", "relance", "reponse"),
    [(None, jour(1), False), (ENVOI, jour(-1), False), (None, None, True)],
)
def test_faits_demande_incoherents_refuses(envoi, relance, reponse):
    with pytest.raises(ValueError):
        FaitsDemande(date_envoi=envoi, date_relance=relance, reponse_recue=reponse)


def test_suivi_refuse_un_jour_avant_l_envoi(delais_medecin):
    with pytest.raises(ValueError):
        suivi(FaitsDemande(ENVOI, None, False), delais_medecin, jour(-1))
