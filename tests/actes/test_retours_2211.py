"""Retours des premiers essais sur la tablette (22/11/2026) — données fictives.

- Décision D102 : établissement en facture par patient ou mensuelle (il paie lui-même) :
  la zone ALD ne bloque plus rien, le prescripteur n'est plus obligatoire ; rien ne change
  pour les autres lieux.
- Case « Facturer le déplacement » : le total de l'acte et l'explication suivent.
- Décision D103 : bouton « Débuter le bilan » / « Ouvrir le bilan » sur l'acte.
"""
import re
from datetime import date

import pytest
from django.urls import reverse

from apps.actes.models import Acte, EtatOrdonnance, Nomenclature, TypeActe, ZoneALDOrdonnance
from apps.referentiels.models import ALD, ModeFacturation
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
DOTATION = [ModeFacturation.ETABLISSEMENT_PAR_PATIENT, ModeFacturation.ETABLISSEMENT_MENSUEL]


def _ajouter(client, visite, patient, code=CODE_BILAN, type_acte=TypeActe.BILAN_INITIAL):
    reponse = client.post(reverse("actes:ajouter_acte", args=[visite.pk]), {
        "patient": patient.pk, "type": type_acte,
        "nomenclature": Nomenclature.objects.get(code=code).pk,
    })
    assert reponse.status_code == 302, reponse.content.decode()[:2000]
    return Acte.objects.filter(visite=visite, patient=patient).latest("pk")


def _visite(client, lieu):
    from apps.actes.models import Visite

    reponse = client.post(reverse("actes:nouvelle_visite"),
                          {"date": DATE_ACTE.isoformat(), "lieu": lieu.pk})
    assert reponse.status_code == 302
    return Visite.objects.get(date=DATE_ACTE, lieu=lieu)


def _champ(client, acte, champ, valeur=None, page=None):
    donnees = {} if valeur is None else {f"acte-{acte.pk}-{champ}": valeur}
    entetes = dict(HX)
    if page:
        entetes["HTTP_HX_CURRENT_URL"] = f"http://127.0.0.1:8000{page}"
    return client.post(reverse("actes:champ_acte", args=[acte.pk, champ]), donnees, **entetes)


def _bloc(html: str, acte: Acte, nom: str) -> str:
    """Le bloc du champ ``nom`` de cet acte, jusqu'au bloc de champ suivant."""
    debut = html.index(f'id="champ-actes-acte-{acte.pk}-{nom}"')
    suite = html.find('<div class="champ', debut)
    return html[debut:suite if suite > 0 else debut + 4000]


def _ouverture_du_bloc(html: str, acte: Acte, nom: str) -> str:
    trouve = re.search(rf'<div class="champ[^"]*" id="champ-actes-acte-{acte.pk}-{nom}">', html)
    assert trouve, f"bloc {nom} absent"
    return trouve.group(0)


# --- D102 : établissement qui paie lui-même ------------------------------------------------


@pytest.mark.parametrize("mode", DOTATION)
def test_dotation_globale_ald_et_prescripteur_ne_bloquent_rien(connecte, creer_lieu,  # noqa: F811
                                                              creer_patient, grille, mode):
    """Reproduit le retour du 22/11 : patient à ALD inconnue, sans médecin, acte sans
    prescripteur ni ordonnance ; puis ordonnance « conforme » sans zone ALD."""
    from apps.facturation import etablissements

    lieu = creer_lieu(mode=mode)
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    assert patient.prescripteur_habituel is None and patient.medecin_traitant is None
    visite = _visite(connecte, lieu)
    acte = _ajouter(connecte, visite, patient)
    assert acte.prescripteur is None
    assert acte.circuit == ("A" if mode == ModeFacturation.ETABLISSEMENT_PAR_PATIENT else "B")
    assert str(acte.part_etablissement) == "100.75"  # 88,37 + IFD 2,50 + IK 26 × 0,38 = 100,75

    # Prescripteur : pas signalé « À renseigner » en gris, dit facultatif.
    page = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    ouverture = _ouverture_du_bloc(page, acte, "prescripteur")
    assert "champ-vide-important" not in ouverture
    assert "Facultatif ici" in _bloc(page, acte, "prescripteur")
    assert "Facultatif ici" in _bloc(page, acte, "zone_ald_ordonnance")
    assert "aucun (facultatif ici)" in page  # liste des patients de l'ajout rapide
    assert "à renseigner</span>" not in page.split('id="choix-patients"')[1].split("</div>")[0]

    # Ordonnance conforme sans zone ALD : enregistrée, le circuit ne bouge pas.
    reponse = _champ(connecte, acte, "etat_ordonnance", EtatOrdonnance.CONFORME)
    assert reponse.status_code == 200, reponse.content.decode()
    acte.refresh_from_db()
    assert acte.etat_ordonnance == EtatOrdonnance.CONFORME
    assert acte.zone_ald_ordonnance == ZoneALDOrdonnance.VIDE
    assert acte.circuit in ("A", "B") and str(acte.part_etablissement) == "100.75"
    # La zone ALD reste saisissable, et se vide de nouveau sans erreur.
    assert _champ(connecte, acte, "zone_ald_ordonnance", ZoneALDOrdonnance.ALD).status_code == 200
    assert _champ(connecte, acte, "zone_ald_ordonnance", "").status_code == 200
    # Et une autre saisie sur l'acte passe (aucun blocage résiduel).
    assert _champ(connecte, acte, "carte_vitale", "on").status_code == 200

    # Facture de l'établissement : préparée et vérifiable, sans prescripteur ni ALD.
    brouillons = etablissements.preparer_brouillons_etablissement(
        lieu, date(2026, 3, 1), date(2026, 3, 31))
    assert len(brouillons) == 1
    assert brouillons[0].total == acte.part_etablissement
    assert [c.acte_id for c in etablissements.verifier_brouillon(brouillons[0])] == [acte.pk]


@pytest.mark.parametrize("mode", DOTATION)
def test_dotation_globale_aucune_tache_de_champ_manquant(connecte, creer_lieu,  # noqa: F811
                                                        creer_patient, grille, mode):
    from apps.socle.models import Tache

    lieu = creer_lieu(mode=mode)
    acte = _ajouter(connecte, _visite(connecte, lieu), creer_patient(lieu, ald=ALD.INCONNUE))
    _champ(connecte, acte, "etat_ordonnance", EtatOrdonnance.CONFORME)
    textes = " ".join(Tache.objects.filter(statut=Tache.Statut.A_FAIRE)
                      .values_list("libelle", flat=True)).lower()
    assert "prescripteur" not in textes and "ald" not in textes
    assert not Tache.objects.filter(type=Tache.Type.CHAMP_OBLIGATOIRE,
                                    statut=Tache.Statut.A_FAIRE).exists()


def test_assurance_maladie_inchangee(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    """Hors dotation globale : prescripteur toujours signalé, zone ALD toujours exigée."""
    lieu = creer_lieu(mode=ModeFacturation.ASSURANCE_MALADIE)
    visite = _visite(connecte, lieu)
    acte = _ajouter(connecte, visite, creer_patient(lieu, ald=ALD.INCONNUE))
    page = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    assert "champ-vide-important" in _ouverture_du_bloc(page, acte, "prescripteur")
    assert "Facultatif ici" not in page
    assert "Obligatoire pour une ordonnance conforme." in _bloc(page, acte, "zone_ald_ordonnance")
    reponse = _champ(connecte, acte, "etat_ordonnance", EtatOrdonnance.CONFORME)
    assert reponse.status_code == 422
    assert "partie ALD ou hors ALD" in reponse.content.decode()


def test_lieu_qui_quitte_la_dotation_globale(creer_lieu, creer_patient, creer_acte):
    """Ordonnance conforme sans zone ALD, puis le lieu passe à l'Assurance Maladie : la
    fiche du lieu s'enregistre ; l'acte demande alors sa zone ALD avant toute autre saisie."""
    from django.core.exceptions import ValidationError

    from apps.actes.services import enregistrer_acte

    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    acte = creer_acte(creer_patient(lieu, ald=ALD.INCONNUE),
                      zone_ald_ordonnance=ZoneALDOrdonnance.VIDE)
    assert acte.circuit == "B"
    lieu.mode_facturation = ModeFacturation.ASSURANCE_MALADIE
    lieu.save()  # le recalcul impossible est journalisé, sans bloquer la fiche du lieu
    acte = Acte.objects.get(pk=acte.pk)
    acte.carte_vitale = False
    with pytest.raises(ValidationError, match="partie ALD ou hors ALD"):
        enregistrer_acte(acte)
    acte.zone_ald_ordonnance = ZoneALDOrdonnance.HORS_ALD
    assert enregistrer_acte(acte).circuit == "F"


# --- Case « Facturer le déplacement » -------------------------------------------------------


def _resultats(html: str, acte: Acte) -> str:
    return re.search(rf'<aside[^>]*id="acte-{acte.pk}-resultats".*?</aside>', html, re.S).group(0)


def _info(html: str, acte: Acte) -> str:
    return re.search(rf'<div[^>]*id="acte-{acte.pk}-deplacement-info".*?</div>', html,
                     re.S).group(0)


def test_case_deplacement_total_et_explication(connecte, creer_lieu, creer_patient,  # noqa: F811
                                               grille):
    lieu = creer_lieu()
    visite = _visite(connecte, lieu)
    premier = _ajouter(connecte, visite, creer_patient(lieu))
    second = _ajouter(connecte, visite, creer_patient(lieu))
    fiche = reverse("actes:acte", args=[second.pk])

    page = connecte.get(fiche).content.decode()
    assert "Total de l'acte</dt><dd>88,37" in _resultats(page, second)
    assert f"facturé sur {premier.patient.reference}" in _resultats(page, second)
    assert "choisi automatiquement" in _info(page, second)

    # Cocher : le total de l'acte inclut le déplacement, l'explication le dit.
    html = _champ(connecte, second, "deplacement_choisi", "on", page=fiche).content.decode()
    assert "Total de l'acte avec le déplacement</dt><dd>100,75" in _resultats(html, second)
    assert "comme vous l'avez choisi" in _info(html, second)
    # Sur la fiche de l'acte, les bulles « ? » restent (même rendu que la page).
    assert "bulle-deplacement-" in _resultats(html, second)
    # Sur la fiche, seuls les blocs de cet acte reviennent (pas d'en-tête de visite ni
    # d'autre acte : ils ne sont pas dans la page).
    assert 'id="visite-entete"' not in html and f'id="acte-{premier.pk}-' not in html
    # L'autre acte de la visite suit : il ne porte plus le déplacement.
    assert not Acte.objects.get(pk=premier.pk).porte_deplacement
    page = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    assert f"facturé sur {second.patient.reference}" in _resultats(page, premier)

    # Décocher : retour au premier patient, le total revient.
    html = _champ(connecte, second, "deplacement_choisi", None, page=fiche).content.decode()
    assert "Total de l'acte</dt><dd>88,37" in _resultats(html, second)
    assert f"facturé sur {premier.patient.reference}" in _info(html, second)
    assert Acte.objects.get(pk=premier.pk).porte_deplacement

    # Depuis la visite, tous les actes suivent, sans recharger.
    html = _champ(connecte, second, "deplacement_choisi", "on").content.decode()
    assert 'id="visite-entete"' in html
    assert f"facturé sur {second.patient.reference}" in _resultats(html, premier)
    assert "Total de l'acte</dt><dd>88,37" in _resultats(html, premier)
    assert "Total de l'acte avec le déplacement</dt><dd>100,75" in _resultats(html, second)


def test_porteur_automatique_explique_que_la_case_ne_change_rien(connecte, creer_lieu,  # noqa: F811
                                                                creer_patient, grille):
    lieu = creer_lieu()
    acte = _ajouter(connecte, _visite(connecte, lieu), creer_patient(lieu))
    assert acte.porte_deplacement and not acte.deplacement_choisi
    html = connecte.get(reverse("actes:acte", args=[acte.pk])).content.decode()
    assert "choisi automatiquement" in _info(html, acte)
    assert "toujours un déplacement" in _info(html, acte)
    html = _champ(connecte, acte, "deplacement_choisi", "on").content.decode()
    assert "comme vous l" in _info(html, acte)
    html = _champ(connecte, acte, "deplacement_choisi", None).content.decode()
    assert "choisi automatiquement" in _info(html, acte)


# --- D103 : « Débuter le bilan » --------------------------------------------------------------


def test_bouton_debuter_puis_ouvrir_le_bilan(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    from apps.bilans.models import Bilan

    lieu = creer_lieu()
    visite = _visite(connecte, lieu)
    acte = _ajouter(connecte, visite, creer_patient(lieu))
    action = reverse("bilans:acte", args=[acte.pk])
    for url in (reverse("actes:acte", args=[acte.pk]), reverse("actes:visite", args=[visite.pk])):
        page = connecte.get(url).content.decode()
        bloc = re.search(rf'<div class="acte-bilan" id="acte-{acte.pk}-bilan">.*?</div>', page,
                         re.S).group(0)
        assert f'action="{action}"' in bloc and "Débuter le bilan" in bloc
        assert "csrfmiddlewaretoken" in bloc
    # Placé en tête de l'acte, avant les pièces et le calcul.
    page = connecte.get(reverse("actes:acte", args=[acte.pk])).content.decode()
    assert page.index("Débuter le bilan") < page.index(f'id="acte-{acte.pk}-resultats"')

    reponse = connecte.post(action)
    bilan = Bilan.objects.get(acte=acte)
    assert reponse.status_code == 302 and reponse["Location"] == reverse("bilans:bilan",
                                                                         args=[bilan.pk])
    page = connecte.get(reverse("actes:acte", args=[acte.pk])).content.decode()
    assert "Débuter le bilan" not in page
    assert f'href="{reverse("bilans:bilan", args=[bilan.pk])}"' in page
    assert "Ouvrir le bilan" in page
    # Un second appui ne crée pas un second compte rendu.
    connecte.post(action)
    assert Bilan.objects.filter(acte=acte).count() == 1


def test_pas_de_bouton_bilan_pour_une_seance(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    lieu = creer_lieu()
    visite = _visite(connecte, lieu)
    acte = _ajouter(connecte, visite, creer_patient(lieu), code="REEDUC_NEUROLOGIQUE",
                    type_acte=TypeActe.SEANCE)
    page = connecte.get(reverse("actes:acte", args=[acte.pk])).content.decode()
    assert "Débuter le bilan" not in page and "Ouvrir le bilan" not in page
