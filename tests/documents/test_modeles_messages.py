"""Registre des modèles de messages (écran « Messages ») : chaque message déclaré a un
aperçu qui se rend avec l'exemple fictif, porte la référence de paiement quand elle est
exigée, ne lit aucun patient et ne garde rien en base ; contrôles communs en mots simples
(variables, accolades, référence, mots médicaux, date demandée au médecin) ; validation de
chaque application ; enregistrement journalisé sans le texte. Données fictives."""
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError

from apps.actes.models import Demande, Nomenclature, ParametresDemandes, Visite
from apps.bilans.models import ParametresBilans
from apps.documents import modeles_messages as registre
from apps.documents.models import Envoi
from apps.facturation.models import ParametresFacturation
from apps.ordonnances.models import ParametresOrdonnances
from apps.referentiels.models import Lieu, Patient
from apps.relances.models import ParametresRelances
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

REFERENCE = "EXEMPLE Paul – 2026-0000"
CODES_MINIMUM = {
    "facturation.envoi_patient", "facturation.envoi_etablissement", "relances.relance_1",
    "relances.relance_2", "relances.relance_3", "relances.rappel",
    "relances.mise_en_demeure", "relances.notaire", "relances.declaration",
    "ordonnances.courrier", "bilans.envoi_compte_rendu", "actes.annonce_visite",
}


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


def _codes():
    return [m.code for m in registre.tous()]


def test_messages_declares_par_groupe():
    codes = set(_codes())
    assert CODES_MINIMUM <= codes
    groupes = [g for g, _ in registre.par_groupe()]
    assert groupes == ["Factures", "Relances", "Médecins", "Comptes rendus", "Visites"]
    for m in registre.tous():
        assert m.libelle and m.destinataire and m.phrase_quand
        assert all(c.libelle for c in m.champs), m.code


@pytest.mark.parametrize("code", sorted(CODES_MINIMUM | {"relances.sms",
                                                         "ordonnances.courrier_domicile",
                                                         "ordonnances.demande_adeli",
                                                         "ordonnances.lignes_patient",
                                                         "actes.annonce_pieces"}))
def test_apercu_avec_l_exemple_fictif_sans_patient_en_base(code):
    assert Patient.objects.count() == 0  # base vide de patients : l'aperçu marche
    m = registre.modele(code)
    valeurs = registre.valeurs_enregistrees(m)
    verification = registre.verifier(m, valeurs)
    assert verification.valide, verification.erreurs
    apercu, explication = registre.composer_apercu(m, valeurs, verification)
    assert apercu is not None, explication
    assert apercu.corps.strip()
    assert "{" not in apercu.corps and "{" not in apercu.objet  # toutes les variables remplies
    if m.variables_reference:
        # Référence de paiement exigée (brief §7) : dans le texte, et dans l'objet quand
        # l'application l'y exige.
        attendu = REFERENCE if m.variables_reference[0] == "reference" else "2026-0000"
        assert attendu in apercu.corps, code
        objets = [c for c in m.champs if c.nom.startswith(("objet", "modele_objet"))]
        if any(set(m.variables_reference) & set(c.obligatoires) for c in objets):
            assert attendu in apercu.objet, code
    assert Patient.objects.count() == 0
    assert Envoi.objects.count() == 0  # aucun envoi


def test_apercu_ne_garde_rien_en_base():
    avant = (Lieu.objects.count(), Visite.objects.count(), Demande.objects.count(),
             Nomenclature.objects.count(), Journal.objects.count())
    corps_facture = ParametresFacturation.charger().modele_corps_facture
    annonce = registre.modele("actes.annonce_visite")
    valeurs = registre.valeurs_enregistrees(annonce)
    valeurs["introduction_annonce"] = "Bonjour,\n\nVisite à {lieu} le {date_visite} (texte d'essai)."
    apercu, _ = registre.composer_apercu(annonce, valeurs)
    assert "texte d'essai" in apercu.corps and "EHPAD Exemple Les Tilleuls" in apercu.corps
    facture = registre.modele("facturation.envoi_patient")
    valeurs = registre.valeurs_enregistrees(facture)
    valeurs["modele_corps_facture"] = "Texte d'essai {reference} {montant}."
    apercu, _ = registre.composer_apercu(facture, valeurs)
    assert apercu.corps == f"Texte d'essai {REFERENCE} 35,35 €."
    bilan = registre.modele("bilans.envoi_compte_rendu")
    valeurs = registre.valeurs_enregistrees(bilan)
    valeurs["corps_envoi"] = "Docteur, essai pour {patient}."
    apercu, _ = registre.composer_apercu(bilan, valeurs)
    assert apercu.corps == "Docteur, essai pour EXEMPLE Paul."
    assert (Lieu.objects.count(), Visite.objects.count(), Demande.objects.count(),
            Nomenclature.objects.count(), Journal.objects.count()) == avant
    assert ParametresFacturation.charger().modele_corps_facture == corps_facture
    assert "essai" not in ParametresDemandes.charger().introduction_annonce
    assert "essai" not in ParametresBilans.charger().corps_envoi


# --- Contrôles ---------------------------------------------------------------------------


def _verifier(code, **changes):
    m = registre.modele(code)
    valeurs = registre.valeurs_enregistrees(m)
    valeurs.update(changes)
    return registre.verifier(m, valeurs)


def test_variable_inconnue_refusee_en_mots_simples():
    v = _verifier("relances.relance_1",
                  corps_relance_1=ParametresRelances.charger().corps_relance_1 + " {nom_patient}")
    assert not v.valide
    (message,) = v.erreurs["corps_relance_1"]
    assert message.startswith("La variable {nom_patient} n'existe pas dans ce texte.")
    assert "{reference}" in message  # les variables possibles sont citées


def test_variable_obligatoire_absente():
    v = _verifier("relances.relance_1", objet_relance_1="Rappel de facture")
    assert v.erreurs["objet_relance_1"] == [
        "La variable {reference} est obligatoire dans ce texte : remettez-la (bouton sous le "
        "champ)."]


def test_accolade_mal_fermee():
    v = _verifier("facturation.envoi_patient", modele_objet_facture="Facture {reference")
    assert "accolade est mal fermée" in v.erreurs["modele_objet_facture"][0]


def test_validation_de_l_application_appliquee():
    # Relance : un moyen de paiement est exigé par l'application (models.valider_corps_relance).
    v = _verifier("relances.relance_2",
                  corps_relance_2="Facture {reference} du {date_facture} : reste {solde}.")
    assert v.erreurs["corps_relance_2"] == [
        "Le modèle doit rappeler un moyen de paiement : {iban} ou {ordre_cheque}."]
    # Courrier au médecin : la phrase de régularisation n'admet aucune variable, donc
    # aucune date.
    v = _verifier("ordonnances.courrier",
                  phrase_regularisation="Pourriez-vous dater l'ordonnance du {date_acte} ?")
    assert "{date_acte} n'existe pas" in v.erreurs["phrase_regularisation"][0]
    # Format interdit par les règles du courrier : message de l'application, simplifié.
    v = _verifier("ordonnances.lignes_patient", gabarit_identite="{patient:>20}, né(e) le "
                                                                 "{date_naissance}")
    assert v.erreurs["gabarit_identite"] == [
        "Une variable s'écrit seulement {nom}, sans « : » ni « ! » à l'intérieur."]
    # Annonce : texte vide refusé.
    v = _verifier("actes.annonce_visite", formule_fin="  ")
    assert v.erreurs["formule_fin"] == ["Ce texte ne peut pas être vide."]


def _modele_essai(public=registre.PUBLIC_FAMILLE):
    """Message fictif d'essai : un seul champ, qui doit porter la référence sans que
    l'application l'exige (avertissement seulement)."""
    champ = registre.ChampMessage(
        nom="texte", libelle="Texte", lire=lambda: "", ecrire=lambda valeur: None,
        defaut=lambda: "", variables=(registre.Variable("reference", "la référence"),),
        reference=True)
    return registre.ModeleMessage(
        code="essai.fictif", groupe="Relances", libelle="Essai", quand="jamais",
        destinataire="personne", champs=(champ,),
        apercu=lambda valeurs: registre.ApercuMessage("", ""), public=public)


def test_avertissement_reference_absente_non_bloquant():
    v = registre.verifier(_modele_essai(), {"texte": "Merci de régler la facture."})
    assert v.valide
    assert "référence de paiement {reference}" in v.avertissements["texte"][0]
    # Quand l'application l'exige déjà : c'est une erreur, pas un avertissement de plus.
    v = _verifier("facturation.envoi_patient", modele_corps_facture="Merci de payer {montant}.")
    assert not v.valide
    assert "modele_corps_facture" not in v.avertissements
    # Décision D93 : l'objet de la déclaration au notaire exige la référence (erreur).
    v = _verifier("relances.declaration", objet_declaration="Succession de {defunt}")
    assert not v.valide and "objet_declaration" not in v.avertissements


def test_plus_d_alerte_mot_medical_vers_une_famille():
    """Décision D94 (15/11/2026) : l'alerte « mots médicaux » est retirée de l'écran."""
    corps = ParametresRelances.charger().corps_relance_1
    v = _verifier("relances.relance_1",
                  corps_relance_1=corps + "\nSuite au bilan de DEGLUTITION et au diagnostic.")
    assert v.valide and not v.avertissements
    for public in (registre.PUBLIC_FAMILLE, registre.PUBLIC_ETABLISSEMENT):
        v = registre.verifier(_modele_essai(public), {"texte": "{reference} : déglutition."})
        assert v.valide and not v.avertissements
    assert not hasattr(registre, "PUBLICS_SANS_DONNEE_CLINIQUE")


def test_messages_par_defaut_sans_donnee_clinique():
    """Les textes proposés par défaut aux familles et aux établissements ne contiennent
    toujours aucun mot médical (D94 ne change pas leur texte)."""
    for m in registre.tous():
        if m.public == registre.PUBLIC_MEDECIN:
            continue
        for champ in m.champs:
            assert registre.mots_cliniques(champ.defaut()) == [], (m.code, champ.nom)


@pytest.mark.parametrize("texte, alerte", [
    ("une ordonnance de régularisation, datée du jour où vous la rédigez ?", False),
    ("une ordonnance datée du jour de sa rédaction ?", False),
    ("une ordonnance datée du 01/09/2026 ?", True),
    ("une ordonnance datée de la veille du bilan ?", True),
    ("une ordonnance antidatée ?", True),
    ("une ordonnance datée d'avant le bilan ?", True),
])
def test_avertissement_date_demandee_au_medecin(texte, alerte):
    v = _verifier("ordonnances.courrier", phrase_regularisation=f"Pourriez-vous établir {texte}")
    assert v.valide
    avertissements = v.avertissements.get("phrase_regularisation", [])
    assert bool(avertissements) is alerte
    if alerte:
        assert avertissements == [registre.AVERTISSEMENT_DATE]


def test_mots_cliniques_sans_accents_ni_casse():
    assert registre.mots_cliniques("Dysphagie et DEGLUTITION ; une ald") == [
        "déglutition", "dysphagie", "ALD"]
    assert registre.mots_cliniques("Calde, valdinguer, bilans") == []


# --- Enregistrement ------------------------------------------------------------------------


def test_enregistrer_journal_sans_texte(django_user_model):
    utilisateur = django_user_model.objects.create_user(username="gestion-fictive",
                                                        password="x-fictif")
    m = registre.modele("relances.relance_1")
    valeurs = registre.valeurs_enregistrees(m)
    nouveau = valeurs["corps_relance_1"].replace("Sauf erreur de ma part", "Texte fictif modifié")
    valeurs["corps_relance_1"] = nouveau
    assert registre.enregistrer(m, valeurs, utilisateur) == ["corps_relance_1"]
    assert ParametresRelances.charger().corps_relance_1 == nouveau
    (entree,) = Journal.objects.filter(action="modele_message_modifie")
    assert entree.detail == {"code": "relances.relance_1", "champ": "corps_relance_1"}
    assert entree.utilisateur == utilisateur
    # Sans changement : rien n'est écrit ni journalisé.
    assert registre.enregistrer(m, valeurs, utilisateur) == []
    assert Journal.objects.filter(action="modele_message_modifie").count() == 1


def test_enregistrer_refuse_un_texte_invalide():
    m = registre.modele("ordonnances.courrier")
    avant = ParametresOrdonnances.charger().phrase_regularisation
    valeurs = registre.valeurs_enregistrees(m)
    valeurs["phrase_regularisation"] = "Datez-la du {date_acte}."
    with pytest.raises(ValidationError) as exc:
        registre.enregistrer(m, valeurs)
    assert "phrase_regularisation" in exc.value.message_dict
    assert ParametresOrdonnances.charger().phrase_regularisation == avant
    assert not Journal.objects.filter(action="modele_message_modifie").exists()


def test_texte_d_origine():
    m = registre.modele("bilans.envoi_compte_rendu")
    parametres = ParametresBilans.charger()
    parametres.corps_envoi = "Docteur, texte fictif modifié pour {patient}."
    parametres.save()
    assert registre.valeurs_origine(m)["corps_envoi"].startswith("Docteur,\n\nVeuillez trouver")
    assert registre.valeurs_enregistrees(m)["corps_envoi"].startswith("Docteur, texte fictif")
