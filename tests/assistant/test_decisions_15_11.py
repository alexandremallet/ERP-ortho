"""Décisions de l'utilisateur du 15/11/2026 appliquées à l'assistant.

- D76 « L'ordinateur est allumé entre 18H et 20H » : heures de travail ; hors de ces heures,
  aucun essai, aucune erreur, aucun incident ; dans la plage, un seul signalement sobre.
- D78 « On garde des logs sans cesse, on les consolide juste tout les 30 jours » : ce que
  l'assistant a lu est rangé dans les archives du journal avant d'être retiré de la base.
- D74 « l'assistant ne dois pas etre appelé par le user, il est masqué » : les aides « à la
  demande » peuvent être masquées (affichées par défaut depuis D122 du 22/11/2026).
- D121 du 22/11/2026 : une seconde plage, 23 h – 6 h par défaut (tests détaillés dans
  test_decisions_22_11.py).

Faux modèle seulement (ClientIASimule), heure simulée. Les heures de travail ne
concernent que le modèle de la maison : depuis la décision D132 du 23/11/2026 (modèle payant
par défaut), ces tests le choisissent explicitement (`MAISON`)."""
import html as html_module
import json
import logging
import zipfile
from datetime import datetime, timedelta

import pytest
from django.template import Context, Template
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.assistant import essais, plage, rendu, services
from apps.assistant.models import DemandeIA, Fournisseur, ParametresIA, Proposition
from apps.socle import journaux
from apps.socle.models import Incident, Journal, Tache
from connecteurs.ia import IAInjoignable

from .conftest import CODE, TEMOIN

pytestmark = pytest.mark.django_db
MAISON = Fournisseur.MAISON  # D132 : les heures de travail ne valent que pour la maison


def local(heure, minute=0, jour=14, mois=11):
    """Instant à l'heure du cabinet (Europe/Paris)."""
    return timezone.make_aware(datetime(2026, mois, jour, heure, minute))


def regler(horloge, heure, minute=0, jour=14, mois=11):
    horloge.instant = local(heure, minute, jour, mois)


def panne(requete):
    raise IAInjoignable("L'assistant est injoignable : il reprendra au retour sur le réseau "
                        "de la maison.")


def _tache(libelle="Tâche fictive"):
    return Tache.objects.create(type=Tache.Type.LIBRE, libelle=libelle)


def _rendre(gabarit, **contexte):
    return html_module.unescape(
        Template("{% load assistant %}" + gabarit).render(Context(contexte)))


def _page(client, url):
    return html_module.unescape(client.get(url).content.decode())


# =============================================================================================
# D76 — heures de travail
# =============================================================================================


def test_reglages_par_defaut_de_18_h_a_20_h():
    p = ParametresIA.charger()
    assert (p.heure_debut, p.heure_fin, p.a_toute_heure) == (18, 20, False)
    assert (p.heure_debut_2, p.heure_fin_2, p.aides_a_la_demande) == (23, 6, True)  # D121, D122
    assert plage.texte_plage(p) == "de 18 h à 20 h et de 23 h à 6 h"


@pytest.mark.parametrize("heure, minute, dedans", [
    (17, 59, False), (18, 0, True), (19, 59, True), (20, 0, False), (3, 0, True),
    (12, 0, False),
])
def test_dans_la_plage(heure, minute, dedans):
    assert plage.dans_la_plage(ParametresIA.charger(), local(heure, minute)) is dedans


def test_plage_qui_passe_minuit_et_a_toute_heure():
    p = ParametresIA(fournisseur=MAISON, heure_debut=22, heure_fin=6)
    assert plage.dans_la_plage(p, local(23)) and plage.dans_la_plage(p, local(5, 59))
    assert not plage.dans_la_plage(p, local(6)) and not plage.dans_la_plage(p, local(12))
    assert plage.texte_reprise(p, local(12)) == "L'assistant reprendra à 22 h"
    assert plage.dans_la_plage(ParametresIA(heure_debut=9, heure_fin=9), local(3))
    toujours = ParametresIA(fournisseur=MAISON, a_toute_heure=True)
    assert plage.dans_la_plage(toujours, local(3)) and plage.texte_reprise(toujours) == ""
    assert plage.texte_plage(toujours) == "à toute heure"
    assert plage.texte_plage(ParametresIA(heure_debut=0, heure_fin=24)) == "à toute heure"


def test_prochaine_reprise_aujourd_hui_ou_demain():
    p = ParametresIA.charger()
    p.fournisseur = MAISON
    assert plage.prochaine_reprise(p, local(10)) == local(18)
    assert plage.texte_reprise(p, local(10)) == "L'assistant reprendra à 18 h"
    assert plage.prochaine_reprise(p, local(21)) == local(23)  # seconde plage (D121)
    assert plage.texte_reprise(p, local(21)) == "L'assistant reprendra à 23 h"
    p.heure_debut_2 = None  # une seule plage : demain à 18 h
    assert plage.prochaine_reprise(p, local(21)) == local(18, jour=15)
    assert plage.texte_reprise(p, local(21)) == "L'assistant reprendra demain à 18 h"
    assert plage.prochaine_reprise(p, local(18, 30)) is None


def test_hors_plage_aucun_essai_aucune_erreur(horloge, tache, caplog):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 10)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    caplog.set_level(logging.INFO, logger="ortho")
    with essais.reponses_simulees({CODE: panne}) as client:
        for _ in range(3):
            assert services.traiter_file() == 0
            horloge.avancer(hours=1)
    assert client.requetes == []  # l'ordinateur n'a même pas été appelé
    demande.refresh_from_db()
    assert (demande.statut, demande.essais, demande.essais_injoignable,
            demande.message_erreur) == ("en_attente", 0, 0, "")
    assert not Incident.objects.exists()
    assert not Journal.objects.filter(action__startswith="ia_demande_echec").exists()
    assert not [r for r in caplog.records if "injoignable" in r.getMessage()]
    assert ParametresIA.charger().injoignable_depuis is None
    # L'écran dit simplement quand l'assistant reprendra.
    regler(horloge, 10)
    assert "en attente. L'assistant reprendra à 18 h." in rendu.phrase_etat(demande)
    regler(horloge, 21)
    assert "L'assistant reprendra à 23 h." in rendu.phrase_etat(demande)
    html = _rendre("{% propositions objet %}", objet=tache)
    assert "L'assistant reprendra à 23 h" in html and "Réessayer maintenant" not in html


def test_reprise_a_18_h_meme_le_lendemain_sans_peremption(horloge, tache):
    """Une demande restée en attente n'expire pas parce que la plage est fermée."""
    essais.allumer(fournisseur=MAISON, a_toute_heure=False, delai_secondes=60)
    regler(horloge, 21)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    regler(horloge, 17, 59, jour=15)  # 21 heures plus tard
    assert services.reprendre_demandes_interrompues() == 0
    assert services.alleger_demandes_anciennes() == 0
    assert services.traiter_file() == 0
    regler(horloge, 18, jour=15)
    with essais.reponses_simulees({CODE: {"libelle": "Lu à 18 h"}}):
        assert services.traiter_file() == 1
    demande.refresh_from_db()
    assert demande.statut == "terminee" and demande.essais == 0
    assert Proposition.objects.get(demande=demande).valeur == "Lu à 18 h"


def test_dans_la_plage_injoignable_signale_une_fois_et_reessaie_discretement(
        horloge, tache, caplog, connecte):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 18, 12)
    premiere = services.demander(CODE, objet=tache, entree={"texte": "x"})
    seconde = services.demander(CODE, objet=_tache("Autre"), entree={"texte": "y"})
    caplog.set_level(logging.INFO, logger="ortho")
    with essais.reponses_simulees({CODE: panne}) as client:
        assert services.traiter_file() == 1
        horloge.avancer(seconds=30)
        assert services.traiter_file() == 0  # aucune autre demande avant l'essai discret
        assert len(client.requetes) == 1
        horloge.avancer(minutes=1)
        assert services.traiter_file() == 1  # un seul nouvel essai, sur la plus ancienne
        horloge.avancer(minutes=5)
        assert services.traiter_file() == 1
    assert len(client.requetes) == 3
    premiere.refresh_from_db()
    seconde.refresh_from_db()
    assert premiere.essais == 0 and premiere.statut == "en_attente"  # pas une erreur
    assert seconde.essais_injoignable == 0
    assert not Incident.objects.exists()
    messages = [r.getMessage() for r in caplog.records if "injoignable" in r.getMessage()]
    assert len(messages) == 1  # le journal n'est pas rempli à chaque essai
    p = ParametresIA.charger()
    assert p.injoignable_depuis == local(18, 12)
    page = _page(connecte, reverse("assistant:ecran"))
    assert "ne répond pas depuis 18 h 12" in page
    assert page.count("ne répond pas depuis") == 1
    # Le modèle répond de nouveau : fin du signalement, les deux demandes partent.
    horloge.avancer(minutes=15)
    with essais.reponses_simulees({CODE: {"libelle": "Revenu"}}):
        assert services.traiter_file() == 2
    p.refresh_from_db()
    assert p.injoignable_depuis is None and p.reprise_le is None
    assert "ne répond pas" not in _page(connecte, reverse("assistant:ecran"))


def test_fin_de_plage_oublie_le_signalement(horloge, tache, connecte):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 19, 50)
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    with essais.reponses_simulees({CODE: panne}):
        services.traiter_file()
    assert ParametresIA.charger().injoignable_depuis is not None
    regler(horloge, 20, 5)
    assert services.traiter_file() == 0
    p = ParametresIA.charger()
    assert p.injoignable_depuis is None and p.reprise_le is None
    page = _page(connecte, reverse("assistant:ecran"))
    assert "ne répond pas" not in page and "L'assistant reprendra à 23 h" in page


def test_reessayer_part_a_toute_heure(horloge, tache, utilisateur):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 10)
    demande = services.demander(CODE, objet=tache, entree={"texte": "x"})
    autre = services.demander(CODE, objet=_tache("Autre"), entree={"texte": "y"})
    services.relancer(demande, utilisateur)
    with essais.reponses_simulees({CODE: {"libelle": "Forcé"}}) as client:
        assert services.traiter_file() == 1  # seulement celle qu'on a relancée
    assert len(client.requetes) == 1
    demande.refresh_from_db()
    autre.refresh_from_db()
    assert demande.statut == "terminee" and not demande.essai_force
    assert autre.statut == "en_attente"
    # « Réessayer maintenant » de l'écran « À vérifier » : toutes les demandes en file.
    assert services.relancer_tout(utilisateur) == 1
    with essais.reponses_simulees({CODE: {"libelle": "Forcé"}}):
        assert services.traiter_file() == 1
    autre.refresh_from_db()
    assert autre.statut == "terminee"


def test_reessayer_hors_plage_injoignable_ne_signale_rien(horloge, tache, utilisateur):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 10)
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    services.demander(CODE, objet=_tache("Autre"), entree={"texte": "y"})
    assert services.relancer_tout(utilisateur) == 2
    with essais.reponses_simulees({CODE: panne}) as client:
        assert services.traiter_file() == 1
        assert services.traiter_file() == 0  # un essai volontaire suffit : l'autre attend
    assert len(client.requetes) == 1
    assert not DemandeIA.objects.filter(essai_force=True).exists()
    assert ParametresIA.charger().injoignable_depuis is None
    assert not Incident.objects.exists()


def test_essai_de_connexion_a_toute_heure(horloge, connecte):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 10)
    reponse = connecte.post(reverse("assistant:tester"))
    assert reponse.status_code == 200
    assert services.traiter_file() == 1
    assert DemandeIA.objects.get(competence="assistant.essai").statut == "terminee"


def test_a_verifier_hors_plage(horloge, tache, connecte):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False)
    regler(horloge, 10)
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    html = _page(connecte, reverse("assistant:a_verifier"))
    assert "1 demande attend : L'assistant reprendra à 18 h" in html
    assert "Essayer tout de suite" in html and "every 10s" not in html
    assert "est injoignable" not in html


def test_ecran_etat_en_mots_simples(horloge, tache, connecte):
    essais.allumer(fournisseur=MAISON, a_toute_heure=False, aides_a_la_demande=False)
    regler(horloge, 10)
    services.demander(CODE, objet=tache, entree={"texte": "x"})
    page = _page(connecte, reverse("assistant:ecran"))
    assert "Allumé." in page
    assert "<strong>Heures de travail :</strong> de 18 h à 20 h" in page
    assert "en pause, les demandes attendent. L'assistant reprendra à 18 h." in page
    assert "<strong>Demandes en attente :</strong> 1." in page
    assert "<strong>Dernière relève de la boîte mail :</strong> pas encore faite" in page
    assert "masquées, l'assistant travaille seul." in page
    ParametresIA.objects.update(derniere_releve_le=local(9, 5), a_toute_heure=True)
    page = _page(connecte, reverse("assistant:ecran") + "?fragment=etat")
    assert "aujourd'hui à 9 h 05" in page
    assert "Heures de travail :</strong> à toute heure." in page
    assert "c'est l'heure de travail" in page


def test_reglages_des_heures(connecte):
    page = _page(connecte, reverse("assistant:ecran"))
    assert 'name="heure_debut"' in page and 'name="heure_fin"' in page
    assert 'name="a_toute_heure"' in page and "<option value=\"18\" selected>18 h</option>" in page
    reponse = connecte.post(reverse("assistant:parametre", args=["heure_debut"]),
                            {"heure_debut": "17"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert reponse["HX-Trigger-After-Swap"] == "assistant-reglages"
    assert ParametresIA.charger().heure_debut == 17
    reponse = connecte.post(reverse("assistant:parametre", args=["heure_fin"]),
                            {"heure_fin": "25"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 422 and ParametresIA.charger().heure_fin == 20


# =============================================================================================
# D78 — rien n'est effacé : archives du journal
# =============================================================================================


@pytest.fixture
def archives(settings, tmp_path):
    settings.JOURNAUX_DIR = tmp_path / "journaux"
    return tmp_path / "journaux" / "archives"


def _close(tache, horloge, entree=None):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Proposé"}}):
        demande = services.traiter(services.demander(CODE, objet=tache,
                                                     entree=entree or {"texte": TEMOIN}))
    Proposition.objects.filter(demande=demande).update(statut="ignoree")
    return demande


def _lignes(chemin):
    with zipfile.ZipFile(chemin) as zf:
        (nom,) = zf.namelist()
        return [json.loads(l) for l in zf.read(nom).decode("utf-8").splitlines() if l]


def test_archive_avant_de_retirer_puis_idempotent(horloge, tache, archives):
    regler(horloge, 10, mois=10, jour=2)
    octobre = _close(tache, horloge)
    regler(horloge, 10, mois=11, jour=1)
    novembre = _close(_tache("N"), horloge)
    regler(horloge, 10, mois=12, jour=5)
    assert services.alleger_demandes_anciennes() == 2
    lignes = _lignes(archives / "assistant-2026-10.jsonl.zip")
    assert [l["demande"] for l in lignes] == [octobre.pk]
    ligne = lignes[0]
    assert ligne["competence"] == CODE and ligne["etat"] == "terminee"
    assert ligne["texte_lu"] == {"texte": TEMOIN}
    assert ligne["reponse_brute"]["donnees"] == {"libelle": "Proposé"}
    assert ligne["cree_le"].startswith("2026-10-02") and ligne["fin_le"]
    assert [l["demande"] for l in _lignes(archives / "assistant-2026-11.jsonl.zip")] == \
        [novembre.pk]
    for demande in (octobre, novembre):
        demande.refresh_from_db()
        assert demande.entree == {} and demande.resultat is None
        assert demande.archivee_le == horloge()
    entree = Journal.objects.get(action="ia_demandes_archivees")
    assert entree.detail == {"demandes": 2, "jours": 30}
    assert TEMOIN not in json.dumps(entree.detail)
    # Idempotent : rien n'est réarchivé.
    horloge.avancer(days=40)
    assert services.alleger_demandes_anciennes() == 0
    assert len(_lignes(archives / "assistant-2026-10.jsonl.zip")) == 1
    assert DemandeIA.objects.count() == 2  # rien n'est supprimé


def test_echec_de_l_archivage_rien_n_est_retire(horloge, tache, archives, monkeypatch):
    regler(horloge, 10, mois=10, jour=2)
    demande = _close(tache, horloge)
    regler(horloge, 10, mois=12, jour=5)

    def en_panne(*args, **kwargs):
        raise OSError(f"disque plein {TEMOIN}")

    monkeypatch.setattr(journaux, "archiver_lignes", en_panne)
    assert services.alleger_demandes_anciennes() == 0
    demande.refresh_from_db()
    assert demande.entree == {"texte": TEMOIN} and demande.resultat is not None
    assert demande.archivee_le is None
    incident = Incident.objects.get()
    assert incident.origine == "entretien" and incident.type_exception == "OSError"
    assert TEMOIN not in f"{incident.chemin} {incident.pile} {incident.vue}"
    assert not Journal.objects.filter(action="ia_demandes_archivees").exists()
    monkeypatch.undo()
    assert services.alleger_demandes_anciennes() == 1  # au passage suivant


def test_textes_de_l_ecran_de_conservation(connecte):
    page = _page(connecte, reverse("assistant:ecran"))
    assert ("Au bout de 30 jours, ce que l'assistant a lu est rangé dans les archives du "
            "journal ; rien n'est effacé.") in page
    assert "efface les textes" not in page and "sont effacés" not in page


# =============================================================================================
# D74 — aides « à la demande » masquées
# =============================================================================================


def test_balise_aides_a_la_demande():
    gabarit = "{% aides_a_la_demande as aides %}{% if aides %}OUI{% else %}NON{% endif %}"
    assert _rendre(gabarit) == "NON"  # assistant éteint
    p = ParametresIA.charger()
    p.active = True
    p.save()
    assert _rendre(gabarit) == "OUI"  # allumé, réglage par défaut : affichées (D122)
    essais.allumer(aides_a_la_demande=False)
    assert _rendre(gabarit) == "NON"
    essais.allumer()  # outil de test : aides affichées
    assert _rendre(gabarit) == "OUI"
    essais.allumer(active=False)
    assert _rendre(gabarit) == "NON"


def test_bouton_masque_mais_etat_d_une_demande_en_cours_visible(tache):
    essais.allumer(aides_a_la_demande=False)
    assert _rendre('{% bouton_assistant objet "test.factice" %}', objet=tache).strip() == ""
    services.demander(CODE, objet=tache, entree={"texte": "x"})  # lancée par le logiciel
    html = _rendre('{% bouton_assistant objet "test.factice" %}', objet=tache)
    assert "en file depuis" in html and "<button" not in html
    essais.allumer()
    html = _rendre('{% bouton_assistant objet "test.factice" %}', objet=tache)
    assert "en file depuis" in html  # demande en cours : l'état prend la place du bouton


def test_bouton_affiche_avec_les_aides(tache):
    essais.allumer()
    html = _rendre('{% bouton_assistant objet "test.factice" %}', objet=tache)
    assert "<button" in html and "Demander à l" in html


def test_propositions_deposees_restent_visibles_sans_les_aides(tache):
    essais.allumer(aides_a_la_demande=False)
    with essais.reponses_simulees({CODE: {"libelle": "Déposé"}}):
        services.traiter(services.demander(CODE, objet=tache, entree={"texte": "x"}))
    html = _rendre("{% propositions objet %}", objet=tache)
    assert "Déposé" in html and "Accepter" in html


def test_interrupteur_de_l_ecran(connecte):
    page = _page(connecte, reverse("assistant:ecran"))
    assert 'name="aides_a_la_demande"' in page
    assert ("Afficher aussi les aides à la demande (coller un e-mail, photo de l'agenda, "
            "reformuler…)") in page
    assert "Décochez la case pour les cacher." in page
    # Affichées par défaut (D122) ; l'interrupteur les recache, puis les remontre.
    reponse = connecte.post(reverse("assistant:parametre", args=["aides_a_la_demande"]),
                            {}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and ParametresIA.charger().aides_a_la_demande is False
    reponse = connecte.post(reverse("assistant:parametre", args=["aides_a_la_demande"]),
                            {"aides_a_la_demande": "on"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and ParametresIA.charger().aides_a_la_demande is True


def test_releve_bancaire_bouton_masque_sans_les_aides(rf, utilisateur):
    requete = rf.get("/")
    requete.user = utilisateur
    essais.allumer(aides_a_la_demande=False)
    html = render_to_string("relances/_etape_2.html", {"file_a_expliquer": []}, request=requete)
    assert 'class="sans-aides-a-la-demande"' in html
    assert ".sans-aides-a-la-demande .assistant-ligne-demander { display: none; }" in html
    essais.allumer()
    html = render_to_string("relances/_etape_2.html", {"file_a_expliquer": []}, request=requete)
    assert "sans-aides-a-la-demande" not in html
