"""Écrans du lot 8 : liste du soir et fiche de saisie (brief §6.10, annexe A) — données
fictives. L'Explorateur n'est jamais lancé (lanceur simulé, voir conftest)."""
import html as html_lib
import re
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.actes.models import Acte
from apps.documents.models import CheminHorsDocuments, Document, TypeDocument
from apps.ordonnances.models import Ordonnance
from apps.soins2000 import fiche, services
from apps.soins2000 import urls as urls_soins2000
from apps.soins2000.models import SaisieSoins2000, StatutSaisie
from apps.socle.models import Journal, Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import LanceurSimule

pytestmark = pytest.mark.django_db


def _page(client, url, statut=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == statut, reponse.content.decode()[:2000]
    return reponse.content.decode()


def _sans_balises(html: str) -> str:
    return _espaces(html_lib.unescape(re.sub(r"<[^>]+>", " ", html)))


def _espaces(texte: str) -> str:
    return re.sub(r"\s+", " ", texte)


@pytest.fixture
def acte_d(lieu, creer_patient, creer_acte, ordonnance_controlee, medecin_complet):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin_complet)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
    return Acte.objects.get(pk=acte.pk)


# --- Session et URL ---------------------------------------------------------------------


def test_les_pages_exigent_une_session(client, utilisateur, acte_ald_domicile):  # noqa: F811
    pk = acte_ald_domicile.pk
    for methode, url in [
        ("get", reverse("soins2000:liste")),
        ("get", reverse("soins2000:fiche", args=[pk])),
        ("post", reverse("soins2000:marquer_facture", args=[pk])),
        ("post", reverse("soins2000:marquer_rejete", args=[pk])),
        ("post", reverse("soins2000:ouvrir_dossier", args=[pk])),
    ]:
        reponse = getattr(client, methode)(url)
        assert reponse.status_code == 302 and reverse("socle:connexion") in reponse.url, url
    assert SaisieSoins2000.objects.get(acte=acte_ald_domicile).statut == "pret_a_facturer"


def test_aucune_url_de_suppression():
    noms = {motif.name for motif in urls_soins2000.urlpatterns}
    assert noms == {"liste", "fiche", "marquer_facture", "marquer_rejete", "ouvrir_dossier"}
    for motif in urls_soins2000.urlpatterns:
        assert not re.search(r"suppr|delete|effacer", str(motif.pattern) + motif.name)


def test_fiche_d_un_acte_hors_assurance_maladie_introuvable(connecte, lieu, creer_patient,
                                                             creer_acte):
    total = creer_acte(creer_patient(lieu), carte_vitale=False)
    assert total.circuit == "F"
    _page(connecte, reverse("soins2000:fiche", args=[total.pk]), statut=404)


# --- Fiche de saisie ------------------------------------------------------------------------


def test_fiche_html_presente_les_valeurs_dans_l_ordre_de_l_annexe_a(connecte, acte_ald_domicile):
    html = _page(connecte, reverse("soins2000:fiche", args=[acte_ald_domicile.pk]))
    etapes = re.findall(r'<li class="etape" id="etape-(\d+)"', html)
    assert etapes == [str(n) for n in range(1, 15)]

    # Chaque valeur de l'annexe A, dans l'ordre des étapes, dans le HTML.
    texte = _sans_balises(html)
    attendues = [
        texte_valeur.texte
        for etape in fiche.etapes(acte_ald_domicile)
        for texte_valeur in etape.valeurs
    ]
    position = 0
    for valeur in attendues:
        valeur = _espaces(valeur)
        trouve = texte.find(valeur, position)
        assert trouve >= 0, valeur
        position = trouve + len(valeur)
    for valeur in ("AMO 33,99", "30", "26", "oui", "20/02/2026", "02/03/2026"):
        assert valeur in texte

    # Boutons « Copier » sur les valeurs copiables, gros caractères, au doigt.
    copiables = sum(v.copiable for e in fiche.etapes(acte_ald_domicile) for v in e.valeurs)
    assert html.count("data-copier") == copiables > 10
    assert "js/soins2000.js" in html and "css/soins2000.css" in html
    assert "Ouvrir le dossier de l&#x27;ordonnance" in html or "Ouvrir le dossier de l'ordonnance" in html
    assert "Facturé dans Soins 2000" in html and ">Rejeté</button>" in html


def test_etape_2_sans_aucun_champ_de_saisie(connecte, acte_ald_domicile):
    html = _page(connecte, reverse("soins2000:fiche", args=[acte_ald_domicile.pk]))
    etape2 = re.search(r'<li class="etape" id="etape-2".*?</li>', html, re.S).group(0)
    assert "Aucune : le code n&#x27;est jamais stocké" in etape2 or \
        "Aucune : le code n'est jamais stocké" in etape2
    assert not re.search(r"<(input|textarea|select)\b", etape2)
    assert "data-copier" not in etape2
    # Nulle part dans la page un champ nommé pour le code CPS.
    for nom in re.findall(r'name="([^"]+)"', html):
        assert "cps" not in nom.lower() and "pin" not in nom.lower().split("_")
        assert "porteur" not in nom.lower()


def test_fiche_sans_ordonnance_s_arrete_a_l_etape_3(connecte, lieu, creer_patient, creer_acte):
    acte = creer_acte(creer_patient(lieu))
    html = _page(connecte, reverse("soins2000:fiche", args=[acte.pk]))
    assert re.findall(r'<li class="etape" id="etape-(\d+)"', html) == ["1", "2", "3"]
    assert 'id="mention-brouillon"' in html
    assert "les étapes 4 à 14 se feront à réception de l&#x27;ordonnance" in html or \
        "les étapes 4 à 14 se feront à réception de l'ordonnance" in html
    assert "Ordonnance absente" in html
    # Pas encore prête : pas de bouton « Facturé dans Soins 2000 ».
    assert "Facturé dans Soins 2000</button>" not in html
    # Décision D90 : carte lue, la facture attend, rien n'est télétransmis.
    texte = _sans_balises(html)
    assert 'id="ne-pas-teletransmettre"' in html
    assert "Carte Vitale lue : la facture se prépare dans Soins 2000, mais ne la " \
           "télétransmettez pas." in texte
    assert "Attendez le retour de l'ordonnance en règle" in texte
    liste = _sans_balises(_page(connecte, reverse("soins2000:liste")))
    assert "Ne pas télétransmettre : ordonnance attendue" in liste
    assert "ne la télétransmettez pas avant le retour de l'ordonnance en règle" in liste


def test_aucune_donnee_clinique_sur_la_fiche(connecte, acte_ald_domicile):
    from apps.actes.models import NoteSeance

    NoteSeance.objects.create(acte=acte_ald_domicile, texte="Observation clinique fictive")
    html = _page(connecte, reverse("soins2000:fiche", args=[acte_ald_domicile.pk]))
    assert "Observation clinique fictive" not in html


def test_marquer_facture_depuis_la_fiche(connecte, acte_ald_domicile):
    pk = acte_ald_domicile.pk
    reponse = connecte.post(reverse("soins2000:marquer_facture", args=[pk]))
    assert reponse.status_code == 302 and reponse.url == reverse("soins2000:fiche", args=[pk])
    assert SaisieSoins2000.objects.get(acte_id=pk).statut == StatutSaisie.FACTURE
    assert Tache.objects.get(cle=services.cle_tache_saisie(pk)).statut == "faite"
    html = _page(connecte, reverse("soins2000:fiche", args=[pk]))
    assert "Facturé dans Soins 2000 le" in html


def test_rejet_sans_motif_refuse_puis_accepte(connecte, acte_ald_domicile):
    pk = acte_ald_domicile.pk
    connecte.post(reverse("soins2000:marquer_facture", args=[pk]))
    refus = connecte.post(reverse("soins2000:marquer_rejete", args=[pk]), {"motif": "   "})
    assert refus.status_code == 422
    assert "Le motif du rejet est obligatoire." in refus.content.decode()
    assert SaisieSoins2000.objects.get(acte_id=pk).statut == StatutSaisie.FACTURE

    ok = connecte.post(reverse("soins2000:marquer_rejete", args=[pk]), {"motif": "Rejet fictif"})
    assert ok.status_code == 302
    assert SaisieSoins2000.objects.get(acte_id=pk).statut == StatutSaisie.REJETE
    assert Tache.objects.get(cle=services.cle_tache_rejet(pk)).ouverte


def test_note_libre_en_ligne_sans_contenu_au_journal(connecte, acte_ald_domicile):
    saisie = SaisieSoins2000.objects.get(acte=acte_ald_domicile)
    html = _page(connecte, reverse("soins2000:fiche", args=[acte_ald_domicile.pk]))
    url = reverse("socle:edition", kwargs={"app_label": "soins2000", "modele": "saisiesoins2000",
                                           "pk": saisie.pk, "champ": "note"})
    assert url in html
    reponse = connecte.post(url, {"note": "Note fictive de saisie"}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    saisie.refresh_from_db()
    assert saisie.note == "Note fictive de saisie"
    assert not any("Note fictive" in str(e.detail) for e in Journal.objects.all())


def test_bouton_ouvrir_le_dossier(connecte, acte_ald_domicile, aucun_explorateur, monkeypatch):
    monkeypatch.setattr("apps.soins2000.services.sur_windows", lambda: True)
    reponse = connecte.post(reverse("soins2000:ouvrir_dossier", args=[acte_ald_domicile.pk]),
                            follow=True)
    assert reponse.status_code == 200
    ordonnance = Ordonnance.objects.get(actes=acte_ald_domicile)
    attendu = str(ordonnance.document_export.chemin_absolu.resolve())
    assert aucun_explorateur.appels == [["explorer.exe", "/select,", attendu]]
    assert "Dossier de l&#x27;ordonnance ouvert" in reponse.content.decode() or \
        "Dossier de l'ordonnance ouvert" in reponse.content.decode()


def test_bouton_ouvrir_le_dossier_hors_windows(connecte, acte_ald_domicile, aucun_explorateur,
                                               monkeypatch):
    monkeypatch.setattr("apps.soins2000.services.sur_windows", lambda: False)
    reponse = connecte.post(reverse("soins2000:ouvrir_dossier", args=[acte_ald_domicile.pk]),
                            follow=True)
    assert aucun_explorateur.appels == []
    assert "copiez le" in reponse.content.decode()


# --- Liste du soir ---------------------------------------------------------------------------


def test_liste_du_soir_groupee_par_visite(connecte, creer_lieu, creer_patient, creer_acte,
                                          ordonnance_controlee, medecin_complet):
    lieu_a, lieu_b = creer_lieu(), creer_lieu(km=Decimal("12"))
    prets = []
    for lieu in (lieu_a, lieu_a, lieu_b):
        patient = creer_patient(lieu)
        acte = creer_acte(patient, prescripteur=medecin_complet)
        ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
        prets.append(Acte.objects.get(pk=acte.pk))
    en_attente = creer_acte(creer_patient(lieu_b))  # carte lue, sans ordonnance
    hors = creer_acte(creer_patient(lieu_b), carte_vitale=False)  # circuit F

    html = _page(connecte, reverse("soins2000:liste"))
    visites = re.findall(r'<section class="s2000-visite" data-visite="(\d+)"', html)
    assert sorted(visites) == sorted({str(a.visite_id) for a in prets})
    assert len(visites) == 2
    sections = dict(re.findall(
        r'<section class="s2000-visite" data-visite="(\d+)">(.*?)</section>', html, re.S))
    bloc_a = sections[str(prets[0].visite_id)]
    bloc_b = sections[str(prets[2].visite_id)]
    assert f'data-acte="{prets[0].pk}"' in bloc_a and f'data-acte="{prets[1].pk}"' in bloc_a
    assert f'data-acte="{prets[2].pk}"' in bloc_b and f'data-acte="{en_attente.pk}"' in bloc_b
    assert f'data-acte="{hors.pk}"' not in html
    assert re.search(r'id="compteur-prets"><strong>3</strong>', html)
    assert "Ordonnance absente" in bloc_b
    assert reverse("soins2000:fiche", args=[prets[0].pk]) in html
    # Montant attendu : part CPAM et total.
    assert "CPAM" in bloc_a and "Total" in bloc_a

    # Filtre par statut.
    html = _page(connecte, reverse("soins2000:liste") + "?statut=carte_lue_sans_ordonnance")
    assert f'data-acte="{en_attente.pk}"' in html and f'data-acte="{prets[0].pk}"' not in html
    # Un acte facturé sort de la liste par défaut, reste visible sous « Facturé ».
    services.marquer_facture(SaisieSoins2000.objects.get(acte=prets[0]), None)
    html = _page(connecte, reverse("soins2000:liste"))
    assert f'data-acte="{prets[0].pk}"' not in html
    assert re.search(r'id="compteur-prets"><strong>2</strong>', html)
    html = _page(connecte, reverse("soins2000:liste") + "?statut=facture")
    assert f'data-acte="{prets[0].pk}"' in html


# --- ouvrir_dossier ------------------------------------------------------------------------


def test_ouvrir_dossier_avec_un_lanceur_simule(acte_ald_domicile):
    lanceur = LanceurSimule()
    assert services.ouvrir_dossier(acte_ald_domicile, lanceur=lanceur) is True
    (arguments,) = lanceur.appels
    assert arguments[:2] == ["explorer.exe", "/select,"]
    ordonnance = Ordonnance.objects.get(actes=acte_ald_domicile)
    assert arguments[2] == str(ordonnance.document_export.chemin_absolu.resolve())


def test_ouvrir_dossier_echec_du_lanceur(acte_ald_domicile):
    assert services.ouvrir_dossier(acte_ald_domicile, lanceur=LanceurSimule(OSError())) is False


def test_ouvrir_dossier_refuse_un_chemin_hors_des_documents(acte_ald_domicile, settings, tmp_path):
    ordonnance = Ordonnance.objects.get(actes=acte_ald_domicile)
    dehors = tmp_path / "hors.png"
    dehors.write_bytes(b"fictif")
    piege = Document.objects.create(type=TypeDocument.ORDONNANCE, nom_fichier="hors.png",
                                    chemin_relatif="../../hors.png", empreinte="0" * 64, taille=6)
    Ordonnance.objects.filter(pk=ordonnance.pk).update(document_export=piege)
    lanceur = LanceurSimule()
    with pytest.raises((services.DossierInaccessible, CheminHorsDocuments)):
        services.ouvrir_dossier(acte_ald_domicile, lanceur=lanceur)
    assert lanceur.appels == []


def test_ouvrir_dossier_refuse_hors_documents_meme_avec_une_image_intacte(acte_ald_domicile,
                                                                          monkeypatch, tmp_path):
    dehors = tmp_path / "ailleurs.png"
    dehors.write_bytes(b"fictif")
    image = fiche.ImageOrdonnance(document=None, chemin=dehors, redressee=True, intacte=True)
    monkeypatch.setattr("apps.soins2000.fiche.image_ordonnance", lambda acte: image)
    lanceur = LanceurSimule()
    with pytest.raises(CheminHorsDocuments):
        services.ouvrir_dossier(acte_ald_domicile, lanceur=lanceur)
    assert lanceur.appels == []


def test_ouvrir_dossier_sans_image(lieu, creer_patient, creer_acte):
    acte = creer_acte(creer_patient(lieu))
    lanceur = LanceurSimule()
    with pytest.raises(services.DossierInaccessible):
        services.ouvrir_dossier(acte, lanceur=lanceur)
    assert lanceur.appels == []
