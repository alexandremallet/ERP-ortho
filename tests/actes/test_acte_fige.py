"""Acte figé par sa facture (DÉCISION PROVISOIRE, question posée) — données fictives."""
import re

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.actes.models import Acte, NoteSeance, Visite
from apps.actes.services import CODE_ACTE_FIGE, enregistrer_acte
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db
HX = {"HTTP_HX_REQUEST": "true"}


def _figer(acte: Acte) -> Acte:
    Acte.objects.filter(pk=acte.pk).update(fige_le=timezone.now())
    return Acte.objects.get(pk=acte.pk)


def test_enregistrer_acte_refuse_un_acte_fige(creer_acte, creer_patient, lieu):
    acte = _figer(creer_acte(creer_patient(lieu)))
    avant = Acte.objects.filter(pk=acte.pk).values().get()
    acte.carte_vitale = False
    with pytest.raises(ValidationError) as erreur:
        enregistrer_acte(acte)
    assert erreur.value.code == CODE_ACTE_FIGE
    assert "acte déjà facturé : pour le corriger, annulez d'abord la facture" in erreur.value.messages[0].lower()
    assert Acte.objects.filter(pk=acte.pk).values().get() == avant


def test_un_autre_acte_de_la_visite_reste_modifiable(creer_acte, creer_patient, lieu):
    fige = _figer(creer_acte(creer_patient(lieu)))
    autre = creer_acte(creer_patient(lieu))
    autre.mention_a_domicile = True
    autre = enregistrer_acte(autre)
    assert autre.mention_a_domicile
    assert Visite.objects.get().acte_porteur_id == fige.pk  # le figé garde le déplacement


def test_ecran_en_lecture_seule(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = _figer(creer_acte(creer_patient(lieu)))
    avant = Acte.objects.filter(pk=acte.pk).values().get()
    for url in (reverse("actes:visite", args=[acte.visite_id]), reverse("actes:acte", args=[acte.pk])):
        page = connecte.get(url).content.decode()
        assert "facturé" in page
        balises = re.findall(rf'<(?:input|select)[^>]*id="ed-actes-acte-{acte.pk}-[^"]*"[^>]*>', page)
        assert balises
        assert all("disabled" in b for b in balises)

    reponse = connecte.post(reverse("actes:champ_acte", args=[acte.pk, "carte_vitale"]), {}, **HX)
    assert reponse.status_code == 409
    assert "annulez d&#x27;abord la facture" in reponse.content.decode()
    assert Acte.objects.filter(pk=acte.pk).values().get() == avant
    assert not Journal.objects.filter(action="modification").exists()


def test_la_note_d_un_acte_fige_reste_modifiable(connecte, creer_acte, creer_patient,  # noqa: F811
                                                 lieu):
    acte = _figer(creer_acte(creer_patient(lieu)))
    reponse = connecte.post(reverse("actes:nouvelle_note", args=[acte.pk]),
                            {"texte": "Note fictive après facturation"}, **HX)
    assert reponse.status_code == 200
    note = NoteSeance.objects.get(acte=acte)
    reponse = connecte.post(reverse("actes:note", args=[note.pk]),
                            {"texte": "Note fictive corrigée"}, **HX)
    assert reponse.status_code == 200
    note.refresh_from_db()
    assert note.texte == "Note fictive corrigée"
    page = connecte.get(reverse("actes:acte", args=[acte.pk])).content.decode()
    note_html = re.search(r'<textarea[^>]*id="ed-actes-note-\d+"[^>]*>', page).group(0)
    assert "disabled" not in note_html
