"""Décision D112 du 22/11/2026 : un problème enregistré (incident) est signalé sur l'accueil
(« 2 problèmes à voir ») avec un lien vers Plus → Journal ; « Vu » le fait disparaître.

Données fictives ; dossier des journaux temporaire.
"""
import pytest
from django.urls import reverse

from apps.socle import journaux
from apps.socle.models import Incident

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def dossier_journaux(settings, tmp_path):
    settings.JOURNAUX_DIR = tmp_path / "journaux"


def _incident():
    try:
        raise RuntimeError("panne fictive")
    except RuntimeError as erreur:
        return journaux.noter_incident(journaux.ORIGINE_ENTRETIEN, erreur, chemin="essai")


def test_rien_sans_incident(connecte):
    assert journaux.problemes_a_voir() is None
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "à voir" not in html


def test_accueil_signale_les_problemes_puis_vu(connecte):
    _incident()
    _incident()
    avertissement = journaux.problemes_a_voir()
    assert avertissement.message.startswith("2 problèmes à voir")
    lien = reverse("socle:journal") + "#incidents"
    assert avertissement.url == lien
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "2 problèmes à voir" in html and f'href="{lien}"' in html

    premier = Incident.objects.order_by("pk").first()
    connecte.post(reverse("socle:journal_incident_vu"), {"incident": premier.pk})
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "1 problème à voir" in html and "marquez-le « Vu »" in html

    connecte.post(reverse("socle:journal_incident_vu"), {"tous": "1"})
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "problème à voir" not in html and "problèmes à voir" not in html
    assert Incident.objects.count() == 2                     # rien n'est effacé
