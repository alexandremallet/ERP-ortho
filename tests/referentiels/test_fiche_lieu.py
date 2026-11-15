"""Fiche à relire du genre « lieu » (établissement lu dans un message reçu, décision D75) :
homonymes (même nom, même téléphone, mots en commun), création après relecture, « C'est cet
établissement ». Données fictives ; aucun appel au modèle."""
import pytest
from django.urls import reverse

from apps.assistant import services as assistant
from apps.referentiels import fiches_proposees as fiches
from apps.referentiels.models import Lieu, TypeLieu
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db


@pytest.fixture
def lieux(db):
    return [
        Lieu.objects.create(nom_affichage="EHPAD Les Exemples", type=TypeLieu.EHPAD,
                            telephone="01 00 00 00 01"),
        Lieu.objects.create(nom_affichage="Résidence fictive des Saules", type=TypeLieu.EHPAD,
                            telephone="01 23 45 67 89"),
        Lieu.objects.create(nom_affichage="Clinique fictive du Parc", type=TypeLieu.CLINIQUE),
    ]


def test_homonymes_lieu(lieux):
    exemples, saules, parc = lieux
    trouves = fiches.homonymes_lieu({"nom": "Ehpad les exemples", "telephone": ""})
    assert [h.objet for h in trouves] == [exemples] and trouves[0].certain
    trouves = fiches.homonymes_lieu({"nom": "EHPAD Les Exemples Fictifs",
                                     "telephone": "01.23.45.67.89"})
    assert trouves[0].objet == saules and trouves[0].raison == "même téléphone"
    assert exemples in [h.objet for h in trouves] and parc not in [h.objet for h in trouves]
    assert fiches.homonymes_lieu({"nom": "Maison inconnue", "telephone": ""}) == []


def test_creer_la_fiche_relue_sans_message(lieux, utilisateur, connecte):
    proposition = fiches.proposer("lieu", {"nom": "EHPAD Nouveau Fictif", "type": "ehpad",
                                           "telephone": "01 99 99 99 99"}, role="lieu")
    page = connecte.get(reverse("referentiels:fiche_a_relire", args=[proposition.pk]))
    html = page.content.decode()
    assert page.status_code == 200 and "Relire la fiche : établissement" in html
    reponse = connecte.post(reverse("referentiels:fiche_a_relire_creer", args=[proposition.pk]), {
        "fiche-nom": "EHPAD Nouveau Fictif", "fiche-type": "ehpad",
        "fiche-telephone": "01 99 99 99 99", "fiche-email": "", "fiche-ville": ""})
    assert reponse.status_code == 302
    lieu = Lieu.objects.get(nom_affichage="EHPAD Nouveau Fictif")
    assert lieu.type == TypeLieu.EHPAD and lieu.telephone == "01 99 99 99 99"
    assert "Nouveau" not in str(list(Journal.objects.values_list("detail", flat=True)))


def test_reprendre_un_etablissement(lieux, utilisateur):
    exemples = lieux[0]
    proposition = fiches.proposer("lieu", {"nom": "Les Exemples"}, role="lieu")
    assistant.accepter(proposition, utilisateur, {"geste": fiches.GESTE_REPRENDRE,
                                                  "id": exemples.pk}, relue=True)
    assert proposition.fiche == exemples and not proposition.fiche_creee
    assert Lieu.objects.count() == 3
