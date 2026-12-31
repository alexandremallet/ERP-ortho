"""Décisions du 23/11/2026 — données fictives seulement (lieux, patients inventés).

- D136 : à chaque ajout d'un bilan, on choisit « Premier bilan » ou « Renouvellement » ;
  rien n'est coché d'office et l'ajout est refusé tant que ce n'est pas fait. Le choix
  règle le type de l'acte (donc son montant) dès sa création ; il reste modifiable. Les
  bilans préparés d'office gardent « premier bilan », changeable d'un toucher sur la carte.
- D137 : l'attestation de droits se note avant et après le bilan, comme la carte Vitale.
"""
import html
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes import jour_j
from apps.actes import services as services_actes
from apps.actes.models import (
    Acte,
    CanalDemande,
    CircuitFacturation,
    Demande,
    EtatOrdonnance,
    Nomenclature,
    TypeActe,
    ZoneALDOrdonnance,
)
from apps.bilans import services as bilans
from apps.bilans.models import Bilan, StatutBilan
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
INITIAL, RENOUVELLEMENT = TypeActe.BILAN_INITIAL, TypeActe.BILAN_RENOUVELLEMENT


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture
def bilan(grille) -> Nomenclature:
    return Nomenclature.objects.get(code=CODE_BILAN)


@pytest.fixture
def visite(lieu, grille):
    return services_actes.visite_pour(DATE_ACTE, lieu)


def _page(client, url=None) -> str:
    reponse = client.get(url or reverse("actes:journee", args=[DATE_ACTE]))
    assert reponse.status_code == 200
    return html.unescape(reponse.content.decode())


def _carte(page: str, cle: str) -> str:
    return re.search(rf'<article[^>]*id="carte-{cle}".*?</article>', page, re.S).group(0)


def _ajouter(client, visite, **donnees):
    return client.post(reverse("actes:journee_ajouter_bilan", args=[visite.pk]), donnees)


def _planifiee(patient, lieu, nomenclature) -> Demande:
    """Demande reçue (e-mail) puis planifiée : personne n'a choisi le type à l'écran."""
    demande = dem.creer_demande(date=date(2026, 2, 24), canal=CanalDemande.EMAIL,
                                patient=patient, lieu=lieu, nomenclature_prevue=nomenclature)
    dem.planifier([demande], DATE_ACTE, lieu)
    demande.refresh_from_db()
    return demande


# --- D136 : « + Ajouter un bilan » dans « Ma journée » -------------------------------------------


def test_ajout_journee_premier_bilan_ou_renouvellement_sans_choix_d_office(connecte, visite,  # noqa: F811
                                                                           bilan):
    page = _page(connecte)
    formulaire = re.search(rf'<form[^>]*id="ajout-bilan-{visite.pk}".*?</form>', page,
                           re.S).group(0)
    radios = re.findall(r'<input type="radio" name="type_bilan"[^>]*>', formulaire)
    assert len(radios) == 2
    assert all("required" in r and "checked" not in r for r in radios)
    assert "Premier bilan" in formulaire and "Renouvellement" in formulaire

    # Sans le choix : refusé, rien n'est créé, message simple.
    avant = Demande.objects.count()
    reponse = _ajouter(connecte, visite, nomenclature=bilan.pk)
    assert reponse.status_code == 302 and Demande.objects.count() == avant
    assert "Choisissez « Premier bilan » ou « Renouvellement »." in _page(connecte)
    # Valeur inconnue : refusée aussi.
    _ajouter(connecte, visite, nomenclature=bilan.pk, type_bilan="seance")
    assert Demande.objects.count() == avant

    _ajouter(connecte, visite, nomenclature=bilan.pk, type_bilan=RENOUVELLEMENT)
    demande = Demande.objects.latest("pk")
    assert demande.type_bilan_prevu == RENOUVELLEMENT and demande.sans_nom
    carte = _carte(_page(connecte), f"demande-{demande.pk}")
    assert re.search(r'aria-pressed="true" data-type-bilan="bilan_renouvellement"', carte)


def test_ajout_journee_patient_connu_renouvellement_regle_le_montant(connecte, visite, lieu,  # noqa: F811
                                                                     creer_patient, bilan,
                                                                     utilisateur):  # noqa: F811
    patient = creer_patient(lieu)
    _ajouter(connecte, visite, patient=patient.pk, nomenclature=bilan.pk)
    assert not Demande.objects.filter(patient=patient).exists()  # choix obligatoire
    _ajouter(connecte, visite, patient=patient.pk, nomenclature=bilan.pk,
             type_bilan=RENOUVELLEMENT)
    demande = Demande.objects.get(patient=patient)
    acte = jour_j.commencer(demande, utilisateur)
    assert acte.type == RENOUVELLEMENT
    assert acte.montant_acte == Decimal("61.85")  # 23,79 × 2,60

    # Un autre patient, premier bilan : 33,99 × 2,60.
    autre = creer_patient(lieu)
    _ajouter(connecte, visite, patient=autre.pk, nomenclature=bilan.pk, type_bilan=INITIAL)
    acte = jour_j.commencer(Demande.objects.get(patient=autre), utilisateur)
    assert acte.type == INITIAL and acte.montant_acte == Decimal("88.37")


def test_renouvellement_refuse_sans_tarif_de_renouvellement(connecte, visite, grille):  # noqa: F811
    sans = Nomenclature.objects.get(code="BILAN_PREVENTION")
    avant = Demande.objects.count()
    _ajouter(connecte, visite, nomenclature=sans.pk, type_bilan=RENOUVELLEMENT)
    assert Demande.objects.count() == avant
    assert "pas de tarif de renouvellement" in _page(connecte)
    _ajouter(connecte, visite, nomenclature=sans.pk, type_bilan=INITIAL)
    assert Demande.objects.count() == avant + 1


# --- D136 : ajout d'un acte sur la fiche de la visite ------------------------------------------


def test_ajout_acte_visite_type_jamais_coche_d_office(connecte, visite, lieu, creer_patient,  # noqa: F811
                                                      creer_acte, bilan):
    creer_acte(creer_patient(lieu))  # dernier acte du lieu : ne pré-coche plus rien
    page = _page(connecte, reverse("actes:visite", args=[visite.pk]))
    bloc = re.search(r'<fieldset class="champ choix segments ajout-acte-type.*?</fieldset>',
                     page, re.S).group(0)
    radios = re.findall(r'<input type="radio" name="type"[^>]*>', bloc)
    assert len(radios) == 3 and not any("checked" in r for r in radios)
    assert "Premier bilan" in bloc and "Renouvellement" in bloc and "Séance" in bloc

    patient = creer_patient(lieu)
    url = reverse("actes:ajouter_acte", args=[visite.pk])
    reponse = connecte.post(url, {"patient": patient.pk, "nomenclature": bilan.pk})
    assert reponse.status_code == 422 and not Acte.objects.filter(patient=patient).exists()
    assert "Choisissez « Premier bilan », « Renouvellement » ou « Séance »." in html.unescape(
        reponse.content.decode())
    reponse = connecte.post(url, {"patient": patient.pk, "nomenclature": bilan.pk,
                                  "type": RENOUVELLEMENT})
    assert reponse.status_code == 302
    acte = Acte.objects.get(patient=patient)
    assert acte.type == RENOUVELLEMENT and acte.montant_acte == Decimal("61.85")


# --- D136 : bilans préparés d'office, type changeable d'un toucher ------------------------------


def test_demande_recue_garde_premier_bilan_et_se_change_d_un_toucher(connecte, visite, lieu,  # noqa: F811
                                                                    creer_patient, bilan,
                                                                    utilisateur):  # noqa: F811
    demande = _planifiee(creer_patient(lieu), lieu, bilan)
    assert demande.type_bilan_prevu == INITIAL
    carte = _carte(_page(connecte), f"demande-{demande.pk}")
    assert re.search(r'aria-pressed="true" data-type-bilan="bilan_initial"', carte)
    assert re.search(r'aria-pressed="false" data-type-bilan="bilan_renouvellement"', carte)

    url = reverse("actes:journee_type_bilan", args=[demande.pk])
    reponse = connecte.post(url, {"valeur": RENOUVELLEMENT}, **HX)
    assert reponse.status_code == 200
    texte = html.unescape(reponse.content.decode())
    assert "Enregistré ✓" in texte
    assert re.search(r'aria-pressed="true" data-type-bilan="bilan_renouvellement"', texte)
    demande.refresh_from_db()
    assert demande.type_bilan_prevu == RENOUVELLEMENT
    assert Journal.objects.filter(action="demande_type_bilan_prevu", objet_id=demande.pk).exists()
    assert connecte.post(url, {"valeur": "autre"}, **HX).status_code == 422

    # Le bilan commence : l'acte est un renouvellement ; ensuite, le toucher change l'acte.
    acte = jour_j.commencer(demande, utilisateur)
    assert acte.type == RENOUVELLEMENT
    reponse = connecte.post(reverse("actes:journee_geste", args=[acte.pk, "type-bilan"]),
                            {"valeur": INITIAL}, **HX)
    assert reponse.status_code == 200
    acte.refresh_from_db()
    assert acte.type == INITIAL and acte.montant_acte == Decimal("88.37")
    connecte.post(url, {"valeur": RENOUVELLEMENT}, **HX)  # adresse de la demande : sur l'acte
    acte.refresh_from_db()
    assert acte.type == RENOUVELLEMENT and acte.montant_acte == Decimal("61.85")


def test_bilan_vide_saisi_garde_premier_bilan(connecte, visite, lieu, bilan):  # noqa: F811
    """Bilan vide préparé d'office (demande reçue « 3 bilans ») : premier bilan."""
    demande = dem.creer_demande(date=date(2026, 2, 24), canal=CanalDemande.REPONDEUR,
                                nom_patient_libre="Patient à identifier", lieu=lieu,
                                nomenclature_prevue=bilan)
    dem.planifier([demande], DATE_ACTE, lieu)
    carte = _carte(_page(connecte), f"demande-{demande.pk}")
    assert re.search(r'aria-pressed="true" data-type-bilan="bilan_initial"', carte)
    connecte.post(reverse("actes:journee_saisir", args=[demande.pk]),
                  {"nom": "Inventaire", "prenom": "Rose"})
    demande.refresh_from_db()
    assert demande.acte.type == INITIAL


def test_seance_et_acte_facture_sans_choix_de_type(connecte, visite, lieu, creer_patient,  # noqa: F811
                                                   creer_acte):
    from django.utils import timezone

    seance = creer_acte(creer_patient(lieu), type=TypeActe.SEANCE, code="REEDUC_DYSPHAGIES")
    page = _page(connecte)
    assert "data-type-bilan" not in _carte(page, f"acte-{seance.pk}")
    reponse = connecte.post(reverse("actes:journee_geste", args=[seance.pk, "type-bilan"]),
                            {"valeur": RENOUVELLEMENT}, **HX)
    assert reponse.status_code == 422
    seance.refresh_from_db()
    assert seance.type == TypeActe.SEANCE

    facture = creer_acte(creer_patient(lieu))
    Acte.objects.filter(pk=facture.pk).update(fige_le=timezone.now())
    carte = _carte(_page(connecte), f"acte-{facture.pk}")
    assert "data-type-bilan" in carte and "type-bilan/" not in carte
    reponse = connecte.post(reverse("actes:journee_geste", args=[facture.pk, "type-bilan"]),
                            {"valeur": RENOUVELLEMENT}, **HX)
    assert reponse.status_code == 409
    facture.refresh_from_db()
    assert facture.type == INITIAL


def test_renouvellement_ajoute_part_toujours_du_bilan_precedent(connecte, visite, lieu,  # noqa: F811
                                                                creer_patient, creer_acte,
                                                                bilan, utilisateur):  # noqa: F811
    """Brief §6.9 : le choix fait à l'ajout ne casse pas « Partir du bilan précédent »."""
    patient = creer_patient(lieu)
    ancien = creer_acte(patient, date=date(2026, 2, 25))
    precedent = bilans.creer_pour_acte(ancien, utilisateur)
    Bilan.objects.filter(pk=precedent.pk).update(statut=StatutBilan.FINALISE,
                                                 conclusion="Conclusion fictive")
    _ajouter(connecte, visite, patient=patient.pk, nomenclature=bilan.pk,
             type_bilan=RENOUVELLEMENT)
    acte = jour_j.commencer(Demande.objects.get(patient=patient, acte__isnull=True), utilisateur)
    nouveau = Bilan.objects.get(acte=acte)
    assert list(bilans.precedents_possibles(nouveau)) == [Bilan.objects.get(pk=precedent.pk)]
    copie = bilans.copier_pour_renouvellement(precedent, acte, utilisateur)
    assert copie.precedent_id == precedent.pk and copie.conclusion == "Conclusion fictive"


# --- D137 : attestation de droits avant et après le bilan ---------------------------------------


def test_attestation_avant_le_bilan_puis_reportee_sur_l_acte(connecte, visite, lieu,  # noqa: F811
                                                             creer_patient, bilan,
                                                             utilisateur):  # noqa: F811
    demande = _planifiee(creer_patient(lieu), lieu, bilan)
    carte = _carte(_page(connecte), f"demande-{demande.pk}")
    url = reverse("actes:journee_attestation", args=[demande.pk])
    assert f'hx-post="{url}"' in carte and "Attestation de droits" in carte
    for valeur, attendu in (("1", True), ("0", False), ("1", True), ("1", True)):
        reponse = connecte.post(url, {"valeur": valeur}, **HX)
        assert reponse.status_code == 200
        assert "Enregistré ✓" in html.unescape(reponse.content.decode())
        demande.refresh_from_db()
        assert demande.attestation_droits_lue is attendu
    assert Journal.objects.filter(action="demande_attestation", objet_id=demande.pk).count() == 3
    acte = jour_j.commencer(demande, utilisateur)
    assert acte.attestation_droits is True and acte.carte_vitale is False
    # Après le bilan : le même geste s'applique à l'acte, le circuit est recalculé.
    connecte.post(url, {"valeur": "0"}, **HX)
    acte.refresh_from_db()
    assert acte.attestation_droits is False


def test_attestation_sur_un_bilan_vide_et_recalcul_du_circuit(connecte, visite, lieu,  # noqa: F811
                                                              creer_patient, creer_acte, bilan):
    vide = jour_j.ajouter_bilan(visite, bilan)
    carte = _carte(_page(connecte), f"demande-{vide.pk}")
    assert reverse("actes:journee_attestation", args=[vide.pk]) in carte
    assert connecte.post(reverse("actes:journee_attestation", args=[vide.pk]),
                         {"valeur": "1"}, **HX).status_code == 200
    vide.refresh_from_db()
    assert vide.attestation_droits_lue is True

    # Sur un acte : sans pièce, facture totale (F) ; l'attestation le fait passer en D.
    acte = creer_acte(creer_patient(lieu), carte_vitale=False,
                      etat_ordonnance=EtatOrdonnance.CONFORME,
                      zone_ald_ordonnance=ZoneALDOrdonnance.HORS_ALD)
    assert acte.circuit == CircuitFacturation.F
    carte = _carte(_page(connecte), f"acte-{acte.pk}")
    assert reverse("actes:journee_geste", args=[acte.pk, "attestation"]) in carte
    connecte.post(reverse("actes:journee_geste", args=[acte.pk, "attestation"]),
                  {"valeur": "1"}, **HX)
    acte.refresh_from_db()
    assert acte.circuit == CircuitFacturation.D
