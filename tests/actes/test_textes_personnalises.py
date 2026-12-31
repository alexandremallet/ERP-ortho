"""Décision D100 : l'annonce d'une visite prend le texte personnalisé pour le contact
destinataire, puis pour l'établissement visité, puis le modèle par défaut ; l'aperçu de
l'envoi le dit. Données fictives, envois en simulation."""
import pytest

from apps.actes import demandes as dem
from apps.documents import modeles_messages as registre
from apps.documents import personnalisation as perso

from .test_demandes import (  # noqa: F401
    bilan,
    donnees,
    ehpad,
    idec,
    medecin,
    visite_annoncee,
)

pytestmark = pytest.mark.django_db


def _personnaliser(code, cible, **changes):
    m = registre.modele(code)
    valeurs = perso.valeurs_du_niveau(m, cible)
    for nom, transformer in changes.items():
        valeurs[nom] = transformer(valeurs[nom])
    perso.enregistrer(m, cible, valeurs)


def test_annonce_texte_du_contact_puis_de_l_etablissement(visite_annoncee, ehpad, idec):
    visite, _ = visite_annoncee
    _personnaliser("actes.annonce_visite", perso.Cible(lieu=ehpad),
                   formule_fin=lambda t: "Formule fictive de l'EHPAD.\n" + t)
    _personnaliser("actes.annonce_pieces", perso.Cible(contact=idec),
                   piece_vitale=lambda t: "carte Vitale (rappel fictif pour l'IDEC)")

    # À l'adresse de l'établissement : le texte de l'établissement seulement.
    envoi = dem.preparer_annonce(visite, "lieu")
    assert "Formule fictive de l'EHPAD." in envoi.corps
    assert "rappel fictif pour l'IDEC" not in envoi.corps
    assert envoi.texte_personnalise == f"Texte personnalisé pour « {ehpad} »."
    assert envoi.corps == dem.composer_annonce(visite)[1]

    # À l'IDEC : son texte, et celui de l'établissement pour le reste.
    envoi = dem.preparer_annonce(visite, f"contact:{idec.pk}")
    assert "Formule fictive de l'EHPAD." in envoi.corps
    assert "rappel fictif pour l'IDEC" in envoi.corps
    assert envoi.texte_personnalise == f"Texte personnalisé pour « {idec} » et « {ehpad} »."
