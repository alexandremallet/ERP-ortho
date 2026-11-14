"""Écrans du lot 4 « Paiements » : revue hebdomadaire étapes 1 à 3, rapprochement à la main,
chèques et remises, synthèses, paramètres (brief §1, §3, §6.6, §7 « Rapprochement »,
§12 lot 4) — données fictives, envois en simulation."""
import json
import re
from datetime import date, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.actes.models import NoteSeance
from apps.facturation.models import Facture, StatutFacture
from apps.paiements import rapprochement, soldes
from apps.paiements import urls as urls_paiements
from apps.paiements.models import (
    LigneReleve,
    ModePaiement,
    Paiement,
    ParametresPaiements,
    RemiseCheques,
    StatutLigne,
    StatutTropPercu,
    TropPercu,
)
from apps.socle.models import Journal

from .conftest import D, creance_cpam, creance_payeur, montant_ofx, ofx

pytestmark = pytest.mark.django_db

CONFIRME = {"confirmation": "on"}
SECRET = "Observation confidentielle fictive 4242"


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture(autouse=True)
def generateur(settings, faux_pdf):
    settings.FACTURATION_GENERATEUR_PDF = faux_pdf
    return faux_pdf


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


def _page(client, url, status=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == status, (url, reponse.status_code)
    return reponse.content.decode()


def _revue(client, etape) -> str:
    return _page(client, f"{reverse('relances:revue')}?etape={etape}")


def _section(page, ident) -> str:
    trouve = re.search(rf'<section id="{ident}".*?</section>', page, re.S)
    assert trouve, ident
    return trouve.group(0)


def _carte(page, ligne) -> str:
    trouve = re.search(rf'<article class="carte-ligne[^"]*" id="ligne-{ligne.pk}">.*?</article>',
                       page, re.S)
    assert trouve, ligne.pk
    return trouve.group(0)


def _importer(client, contenu: str, nom="releve.ofx"):
    return client.post(reverse("paiements:importer_releve"),
                       {"fichier": SimpleUploadedFile(nom, contenu.encode("cp1252"))})


def _jeton_en_tete(carte: str) -> str:
    return re.search(r'name="proposition" value="([^"]+)"', carte).group(1)


# --- Session et URL ---------------------------------------------------------------------


def test_toutes_les_pages_exigent_une_session(client, utilisateur):
    adresses = [
        ("get", reverse("paiements:creances")),
        ("get", reverse("paiements:encaissements")),
        ("get", reverse("paiements:export_encaissements")),
        ("get", reverse("paiements:paiements")),
        ("post", reverse("paiements:annuler_paiement", args=[1])),
        ("get", reverse("paiements:trop_percus")),
        ("post", reverse("paiements:traiter_trop_percu", args=[1])),
        ("get", reverse("paiements:cpam")),
        ("post", reverse("paiements:cpam_verifiee", args=[1])),
        ("get", reverse("paiements:parametres")),
        ("get", reverse("paiements:releves")),
        ("post", reverse("paiements:importer_releve")),
        ("post", reverse("paiements:valider", args=[1])),
        ("post", reverse("paiements:rapprocher", args=[1])),
        ("post", reverse("paiements:a_expliquer", args=[1])),
        ("post", reverse("paiements:ignorer", args=[1])),
        ("post", reverse("paiements:remettre", args=[1])),
        ("post", reverse("paiements:saisir_cheque")),
        ("post", reverse("paiements:creer_remise")),
        ("post", reverse("paiements:rapprocher_remise", args=[1])),
        # Assistant (tests/paiements/test_assistant.py).
        ("get", reverse("paiements:assistant_ligne", args=[1])),
        ("post", reverse("paiements:assistant_demander", args=[1])),
        ("get", reverse("paiements:assistant_zone")),
        ("post", reverse("paiements:assistant_valider", args=[1])),
        ("post", reverse("paiements:assistant_ignorer", args=[1])),
    ]
    assert len(adresses) == len(urls_paiements.urlpatterns)
    for methode, url in adresses:
        donnees = {**CONFIRME, "motif": "fictif", "note": "fictif"} if methode == "post" else {}
        reponse = getattr(client, methode)(url, donnees)
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    assert not Journal.objects.filter(action="export_encaissements").exists()


def test_aucune_url_de_suppression():
    for motif in urls_paiements.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


# --- Critère du lot 4 par les écrans ----------------------------------------------------------


@pytest.fixture
def scenario(actes_d, facturer, lieu, creer_acte, creer_patient):
    ancre, actes = actes_d
    factures = [facturer(a) for a in actes]
    NoteSeance.objects.create(acte=actes[0], texte=SECRET)
    patient_1 = actes[0].patient
    payeur_2 = creance_payeur(actes[1]).payeur
    cpam = [creance_cpam(ancre), creance_cpam(actes[0]), creance_cpam(actes[1])]
    total_cpam = sum((c.montant for c in cpam), D("0"))
    contenu = ofx([
        (date(2026, 3, 9), "35.35", f"VIR SEPA {patient_1.nom.upper()} {patient_1.prenom.upper()}", "T1"),
        (date(2026, 3, 9), "35.35", f"VIR SEPA M OU MME {payeur_2.nom.upper()}", "T2"),
        (date(2026, 3, 10), "35.35", f"VIREMENT REF {factures[2].numero}", "T3"),
        (date(2026, 3, 11), montant_ofx(total_cpam), "VIR CPAM DU FICTIF REMB SOINS", "T4"),
        (date(2026, 3, 12), "12.34", "VIR SANS RAPPORT", "T5"),
        (date(2026, 3, 12), "-50.00", "PRLV ABONNEMENT", "T6"),
    ])
    return {"actes": actes, "factures": factures, "cpam": cpam, "contenu": contenu, "ancre": ancre}


def _lignes():
    return {l.identifiant_banque: l for l in LigneReleve.objects.all()}


def test_parcours_du_critere_par_les_ecrans(connecte, scenario):
    factures, actes = scenario["factures"], scenario["actes"]
    reponse = _importer(connecte, scenario["contenu"])
    assert reponse.status_code == 302
    assert reponse["Location"] == f"{reverse('relances:revue')}?etape=2"
    page = _page(connecte, reponse["Location"])
    # Rapport d'import, puis propositions : rien n'est encore rapproché.
    assert "Opérations lues" in page and "Débits ignorés" in page
    assert not Paiement.objects.exists()
    assert all(f.statut == StatutFacture.EMISE for f in Facture.objects.filter(pk__in=[f.pk for f in factures]))
    lignes = _lignes()
    zone = _section(page, "propositions")
    for fitid, facture in (("T1", factures[0]), ("T2", factures[1]), ("T3", factures[2])):
        carte = _carte(zone, lignes[fitid])
        assert "Correspondance directe" in carte and facture.numero in carte
        assert "35,35" in carte and "Valider" in carte
    carte_cpam = _carte(zone, lignes["T4"])
    assert "Virement CPAM groupé" in carte_cpam
    for creance in scenario["cpam"]:
        assert creance.patient.reference in carte_cpam
    assert "3 créances" in carte_cpam
    # La ligne sans correspondance est dans la file « à expliquer » ; le débit n'y est pas.
    file_attente = _section(page, "a-expliquer")
    assert "VIR SANS RAPPORT" in file_attente and "PRLV ABONNEMENT" not in page.split('id="a-expliquer"')[1].split("<details")[0]
    assert SECRET not in page

    # Validation d'un clic, ligne par ligne.
    for fitid in ("T1", "T2", "T3", "T4"):
        carte = _carte(_section(_revue(connecte, 2), "propositions"), lignes[fitid])
        reponse = connecte.post(reverse("paiements:valider", args=[lignes[fitid].pk]),
                                {"proposition": _jeton_en_tete(carte)})
        assert reponse.status_code == 302
    for facture in factures:
        facture.refresh_from_db()
        assert facture.statut == StatutFacture.PAYEE
    for creance in scenario["cpam"]:
        creance.refresh_from_db()
        assert creance.statut == "soldee"
    lignes = _lignes()
    assert all(lignes[t].statut == StatutLigne.RAPPROCHEE for t in ("T1", "T2", "T3", "T4"))
    assert lignes["T5"].statut == StatutLigne.A_RAPPROCHER
    page = _revue(connecte, 2)
    assert "Aucune proposition en attente." in page
    assert "VIR SANS RAPPORT" in _section(page, "a-expliquer")
    # Les libellés du relevé (des noms) ne vont jamais dans le journal.
    noms = {a.patient.nom.upper() for a in actes}
    for entree in Journal.objects.all():
        texte = json.dumps(entree.detail, default=str).upper()
        assert not any(nom in texte for nom in noms), entree.action


def test_proposition_perimee_refusee_sans_rien_rapprocher(connecte, scenario):
    _importer(connecte, scenario["contenu"])
    ligne = _lignes()["T1"]
    reponse = connecte.post(reverse("paiements:valider", args=[ligne.pk]),
                            {"proposition": "directe:999999"}, follow=True)
    assert "plus valable" in reponse.content.decode()
    assert not Paiement.objects.exists()


def test_reimport_et_releve_illisible(connecte, scenario):
    assert _importer(connecte, scenario["contenu"]).status_code == 302
    nombre = LigneReleve.objects.count()
    reponse = _importer(connecte, scenario["contenu"], nom="encore.ofx")
    assert reponse.status_code == 409
    assert "déjà été importé" in reponse.content.decode()
    assert LigneReleve.objects.count() == nombre

    illisible = "Date;Libellé;Montant\n09/03/2026;VIR FICTIF;35,35\n10/03/2026;VIR AUTRE;abc\n"
    reponse = _importer(connecte, illisible, nom="releve.csv")
    assert reponse.status_code == 422
    texte = reponse.content.decode()
    assert "Relevé illisible" in texte and "ligne 3" in texte
    assert LigneReleve.objects.count() == nombre


def test_ligne_classee_a_expliquer_ignoree_et_remise(connecte, scenario):
    _importer(connecte, scenario["contenu"])
    ligne = _lignes()["T5"]
    connecte.post(reverse("paiements:a_expliquer", args=[ligne.pk]), {"note": "voir la banque"})
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_EXPLIQUER
    assert "voir la banque" in _section(_revue(connecte, 2), "a-expliquer")
    # Ignorer exige une note.
    connecte.post(reverse("paiements:ignorer", args=[ligne.pk]), {"note": ""})
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_EXPLIQUER
    connecte.post(reverse("paiements:ignorer", args=[ligne.pk]), {"note": "virement interne"})
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.IGNOREE
    connecte.post(reverse("paiements:remettre", args=[ligne.pk]))
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_RAPPROCHER


# --- Rapprochement à la main, trop-perçu, annulation -------------------------------------------------


def test_rapprochement_manuel_partiel_affiche_le_solde_restant(connecte, acte_d, facturer):
    facture = facturer(acte_d)
    creance = creance_payeur(acte_d)
    _importer(connecte, ofx([(date(2026, 3, 9), "20.00", "VIR SEPA SANS REFERENCE", "P1")]))
    ligne = _lignes()["P1"]
    page = _page(connecte, f"{reverse('paiements:rapprocher', args=[ligne.pk])}?q={facture.numero}")
    assert f'name="montant_{creance.pk}"' in page and "35,35" in page
    reponse = connecte.post(reverse("paiements:rapprocher", args=[ligne.pk]),
                            {f"montant_{creance.pk}": "20,00"}, follow=True)
    texte = reponse.content.decode()
    assert "solde restant 15,35" in texte
    assert soldes.solde_creance(creance) == D("15.35")
    facture.refresh_from_db()
    assert facture.statut != StatutFacture.PAYEE
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.RAPPROCHEE


def test_excedent_exige_sa_case_puis_devient_un_trop_percu(connecte, acte_d, facturer):
    facturer(acte_d)
    creance = creance_payeur(acte_d)
    _importer(connecte, ofx([(date(2026, 3, 9), "50.00", "VIR SEPA SANS REFERENCE", "P2")]))
    ligne = _lignes()["P2"]
    url = reverse("paiements:rapprocher", args=[ligne.pk])
    reponse = connecte.post(url, {f"montant_{creance.pk}": "35,35"})
    assert reponse.status_code == 422 and "14,65" in reponse.content.decode()
    assert not Paiement.objects.exists()
    trop = connecte.post(url, {f"montant_{creance.pk}": "40,00", "accepter_trop_percu": "on"})
    assert trop.status_code == 409 and "dépasse son solde" in trop.content.decode()
    reponse = connecte.post(url, {f"montant_{creance.pk}": "35,35", "accepter_trop_percu": "on"})
    assert reponse.status_code == 302
    (trop_percu,) = TropPercu.objects.all()
    assert trop_percu.montant == D("14.65")
    page = _page(connecte, reverse("paiements:trop_percus"))
    assert f'id="trop-percu-{trop_percu.pk}"' in page and "14,65" in page
    connecte.post(reverse("paiements:traiter_trop_percu", args=[trop_percu.pk]),
                  {"statut": "rembourse", "note": "remboursé par virement"})
    trop_percu.refresh_from_db()
    assert trop_percu.statut == StatutTropPercu.REMBOURSE


def test_annulation_d_un_paiement_motif_et_confirmation(connecte, acte_d, facturer):
    facture = facturer(acte_d)
    _importer(connecte, ofx([(date(2026, 3, 9), "35.35", f"VIREMENT {facture.numero}", "A1")]))
    ligne = _lignes()["A1"]
    (proposition, *_) = rapprochement.propositions(ligne)
    connecte.post(reverse("paiements:valider", args=[ligne.pk]),
                  {"proposition": proposition.identifiant})
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    paiement = Paiement.objects.get()
    assert "Annuler ce paiement" in _page(connecte, reverse("paiements:paiements"))

    url = reverse("paiements:annuler_paiement", args=[paiement.pk])
    assert connecte.post(url, {"motif": "erreur de saisie"}).status_code == 422
    assert connecte.post(url, CONFIRME).status_code == 422
    paiement.refresh_from_db()
    assert not paiement.est_annule
    assert connecte.post(url, {"motif": "erreur de saisie", **CONFIRME}).status_code == 302
    paiement.refresh_from_db()
    facture.refresh_from_db()
    assert paiement.est_annule and facture.statut != StatutFacture.PAYEE
    assert soldes.solde_facture(facture) == D("35.35")
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_RAPPROCHER
    assert "Annulé" in _page(connecte, f"{reverse('paiements:paiements')}?filtre=tous")


# --- Chèques et remises -----------------------------------------------------------------------


def test_cheque_saisi_remise_creee_puis_rapprochee(connecte, acte_d, facturer, horloge):
    facture = facturer(acte_d)
    creance = creance_payeur(acte_d)
    page = _page(connecte, reverse("paiements:saisir_cheque"))
    assert f'name="creances" value="{creance.pk}"' in page
    # Sans créance cochée : refus.
    reponse = connecte.post(reverse("paiements:saisir_cheque"),
                            {"date": "2026-03-05", "montant": "35,35", "numero_cheque": "0001"})
    assert reponse.status_code == 422 and not Paiement.objects.exists()
    reponse = connecte.post(reverse("paiements:saisir_cheque"), {
        "date": "2026-03-05", "montant": "35,35", "numero_cheque": "0001",
        "creances": [creance.pk]})
    assert reponse.status_code == 302
    cheque = Paiement.objects.get(mode=ModePaiement.CHEQUE)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE

    zone = _section(_revue(connecte, 3), "cheques")
    assert f'name="cheques" value="{cheque.pk}"' in zone and "0001" in zone
    connecte.post(reverse("paiements:creer_remise"), {"date": "2026-03-06", "cheques": [cheque.pk]})
    remise = RemiseCheques.objects.get()
    assert list(remise.cheques.all()) == [cheque]
    assert "Aucun chèque en attente de remise." in _revue(connecte, 3)

    _importer(connecte, ofx([(date(2026, 3, 9), "35.35", "REMISE CHEQUES 4567", "C1")]))
    ligne = _lignes()["C1"]
    zone = _section(_revue(connecte, 3), "remises")
    assert f'<option value="{ligne.pk}">' in zone
    assert "Remise de chèques" in _carte(_section(_revue(connecte, 2), "propositions"), ligne)
    connecte.post(reverse("paiements:rapprocher_remise", args=[remise.pk]), {"ligne": ligne.pk})
    remise.refresh_from_db()
    ligne.refresh_from_db()
    assert remise.ligne_releve == ligne and ligne.statut == StatutLigne.RAPPROCHEE


# --- Synthèses ---------------------------------------------------------------------------------


def test_tranches_d_anciennete_et_prochaine_action(connecte, actes_d, facturer, horloge):
    ancre, actes = actes_d
    facturer(actes[0])
    horloge.avancer(days=40)
    page = _page(connecte, reverse("paiements:creances"))
    for tranche in ("0-30 j", "31-60 j", "61-90 j", "&gt; 90 j"):
        assert tranche in page
    assert "CPAM" in page and "Facture à envoyer" in page
    assert creance_payeur(actes[0]).payeur.nom.upper() in page


def test_encaissements_et_export_csv(connecte, acte_d, facturer):
    facture = facturer(acte_d)
    _importer(connecte, ofx([(date(2026, 3, 9), "35.35", f"VIREMENT {facture.numero}", "E1")]))
    ligne = _lignes()["E1"]
    (proposition, *_) = rapprochement.propositions(ligne)
    rapprochement.valider(ligne, proposition, None)
    page = _page(connecte, f"{reverse('paiements:encaissements')}?annee=2026")
    assert "Encaissements 2026" in page and "mars" in page and "35,35" in page
    assert "Exporter en CSV" in page
    reponse = connecte.get(f"{reverse('paiements:export_encaissements')}?annee=2026")
    assert reponse.status_code == 200
    assert reponse["Content-Type"].startswith("text/csv")
    assert 'attachment; filename="encaissements-2026.csv"' == reponse["Content-Disposition"]
    contenu = reponse.content.decode("utf-8-sig")
    assert contenu.startswith("date;mode;payeur;patient;numero_facture;montant")
    assert facture.numero in contenu and "35,35" in contenu
    assert Journal.objects.filter(action="export_encaissements").exists()


def test_creances_cpam_en_retard(connecte, actes_d, horloge):
    horloge.avancer(days=30)
    page = _page(connecte, reverse("paiements:cpam"))
    assert "À vérifier dans Soins 2000 (4)" in page and "Vérifié dans Soins 2000" in page
    from apps.socle.models import Tache

    tache = Tache.objects.filter(cle__startswith="cpam:creance:").first()
    connecte.post(reverse("paiements:cpam_verifiee", args=[tache.pk]))
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE


# --- Paramètres et pages -------------------------------------------------------------------------


def test_parametres_edites_en_ligne_et_relus(connecte):
    params = ParametresPaiements.charger()
    url = reverse("socle:edition", args=["paiements", "parametrespaiements", params.pk,
                                         "delai_verification_cpam_jours"])
    assert connecte.post(url, {"delai_verification_cpam_jours": "30"}).status_code == 200
    page = _page(connecte, reverse("paiements:parametres"))
    assert 'name="delai_verification_cpam_jours"' in page and 'value="30"' in page
    url = reverse("socle:edition", args=["paiements", "parametrespaiements", params.pk,
                                         "motifs_cpam"])
    assert connecte.post(url, {"motifs_cpam": "[]"}).status_code == 422
    assert ParametresPaiements.charger().motifs_cpam


def test_pages_sans_ressource_externe_ni_note_de_seance(connecte, scenario):
    _importer(connecte, scenario["contenu"])
    ligne = _lignes()["T5"]
    urls = [reverse(n) for n in ("paiements:creances", "paiements:encaissements",
                                 "paiements:paiements", "paiements:trop_percus", "paiements:cpam",
                                 "paiements:parametres", "paiements:releves",
                                 "paiements:saisir_cheque")]
    urls += [reverse("paiements:rapprocher", args=[ligne.pk])]
    urls += [f"{reverse('relances:revue')}?etape={n}" for n in (1, 2, 3)]
    for url in urls:
        page = _page(connecte, url)
        assert "css/paiements.css" in page, url
        assert "http://" not in page and "https://" not in page, url
        assert "supprimer" not in page.lower(), url
        assert SECRET not in page, url
