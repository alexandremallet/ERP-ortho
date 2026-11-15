"""Compétence « message reçu → demandes » (``actes.demande_recue``, décisions D74 et D75) :
garde-fous de ``lire_message_recu`` (citation mot pour mot, noms écrits, nombre écrit, numéro
écrit, « aucune demande » permise, 12 au plus), schéma fermé, exemple du mode simulé.
Fonctions pures pour l'essentiel ; données fictives."""
import pytest

from apps.actes import ia
from connecteurs.ia import valider_schema

VOCAL = ("Bonjour, ici Madame Exempla, infirmière coordinatrice de l'EHPAD Les Exemples "
         "Fictifs. Je vous appelle pour une demande de trois bilans de déglutition pour des "
         "résidents. Vous pouvez me rappeler au 01 23 45 67 89. Merci, au revoir.")


def reponse(**autres):
    base = {"demande_de_bilan": "oui", "citation": "une demande de trois bilans de déglutition",
            "demandeur": "Madame Exempla", "fonction": "infirmière coordinatrice",
            "etablissement": "EHPAD Les Exemples Fictifs", "telephone": "01 23 45 67 89",
            "patients": [], "nombre_bilans": 3, "motif": "bilans de déglutition"}
    base.update(autres)
    return base


def test_schema_ferme_et_exemple_conforme():
    assert valider_schema(reponse(), ia.SCHEMA_RECUE) == []
    assert valider_schema(reponse(nombre_bilans=13), ia.SCHEMA_RECUE)  # 12 au plus
    assert valider_schema(reponse(inventé="x"), ia.SCHEMA_RECUE)       # schéma fermé
    assert valider_schema(reponse(demande_de_bilan="peut-être"), ia.SCHEMA_RECUE)


def test_message_vocal_trois_bilans_sans_noms():
    lu = ia.lire_message_recu(reponse(), VOCAL)
    assert lu["demande"] is True and lu["nombre"] == 3 and lu["nombre_total"] == 3
    assert lu["patients"] == []
    assert lu["etablissement"] == "EHPAD Les Exemples Fictifs" and lu["type_lieu"] == "ehpad"
    assert lu["telephone"] == "01 23 45 67 89"
    assert lu["demandeur_nom"] == "Exempla" and lu["demandeur_type"] == "idec"
    assert lu["motif"] == "bilans de déglutition"


def test_aucune_demande_permise():
    lu = ia.lire_message_recu(reponse(demande_de_bilan="non", nombre_bilans=None),
                              "Bonjour, merci pour votre facture.")
    assert lu["demande"] is False and lu["nombre_total"] == 0


def test_citation_inventee_sans_patient_ecartee():
    lu = ia.lire_message_recu(reponse(citation="merci de passer voir trois patients"), VOCAL)
    assert lu["demande"] is False


def test_nombre_non_ecrit_ignore():
    texte = VOCAL.replace("trois bilans", "des bilans")
    lu = ia.lire_message_recu(reponse(citation="une demande de des bilans de déglutition"),
                              texte)
    assert lu["demande"] is True and lu["nombre"] is None and lu["nombre_total"] == 1


def test_nombre_en_chiffres():
    texte = VOCAL.replace("trois bilans", "4 bilans")
    lu = ia.lire_message_recu(reponse(citation="une demande de 4 bilans de déglutition",
                                      nombre_bilans=4), texte)
    assert lu["nombre_total"] == 4


def test_numero_invente_remplace_par_celui_du_texte():
    lu = ia.lire_message_recu(reponse(telephone="06 99 99 99 99"), VOCAL)
    assert lu["telephone"] == "01 23 45 67 89"
    lu = ia.lire_message_recu(reponse(telephone=None),
                              VOCAL.replace("01 23 45 67 89", "+33 6 12 34 56 78"))
    assert lu["telephone"] == "06 12 34 56 78"


def test_patient_non_ecrit_ecarte_et_etablissement_invente_vide():
    texte = "Bonjour, un bilan de déglutition pour Mme FICTIVE Jeanne, à la résidence."
    lu = ia.lire_message_recu(reponse(
        citation="un bilan de déglutition pour Mme FICTIVE Jeanne", nombre_bilans=None,
        etablissement="Résidence Inventée", telephone=None,
        patients=[{"nom": "FICTIVE", "prenom": "Jeanne", "naissance": None},
                  {"nom": "ABSENTE", "prenom": "Zoé", "naissance": None}]), texte)
    assert [p["nom"] for p in lu["patients"]] == ["FICTIVE"]
    assert lu["etablissement"] == "" and lu["nombre_total"] == 1 and lu["telephone"] == ""


def test_patients_nommes_plus_nombre():
    texte = ("Bonjour, trois bilans à l'EHPAD Les Exemples Fictifs : M. EXEMPLE Paul et deux "
             "autres résidents.")
    lu = ia.lire_message_recu(reponse(
        citation="trois bilans à l EHPAD Les Exemples Fictifs", telephone=None,
        patients=[{"nom": "EXEMPLE", "prenom": "Paul", "naissance": None}]), texte)
    assert lu["nombre_total"] == 3 and len(lu["patients"]) == 1


def test_domicile():
    texte = "Bonjour, je souhaite un bilan à domicile pour ma mère, Mme FICTIVE Jeanne."
    lu = ia.lire_message_recu(reponse(
        citation="je souhaite un bilan à domicile", etablissement="domicile", nombre_bilans=None,
        patients=[{"nom": "FICTIVE", "prenom": "Jeanne", "naissance": None}]), texte)
    assert lu["domicile"] is True and lu["etablissement"] == ""


@pytest.mark.parametrize("donnees", [None, "texte", [], {"patients": "x"}])
def test_reponse_illisible(donnees):
    assert ia.lire_message_recu(donnees, VOCAL)["demande"] is False


def test_citation_et_nombre():
    assert ia.citation_dans("Trois BILANS de déglutition", VOCAL)
    assert not ia.citation_dans("bilans", VOCAL)            # trop courte
    assert ia.nombre_dans(3, VOCAL) and not ia.nombre_dans(5, VOCAL)
    assert ia.telephones_du_texte("Tél. 01.23.45.67.89 ou 0612345678") == ["0123456789",
                                                                           "0612345678"]
