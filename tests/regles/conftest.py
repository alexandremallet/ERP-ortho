"""Valeurs d'exemple du brief (§4, §7, §12 lot 2) : elles ne vivent qu'ici.

Grille 2026 : tarifs FNO au 23 février 2026. Grille 2025 : grille fictive d'avant,
lettre-clé à 2,50 € (valeur de la feuille de calcul existante, brief §4), pour tester
qu'un acte passé garde son ancien tarif.
"""

from datetime import date
from decimal import Decimal

import pytest

from regles.demandes_medecin import CanalMedecin, DelaisMedecin, ModeLibelle, ModeleCourrier
from regles.ordonnances import NonConformite, ParametresControle
from regles.rapprochement import ParametresRapprochement
from regles.relances import CalendrierRelance, Canal, CodeEtape, EtapeCalendrier
from regles.tarifs import GrilleTarifaire, PartsActe

BILAN_INITIAL = Decimal("33.99")
BILAN_RENOUVELLEMENT = Decimal("23.79")


def _grille(date_effet: date, valeur_lettre_cle_amo: str) -> GrilleTarifaire:
    return GrilleTarifaire(
        date_effet=date_effet,
        valeur_lettre_cle_amo=Decimal(valeur_lettre_cle_amo),
        ifd=Decimal("2.50"),
        ifn=Decimal("4.00"),
        ifs=Decimal("4.00"),
        tarif_km=Decimal("0.38"),
        abattement_km=Decimal("4"),
        taux_part_obligatoire=Decimal("0.60"),
        taux_part_obligatoire_indemnites=Decimal("0.60"),
        coefficients_ifn=frozenset({Decimal("15.6"), Decimal("15.7")}),
        duree_ifs_jours=35,
    )


@pytest.fixture
def grille_2026() -> GrilleTarifaire:
    return _grille(date(2026, 2, 23), "2.60")


@pytest.fixture
def grille_2025() -> GrilleTarifaire:
    return _grille(date(2025, 1, 1), "2.50")


@pytest.fixture
def coefficient_bilan() -> Decimal:
    return BILAN_INITIAL


@pytest.fixture
def coefficient_renouvellement() -> Decimal:
    return BILAN_RENOUVELLEMENT


@pytest.fixture
def parts_fno_bilan() -> PartsActe:
    """Parts publiées par la grille FNO pour le bilan 33,99 : 88,37 = 53,02 + 35,35."""
    return PartsActe(
        tarif=Decimal("88.37"),
        part_obligatoire=Decimal("53.02"),
        ticket_moderateur=Decimal("35.35"),
    )


# --- Lot 4 : relances et rapprochement (brief §7 « Calendrier de relance »,
# « Règles de relance », « Rapprochement ») ------------------------------------------


ETAPES_DU_BRIEF = (
    EtapeCalendrier(CodeEtape.RELANCE_1, 30, (Canal.EMAIL, Canal.SMS), "courtois"),
    EtapeCalendrier(CodeEtape.RELANCE_2, 45, (Canal.EMAIL, Canal.SMS), "ferme"),
    EtapeCalendrier(CodeEtape.RELANCE_3, 60, (Canal.COURRIER_SIMPLE, Canal.TACHE_APPEL)),
    EtapeCalendrier(CodeEtape.MISE_EN_DEMEURE, 75, (Canal.RECOMMANDE_AR, Canal.EMAIL)),
    EtapeCalendrier(CodeEtape.FIN_AMIABLE, 90, (Canal.TACHE_DECISION,)),
)


@pytest.fixture
def calendrier_relance() -> CalendrierRelance:
    """Calendrier du brief (§7) avec les décisions de l'utilisatrice (Q9).

    Étapes J+30, J+45, J+60, J+75, J+90 ; échéance à 30 jours, mise en demeure à
    15 jours, seuil de 8,32 € (coût Pingen d'un recommandé avec avis de réception, §7
    règle 5). Décisions Q9 : 10 jours calendaires au moins entre deux relances, aucun
    envoi le dimanche ; sous le seuil, on continue sans fin par les seules voies
    gratuites (e-mail, tâche d'appel ; SMS, courrier et recommandé sont payants) ;
    rappels sans fin une fois le calendrier épuisé. La prescription n'arrête plus les
    relances (``alerte_prescription`` n'est plus appelée par défaut).
    """
    return CalendrierRelance(
        echeance_jours=30,
        etapes=ETAPES_DU_BRIEF,
        delai_mise_en_demeure_jours=15,
        seuil_mise_en_demeure=Decimal("8.32"),
        ecart_minimal_jours=10,  # décision Q9 : 10 jours calendaires
        jours_sans_envoi=frozenset({6}),  # décision Q9 : pas d'envoi le dimanche
        canaux_gratuits=frozenset({Canal.EMAIL, Canal.TACHE_APPEL}),  # décision Q9
        rappel_periode_jours=30,  # DÉCISION PROVISOIRE : période non donnée par l'utilisatrice
        rappel_canaux=(Canal.EMAIL,),
    )


@pytest.fixture
def calendrier_relance_brief() -> CalendrierRelance:
    """Calendrier du brief seul, nouveaux paramètres à leur valeur par défaut : c'est le
    comportement d'avant les décisions Q9, que les applications obtiennent tant qu'elles
    ne passent pas les nouveaux paramètres. Écart minimal de 7 jours : ancienne valeur
    de test, absente du brief."""
    return CalendrierRelance(
        echeance_jours=30,
        etapes=ETAPES_DU_BRIEF,
        delai_mise_en_demeure_jours=15,
        seuil_mise_en_demeure=Decimal("8.32"),
        ecart_minimal_jours=7,
    )


@pytest.fixture
def parametres_rapprochement() -> ParametresRapprochement:
    """Motifs de libellé d'un virement de l'Assurance Maladie : valeurs de test."""
    return ParametresRapprochement(
        motifs_cpam=("CPAM", "C.P.A.M.", "ASSURANCE MALADIE"),
        max_creances_combinaison=40,
    )


# --- Lot 5 : ordonnances et demandes au médecin (brief §6.3, §7 « Contrôle des
# ordonnances », annexe G, §14) ------------------------------------------------------


@pytest.fixture
def parametres_controle() -> ParametresControle:
    """Valeurs prudentes en attendant les réponses de la CPAM (§14)."""
    return ParametresControle(
        ordonnance_du_jour_acceptee=True,  # DÉCISION PROVISOIRE : à confirmer avec la CPAM (§7 règle 2, §14)
        regularisation_posterieure_acceptee=False,  # DÉCISION PROVISOIRE : l'acte reste en attente (§6.3, §14)
        ald_inconnue_suit_ordonnance=False,  # DÉCISION PROVISOIRE : la question est posée au médecin (§14)
    )


@pytest.fixture
def modele_courrier() -> ModeleCourrier:
    """Modèle d'exemple calqué sur l'annexe G du brief ; les textes définitifs partiront
    des messages actuels (§14, pièces à joindre)."""
    return ModeleCourrier(
        objet="Bilans orthophoniques : demande d'ordonnances et de précisions",
        objet_adeli_seul="Demande de votre numéro ADELI",
        appel="Docteur,",
        introduction_actes_realises=(
            "À la demande de {etablissement}, j'ai réalisé les bilans orthophoniques "
            "ci-dessous. Ces actes ont déjà été effectués, dans l'intérêt immédiat et "
            "unique de chaque patient."
        ),
        phrase_regularisation=(
            "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
            "patient concerné une ordonnance de régularisation, datée du jour où vous la "
            "rédigez ?"
        ),
        introduction_actes_a_venir=(
            "À la demande de {etablissement}, je dois réaliser les bilans orthophoniques "
            "ci-dessous."
        ),
        # Décision D114 : bilan pas encore fait, « une ordonnance de régularisation » aussi.
        phrase_nouvelle_ordonnance=(
            "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
            "patient concerné une ordonnance de régularisation ?"
        ),
        gabarit_identite="{patient}, né(e) le {date_naissance}",
        gabarit_identite_sans_naissance="{patient}",
        gabarit_acte_realise="bilan réalisé le {date_acte}",
        gabarit_acte_a_venir="bilan à réaliser",
        gabarit_ordonnance_initiale="ordonnance du {date_ordonnance}",
        gabarit_sans_ordonnance="sans ordonnance",
        gabarit_defauts="Constaté : {defauts}.",
        gabarit_corrections="À porter sur l'ordonnance : {corrections}.",
        question_ald="Question : ce soin est-il en rapport avec une ALD ?",
        demande_adeli="Pourriez-vous aussi me communiquer votre numéro ADELI ?",
        demande_adeli_seule="Pourriez-vous me communiquer votre numéro ADELI ?",
        gabarit_reponse="Vous pouvez me répondre par {canal}, en rappelant les noms des patients.",
        remerciements="Avec mes remerciements,",
        gabarit_signature="{signature}",
        gabarit_les_deux="{libelle_ngap} : {intitule}",
        corrections=(
            (NonConformite.SIGNATURE_ABSENTE, "votre signature"),
            (NonConformite.DATE_ABSENTE, "la date de rédaction"),
            (NonConformite.PRESCRIPTEUR_NON_IDENTIFIE, "votre identification (nom, RPPS ou ADELI)"),
            (NonConformite.PATIENT_NON_IDENTIFIE, "l'identité du patient"),
            (NonConformite.LIBELLE_ABSENT_OU_INEXACT, "l'intitulé {intitule}"),
            (NonConformite.MENTION_A_DOMICILE_ABSENTE, "la mention « à domicile »"),
        ),
        libelle_ngap="Bilan orthophonique avec rééducation si nécessaire",
        mode_libelle=ModeLibelle.INTITULE_ACTE,  # DÉCISION PROVISOIRE : libellé à valider avec la CPAM (§14)
        format_date="%d/%m/%Y",
        separateur_liste=", ",
        dernier_separateur=" et ",
    )


@pytest.fixture
def delais_medecin() -> DelaisMedecin:
    # DÉCISION PROVISOIRE : délais à confirmer (§14 « Délais d'attente du médecin ») ;
    # valeurs de test, absentes du brief.
    return DelaisMedecin(relance_jours=10, bascule_jours=30)


@pytest.fixture
def ordre_canaux_medecin() -> tuple[CanalMedecin, ...]:
    # DÉCISION PROVISOIRE : Apicrypt avant l'e-mail, comme proposé au §6.3 (question §14).
    return (CanalMedecin.APICRYPT, CanalMedecin.EMAIL)
