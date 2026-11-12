"""Nomenclature et grille tarifaire datée (brief §7 « Tarifs et parts », §8 Tarif)."""
import json
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.utils import timezone

from apps.actes.management.commands.charger_grille import FICHIER_PAR_DEFAUT
from apps.actes.models import GrilleTarifaire, Nomenclature, TarifActe, TypeNomenclature
from regles.tarifs import AucuneGrilleEnVigueur

from .conftest import CODE_BILAN, charger_grille_json

pytestmark = pytest.mark.django_db


def _contenu_json() -> dict:
    return json.loads(FICHIER_PAR_DEFAUT.read_text(encoding="utf-8"))


def _nb_tarifs_attendus() -> int:
    actes = _contenu_json()["actes"]
    return len(actes) + sum(1 for a in actes if a["renouvellement"])


# --- charger_grille --------------------------------------------------------------


def test_charger_grille_cree_grille_nomenclature_et_tarifs():
    sortie = charger_grille_json()
    grille = GrilleTarifaire.objects.get()
    assert grille.date_effet == date(2026, 2, 23)
    assert grille.valeur_lettre_cle_amo == Decimal("2.60")
    assert grille.ifd == Decimal("2.50")
    assert grille.tarif_km == Decimal("0.38")
    assert grille.abattement_km == Decimal("4")
    assert grille.validee_le is None  # la mise à jour des tarifs se valide à la main
    assert Nomenclature.objects.count() == 30
    assert TarifActe.objects.count() == _nb_tarifs_attendus()
    assert "30 créé(s)" in sortie

    bilan = Nomenclature.objects.get(code=CODE_BILAN)
    assert bilan.type == TypeNomenclature.BILAN
    assert bilan.libelle == "Bilan des fonctions oro-myo-faciales et de l’oralité"
    initial = TarifActe.objects.get(nomenclature=bilan, renouvellement=False)
    renouvellement = TarifActe.objects.get(nomenclature=bilan, renouvellement=True)
    assert (initial.coefficient, initial.tarif) == (Decimal("33.99"), Decimal("88.37"))
    assert (initial.part_obligatoire, initial.ticket_moderateur) == (
        Decimal("53.02"),
        Decimal("35.35"),
    )
    assert (renouvellement.coefficient, renouvellement.tarif) == (
        Decimal("23.79"),
        Decimal("61.85"),
    )


def test_charger_grille_est_idempotente():
    charger_grille_json()
    modifiee = GrilleTarifaire.objects.get().modifie_le
    sortie = charger_grille_json()
    assert GrilleTarifaire.objects.count() == 1
    assert Nomenclature.objects.count() == 30
    assert TarifActe.objects.count() == _nb_tarifs_attendus()
    assert GrilleTarifaire.objects.get().modifie_le == modifiee
    assert "Nomenclature : 0 créé(s), 0 modifié(s), 30 inchangé(s)" in sortie
    assert f"0 créé(s), 0 modifié(s), {_nb_tarifs_attendus()} inchangé(s)" in sortie


def test_charger_grille_garde_la_validation_si_rien_ne_change():
    charger_grille_json()
    grille = GrilleTarifaire.objects.get()
    grille.validee_le = timezone.now()
    grille.save()
    charger_grille_json()
    assert GrilleTarifaire.objects.get().validee_le is not None


def test_dry_run_n_ecrit_rien():
    sortie = charger_grille_json("--dry-run")
    assert "rien n'a été écrit" in sortie
    assert "30 créé(s)" in sortie
    assert GrilleTarifaire.objects.count() == 0
    assert Nomenclature.objects.count() == 0
    assert TarifActe.objects.count() == 0


def test_fichier_incoherent_refuse_en_entier(tmp_path):
    contenu = _contenu_json()
    contenu["actes"][5]["ticket_moderateur"] = "1.00"  # les parts ne font plus le tarif
    fichier = tmp_path / "grille_fictive.json"
    fichier.write_text(json.dumps(contenu), encoding="utf-8")
    with pytest.raises(CommandError, match="refusé"):
        charger_grille_json(str(fichier))
    assert GrilleTarifaire.objects.count() == 0
    assert Nomenclature.objects.count() == 0


def test_fichier_avec_tarif_faux_refuse(tmp_path):
    contenu = _contenu_json()
    ligne = contenu["actes"][3]
    ligne.update(tarif="90.00", part_obligatoire="54.00", ticket_moderateur="36.00")
    fichier = tmp_path / "grille_fictive.json"
    fichier.write_text(json.dumps(contenu), encoding="utf-8")
    with pytest.raises(CommandError, match=ligne["code"]):
        charger_grille_json(str(fichier))
    assert TarifActe.objects.count() == 0


# --- TarifActe -------------------------------------------------------------------


def test_tarif_acte_aux_parts_incoherentes_refuse(grille):
    nomenclature = Nomenclature.objects.create(
        code="BILAN_FICTIF", libelle="Bilan fictif", type=TypeNomenclature.BILAN
    )
    with pytest.raises(ValidationError):
        TarifActe.objects.create(
            grille=grille,
            nomenclature=nomenclature,
            coefficient=Decimal("10"),
            tarif=Decimal("26.00"),
            part_obligatoire=Decimal("15.60"),
            ticket_moderateur=Decimal("10.00"),
        )
    assert not TarifActe.objects.filter(nomenclature=nomenclature).exists()


def test_tarif_acte_different_du_coefficient_refuse(grille):
    nomenclature = Nomenclature.objects.create(
        code="BILAN_FICTIF", libelle="Bilan fictif", type=TypeNomenclature.BILAN
    )
    with pytest.raises(ValidationError, match="tarif"):
        TarifActe.objects.create(
            grille=grille,
            nomenclature=nomenclature,
            coefficient=Decimal("10"),
            tarif=Decimal("25.00"),  # 10 × 2,60 = 26,00
            part_obligatoire=Decimal("15.00"),
            ticket_moderateur=Decimal("10.00"),
        )


def test_tarif_acte_coherent_accepte(grille):
    nomenclature = Nomenclature.objects.create(
        code="BILAN_FICTIF", libelle="Bilan fictif", type=TypeNomenclature.BILAN
    )
    tarif = TarifActe.objects.create(
        grille=grille,
        nomenclature=nomenclature,
        coefficient=Decimal("10"),
        tarif=Decimal("26.00"),
        part_obligatoire=Decimal("15.60"),
        ticket_moderateur=Decimal("10.40"),
    )
    assert tarif.pk is not None


# --- Grille en vigueur --------------------------------------------------------------


def test_grille_en_vigueur_selon_la_date(grille):
    ancienne = GrilleTarifaire.objects.create(
        date_effet=date(2025, 1, 1),
        valeur_lettre_cle_amo=Decimal("2.50"),
        ifd=Decimal("2.50"),
        ifn=Decimal("4.00"),
        ifs=Decimal("4.00"),
        tarif_km=Decimal("0.38"),
        abattement_km=Decimal("4"),
        taux_part_obligatoire=Decimal("0.60"),
        taux_part_obligatoire_indemnites=Decimal("0.60"),
        coefficients_ifn=["15.6", "15.7"],
        duree_ifs_jours=35,
    )
    assert GrilleTarifaire.objects.en_vigueur(date(2026, 2, 22)) == ancienne
    assert GrilleTarifaire.objects.en_vigueur(date(2026, 2, 23)) == grille
    assert GrilleTarifaire.objects.en_vigueur(date(2026, 11, 12)) == grille
    with pytest.raises(AucuneGrilleEnVigueur):
        GrilleTarifaire.objects.en_vigueur(date(2024, 12, 31))


def test_vers_regles(grille):
    regle = grille.vers_regles()
    assert regle.valeur_lettre_cle_amo == Decimal("2.60")
    assert regle.coefficients_ifn == frozenset({Decimal("15.6"), Decimal("15.7")})
    assert regle.duree_ifs_jours == 35


def test_grille_invalide_refusee(db):
    with pytest.raises(ValidationError):
        GrilleTarifaire.objects.create(
            date_effet=date(2027, 1, 1),
            valeur_lettre_cle_amo=Decimal("2.60"),
            ifd=Decimal("2.50"),
            ifn=Decimal("4.00"),
            ifs=Decimal("4.00"),
            tarif_km=Decimal("0.38"),
            abattement_km=Decimal("4"),
            taux_part_obligatoire=Decimal("1.5"),  # taux > 1
            taux_part_obligatoire_indemnites=Decimal("0.60"),
            coefficients_ifn=[],
            duree_ifs_jours=35,
        )
