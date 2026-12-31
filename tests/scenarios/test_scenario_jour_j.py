"""Scénario de l'utilisateur après la réception d'une demande (décisions D75 et D88 du
15/11/2026), de bout en bout, sur des données entièrement fictives :

1. « 3 bilans à l'EHPAD X », patients non nommés (comme un message vocal reçu) ;
2. l'utilisateur choisit le jour et la demi-journée ; l'e-mail propose le passage et invite
   à envoyer les ordonnances en réponse ; aperçu, confirmation, envoi simulé ;
3. le jour J, l'accueil affiche « Aujourd'hui » ; « Ma journée » montre trois bilans vides ;
4. bilan 1 : patient saisi à la main sur place (l'assistant ne répond pas), le bilan s'ouvre ;
5. bilan 2 : ordonnance scannée, lue par l'assistant (réponse simulée), fiche du patient
   relue : ordonnance, acte et compte rendu rattachés ;
6. bilan 3 : carte Vitale notée avant le bilan, reportée sur l'acte ;
7. un 4e bilan ajouté en un geste, type de bilan et « premier bilan / renouvellement »
   obligatoires (D136).
"""
from __future__ import annotations

import html
import re
from datetime import date
from io import StringIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from apps.actes import demandes as dem
from apps.actes import lecture_bilan_vide as lecture
from apps.actes.models import NOM_A_IDENTIFIER, CanalDemande, Demande, Nomenclature, Visite
from apps.assistant import essais
from apps.assistant import services as assistant
from apps.assistant.images import reducteur_impose
from apps.assistant.models import DemandeIA
from apps.bilans.models import Bilan
from apps.documents.models import StatutEnvoi
from apps.ordonnances.ia import CHAMPS_TEXTE
from apps.ordonnances.models import Ordonnance
from apps.referentiels import fiches_proposees as fiches
from apps.referentiels.models import Lieu, ModeFacturation, Patient, TypeLieu
from connecteurs.ia import ImageIA
from tests.interface.outils import png_fictif

from .conftest import MOT_DE_PASSE

pytestmark = pytest.mark.django_db

DEMANDE = date(2026, 11, 16)    # lundi : le message est reçu
JOUR_J = date(2026, 11, 17)     # mardi : la visite, le matin
CODE_BILAN = "BILAN_OMF_ORALITE"


def _texte(reponse) -> str:
    return html.unescape(reponse.content.decode())


def _carte(page: str, cle: str) -> str:
    return re.search(rf'<article[^>]*id="carte-{cle}".*?</article>', page, re.S).group(0)


def test_de_la_demande_au_bilan_le_jour_j(client, utilisateur, horloge):
    call_command("charger_grille", stdout=StringIO())
    bilan = Nomenclature.objects.get(code=CODE_BILAN)
    ehpad = Lieu.objects.create(
        nom_affichage="EHPAD fictif Les Glycines", nom_simple="Glycines", type=TypeLieu.EHPAD,
        code_postal="00000", mode_facturation=ModeFacturation.ASSURANCE_MALADIE,
        km_aller_retour=30, email="accueil-glycines@exemple.invalid")
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)

    # 1. Trois bilans demandés, patients non nommés.
    horloge.le(DEMANDE)
    demandes = [dem.creer_demande(date=DEMANDE, canal=CanalDemande.REPONDEUR,
                                  nom_patient_libre=f"{NOM_A_IDENTIFIER} ({n} sur 3)",
                                  lieu=ehpad, nomenclature_prevue=bilan)
                for n in (1, 2, 3)]

    # 2. Jour et demi-journée choisis ; proposition de passage envoyée (simulation).
    reponse = client.post(reverse("actes:planifier"), {
        "lieu": ehpad.pk, "date": JOUR_J.isoformat(), "demi_journee": "matin",
        "demandes": [d.pk for d in demandes]})
    visite = Visite.objects.get()
    assert visite.date == JOUR_J and visite.demi_journee == "matin"
    assert reponse["Location"] == reverse("actes:annonce_visite", args=[visite.pk])
    page = _texte(client.get(reponse["Location"]))
    assert "le mardi 17 novembre 2026, dans la matinée" in page
    assert "Et 3 autres patients, dont merci de me donner les noms" in page
    assert "en réponse à ce message (photo ou PDF en pièce jointe)" in page
    client.post(reverse("actes:preparer_annonce", args=[visite.pk]), {"destinataire": "lieu"})
    envoi = dem.envois_annonce(visite).get()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER  # rien ne part sans confirmation
    client.post(reverse("actes:confirmer_annonce", args=[visite.pk, envoi.pk]))
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    assert envoi.objet.startswith("Proposition de passage")

    # 3. Le jour J : « Aujourd'hui » sur l'accueil, trois bilans vides dans « Ma journée ».
    horloge.le(JOUR_J, heure=7)
    client = Client()  # nouvelle journée : nouvelle session (la veille est verrouillée)
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    reponse = client.get("/")
    assert reponse.status_code == 200, reponse.get("Location")
    accueil = _texte(reponse)
    bloc = accueil.split('id="aujourdhui"', 1)[1].split("</section>", 1)[0]
    assert "EHPAD fictif Les Glycines" in bloc and "Matin · 3 bilans" in bloc
    page = _texte(client.get(reverse("actes:journee")))
    for rang, demande in enumerate(demandes, start=1):
        assert f">Bilan {rang}</h3>" in _carte(page, f"demande-{demande.pk}")

    # 4. Bilan 1 : patient saisi sur place, sans attendre l'assistant ; le bilan s'ouvre.
    premier = demandes[0]
    reponse = client.post(reverse("actes:journee_saisir", args=[premier.pk]),
                          {"nom": "Scenariette", "prenom": "Odile",
                           "date_naissance": "1937-05-04"})
    premier.refresh_from_db()
    assert premier.patient.reference == "SCENARIETTE Odile"
    assert reponse["Location"] == reverse("bilans:acte", args=[premier.acte_id])
    assert client.get(reponse["Location"]).status_code == 302  # vers le formulaire du bilan
    assert Bilan.objects.filter(acte=premier.acte).exists()

    # 5. Bilan 2 : ordonnance scannée ; le soir, l'assistant la lit ; fiche relue.
    second = demandes[1]
    essais.allumer()
    with reducteur_impose(lambda contenu, mime, cote: ImageIA(contenu, mime)):
        reponse = client.post(reverse("actes:journee_scanner", args=[second.pk]), {
            "fichier": SimpleUploadedFile("ordo.png", png_fictif(500, 400),
                                          content_type="image/png")})
        assert reponse.status_code == 302
        lu = {nom: None for nom in CHAMPS_TEXTE}
        lu.update(patient_nom="LECTURINE", patient_prenom="Rose", patient_naissance="12/06/1934",
                  medecin_nom="Alexis SCENARIOMED", signature_presente=True,
                  mention_a_domicile=True, zone_ald="pas_de_zone", lisible=True)
        with essais.reponses_simulees({lecture.CODE: lu}):
            assistant.traiter(DemandeIA.objects.get(competence=lecture.CODE))
    (fiche_patient,) = [p for p in fiches.ouvertes(objet=second)
                        if fiches.lire(p).role == "patient"]
    assistant.accepter(fiche_patient, utilisateur, {"geste": "creer", "valeurs": {
        "nom": "LECTURINE", "prenom": "Rose", "date_naissance": "1934-06-12",
        "lieu_de_vie": ehpad.pk}}, relue=True)
    second.refresh_from_db()
    patient = Patient.objects.get(nom="LECTURINE")
    ordonnance = Ordonnance.objects.get(patient=patient)
    assert second.patient == patient and second.ordonnance == ordonnance
    assert second.acte is not None and list(ordonnance.actes.all()) == [second.acte]
    assert Bilan.objects.filter(acte=second.acte).exists()
    assert fiches.ouvertes(objet=ordonnance).count() == 1  # le médecin, à relire

    # 6. Bilan 3 : carte Vitale notée avant le bilan, reportée sur l'acte.
    troisieme = demandes[2]
    client.post(reverse("actes:journee_vitale", args=[troisieme.pk]), {"valeur": "1"})
    client.post(reverse("actes:journee_saisir", args=[troisieme.pk]),
                {"nom": "Troisiemon", "prenom": "Paul"})
    troisieme.refresh_from_db()
    assert troisieme.acte.carte_vitale is True

    # 7. Un quatrième bilan, ajouté en un geste ; le type est demandé à chaque fois, et
    # « premier bilan » ou « renouvellement » aussi (D136).
    client.post(reverse("actes:journee_ajouter_bilan", args=[visite.pk]))
    assert Demande.objects.count() == 3
    client.post(reverse("actes:journee_ajouter_bilan", args=[visite.pk]),
                {"nomenclature": bilan.pk})
    assert Demande.objects.count() == 3
    client.post(reverse("actes:journee_ajouter_bilan", args=[visite.pk]),
                {"nomenclature": bilan.pk, "type_bilan": "bilan_renouvellement"})
    quatrieme = Demande.objects.latest("pk")
    assert quatrieme.type_bilan_prevu == "bilan_renouvellement"
    page = _texte(client.get(reverse("actes:journee")))
    assert ">Bilan 1</h3>" in _carte(page, f"demande-{quatrieme.pk}")
    assert "4 bilans · 0 terminé · 3 en cours" in page
    assert "Bilan fait" not in page
