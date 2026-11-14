"""Ajouts demandés par les compétences branchées : erreur définitive, proposition
« information seulement », gabarit d'actions dans le bloc."""
import copy

import pytest
from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.urls import reverse

from apps.assistant import essais, registre, rendu, services
from apps.assistant.models import DemandeIA, Proposition
from apps.assistant.registre import ErreurDefinitive, ProjetProposition
from apps.socle.models import Journal
from connecteurs.ia import ErreurIA

from . import outils
from .outils import CODE_VALEURS

pytestmark = pytest.mark.django_db

CODE_DEF = "test.definitive"
MESSAGE = "L'assistant ne sait lire que les photos."


def _rendre(gabarit, **contexte):
    return Template("{% load assistant %}" + gabarit).render(Context(contexte))


# --- Erreur définitive --------------------------------------------------------------------------

def test_erreur_definitive_est_une_erreur_de_l_assistant():
    assert issubclass(ErreurDefinitive, ErreurIA)


@pytest.mark.parametrize("ou", ["preparer", "interpreter"])
def test_erreur_definitive_echec_sans_nouvel_essai(tache, ou):
    def preparer(demande):
        if ou == "preparer":
            raise ErreurDefinitive(MESSAGE)
        return outils._preparer(demande)

    def interpreter(demande, reponse):
        raise ErreurDefinitive(MESSAGE)

    registre.enregistrer(outils.competence(CODE_DEF, preparer=preparer,
                                           interpreter=interpreter))
    try:
        essais.allumer(essais_max=3)
        with essais.reponses_simulees({CODE_DEF: {"libelle": "x"}}) as client:
            demande = services.traiter(services.demander(CODE_DEF, objet=tache))
            assert services.traiter_file() == 0  # rien à refaire
        assert demande.statut == "echec" and demande.essais == 1
        assert demande.message_erreur == MESSAGE and demande.prochain_essai_le is None
        assert len(client.requetes) == (0 if ou == "preparer" else 1)
        entree = Journal.objects.get(action="ia_demande_echec")
        assert entree.detail["motif"] == "definitive" and MESSAGE not in str(entree.detail)
        html = _rendre("{% propositions objet %}", objet=tache)
        assert "ne sait lire que les photos" in html and "Réessayer" in html
    finally:
        registre._competences.pop(CODE_DEF, None)


# --- Information seulement ----------------------------------------------------------------------

@pytest.fixture
def avec_information(tache):
    def interpreter(demande, reponse):
        return [ProjetProposition("libelle", "Libellé", "Proposé"),
                ProjetProposition("note", "Note", "Autre"),
                ProjetProposition("nom", "Nom du patient",
                                  None, explication="Le nom lu ne correspond pas au dossier.",
                                  information=True)]

    registre.enregistrer(outils.competence(CODE_VALEURS, interpreter=interpreter))
    outils.ACCEPTEES.clear()
    outils.preparer(tache, CODE_VALEURS, {})
    yield services.propositions_de(tache).get(champ="nom")
    outils.debrancher(CODE_VALEURS)


def test_information_enregistree_et_non_acceptable(avec_information, utilisateur):
    info = avec_information
    assert info.information is True and info.type_correction == "composee"
    with pytest.raises(ValidationError, match="Vu"):
        services.accepter(info, utilisateur)
    info.refresh_from_db()
    assert info.statut == "proposee"


def test_information_rendue_avec_vu_seulement(avec_information, tache):
    html = _rendre("{% propositions objet %}", objet=tache)
    bloc = html.split(f'id="assistant-proposition-{avec_information.pk}"')[1].split("</li>")[0]
    assert "Le nom lu ne correspond pas au dossier." in bloc
    assert ">Vu</button>" in bloc and "Accepter" not in bloc and "Corriger" not in bloc
    assert "None" not in bloc
    assert "assistant-information" in html
    assert "Tout accepter" in html  # deux propositions acceptables


def test_information_exclue_de_tout_accepter(avec_information, tache, utilisateur):
    erreurs = {}
    acceptees = services.tout_accepter(tache, utilisateur, erreurs=erreurs)
    assert sorted(p.champ for p in acceptees) == ["libelle", "note"] and erreurs == {}
    avec_information.refresh_from_db()
    assert avec_information.statut == "proposee"
    html = _rendre("{% propositions objet %}", objet=tache)
    assert ">Vu</button>" in html and "Tout accepter" not in html


def test_information_marquee_vu(connecte, avec_information, tache):
    jeton = rendu.jeton_objet("socle.tache", tache.pk)
    reponse = connecte.post(reverse("assistant:ignorer", args=[avec_information.pk]),
                            {"jeton": jeton}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    avec_information.refresh_from_db()
    assert avec_information.statut == "ignoree"
    assert Journal.objects.get(action="ia_proposition_ignoree").detail["information"] is True
    reponse = connecte.post(reverse("assistant:accepter", args=[avec_information.pk]),
                            {"jeton": jeton}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422


def test_information_acceptation_refusee_par_la_vue(connecte, avec_information, tache):
    reponse = connecte.post(reverse("assistant:accepter", args=[avec_information.pk]),
                            {"jeton": rendu.jeton_objet("socle.tache", tache.pk)},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422 and "Vu" in reponse.content.decode()


def test_information_dans_l_ecran_a_verifier(connecte, avec_information, tache):
    html = connecte.get(reverse("assistant:a_verifier")).content.decode()
    assert "3 propositions à vérifier" in html and ">Vu</button>" in html


def test_marquer_vu(avec_information, utilisateur):
    assert services.marquer_vu(avec_information, utilisateur).statut == "ignoree"


# --- Gabarit d'actions --------------------------------------------------------------------------

@pytest.fixture
def gabarit_actions(settings, tmp_path):
    dossier = tmp_path / "gabarits"
    (dossier / "essai").mkdir(parents=True)
    (dossier / "essai" / "_actions.html").write_text(
        '<button type="button" class="bouton" data-objet="{{ objet.pk }}">'
        "Tout accepter et contrôler</button>", encoding="utf-8")
    gabarits = copy.deepcopy(settings.TEMPLATES)
    gabarits[0]["DIRS"] = [*gabarits[0].get("DIRS", []), str(dossier)]
    settings.TEMPLATES = gabarits
    return "essai/_actions.html"


def test_gabarit_d_actions_inclus_et_garde(connecte, tache, gabarit_actions):
    outils.brancher(outils.competence(CODE_VALEURS))
    try:
        outils.preparer(tache, CODE_VALEURS, {"libelle": "A", "note": "B"})
        html = _rendre(f'{{% propositions objet actions="{gabarit_actions}" %}}', objet=tache)
        assert f'data-objet="{tache.pk}">Tout accepter et contrôler</button>' in html
        assert "Tout accepter</button>" in html
        sans = _rendre("{% propositions objet %}", objet=tache)
        assert "contrôler" not in sans
        # Après un geste, le bloc rendu par le socle garde le gabarit (jeton signé).
        jeton = rendu.jeton_objet("socle.tache", tache.pk, actions=gabarit_actions)
        p = services.propositions_de(tache).first()
        reponse = connecte.post(reverse("assistant:ignorer", args=[p.pk]), {"jeton": jeton},
                                HTTP_HX_REQUEST="true")
        assert "Tout accepter et contrôler" in reponse.content.decode()
        # Plus de proposition : plus d'actions.
        services.perimer(tache)
        assert "contrôler" not in _rendre(
            f'{{% propositions objet actions="{gabarit_actions}" %}}', objet=tache)
    finally:
        outils.debrancher(CODE_VALEURS)


def test_signatures_existantes_inchangees():
    """ProjetProposition et Competence se construisent toujours comme avant."""
    p = ProjetProposition("c", "L", 1, "un", "car", None)
    assert p.information is False
    assert DemandeIA._meta.get_field("entree") and Proposition._meta.get_field("information")
