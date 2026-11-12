"""Paramètres du cabinet, avertissements, gabarit, vérifications Django."""
import pytest
from django.core.management import call_command

from apps.socle import avertissements
from apps.socle.avertissements import Avertissement
from apps.socle.models import ParametresCabinet


@pytest.mark.django_db
def test_parametres_singleton_vides_par_defaut():
    a = ParametresCabinet.charger()
    b = ParametresCabinet.charger()
    assert a.pk == b.pk == 1
    assert ParametresCabinet.objects.count() == 1
    assert a.nom == "" and a.iban == "" and a.verrouillage_minutes == 15
    autre = ParametresCabinet(nom="Fictive")
    autre.save()
    assert ParametresCabinet.objects.count() == 1
    with pytest.raises(Exception):
        a.delete()


def test_avertissements_registre_tri_et_echec_isole():
    def info():
        return Avertissement("info", "pour information")

    def alerte():
        return [Avertissement("alerte", "disque non chiffré (essai)")]

    def casse():
        raise RuntimeError("panne")

    for f in (info, alerte, casse):
        avertissements.enregistrer(f)
    avertissements.enregistrer(info)  # idempotent
    try:
        resultats = avertissements.collecter()
        messages = [a.message for a in resultats]
        assert messages.count("pour information") == 1
        assert messages.index("disque non chiffré (essai)") < messages.index("pour information")
        assert any("n'a pas pu" in m for m in messages)
    finally:
        for f in (info, alerte, casse):
            avertissements.retirer(f)


def test_niveau_inconnu_refuse():
    with pytest.raises(ValueError):
        Avertissement("grave", "x")


@pytest.mark.django_db
def test_accueil_affiche_les_avertissements(connecte):
    page = connecte.get("/").content.decode()
    assert "Paramètres du cabinet incomplets" in page
    assert "Mode simulation" in page


@pytest.mark.django_db
def test_gabarit_maitre_detail(connecte):
    page = connecte.get("/").content.decode()
    assert 'id="arbre"' in page and 'id="detail"' in page
    assert 'id="bouton-arbre"' in page
    for lien in ('href="/"', 'href="/taches/"', 'href="/parametres/"', 'href="/journal/"'):
        assert lien in page
    assert 'action="/verrouiller/"' in page
    assert 'data-verrouillage-minutes="15"' in page
    assert "htmx.min.js" in page
    assert "http://" not in page and "https://" not in page  # aucune ressource externe


def test_aucune_ressource_externe_dans_les_statiques():
    from django.conf import settings
    for chemin in ("css/socle.css", "js/socle.js"):
        texte = (settings.BASE_DIR / "static" / chemin).read_text(encoding="utf-8")
        assert "http://" not in texte and "https://" not in texte, chemin


def test_check_django():
    call_command("check")


@pytest.mark.django_db
def test_migrations_a_jour():
    call_command("makemigrations", "socle", "--check", "--dry-run", verbosity=0)
