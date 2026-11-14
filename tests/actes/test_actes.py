"""Actes, visites, déplacement et circuits (brief §6.4, §7, §12 lot 2) — données fictives."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core import serializers
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    GrilleTarifaire,
    Nomenclature,
    NoteSeance,
    Realisation,
    TarifActe,
    TypeActe,
    Visite,
    ZoneALDOrdonnance,
)
from apps.actes.services import (
    SIGNAL_KM_INCONNU,
    enregistrer_acte,
    faits_de,
    recalculer_visite,
    total_visite,
    visite_pour,
)
from apps.actes.reglages import regler_acces_direct
from apps.referentiels.models import ALD, ModeFacturation
from regles.circuits import ALDPatient, EtatBase, ModeFacturationLieu, ZoneALD

from .conftest import CODE_BILAN, DATE_ACTE, charger_grille_json

pytestmark = pytest.mark.django_db

D = Decimal


def _relire(acte: Acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


# --- Critères du lot 2 : montants --------------------------------------------------


def test_bilan_initial_au_1er_mars_2026(creer_acte, creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu))
    assert acte.coefficient == D("33.99")
    assert acte.montant_acte == D("88.37")
    assert acte.part_obligatoire == D("53.02")
    assert acte.ticket_moderateur == D("35.35")
    assert acte.grille.date_effet == date(2026, 2, 23)
    assert acte.calcule_le is not None


def test_bilan_de_renouvellement(creer_acte, creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu), type=TypeActe.BILAN_RENOUVELLEMENT)
    assert acte.coefficient == D("23.79")
    assert acte.montant_acte == D("61.85")


def test_trois_bilans_meme_jour_meme_lieu(creer_acte, creer_patient, creer_lieu):
    lieu = creer_lieu(km=D("30"))
    actes = [creer_acte(creer_patient(lieu)) for _ in range(3)]
    visite = Visite.objects.get()
    assert total_visite(visite) == D("277.49")

    actes = [_relire(a) for a in actes]
    porteurs = [a for a in actes if a.porte_deplacement]
    assert len(porteurs) == 1
    porteur = porteurs[0]
    assert porteur.type_if == "IFD"
    assert porteur.indemnite_forfaitaire == D("2.50")
    assert porteur.indemnite_kilometrique == D("9.88")
    assert porteur.km_aller_retour == D("30")
    for autre in actes:
        if autre.pk != porteur.pk:
            assert autre.indemnite_forfaitaire == D("0")
            assert autre.indemnite_kilometrique == D("0")
            assert autre.type_if == ""
    visite.refresh_from_db()
    assert visite.acte_porteur_id == porteur.pk


# --- Tableau des circuits -------------------------------------------------------------


CAS_CIRCUITS = [
    # (id, mode du lieu, ALD fiche, champs de l'acte, circuit, cpam, payeur, établissement)
    ("A", ModeFacturation.ETABLISSEMENT_PAR_PATIENT, ALD.NON, {}, "A", "0", "0", "88.37"),
    ("B", ModeFacturation.ETABLISSEMENT_MENSUEL, ALD.OUI, {"carte_vitale": False}, "B", "0", "0", "88.37"),
    (
        "C",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.OUI,
        {"zone_ald_ordonnance": ZoneALDOrdonnance.ALD},
        "C",
        "88.37",
        "0",
        "0",
    ),
    ("D", ModeFacturation.ASSURANCE_MALADIE, ALD.NON, {}, "D", "53.02", "35.35", "0"),
    (
        "D-attestation",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.NON,
        {"carte_vitale": False, "attestation_droits": True},
        "D",
        "53.02",
        "35.35",
        "0",
    ),
    (
        "D-acces-direct",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.NON,
        {
            "base_prise_en_charge": BasePriseEnCharge.ACCES_DIRECT,
            "etat_ordonnance": EtatOrdonnance.ABSENTE,
            "zone_ald_ordonnance": ZoneALDOrdonnance.VIDE,
        },
        "D",
        "53.02",
        "35.35",
        "0",
    ),
    (
        "E-ordonnance-absente",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.NON,
        {"etat_ordonnance": EtatOrdonnance.ABSENTE, "zone_ald_ordonnance": ZoneALDOrdonnance.VIDE},
        "E",
        "0",
        "0",
        "0",
    ),
    (
        "E-non-conforme",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.NON,
        {"etat_ordonnance": EtatOrdonnance.NON_CONFORME},
        "E",
        "0",
        "0",
        "0",
    ),
    ("E-ald-a-preciser", ModeFacturation.ASSURANCE_MALADIE, ALD.INCONNUE, {}, "E", "0", "0", "0"),
    (
        "F-sans-vitale",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.OUI,
        {"carte_vitale": False, "zone_ald_ordonnance": ZoneALDOrdonnance.ALD},
        "F",
        "0",
        "88.37",
        "0",
    ),
    (
        "F-bascule-apres-delai",
        ModeFacturation.ASSURANCE_MALADIE,
        ALD.NON,
        {
            "etat_ordonnance": EtatOrdonnance.ABSENTE,
            "zone_ald_ordonnance": ZoneALDOrdonnance.VIDE,
            "bascule_payeur_decidee": True,
        },
        "F",
        "0",
        "88.37",
        "0",
    ),
]


@pytest.mark.parametrize(
    ("mode", "ald", "champs", "circuit", "cpam", "payeur", "etablissement"),
    [cas[1:] for cas in CAS_CIRCUITS],
    ids=[cas[0] for cas in CAS_CIRCUITS],
)
def test_tableau_des_circuits_sans_deplacement(
    creer_acte, creer_patient, creer_lieu, mode, ald, champs, circuit, cpam, payeur, etablissement
):
    if champs.get("base_prise_en_charge") == BasePriseEnCharge.ACCES_DIRECT:
        regler_acces_direct(True)  # réglage activé : l'accès direct se comporte comme avant
    lieu = creer_lieu(mode=mode)
    # Un premier acte « à domicile » porte le déplacement de la visite : l'acte testé n'en a pas.
    ancre = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    acte = creer_acte(creer_patient(lieu, ald=ald), **champs)
    assert _relire(ancre).porte_deplacement
    assert not acte.porte_deplacement
    assert acte.circuit == circuit
    assert (acte.part_cpam, acte.part_payeur, acte.part_etablissement) == (
        D(cpam),
        D(payeur),
        D(etablissement),
    )
    assert acte.montant_acte == D("88.37")


def test_circuit_c_parts_a_100_pour_cent(creer_acte, creer_patient, lieu):
    acte = creer_acte(
        creer_patient(lieu, ald=ALD.OUI), zone_ald_ordonnance=ZoneALDOrdonnance.ALD
    )
    assert acte.ald_en_rapport is True
    assert (acte.part_obligatoire, acte.ticket_moderateur) == (D("88.37"), D("0"))


def test_circuit_e_porte_ses_motifs(creer_acte, creer_patient, lieu):
    acte = creer_acte(
        creer_patient(lieu),
        etat_ordonnance=EtatOrdonnance.ABSENTE,
        zone_ald_ordonnance=ZoneALDOrdonnance.VIDE,
    )
    assert acte.circuit == "E"
    assert acte.motifs_circuit == ["Ordonnance absente"]
    assert acte.ald_en_rapport is None


@pytest.mark.parametrize(
    ("ald", "champs", "cpam", "payeur", "etablissement"),
    [
        # D : déplacement 2,50 + 9,88 = 12,38 ; part obligatoire 60 % = 7,43, payeur 4,95.
        (ALD.NON, {}, "60.45", "40.30", "0"),
        (ALD.OUI, {"zone_ald_ordonnance": ZoneALDOrdonnance.ALD}, "100.75", "0", "0"),
        (ALD.NON, {"carte_vitale": False}, "0", "100.75", "0"),
    ],
    ids=["D", "C", "F"],
)
def test_repartition_du_deplacement_par_les_regles(
    creer_acte, creer_patient, lieu, ald, champs, cpam, payeur, etablissement
):
    acte = creer_acte(creer_patient(lieu, ald=ald), **champs)
    assert acte.porte_deplacement
    assert (acte.part_cpam, acte.part_payeur, acte.part_etablissement) == (
        D(cpam),
        D(payeur),
        D(etablissement),
    )


def test_faits_de(creer_acte, creer_patient, creer_lieu):
    lieu = creer_lieu(mode=ModeFacturation.ASSURANCE_MALADIE)
    acte = creer_acte(
        creer_patient(lieu, ald=ALD.INCONNUE),
        carte_vitale=False,
        attestation_droits=True,
        etat_ordonnance=EtatOrdonnance.NON_CONFORME,
        zone_ald_ordonnance=ZoneALDOrdonnance.VIDE,
    )
    faits = faits_de(acte)
    assert faits.mode_facturation_lieu is ModeFacturationLieu.ASSURANCE_MALADIE
    assert faits.vitale_ou_attestation is True
    assert faits.etat_base is EtatBase.ORDONNANCE_NON_CONFORME
    assert faits.zone_ald_ordonnance is None
    assert faits.ald_patient is ALDPatient.INCONNUE

    acte.base_prise_en_charge = BasePriseEnCharge.ACCES_DIRECT
    acte.zone_ald_ordonnance = ZoneALDOrdonnance.HORS_ALD
    faits = faits_de(acte)
    assert faits.etat_base is EtatBase.ACCES_DIRECT
    assert faits.zone_ald_ordonnance is ZoneALD.HORS_ALD


# --- Porteur du déplacement -------------------------------------------------------------


def test_porteur_de_preference_avec_mention_a_domicile(creer_acte, creer_patient, lieu):
    premier = creer_acte(creer_patient(lieu))
    deuxieme = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    troisieme = creer_acte(creer_patient(lieu))
    visite = Visite.objects.get()
    assert visite.acte_porteur_id == deuxieme.pk
    assert visite.mention_a_domicile_a_demander is False
    assert [_relire(a).porte_deplacement for a in (premier, deuxieme, troisieme)] == [
        False,
        True,
        False,
    ]


def test_sans_mention_le_premier_porte_et_la_mention_est_a_demander(
    creer_acte, creer_patient, lieu
):
    premier = creer_acte(creer_patient(lieu))
    creer_acte(creer_patient(lieu))
    visite = Visite.objects.get()
    assert visite.acte_porteur_id == premier.pk
    assert visite.mention_a_domicile_a_demander is True


def test_porteur_annule_le_deplacement_passe_a_un_autre(creer_acte, creer_patient, lieu):
    premier = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    second = creer_acte(creer_patient(lieu))
    assert premier.porte_deplacement

    premier.realisation = Realisation.ANNULE
    premier = enregistrer_acte(premier)
    second = _relire(second)
    assert not premier.porte_deplacement
    assert premier.montant_acte == D("0")
    assert premier.circuit == ""
    assert (premier.part_cpam, premier.part_payeur, premier.part_etablissement) == (
        D("0"),
        D("0"),
        D("0"),
    )
    assert second.porte_deplacement
    assert second.indemnite_forfaitaire == D("2.50")
    visite = Visite.objects.get()
    assert visite.acte_porteur_id == second.pk
    assert visite.mention_a_domicile_a_demander is True
    assert total_visite(visite) == D("88.37") + D("2.50") + D("9.88")


def test_acte_manque_ne_compte_pas(creer_acte, creer_patient, lieu):
    creer_acte(creer_patient(lieu), realisation=Realisation.MANQUE)
    visite = Visite.objects.get()
    assert visite.acte_porteur_id is None
    assert visite.mention_a_domicile_a_demander is False
    assert total_visite(visite) == D("0")


def test_km_inconnu_ik_nulle_et_signalee(creer_acte, creer_patient, creer_lieu):
    lieu = creer_lieu(km=None)
    acte = creer_acte(creer_patient(lieu))
    assert acte.porte_deplacement
    assert acte.indemnite_forfaitaire == D("2.50")
    assert acte.indemnite_kilometrique == D("0")
    assert acte.km_inconnu
    assert recalculer_visite(acte.visite) == (SIGNAL_KM_INCONNU,)


def test_ifn_pour_une_seance_au_coefficient_15_7(creer_acte, creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu), type=TypeActe.SEANCE, code="REEDUC_NEUROLOGIQUE")
    assert acte.type_if == "IFN"
    assert acte.indemnite_forfaitaire == D("4.00")


def test_ifs_apres_hospitalisation(creer_acte, creer_patient, lieu):
    acte = creer_acte(
        creer_patient(lieu), date_sortie_hospitalisation=DATE_ACTE - timedelta(days=10)
    )
    assert acte.type_if == "IFS"
    assert acte.indemnite_forfaitaire == D("4.00")


# --- Dates, grilles, gel ---------------------------------------------------------------


def _grille_2025_a_2_50() -> GrilleTarifaire:
    grille = GrilleTarifaire.objects.create(
        date_effet=date(2025, 1, 1),
        valeur_lettre_cle_amo=D("2.50"),
        ifd=D("2.50"),
        ifn=D("4.00"),
        ifs=D("4.00"),
        tarif_km=D("0.38"),
        abattement_km=D("4"),
        taux_part_obligatoire=D("0.60"),
        taux_part_obligatoire_indemnites=D("0.60"),
        coefficients_ifn=["15.6", "15.7"],
        duree_ifs_jours=35,
        source="https://exemple.invalid/grille-fictive",
    )
    return grille


def test_un_acte_passe_garde_l_ancien_tarif(creer_patient, lieu):
    from apps.actes.models import TypeNomenclature

    ancienne = _grille_2025_a_2_50()
    bilan = Nomenclature.objects.create(
        code=CODE_BILAN, libelle="Libellé provisoire", type=TypeNomenclature.BILAN
    )
    TarifActe.objects.create(
        grille=ancienne,
        nomenclature=bilan,
        coefficient=D("33.99"),
        tarif=D("84.98"),  # 33,99 × 2,50 = 84,975 → 84,98
        part_obligatoire=D("50.99"),
        ticket_moderateur=D("33.99"),
    )
    patient = creer_patient(lieu)
    ancien_acte = enregistrer_acte(
        Acte(
            patient=patient,
            date=date(2026, 1, 15),
            type=TypeActe.BILAN_INITIAL,
            nomenclature=bilan,
            etat_ordonnance=EtatOrdonnance.CONFORME,
            zone_ald_ordonnance=ZoneALDOrdonnance.HORS_ALD,
            carte_vitale=True,
        )
    )
    assert ancien_acte.montant_acte == D("84.98")

    charger_grille_json()  # grille du 23/02/2026, lettre-clé à 2,60
    recalculer_visite(ancien_acte.visite)
    ancien_acte = _relire(ancien_acte)
    assert ancien_acte.grille == ancienne
    assert ancien_acte.montant_acte == D("84.98")
    assert ancien_acte.part_obligatoire == D("50.99")

    nouvel_acte = enregistrer_acte(
        Acte(
            patient=patient,
            date=DATE_ACTE,
            type=TypeActe.BILAN_INITIAL,
            nomenclature=Nomenclature.objects.get(code=CODE_BILAN),
            etat_ordonnance=EtatOrdonnance.CONFORME,
            zone_ald_ordonnance=ZoneALDOrdonnance.HORS_ALD,
            carte_vitale=True,
        )
    )
    assert nouvel_acte.montant_acte == D("88.37")


def test_acte_fige_inchange_par_recalcul(creer_acte, creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu))
    Acte.objects.filter(pk=acte.pk).update(fige_le=timezone.now())
    avant = Acte.objects.filter(pk=acte.pk).values().get()

    lieu.km_aller_retour = D("50")
    lieu.mode_facturation = ModeFacturation.ETABLISSEMENT_PAR_PATIENT
    lieu.save()
    Acte.objects.filter(pk=acte.pk).update(carte_vitale=False)
    recalculer_visite(acte.visite)

    apres = Acte.objects.filter(pk=acte.pk).values().get()
    avant.pop("carte_vitale"), apres.pop("carte_vitale")
    assert apres == avant


def test_acte_fige_garde_le_deplacement(creer_acte, creer_patient, lieu):
    fige = creer_acte(creer_patient(lieu))
    Acte.objects.filter(pk=fige.pk).update(fige_le=timezone.now())
    nouveau = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    assert _relire(fige).porte_deplacement
    assert not nouveau.porte_deplacement
    assert Visite.objects.get().acte_porteur_id == fige.pk


def test_recalcul_idempotent(creer_acte, creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu))
    avant = Acte.objects.filter(pk=acte.pk).values().get()
    recalculer_visite(acte.visite)
    recalculer_visite(acte.visite)
    assert Acte.objects.filter(pk=acte.pk).values().get() == avant


# --- Rattachement et validation -----------------------------------------------------


def test_visite_pour_est_unique_par_date_et_lieu(lieu):
    assert visite_pour(DATE_ACTE, lieu) == visite_pour(DATE_ACTE, lieu)
    assert Visite.objects.count() == 1


def test_changement_de_date_change_de_visite(creer_acte, creer_patient, lieu):
    premier = creer_acte(creer_patient(lieu))
    second = creer_acte(creer_patient(lieu))
    ancienne_visite = premier.visite
    premier.date = DATE_ACTE + timedelta(days=1)
    premier = enregistrer_acte(premier)
    assert premier.visite != ancienne_visite
    assert premier.visite.lieu == lieu
    assert premier.porte_deplacement
    # L'ancienne visite a été recalculée : le second acte y porte maintenant le déplacement.
    assert _relire(second).porte_deplacement
    ancienne_visite.refresh_from_db()
    assert ancienne_visite.acte_porteur_id == second.pk


def test_visite_d_une_autre_date_refusee(creer_patient, grille, lieu):
    acte = Acte(
        patient=creer_patient(lieu),
        date=DATE_ACTE,
        visite=visite_pour(DATE_ACTE + timedelta(days=1), lieu),
        type=TypeActe.BILAN_INITIAL,
        nomenclature=Nomenclature.objects.get(code=CODE_BILAN),
    )
    with pytest.raises(ValidationError) as erreur:
        acte.full_clean()
    assert "visite" in erreur.value.message_dict


def test_type_incompatible_avec_la_nomenclature(creer_acte, creer_patient, lieu):
    with pytest.raises(ValidationError) as erreur:
        creer_acte(creer_patient(lieu), type=TypeActe.SEANCE)
    assert "nomenclature" in erreur.value.message_dict
    assert not Acte.objects.exists()


def test_renouvellement_sans_tarif_refuse(creer_acte, creer_patient, lieu):
    with pytest.raises(ValidationError) as erreur:
        creer_acte(
            creer_patient(lieu), type=TypeActe.BILAN_RENOUVELLEMENT, code="BILAN_PREVENTION"
        )
    assert "type" in erreur.value.message_dict
    assert not Acte.objects.exists()
    assert not Visite.objects.exists()  # la transaction a tout annulé


def test_acte_sans_grille_en_vigueur_refuse(creer_acte, creer_patient, lieu):
    with pytest.raises(ValidationError) as erreur:
        creer_acte(creer_patient(lieu), date=date(2025, 6, 1))
    assert "date" in erreur.value.message_dict


def test_ordonnance_conforme_sans_zone_ald_refusee(creer_acte, creer_patient, lieu):
    with pytest.raises(ValidationError) as erreur:
        creer_acte(creer_patient(lieu), zone_ald_ordonnance=ZoneALDOrdonnance.VIDE)
    assert "zone_ald_ordonnance" in erreur.value.message_dict


# --- Aucune suppression, note confidentielle ---------------------------------------------


def test_aucune_suppression(creer_acte, creer_patient, lieu, grille):
    acte = creer_acte(creer_patient(lieu))
    note = NoteSeance.objects.create(acte=acte, texte="Texte fictif")
    for objet in (acte, acte.visite, note, acte.nomenclature, grille, TarifActe.objects.first()):
        with pytest.raises(ValidationError):
            objet.delete()
    for modele in (Acte, Visite, NoteSeance, Nomenclature, GrilleTarifaire, TarifActe):
        with pytest.raises(ValidationError):
            modele.objects.all().delete()
    assert Acte.objects.count() == 1


def test_note_de_seance_jamais_exposee(creer_acte, creer_patient, lieu):
    secret = "Observation confidentielle fictive 7f3a"
    acte = creer_acte(creer_patient(lieu))
    note = NoteSeance.objects.create(acte=acte, texte=secret)
    acte = _relire(acte)
    assert secret not in str(acte)
    assert secret not in repr(acte)
    assert secret not in str(note)
    assert secret not in repr(note)
    assert secret not in serializers.serialize("json", [acte])
