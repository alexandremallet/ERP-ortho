"""Écrans principaux : chaque champ a un libellé (toujours vérifié) ; cibles tactiles
≥ 44 × 44 px et aucun défilement horizontal (vérifiés sur demande, ``ORTHO_MESURE_CIBLES=1``,
après l'habillage définitif : ces mesures dépendent de la feuille de style)."""
import os

import pytest

from .tactile import champs_sans_libelle, cibles_trop_petites, defilement_horizontal

pytestmark = pytest.mark.interface

MESURER = os.environ.get("ORTHO_MESURE_CIBLES") == "1"


def _ecrans():
    from apps.actes.models import Acte, Visite
    from apps.bilans.models import Bilan
    from apps.facturation.models import Facture
    from apps.ordonnances.models import DemandeMedecin, Ordonnance
    from apps.referentiels.models import Patient
    from apps.soins2000.models import SaisieSoins2000

    visite = Visite.objects.filter(actes__isnull=False).order_by("-date").first()
    return [
        "/", "/taches/", "/parametres/", "/dossiers/contacts/",
        f"/dossiers/patients/{Patient.objects.order_by('pk').first().pk}/",
        "/actes/visites/", f"/actes/visites/{visite.pk}/",
        f"/actes/{Acte.objects.order_by('pk').first().pk}/",
        "/actes/demandes/", "/actes/demandes/nouvelle/",
        "/ordonnances/", f"/ordonnances/{Ordonnance.objects.order_by('pk').first().pk}/",
        f"/ordonnances/demandes/{DemandeMedecin.objects.order_by('pk').first().pk}/",
        "/facturation/", "/facturation/etablissements/",
        f"/facturation/factures/{Facture.objects.filter(statut='envoyee').first().pk}/",
        "/relances/revue/?etape=1", "/relances/revue/?etape=2", "/relances/revue/?etape=3",
        "/paiements/", "/paiements/encaissements/",
        "/bilans/", f"/bilans/{Bilan.objects.order_by('pk').first().pk}/",
        "/soins2000/",
        f"/soins2000/actes/{SaisieSoins2000.objects.order_by('pk').first().acte_id}/",
        "/sauvegarde/",
    ]


def test_chaque_champ_a_un_libelle(page, url):
    manques = {}
    for chemin in _ecrans():
        page.goto(url(chemin))
        sans = champs_sans_libelle(page)
        if sans:
            manques[chemin] = sans
    assert not manques, manques


@pytest.mark.skipif(not MESURER, reason="Mesure de l'habillage : ORTHO_MESURE_CIBLES=1.")
def test_cibles_tactiles_et_largeur(page, url):
    ecarts = {}
    for chemin in _ecrans():
        page.goto(url(chemin))
        petites = cibles_trop_petites(page)
        debord = defilement_horizontal(page)
        if petites or debord:
            ecarts[chemin] = {"cibles < 44 px": petites, "débord horizontal (px)": debord}
    assert not ecarts, "\n".join(f"{k} : {v}" for k, v in ecarts.items())
