"""Décision D116 (22/11/2026) : la date du bilan se change directement sur le compte rendu.

Une seule date, celle de l'acte : la changer sur le compte rendu passe par le service de
l'acte (``enregistrer_acte`` : visite du même lieu à la nouvelle date, déplacement, circuit,
tarif en vigueur), avec les mêmes traces au journal que depuis l'écran de l'acte. Refus en
clair : acte facturé, compte rendu finalisé, date sans tarif, date vide ou illisible.
Décision D127 (question 46, point 4) : une date après aujourd'hui est acceptée.
Données fictives."""
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.actes.models import Acte, Visite
from apps.bilans import rendu, services
from apps.bilans.models import Bilan, StatutBilan
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import DATE_ACTE, FauxPDF, choisir_le_trouble

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
NOUVELLE = date(2026, 2, 26)  # avant l'horloge (02/03/2026), grille du 23/02/2026 en vigueur


@pytest.fixture
def brouillon(acte, utilisateur, cabinet):  # noqa: F811
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive"
    bilan.save()
    return choisir_le_trouble(bilan, utilisateur)  # décision D134 : prêt à finaliser


def _url(bilan):
    return reverse("bilans:date", args=[bilan.pk])


def _actions(objet_type, objet_id):
    return list(Journal.objects.filter(objet_type=objet_type, objet_id=objet_id)
                .order_by("pk").values_list("action", "detail"))


# --- Service ---------------------------------------------------------------------------------


def test_la_date_du_bilan_est_celle_de_l_acte_et_change_de_visite(brouillon, utilisateur):  # noqa: F811
    acte = brouillon.acte
    ancienne_visite = acte.visite_id
    resultat = services.modifier_date(brouillon, NOUVELLE, utilisateur)
    acte = Acte.objects.select_related("visite").get(pk=acte.pk)
    assert acte.date == NOUVELLE
    # Une visite = une date et un lieu : l'acte passe à la visite du même lieu ce jour-là.
    assert acte.visite.date == NOUVELLE and acte.visite.lieu_id == brouillon.acte.visite.lieu_id
    assert acte.visite_id != ancienne_visite
    assert resultat.change and resultat.visite_changee and resultat.visite_creee
    # Recalcul complet : tarif en vigueur, déplacement porté (seul acte de la visite).
    assert acte.montant_acte == Decimal("88.37")
    assert acte.porte_deplacement
    assert Visite.objects.filter(pk=ancienne_visite).exists()  # on n'efface rien
    # Le compte rendu imprime la nouvelle date.
    assert "26/02/2026" in rendu.html_crbo(Bilan.objects.get(pk=brouillon.pk))


def test_meme_journal_que_depuis_l_ecran_de_l_acte(brouillon, utilisateur):  # noqa: F811
    services.modifier_date(brouillon, NOUVELLE, utilisateur)
    traces = _actions("actes.acte", brouillon.acte_id)
    assert ("modification", {"champ": "date"}) in traces
    assert ("bilan_date", {"acte": brouillon.acte_id}) in _actions("bilans.bilan", brouillon.pk)
    # Aucune date ni donnée de santé dans les détails du journal.
    for _action, details in traces:
        assert "2026" not in str(details)


def test_meme_date_rien_ne_change(brouillon, utilisateur):  # noqa: F811
    avant = Journal.objects.count()
    resultat = services.modifier_date(brouillon, DATE_ACTE, utilisateur)
    assert not resultat.change
    assert Journal.objects.count() == avant


def test_visite_existante_un_seul_deplacement(brouillon, utilisateur, creer_acte,  # noqa: F811
                                              creer_patient, lieu, medecin):
    """Le bilan rejoint la visite déjà prévue ce jour-là dans le même lieu : un seul
    déplacement pour la visite, et l'ancienne visite est recalculée."""
    voisin = creer_acte(creer_patient(lieu), date=NOUVELLE, prescripteur=medecin)
    resultat = services.modifier_date(brouillon, NOUVELLE, utilisateur)
    assert resultat.visite_changee and not resultat.visite_creee
    acte = Acte.objects.get(pk=brouillon.acte_id)
    assert acte.visite_id == voisin.visite_id
    porteurs = Acte.objects.filter(visite_id=voisin.visite_id, porte_deplacement=True)
    assert porteurs.count() == 1


def test_acte_facture_la_date_ne_change_plus(brouillon, utilisateur, horloge):  # noqa: F811
    Acte.objects.filter(pk=brouillon.acte_id).update(fige_le=horloge())
    with pytest.raises(services.DateRefusee, match="annulez d'abord la facture"):
        services.modifier_date(brouillon, NOUVELLE, utilisateur)
    assert Acte.objects.get(pk=brouillon.acte_id).date == DATE_ACTE


def test_bilan_finalise_la_date_ne_change_plus(brouillon, utilisateur):  # noqa: F811
    Bilan.objects.filter(pk=brouillon.pk).update(statut=StatutBilan.FINALISE)
    with pytest.raises(services.BilanFige, match="rouvrez le compte rendu"):
        services.modifier_date(brouillon, NOUVELLE, utilisateur)
    assert Acte.objects.get(pk=brouillon.acte_id).date == DATE_ACTE


def test_d127_date_future_acceptee(brouillon, utilisateur):  # noqa: F811
    """D127 : « on n'empêche rien » ; l'horloge est au 02/03/2026."""
    resultat = services.modifier_date(brouillon, date(2026, 3, 9), utilisateur)
    acte = Acte.objects.select_related("visite").get(pk=brouillon.acte_id)
    assert resultat.change and acte.date == date(2026, 3, 9)
    assert acte.visite.date == date(2026, 3, 9) and acte.montant_acte == Decimal("88.37")
    # Aujourd'hui aussi.
    services.modifier_date(brouillon, date(2026, 3, 2), utilisateur)
    assert Acte.objects.get(pk=brouillon.acte_id).date == date(2026, 3, 2)


def test_date_sans_tarif_refusee_rien_ne_bouge(brouillon, utilisateur):  # noqa: F811
    visites = Visite.objects.count()
    with pytest.raises(services.DateRefusee, match="grille tarifaire"):
        services.modifier_date(brouillon, date(2026, 1, 15), utilisateur)
    acte = Acte.objects.get(pk=brouillon.acte_id)
    assert acte.date == DATE_ACTE and acte.visite.date == DATE_ACTE
    assert Visite.objects.count() == visites  # la transaction a tout annulé


def test_date_vide_refusee(brouillon, utilisateur):  # noqa: F811
    with pytest.raises(services.DateRefusee, match="Indiquez la date"):
        services.modifier_date(brouillon, None, utilisateur)


# --- Écran -----------------------------------------------------------------------------------


def test_champ_date_dans_l_en_tete(connecte, brouillon):  # noqa: F811
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    entete = page[page.index('id="bloc-entete"'):page.index('id="bloc-observations_generales"')]
    assert f'hx-post="{_url(brouillon)}"' in entete
    assert 'type="date" name="date" value="2026-03-01"' in entete
    assert "max=" not in entete  # D127 : le calendrier propose aussi les jours à venir
    assert "modifier sur l'acte" not in entete


def test_changement_depuis_l_ecran_recharge_la_page(connecte, brouillon):  # noqa: F811
    reponse = connecte.post(_url(brouillon), {"date": NOUVELLE.isoformat()}, **HX)
    assert reponse.status_code == 200
    assert reponse["HX-Refresh"] == "true"
    assert "Enregistré ✓" in reponse.content.decode()
    assert Acte.objects.get(pk=brouillon.acte_id).date == NOUVELLE
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Date du bilan enregistrée : 26/02/2026" in page
    assert "nouvelle visite, créée pour ce jour" in page


def test_meme_date_depuis_l_ecran_sans_rechargement(connecte, brouillon):  # noqa: F811
    reponse = connecte.post(_url(brouillon), {"date": DATE_ACTE.isoformat()}, **HX)
    assert reponse.status_code == 200 and "HX-Refresh" not in reponse


def test_ecran_acte_facture_409_avec_explication(connecte, brouillon, horloge):  # noqa: F811
    Acte.objects.filter(pk=brouillon.acte_id).update(fige_le=horloge())
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    entete = page[page.index('id="bloc-entete"'):page.index('id="bloc-observations_generales"')]
    assert 'name="date" value="2026-03-01"' in entete and "disabled" in entete
    assert "annulez d&#x27;abord la facture" in entete
    reponse = connecte.post(_url(brouillon), {"date": NOUVELLE.isoformat()}, **HX)
    assert reponse.status_code == 409
    assert "Non enregistré" in reponse.content.decode()
    assert Acte.objects.get(pk=brouillon.acte_id).date == DATE_ACTE


def test_ecran_bilan_finalise_409(connecte, brouillon, utilisateur):  # noqa: F811
    services.finaliser(brouillon, utilisateur, generer_pdf=FauxPDF())
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert f'hx-post="{_url(brouillon)}"' not in page
    assert "01/03/2026" in page  # date affichée en lecture seule
    reponse = connecte.post(_url(brouillon), {"date": NOUVELLE.isoformat()}, **HX)
    assert reponse.status_code == 409
    assert "rouvrez le compte rendu" in reponse.content.decode()


def test_d127_ecran_date_future_enregistree(connecte, brouillon):  # noqa: F811
    reponse = connecte.post(_url(brouillon), {"date": "2026-03-09"}, **HX)
    assert reponse.status_code == 200 and reponse["HX-Refresh"] == "true"
    assert "après aujourd" not in reponse.content.decode()
    assert Acte.objects.get(pk=brouillon.acte_id).date == date(2026, 3, 9)


@pytest.mark.parametrize("saisie, morceau", [
    ("2026-01-15", "grille tarifaire"),
    ("pas-une-date", "Date illisible"),
    ("", "Indiquez la date"),
])
def test_ecran_saisie_refusee_422_saisie_conservee(connecte, brouillon, saisie,  # noqa: F811
                                                   morceau):
    reponse = connecte.post(_url(brouillon), {"date": saisie}, **HX)
    assert reponse.status_code == 422
    html = reponse.content.decode()
    assert morceau in html and 'aria-invalid="true"' in html
    assert Acte.objects.get(pk=brouillon.acte_id).date == DATE_ACTE
