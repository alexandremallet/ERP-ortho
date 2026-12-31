"""Décision D100 : une relance à plusieurs destinataires donne à chacun le texte de son
propre niveau (contact, sinon établissement du patient, sinon modèle par défaut) ;
l'aperçu de chaque envoi le dit. Données fictives, envois en simulation."""
import pytest

from apps.documents import modeles_messages as registre
from apps.documents import personnalisation as perso
from apps.referentiels.models import ContactPatient, RoleContact
from apps.relances import services
from apps.relances.models import ParametresRelances

pytestmark = pytest.mark.django_db

CODE = "relances.relance_2"


def _personnaliser(cible, utilisateur, **changes):
    m = registre.modele(CODE)
    valeurs = perso.valeurs_du_niveau(m, cible)
    for nom, transformer in changes.items():
        valeurs[nom] = transformer(valeurs[nom])
    perso.enregistrer(m, cible, valeurs, utilisateur)


def test_chaque_destinataire_recoit_le_texte_de_son_niveau(facture, horloge, utilisateur,
                                                           creer_contact, traiter_jour):
    aidant = creer_contact()
    ContactPatient.objects.create(patient=facture.patient, contact=aidant,
                                  role=RoleContact.REFERENT_FAMILIAL)
    lieu = facture.patient.lieu_de_vie
    _personnaliser(perso.Cible(lieu=lieu), utilisateur,
                   corps_relance_2=lambda t: "Texte fictif de la résidence.\n" + t)
    _personnaliser(perso.Cible(contact=aidant), utilisateur,
                   objet_relance_2=lambda t: "Objet fictif pour l'aidant {reference}")
    horloge.jour(30)
    traiter_jour(facture)
    horloge.jour(45)
    (due,) = [d for d in services.relances_dues() if d.facture.pk == facture.pk]
    relance = services.preparer_relance(facture, due.etape.code,
                                        [facture.destinataire, aidant], utilisateur=utilisateur)
    envois = {e.destinataire_id: e for e in relance.envois.all()}
    defaut = ParametresRelances.charger()

    payeur = envois[facture.destinataire_id]
    # Le payeur n'a rien de personnalisé : l'objet par défaut.
    assert payeur.objet.startswith(defaut.objet_relance_2.split("{")[0].strip())
    assert facture.reference_paiement in payeur.objet
    assert "Objet fictif pour l'aidant" not in payeur.objet
    assert payeur.corps.startswith("Texte fictif de la résidence.\n")
    assert payeur.texte_personnalise == f"Texte personnalisé pour « {lieu} »."

    pour_aidant = envois[aidant.pk]
    assert pour_aidant.objet == f"Objet fictif pour l'aidant {facture.reference_paiement}"
    assert pour_aidant.corps.startswith("Texte fictif de la résidence.\n")
    assert pour_aidant.texte_personnalise == (f"Texte personnalisé pour « {aidant} » et "
                                              f"« {lieu} ».")
    # L'aperçu de la relance porte la ligne d'information de chaque envoi.
    lignes = {a["destinataire"]: a["texte_personnalise"]
              for a in services.apercu(relance)["envois"]}
    assert lignes[str(aidant)] == pour_aidant.texte_personnalise
