"""Décision D138 (23/11/2026) sur l'écran de l'acte — données fictives.

Elle revient sur la lecture provisoire de D102 (22/11/2026) : dans un établissement qui paie
lui-même (facture par patient ou mensuelle), « État de l'ordonnance : absente » est de
nouveau signalé en gris, comme partout ailleurs. C'est un signalement, pas un blocage :
l'acte reste facturable à l'établissement sans ordonnance (circuits A et B), aucun courrier
au médecin n'est préparé pour lui, et le prescripteur reste facultatif (D102).
"""
import pytest
from django.urls import reverse

from apps.actes.forms import _vide_important
from apps.actes.models import CircuitFacturation, EtatOrdonnance
from apps.referentiels.models import Lieu, ModeFacturation, TypeLieu
from apps.socle.models import Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db

DOTATION = (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, ModeFacturation.ETABLISSEMENT_MENSUEL)


def _bloc(page: str, acte, nom: str) -> tuple[str, str]:
    """(balise d'ouverture du bloc, contenu jusqu'au bloc suivant)."""
    debut = page.index(f'id="champ-actes-acte-{acte.pk}-{nom}"')
    ouverture = page[page.rindex("<div", 0, debut):debut]
    return ouverture, page[debut:page.find('<div class="champ', debut)]


@pytest.mark.parametrize(("mode", "type_lieu"), [
    (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, TypeLieu.EHPAD),
    (ModeFacturation.ETABLISSEMENT_MENSUEL, TypeLieu.EHPAD),
    (ModeFacturation.ASSURANCE_MALADIE, TypeLieu.EHPAD),
    (ModeFacturation.ASSURANCE_MALADIE, TypeLieu.DOMICILE),
])
def test_ordonnance_absente_signalee_partout(connecte, creer_lieu, creer_patient,  # noqa: F811
                                             creer_acte, mode, type_lieu):
    lieu = creer_lieu(mode=mode)
    Lieu.objects.filter(pk=lieu.pk).update(type=type_lieu)
    lieu.refresh_from_db()
    acte = creer_acte(creer_patient(lieu), etat_ordonnance=EtatOrdonnance.ABSENTE,
                      zone_ald_ordonnance="")
    assert _vide_important(acte, "etat_ordonnance") is True
    page = connecte.get(reverse("actes:visite", args=[acte.visite_id])).content.decode()
    ouverture, bloc = _bloc(page, acte, "etat_ordonnance")
    assert "champ-vide-important" in ouverture
    assert "Facultatif ici" not in bloc
    # En dotation globale, l'aide dit que la facture n'attend pas l'ordonnance.
    assert ("sa facture peut partir sans ordonnance" in bloc) is (mode in DOTATION)


@pytest.mark.parametrize("mode", DOTATION)
def test_dotation_signalement_sans_blocage(connecte, creer_lieu, creer_patient,  # noqa: F811
                                           creer_acte, mode):
    """Ordonnance absente en dotation globale : grise, mais l'acte part au circuit de
    l'établissement (A ou B), pas en attente (E) ; le prescripteur reste facultatif (D102)
    et aucune tâche ne s'ouvre pour l'ordonnance."""
    lieu = creer_lieu(mode=mode)
    acte = creer_acte(creer_patient(lieu), etat_ordonnance=EtatOrdonnance.ABSENTE,
                      zone_ald_ordonnance="", prescripteur=None, carte_vitale=False)
    attendu = (CircuitFacturation.A if mode == ModeFacturation.ETABLISSEMENT_PAR_PATIENT
               else CircuitFacturation.B)
    assert acte.circuit == attendu and acte.part_etablissement > 0
    assert _vide_important(acte, "etat_ordonnance") is True
    assert _vide_important(acte, "prescripteur") is False
    page = connecte.get(reverse("actes:visite", args=[acte.visite_id])).content.decode()
    ouverture, bloc = _bloc(page, acte, "prescripteur")
    assert "champ-vide-important" not in ouverture and "Facultatif ici" in bloc
    libelles = " ".join(Tache.objects.filter(statut=Tache.Statut.A_FAIRE)
                        .values_list("libelle", flat=True)).lower()
    assert "ordonnance" not in libelles


def test_ordonnance_renseignee_jamais_signalee(creer_lieu, creer_patient, creer_acte):
    for mode in (ModeFacturation.ASSURANCE_MALADIE, *DOTATION):
        acte = creer_acte(creer_patient(creer_lieu(mode=mode)))  # conforme par défaut
        assert _vide_important(acte, "etat_ordonnance") is False
