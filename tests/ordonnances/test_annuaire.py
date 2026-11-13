"""Annuaire Santé et demandes aux médecins (brief §6.3 « Envoi », §6.11 « Tâche d'appel »,
§9) : sans e-mail ni Apicrypt, la tâche d'appel s'ouvre toujours ; l'annuaire local
aide l'appel (numéro du site) et propose de compléter la fiche, sans jamais rien écrire
sans le clic « Reprendre sur la fiche ». Données entièrement fictives."""
import json

import pytest
from django.forms.models import model_to_dict
from django.urls import reverse

from apps.actes.models import Acte
from apps.documents.models import Envoi, StatutEnvoi
from apps.ordonnances import demandes
from apps.ordonnances.models import DemandeMedecin, StatutDemande
from apps.referentiels import annuaire
from apps.referentiels.models import Contact
from apps.socle.models import Journal, Tache
from connecteurs.annuaire import (ecrire_fichier_mssante, ecrire_fichier_personnes,
                                  ligne_mssante, ligne_personne)
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db

RPPS = "19999990101"
RPPS_HOMONYME = "19999990102"


@pytest.fixture
def importer_annuaire(tmp_path):
    def _importer(personnes, mssante=()):
        p = ecrire_fichier_personnes(tmp_path / "personnes.txt", personnes)
        m = ecrire_fichier_mssante(tmp_path / "mssante.txt", mssante)
        return annuaire.importer(personnes=p, mssante=m)

    return _importer


def _ligne(medecin, rpps=RPPS, **champs):
    valeurs = {"raison_sociale": "Cabinet fictif des Lilas", "numero_voie": "5", "type_voie": "Rue",
               "voie": "des Exemples", "code_postal": "99001", "commune": "Villefictive",
               "telephone": "0100000101", **champs}
    return ligne_personne(rpps=rpps, nom=medecin.nom.upper(), prenom=medecin.prenom, **valeurs)


@pytest.fixture
def en_attente(lieu, creer_patient, creer_acte, ordonnance_controlee):
    """Un acte du médecin, ordonnance sans signature : en attente (E)."""

    def _faire(medecin):
        patient = creer_patient(lieu)
        acte = creer_acte(patient, prescripteur=medecin)
        ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, signature_presente=False)
        return Acte.objects.get(pk=acte.pk)

    return _faire


def _sans_telephone(medecin):
    """Médecin fictif sans aucun numéro (la fixture en pose un au secrétariat)."""
    Contact.objects.filter(pk=medecin.pk).update(telephone_secretariat="")
    return Contact.objects.get(pk=medecin.pk)


def _demande_sans_canal(medecin, en_attente, utilisateur=None):
    acte = en_attente(medecin)
    demande = demandes.preparer_demandes()[0]
    assert demandes.preparer_envoi(demande, utilisateur) is None
    return acte, DemandeMedecin.objects.get(pk=demande.pk)


# --- Proposition ---------------------------------------------------------------------------


def test_medecin_avec_rpps_fiche_trouvee(creer_medecin, importer_annuaire):
    medecin = creer_medecin(rpps=RPPS)
    # Nom différent dans l'annuaire : seul le RPPS rattache.
    importer_annuaire([ligne_personne(rpps=RPPS, nom="NOMDIFFERENTFICTIF", prenom="Autre",
                                      telephone="0100000101")],
                      [ligne_mssante(rpps=RPPS, adresse="x.fictif@interop-mssante.apicrypt.org")])
    fiche = demandes.rechercher_adresse_annuaire(medecin)
    assert fiche is not None and fiche.rpps == RPPS
    assert fiche.telephones == ("0100000101",)
    assert fiche.adresses_mssante == ("x.fictif@interop-mssante.apicrypt.org",)
    assert fiche.apicrypt_interop is True


def test_sans_rpps_un_seul_homonyme_fiche_trouvee(creer_medecin, importer_annuaire):
    medecin = creer_medecin()
    importer_annuaire([_ligne(medecin)])
    fiche = demandes.rechercher_adresse_annuaire(medecin)
    assert fiche is not None and fiche.rpps == RPPS and fiche.apicrypt_interop is False


def test_plusieurs_homonymes_pas_de_proposition_automatique(creer_medecin, importer_annuaire,
                                                            en_attente):
    medecin = creer_medecin()
    importer_annuaire([_ligne(medecin), _ligne(medecin, rpps=RPPS_HOMONYME, telephone="0100000102",
                                               code_postal="99002")])
    assert demandes.rechercher_adresse_annuaire(medecin) is None
    _, demande = _demande_sans_canal(medecin, en_attente)
    fiche = demandes.fiche_appel(demande)
    assert fiche["annuaire"].homonymes
    assert [c.fiche.rpps for c in fiche["annuaire"].candidats] == [RPPS, RPPS_HOMONYME]
    assert fiche["numeros_annuaire"] == []


def test_annuaire_absent_aucune_erreur(creer_medecin, en_attente):
    medecin = creer_medecin()
    assert demandes.rechercher_adresse_annuaire(medecin) is None
    _, demande = _demande_sans_canal(medecin, en_attente)
    fiche = demandes.fiche_appel(demande)
    assert fiche["annuaire"].absent and fiche["numeros_annuaire"] == []
    assert fiche["numero"] == medecin.telephone_secretariat


def test_tache_d_appel_toujours_ouverte_meme_si_l_annuaire_connait_le_medecin(
        creer_medecin, importer_annuaire, en_attente, donnees):
    medecin = _sans_telephone(creer_medecin())
    importer_annuaire([_ligne(medecin)], [ligne_mssante(rpps=RPPS, adresse="dr@mssante.invalid")])
    avant = model_to_dict(medecin)
    acte, demande = _demande_sans_canal(medecin, en_attente)
    tache = Tache.objects.get(cle=demandes.cle_appel(medecin.pk))
    assert tache.ouverte and tache.type == Tache.Type.APPEL
    assert demande.tache_appel_id == tache.pk and demande.envoi is None
    assert not Envoi.objects.exists()
    fiche = demandes.fiche_appel(demande)
    assert fiche["numero"] == "" or fiche["numero"] is None
    assert fiche["numeros_annuaire"] == [("Cabinet fictif des Lilas", "0100000101")]
    assert fiche["annuaire"].fiche.rpps == RPPS
    assert acte.patient.nom not in json.dumps([c.fiche.nom for c in fiche["annuaire"].candidats])
    medecin.refresh_from_db()
    assert model_to_dict(medecin) == avant  # rien n'est écrit d'office


def test_adresse_mssante_reprise_prepare_l_envoi_sans_rien_envoyer(creer_medecin,
                                                                   importer_annuaire,
                                                                   en_attente, utilisateur):
    """Décision D22 : MSSanté est un moyen de contact. L'adresse reprise de l'annuaire
    prépare l'envoi « à confirmer » (rien ne part) ; l'utilisatrice l'enverra depuis sa
    messagerie MSSanté puis le notera envoyé."""
    medecin = creer_medecin()
    importer_annuaire([_ligne(medecin)], [ligne_mssante(rpps=RPPS, adresse="dr@mssante.invalid")])
    _, demande = _demande_sans_canal(medecin, en_attente)
    annuaire.reprendre(medecin, rpps=RPPS, champ="adresse_mssante", choix="dr@mssante.invalid",
                       utilisateur=utilisateur)
    medecin.refresh_from_db()
    assert medecin.adresse_mssante == "dr@mssante.invalid"
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.A_ENVOYER
    assert demande.envoi is not None and demande.envoi.canal == "mssante"
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    assert not Envoi.objects.exclude(statut=StatutEnvoi.A_CONFIRMER).exists()
    assert not Tache.objects.get(cle=demandes.cle_appel(medecin.pk)).ouverte
    entree = Journal.objects.get(action="annuaire_reprise")
    assert entree.utilisateur_id == utilisateur.pk and entree.detail["champ"] == "adresse_mssante"
    assert "dr@mssante.invalid" not in json.dumps(entree.detail)


# --- Écran : fiche d'appel ------------------------------------------------------------------


def test_fiche_d_appel_affiche_l_annuaire_et_reprend_par_clic(
        connecte, creer_medecin, importer_annuaire, en_attente, utilisateur):  # noqa: F811
    medecin = _sans_telephone(creer_medecin())
    importer_annuaire([_ligne(medecin)], [ligne_mssante(rpps=RPPS, adresse="dr@mssante.invalid")])
    _, demande = _demande_sans_canal(medecin, en_attente)
    url = reverse("ordonnances:demande", args=[demande.pk])
    avant = model_to_dict(medecin)
    page = connecte.get(url).content.decode()
    assert 'id="fiche-appel"' in page and "Annuaire Santé" in page
    assert 'href="tel:0100000101"' in page and "(Annuaire Santé)" in page
    assert "Reprendre sur la fiche" in page and RPPS in page
    medecin.refresh_from_db()
    assert model_to_dict(medecin) == avant

    reponse = connecte.post(reverse("referentiels:annuaire_reprendre", args=[medecin.pk]),
                            {"rpps": RPPS, "champ": "telephone_secretariat", "choix": "0100000101",
                             "retour": url})
    assert reponse.status_code == 302 and reponse["Location"] == url
    medecin.refresh_from_db()
    assert medecin.telephone_secretariat == "0100000101"
    page = connecte.get(url).content.decode()
    assert "Secrétariat 0100000101" in page
    assert not Envoi.objects.exists()  # le téléphone n'est pas un canal d'envoi


def test_fiche_d_appel_homonymes_listes(connecte, creer_medecin, importer_annuaire,  # noqa: F811
                                        en_attente):
    medecin = creer_medecin()
    importer_annuaire([_ligne(medecin), _ligne(medecin, rpps=RPPS_HOMONYME, code_postal="99002",
                                               telephone="0100000102")])
    _, demande = _demande_sans_canal(medecin, en_attente)
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert "2 médecins de ce nom" in page and RPPS in page and RPPS_HOMONYME in page


def test_fiche_d_appel_sans_annuaire(connecte, creer_medecin, en_attente):  # noqa: F811
    medecin = creer_medecin()
    _, demande = _demande_sans_canal(medecin, en_attente)
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert 'id="fiche-appel"' in page and "non importé" in page


def test_fiche_d_appel_exige_une_session(client, utilisateur, creer_medecin, en_attente):  # noqa: F811
    medecin = creer_medecin()
    _, demande = _demande_sans_canal(medecin, en_attente)
    reponse = client.get(reverse("ordonnances:demande", args=[demande.pk]))
    assert reponse.status_code == 302 and "connexion" in reponse["Location"]
