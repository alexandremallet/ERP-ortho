"""File des demandes de l'assistant : création, idempotence, traitement, reprises."""
import logging
import threading
from datetime import timedelta

import pytest
from django.db import connection

from apps.assistant import essais, services
from apps.assistant.models import DemandeIA, ParametresIA, Proposition
from apps.socle.models import Journal, Tache
from connecteurs.ia import IAInjoignable, ReponseIAInvalide

from .conftest import APRES, CODE, TEMOIN

pytestmark = pytest.mark.django_db


def test_eteint_par_defaut_demander_rend_none(tache):
    assert ParametresIA.charger().active is False
    assert services.actif() is False
    assert services.etat().raison == "L'assistant est éteint."
    assert services.demander(CODE, objet=tache) is None
    assert DemandeIA.objects.count() == 0


def test_competence_inconnue_erreur_claire(tache):
    essais.allumer()
    with pytest.raises(LookupError, match="inconnue"):
        services.demander("pas.declaree", objet=tache)


def test_demander_puis_traiter(tache, utilisateur):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Bilan", "note": None}}) as client:
        demande = services.demander(CODE, objet=tache, entree={"texte": "abc"},
                                    utilisateur=utilisateur)
        assert demande.statut == "en_attente" and demande.objet_type == "socle.tache"
        demande = services.traiter(demande)
    assert demande.statut == "terminee" and demande.duree_ms is not None
    assert demande.simulee is True
    assert demande.resultat["donnees"] == {"libelle": "Bilan", "note": None}
    requete = client.requetes[0]
    assert requete.competence == CODE and requete.demande_id == demande.pk
    assert requete.utilisateur == "abc"
    propositions = list(services.propositions_de(tache))
    assert [(p.champ, p.valeur, p.statut) for p in propositions] == [
        ("libelle", "Bilan", "proposee")]
    assert APRES == [demande.pk]
    tache.refresh_from_db()
    assert tache.libelle == "Tâche fictive"  # rien n'est appliqué sans acceptation
    actions = list(Journal.objects.order_by("id").values_list("action", flat=True))
    assert "ia_demande_creee" in actions and "ia_demande_terminee" in actions


def test_mode_simule_par_defaut_utilise_l_exemple(tache):
    essais.allumer()
    demande = services.traiter(services.demander(CODE, objet=tache))
    assert demande.statut == "terminee" and demande.simulee
    assert services.propositions_de(tache).get().valeur == "Libellé d'exemple"


def test_mode_simule_sans_exemple_aucune_proposition(tache, competence_factice):
    from dataclasses import replace

    from apps.assistant import registre

    registre.enregistrer(replace(competence_factice, exemple=None))
    essais.allumer()
    demande = services.traiter(services.demander(CODE, objet=tache))
    assert demande.statut == "terminee" and demande.simulee
    assert not services.propositions_de(tache).exists()


def test_idempotence_par_cle(tache):
    essais.allumer()
    premiere = services.demander(CODE, objet=tache, cle="cle-1")
    seconde = services.demander(CODE, objet=tache, cle="cle-1")
    assert premiere.pk == seconde.pk
    assert DemandeIA.objects.count() == 1
    sans_cle = services.demander(CODE, objet=tache)
    assert sans_cle.pk != premiere.pk


def test_propositions_precedentes_perimees(tache):
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": "Ancien"}}):
        services.traiter(services.demander(CODE, objet=tache, cle="cle-1"))
    ancienne = Proposition.objects.get()
    assert ancienne.statut == "proposee"
    nouvelle = services.demander(CODE, objet=tache, cle="cle-1")
    ancienne.refresh_from_db()
    assert ancienne.statut == "perimee"
    assert nouvelle.statut == "en_attente"
    assert not services.propositions_de(tache).exists()


def test_ordre_de_traitement(tache, horloge):
    essais.allumer()
    vus = []

    def repondre(requete):
        vus.append(requete.demande_id)
        return {"libelle": "x"}

    premiere = services.demander(CODE, objet=tache)
    horloge.avancer(seconds=1)
    seconde = services.demander(CODE, objet=tache)
    with essais.reponses_simulees({CODE: repondre}):
        assert services.traiter_file(limite=1) == 1
        assert vus == [premiere.pk]
        assert services.traiter_file() == 1
    assert vus == [premiere.pk, seconde.pk]
    assert services.traiter_file() == 0


def test_injoignable_reprise_1_5_15_minutes(tache, horloge):
    essais.allumer()
    debut = horloge.instant

    def panne(requete):
        raise IAInjoignable("L'assistant est injoignable : il reprendra au retour sur le "
                            "réseau de la maison.")

    demande = services.demander(CODE, objet=tache)
    attendus = [1, 5, 15, 15, 15]
    with essais.reponses_simulees({CODE: panne}):
        for minutes in attendus:
            assert services.traiter_file() == 1
            demande.refresh_from_db()
            assert demande.statut == "en_attente"
            assert demande.prochain_essai_le == horloge.instant + timedelta(minutes=minutes)
            assert "injoignable" in demande.message_erreur
            assert services.traiter_file() == 0  # pas encore dû
            horloge.avancer(minutes=minutes)
    assert demande.essais_injoignable == 5 and demande.essais == 0  # sans limite
    with essais.reponses_simulees({CODE: {"libelle": "Revenu"}}):
        assert services.traiter_file() == 1
    demande.refresh_from_db()
    assert demande.statut == "terminee" and demande.message_erreur == ""
    assert horloge.instant > debut


def test_injoignable_arrete_le_passage(tache):
    essais.allumer()
    services.demander(CODE, objet=tache)
    services.demander(CODE, objet=tache)

    def panne(requete):
        raise IAInjoignable("injoignable")

    with essais.reponses_simulees({CODE: panne}) as client:
        assert services.traiter_file() == 1
    assert len(client.requetes) == 1


def test_echec_apres_essais_max(tache):
    essais.allumer(essais_max=2)
    demande = services.demander(CODE, objet=tache)
    with essais.reponses_simulees({CODE: {"mauvais": "champ"}}):
        services.traiter(demande)
        demande.refresh_from_db()
        assert demande.statut == "en_attente" and demande.essais == 1
        services.traiter(demande)
    demande.refresh_from_db()
    assert demande.statut == "echec" and demande.essais == 2
    assert "forme attendue" in demande.message_erreur
    assert Journal.objects.filter(action="ia_demande_echec").count() == 1


def test_exception_de_la_competence_message_simple(tache, competence_factice, caplog):
    from dataclasses import replace

    from apps.assistant import registre

    def interpreter(demande, reponse):
        raise KeyError(TEMOIN)

    registre.enregistrer(replace(competence_factice, interpreter=interpreter))
    essais.allumer(essais_max=1)
    caplog.set_level(logging.DEBUG)
    demande = services.traiter(services.demander(CODE, objet=tache))
    assert demande.statut == "echec"
    assert demande.message_erreur == services.MESSAGE_ERREUR_INTERNE
    assert TEMOIN not in caplog.text


def test_relancer_et_annuler(tache, utilisateur):
    essais.allumer(essais_max=1)
    with essais.reponses_simulees({CODE: {"mauvais": 1}}):
        demande = services.traiter(services.demander(CODE, objet=tache))
    assert demande.statut == "echec"
    demande = services.relancer(demande, utilisateur)
    assert demande.statut == "en_attente" and demande.essais == 0
    demande = services.annuler(demande, utilisateur)
    assert demande.statut == "annulee"
    assert services.traiter_file() == 0
    actions = set(Journal.objects.values_list("action", flat=True))
    assert {"ia_demande_relancee", "ia_demande_annulee"} <= actions


def test_annulee_pendant_le_traitement_resultat_ecarte(tache, utilisateur):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)

    def repondre(requete):
        services.annuler(DemandeIA.objects.get(pk=requete.demande_id), utilisateur)
        return {"libelle": "trop tard"}

    with essais.reponses_simulees({CODE: repondre}):
        demande = services.traiter(demande)
    assert demande.statut == "annulee"
    assert not Proposition.objects.exists()


def test_demande_interrompue_remise_en_file(tache, horloge):
    essais.allumer()
    demande = services.demander(CODE, objet=tache)
    DemandeIA.objects.filter(pk=demande.pk).update(statut="en_cours",
                                                   debut_le=horloge.instant)
    # Temps d'attente réglé : 600 s → une demande n'est « interrompue » qu'après 15 min.
    assert services.age_demande_interrompue_minutes() == 15
    horloge.avancer(minutes=14)
    assert services.reprendre_demandes_interrompues() == 0
    horloge.avancer(minutes=2)
    assert services.reprendre_demandes_interrompues() == 1
    demande.refresh_from_db()
    assert demande.statut == "en_attente"
    assert services.traiter_file() == 1


def test_age_d_interruption_jamais_sous_10_minutes():
    essais.allumer(delai_secondes=60)
    assert services.age_demande_interrompue_minutes() == 10


def test_jetons_enregistres(tache):
    from connecteurs.ia import ReponseIA

    essais.allumer()
    reponse = ReponseIA(texte='{"libelle": "x"}', donnees={"libelle": "x"}, duree_ms=5,
                        jetons_entree=300, jetons_sortie=12, modele="m", simule=True)
    with essais.reponses_simulees({CODE: lambda requete: reponse}):
        demande = services.traiter(services.demander(CODE, objet=tache))
    assert (demande.jetons_entree, demande.jetons_sortie) == (300, 12)


def test_reprise_dans_l_entretien(settings):
    assert "apps.assistant.services.reprendre_demandes_interrompues" in \
        settings.ENTRETIEN_FONCTIONS


def test_eteint_la_file_ne_traite_rien(tache):
    DemandeIA.objects.create(competence=CODE, objet_type="socle.tache", objet_id=tache.pk)
    assert services.traiter_file() == 0
    assert DemandeIA.objects.get().statut == "en_attente"


def test_essai_traite_meme_eteint(utilisateur):
    demande = services.demander_essai(utilisateur)  # simulé : toujours « réglé »
    assert demande is not None
    assert services.traiter_file() == 1
    demande.refresh_from_db()
    assert demande.statut == "terminee" and demande.resultat["texte"] == "OK"


def test_raisonnement_du_reglage(tache):
    essais.allumer(raisonnement=True)
    with essais.reponses_simulees({CODE: {"libelle": "x"}}) as client:
        services.traiter(services.demander(CODE, objet=tache))
    assert client.requetes[0].raisonnement is True
    assert client.requetes[0].max_jetons == 100 + services.RESERVE_RAISONNEMENT


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_aucune_transaction_ouverte_pendant_l_appel(tache):
    """Pendant l'appel au modèle, une autre connexion écrit dans la base sans attendre."""
    essais.allumer()
    demande = services.demander(CODE, objet=tache)
    constats = {}

    def repondre(requete):
        constats["atomique"] = connection.in_atomic_block
        constats["autocommit"] = connection.get_autocommit()

        def ecrire():
            from django.db import connection as connexion_du_fil
            try:
                Tache.objects.create(type=Tache.Type.LIBRE, libelle="écrite pendant l'appel")
                constats["ecriture"] = "ok"
            except Exception as erreur:
                constats["ecriture"] = type(erreur).__name__
            finally:
                connexion_du_fil.close()

        fil = threading.Thread(target=ecrire)
        fil.start()
        fil.join(10)
        return {"libelle": "x"}

    with essais.reponses_simulees({CODE: repondre}):
        demande = services.traiter(demande)
    assert constats == {"atomique": False, "autocommit": True, "ecriture": "ok"}
    assert demande.statut == "terminee"
    assert Tache.objects.filter(libelle="écrite pendant l'appel").exists()


def test_journal_et_journaux_techniques_sans_contenu(tache, utilisateur, caplog):
    caplog.set_level(logging.DEBUG)
    essais.allumer()
    with essais.reponses_simulees({CODE: {"libelle": f"Réponse {TEMOIN}"}}):
        demande = services.demander(CODE, objet=tache, entree={"texte": f"Envoi {TEMOIN}"},
                                    utilisateur=utilisateur)
        services.traiter(demande)
    proposition = services.propositions_de(tache).get()
    services.accepter(proposition, utilisateur)
    services.demander(CODE, objet=tache, entree={"texte": TEMOIN})
    for entree in Journal.objects.all():
        assert TEMOIN not in str(entree.detail), entree.action
    assert TEMOIN not in caplog.text
    terminee = Journal.objects.get(action="ia_demande_terminee")
    assert terminee.detail["competence"] == CODE
    assert "duree_ms" in terminee.detail and terminee.objet_id == demande.pk
