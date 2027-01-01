"""Écrans du lot 2 « Actes et tarifs » (brief §3, §6.4, §7, §12) — données fictives."""
import re
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.actes import urls as urls_actes
from apps.actes.models import (
    Acte,
    EtatOrdonnance,
    GrilleTarifaire,
    Nomenclature,
    NoteSeance,
    TypeActe,
    Visite,
    ZoneALDOrdonnance,
)
from apps.actes.reglages import regler_acces_direct
from apps.referentiels.models import ALD, Contact, TypeContact
from apps.socle import avertissements
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import CODE_BILAN, DATE_ACTE

pytestmark = pytest.mark.django_db

D = Decimal
HX = {"HTTP_HX_REQUEST": "true"}


def _medecin(nom: str) -> Contact:
    return Contact.objects.create(type=TypeContact.MEDECIN, nom=nom, prenom="Fictif")


def _ouvrir_visite(client, lieu, jour=DATE_ACTE) -> Visite:
    reponse = client.post(reverse("actes:nouvelle_visite"), {"date": jour.isoformat(),
                                                             "lieu": lieu.pk})
    assert reponse.status_code == 302
    return Visite.objects.get(date=jour, lieu=lieu)


def _ajouter(client, visite, patient, code=CODE_BILAN, **extra) -> Acte:
    donnees = {
        "patient": patient.pk,
        "type": TypeActe.BILAN_INITIAL,
        "nomenclature": Nomenclature.objects.get(code=code).pk,
        **extra,
    }
    reponse = client.post(reverse("actes:ajouter_acte", args=[visite.pk]), donnees)
    assert reponse.status_code == 302, reponse.content.decode()[:2000]
    return Acte.objects.filter(visite=visite, patient=patient).latest("pk")


def _champ(client, acte, champ, valeur=None):
    """POST d'un champ, nommé comme à l'écran : « acte-<pk>-<champ> »."""
    donnees = {} if valeur is None else {f"acte-{acte.pk}-{champ}": valeur}
    return client.post(reverse("actes:champ_acte", args=[acte.pk, champ]), donnees, **HX)


def _balise(html: str, nom: str, acte: Acte) -> str:
    """La balise <input> ou <select> du champ ``nom`` de cet acte."""
    motif = rf'<(?:input|select)[^>]*id="ed-actes-acte-{acte.pk}-{nom}(?:_\d+)?"[^>]*>'
    trouve = re.search(motif, html)
    assert trouve, f"champ {nom} absent"
    return trouve.group(0)


# --- Session et URL ---------------------------------------------------------------


def test_toutes_les_pages_exigent_une_session(client, utilisateur, creer_acte,  # noqa: F811
                                              creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu))
    note = NoteSeance.objects.create(acte=acte, texte="Fictif")
    grille = GrilleTarifaire.objects.get()
    adresses = [
        ("get", reverse("actes:visites")),
        ("post", reverse("actes:nouvelle_visite")),
        ("get", reverse("actes:visite", args=[acte.visite_id])),
        ("post", reverse("actes:ajouter_acte", args=[acte.visite_id])),
        ("get", reverse("actes:patients_visite", args=[acte.visite_id])),
        ("get", reverse("actes:acte", args=[acte.pk])),
        ("post", reverse("actes:champ_acte", args=[acte.pk, "carte_vitale"])),
        ("post", reverse("actes:nouvelle_note", args=[acte.pk])),
        ("post", reverse("actes:note", args=[note.pk])),
        ("get", reverse("actes:tarifs")),
        ("get", reverse("actes:grille", args=[grille.pk])),
        ("post", reverse("actes:valider_grille", args=[grille.pk])),
        ("get", reverse("actes:demarrer", args=[acte.patient_id])),  # refonte D141
        ("get", reverse("actes:programmer", args=[acte.patient_id])),  # D147
    ]
    # Toute URL de l'application est vérifiée ici ou, pour le module « Demandes », dans
    # test_ecrans_demandes.py : une URL ajoutée sans son contrôle de session fait échouer ce test.
    from tests.actes.test_ecrans_demandes import NOMS_URL_DEMANDES
    from tests.actes.test_journee import NOMS_URL_JOURNEE

    noms = {motif.name for motif in urls_actes.urlpatterns}
    assert NOMS_URL_DEMANDES <= noms and NOMS_URL_JOURNEE <= noms
    from tests.actes.test_ia import NOMS_URL_IA

    assert NOMS_URL_IA <= noms
    assert len(adresses) == len(noms - NOMS_URL_DEMANDES - NOMS_URL_JOURNEE - NOMS_URL_IA)
    for methode, url in adresses:
        reponse = getattr(client, methode)(url)
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    grille.refresh_from_db()
    assert grille.validee_le is None


def test_aucune_url_de_suppression():
    for motif in urls_actes.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


def test_pages_principales_s_affichent(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = creer_acte(creer_patient(lieu))
    for url in (reverse("actes:visites"), reverse("actes:visite", args=[acte.visite_id]),
                reverse("actes:acte", args=[acte.pk]), reverse("actes:tarifs"),
                reverse("actes:grille", args=[acte.grille_id])):
        reponse = connecte.get(url)
        assert reponse.status_code == 200, url
        page = reponse.content.decode()
        assert "css/actes.css" in page
        assert "<script src=\"http" not in page and "<link rel=\"stylesheet\" href=\"http" not in page


# --- Visites -----------------------------------------------------------------------


def test_nouvelle_visite_une_seule_par_date_et_lieu(connecte, lieu, grille):  # noqa: F811
    premiere = connecte.post(reverse("actes:nouvelle_visite"),
                             {"date": "2026-03-01", "lieu": lieu.pk})
    seconde = connecte.post(reverse("actes:nouvelle_visite"),
                            {"date": "2026-03-01", "lieu": lieu.pk})
    assert Visite.objects.count() == 1
    visite = Visite.objects.get()
    assert premiere["Location"] == seconde["Location"] == reverse("actes:visite", args=[visite.pk])
    assert Journal.objects.filter(action="visite_creee").count() == 1


def test_nouvelle_visite_invalide(connecte, lieu, grille):  # noqa: F811
    reponse = connecte.post(reverse("actes:nouvelle_visite"), {"date": "", "lieu": lieu.pk})
    assert reponse.status_code == 422
    assert Visite.objects.count() == 0


def test_trois_bilans_via_les_vues(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    lieu = creer_lieu(km=D("30"))
    visite = _ouvrir_visite(connecte, lieu)
    actes = [_ajouter(connecte, visite, creer_patient(lieu)) for _ in range(3)]

    page = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    entete = re.search(r'<header class="visite-entete".*?</header>', page, re.S).group(0)
    assert "277,49" in entete
    porteurs = [a for a in Acte.objects.filter(visite=visite) if a.porte_deplacement]
    assert len(porteurs) == 1
    assert f'data-porteur="{porteurs[0].pk}"' in entete
    assert page.count("badge-deplacement") == 1
    assert "IFD 2,50" in entete and "9,88" in entete

    liste = connecte.get(reverse("actes:visites")).content.decode()
    assert "277,49" in liste
    assert {a.visite_id for a in actes} == {visite.pk}


def test_liste_filtree_par_lieu_et_par_mois(connecte, creer_lieu, creer_patient,  # noqa: F811
                                            creer_acte):
    lieu_a, lieu_b = creer_lieu(), creer_lieu()
    creer_acte(creer_patient(lieu_a))
    creer_acte(creer_patient(lieu_b), date=date(2026, 4, 2))
    par_lieu = connecte.get(reverse("actes:visites"), {"lieu": lieu_a.pk}).content.decode()
    assert "01/03/2026" in par_lieu and "02/04/2026" not in par_lieu
    par_mois = connecte.get(reverse("actes:visites"), {"mois": "2026-04"}).content.decode()
    assert "02/04/2026" in par_mois and "01/03/2026" not in par_mois


# --- Édition en ligne -------------------------------------------------------------


def test_modification_en_ligne_vers_le_circuit_d(connecte, creer_lieu, creer_patient,  # noqa: F811
                                                 grille):
    lieu = creer_lieu(km=D("30"))
    visite = _ouvrir_visite(connecte, lieu)
    acte = _ajouter(connecte, visite, creer_patient(lieu, ald=ALD.NON))
    assert acte.circuit == "F"

    assert _champ(connecte, acte, "carte_vitale", "on").status_code == 200
    assert _champ(connecte, acte, "zone_ald_ordonnance", ZoneALDOrdonnance.HORS_ALD).status_code == 200
    reponse = _champ(connecte, acte, "etat_ordonnance", EtatOrdonnance.CONFORME)
    assert reponse.status_code == 200
    fragment = reponse.content.decode()
    assert "Enregistré ✓" in fragment
    resultats = re.search(rf'<aside[^>]*id="acte-{acte.pk}-resultats"[^>]*hx-swap-oob="true".*?</aside>',
                          fragment, re.S).group(0)
    assert "pastille-D" in resultats
    assert "53,02" in resultats and "35,35" in resultats

    acte.refresh_from_db()
    assert acte.circuit == "D" and acte.carte_vitale
    page = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    assert "checked" in _balise(page, "carte_vitale", acte)
    assert "pastille-D" in page and "53,02" in page and "35,35" in page
    traces = Journal.objects.filter(action="modification", objet_type="actes.acte", objet_id=acte.pk)
    assert sorted(t.detail["champ"] for t in traces) == [
        "carte_vitale", "etat_ordonnance", "zone_ald_ordonnance"]
    assert Journal.objects.filter(action="circuit_acte", objet_id=acte.pk).exists()


def test_chaque_acte_garde_ses_choix_sur_la_meme_page(connecte, creer_acte,  # noqa: F811
                                                      creer_patient, lieu):
    # Hors de tout <form>, des boutons radio de même nom formeraient un seul groupe :
    # chaque acte doit avoir ses propres noms de champ. Réglage « accès direct » activé :
    # la base de prise en charge s'affiche alors en boutons radio, eux aussi indépendants.
    regler_acces_direct(True)
    actes = [creer_acte(creer_patient(lieu)) for _ in range(3)]
    page = connecte.get(reverse("actes:visite", args=[actes[0].visite_id])).content.decode()
    for acte in actes:
        coches = re.findall(rf'<input type="radio" name="acte-{acte.pk}-type"[^>]*checked', page)
        assert len(coches) == 1, acte.pk
        assert re.search(rf'<input type="radio" name="acte-{acte.pk}-base_prise_en_charge"'
                         r'[^>]*value="ordonnance"[^>]*checked', page)
    assert 'name="type"' not in page.split('id="ajout-acte"')[0]


def test_mention_a_domicile_deplace_le_porteur(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    actes = [creer_acte(creer_patient(lieu)) for _ in range(3)]
    visite = Visite.objects.get()
    assert visite.acte_porteur_id == actes[0].pk and visite.mention_a_domicile_a_demander

    reponse = _champ(connecte, actes[1], "mention_a_domicile", "on")
    assert reponse.status_code == 200
    html = reponse.content.decode()
    entete = re.search(r'<header class="visite-entete"[^>]*>', html).group(0)
    assert 'hx-swap-oob="true"' in entete
    assert f'data-porteur="{actes[1].pk}"' in entete
    assert 'id="visite-alertes" hx-swap-oob="true"' in html
    visite.refresh_from_db()
    assert visite.acte_porteur_id == actes[1].pk
    assert not visite.mention_a_domicile_a_demander
    # Le résultat de l'ancien porteur est rafraîchi lui aussi.
    assert f'id="acte-{actes[0].pk}-resultats"' in html


def test_saisie_invalide_refusee_et_rien_n_est_enregistre(connecte, creer_acte,  # noqa: F811
                                                         creer_patient, lieu):
    acte = creer_acte(creer_patient(lieu), etat_ordonnance=EtatOrdonnance.ABSENTE,
                      zone_ald_ordonnance=ZoneALDOrdonnance.VIDE)
    avant = Acte.objects.filter(pk=acte.pk).values().get()

    cas = [
        ("etat_ordonnance", EtatOrdonnance.CONFORME),  # conforme sans zone ALD
        ("nomenclature", "999999"),
        ("type", "inconnu"),
        ("type", TypeActe.SEANCE),  # séance sur un acte de bilan
        ("date_sortie_hospitalisation", "pas une date"),
        ("realisation", "peut-etre"),
    ]
    for champ, valeur in cas:
        reponse = _champ(connecte, acte, champ, valeur)
        assert reponse.status_code == 422, (champ, valeur)
        html = reponse.content.decode()
        assert "Non enregistré" in html and 'class="erreurs"' in html
    message = _champ(connecte, acte, "etat_ordonnance", EtatOrdonnance.CONFORME).content.decode()
    assert "partie ALD ou hors ALD" in message
    assert Acte.objects.filter(pk=acte.pk).values().get() == avant
    assert not Journal.objects.filter(action="modification").exists()


def test_champ_inconnu_404(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = creer_acte(creer_patient(lieu))
    assert _champ(connecte, acte, "montant_acte", "1").status_code == 404
    assert _champ(connecte, acte, "fige_le", "2026-01-01").status_code == 404


def test_base_acces_direct_affiche_la_question_ald(connecte, creer_acte, creer_patient,  # noqa: F811
                                                    lieu):
    regler_acces_direct(True)  # réglage activé : comportement d'avant la décision du 14/11
    acte = creer_acte(creer_patient(lieu, ald=ALD.OUI))
    html = _champ(connecte, acte, "base_prise_en_charge", "acces_direct").content.decode()
    groupe = re.search(rf'<div[^>]*id="acte-{acte.pk}-groupe-acces-direct"[^>]*>', html).group(0)
    assert 'hx-swap-oob="true"' in groupe and "hidden" not in groupe
    groupe_ordo = re.search(rf'<div[^>]*id="acte-{acte.pk}-groupe-ordonnance"[^>]*>', html).group(0)
    assert "hidden" in groupe_ordo
    reponse = _champ(connecte, acte, "ald_en_rapport_declare", "true")
    assert reponse.status_code == 200
    acte.refresh_from_db()
    assert acte.circuit == "C"


def test_changer_la_date_change_de_visite(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = creer_acte(creer_patient(lieu))
    reponse = _champ(connecte, acte, "date", "2026-03-03")
    assert reponse.status_code == 200 and reponse["HX-Refresh"] == "true"
    acte.refresh_from_db()
    assert acte.visite.date == date(2026, 3, 3)


# --- Pré-remplissage ---------------------------------------------------------------


def test_prescripteur_pre_rempli(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    lieu = creer_lieu()
    habituel, traitant, autre = _medecin("Habituel"), _medecin("Traitant"), _medecin("Autre")
    avec_habituel = creer_patient(lieu)
    avec_habituel.prescripteur_habituel, avec_habituel.medecin_traitant = habituel, traitant
    avec_habituel.save()
    seulement_traitant = creer_patient(lieu)
    seulement_traitant.medecin_traitant = traitant
    seulement_traitant.save()
    sans_medecin = creer_patient(lieu)

    visite = _ouvrir_visite(connecte, lieu)
    assert _ajouter(connecte, visite, avec_habituel).prescripteur == habituel
    assert _ajouter(connecte, visite, seulement_traitant).prescripteur == traitant
    assert _ajouter(connecte, visite, avec_habituel, prescripteur=autre.pk).prescripteur == autre
    vide = _ajouter(connecte, visite, sans_medecin)
    assert vide.prescripteur is None

    page = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    bloc = re.search(rf'<div class="champ[^"]*" id="champ-actes-acte-{vide.pk}-prescripteur"', page)
    assert "champ-vide-important" in bloc.group(0)  # prescripteur vide signalé en gris


def test_ajout_refuse_un_patient_d_un_autre_lieu(connecte, creer_lieu, creer_patient,  # noqa: F811
                                                 grille):
    lieu, ailleurs = creer_lieu(), creer_lieu()
    visite = _ouvrir_visite(connecte, lieu)
    reponse = connecte.post(reverse("actes:ajouter_acte", args=[visite.pk]), {
        "patient": creer_patient(ailleurs).pk, "type": TypeActe.BILAN_INITIAL,
        "nomenclature": Nomenclature.objects.get(code=CODE_BILAN).pk,
    })
    assert reponse.status_code == 422
    assert not Acte.objects.exists()


def test_nomenclature_pre_remplie_avec_la_derniere_du_lieu(connecte, creer_lieu,  # noqa: F811
                                                           creer_patient, creer_acte):
    lieu, ailleurs = creer_lieu(), creer_lieu()
    visite = _ouvrir_visite(connecte, lieu)
    assert "nomenclature" not in connecte.get(
        reverse("actes:visite", args=[visite.pk])).context["form_acte"].initial

    creer_acte(creer_patient(lieu), code="BILAN_DEGLUTITION_VTT", date=date(2026, 2, 26))
    creer_acte(creer_patient(ailleurs), code="BILAN_PHONATION")
    attendu = Nomenclature.objects.get(code="BILAN_DEGLUTITION_VTT")
    reponse = connecte.get(reverse("actes:visite", args=[visite.pk]))
    assert reponse.context["form_acte"].initial["nomenclature"] == attendu.pk
    assert f'<option value="{attendu.pk}" selected>' in reponse.content.decode()


def test_recherche_de_patients_du_lieu(connecte, creer_lieu, creer_patient, grille):  # noqa: F811
    lieu, ailleurs = creer_lieu(), creer_lieu()
    cherche, autre = creer_patient(lieu), creer_patient(lieu)
    hors_lieu = creer_patient(ailleurs)
    archive = creer_patient(lieu)
    archive.archiver()
    visite = _ouvrir_visite(connecte, lieu)
    html = connecte.get(reverse("actes:patients_visite", args=[visite.pk]),
                        {"q": cherche.nom}).content.decode()
    assert cherche.reference in html and autre.reference not in html
    tous = connecte.get(reverse("actes:patients_visite", args=[visite.pk])).content.decode()
    assert autre.reference in tous
    assert hors_lieu.reference not in tous and archive.reference not in tous


# --- Note de séance -----------------------------------------------------------------


TEXTE_NOTE = "Observation fictive confidentielle n°4242"


def test_note_de_seance_confidentielle(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = creer_acte(creer_patient(lieu))
    reponse = connecte.post(reverse("actes:nouvelle_note", args=[acte.pk]), {"texte": TEXTE_NOTE},
                            **HX)
    assert reponse.status_code == 200
    assert "Enregistré ✓" in reponse.content.decode()
    note = NoteSeance.objects.get(acte=acte)
    assert note.texte == TEXTE_NOTE

    fiche = connecte.get(reverse("actes:acte", args=[acte.pk])).content.decode()
    section = re.search(r'<details class="note-seance">.*?</details>', fiche, re.S).group(0)
    assert TEXTE_NOTE in section and "confidentiel" in section
    assert "<details class=\"note-seance\" open" not in fiche  # repliée par défaut
    assert fiche.count(TEXTE_NOTE) == 1

    for url in (reverse("actes:visite", args=[acte.visite_id]), reverse("actes:visites")):
        assert TEXTE_NOTE not in connecte.get(url).content.decode(), url

    modifie = connecte.post(reverse("actes:note", args=[note.pk]),
                            {"texte": TEXTE_NOTE + " (corrigée)"}, **HX)
    assert modifie.status_code == 200
    note.refresh_from_db()
    assert note.texte.endswith("(corrigée)")
    vide = connecte.post(reverse("actes:note", args=[note.pk]), {"texte": "  "}, **HX)
    assert vide.status_code == 422
    note.refresh_from_db()
    assert note.texte.endswith("(corrigée)")

    actions = set(Journal.objects.values_list("action", flat=True))
    assert {"note_seance_creee", "note_seance_modifiee"} <= actions
    for entree in Journal.objects.all():
        assert "Observation fictive" not in str(entree.detail)
    journal = connecte.get(reverse("socle:journal")).content.decode()
    assert "Observation fictive" not in journal


def test_note_vide_n_est_pas_creee(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = creer_acte(creer_patient(lieu))
    reponse = connecte.post(reverse("actes:nouvelle_note", args=[acte.pk]), {"texte": "   "}, **HX)
    assert reponse.status_code == 200
    assert not NoteSeance.objects.exists()


# --- Tarifs ---------------------------------------------------------------------------


def test_validation_d_une_grille(connecte, grille):  # noqa: F811
    def messages_avertissements():
        return [a.message for a in avertissements.collecter()]

    assert any("Grille tarifaire non validée" in m for m in messages_avertissements())
    page = connecte.get(reverse("actes:grille", args=[grille.pk])).content.decode()
    assert "Valider cette grille" in page
    assert "ne modifie jamais un acte passé" in page
    assert "88,37" in page and "53,02" in page and "35,35" in page and "61,85" in page

    reponse = connecte.post(reverse("actes:valider_grille", args=[grille.pk]))
    assert reponse.status_code == 302
    grille.refresh_from_db()
    assert grille.validee_le is not None
    trace = Journal.objects.get(action="grille_validee")
    assert trace.objet_id == grille.pk and trace.utilisateur is not None
    assert not any("non validée" in m for m in messages_avertissements())

    validee_le = grille.validee_le
    connecte.post(reverse("actes:valider_grille", args=[grille.pk]))
    grille.refresh_from_db()
    assert grille.validee_le == validee_le
    assert Journal.objects.filter(action="grille_validee").count() == 1
    page = connecte.get(reverse("actes:grille", args=[grille.pk])).content.decode()
    assert "Valider cette grille" not in page


def test_tarifs_sans_formulaire_de_modification(connecte, grille):  # noqa: F811
    page = connecte.get(reverse("actes:tarifs")).content.decode()
    assert "ne modifie jamais un acte passé" in page
    assert "BILAN_OMF_ORALITE" in page
    detail = connecte.get(reverse("actes:grille", args=[grille.pk])).content.decode()
    # Le seul formulaire de la page de détail est la validation (avec, sur toutes les pages,
    # le verrouillage et la recherche du socle).
    actions = set(re.findall(r'<form[^>]*action="([^"]*)"', detail))
    assert actions <= {reverse("actes:valider_grille", args=[grille.pk]),
                       reverse("socle:verrouiller"), reverse("socle:recherche")}


def test_alerte_grille_non_validee_sur_la_visite(connecte, creer_acte, creer_patient,  # noqa: F811
                                                 creer_lieu, grille):
    acte = creer_acte(creer_patient(creer_lieu(km=None)))
    page = connecte.get(reverse("actes:visite", args=[acte.visite_id])).content.decode()
    assert "Grille tarifaire non validée" in page
    assert "Distance aller-retour du lieu inconnue" in page
    assert "km inconnus" in page
