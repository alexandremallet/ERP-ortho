"""Tâches de la liste « à faire » (brief §6.11)."""
from datetime import date

import pytest

from apps.socle import taches
from apps.socle.models import Journal, ParametresCabinet, Tache

pytestmark = pytest.mark.django_db

T = Tache.Type


def test_ouvrir_est_idempotente_sur_la_cle():
    objet = ParametresCabinet.charger()
    a = taches.ouvrir(T.ADELI_MANQUANT, "Obtenir le numéro ADELI", cle="adeli:1", objet=objet,
                      url_cible="/parametres/")
    b = taches.ouvrir(T.ADELI_MANQUANT, "Autre libellé", cle="adeli:1")
    assert a.pk == b.pk
    assert Tache.objects.count() == 1
    assert b.libelle == "Obtenir le numéro ADELI"
    assert (a.objet_type, a.objet_id) == ("socle.parametrescabinet", 1)
    assert Journal.objects.filter(action="tache_ouverte").count() == 1


def test_tache_close_pas_rouverte_sauf_demande():
    a = taches.ouvrir(T.VEILLE_NGAP, "Vérifier la NGAP", cle="ngap:2026-03")
    assert taches.clore("ngap:2026-03").statut == Tache.Statut.FAITE

    b = taches.ouvrir(T.VEILLE_NGAP, "Vérifier la NGAP", cle="ngap:2026-03")
    assert b.pk == a.pk and b.statut == Tache.Statut.FAITE
    assert Tache.objects.count() == 1

    c = taches.ouvrir(T.VEILLE_NGAP, "Vérifier la NGAP", cle="ngap:2026-03", rouvrir=True)
    assert c.pk != a.pk and c.statut == Tache.Statut.A_FAIRE
    d = taches.ouvrir(T.VEILLE_NGAP, "Vérifier la NGAP", cle="ngap:2026-03", rouvrir=True)
    assert d.pk == c.pk  # une seule tâche ouverte par clé
    assert Tache.objects.count() == 2


def test_clore_trace_et_date():
    tache = taches.ouvrir(T.APPEL, "Appeler le secrétariat", cle="appel:1")
    taches.clore("appel:1")
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE and tache.close_le is not None
    entree = Journal.objects.get(action="tache_statut")
    assert entree.detail == {"de": "a_faire", "vers": "faite"}
    assert taches.clore("appel:1") is None  # plus rien d'ouvert
    assert taches.clore("inconnue") is None


def test_tache_libre():
    tache = taches.ajouter_libre("  Commander des enveloppes  ", date(2026, 3, 10))
    assert tache.type == T.LIBRE and tache.cle is None
    assert tache.libelle == "Commander des enveloppes"
    taches.ajouter_libre("Commander des enveloppes")  # pas de dédoublonnage
    assert Tache.objects.filter(type=T.LIBRE).count() == 2
    with pytest.raises(ValueError):
        taches.ajouter_libre("   ")


def test_entrees_refusees():
    with pytest.raises(ValueError):
        taches.ouvrir("inconnu", "x", cle="k")
    with pytest.raises(ValueError):
        taches.ouvrir(T.APPEL, "x", cle="")
    with pytest.raises(ValueError):
        taches.ouvrir(T.APPEL, "x", cle="k", url_cible="https://exemple.invalid/")


def test_une_tache_ne_se_supprime_pas():
    tache = taches.ajouter_libre("Essai")
    with pytest.raises(Exception):
        tache.delete()


def test_accueil_liste_ajoute_et_marque_faite(connecte):
    taches.ouvrir(T.REVUE_HEBDOMADAIRE, "Revue de la semaine", cle="revue:2026-10",
                  url_cible="/journal/")
    page = connecte.get("/").content.decode()
    assert 'href="/journal/"' in page and "Revue de la semaine" in page

    connecte.post("/taches/ajouter/", {"libelle": "Rappeler l'EHPAD fictif", "echeance": "2026-03-05"})
    libre = Tache.objects.get(type=T.LIBRE)
    assert libre.echeance == date(2026, 3, 5)

    reponse = connecte.post(f"/taches/{libre.pk}/statut/", {"statut": "faite"},
                            HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200 and "tache-faite" in reponse.content.decode()
    libre.refresh_from_db()
    assert libre.statut == Tache.Statut.FAITE
    assert "Rappeler l&#x27;EHPAD fictif" not in connecte.get("/").content.decode()
    assert connecte.post(f"/taches/{libre.pk}/statut/", {"statut": "faite"}).status_code == 400


def test_liste_des_taches_filtrable(connecte):
    taches.ajouter_libre("Tâche close")
    taches.changer_statut(Tache.objects.get(), Tache.Statut.ANNULEE)
    assert "Tâche close" not in connecte.get("/taches/").content.decode()
    assert "Tâche close" in connecte.get("/taches/?statut=annulee").content.decode()
    assert "Tâche close" in connecte.get("/taches/?statut=toutes&type=libre").content.decode()
