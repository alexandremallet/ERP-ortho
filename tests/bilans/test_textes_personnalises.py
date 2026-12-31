"""Décision D100 : l'envoi du compte rendu prend le texte personnalisé pour le médecin
destinataire, puis pour l'établissement du bilan, puis le modèle par défaut ; l'aperçu de
l'envoi le dit. Données fictives, envois en simulation."""
import pytest

from apps.bilans import services
from apps.documents import modeles_messages as registre
from apps.documents import personnalisation as perso
from apps.documents.models import CanalEnvoi

pytestmark = pytest.mark.django_db

CODE = "bilans.envoi_compte_rendu"


def _personnaliser(cible, utilisateur, **changes):
    m = registre.modele(CODE)
    valeurs = perso.valeurs_du_niveau(m, cible)
    for nom, transformer in changes.items():
        valeurs[nom] = transformer(valeurs[nom])
    perso.enregistrer(m, cible, valeurs, utilisateur)


def test_compte_rendu_texte_du_medecin_puis_de_l_etablissement(bilan, utilisateur, faux_pdf):
    finalise = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    medecin = finalise.destinataire
    lieu = finalise.acte.visite.lieu
    _personnaliser(perso.Cible(lieu=lieu), utilisateur,
                   corps_envoi=lambda t: "Texte fictif de l'établissement.\n" + t,
                   objet_envoi=lambda t: "Objet fictif du lieu {patient}")
    _personnaliser(perso.Cible(contact=medecin), utilisateur,
                   objet_envoi=lambda t: "Objet fictif du médecin {patient}")

    envoi = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    assert envoi.objet == f"Objet fictif du médecin {finalise.acte.patient.reference}"
    assert envoi.corps.startswith("Texte fictif de l'établissement.\n")
    assert envoi.texte_personnalise == f"Texte personnalisé pour « {medecin} » et « {lieu} »."
