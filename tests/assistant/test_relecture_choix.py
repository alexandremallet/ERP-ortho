"""Socle de l'assistant : propositions « à relire » (décision D79 : une fiche lue n'est
jamais créée sans relecture) et valeurs « à choisir » (décision D80 : ALD, Hors ALD ou
Inconnu, rien de pré-coché). Compétences factices ; aucun réseau."""
import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse

from apps.assistant import a_verifier, registre, rendu, services
from apps.assistant.models import Proposition

from . import outils
from .outils import ACCEPTEES, CODE_VALEURS, brancher, competence, debrancher, preparer

pytestmark = pytest.mark.django_db

CODE_RELIRE = "test.relire"
CHOIX = {"choix": [["a", "Réponse A"], ["b", "Réponse B"], ["c", "Inconnu"]]}


@pytest.fixture
def branchees():
    brancher(competence(CODE_RELIRE, relecture=lambda p: f"/relire/{p.pk}/"),
             competence(CODE_VALEURS))
    yield
    debrancher(CODE_RELIRE, CODE_VALEURS)


def test_relecture_doit_etre_une_fonction():
    with pytest.raises(ImproperlyConfigured):
        registre.enregistrer(competence("test.mauvaise", relecture="/relire/"))


def test_a_relire_jamais_accepte_sans_l_ecran_de_relecture(branchees, tache, utilisateur):
    preparer(tache, CODE_RELIRE, {"fiche": {"nom": "Fictif"}})
    preparer(tache, CODE_VALEURS, {"libelle": "Autre valeur"})
    fiche = Proposition.objects.get(champ="fiche")
    assert fiche.a_relire and fiche.url_relecture == f"/relire/{fiche.pk}/"
    assert not Proposition.objects.get(champ="libelle").a_relire
    erreurs = {}
    acceptees = services.tout_accepter(tache, utilisateur, erreurs)
    assert [p.champ for p in acceptees] == ["libelle"] and not erreurs
    fiche.refresh_from_db()
    assert fiche.ouverte
    with pytest.raises(ValidationError, match="Relire la fiche"):
        services.accepter(fiche, utilisateur)
    services.accepter(fiche, utilisateur, {"geste": "creer"}, relue=True)
    assert ("fiche", {"geste": "creer"}) in ACCEPTEES


def test_url_de_relecture_hors_application_ignoree(tache):
    brancher(competence(CODE_RELIRE, relecture=lambda p: "https://exemple.invalid/"))
    try:
        preparer(tache, CODE_RELIRE, {"fiche": {"nom": "Fictif"}})
        assert Proposition.objects.get().url_relecture == ""
    finally:
        debrancher(CODE_RELIRE)


def test_valeur_a_choisir(branchees, tache, utilisateur):
    preparer(tache, CODE_VALEURS, {"zone": CHOIX, "note": "texte"})
    zone = Proposition.objects.get(champ="zone")
    assert zone.choix == [("a", "Réponse A"), ("b", "Réponse B"), ("c", "Inconnu")]
    assert zone.type_correction == "choix"
    # « Tout accepter » ne choisit jamais à la place de l'utilisateur.
    assert [p.champ for p in services.tout_accepter(tache, utilisateur)] == ["note"]
    for mauvaise in (None, "z"):
        with pytest.raises(ValidationError, match="Choisissez"):
            services.accepter(zone, utilisateur, mauvaise)
    services.accepter(zone, utilisateur, "c")
    zone.refresh_from_db()
    assert (zone.statut, zone.valeur_retenue) == ("acceptee", "c")
    assert ("zone", "c") in ACCEPTEES


def test_choix_mal_forme_n_est_pas_un_choix(branchees, tache):
    preparer(tache, CODE_VALEURS, {"zone": {"choix": [["a"], "b"]}})
    zone = Proposition.objects.get()
    assert zone.choix == [] and zone.type_correction == "composee"


def test_bloc_boutons_de_choix_et_lien_de_relecture(branchees, connecte, tache):
    preparer(tache, CODE_RELIRE, {"fiche": {"nom": "Fictif"}})
    preparer(tache, CODE_VALEURS, {"zone": CHOIX, "note": "texte"})
    html = rendu.rendre_bloc("socle.tache", tache.pk)
    fiche = Proposition.objects.get(champ="fiche")
    assert f'href="/relire/{fiche.pk}/"' in html and "Relire la fiche" in html
    for libelle in ("Réponse A", "Réponse B", "Inconnu"):
        assert f">{libelle}</button>" in html
    assert "Tout accepter" not in html  # une seule proposition acceptable d'un geste groupé
    zone = Proposition.objects.get(champ="zone")
    jeton = rendu.jeton_objet("socle.tache", tache.pk)
    reponse = connecte.post(reverse("assistant:accepter", args=[zone.pk]),
                            {"valeur": "b", "jeton": jeton}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    zone.refresh_from_db()
    assert zone.valeur_retenue == "b"


def test_a_verifier_liste_les_fiches_a_part(branchees, connecte, tache):
    preparer(tache, CODE_RELIRE, {"fiche": {"nom": "Fictif"}})
    preparer(tache, CODE_VALEURS, {"libelle": "x"})
    groupe = a_verifier.groupe("socle.tache", tache.pk)
    assert [p.champ for p in groupe.relectures] == ["fiche"]
    assert [p.champ for p in groupe.standard] == ["libelle"] and groupe.autres == 0
    html = connecte.get(reverse("assistant:a_verifier")).content.decode()
    fiche = Proposition.objects.get(champ="fiche")
    assert html.count(f"/relire/{fiche.pk}/") == 1
    assert "?suite=" in html and "rien n'est créé avant votre relecture" in html


def test_outils_inchanges():
    # Les compétences factices standard n'ont pas de relecture.
    assert outils.competence("test.x").relecture is None
