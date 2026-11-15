"""Écrans du lot 4 « Relances » et revue hebdomadaire (brief §1, §3, §6.6 « Revue
hebdomadaire », §6.7, §7 Calendrier et Règles de relance, §12 lot 4) — données fictives,
faux générateur de PDF, envois en simulation, horloge simulée."""
import io
import re
import zipfile
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.documents.models import Envoi, StatutEnvoi
from apps.facturation.models import StatutCreance
from apps.referentiels.models import ContactPatient, RoleContact
from apps.relances import urls as urls_relances
from apps.relances import views as vues_relances
from apps.relances.models import (
    DecisionFinale,
    ParametresRelances,
    Relance,
    StatutRelance,
    SuiviRecouvrement,
)
from apps.socle import taches
from apps.socle.models import Tache
from connecteurs import registre

from .conftest import NOTE_CLINIQUE, D, creance_payeur, ofx, releve_neutre

pytestmark = pytest.mark.django_db

CONFIRME = {"confirmation": "on"}


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    """L'horloge saute des semaines : la session ne se verrouille pas pour autant."""
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture(autouse=True)
def generateur(settings, pdf_relances):
    settings.RELANCES_GENERATEUR_PDF = pdf_relances
    return pdf_relances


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


def _boite():
    dossier = registre.dossier_boite_envoi()
    return sorted(p.name for p in dossier.glob("*")) if dossier.exists() else []


def _importer(client, contenu: str, nom="releve.ofx"):
    return client.post(reverse("paiements:importer_releve"),
                       {"fichier": SimpleUploadedFile(nom, contenu.encode("utf-8"))})


def _releve_par_ecran(client, horloge, fitid):
    jour = horloge.instant.date()
    reponse = _importer(client, ofx([(jour, "1.23", "VIR SANS RAPPORT", fitid)]),
                        nom=f"releve-{fitid}.ofx")
    assert reponse.status_code == 302, reponse.content.decode()[:500]


def _aidant(facture, creer_contact):
    contact = creer_contact()
    ContactPatient.objects.create(patient=facture.patient, contact=contact, role=RoleContact.AIDANT)
    return contact


# --- Session et URL ---------------------------------------------------------------------


def test_toutes_les_pages_exigent_une_session(client, utilisateur, facture):
    adresses = [
        ("get", reverse("relances:revue")),
        ("post", reverse("relances:forcer")),
        ("post", reverse("relances:preparer")),
        ("post", reverse("relances:valider_lot")),
        ("post", reverse("relances:annuler", args=[1])),
        ("get", reverse("relances:document", args=[1, 1])),
        ("get", reverse("relances:mise_en_demeure", args=[1])),
        ("post", reverse("relances:valider_mise_en_demeure", args=[1])),
        ("post", reverse("relances:avis_reception", args=[1])),
        ("post", reverse("relances:preparer_mise_en_demeure", args=[facture.pk])),
        ("post", reverse("relances:contester", args=[facture.pk])),
        ("post", reverse("relances:lever_contestation", args=[facture.pk])),
        ("post", reverse("relances:decider", args=[facture.pk])),
        ("post", reverse("relances:arreter", args=[facture.pk])),
        ("post", reverse("relances:reprendre", args=[facture.pk])),
        ("post", reverse("relances:exporter_dossier", args=[facture.pk])),
        ("post", reverse("relances:appel_fait", args=[1])),
        # Déclaration de créance à la succession (décision du 14/11/2026).
        ("post", reverse("relances:preparer_declaration", args=[facture.patient_id])),
        ("get", reverse("relances:declaration", args=[1])),
        ("post", reverse("relances:valider_declaration", args=[1])),
        ("post", reverse("relances:annuler_declaration", args=[1])),
        ("get", reverse("relances:document_declaration", args=[1, 1])),
        # Réponse du notaire et courrier de la déclaration (décision D91 du 15/11/2026).
        ("post", reverse("relances:noter_reponse_notaire", args=[1])),
        ("post", reverse("relances:preparer_courrier_declaration", args=[1])),
        ("post", reverse("relances:valider_courrier_declaration", args=[1])),
        ("post", reverse("relances:annuler_courrier_declaration", args=[1])),
        ("post", reverse("relances:calendrier_notaire")),
        ("get", reverse("relances:parametres")),
        ("post", reverse("relances:calendrier")),
        ("post", reverse("relances:reglages")),
    ]
    assert len(adresses) == len(urls_relances.urlpatterns)
    for methode, url in adresses:
        donnees = {**CONFIRME, "motif": "fictif", "decision": "abandon"} if methode == "post" else {}
        reponse = getattr(client, methode)(url, donnees)
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    assert not SuiviRecouvrement.objects.exists() and not Relance.objects.exists()


def test_aucune_url_de_suppression():
    for motif in urls_relances.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


def test_pages_sans_ressource_externe_ni_note_de_seance(connecte, facture, horloge, utilisateur):
    horloge.jour(31)
    releve_neutre(utilisateur, horloge, "R0")
    for url in [f"{reverse('relances:revue')}?etape={n}" for n in range(1, 6)] + [
            reverse("relances:parametres"), reverse("relances:forcer"),
            reverse("relances:contester", args=[facture.pk]),
            reverse("relances:decider", args=[facture.pk])]:
        page = _page(connecte, url)
        assert "css/paiements.css" in page, url
        assert "http://" not in page and "https://" not in page, url
        assert "supprimer" not in page.lower(), url
        assert NOTE_CLINIQUE not in page, url


# --- Règle 1 : l'étape 4 attend le relevé de la semaine -----------------------------------


def test_etape_4_verrouillee_sans_releve_puis_forcee(connecte, facture, horloge):
    horloge.jour(31)
    page = _revue(connecte, 4)
    assert "Étape verrouillée" in page and "un virement de la semaine annule la relance" in page
    assert "relances_a_preparer" not in page
    assert "Continuer sans relevé" in page
    # Rien ne se prépare tant que l'étape est verrouillée.
    reponse = connecte.post(reverse("relances:preparer"),
                            {"relances_a_preparer": f"{facture.pk}:relance_1"})
    assert reponse.status_code == 302 and not Relance.objects.exists()
    # « Continuer sans relevé » exige sa confirmation.
    assert connecte.post(reverse("relances:forcer"), {}).status_code == 422
    assert "relances_a_preparer" not in _revue(connecte, 4)
    assert connecte.post(reverse("relances:forcer"), CONFIRME).status_code == 302
    page = _revue(connecte, 4)
    assert "sans relevé de la semaine" in page
    assert f'value="{facture.pk}:relance_1"' in page


def test_revue_met_en_avant_l_etape_suivante(connecte, facture, horloge):
    horloge.jour(31)
    page = _page(connecte, reverse("relances:revue"))
    # Sans relevé, l'étape 1 est la suivante et c'est elle qui s'affiche.
    etapes = re.findall(r'<li class="etape-revue([^"]*)">', page)
    assert len(etapes) == 5 and "etape-suivante" in etapes[0]
    assert "1. Importer le relevé bancaire" in page
    assert "Revue à faire" in page
    assert Tache.objects.filter(type=Tache.Type.REVUE_HEBDOMADAIRE, statut="a_faire").count() == 1


# --- Relances 1 : destinataires cochés, aperçu, validation par lot ---------------------------


def test_relance_1_proposee_apres_import_payeur_coche(connecte, facture, horloge, creer_contact):
    aidant = _aidant(facture, creer_contact)
    payeur = facture.destinataire
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    zone = _section(_revue(connecte, 4), "a-preparer")
    assert facture.numero in zone and facture.patient.reference in zone
    assert "Relance 1" in zone and "1 jour de retard" in zone and "35,35" in zone
    assert re.search(rf'name="dest_{facture.pk}" value="{payeur.pk}" checked', zone)
    assert re.search(rf'name="dest_{facture.pk}" value="{aidant.pk}" >', zone)  # non coché
    assert f'name="canal_{facture.pk}_{payeur.pk}" value="email" checked' in zone
    assert not Relance.objects.exists()


def test_seuls_les_destinataires_coches_recoivent_apres_validation_du_lot(
        connecte, facture, horloge, creer_contact):
    aidant = _aidant(facture, creer_contact)
    payeur = facture.destinataire
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    avant = _boite()
    # Préparer : l'aidant seul, par e-mail. Rien ne part.
    reponse = connecte.post(reverse("relances:preparer"), {
        "relances_a_preparer": f"{facture.pk}:relance_1",
        f"dest_{facture.pk}": [str(aidant.pk)],
        f"canal_{facture.pk}_{aidant.pk}": ["email"],
    })
    assert reponse.status_code == 302
    relance = Relance.objects.get(facture=facture, etape="relance_1")
    assert relance.statut == StatutRelance.A_CONFIRMER
    assert list(relance.destinataires.all()) == [aidant]
    assert [e.statut for e in relance.envois.all()] == [StatutEnvoi.A_CONFIRMER]
    assert _boite() == avant

    # Aperçu de chaque message avant validation.
    zone = _section(_revue(connecte, 4), "a-valider")
    assert "SIMULATION" in zone and facture.reference_paiement in zone
    assert aidant.email in zone and payeur.email not in zone
    assert f'name="relances" value="{relance.pk}" checked' in zone
    assert "Valider le lot" in zone

    # Sans la case de confirmation : 422, rien ne part.
    reponse = connecte.post(reverse("relances:valider_lot"), {"relances": [relance.pk]})
    assert reponse.status_code == 422
    assert "Cochez la case de confirmation" in reponse.content.decode()
    assert _boite() == avant
    assert relance.envois.get().statut == StatutEnvoi.A_CONFIRMER

    reponse = connecte.post(reverse("relances:valider_lot"), {"relances": [relance.pk], **CONFIRME},
                            follow=True)
    assert "1 relance(s) envoyée(s) (simulation" in reponse.content.decode()
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ENVOYEE
    envois = Envoi.objects.filter(relances=relance)
    assert [e.destinataire for e in envois] == [aidant]
    assert all(e.statut == StatutEnvoi.ENVOYE and e.simule for e in envois)
    assert not Envoi.objects.filter(relances__isnull=False, destinataire=payeur).exists()
    assert len(_boite()) == len(avant) + 1
    # Envoyée, elle n'est plus proposée.
    page = _revue(connecte, 4)
    assert f'value="{facture.pk}:relance_1"' not in page
    assert "Aucune relance préparée." in page


def test_annuler_une_relance_preparee(connecte, facture, horloge):
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    connecte.post(reverse("relances:preparer"), {
        "relances_a_preparer": f"{facture.pk}:relance_1",
        f"dest_{facture.pk}": [str(facture.destinataire.pk)],
        f"canal_{facture.pk}_{facture.destinataire.pk}": ["email"],
    })
    relance = Relance.objects.get()
    assert connecte.post(reverse("relances:annuler", args=[relance.pk])).status_code == 302
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ANNULEE
    assert relance.envois.get().statut == StatutEnvoi.ANNULE
    assert f'value="{facture.pk}:relance_1"' in _revue(connecte, 4)  # de nouveau proposable


def test_preparer_sans_destinataire_ne_cree_rien(connecte, facture, horloge):
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    reponse = connecte.post(reverse("relances:preparer"),
                            {"relances_a_preparer": f"{facture.pk}:relance_1"}, follow=True)
    assert "aucun destinataire coché" in reponse.content.decode()
    assert not Relance.objects.exists()


# --- Mise en demeure : hors lot, case dédiée -------------------------------------------------


@pytest.fixture
def a_j75(facture, avancer_jusqua, horloge, utilisateur):
    assert avancer_jusqua(facture, "mise_en_demeure") == 75
    releve_neutre(utilisateur, horloge, "R75")
    return facture


def test_mise_en_demeure_hors_lot_avec_sa_propre_case(connecte, a_j75, generateur):
    facture = a_j75
    payeur = facture.destinataire
    page = _revue(connecte, 4)
    zone_med = _section(page, "mises-en-demeure")
    assert "Mise en demeure à préparer" in zone_med and facture.numero in zone_med
    assert "tarif Pingen en vigueur" in zone_med
    assert f'value="{facture.pk}:mise_en_demeure"' not in page  # jamais dans le lot

    reponse = connecte.post(reverse("relances:preparer_mise_en_demeure", args=[facture.pk]),
                            {"destinataire": payeur.pk})
    med = Relance.objects.get(facture=facture, etape="mise_en_demeure")
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("relances:mise_en_demeure", args=[med.pk])
    assert med.statut == StatutRelance.A_CONFIRMER and med.document_id
    avant = _boite()

    # La mise en demeure ne fait pas partie du lot.
    zone_lot = _section(_revue(connecte, 4), "a-valider")
    assert f'name="relances" value="{med.pk}"' not in zone_lot
    reponse = connecte.post(reverse("relances:valider_lot"), {"relances": [med.pk], **CONFIRME},
                            follow=True)
    assert "validation explicite, hors lot" in reponse.content.decode()
    assert _boite() == avant

    # Aperçu de la lettre, puis case dédiée : sans elle, rien ne part.
    page = _page(connecte, reverse("relances:mise_en_demeure", args=[med.pk]))
    lettre = reverse("relances:document", args=[med.pk, med.document_id])
    assert lettre in page and "Envoyer la mise en demeure" in page and "SIMULATION" in page
    pdf = connecte.get(lettre)
    assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf"
    reponse = connecte.post(reverse("relances:valider_mise_en_demeure", args=[med.pk]), {})
    assert reponse.status_code == 422
    med.refresh_from_db()
    assert med.statut == StatutRelance.A_CONFIRMER
    assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in med.envois.all())
    assert _boite() == avant

    reponse = connecte.post(reverse("relances:valider_mise_en_demeure", args=[med.pk]), CONFIRME,
                            follow=True)
    med.refresh_from_db()
    assert med.statut == StatutRelance.ENVOYEE and med.numero_suivi
    assert med.numero_suivi in reponse.content.decode()

    # Avis de réception rattaché.
    reponse = connecte.post(reverse("relances:avis_reception", args=[med.pk]), {
        "fichier": SimpleUploadedFile("Avis de reception.pdf", b"%PDF-1.4 avis fictif")})
    assert reponse.status_code == 302
    med.refresh_from_db()
    assert med.avis_reception_id
    assert "Avis de réception rattaché" in _page(connecte, reverse("relances:mise_en_demeure",
                                                                    args=[med.pk]))


# --- Contestation, décision, dossier -----------------------------------------------------


def test_contestation_puis_abandon_et_export_du_dossier(connecte, facture, horloge, utilisateur):
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    assert connecte.post(reverse("relances:contester", args=[facture.pk]), {}).status_code == 422
    reponse = connecte.post(reverse("relances:contester", args=[facture.pk]),
                            {"motif": "Le payeur dit avoir déjà réglé"})
    assert reponse.status_code == 302
    assert SuiviRecouvrement.objects.get(facture=facture).contestee

    page = _revue(connecte, 4)
    zone = _section(page, "decisions")
    assert facture.numero in zone and "Relances en pause : le payeur conteste la facture" in zone
    assert "Lever la contestation" in zone
    assert f'value="{facture.pk}:relance_1"' not in page  # relance suspendue

    # Décision : motif et confirmation obligatoires.
    url = reverse("relances:decider", args=[facture.pk])
    assert connecte.post(url, {"decision": "abandon", **CONFIRME}).status_code == 422
    assert connecte.post(url, {"decision": "abandon", "motif": "Montant faible"}).status_code == 422
    assert not SuiviRecouvrement.objects.get(facture=facture).decision_finale
    reponse = connecte.post(url, {"decision": "abandon", "motif": "Montant faible", **CONFIRME})
    assert reponse.status_code == 302
    suivi = SuiviRecouvrement.objects.get(facture=facture)
    assert suivi.decision_finale == DecisionFinale.ABANDON
    assert creance_payeur(facture).statut == StatutCreance.ABANDONNEE

    reponse = connecte.post(reverse("relances:exporter_dossier", args=[facture.pk]))
    assert reponse.status_code == 200 and reponse["Content-Type"] == "application/zip"
    assert "attachment" in reponse["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(reponse.content)) as archive:
        noms = archive.namelist()
        assert "chronologie.txt" in noms and "preuves.csv" in noms
        for nom in noms:
            assert NOTE_CLINIQUE.encode() not in archive.read(nom)


def test_lever_la_contestation(connecte, facture, horloge, utilisateur):
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    connecte.post(reverse("relances:contester", args=[facture.pk]), {"motif": "Contestation fictive"})
    assert connecte.post(reverse("relances:lever_contestation", args=[facture.pk])).status_code == 302
    assert not SuiviRecouvrement.objects.get(facture=facture).contestee


# --- Tâches d'appel -----------------------------------------------------------------------------


def test_tache_d_appel_numero_en_gros_puis_fait(connecte, facture):
    tache = taches.ouvrir(Tache.Type.APPEL, f"Appeler le payeur de la facture {facture.numero}",
                          cle=f"relance:{facture.pk}:appel", objet=facture)
    tache.champs_saisis = {"contact": facture.destinataire.pk, "telephone": "06 00 00 00 01"}
    tache.save(update_fields=["champs_saisis"])
    page = _revue(connecte, 5)
    assert 'href="tel:0600000001"' in page and "06 00 00 00 01" in page
    assert facture.patient.reference in page
    reponse = connecte.post(reverse("relances:appel_fait", args=[tache.pk]),
                            {"note": "Paiement promis par virement"})
    assert reponse.status_code == 302
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    assert tache.champs_saisis["note"] == "Paiement promis par virement"
    assert "Aucune tâche d'appel ouverte." in _revue(connecte, 5)


def test_relance_3_ouvre_une_tache_d_appel_visible_a_l_etape_5(connecte, facture, horloge,
                                                                 avancer_jusqua, utilisateur):
    facture.destinataire.telephone_portable = "06 11 22 33 44"
    facture.destinataire.save()
    assert avancer_jusqua(facture, "relance_3") == 60
    releve_neutre(utilisateur, horloge, "R60")
    payeur = facture.destinataire
    connecte.post(reverse("relances:preparer"), {
        "relances_a_preparer": f"{facture.pk}:relance_3",
        f"dest_{facture.pk}": [str(payeur.pk)],
        f"canal_{facture.pk}_{payeur.pk}": ["courrier_simple"],
    })
    relance = Relance.objects.get(facture=facture, etape="relance_3")
    assert relance.tache_appel_id
    assert 'href="tel:0611223344"' in _revue(connecte, 5)


# --- Paramètres ----------------------------------------------------------------------------------


def _calendrier_post(**jours):
    donnees = {}
    for ligne in vues_relances.lignes_calendrier(ParametresRelances.charger().calendrier):
        code = ligne["code"]
        if ligne["actif"]:
            donnees[f"actif_{code}"] = "on"
        donnees[f"jour_{code}"] = str(jours.get(code, ligne["jour"]))
        donnees[f"canaux_{code}"] = ligne["canaux"]
        donnees[f"ton_{code}"] = ligne["ton"]
    return donnees


def test_parametres_calendrier_relu_apres_rechargement(connecte):
    page = _page(connecte, reverse("relances:parametres"))
    assert "Quand relancer" in page and 'name="jour_relance_1"' in page
    reponse = connecte.post(reverse("relances:calendrier"), _calendrier_post(relance_1=35))
    assert reponse.status_code == 302
    assert ParametresRelances.charger().calendrier[0]["jour"] == 35
    page = _page(connecte, reverse("relances:parametres"))
    assert re.search(r'name="jour_relance_1" id="jour-relance_1" value="35"', page)


def test_calendrier_invalide_refuse_en_422(connecte):
    avant = ParametresRelances.charger().calendrier
    reponse = connecte.post(reverse("relances:calendrier"), _calendrier_post(relance_2=20))
    assert reponse.status_code == 422
    assert "strictement croissants" in reponse.content.decode()
    assert ParametresRelances.charger().calendrier == avant


def test_parametres_en_ligne_relus_apres_rechargement(connecte):
    params = ParametresRelances.charger()
    url = reverse("socle:edition", args=["relances", "parametresrelances", params.pk,
                                         "delai_mise_en_demeure_jours"])
    assert connecte.post(url, {"delai_mise_en_demeure_jours": "21"}).status_code == 200
    page = _page(connecte, reverse("relances:parametres"))
    assert 'name="delai_mise_en_demeure_jours"' in page and 'value="21"' in page
    # Un modèle de message sans la référence est refusé.
    url = reverse("socle:edition", args=["relances", "parametresrelances", params.pk,
                                         "objet_relance_1"])
    assert connecte.post(url, {"objet_relance_1": "Rappel"}).status_code == 422
    assert "{reference}" in ParametresRelances.charger().objet_relance_1


# --- Revue terminée -------------------------------------------------------------------------------


def test_revue_terminee_quand_les_etapes_1_a_4_sont_traitees(connecte, facture, horloge):
    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31")
    from apps.paiements.models import LigneReleve

    ligne = LigneReleve.objects.get(identifiant_banque="R31")
    connecte.post(reverse("paiements:ignorer", args=[ligne.pk]), {"note": "sans rapport"})
    payeur = facture.destinataire
    connecte.post(reverse("relances:preparer"), {
        "relances_a_preparer": f"{facture.pk}:relance_1",
        f"dest_{facture.pk}": [str(payeur.pk)], f"canal_{facture.pk}_{payeur.pk}": ["email"],
    })
    relance = Relance.objects.get()
    assert "Revue à faire" in _revue(connecte, 4)
    connecte.post(reverse("relances:valider_lot"), {"relances": [relance.pk], **CONFIRME})
    page = _page(connecte, reverse("relances:revue"))
    assert "Revue terminée" in page
    assert Tache.objects.get(type=Tache.Type.REVUE_HEBDOMADAIRE).statut == Tache.Statut.FAITE


# --- Facture d'établissement : relancée auprès de l'établissement ----------------------------


def test_relance_d_une_facture_d_etablissement_par_les_ecrans(connecte, horloge, creer_acte,
                                                               utilisateur, faux_pdf, cabinet):
    from datetime import date

    from apps.facturation import etablissements as etab
    from apps.facturation import services as facturation
    from apps.referentiels.models import EntiteFacturation, Lieu, ModeFacturation, Patient, TypeLieu
    from apps.relances import services

    lieu = Lieu.objects.create(
        nom_affichage="Résidence des Essais", nom_simple="Essais", type=TypeLieu.EHPAD,
        code_postal="00000", ville="Villefictive", adresse_ligne1="2 avenue des Essais",
        email_facturation="compta-site@exemple.invalid",
        mode_facturation=ModeFacturation.ETABLISSEMENT_MENSUEL, km_aller_retour=D("30"))
    entite = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD des Essais",
                                              email_facturation="compta-ehpad@exemple.invalid")
    resident = Patient.objects.create(nom="ResidentEcran", prenom="Fictif",
                                      date_naissance=date(1935, 1, 1), lieu_de_vie=lieu,
                                      entite_facturation=entite)
    creer_acte(resident, date=date(2026, 2, 24), carte_vitale=False)
    (brouillon,) = etab.preparer_brouillons_etablissement(lieu, date(2026, 2, 1), date(2026, 2, 28))
    facture = facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    facture = facturation.envoyer(facture, facturation.preparer_envoi(facture), utilisateur)
    assert facture.est_etablissement and facture.patient_id is None

    horloge.jour(31)
    _releve_par_ecran(connecte, horloge, "R31E")
    zone = _section(_revue(connecte, 4), "a-preparer")
    assert "EHPAD des Essais" in zone and "compta-ehpad@exemple.invalid" in zone
    assert re.search(rf'name="dest_{facture.pk}" value="{services.ETABLISSEMENT}" checked', zone)
    assert f'name="canal_{facture.pk}_{services.ETABLISSEMENT}" value="email" checked' in zone

    connecte.post(reverse("relances:preparer"), {
        "relances_a_preparer": f"{facture.pk}:relance_1",
        f"dest_{facture.pk}": [services.ETABLISSEMENT],
        f"canal_{facture.pk}_{services.ETABLISSEMENT}": ["email"],
    })
    relance = Relance.objects.get(facture=facture)
    zone = _section(_revue(connecte, 4), "a-valider")
    assert "compta-ehpad@exemple.invalid" in zone and "EHPAD des Essais" in zone
    connecte.post(reverse("relances:valider_lot"), {"relances": [relance.pk], **CONFIRME})
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ENVOYEE
    (envoi,) = relance.envois.all()
    assert envoi.adresse == "compta-ehpad@exemple.invalid" and envoi.statut == StatutEnvoi.ENVOYE
    # Contestation et décision possibles aussi pour une facture d'établissement.
    assert _page(connecte, reverse("relances:contester", args=[facture.pk]))
