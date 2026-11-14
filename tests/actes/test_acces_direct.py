"""Accès direct masqué (décision de l'utilisateur du 14/11/2026 : « Non pas d'accès direct »)
— données fictives.

Réglage « Proposer l'accès direct (bilan sans ordonnance) » désactivé par défaut : aucun
écran ne propose le choix, le service refuse un nouvel acte en accès direct ; les actes déjà
enregistrés en accès direct restent lisibles et calculés ; réglage activé : comme avant.
"""
import html
import re
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    CanalDemande,
    EtatOrdonnance,
    ParametresDemandes,
    ZoneALDOrdonnance,
)
from apps.actes.reglages import (
    CODE_ACCES_DIRECT_FERME,
    MESSAGE_ACCES_DIRECT_FERME,
    acces_direct_autorise,
    acces_direct_propose,
    regler_acces_direct,
)
from apps.actes.services import enregistrer_acte
from apps.referentiels.models import ALD
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import DATE_ACTE

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
# Toute mention du choix, quelle que soit sa forme (libellé, valeur, identifiant).
MOTIF_ACCES_DIRECT = re.compile(r"acc[eè]s[ _-]direct", re.IGNORECASE)


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


def _direct(patient, **kwargs):
    valeurs = {"base_prise_en_charge": BasePriseEnCharge.ACCES_DIRECT,
               "etat_ordonnance": EtatOrdonnance.ABSENTE,
               "zone_ald_ordonnance": ZoneALDOrdonnance.VIDE}
    valeurs.update(kwargs)
    return valeurs


def _page(client, url) -> str:
    reponse = client.get(url)
    assert reponse.status_code == 200, (url, reponse.status_code)
    return html.unescape(reponse.content.decode())


# --- Réglage ----------------------------------------------------------------------------------


def test_reglage_desactive_par_defaut(db):
    assert acces_direct_propose() is False
    assert not ParametresDemandes.objects.exists()  # la lecture ne crée rien
    assert ParametresDemandes.charger().acces_direct_propose is False


def test_regler_trace_au_journal(db):
    regler_acces_direct(True)
    assert acces_direct_propose() is True
    regler_acces_direct(True)  # sans changement : pas de seconde trace
    assert Journal.objects.filter(action="modification",
                                  detail__champ="acces_direct_propose").count() == 1
    regler_acces_direct(False)
    assert acces_direct_propose() is False


def test_reglage_sur_l_ecran_des_parametres(connecte):  # noqa: F811
    page = _page(connecte, reverse("actes:parametres_demandes"))
    assert "Proposer l'accès direct (bilan sans ordonnance)" in page
    assert "id_acces_direct_propose" in page or "acces_direct_propose" in page


# --- Service ------------------------------------------------------------------------------------


def test_service_refuse_un_nouvel_acte_en_acces_direct(creer_acte, creer_patient, lieu):
    patient = creer_patient(lieu)
    with pytest.raises(ValidationError) as erreur:
        creer_acte(patient, **_direct(patient))
    assert erreur.value.code == CODE_ACCES_DIRECT_FERME
    assert erreur.value.messages == [MESSAGE_ACCES_DIRECT_FERME]
    assert "choisissez « Ordonnance »" in MESSAGE_ACCES_DIRECT_FERME
    assert not Acte.objects.exists()


def test_service_refuse_le_passage_en_acces_direct(creer_acte, creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu))
    acte.base_prise_en_charge = BasePriseEnCharge.ACCES_DIRECT
    with pytest.raises(ValidationError) as erreur:
        enregistrer_acte(acte)
    assert erreur.value.code == CODE_ACCES_DIRECT_FERME
    acte.refresh_from_db()
    assert acte.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE


def test_reglage_active_comme_avant(creer_acte, creer_patient, lieu):
    regler_acces_direct(True)
    patient = creer_patient(lieu)
    acte = creer_acte(patient, **_direct(patient))
    assert acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT
    assert acte.circuit == "D"


def test_bloc_autorise_pour_la_reprise(creer_acte, creer_patient, lieu):
    patient = creer_patient(lieu)
    with acces_direct_autorise():
        acte = creer_acte(patient, **_direct(patient))
    assert acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT
    with pytest.raises(ValidationError):
        creer_acte(creer_patient(lieu), **_direct(patient))


def test_acte_ancien_reste_modifiable_et_calcule(creer_acte, creer_patient, lieu):
    """Un acte enregistré en accès direct AVANT la décision : on ne réécrit pas l'historique."""
    patient = creer_patient(lieu, ald=ALD.OUI)
    with acces_direct_autorise():
        ancien = creer_acte(patient, **_direct(patient, ald_en_rapport_declare=True))
    assert ancien.circuit == "C"
    montant = ancien.montant_acte
    ancien.carte_vitale = False
    ancien = enregistrer_acte(ancien)  # réglage désactivé : modification permise
    assert ancien.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT
    assert ancien.circuit == "F" and ancien.montant_acte == montant
    ancien.carte_vitale = True
    ancien = enregistrer_acte(ancien)
    assert ancien.circuit == "C" and ancien.part_cpam >= montant  # 100 %, déplacement compris


# --- Écrans -------------------------------------------------------------------------------------


def test_aucun_ecran_ne_propose_le_choix(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    demande = dem.creer_demande(date=DATE_ACTE, canal=CanalDemande.EMAIL, patient=patient)
    pages = [
        reverse("actes:visites"),
        reverse("actes:visite", args=[acte.visite_id]),
        reverse("actes:acte", args=[acte.pk]),
        reverse("actes:demandes"),
        reverse("actes:demande", args=[demande.pk]),
        reverse("actes:nouvelle_demande") + f"?lieu={lieu.pk}",
        reverse("actes:journee", args=[DATE_ACTE]),
        reverse("soins2000:liste") + "?statut=tous",
    ]
    for url in pages:
        page = _page(connecte, url)
        assert not MOTIF_ACCES_DIRECT.search(page), url
    # Le champ « Base de prise en charge » n'est pas affiché : un seul choix possible.
    assert f"ed-actes-acte-{acte.pk}-base_prise_en_charge" not in _page(
        connecte, reverse("actes:acte", args=[acte.pk]))


def test_ecran_refuse_l_acces_direct_avec_le_message(connecte, creer_acte, creer_patient,  # noqa: F811
                                                     lieu):
    acte = creer_acte(creer_patient(lieu))
    reponse = connecte.post(reverse("actes:champ_acte", args=[acte.pk, "base_prise_en_charge"]),
                            {f"acte-{acte.pk}-base_prise_en_charge": "acces_direct"}, **HX)
    assert reponse.status_code == 422
    assert "n&#x27;est pas proposé" in reponse.content.decode() or \
        "n'est pas proposé" in reponse.content.decode()
    acte.refresh_from_db()
    assert acte.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE


def test_reglage_active_l_ecran_propose_le_choix(connecte, creer_acte, creer_patient,  # noqa: F811
                                                 lieu):
    regler_acces_direct(True)
    acte = creer_acte(creer_patient(lieu))
    page = _page(connecte, reverse("actes:acte", args=[acte.pk]))
    assert 'value="acces_direct"' in page
    assert f'id="acte-{acte.pk}-groupe-acces-direct"' in page


def test_acte_ancien_toujours_affiche(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    patient = creer_patient(lieu, ald=ALD.OUI)
    with acces_direct_autorise():
        ancien = creer_acte(patient, **_direct(patient, ald_en_rapport_declare=True))
    page = _page(connecte, reverse("actes:acte", args=[ancien.pk]))
    # Son état reste lisible tel qu'enregistré, avec la question ALD qui lui est propre.
    assert re.search(r'value="acces_direct"[^>]*checked', page)
    assert f"ed-actes-acte-{ancien.pk}-ald_en_rapport_declare" in page
    fiche = _page(connecte, reverse("soins2000:fiche", args=[ancien.pk]))
    assert "Accès direct : sans ordonnance" in fiche
    journee = _page(connecte, reverse("actes:journee", args=[DATE_ACTE]))
    assert "Sans ordonnance (accès direct, enregistré avant)" in journee

    # Il peut repasser sur ordonnance ; il ne peut plus revenir en accès direct.
    nom = f"acte-{ancien.pk}-base_prise_en_charge"
    url = reverse("actes:champ_acte", args=[ancien.pk, "base_prise_en_charge"])
    assert connecte.post(url, {nom: "ordonnance"}, **HX).status_code == 200
    assert connecte.post(url, {nom: "acces_direct"}, **HX).status_code == 422
    ancien.refresh_from_db()
    assert ancien.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE
