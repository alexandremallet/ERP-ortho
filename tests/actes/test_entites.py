"""Site à plusieurs entités de facturation (EHPAD, SMR) : le rattachement du patient est
demandé avant tout nouvel acte (décision D12) — données fictives."""
import html as html_texte
import re
from datetime import date
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes.models import Acte, CanalDemande, Nomenclature, StatutDemande, TypeActe, Visite
from apps.actes.services import CODE_ENTITE_A_CHOISIR, enregistrer_acte
from apps.referentiels.models import EntiteFacturation, Lieu, ModeFacturation
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture
def site(creer_lieu):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD fictif des Essais")
    smr = EntiteFacturation.objects.create(lieu=lieu, nom="SMR fictif des Essais")
    return lieu, ehpad, smr


def _acte(patient, **kwargs):
    valeurs = {"date": DATE_ACTE, "type": TypeActe.BILAN_INITIAL,
               "nomenclature": Nomenclature.objects.get(code=CODE_BILAN), "carte_vitale": True}
    valeurs.update(kwargs)
    return Acte(patient=patient, **valeurs)


def _fenetre(html: str) -> str:
    trouve = re.search(r"<dialog[^>]*data-fenetre-obligatoire.*?</dialog>", html, re.S)
    assert trouve, "fenêtre de choix absente"
    return html_texte.unescape(trouve.group(0))


# --- Garde-fou du service ---------------------------------------------------------------


def test_service_refuse_un_acte_sans_entite(site, creer_patient, grille):
    lieu, ehpad, _smr = site
    patient = creer_patient(lieu)
    with pytest.raises(ValidationError) as erreur:
        enregistrer_acte(_acte(patient))
    assert erreur.value.code == CODE_ENTITE_A_CHOISIR
    assert "EHPAD fictif des Essais" in erreur.value.messages[0]
    assert not Acte.objects.exists()

    patient.entite_facturation = ehpad
    patient.save()
    acte = enregistrer_acte(_acte(patient))
    assert acte.circuit == "B"


def test_lieu_a_une_seule_entite_inchange(creer_lieu, creer_patient, grille):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    EntiteFacturation.objects.create(lieu=lieu, nom="Seule entité fictive")
    acte = enregistrer_acte(_acte(creer_patient(lieu)))
    assert acte.pk is not None and acte.circuit == "A"


def test_une_entite_archivee_ne_compte_pas(site, creer_patient, grille):
    lieu, _ehpad, smr = site
    smr.archiver()
    acte = enregistrer_acte(_acte(creer_patient(lieu)))
    assert acte.pk is not None


def test_un_acte_existant_reste_modifiable(site, creer_patient, grille):
    # Acte d'avant la décision : il se modifie encore, seul un NOUVEL acte est bloqué.
    lieu, ehpad, _smr = site
    patient = creer_patient(lieu)
    patient.entite_facturation = ehpad
    patient.save()
    acte = enregistrer_acte(_acte(patient))
    type(patient).objects.filter(pk=patient.pk).update(entite_facturation=None)
    acte = Acte.objects.get(pk=acte.pk)
    acte.carte_vitale = False
    assert enregistrer_acte(acte).carte_vitale is False


# --- Ajout rapide sur la visite --------------------------------------------------------------


def _visite(client, lieu) -> Visite:
    client.post(reverse("actes:nouvelle_visite"), {"date": DATE_ACTE.isoformat(), "lieu": lieu.pk})
    return Visite.objects.get(date=DATE_ACTE, lieu=lieu)


def test_ajout_d_acte_bloque_puis_cree_apres_le_choix(connecte, site, creer_patient,  # noqa: F811
                                                       grille):
    lieu, ehpad, smr = site
    patient = creer_patient(lieu)
    visite = _visite(connecte, lieu)
    donnees = {"patient": patient.pk, "type": TypeActe.BILAN_INITIAL,
               "nomenclature": Nomenclature.objects.get(code=CODE_BILAN).pk}
    url = reverse("actes:ajouter_acte", args=[visite.pk])

    reponse = connecte.post(url, donnees)
    assert reponse.status_code == 200
    assert not Acte.objects.exists()
    fenetre = _fenetre(reponse.content.decode())
    assert f"{lieu} facture séparément : EHPAD fictif des Essais, SMR fictif des Essais." in fenetre
    assert f"À laquelle rattacher {patient.reference} ?" in fenetre
    for entite in (ehpad, smr):
        assert f'name="entite" value="{entite.pk}"' in fenetre
    assert f'action="{url}"' in fenetre
    assert f'name="patient" value="{patient.pk}"' in fenetre  # la saisie est renvoyée telle quelle
    assert "Annuler l'ajout de l'acte" in fenetre
    assert f'href="{reverse("actes:visite", args=[visite.pk])}"' in fenetre

    # Une entité d'un autre lieu ne vaut pas choix.
    autre = EntiteFacturation.objects.create(
        lieu=Lieu.objects.create(nom_affichage="Autre lieu fictif"), nom="Entité étrangère")
    assert connecte.post(url, {**donnees, "entite": autre.pk}).status_code == 200
    assert not Acte.objects.exists()

    reponse = connecte.post(url, {**donnees, "entite": smr.pk})
    assert reponse.status_code == 302
    acte = Acte.objects.get()
    patient.refresh_from_db()
    assert patient.entite_facturation == smr
    assert acte.patient == patient
    assert Journal.objects.filter(action="patient_entite", objet_id=patient.pk,
                                  detail__entite=smr.pk).exists()


def test_creer_l_acte_depuis_une_demande_demande_l_entite(connecte, site, creer_patient,  # noqa: F811
                                                          grille):
    lieu, ehpad, _smr = site
    patient = creer_patient(lieu)
    bilan = Nomenclature.objects.get(code=CODE_BILAN)
    demande = dem.creer_demande(date=date(2026, 2, 20), canal=CanalDemande.EMAIL, patient=patient,
                                nomenclature_prevue=bilan)
    dem.planifier([demande], DATE_ACTE, lieu)
    url = reverse("actes:creer_acte_demande", args=[demande.pk])

    reponse = connecte.post(url)
    assert reponse.status_code == 200
    fenetre = _fenetre(reponse.content.decode())
    assert f'action="{url}"' in fenetre
    assert not Acte.objects.exists()
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.PLANIFIEE

    reponse = connecte.post(url, {"entite": ehpad.pk})
    assert reponse.status_code == 302
    acte = Acte.objects.get()
    patient.refresh_from_db()
    assert patient.entite_facturation == ehpad
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.REALISEE and demande.acte == acte


def test_la_fiche_demande_force_le_choix(connecte, site, creer_patient):  # noqa: F811
    lieu, ehpad, _smr = site
    patient = creer_patient(lieu)
    demande = dem.creer_demande(date=date(2026, 2, 20), canal=CanalDemande.EMAIL, patient=patient)
    page = connecte.get(reverse("actes:demande", args=[demande.pk])).content.decode()
    fenetre = _fenetre(page)
    assert reverse("referentiels:patient_entite", args=[patient.pk]) in fenetre
    # Pas d'annulation : le patient existe déjà ; seule autre sortie, corriger son lieu.
    assert "Annuler" not in fenetre
    assert "Ce n'est pas son lieu de vie : ouvrir sa fiche" in fenetre
    assert reverse("referentiels:patient", args=[patient.pk]) in fenetre
    reponse = connecte.post(reverse("referentiels:patient_entite", args=[patient.pk]),
                            {"entite": ehpad.pk,
                             "retour": reverse("actes:demande", args=[demande.pk])})
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("actes:demande", args=[demande.pk])
    patient.refresh_from_db()
    assert patient.entite_facturation == ehpad
    page = connecte.get(reverse("actes:demande", args=[demande.pk])).content.decode()
    assert "data-fenetre-obligatoire" not in page


def test_lieu_a_une_entite_pas_de_fenetre(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    EntiteFacturation.objects.create(lieu=lieu, nom="Seule entité fictive")
    patient = creer_patient(lieu)
    visite = _visite(connecte, lieu)
    reponse = connecte.post(reverse("actes:ajouter_acte", args=[visite.pk]), {
        "patient": patient.pk, "type": TypeActe.BILAN_INITIAL,
        "nomenclature": Nomenclature.objects.get(code=CODE_BILAN).pk})
    assert reponse.status_code == 302
    assert Acte.objects.count() == 1
