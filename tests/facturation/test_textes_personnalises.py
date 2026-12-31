"""Décision D100 : à l'envoi d'une facture, le texte personnalisé pour le contact
destinataire l'emporte, puis celui de l'établissement, puis le modèle par défaut ; l'aperçu
de l'envoi le dit. Données fictives, envois en simulation (rien ne part)."""
import pytest

from apps.documents import modeles_messages as registre
from apps.documents import personnalisation as perso
from apps.facturation import etablissements as etab
from apps.facturation.services import emettre, preparer_brouillons, preparer_envoi

from .conftest import (  # noqa: F401  (fixtures du lot 3)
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
from .test_etablissements import MARS, avril, facture_ehpad, mois_fictif, site  # noqa: F401

pytestmark = pytest.mark.django_db


def _personnaliser(code, cible, utilisateur, **changes):
    m = registre.modele(code)
    valeurs = perso.valeurs_du_niveau(m, cible)
    for nom, transformer in changes.items():
        valeurs[nom] = transformer(valeurs[nom])
    perso.enregistrer(m, cible, valeurs, utilisateur)


def test_facture_famille_texte_du_contact_puis_de_l_etablissement(acte_d, utilisateur,
                                                                   faux_pdf):
    patient = acte_d.patient
    (brouillon,) = preparer_brouillons(patient=patient)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    payeur = facture.destinataire
    _personnaliser("facturation.envoi_patient", perso.Cible(lieu=patient.lieu_de_vie),
                   utilisateur,
                   modele_corps_facture=lambda t: "Texte fictif de l'établissement.\n" + t,
                   modele_objet_facture=lambda t: "Objet fictif du lieu {reference}")
    _personnaliser("facturation.envoi_patient", perso.Cible(contact=payeur), utilisateur,
                   modele_objet_facture=lambda t: "Objet fictif du payeur {reference}")

    envoi = preparer_envoi(facture)
    assert envoi.objet == f"Objet fictif du payeur {facture.reference_paiement}"
    assert envoi.corps.startswith("Texte fictif de l'établissement.\n")
    assert facture.reference_paiement in envoi.corps
    assert envoi.texte_personnalise == (f"Texte personnalisé pour « {payeur} » et "
                                        f"« {patient.lieu_de_vie} ».")

    # L'écran d'aperçu de l'envoi porte la ligne d'information.
    from django.contrib.auth.models import Group
    from django.test import Client
    from django.urls import reverse

    utilisateur.groups.add(Group.objects.get(name="Gestionnaire"))
    client = Client()
    client.force_login(utilisateur)
    page = client.get(reverse("facturation:envoi", args=[facture.pk, envoi.pk]))
    assert page.status_code == 200
    assert "data-texte-personnalise" in page.content.decode()
    assert f"Texte personnalisé pour « {payeur} »" in page.content.decode()


def test_facture_famille_sans_personnalisation_modele_par_defaut(acte_d, utilisateur,
                                                                  faux_pdf, creer_lieu):
    autre = creer_lieu()
    _personnaliser("facturation.envoi_patient", perso.Cible(lieu=autre), utilisateur,
                   modele_corps_facture=lambda t: "Texte fictif d'un autre lieu.\n" + t)
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    envoi = preparer_envoi(emettre(brouillon, utilisateur, generer_pdf=faux_pdf))
    assert "autre lieu" not in envoi.corps and envoi.texte_personnalise == ""


def test_facture_d_etablissement_texte_du_lieu(facture_ehpad, mois_fictif, utilisateur):
    lieu = mois_fictif[0]
    _personnaliser("facturation.envoi_etablissement", perso.Cible(lieu=lieu), utilisateur,
                   modele_corps_facture_etablissement=lambda t: "Texte fictif du site.\n" + t)
    envoi = preparer_envoi(facture_ehpad)
    assert envoi.corps.startswith("Texte fictif du site.\n")
    assert facture_ehpad.numero in envoi.corps
    assert envoi.texte_personnalise == f"Texte personnalisé pour « {lieu} »."
