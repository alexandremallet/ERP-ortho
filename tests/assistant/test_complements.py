"""Compléments du socle : `perimer`, filtre par compétence, correction typée, conservation,
tableau « Ce que l'assistant sait faire »."""
from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.template import Context, Template
from django.urls import reverse

from apps.assistant import essais, registre, rendu, services
from apps.assistant.models import DemandeIA, ParametresIA, Proposition
from apps.socle.models import Journal, Tache

from . import outils
from .conftest import CODE, TEMOIN
from .outils import CODE_AUTRE, CODE_PROPRE, CODE_VALEURS

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def competences():
    outils.brancher(outils.competence(CODE_VALEURS, description="Propose des valeurs."),
                    outils.competence(CODE_AUTRE),
                    outils.competence(CODE_PROPRE, presentation="propre"))
    yield
    outils.debrancher(CODE_VALEURS, CODE_AUTRE, CODE_PROPRE)


def _rendre(gabarit, **contexte):
    return Template("{% load assistant %}" + gabarit).render(Context(contexte))


# --- Registre ----------------------------------------------------------------------------------

def test_registre_refuse_une_presentation_inconnue():
    with pytest.raises(ImproperlyConfigured):
        registre.enregistrer(outils.competence("test.x", presentation="autre"))
    with pytest.raises(ImproperlyConfigured):
        registre.enregistrer(outils.competence("test.x", titre_objet="pas une fonction"))


def test_competence_ancienne_forme_toujours_valable():
    """Les déclarations existantes (sans les nouveaux champs) gardent leur sens."""
    c = registre.competence(CODE)
    assert c.presentation == "standard" and c.titre_objet is None and c.url_objet is None
    assert c.description == "" and registre.est_standard(CODE)
    assert not registre.est_standard(CODE_PROPRE) and not registre.est_standard("inconnue")


# --- perimer -----------------------------------------------------------------------------------

def _deux_competences(tache):
    outils.preparer(tache, CODE_VALEURS, {"libelle": TEMOIN})
    outils.preparer(tache, CODE_AUTRE, {"note": "B"})


def test_perimer_toutes(tache, utilisateur):
    _deux_competences(tache)
    en_file = services.demander(CODE, objet=tache, entree={"texte": TEMOIN})
    autre_tache = Tache.objects.create(type=Tache.Type.LIBRE, libelle="Autre")
    outils.preparer(autre_tache, CODE_VALEURS, {"libelle": "garde"})
    assert services.perimer(tache, utilisateur=utilisateur) == 2
    assert not services.propositions_de(tache).exists()
    assert set(services.propositions_de(tache, ouvertes=False)
               .values_list("statut", flat=True)) == {"perimee"}
    en_file.refresh_from_db()
    assert en_file.statut == "annulee"
    assert services.propositions_de(autre_tache).count() == 1  # rien d'autre touché
    entree = Journal.objects.get(action="ia_propositions_perimees")
    assert entree.objet_type == "socle.tache" and entree.objet_id == tache.pk
    assert entree.detail == {"propositions": 2, "demandes_annulees": 1, "competences": None}
    assert TEMOIN not in str(Journal.objects.values_list("detail", flat=True)[::1])


def test_perimer_par_competence(tache):
    _deux_competences(tache)
    assert services.perimer(tache, competences=[CODE_AUTRE]) == 1
    assert [p.champ for p in services.propositions_de(tache)] == ["libelle"]
    assert services.perimer(tache, competences="test.inexistante") == 0


def test_perimer_par_prefixe(tache):
    _deux_competences(tache)
    assert services.perimer(tache, competences="test") == 0  # pas de point : code exact
    assert services.perimer(tache, competences="test.") == 2


def test_perimer_annule_la_demande_en_cours_et_ecarte_son_resultat(tache):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)

    def pendant(requete):  # l'objet change pendant que l'assistant lit
        services.perimer(tache)
        return {"libelle": "trop tard"}

    with essais.reponses_simulees({CODE: pendant}):
        services.traiter(demande)
    demande.refresh_from_db()
    assert demande.statut == "annulee" and not Proposition.objects.exists()


def test_perimer_rien_a_faire_ne_journalise_pas(tache):
    assert services.perimer(tache) == 0
    assert not Journal.objects.filter(action="ia_propositions_perimees").exists()


# --- Filtre par compétence ---------------------------------------------------------------------

def test_normaliser_competences():
    n = services.normaliser_competences
    assert n(None) is None and n("") is None and n("  ") is None
    assert n("a.b, c.") == ("a.b", "c.") and n(["a"]) == ("a",) and n([]) == ()


def test_balise_filtree(tache):
    _deux_competences(tache)
    html = _rendre(f'{{% propositions objet competences="{CODE_AUTRE}" %}}', objet=tache)
    assert "Note" in html and "Libelle" not in html
    assert f'id="{rendu.id_bloc("socle.tache", tache.pk, CODE_AUTRE)}"' in html
    tout = _rendre("{% propositions objet %}", objet=tache)
    assert "Note" in tout and "Libelle" in tout
    assert f'id="{rendu.id_bloc("socle.tache", tache.pk)}"' in tout
    html = _rendre('{% propositions objet competences="test." %}', objet=tache)
    assert "Note" in html and "Libelle" in html


def test_tout_accepter_filtre(tache, utilisateur):
    _deux_competences(tache)
    acceptees = services.tout_accepter(tache, utilisateur, competences="test.autre")
    assert [p.champ for p in acceptees] == ["note"]
    assert [p.champ for p in services.propositions_de(tache)] == ["libelle"]
    assert services.tout_accepter(tache, utilisateur, competences=[]) == []
    assert len(services.tout_accepter(tache, utilisateur, competences="test.")) == 1


def test_tout_accepter_filtre_par_la_vue(connecte, tache):
    _deux_competences(tache)
    jeton = rendu.jeton_objet("socle.tache", tache.pk, competences=CODE_AUTRE)
    reponse = connecte.post(reverse("assistant:tout_accepter"), {"jeton": jeton},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert [c for c, _ in outils.ACCEPTEES] == ["note"]
    html = reponse.content.decode()
    assert f'id="{rendu.id_bloc("socle.tache", tache.pk, CODE_AUTRE)}"' in html
    assert "Libelle" not in html  # le filtre est gardé dans la réponse
    assert [p.champ for p in services.propositions_de(tache)] == ["libelle"]


# --- Correction typée ---------------------------------------------------------------------------

LONG = "Un texte proposé assez long pour dépasser quatre-vingts caractères, sur une seule ligne."


def _proposition(tache, champ, valeur):
    outils.preparer(tache, CODE_VALEURS, {champ: valeur})
    return services.propositions_de(tache).get(champ=champ)


def _accepter(client, proposition, valeur):
    return client.post(reverse("assistant:accepter", args=[proposition.pk]),
                       {"valeur": valeur}, HTTP_HX_REQUEST="true")


def test_type_de_correction(tache):
    attendu = {"date": ("2026-03-12", "date"), "oui": (True, "oui_non"),
               "court": ("Court", "texte"), "long": (LONG, "texte_long"),
               "lignes": ("a\nb", "texte_long"), "liste": (["a"], "composee"),
               "dico": ({"a": 1}, "composee"), "nombre": (12, "texte")}
    outils.preparer(tache, CODE_VALEURS, {k: v for k, (v, _) in attendu.items()})
    for p in services.propositions_de(tache):
        assert p.type_correction == attendu[p.champ][1], p.champ


def test_correction_date(connecte, tache):
    p = _proposition(tache, "date", "2026-03-12")
    html = _rendre("{% propositions objet %}", objet=tache)
    assert f'<input type="date" id="assistant-valeur-{p.pk}" name="valeur" value="2026-03-12">' \
        in html
    assert ">12/03/2026</strong>" in html  # affichée à la française
    reponse = _accepter(connecte, p, "15/03/2026")
    assert reponse.status_code == 422 and "Date attendue" in reponse.content.decode()
    assert _accepter(connecte, p, "2026-03-15").status_code == 200
    p.refresh_from_db()
    assert p.statut == "corrigee" and p.valeur_retenue == "2026-03-15"
    assert outils.ACCEPTEES == [("date", "2026-03-15")]


def test_correction_oui_non(connecte, tache):
    p = _proposition(tache, "signature", True)
    html = _rendre("{% propositions objet %}", objet=tache)
    assert '<input type="radio" name="valeur" value="oui" checked>' in html
    assert '<input type="radio" name="valeur" value="non">' in html
    assert ">Oui</strong>" in html  # valeur affichée en mots
    assert _accepter(connecte, p, "peut-être").status_code == 422
    assert _accepter(connecte, p, "non").status_code == 200
    p.refresh_from_db()
    assert p.statut == "corrigee" and p.valeur_retenue is False
    q = _proposition(Tache.objects.create(type=Tache.Type.LIBRE, libelle="B"), "signature", True)
    _accepter(connecte, q, "oui")
    q.refresh_from_db()
    assert q.statut == "acceptee" and q.valeur_retenue is True


def test_correction_texte_long(connecte, tache):
    p = _proposition(tache, "conclusion", "Première ligne.\nSeconde ligne.")
    html = _rendre("{% propositions objet %}", objet=tache)
    assert f'<textarea id="assistant-valeur-{p.pk}" name="valeur" rows="6">' in html
    # Le navigateur renvoie les fins de ligne en CRLF : même texte, donc « acceptée ».
    assert _accepter(connecte, p, "Première ligne.\r\nSeconde ligne.").status_code == 200
    p.refresh_from_db()
    assert p.statut == "acceptee"
    q = _proposition(Tache.objects.create(type=Tache.Type.LIBRE, libelle="B"), "long", LONG)
    assert "<textarea" in _rendre("{% propositions objet %}", objet=q.objet())


def test_correction_texte_court_inchangee(connecte, tache):
    p = _proposition(tache, "libelle", "Court")
    html = _rendre("{% propositions objet %}", objet=tache)
    assert f'<input type="text" id="assistant-valeur-{p.pk}" name="valeur" value="Court"' in html
    _accepter(connecte, p, "Corrigé")
    p.refresh_from_db()
    assert p.statut == "corrigee" and p.valeur_retenue == "Corrigé"


def test_valeur_composee_non_modifiable(connecte, tache):
    p = _proposition(tache, "choix", ["a", "b"])
    html = _rendre("{% propositions objet %}", objet=tache)
    assert "Pour changer ce choix, ignorez la proposition et saisissez directement." in html
    assert "Corriger avant d'accepter" not in html
    reponse = _accepter(connecte, p, "a, b, c")
    assert reponse.status_code == 422 and "ignorez la proposition" in reponse.content.decode()
    p.refresh_from_db()
    assert p.statut == "proposee"
    assert _accepter(connecte, p, "").status_code == 200  # sans correction : acceptée
    p.refresh_from_db()
    assert p.statut == "acceptee" and p.valeur_retenue == ["a", "b"]


# --- Conservation --------------------------------------------------------------------------------

def _demande_close(tache, horloge, statut="terminee", entree=None):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé"}}):
        demande = services.traiter(services.demander(CODE, objet=tache,
                                                     entree=entree or {"texte": TEMOIN}))
    if statut != "terminee":
        DemandeIA.objects.filter(pk=demande.pk).update(statut=statut)
    return demande


def test_alleger_les_seules_demandes_anciennes_et_closes(horloge, tache, utilisateur):
    ancienne = _demande_close(tache, horloge)
    services.accepter(services.propositions_de(tache).get(), utilisateur)
    echec = _demande_close(Tache.objects.create(type=Tache.Type.LIBRE, libelle="E"), horloge,
                           statut="echec")
    services.ignorer(Proposition.objects.get(demande=echec), utilisateur)
    attente = _demande_close(Tache.objects.create(type=Tache.Type.LIBRE, libelle="P"), horloge)
    horloge.avancer(days=31)
    recente = _demande_close(Tache.objects.create(type=Tache.Type.LIBRE, libelle="R"), horloge)
    services.accepter(Proposition.objects.get(demande=recente), utilisateur)
    en_file = services.demander(CODE, objet=Tache.objects.create(type=Tache.Type.LIBRE,
                                                                  libelle="F"),
                                entree={"texte": TEMOIN})
    DemandeIA.objects.filter(pk=en_file.pk).update(cree_le=horloge() - timedelta(days=60))

    assert services.alleger_demandes_anciennes() == 2
    for demande in (ancienne, echec):
        demande.refresh_from_db()
        assert demande.entree == {} and demande.resultat is None
    proposition = Proposition.objects.get(demande=ancienne)
    assert proposition.statut == "acceptee" and proposition.valeur == "Proposé"
    assert proposition.valeur_retenue == "Proposé"
    for demande in (attente, recente, en_file):  # proposition à décider, récente, en file
        demande.refresh_from_db()
        assert demande.entree == {"texte": TEMOIN}
    assert DemandeIA.objects.count() == 5  # rien n'est supprimé
    # Décision D78 : rangées dans les archives du journal avant d'être retirées de la base.
    entree = Journal.objects.get(action="ia_demandes_archivees")
    assert entree.detail == {"demandes": 2, "jours": 30}
    assert services.alleger_demandes_anciennes() == 0  # idempotent


def test_alleger_suit_le_parametre(horloge, tache, utilisateur):
    demande = _demande_close(tache, horloge, statut="annulee")
    services.ignorer(services.propositions_de(tache).get(), utilisateur)
    horloge.avancer(days=3)
    assert services.alleger_demandes_anciennes() == 0
    essais.allumer(conservation_jours=2)
    assert services.alleger_demandes_anciennes() == 1
    demande.refresh_from_db()
    assert demande.entree == {}


def test_conservation_bornee(connecte):
    reponse = connecte.post(reverse("assistant:parametre", args=["conservation_jours"]),
                            {"conservation_jours": "0"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422
    assert ParametresIA.charger().conservation_jours == 30
    reponse = connecte.post(reverse("assistant:parametre", args=["conservation_jours"]),
                            {"conservation_jours": "7"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert ParametresIA.charger().conservation_jours == 7


def test_conservation_dans_l_entretien_avant_la_sauvegarde(settings):
    fonctions = list(settings.ENTRETIEN_FONCTIONS)
    chemin = "apps.assistant.services.alleger_demandes_anciennes"
    assert chemin in fonctions
    assert fonctions.index(chemin) < fonctions.index(
        "apps.sauvegarde.automatique.sauvegarder_si_due")
    assert fonctions[-1] == "apps.sauvegarde.automatique.sauvegarder_si_due"


# --- Écran de réglages ----------------------------------------------------------------------------

def test_tableau_des_competences(connecte):
    ParametresIA.objects.update_or_create(pk=1, defaults={"fournisseur": "maison"})  # D132
    html = connecte.get(reverse("assistant:ecran")).content.decode()
    assert "Ce que l'assistant sait faire" in html
    assert ("L'assistant prépare ; rien n'est envoyé, facturé ni validé sans vous. "
            "Il ne parle qu'à un ordinateur de votre réseau.") in html
    assert "<td>Compétence test.valeurs</td><td>Propose des valeurs.</td>" in html
    assert "<td>Lire la tâche (test)</td><td></td>" in html  # sans description
    assert "Essai de connexion" not in html.split("Ce que l'assistant sait faire")[1] \
        .split("</table>")[0]  # l'essai du socle n'est pas un travail
    assert "Conservation" in html and "conservation_jours" in html
    assert f'href="{reverse("assistant:a_verifier")}"' in html
