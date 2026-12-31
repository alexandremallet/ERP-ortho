"""Édition en ligne du socle (``templates/socle/_champ.html``) dans un vrai navigateur :
une case ou une liste changée plusieurs fois de suite ne reste jamais affichée
« Enregistrement… » (défaut vu sur la fiche de l'acte le 22/11/2026).

Cause reproduite : HTMX recopie un moment sur le nouveau contrôle les attributs « class »
et « style » de l'ancien, puis les remet. Quand l'ancien contrôle portait un style posé par
un script et aucune classe, la remise oubliait la classe « htmx-request ». Deux protections :
le socle donne toujours une classe au contrôle (``apps/socle/edition.py``), et
``static/js/socle.js`` retire la classe des contrôles sans requête en cours."""
import re

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.interface

STYLE_DE_SCRIPT = "el => { el.style.outlineOffset = '0px'; }"


def _controle(page, bloc_id):
    return page.locator(f"#{bloc_id}").locator("input, select").first


def _changer(page, bloc_id, action):
    # Un script de la page (dictée, mise en page…) peut poser un style sur le contrôle :
    # c'est ce qui déclenchait le défaut.
    _controle(page, bloc_id).evaluate(STYLE_DE_SCRIPT)
    with page.expect_response(lambda r: "/edition/" in r.url and r.request.method == "POST"):
        action(_controle(page, bloc_id))
    bloc = page.locator(f"#{bloc_id}")
    expect(bloc).to_have_class(re.compile("champ-ok"))
    expect(bloc.locator(".etat")).to_have_text("Enregistré ✓")
    # Plus aucune requête affichée en cours dans le bloc : sinon « Enregistrement… » reste.
    expect(bloc.locator(".htmx-request")).to_have_count(0, timeout=3000)
    return bloc


def _bilan_brouillon():
    from apps.bilans.models import Bilan

    return Bilan.objects.filter(statut="brouillon").order_by("pk").first()


def test_case_cochee_puis_decochee_sur_le_bilan(page, url):
    bilan = _bilan_brouillon()
    page.goto(url(f"/bilans/{bilan.pk}/"))
    bloc_id = f"champ-bilans-bilan-{bilan.pk}-copie_equipe_soignante"
    expect(_controle(page, bloc_id)).to_have_class(re.compile("controle-champ"))
    depart = bilan.copie_equipe_soignante
    _changer(page, bloc_id, lambda c: c.set_checked(not depart))
    _changer(page, bloc_id, lambda c: c.set_checked(depart))
    _changer(page, bloc_id, lambda c: c.set_checked(not depart))
    bilan.refresh_from_db()
    assert bilan.copie_equipe_soignante is (not depart)


def test_liste_changee_deux_fois_sur_la_fiche_patient(page, url):
    """La fiche patient rend ses champs elle-même (apps/referentiels/views.py), sans
    classe sur le contrôle : seul le nettoyage de socle.js la protège."""
    from apps.referentiels.models import Patient

    patient = Patient.objects.get(nom="Chimérier")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    bloc_id = f"champ-referentiels-patient-{patient.pk}-ald"
    _changer(page, bloc_id, lambda c: c.select_option("oui"))
    _changer(page, bloc_id, lambda c: c.select_option("non"))
    _changer(page, bloc_id, lambda c: c.select_option("oui"))
    patient.refresh_from_db()
    assert patient.ald == "oui"


def test_filet_de_securite_pour_un_controle_sans_classe(page, url):
    """Un écran qui rendrait encore un contrôle sans classe : le nettoyage de socle.js
    suffit seul (les réponses sont privées de leur classe par le test)."""
    def sans_classe(route):
        reponse = route.fetch()
        corps = reponse.text().replace(' class="controle-champ"', "")
        route.fulfill(response=reponse, body=corps)

    bilan = _bilan_brouillon()
    page.route(re.compile(r".*/(bilans|edition)/.*"), sans_classe)
    page.goto(url(f"/bilans/{bilan.pk}/"))
    bloc_id = f"champ-bilans-bilan-{bilan.pk}-copie_equipe_soignante"
    expect(_controle(page, bloc_id)).not_to_have_attribute("class", re.compile("."))
    depart = bilan.copie_equipe_soignante
    _changer(page, bloc_id, lambda c: c.set_checked(not depart))
    _changer(page, bloc_id, lambda c: c.set_checked(depart))
    bilan.refresh_from_db()
    assert bilan.copie_equipe_soignante is depart
