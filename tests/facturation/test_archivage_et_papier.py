"""Décisions D154 (archivage automatique) et D155 (ordonnances jointes, factures papier).
Données fictives."""
import io
from datetime import date, datetime, timedelta, timezone as tz
from types import SimpleNamespace

import pytest
from django.urls import reverse
from PIL import Image
from pypdf import PdfReader, PdfWriter

from apps.actes.models import Acte
from apps.bilans import services as bilans
from apps.bilans.models import Bilan
from apps.documents.models import Envoi, StatutEnvoi
from apps.facturation import etablissements, justificatifs, services
from apps.facturation.archivage import archiver_patients_termines, est_termine
from apps.facturation.models import Creance, Facture, StatutFacture
from apps.ordonnances.services import importer_ordonnance
from apps.paiements.operations import annuler_paiement, enregistrer_paiement
from apps.referentiels.models import ModeFacturation
from tests.socle.conftest import connecte, utilisateur  # noqa: F401

pytestmark = pytest.mark.django_db


def _pdf(pages=1):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(595, 842)
    sortie = io.BytesIO()
    w.write(sortie)
    return sortie.getvalue()


def _photo():
    sortie = io.BytesIO()
    Image.new("RGB", (3000, 4000), "gray").save(sortie, "JPEG")
    return sortie.getvalue()


@pytest.fixture(autouse=True)
def generateurs(settings):
    def vrai_pdf(html, destination):
        destination.write_bytes(_pdf())

    settings.FACTURATION_GENERATEUR_PDF = settings.BILANS_GENERATEUR_PDF = vrai_pdf
    return vrai_pdf


@pytest.fixture
def mensuel(creer_lieu, creer_patient, creer_acte, cabinet, horloge):
    """Deux résidents sur une facture mensuelle de mars, établissement exigeant."""
    horloge.instant = datetime(2026, 4, 2, 9, 0, tzinfo=tz.utc)
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL)
    lieu.email_facturation = "compta@exemple.invalid"
    lieu.joindre_ordonnances = True
    lieu.save()
    actes = [creer_acte(creer_patient(lieu, payeur=None), date=date(2026, 3, 2 + i))
             for i in range(2)]
    return SimpleNamespace(lieu=lieu, actes=actes)


def _emettre(lieu, utilisateur, generateur):  # noqa: F811
    [f] = etablissements.preparer_brouillons_etablissement(lieu, date(2026, 3, 1),
                                                           date(2026, 3, 31))
    return services.emettre(f, utilisateur, generer_pdf=generateur)


def test_mensuelle_les_ordonnances_sont_exigees_puis_jointes(connecte, mensuel, utilisateur,  # noqa: F811
                                                             generateurs):
    importer_ordonnance(_photo(), nom="o1.jpg", patient=mensuel.actes[0].patient,
                        actes=[mensuel.actes[0]])
    facture = _emettre(mensuel.lieu, utilisateur, generateurs)
    manquant = mensuel.actes[1].patient.reference
    with pytest.raises(justificatifs.OrdonnancesManquantes, match=manquant):
        services.preparer_envoi(facture)
    page = connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]),
                         follow=True).content.decode()
    assert manquant in page and Envoi.objects.count() == 0
    importer_ordonnance(_pdf(2), nom="o2.pdf", patient=mensuel.actes[1].patient,
                        actes=[mensuel.actes[1]])
    envoi = services.preparer_envoi(facture)
    pieces = list(envoi.pieces.order_by("pk"))
    assert envoi.statut == StatutEnvoi.A_CONFIRMER and len(pieces) == 2
    jointe = pieces[1].chemin_absolu.read_bytes()
    assert len(PdfReader(io.BytesIO(jointe)).pages) == 3  # la photo, puis les deux pages
    assert "Ordonnances de la facture" in pieces[1].nom_fichier


def test_sans_le_reglage_la_facture_part_seule(mensuel, utilisateur, generateurs):  # noqa: F811
    mensuel.lieu.joindre_ordonnances = False
    mensuel.lieu.save()
    facture = _emettre(mensuel.lieu, utilisateur, generateurs)
    assert services.preparer_envoi(facture).pieces.count() == 1


@pytest.fixture
def papier(creer_lieu, creer_patient, creer_acte, cabinet):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    lieu.facture_papier = True
    lieu.save()
    acte = creer_acte(creer_patient(lieu, payeur=None))
    importer_ordonnance(_photo(), nom="o.jpg", patient=acte.patient, actes=[acte])
    return acte


def test_papier_depuis_le_bilan(connecte, papier, utilisateur):  # noqa: F811
    """Facture par patient sur papier : relue, numérotée, téléchargée avec l'ordonnance,
    puis notée remise ; aucun e-mail."""
    bilan = bilans.creer_pour_acte(papier, utilisateur)
    url = reverse("bilans:suite_facture", args=[bilan.pk])
    page = lambda: connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()  # noqa: E731
    connecte.post(url, {"action": "preparer"})
    facture = Facture.objects.get()
    assert "Préparer pour imprimer" in page() and "Envoyer la facture</button>" not in page()
    connecte.post(url, {"action": "envoyer", "facture": facture.pk, "adresse": "",
                        "confirmation": "oui"})
    assert Facture.objects.get().est_brouillon
    connecte.post(url, {"action": "imprimer", "facture": facture.pk, "confirmation": "oui"})
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE
    assert "la facture et l&#x27;ordonnance" in page() or "la facture et l'ordonnance" in page()
    reponse = connecte.get(reverse("facturation:a_imprimer", args=[facture.pk]))
    assert reponse["Content-Disposition"].startswith("attachment")
    assert len(PdfReader(io.BytesIO(reponse.content)).pages) == 2
    assert len(reponse.content) < 1_000_000
    connecte.post(reverse("facturation:remise_papier", args=[facture.pk]),
                  {"retour_bilan": bilan.pk})
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ENVOYEE and facture.remise_papier_le
    assert Envoi.objects.count() == 0 and "sur papier" in page()
    assert connecte.get(reverse("facturation:facture", args=[facture.pk])).status_code == 200


def test_reglages_sur_la_fiche_de_l_etablissement(connecte, papier, lieu):  # noqa: F811
    page = connecte.get(reverse("referentiels:lieu", args=[papier.patient.lieu_de_vie_id]))
    assert "joindre_ordonnances" in page.content.decode()
    page = connecte.get(reverse("referentiels:lieu", args=[lieu.pk]))
    assert "joindre_ordonnances" not in page.content.decode()


# --- D154 : archivage automatique -----------------------------------------------------------


def _payer(acte):
    paiements = []
    for c in Creance.objects.filter(acte=acte, statut="ouverte"):
        paiements.append(enregistrer_paiement(date=date(2026, 4, 1), montant=c.montant,
                                              mode="virement", repartition=[(c, c.montant)],
                                              utilisateur=None))
    return paiements


@pytest.fixture
def termine(papier, utilisateur, generateurs):  # noqa: F811
    bilan = bilans.finaliser(bilans.creer_pour_acte(papier, utilisateur), utilisateur,
                             generer_pdf=generateurs)
    [f] = etablissements.preparer_brouillons_etablissement(
        papier.visite.lieu, papier.date.replace(day=1), papier.date)
    services.emettre(f, utilisateur, generer_pdf=generateurs)
    return SimpleNamespace(acte=papier, bilan=bilan, patient=papier.patient)


def test_archive_seulement_quand_les_trois_conditions_sont_vraies(connecte, termine):  # noqa: F811
    p = termine.patient
    assert archiver_patients_termines() == 0
    # Ouvrir le PDF ne compte pas ; le télécharger, si.
    connecte.get(reverse("bilans:pdf", args=[termine.bilan.pk]))
    assert Bilan.objects.get(pk=termine.bilan.pk).telecharge_le is None
    connecte.get(reverse("bilans:pdf", args=[termine.bilan.pk]) + "?telecharger=1")
    assert archiver_patients_termines() == 0  # remis, pas encore réglé
    _payer(termine.acte)
    assert archiver_patients_termines() == 1
    p.refresh_from_db()
    assert p.est_archive and p.archive_automatique
    page = connecte.get(reverse("referentiels:lieu", args=[p.lieu_de_vie_id])).content.decode()
    assert "archivé automatiquement" in page
    assert archiver_patients_termines() == 0


def test_regle_mais_bilan_pas_remis(termine):
    _payer(termine.acte)
    assert archiver_patients_termines() == 0


def test_desarchive_a_la_main_le_reste_et_paiement_annule(termine, utilisateur):  # noqa: F811
    Bilan.objects.filter(pk=termine.bilan.pk).update(statut="envoye")
    paiements = _payer(termine.acte)
    archiver_patients_termines()
    for paiement in paiements:
        annuler_paiement(paiement, "Essai fictif", utilisateur)
    archiver_patients_termines()
    p = termine.patient
    p.refresh_from_db()
    assert not p.est_archive and p.desarchive_le is None  # défait tout seul
    _payer(termine.acte)
    archiver_patients_termines()
    p.refresh_from_db()
    assert p.est_archive
    p.desarchiver()
    assert est_termine(p) and archiver_patients_termines() == 0
    Acte.objects.filter(pk=termine.acte.pk).update(cree_le=p.desarchive_le + timedelta(days=1))
    assert archiver_patients_termines() == 1


def test_nouvelle_visite_demandee_pas_d_archivage(termine):
    from apps.actes.models import Demande

    Bilan.objects.filter(pk=termine.bilan.pk).update(statut="envoye")
    _payer(termine.acte)
    Demande.objects.create(patient=termine.patient, lieu=termine.patient.lieu_de_vie,
                           date=date(2026, 4, 1))
    assert archiver_patients_termines() == 0


def test_d156_logo_banque_et_signature_sur_la_facture(connecte, papier, utilisateur):  # noqa: F811
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.facturation.models import ParametresFacturation

    url = reverse("facturation:logo")
    connecte.post(url, {"image": SimpleUploadedFile("logo.png", b"pas une image")})
    assert ParametresFacturation.charger().logo_id is None
    connecte.post(url, {"image": SimpleUploadedFile("logo.jpg", _photo())})
    connecte.post(reverse("bilans:signature"), {"image": SimpleUploadedFile("s.jpg", _photo())})
    ParametresFacturation.objects.update(banque="Banque Fictive")
    assert "Logo enregistré" in connecte.get(
        reverse("facturation:parametres")).content.decode()
    [f] = etablissements.preparer_brouillons_etablissement(
        papier.visite.lieu, papier.date.replace(day=1), papier.date)
    html = services.rendre_html(f)
    assert html.count("data:image/jpeg") == 2 and "Banque Fictive –" in html
    assert "Période" not in html  # facture par patient : la date de l'acte suffit
    connecte.post(url, {"action": "enlever"})
    assert services.rendre_html(f).count("data:image/jpeg") == 1


def test_d157_service_facultatif_repris_sur_la_facture(connecte, papier):  # noqa: F811
    from apps.referentiels.models import Patient

    lieu = papier.visite.lieu
    page = connecte.get(reverse("referentiels:lieu", args=[lieu.pk])).content.decode()
    assert "Service (facultatif)" in page
    url = reverse("referentiels:creer_patient")
    base = {"prenom": "Essai", "lieu_de_vie": lieu.pk}
    connecte.post(url, {**base, "nom": "Avecservice", "service": "1M2"})
    connecte.post(url, {**base, "nom": "Sansservice"})
    assert Patient.objects.get(nom__iexact="Avecservice").service == "1M2"
    assert Patient.objects.get(nom__iexact="Sansservice").service == ""
    patient = papier.patient
    patient.service = "1M2"
    patient.save()
    [f] = etablissements.preparer_brouillons_etablissement(
        lieu, papier.date.replace(day=1), papier.date)
    assert f"{patient.reference} 1M2" in services.rendre_html(f)
    assert "1M2" in connecte.get(reverse("referentiels:lieu", args=[lieu.pk])).content.decode()


def test_d158_distance_corrigee_recalcule_les_actes_non_factures(papier, utilisateur, generateurs):  # noqa: F811
    from decimal import Decimal as D

    lieu = papier.visite.lieu
    lieu.km_aller_retour = D("46")
    lieu.save()
    papier.refresh_from_db()
    assert papier.indemnite_kilometrique == D("15.96")  # 42 km
    lieu.km_aller_retour = D("50")
    lieu.save()
    papier.refresh_from_db()
    assert papier.indemnite_kilometrique == D("17.48")  # 46 km
    assert Creance.objects.get(acte=papier).montant == papier.part_etablissement
    [f] = etablissements.preparer_brouillons_etablissement(
        lieu, papier.date.replace(day=1), papier.date)
    f = services.emettre(f, utilisateur, generer_pdf=generateurs)
    lieu.km_aller_retour = D("60")
    lieu.save()
    papier.refresh_from_db()
    assert papier.indemnite_kilometrique == D("17.48")  # facturé : figé


def test_d157_service_depuis_une_demande_de_bilan(connecte, papier):  # noqa: F811
    from apps.referentiels.models import Patient

    lieu = papier.visite.lieu
    url = reverse("actes:nouvelle_demande") + f"?lieu={lieu.pk}"
    assert "Service (facultatif)" in connecte.get(url).content.decode()
    connecte.post(url, {"lieu": lieu.pk, "patient": "nouveau", "patient_nom": "Demandé",
                        "patient_prenom": "Essai", "patient_service": "2B",
                        "date": "2026-04-01", "canal": "telephone"})
    assert Patient.objects.get(prenom="Essai").service == "2B"
