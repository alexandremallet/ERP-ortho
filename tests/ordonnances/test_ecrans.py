"""Écrans du lot 5 « Ordonnances » (brief §1, §3, §6.3, §6.11, §12 ligne 5) — données
fictives, envois en simulation, aucune ressource externe."""
import re
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.actes.models import Acte, NoteSeance
from apps.documents.models import Envoi, StatutEnvoi
from apps.documents.pdf import empreinte_fichier
from apps.ordonnances import demandes, services
from apps.ordonnances import urls as urls_ordonnances
from apps.ordonnances.models import (
    DemandeMedecin,
    Ordonnance,
    ParametresOrdonnances,
    StatutDemande,
    Verdict,
)
from apps.referentiels.models import ALD, Patient
from apps.referentiels.views import historique_patient
from apps.socle.models import Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import DATE_ACTE, IMAGE

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
PDF = b"%PDF-1.4\n% ordonnance fictive\n%%EOF\n"
DATE_ORDONNANCE = date(2026, 2, 20)
CASES = {
    "signature_presente": "true",
    "prescripteur_identifie": "true",
    "patient_identifie": "true",
    "libelle_conforme": "true",
    "zone_ald": "hors_ald",
    "mention_a_domicile": "true",
    "date_ordonnance": DATE_ORDONNANCE.isoformat(),
}


def _acte(acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


def _boite_vide(donnees) -> bool:
    boite = donnees / "simulation" / "boite_envoi"
    return not boite.exists() or not any(boite.iterdir())


def _fichier(contenu=IMAGE, nom="photo.png", type_mime="image/png"):
    return SimpleUploadedFile(nom, contenu, content_type=type_mime)


def _importer_par_ecran(client, patient, *, actes=(), contenu=IMAGE, nom="photo.png",
                        type_mime="image/png", **extra):
    donnees = {"patient": patient.pk, "actes": [a.pk for a in actes],
               "fichier": _fichier(contenu, nom, type_mime), **extra}
    return client.post(reverse("ordonnances:nouvelle"), donnees)


def _case(client, ordonnance, champ, valeur):
    return client.post(reverse("ordonnances:case", args=[ordonnance.pk, champ]),
                       {f"ordonnance-{ordonnance.pk}-{champ}": valeur}, **HX)


def _cocher_et_controler(client, ordonnance, **cases):
    valeurs = {**CASES, **cases}
    for champ, valeur in valeurs.items():
        reponse = _case(client, ordonnance, champ, valeur)
        assert reponse.status_code == 200, (champ, reponse.content.decode()[:500])
    reponse = client.post(reverse("ordonnances:controler", args=[ordonnance.pk]))
    assert reponse.status_code == 302, reponse.content.decode()[:2000]
    return Ordonnance.objects.get(pk=ordonnance.pk)


def _en_attente(client, lieu, creer_patient, creer_acte, importer, medecin, *, ald=ALD.NON,
                **cases):
    """Un acte du médecin, ordonnance contrôlée par l'écran (signature absente par défaut)."""
    patient = creer_patient(lieu, ald=ald)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    _cocher_et_controler(client, ordonnance, **{"signature_presente": "false", **cases})
    return _acte(acte), Ordonnance.objects.get(pk=ordonnance.pk)


def _preparer(client) -> DemandeMedecin:
    reponse = client.post(reverse("ordonnances:preparer_demandes"))
    assert reponse.status_code == 302
    return DemandeMedecin.objects.filter(statut=StatutDemande.A_ENVOYER).latest("pk")


def _envoyer_par_ecran(client, demande) -> DemandeMedecin:
    client.post(reverse("ordonnances:preparer_envoi", args=[demande.pk]))
    demande.refresh_from_db()
    assert demande.envoi is not None and demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    reponse = client.post(reverse("ordonnances:confirmer_envoi", args=[demande.pk, demande.envoi_id]))
    assert reponse.status_code == 302
    return DemandeMedecin.objects.get(pk=demande.pk)


# --- Session et URL ----------------------------------------------------------------------


def test_toutes_les_pages_exigent_une_session(client, utilisateur, lieu, creer_patient,  # noqa: F811
                                              creer_acte, importer, medecin, ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance, _ = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                                         signature_presente=False)
    services.enregistrer_export(ordonnance, IMAGE, nom="export.png")
    demande = demandes.preparer_demandes()[0]
    envoi = demandes.preparer_envoi(demande)
    point = demande.points.get()
    o, d, p = ordonnance.pk, demande.pk, point.pk
    adresses = [
        ("get", reverse("ordonnances:liste")),
        ("get", reverse("ordonnances:nouvelle") + f"?patient={patient.pk}"),
        ("get", reverse("ordonnances:recherche_patients") + "?q=fictif"),
        ("get", reverse("ordonnances:fiche", args=[o])),
        ("get", reverse("ordonnances:scan", args=[o])),
        ("get", reverse("ordonnances:scan_grand", args=[o])),
        ("get", reverse("ordonnances:image_export", args=[o])),
        ("post", reverse("ordonnances:exporter", args=[o])),
        ("post", reverse("ordonnances:case", args=[o, "signature_presente"])),
        ("post", reverse("ordonnances:controler", args=[o])),
        ("post", reverse("ordonnances:ald_fiche", args=[o])),
        ("post", reverse("ordonnances:lier_acte", args=[o])),
        ("get", reverse("ordonnances:cases", args=[o])),
        ("get", reverse("ordonnances:actions_assistant", args=[o])),
        ("post", reverse("ordonnances:tout_accepter_et_controler", args=[o])),
        ("get", reverse("ordonnances:demandes")),
        ("post", reverse("ordonnances:preparer_demandes")),
        ("get", reverse("ordonnances:demande", args=[d])),
        ("get", reverse("ordonnances:zone_envoi", args=[d])),
        ("post", reverse("ordonnances:preparer_envoi", args=[d])),
        ("post", reverse("ordonnances:confirmer_envoi", args=[d, envoi.pk])),
        ("post", reverse("ordonnances:envoi_manuel", args=[d, envoi.pk])),
        ("post", reverse("ordonnances:demande_adeli", args=[medecin.pk])),
        ("get", reverse("ordonnances:basculer", args=[p])),
        ("post", reverse("ordonnances:basculer_acte", args=[acte.pk])),
        ("get", reverse("ordonnances:recevoir", args=[p])),
        ("post", reverse("ordonnances:repondre_ald", args=[p])),
        ("get", reverse("ordonnances:parametres")),
        ("post", reverse("ordonnances:parametre", args=["relance_jours"])),
        ("post", reverse("ordonnances:ordre_canaux")),
        ("get", reverse("ordonnances:lettre", args=[d, 1])),
    ]
    assert len(adresses) == len(urls_ordonnances.urlpatterns)
    for methode, url in adresses:
        reponse = getattr(client, methode)(url)
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER


def test_aucune_url_de_suppression():
    for motif in urls_ordonnances.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


def test_pages_principales_s_affichent_sans_ressource_externe(connecte, lieu, creer_patient,  # noqa: F811
                                                              creer_acte, importer, medecin):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    for url in (reverse("ordonnances:liste"), reverse("ordonnances:nouvelle"),
                reverse("ordonnances:nouvelle") + f"?patient={patient.pk}&acte={acte.pk}",
                reverse("ordonnances:fiche", args=[ordonnance.pk]),
                reverse("ordonnances:demandes"), reverse("ordonnances:parametres")):
        reponse = connecte.get(url)
        assert reponse.status_code == 200, url
        page = reponse.content.decode()
        assert "css/ordonnances.css" in page and "js/ordonnances.js" in page
        assert 'src="http' not in page  # aucun script ni image externe
        assert '<link rel="stylesheet" href="http' not in page
        assert "{#" not in page and "#}" not in page  # aucun commentaire de gabarit affiché


# --- Capture ------------------------------------------------------------------------------


def test_import_image_rattachee_original_intact(connecte, lieu, creer_patient, creer_acte,  # noqa: F811
                                                medecin):
    patient = creer_patient(lieu, medecin=medecin)
    acte = creer_acte(patient, prescripteur=medecin)
    page = connecte.get(reverse("ordonnances:nouvelle") + f"?patient={patient.pk}&acte={acte.pk}")
    html = page.content.decode()
    assert "getUserMedia" not in html  # le script est un fichier statique, pas en ligne
    assert "data-camera-activer" in html and "data-depot" in html
    assert f'value="{medecin.pk}" selected' in html  # prescripteur pré-rempli
    assert re.search(rf'<input[^>]*name="actes"[^>]*value="{acte.pk}"[^>]*checked', html)

    reponse = _importer_par_ecran(connecte, patient, actes=[acte], prescripteur=medecin.pk,
                                  date_ordonnance=DATE_ORDONNANCE.isoformat())
    assert reponse.status_code == 302
    ordonnance = Ordonnance.objects.get()
    assert reponse["Location"] == reverse("ordonnances:fiche", args=[ordonnance.pk])
    assert list(ordonnance.actes.all()) == [acte]
    assert ordonnance.prescripteur_id == medecin.pk
    assert ordonnance.date_ordonnance == DATE_ORDONNANCE
    assert ordonnance.verdict == Verdict.A_CONTROLER
    assert ordonnance.document.chemin_absolu.read_bytes() == IMAGE
    assert patient.nom not in ordonnance.document.nom_fichier

    fiche = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk]))
    assert fiche.status_code == 200
    assert reverse("ordonnances:scan", args=[ordonnance.pk]) in fiche.content.decode()
    scan = connecte.get(reverse("ordonnances:scan", args=[ordonnance.pk]))
    assert scan.status_code == 200 and scan["Content-Type"] == "image/png"
    assert scan.content == IMAGE
    assert patient.nom not in scan["Content-Disposition"]


def test_import_pdf_et_refus_d_un_type_inconnu(connecte, lieu, creer_patient):  # noqa: F811
    patient = creer_patient(lieu)
    refus = _importer_par_ecran(connecte, patient, contenu=b"MZ pas une image", nom="x.exe",
                                type_mime="application/octet-stream")
    assert refus.status_code == 422
    assert "Type de fichier non pris en charge" in refus.content.decode()
    sans = connecte.post(reverse("ordonnances:nouvelle"), {"patient": patient.pk})
    assert sans.status_code == 422
    assert not Ordonnance.objects.exists()

    reponse = _importer_par_ecran(connecte, patient, contenu=PDF, nom="piece-jointe.pdf",
                                  type_mime="application/pdf")
    assert reponse.status_code == 302
    ordonnance = Ordonnance.objects.get()
    assert ordonnance.document.chemin_absolu.read_bytes() == PDF
    assert ordonnance.document.nom_fichier.endswith(".pdf")
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "<iframe" in page and "data-redressement" not in page
    scan = connecte.get(reverse("ordonnances:scan", args=[ordonnance.pk]))
    assert scan["Content-Type"] == "application/pdf"
    assert scan.get("X-Frame-Options") == "SAMEORIGIN"


def test_export_soins2000_document_distinct(connecte, lieu, creer_patient, importer):  # noqa: F811
    patient = creer_patient(lieu)
    ordonnance = importer(patient)
    empreinte = ordonnance.document.empreinte
    chemin = ordonnance.document.chemin_absolu
    assert "data-redressement" in connecte.get(
        reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()

    derivee = b"\xff\xd8\xff\xe0 image redressee fictive"
    reponse = connecte.post(reverse("ordonnances:exporter", args=[ordonnance.pk]),
                            {"image": _fichier(derivee, "x.jpg", "image/jpeg")},
                            HTTP_X_REQUESTED_WITH="fetch")
    assert reponse.status_code == 200
    ordonnance.refresh_from_db()
    export = ordonnance.document_export
    assert export is not None and export.pk != ordonnance.document_id
    assert export.chemin_absolu.read_bytes() == derivee
    assert reponse.json()["dossier"] == str(export.chemin_absolu.parent)
    assert ordonnance.document.empreinte == empreinte
    assert empreinte_fichier(chemin) == empreinte and chemin.read_bytes() == IMAGE

    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "Copier le chemin" in page and str(export.chemin_absolu.parent) in page
    image = connecte.get(reverse("ordonnances:image_export", args=[ordonnance.pk]))
    assert image.status_code == 200 and image.content == derivee

    refus = connecte.post(reverse("ordonnances:exporter", args=[ordonnance.pk]),
                          {"image": _fichier(PDF, "x.pdf", "application/pdf")},
                          HTTP_X_REQUESTED_WITH="fetch")
    assert refus.status_code == 422 and "erreur" in refus.json()


def test_scan_altere_n_est_pas_servi(connecte, lieu, creer_patient, importer):  # noqa: F811
    ordonnance = importer(creer_patient(lieu))
    ordonnance.document.chemin_absolu.write_bytes(b"\x89PNG\r\n\x1a\n modifie")
    assert connecte.get(reverse("ordonnances:scan", args=[ordonnance.pk])).status_code == 409
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "altéré" in page


# --- Contrôle ------------------------------------------------------------------------------


def test_controle_incomplet_refuse(connecte, lieu, creer_patient, creer_acte, importer,  # noqa: F811
                                   medecin):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    assert _case(connecte, ordonnance, "signature_presente", "true").status_code == 200
    reponse = connecte.post(reverse("ordonnances:controler", args=[ordonnance.pk]))
    assert reponse.status_code == 422
    assert "Contrôle incomplet" in reponse.content.decode()
    ordonnance.refresh_from_db()
    assert ordonnance.verdict == Verdict.A_CONTROLER and ordonnance.controlee_le is None
    assert ordonnance.signature_presente is True


def test_case_refusee_et_fragment(connecte, lieu, creer_patient, importer):  # noqa: F811
    ordonnance = importer(creer_patient(lieu))
    reponse = _case(connecte, ordonnance, "zone_ald", "inconnue")
    assert reponse.status_code == 422
    assert connecte.post(reverse("ordonnances:case", args=[ordonnance.pk, "verdict"]),
                         {}, **HX).status_code == 404
    ok = _case(connecte, ordonnance, "zone_ald", "ald")
    assert ok.status_code == 200 and "Enregistré" in ok.content.decode()
    assert Ordonnance.objects.get(pk=ordonnance.pk).zone_ald == "ald"


def test_signature_absente_toutes_les_non_conformites_listees(connecte, lieu, creer_patient,  # noqa: F811
                                                              creer_acte, importer, medecin):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    ordonnance = _cocher_et_controler(connecte, ordonnance, signature_presente="false",
                                      libelle_conforme="false")
    assert ordonnance.verdict == Verdict.NON_CONFORME
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "Non conforme" in page
    assert "signature du prescripteur absente" in page
    assert "libellé de la prescription absent ou inexact" in page
    assert "Intitulé exact attendu" in page and acte.nomenclature.libelle in page
    assert "n'est exigée que pour l'acte qui porte le déplacement" in page
    assert _acte(acte).circuit == "E"

    # Une case modifiée après le contrôle ne touche pas au verdict enregistré.
    reponse = _case(connecte, ordonnance, "numero_prescription_numerique", "FICTIF-0001")
    assert "Une case a changé depuis le dernier contrôle" in reponse.content.decode()
    ordonnance.refresh_from_db()
    assert ordonnance.verdict == Verdict.NON_CONFORME
    assert ordonnance.non_conformites == ["signature_absente", "libelle_absent_ou_inexact"]
    assert ordonnance.numero_prescription_numerique == "FICTIF-0001"


@pytest.mark.parametrize("ald_fiche, zone, circuit", [
    (ALD.NON, "hors_ald", "D"),
    (ALD.OUI, "ald", "C"),
])
def test_ordonnance_conforme_ald_concordante_circuit(connecte, lieu, creer_patient,  # noqa: F811
                                                     creer_acte, importer, medecin,
                                                     ald_fiche, zone, circuit):
    patient = creer_patient(lieu, ald=ald_fiche)
    acte = creer_acte(patient, prescripteur=medecin)
    assert acte.circuit == "E"
    ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
    ordonnance = _cocher_et_controler(connecte, ordonnance, zone_ald=zone)
    assert ordonnance.verdict == Verdict.CONFORME
    assert _acte(acte).circuit == circuit
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert f'pastille-{circuit}' in page
    assert "Pour cet acte : aucune non-conformité." in page


# --- Critère du lot 5 par les écrans --------------------------------------------------------


def test_critere_lot5_trois_patients_un_seul_courrier(connecte, lieu, creer_patient,  # noqa: F811
                                                      creer_acte, importer, creer_medecin,
                                                      donnees):
    medecin = creer_medecin(email="dr.unique@exemple.invalid")  # sans ADELI
    p_domicile = creer_patient(lieu, ald=ALD.NON)
    p_signature = creer_patient(lieu, ald=ALD.NON)
    p_ald = creer_patient(lieu, ald=ALD.OUI)
    actes = [creer_acte(p, prescripteur=medecin) for p in (p_domicile, p_signature, p_ald)]
    for patient, acte, cases in (
        (p_domicile, actes[0], {"mention_a_domicile": "false"}),
        (p_signature, actes[1], {"mention_a_domicile": "false", "signature_presente": "false"}),
        (p_ald, actes[2], {"mention_a_domicile": "false", "zone_ald": "hors_ald"}),
    ):
        ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
        _cocher_et_controler(connecte, ordonnance, **cases)
    assert {_acte(a).circuit for a in actes} == {"E"}

    liste = connecte.get(reverse("ordonnances:liste")).content.decode()
    assert "Préparer les demandes aux médecins" in liste
    reponse = connecte.post(reverse("ordonnances:preparer_demandes"))
    assert DemandeMedecin.objects.count() == 1
    demande = DemandeMedecin.objects.get()
    assert reponse["Location"] == reverse("ordonnances:demande", args=[demande.pk])

    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert page.count('class="corps-message courrier"') == 1
    debut = page.index('class="corps-message courrier"')
    courrier = page[debut:page.index("</pre>", debut)]
    for patient in (p_domicile, p_signature, p_ald):
        assert courrier.count(patient.reference) == 1
    lignes = {p.reference: next(l for l in courrier.splitlines() if p.reference in l)
              for p in (p_domicile, p_signature, p_ald)}
    assert "à domicile" in lignes[p_domicile.reference]
    assert "signature" in lignes[p_signature.reference]
    assert "à domicile" not in lignes[p_signature.reference]
    assert "ALD" in lignes[p_ald.reference]
    assert "régularisation, datée du jour où vous la rédigez" in courrier
    assert "numéro ADELI" in courrier
    assert "Préparer l'envoi" in page
    assert not Envoi.objects.exists() and _boite_vide(donnees)

    connecte.post(reverse("ordonnances:preparer_envoi", args=[demande.pk]))
    demande.refresh_from_db()
    envoi = demande.envoi
    assert envoi.statut == StatutEnvoi.A_CONFIRMER and envoi.pieces.count() == 3
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert "SIMULATION" in page and "Confirmer et envoyer" in page
    assert "{#" not in page and "#}" not in page
    assert "dr.unique@exemple.invalid" in page
    assert demande.statut == StatutDemande.A_ENVOYER and _boite_vide(donnees)

    connecte.post(reverse("ordonnances:confirmer_envoi", args=[demande.pk, envoi.pk]))
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ENVOYEE
    assert not _boite_vide(donnees)
    assert "Envoyée" in connecte.get(reverse("ordonnances:demandes")).content.decode()


def test_a_domicile_non_demandee_si_un_autre_acte_porte_le_deplacement(  # noqa: F811
        connecte, lieu, creer_patient, creer_acte, importer, medecin):
    p1, p2 = creer_patient(lieu), creer_patient(lieu)
    a1 = creer_acte(p1, prescripteur=medecin)
    a2 = creer_acte(p2, prescripteur=medecin)
    _cocher_et_controler(connecte, importer(p2, actes=[a2], prescripteur=medecin),
                         mention_a_domicile="true")
    _cocher_et_controler(connecte, importer(p1, actes=[a1], prescripteur=medecin),
                         mention_a_domicile="false", signature_presente="false")
    demande = _preparer(connecte)
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    debut = page.index('class="corps-message courrier"')
    assert "à domicile" not in page[debut:page.index("</pre>", debut)]


# --- Médecin sans e-mail ni Apicrypt : fiche d'appel -----------------------------------------


def test_fiche_d_appel_puis_envoi_a_confirmer(connecte, lieu, creer_patient, creer_acte,  # noqa: F811
                                               importer, creer_medecin, donnees):
    medecin = creer_medecin(adeli="123456789")
    acte, _ = _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    demande = _preparer(connecte)

    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert 'id="fiche-appel"' in page and "Appeler le secrétariat" in page
    assert 'href="tel:0100000000"' in page
    assert acte.patient.reference in page
    assert "Confirmer et envoyer" not in page
    assert not Envoi.objects.exists()
    tache = Tache.objects.get(cle=demandes.cle_appel(medecin.pk))
    assert tache.ouverte and tache.url_cible == reverse("ordonnances:demande", args=[demande.pk])
    demandes_page = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert "Médecins à appeler" in demandes_page and f"Dr {medecin}" in demandes_page

    # Adresse obtenue pendant l'appel, saisie dans la fiche d'appel (édition en ligne).
    reponse = connecte.post(reverse("referentiels:edition", args=["contact", medecin.pk, "email"]),
                            {"email": "secretariat.fictif@exemple.invalid"}, **HX)
    assert reponse.status_code == 200
    zone = connecte.get(reverse("ordonnances:zone_envoi", args=[demande.pk]), **HX)
    html = zone.content.decode()
    assert "Confirmer et envoyer" in html and "secretariat.fictif@exemple.invalid" in html
    demande.refresh_from_db()
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    assert demande.statut == StatutDemande.A_ENVOYER and _boite_vide(donnees)

    connecte.post(reverse("ordonnances:confirmer_envoi", args=[demande.pk, demande.envoi_id]))
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ENVOYEE and not _boite_vide(donnees)


def test_envoi_apicrypt_note_a_la_main(connecte, lieu, creer_patient, creer_acte, importer,  # noqa: F811
                                       creer_medecin, donnees):
    medecin = creer_medecin(apicrypt="dr.fictif@apicrypt.invalid", adeli="123456789")
    _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    demande = _preparer(connecte)
    connecte.post(reverse("ordonnances:preparer_envoi", args=[demande.pk]))
    demande.refresh_from_db()
    assert demande.envoi.canal == "apicrypt"
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert "Je l'ai envoyé depuis APImail" in page and "Copier le texte" in page

    connecte.post(reverse("ordonnances:envoi_manuel", args=[demande.pk, demande.envoi_id]))
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ENVOYEE
    assert demande.envoi.statut == StatutEnvoi.ENVOYE and demande.envoi.detail == "manuel"
    assert _boite_vide(donnees)  # aucun connecteur appelé


def test_envoi_manuel_refuse_hors_apicrypt(connecte, lieu, creer_patient, creer_acte, importer,  # noqa: F811
                                           medecin):
    _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    demande = _preparer(connecte)
    connecte.post(reverse("ordonnances:preparer_envoi", args=[demande.pk]))
    demande.refresh_from_db()
    assert demande.envoi.canal == "email"
    connecte.post(reverse("ordonnances:envoi_manuel", args=[demande.pk, demande.envoi_id]))
    demande.refresh_from_db()
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER


# --- Suivi : relance puis proposition de facture totale --------------------------------------


def test_relance_puis_facture_totale_seulement_apres_confirmation(
        connecte, horloge, monkeypatch, lieu, creer_patient, creer_acte, importer,  # noqa: F811
        medecin):
    # Le verrouillage d'inactivité garde l'heure réelle ; l'horloge simulée sert au suivi.
    monkeypatch.setattr("apps.socle.middleware.maintenant", timezone.now)
    acte, _ = _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    demande = _envoyer_par_ecran(connecte, _preparer(connecte))
    assert demande.statut == StatutDemande.ENVOYEE
    page = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert "Aucune relance ni décision due" in page

    horloge.avancer(days=11)
    page = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert "Relance à confirmer" in page
    demande.refresh_from_db()
    relance = demande.envoi_relance
    assert relance is not None and relance.statut == StatutEnvoi.A_CONFIRMER
    fiche = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert 'id="relance"' in fiche and escape(relance.objet) in fiche
    connecte.post(reverse("ordonnances:confirmer_envoi", args=[demande.pk, relance.pk]))
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.RELANCEE

    horloge.avancer(days=20)
    page = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert "Sans réponse : proposer la facture totale au payeur" in page
    point = demande.points.get()
    assert reverse("ordonnances:basculer", args=[point.pk]) in page
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.SANS_REPONSE
    assert _acte(acte).circuit == "E" and not _acte(acte).bascule_payeur_decidee

    confirmation = connecte.get(reverse("ordonnances:basculer", args=[point.pk]))
    assert confirmation.status_code == 200 and "Je confirme" in confirmation.content.decode()
    assert _acte(acte).circuit == "E"
    refus = connecte.post(reverse("ordonnances:basculer", args=[point.pk]))
    assert refus.status_code == 422 and _acte(acte).circuit == "E"
    connecte.post(reverse("ordonnances:basculer", args=[point.pk]), {"confirmation": "oui"})
    assert _acte(acte).circuit == "F" and _acte(acte).bascule_payeur_decidee


def test_facture_totale_non_proposee_avant_le_second_delai(connecte, lieu, creer_patient,  # noqa: F811
                                                           creer_acte, importer, medecin):
    acte, _ = _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    demande = _envoyer_par_ecran(connecte, _preparer(connecte))
    point = demande.points.get()
    connecte.post(reverse("ordonnances:basculer", args=[point.pk]), {"confirmation": "oui"})
    assert _acte(acte).circuit == "E"


# --- Réception ------------------------------------------------------------------------------


def test_reponse_ald_met_a_jour_la_fiche_patient(connecte, lieu, creer_patient, creer_acte,  # noqa: F811
                                                 importer, medecin):
    # Décision D135 : avec une fiche « ALD inconnue », cocher « Partie ALD » mettrait la
    # fiche à jour (plus de question). Fiche contraire, sans confirmation : la question part.
    acte, _ = _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin,
                          ald=ALD.NON, signature_presente="true", zone_ald="ald")
    demande = _envoyer_par_ecran(connecte, _preparer(connecte))
    point = demande.points.get()
    page = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert "Réponse sur l'ALD" in page
    connecte.post(reverse("ordonnances:repondre_ald", args=[point.pk]), {"ald": "oui"})
    assert Patient.objects.get(pk=acte.patient_id).ald == ALD.OUI
    assert _acte(acte).circuit == "C"
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ORDONNANCE_RECUE


def test_ordonnance_corrigee_recue_nouvel_objet_ancien_intact(connecte, lieu, creer_patient,  # noqa: F811
                                                              creer_acte, importer, medecin):
    acte, initiale = _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    demande = _envoyer_par_ecran(connecte, _preparer(connecte))
    point = demande.points.get()
    avant = Ordonnance.objects.filter(pk=initiale.pk).values().get()
    empreinte = initiale.document.empreinte

    assert connecte.get(reverse("ordonnances:recevoir", args=[point.pk])).status_code == 200
    reponse = connecte.post(reverse("ordonnances:recevoir", args=[point.pk]), {
        "fichier": _fichier(b"\x89PNG\r\n\x1a\n corrigee fictive", "corrigee.png"),
        "date_ordonnance": "2026-03-20",
    })
    assert reponse.status_code == 302
    corrigee = Ordonnance.objects.exclude(pk=initiale.pk).get()
    assert reponse["Location"] == reverse("ordonnances:fiche", args=[corrigee.pk])
    assert corrigee.remplace_id == initiale.pk and corrigee.verdict == Verdict.A_CONTROLER
    assert list(corrigee.actes.all()) == [acte]
    apres = Ordonnance.objects.filter(pk=initiale.pk).values().get()
    assert {k: v for k, v in apres.items() if k != "modifie_le"} == \
        {k: v for k, v in avant.items() if k != "modifie_le"}
    initiale.refresh_from_db()
    assert initiale.document.empreinte == empreinte and initiale.document.verifier_empreinte()
    page = connecte.get(reverse("ordonnances:fiche", args=[corrigee.pk])).content.decode()
    assert "Ordonnance corrigée : elle remplace" in page


# --- Paramètres --------------------------------------------------------------------------------


def test_parametres_edition_relue_et_texte_invalide_refuse(connecte):  # noqa: F811
    url = reverse("ordonnances:parametre", args=["relance_jours"])
    reponse = connecte.post(url, {"relance_jours": "12"}, **HX)
    assert reponse.status_code == 200 and "Enregistré" in reponse.content.decode()
    assert ParametresOrdonnances.charger().relance_jours == 12
    page = connecte.get(reverse("ordonnances:parametres")).content.decode()
    assert 'name="relance_jours" value="12"' in page
    assert "confirmer avec votre CPAM" in page

    ordre = connecte.post(reverse("ordonnances:parametre", args=["ordre_canaux"]),
                          {"ordre_canaux": "email,apicrypt"}, **HX)
    assert ordre.status_code == 200
    assert ParametresOrdonnances.charger().ordre_canaux == ["email", "apicrypt"]

    objet = ParametresOrdonnances.charger().objet
    invalide = connecte.post(reverse("ordonnances:parametre", args=["objet"]),
                             {"objet": "Demande pour {patient_inconnu}"}, **HX)
    assert invalide.status_code == 422
    assert "Modèle de courrier invalide" in invalide.content.decode()
    assert ParametresOrdonnances.charger().objet == objet

    delais = connecte.post(reverse("ordonnances:parametre", args=["bascule_jours"]),
                           {"bascule_jours": "5"}, **HX)
    assert delais.status_code == 422
    assert ParametresOrdonnances.charger().bascule_jours == 30

    case = connecte.post(reverse("ordonnances:parametre",
                                 args=["regularisation_posterieure_acceptee"]),
                         {"regularisation_posterieure_acceptee": "on"}, **HX)
    assert case.status_code == 200
    assert ParametresOrdonnances.charger().regularisation_posterieure_acceptee is True
    assert connecte.post(reverse("ordonnances:parametre", args=["separateur_liste"]),
                         {}, **HX).status_code == 404


# --- Confidentialité et historique ----------------------------------------------------------


def test_aucune_note_de_seance_dans_les_pages(connecte, lieu, creer_patient, creer_acte,  # noqa: F811
                                              importer, medecin):
    acte, ordonnance = _en_attente(connecte, lieu, creer_patient, creer_acte, importer, medecin)
    NoteSeance.objects.create(acte=acte, texte="Texte confidentiel fictif XYZZY")
    demande = _preparer(connecte)
    for url in (reverse("ordonnances:liste"), reverse("ordonnances:fiche", args=[ordonnance.pk]),
                reverse("ordonnances:demandes"), reverse("ordonnances:demande", args=[demande.pk]),
                reverse("ordonnances:nouvelle") + f"?patient={acte.patient_id}",
                reverse("ordonnances:recevoir", args=[demande.points.get().pk])):
        assert "XYZZY" not in connecte.get(url).content.decode(), url


def test_historique_patient(connecte, lieu, creer_patient, importer):  # noqa: F811
    patient = creer_patient(lieu)
    ordonnance = importer(patient)
    elements = historique_patient(patient)
    url = reverse("ordonnances:fiche", args=[ordonnance.pk])
    entree = next(e for e in elements if e[2] == url)
    assert entree[0] == DATE_ORDONNANCE and "à contrôler" in entree[1]
    page = connecte.get(reverse("referentiels:patient", args=[patient.pk])).content.decode()
    assert url in page


def test_actes_en_attente_sans_ordonnance_et_filtre_lieu(connecte, creer_lieu, creer_patient,  # noqa: F811
                                                         creer_acte, medecin):
    lieu_a, lieu_b = creer_lieu(), creer_lieu()
    acte_a = creer_acte(creer_patient(lieu_a), prescripteur=medecin)
    acte_b = creer_acte(creer_patient(lieu_b), prescripteur=medecin)
    lien_a = f"?patient={acte_a.patient_id}&amp;acte={acte_a.pk}"
    lien_b = f"?patient={acte_b.patient_id}&amp;acte={acte_b.pk}"
    page = connecte.get(reverse("ordonnances:liste")).content.decode()
    assert lien_a in page and lien_b in page
    filtree = connecte.get(reverse("ordonnances:liste") + f"?lieu={lieu_a.pk}").content.decode()
    assert lien_a in filtree and lien_b not in filtree
    assert DATE_ACTE.strftime("%d/%m/%Y") in filtree
