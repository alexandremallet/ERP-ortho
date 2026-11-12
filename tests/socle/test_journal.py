"""Journal d'audit : ajout seul (brief §7 « Données », §10)."""
import pytest

from apps.socle.journal import tracer
from apps.socle.models import Journal, JournalImmuable, ParametresCabinet

pytestmark = pytest.mark.django_db


def test_tracer_enregistre_l_objet_et_le_detail(utilisateur):
    parametres = ParametresCabinet.charger()
    entree = tracer("essai", parametres, utilisateur=utilisateur, champ="nom", nombre=3)
    entree.refresh_from_db()
    assert entree.action == "essai"
    assert (entree.objet_type, entree.objet_id) == ("socle.parametrescabinet", 1)
    assert entree.detail == {"champ": "nom", "nombre": 3}
    assert entree.utilisateur == utilisateur


def test_tracer_sans_objet_ni_utilisateur():
    entree = tracer("demarrage")
    assert entree.objet_type == "" and entree.objet_id is None and entree.utilisateur is None


def test_detail_non_serialisable_refuse():
    with pytest.raises(TypeError):
        tracer("essai", objet_bizarre=object())
    assert not Journal.objects.exists()


def test_mise_a_jour_refusee():
    entree = tracer("essai")
    entree.action = "falsifie"
    with pytest.raises(JournalImmuable):
        entree.save()
    with pytest.raises(JournalImmuable):
        Journal.objects.filter(pk=entree.pk).update(action="falsifie")
    entree.refresh_from_db()
    assert entree.action == "essai"


def test_suppression_refusee():
    entree = tracer("essai")
    with pytest.raises(JournalImmuable):
        entree.delete()
    with pytest.raises(JournalImmuable):
        Journal.objects.all().delete()
    assert Journal.objects.filter(pk=entree.pk).exists()


def test_admin_en_lecture_seule(admin_client):
    tracer("essai")
    entree = Journal.objects.get(action="essai")
    assert admin_client.get("/admin/socle/journal/").status_code == 200
    assert admin_client.get(f"/admin/socle/journal/{entree.pk}/delete/").status_code == 403
    assert admin_client.get("/admin/socle/journal/add/").status_code == 403


def test_ecran_journal_filtre_par_action(connecte):
    tracer("action_un")
    tracer("action_deux")
    page = connecte.get("/journal/?action=action_un").content.decode()
    assert "<td>action_un</td>" in page
    assert "<td>action_deux</td>" not in page
    assert connecte.get("/journal/?page=999").status_code == 200
