"""Décision D100 : le courrier au médecin prend les formules personnalisées pour ce
médecin, puis pour l'établissement de ses patients, puis le modèle par défaut ; l'aperçu
de l'envoi le dit. Données fictives, envois en simulation."""
import pytest

from apps.documents import modeles_messages as registre
from apps.documents import personnalisation as perso
from apps.ordonnances import demandes

from .test_demandes import en_attente  # noqa: F401

pytestmark = pytest.mark.django_db

CODE = "ordonnances.courrier"


def _personnaliser(cible, utilisateur, **changes):
    m = registre.modele(CODE)
    valeurs = perso.valeurs_du_niveau(m, cible)
    for nom, transformer in changes.items():
        valeurs[nom] = transformer(valeurs[nom])
    perso.enregistrer(m, cible, valeurs, utilisateur)


def test_courrier_texte_du_medecin_puis_de_l_etablissement(lieu, medecin, creer_medecin,
                                                           en_attente, utilisateur):
    _personnaliser(perso.Cible(lieu=lieu), utilisateur,
                   remerciements=lambda t: "Merci fictif de la résidence. " + t)
    _personnaliser(perso.Cible(contact=medecin), utilisateur,
                   appel=lambda t: "Cher confrère fictif. " + t)
    en_attente(medecin)
    autre = creer_medecin(email="autre.dr@exemple.invalid", adeli="987654321")
    en_attente(autre)
    par_medecin = {d.medecin_id: d for d in demandes.preparer_demandes()}

    envoi = demandes.preparer_envoi(par_medecin[medecin.pk])
    assert "Cher confrère fictif. " in envoi.corps
    assert "Merci fictif de la résidence. " in envoi.corps
    assert envoi.texte_personnalise == f"Texte personnalisé pour « {medecin} » et « {lieu} »."

    # Un autre médecin des mêmes patients : seulement le texte de l'établissement.
    envoi = demandes.preparer_envoi(par_medecin[autre.pk])
    assert "Cher confrère fictif" not in envoi.corps
    assert "Merci fictif de la résidence. " in envoi.corps
    assert envoi.texte_personnalise == f"Texte personnalisé pour « {lieu} »."
