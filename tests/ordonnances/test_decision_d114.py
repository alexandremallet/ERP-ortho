"""Décision D114 (réponse du 22/11/2026 à la question 32) : courrier au médecin quand le
bilan n'est pas encore fait. La demande devient « pourriez-vous établir pour chaque patient
concerné une ordonnance de régularisation ? » au lieu de « une nouvelle ordonnance ? ».

- valeur par défaut changée ; base restée sur l'ancien texte par défaut mise à jour par la
  migration 0005 ; texte modifié par l'utilisateur gardé ;
- le courrier du bilan déjà fait ne change pas ;
- règle sans exception : aucune date imposée au médecin.

Données fictives seulement ; aucun envoi.
"""
import importlib
import re

import pytest
from django.core.exceptions import ValidationError

from apps.ordonnances import demandes, services
from apps.ordonnances.models import (
    ANCIENNE_PHRASE_NOUVELLE_ORDONNANCE,
    DEFAUTS_COURRIER,
    ParametresOrdonnances,
)
from apps.referentiels.models import TypeLieu

from .conftest import renseigner

pytestmark = pytest.mark.django_db

NOUVELLE = ("Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
            "patient concerné une ordonnance de régularisation ?")
PHRASE_BILAN_FAIT = ("Pour qu'ils puissent être pris en charge, pourriez-vous établir pour "
                     "chaque patient concerné une ordonnance de régularisation, datée du jour "
                     "où vous la rédigez ?")
MIGRATION_D114 = ("ordonnances", "0005_decision_d114")


def _migration():
    return importlib.import_module("apps.ordonnances.migrations.0005_decision_d114")


def _modeles():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    return MigrationExecutor(connection).loader.project_state(MIGRATION_D114).apps


def test_d114_valeur_par_defaut():
    assert DEFAUTS_COURRIER["phrase_nouvelle_ordonnance"] == NOUVELLE
    assert ParametresOrdonnances.charger().phrase_nouvelle_ordonnance == NOUVELLE
    champ = ParametresOrdonnances._meta.get_field("phrase_nouvelle_ordonnance")
    assert champ.default == NOUVELLE
    # Le bilan déjà fait garde sa demande, datée du jour où le médecin la rédige.
    assert ParametresOrdonnances.charger().phrase_regularisation == PHRASE_BILAN_FAIT


def test_d114_migration_remplace_seulement_l_ancien_texte_par_defaut():
    migration = _migration()
    assert migration.ANCIENNE == ANCIENNE_PHRASE_NOUVELLE_ORDONNANCE
    assert migration.NOUVELLE == NOUVELLE
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.update(phrase_nouvelle_ordonnance=migration.ANCIENNE)
    migration.appliquer(_modeles(), None)
    assert ParametresOrdonnances.charger().phrase_nouvelle_ordonnance == NOUVELLE

    # Un texte modifié par l'utilisateur est gardé tel quel, dans les deux sens.
    a_moi = "Pourriez-vous me faire une ordonnance pour ces bilans ?"
    ParametresOrdonnances.objects.update(phrase_nouvelle_ordonnance=a_moi)
    migration.appliquer(_modeles(), None)
    assert ParametresOrdonnances.charger().phrase_nouvelle_ordonnance == a_moi
    migration.revenir(_modeles(), None)
    assert ParametresOrdonnances.charger().phrase_nouvelle_ordonnance == a_moi

    # Retour arrière : le nouveau texte par défaut redevient l'ancien.
    ParametresOrdonnances.objects.update(phrase_nouvelle_ordonnance=NOUVELLE)
    migration.revenir(_modeles(), None)
    assert ParametresOrdonnances.charger().phrase_nouvelle_ordonnance == migration.ANCIENNE


def test_d114_texte_reste_un_parametre_sans_date():
    parametres = ParametresOrdonnances.charger()
    parametres.phrase_nouvelle_ordonnance = "Pourriez-vous établir une nouvelle ordonnance ?"
    parametres.full_clean()
    # Aucune variable admise : aucune date ne peut y être imposée.
    parametres.phrase_nouvelle_ordonnance = "Pourriez-vous la dater du {date_ordonnance} ?"
    with pytest.raises(ValidationError) as erreur:
        parametres.full_clean()
    assert "phrase_nouvelle_ordonnance" in str(erreur.value)


@pytest.mark.parametrize("type_lieu", [None, TypeLieu.DOMICILE], ids=["etablissement", "domicile"])
def test_d114_courrier_bilan_pas_encore_fait(type_lieu, lieu, creer_lieu, creer_patient,
                                              importer, medecin, grille):
    from apps.actes.models import Nomenclature

    endroit = lieu if type_lieu is None else creer_lieu(type=type_lieu)
    patient = creer_patient(endroit)
    ordonnance = importer(patient, prescripteur=medecin)
    ordonnance.nomenclature_prevue = Nomenclature.objects.get(code="BILAN_OMF_ORALITE")
    renseigner(ordonnance, signature_presente=False)
    services.controler(ordonnance)
    (demande,) = demandes.preparer_demandes()
    corps = demandes.composer(demande).corps
    assert NOUVELLE in corps
    assert "nouvelle ordonnance" not in corps
    # Rien ne dit que le bilan est fait ; aucune date imposée au médecin.
    assert "déjà" not in corps and "réalisé le" not in corps and "datée" not in corps
    for interdit in ("antidat", "d'avant", "antérieure à l'acte"):
        assert interdit not in corps
    autorisees = {patient.date_naissance.strftime("%d/%m/%Y"),
                  ordonnance.date_ordonnance.strftime("%d/%m/%Y")}
    assert set(re.findall(r"\d{2}/\d{2}/\d{4}", corps)) <= autorisees


def test_d114_courrier_bilan_deja_fait_inchange(lieu, creer_patient, creer_acte, medecin,
                                                ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
    (demande,) = demandes.preparer_demandes()
    corps = demandes.composer(demande).corps
    assert PHRASE_BILAN_FAIT in corps
    assert NOUVELLE not in corps
