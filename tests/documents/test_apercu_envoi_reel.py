"""L'aperçu de l'écran « Messages » est produit par le code de composition des vrais
envois : pour une même facture et les mêmes textes, l'aperçu de l'envoi de facture et
l'envoi réellement préparé (simulation, rien ne part) sont identiques. Données fictives
(jeu des tests de facturation)."""
import pytest

from apps.documents import modeles_messages as registre
from apps.facturation import messages_declares
from apps.facturation.models import ParametresFacturation
from apps.facturation.services import emettre, preparer_brouillons, preparer_envoi
from tests.facturation.conftest import (  # noqa: F401  (fixtures du lot 3)
    acte_d,
    ancrer,
    cabinet,
    creer_acte,
    creer_contact,
    creer_lieu,
    creer_patient,
    donnees,
    faux_pdf,
    grille,
    horloge,
    lieu,
    utilisateur,
)

pytestmark = pytest.mark.django_db

CORPS = ("Bonjour,\n\nFacture {reference} du {date_facture} : {montant}, avant le {echeance}.\n"
         "Virement : {iban} (BIC {bic}) ; chèque à l'ordre de {ordre_cheque}.\n\n{signature}")


def test_apercu_identique_au_vrai_envoi(acte_d, utilisateur, faux_pdf, monkeypatch):
    m = registre.modele("facturation.envoi_patient")
    valeurs = registre.valeurs_enregistrees(m)
    valeurs["modele_corps_facture"] = CORPS
    registre.enregistrer(m, valeurs, utilisateur)

    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    envoi = preparer_envoi(facture)

    # Même facture que l'envoi, à la place de l'exemple fictif.
    monkeypatch.setattr(messages_declares, "facture_exemple", lambda: facture)
    apercu, explication = registre.composer_apercu(m, registre.valeurs_enregistrees(m))
    assert apercu is not None, explication
    assert (apercu.objet, apercu.corps) == (envoi.objet, envoi.corps)
    assert facture.reference_paiement in apercu.corps

    # Avec un texte saisi mais pas enregistré, l'aperçu change et la base non.
    valeurs = registre.valeurs_enregistrees(m)
    valeurs["modele_corps_facture"] = CORPS.replace("Bonjour,", "Madame, Monsieur,")
    apercu, _ = registre.composer_apercu(m, valeurs)
    assert apercu.corps == envoi.corps.replace("Bonjour,", "Madame, Monsieur,")
    assert ParametresFacturation.charger().modele_corps_facture == CORPS
