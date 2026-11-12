"""Confidentialité du compte rendu (brief §10) : aucun texte de rubrique, de conclusion ou de
commentaire, ni nom de patient, dans le journal d'audit, les journaux techniques ou les
libellés de tâches — données fictives."""
import json
import logging

import pytest
from django.urls import reverse

from apps.bilans import services
from apps.documents.models import CanalEnvoi
from apps.socle.edition import url_edition
from apps.socle.models import Journal, Tache
from tests.socle.conftest import MOT_DE_PASSE

pytestmark = pytest.mark.django_db

SECRETS = {
    "commentaire": "SECRET-COMMENTAIRE-fictif",
    "texte": "SECRET-ALIMENTATION-fictive",
    "precision": "SECRET-PRECISION-fictive",
    "autre": "SECRET-AUTRE-fictif",
    "conclusion": "SECRET-CONCLUSION-fictive",
    "projet": "SECRET-PROJET-fictif",
    "observations": "SECRET-OBSERVATIONS-fictives",
    "motif": "SECRET-MOTIF-fictif",
}


def test_aucun_texte_clinique_hors_du_compte_rendu(bilan, utilisateur, faux_pdf, client,
                                                   caplog, lieu):
    caplog.set_level(logging.DEBUG)
    utilisateur.set_password(MOT_DE_PASSE)
    utilisateur.save()
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    patient = bilan.acte.patient

    services.enregistrer_rubrique(bilan, "posture", {
        "choix": ["droite"], "commentaire": SECRETS["commentaire"]}, utilisateur)
    services.enregistrer_rubrique(bilan, "type_alimentation", SECRETS["texte"], utilisateur)
    services.enregistrer_rubrique(bilan, "defauts_retenus", {
        "choix": ["mastication"], "precisions": {"mastication": SECRETS["precision"]}},
        utilisateur)
    # Par les écrans : rubrique (HTMX) et données communes (édition en ligne du socle).
    reponse = client.post(reverse("bilans:rubrique", args=[bilan.pk, "mastication"]),
                          {"etat": "alteree", "choix": ["ralentie"], "autre": SECRETS["autre"]},
                          HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    for champ, cle in (("conclusion", "conclusion"), ("projet_therapeutique", "projet"),
                       ("observations_generales", "observations")):
        reponse = client.post(url_edition(bilan, champ),
                              {f"ed-bilans-bilan-{bilan.pk}-{champ}": SECRETS[cle],
                               champ: SECRETS[cle]}, HTTP_HX_REQUEST="true")
        assert reponse.status_code == 200, reponse.content[:500]
    bilan.refresh_from_db()
    assert bilan.conclusion == SECRETS["conclusion"]

    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert SECRETS["conclusion"] in faux_pdf.html[-1]  # bien dans le compte rendu
    services.generer_fiche(bilan, utilisateur, generer_pdf=faux_pdf)
    services.envoyer(bilan, services.preparer_envoi(bilan, CanalEnvoi.APICRYPT), utilisateur)
    services.rouvrir(bilan, SECRETS["motif"], utilisateur)

    interdits = [*SECRETS.values(), patient.nom, patient.prenom]
    for entree in Journal.objects.all():
        texte = f"{entree.action} {json.dumps(entree.detail, default=str)}"
        for interdit in interdits:
            assert interdit not in texte, (entree.action, interdit)
    for tache in Tache.objects.all():
        for interdit in interdits:
            assert interdit not in tache.libelle, interdit
    for enregistrement in caplog.records:
        message = enregistrement.getMessage()
        for interdit in interdits:
            assert interdit not in message, (enregistrement.name, interdit)


def test_message_d_envoi_sans_donnee_clinique(bilan, utilisateur, faux_pdf, remplir):
    remplir(bilan)
    bilan.conclusion = SECRETS["conclusion"]
    bilan.save()
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    for canal, confirme in ((CanalEnvoi.MSSANTE, False), (CanalEnvoi.EMAIL, True)):
        envoi = services.preparer_envoi(bilan, canal, email_non_securise_confirme=confirme)
        assert SECRETS["conclusion"] not in envoi.corps
        for texte in ("Commentaire fictif", "Texte fictif", "Précision fictive", "Autre fictif",
                      "Altérée"):
            assert texte not in envoi.corps and texte not in envoi.objet


def test_str_et_repr_sans_patient(bilan):
    patient = bilan.acte.patient
    for objet in (bilan, bilan.deglutition):
        for texte in (str(objet), repr(objet)):
            assert patient.nom not in texte and "SECRET" not in texte
