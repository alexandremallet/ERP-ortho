"""Écrans de capture sans impasse (retours des essais sur la Surface du 22/11/2026 : après
le choix d'un PDF, « le logiciel s'est totalement obscurci et on n'avait plus la main »).

- « Ouvrir en grand » : une page de l'application avec le menu et un bouton de retour,
  jamais le PDF seul (dans la fenêtre de l'application, ni barre d'adresse ni « retour »).
- Erreur imprévue pendant l'enregistrement : affichée en clair dans la page de capture
  (menu, bouton d'enregistrement), notée comme incident, rien d'enregistré.
- Caméra : bouton « Changer de caméra » présent dans la capture (D97).

Données fictives seulement.
"""
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes import jour_j
from apps.actes.models import NOM_A_IDENTIFIER, CanalDemande, Demande, Nomenclature
from apps.ordonnances import services
from apps.ordonnances.models import Ordonnance
from apps.socle.models import Incident
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4\n% ordonnance fictive\n%%EOF\n"


def _page(client, url) -> str:
    reponse = client.get(url)
    assert reponse.status_code == 200, url
    return reponse.content.decode()


def test_ouvrir_en_grand_reste_dans_l_application(connecte, lieu, creer_patient,  # noqa: F811
                                                  importer):
    ordonnance = importer(creer_patient(lieu), contenu=PDF, nom="ordonnance.pdf")
    fiche = _page(connecte, reverse("ordonnances:fiche", args=[ordonnance.pk]))
    url_scan = reverse("ordonnances:scan", args=[ordonnance.pk])
    url_grand = reverse("ordonnances:scan_grand", args=[ordonnance.pk])
    assert f'href="{url_grand}"' in fiche
    assert 'target="_blank"' not in fiche.split('class="visionneuse"')[1].split("</section>")[0]
    assert f'<a href="{url_scan}"' not in fiche  # jamais le PDF seul dans la fenêtre
    page = _page(connecte, url_grand)
    assert f'<iframe class="scan scan-pdf scan-grand" src="{url_scan}"' in page
    assert page.count(reverse("ordonnances:fiche", args=[ordonnance.pk])) >= 2
    assert "← Retour à l'ordonnance" in page
    assert 'class="navigation"' in page  # le menu de l'application est là


def test_ouvrir_en_grand_image_et_fichier_altere(connecte, lieu, creer_patient,  # noqa: F811
                                                 importer):
    image = importer(creer_patient(lieu))
    page = _page(connecte, reverse("ordonnances:scan_grand", args=[image.pk]))
    assert '<img class="scan scan-grand"' in page and "<iframe" not in page
    altere = importer(creer_patient(lieu), contenu=PDF, nom="ordonnance.pdf")
    altere.document.chemin_absolu.write_bytes(b"%PDF-1.4 modifie")
    page = _page(connecte, reverse("ordonnances:scan_grand", args=[altere.pk]))
    assert "altéré" in page and "<iframe" not in page
    assert "← Retour à l'ordonnance" in page


def test_erreur_imprevue_affichee_dans_la_capture(connecte, lieu, creer_patient,  # noqa: F811
                                                  monkeypatch):
    patient = creer_patient(lieu)

    def panne(*args, **kwargs):
        raise RuntimeError("panne fictive")

    monkeypatch.setattr(services, "importer_ordonnance", panne)
    reponse = connecte.post(reverse("ordonnances:nouvelle"), {
        "patient": patient.pk,
        "fichier": SimpleUploadedFile("ordonnance.pdf", PDF, content_type="application/pdf")})
    assert reponse.status_code == 500
    page = reponse.content.decode()
    assert "erreur inattendue" in page and "panne fictive" not in page
    assert "Enregistrer l'ordonnance" in page and 'class="navigation"' in page
    assert not Ordonnance.objects.exists()
    incident = Incident.objects.get()
    assert incident.type_exception.endswith("RuntimeError")
    assert incident.chemin == reverse("ordonnances:nouvelle")


def test_erreur_imprevue_affichee_dans_le_scan_de_la_journee(connecte, lieu,  # noqa: F811
                                                             grille, monkeypatch):
    bilan = Nomenclature.objects.get(code=CODE_BILAN)
    demande = dem.creer_demande(date=DATE_ACTE - timedelta(days=5), canal=CanalDemande.REPONDEUR,
                                nom_patient_libre=NOM_A_IDENTIFIER, lieu=lieu,
                                nomenclature_prevue=bilan)
    dem.planifier([demande], DATE_ACTE, lieu)

    def panne(*args, **kwargs):
        raise RuntimeError("panne fictive")

    monkeypatch.setattr(jour_j, "garder_photo", panne)
    reponse = connecte.post(reverse("actes:journee_scanner", args=[demande.pk]), {
        "fichier": SimpleUploadedFile("ordonnance.pdf", PDF, content_type="application/pdf")})
    assert reponse.status_code == 500
    page = reponse.content.decode()
    assert "erreur inattendue" in page and "panne fictive" not in page
    assert "Garder cette ordonnance" in page and "← Retour à Ma journée" in page
    assert Demande.objects.get(pk=demande.pk).photo_ordonnance_id is None
    assert Incident.objects.count() == 1


def test_capture_propose_de_changer_de_camera(connecte, lieu, creer_patient):  # noqa: F811
    patient = creer_patient(lieu)
    page = _page(connecte, reverse("ordonnances:nouvelle") + f"?patient={patient.pk}")
    assert "data-camera-changer hidden" in page and "Changer de caméra" in page
