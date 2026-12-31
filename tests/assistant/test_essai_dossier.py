"""Commande `assistant_essai_dossier` (décision D131 du 23/11/2026) : essai de lecture
d'ordonnances par le modèle payant sur un dossier désigné par l'utilisateur.

Images FICTIVES fabriquées par le test dans un dossier temporaire, faux client
(`apps.assistant.essais`) : aucun réseau, aucun appel payant, aucune clé lue. Le nom témoin
« ZZNOMSECRET » est placé dans un nom de fichier, dans un nom de sous-dossier et dans la
réponse du faux client : il ne doit apparaître ni à l'écran, ni dans les journaux, ni dans
le journal d'audit, mais bien dans le fichier HTML de l'utilisateur.
"""
import hashlib
import logging
import re
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.assistant import essais, images
from apps.assistant.management.commands import assistant_essai_dossier as commande
from apps.assistant.management.commands.assistant_essai_payant import image_fictive
from apps.assistant.models import ConsommationIA, DemandeIA, ParametresIA, Proposition
from apps.documents.models import Document
from apps.ordonnances import ia
from apps.ordonnances.models import Ordonnance
from apps.referentiels.models import Contact, Patient
from apps.socle.models import Journal
from connecteurs.ia import (
    ErreurIADefinitive,
    IAInjoignable,
    ImageIA,
    ReponseIA,
    ReponseIAInvalide,
)

pytestmark = pytest.mark.django_db

SECRET = "ZZNOMSECRET"
DOSSIER_SECRET = "ZZDOSSIERSECRET"
CODE = commande.COMPETENCE_ESSAI
JPEG_FICTIF = b"\xff\xd8\xff\xe0" + b"jpeg fictif " * 20
PDF_FICTIF = b"%PDF-1.4\n% ordonnance fictive\n%%EOF\n"


@pytest.fixture(autouse=True)
def reductions():
    """Réduction d'image remplacée (aucun navigateur lancé) ; garde le côté demandé."""
    cotes = []

    def reduire(contenu, type_mime, cote_max):
        cotes.append(cote_max)
        return ImageIA(contenu, type_mime)

    with images.reducteur_impose(reduire):
        yield cotes


@pytest.fixture
def source(tmp_path):
    """Dossier d'ordonnances FICTIVES : 3 photos, 1 PDF, 1 texte."""
    racine = tmp_path / "ordonnances-fictives"
    (racine / DOSSIER_SECRET).mkdir(parents=True)
    (racine / "a-ordonnance.png").write_bytes(image_fictive(("ORDONNANCE FICTIVE",)))
    (racine / "b-ordonnance.jpg").write_bytes(JPEG_FICTIF)
    (racine / DOSSIER_SECRET / f"{SECRET}.png").write_bytes(image_fictive(("PATIENT FICTIF",)))
    (racine / "c-ordonnance.pdf").write_bytes(PDF_FICTIF)
    (racine / "notes.txt").write_text("note fictive", encoding="utf-8")
    return racine


@pytest.fixture
def sortie(tmp_path):
    return tmp_path / "resultats"


def lecture(**valeurs) -> dict:
    base = {nom: None for nom in ia.CHAMPS_TEXTE}
    base.update(signature_presente=True, mention_a_domicile=False, zone_ald="pas_de_zone",
                lisible=True)
    base.update(valeurs)
    return base


def reponse_payante(donnees: dict, entree=1000, sortie=50) -> ReponseIA:
    return ReponseIA(texte="{}", donnees=donnees, duree_ms=5, jetons_entree=entree,
                     jetons_sortie=sortie, modele="modele-fictif", simule=False, payant=True)


def empreintes(dossier: Path) -> dict:
    """Chemin relatif → (empreinte, taille, date de modification)."""
    etat = {}
    for chemin in sorted(dossier.rglob("*")):
        statistiques = chemin.stat()
        empreinte = hashlib.sha256(chemin.read_bytes()).hexdigest() if chemin.is_file() else ""
        etat[chemin.relative_to(dossier).as_posix()] = (empreinte, statistiques.st_size,
                                                         statistiques.st_mtime_ns)
    return etat


def objets_metier() -> dict:
    return {modele.__name__: modele.objects.count()
            for modele in (Patient, Contact, Ordonnance, Document, DemandeIA, Proposition)}


def lancer(source, sortie, *options) -> str:
    texte = StringIO()
    call_command("assistant_essai_dossier", str(source), "--sortie", str(sortie), *options,
                 stdout=texte)
    return texte.getvalue()


def fichier_html(sortie: Path) -> Path:
    produits = list(sortie.glob("essai-ordonnances-*.html"))
    assert len(produits) == 1, produits
    assert re.fullmatch(r"essai-ordonnances-\d{8}-\d{6}\.html", produits[0].name)
    return produits[0]


# --- Sans --reel : rien n'est envoyé ------------------------------------------------------------


def test_sans_reel_aucun_appel_et_des_compteurs(source, sortie):
    avant = empreintes(source)
    with essais.reponses_simulees({CODE: lecture(patient_nom=SECRET)}) as client:
        texte = lancer(source, sortie)
    assert client.requetes == []
    assert "Rien n'a été envoyé" in texte
    assert "Fichiers vus : 5" in texte and "Photos (PNG, JPEG, WebP) : 3" in texte
    assert "Non lus (pas une image) : 2, dont PDF : 1" in texte
    assert "Seraient envoyés au modèle payant : 3" in texte and "Coût estimé" in texte
    assert SECRET not in texte and DOSSIER_SECRET not in texte and str(source) not in texte
    assert not sortie.exists()  # rien n'est écrit sans --reel
    assert empreintes(source) == avant
    assert not Journal.objects.filter(action="ia_essai_dossier").exists()


# --- Avec --reel -----------------------------------------------------------------------------------


def test_reel_lecture_seule_compteurs_et_fichier_html(source, sortie, caplog, settings,
                                                      reductions):
    caplog.set_level(logging.DEBUG)
    avant = empreintes(source)
    documents = settings.DOCUMENTS_DIR
    documents_avant = sorted(documents.rglob("*")) if documents.exists() else []
    objets_avant = objets_metier()
    reglages_avant = ParametresIA.objects.count()
    donnees = lecture(patient_nom=SECRET, patient_prenom="Fictif", medecin_nom="EXEMPLE",
                      date_ordonnance="12 mars 2026", rpps="10000000000",
                      texte_prescription="Bilan orthophonique fictif")
    with essais.reponses_simulees({CODE: lambda requete: reponse_payante(donnees)}) as client:
        texte = lancer(source, sortie, "--reel")

    # Même question que la compétence « Lire l'ordonnance ».
    assert len(client.requetes) == 3
    for requete in client.requetes:
        assert requete.systeme == ia.CONSIGNE and requete.utilisateur == ia.QUESTION
        assert requete.schema == ia.SCHEMA and requete.max_jetons == ia.MAX_JETONS
        assert len(requete.images) == 1 and requete.competence == CODE
    assert reductions == [ia.COTE_IMAGE] * 3
    assert [r.images[0].type_mime for r in client.requetes] == ["image/png", "image/jpeg",
                                                                 "image/png"]  # ordre stable

    # À l'écran : des compteurs seulement.
    assert "Fichiers vus : 5" in texte and "Envoyés au modèle payant : 3" in texte
    assert "Lus avec succès : 3" in texte and "Réponses invalides : 0" in texte
    assert "Non lus (pas une image) : 2, dont PDF : 1" in texte
    assert "Nom du patient : trouvé 3 sur 3, vide 0" in texte
    assert "Signature présente : oui 3 sur 3, non 0" in texte
    assert "date comprise par le logiciel : 3" in texte and "numéro à 11 chiffres : 3" in texte
    assert "Jetons lus : 3 000 ; jetons écrits : 150" in texte and "Coût estimé" in texte
    for interdit in (SECRET, DOSSIER_SECRET, "EXEMPLE", "12 mars", "a-ordonnance", "Fictif",
                     "Bilan orthophonique fictif", str(source)):
        assert interdit not in texte, interdit
    chemin = fichier_html(sortie)
    assert f"Détail à relire : {chemin}" in texte

    # Journaux techniques et journal d'audit : rien de lu, aucun nom de fichier.
    assert SECRET not in caplog.text and DOSSIER_SECRET not in caplog.text
    assert str(source) not in caplog.text
    traces = list(Journal.objects.filter(action="ia_essai_dossier"))
    assert len(traces) == 1 and traces[0].detail["fichiers"] == 3
    for entree in Journal.objects.all():
        assert SECRET not in str(entree.detail) and str(source) not in str(entree.detail)

    # Consommation notée, sans contenu.
    consommations = list(ConsommationIA.objects.filter(competence=CODE))
    assert len(consommations) == 3 and sum(c.jetons_entree for c in consommations) == 3000

    # Le fichier de l'utilisateur : le détail, autonome.
    html = chemin.read_text(encoding="utf-8")
    assert f"{DOSSIER_SECRET}/{SECRET}.png" in html  # chemin relatif
    assert html.count(SECRET) >= 4  # nom du fichier et nom lu, pour chaque photo
    assert commande.AVERTISSEMENT in html and "data:image/png;base64," in html
    assert "Lus avec succès : 3" in html
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", html)
    assert "c-ordonnance.pdf" in html and "PDF : pas une image" in html
    assert 'value="juste"' in html and 'value="faux"' in html

    # Rien n'a changé dans le dossier source, rien n'est créé dans le logiciel.
    assert empreintes(source) == avant
    assert not any(p.suffix == ".html" for p in source.rglob("*"))
    assert (sorted(documents.rglob("*")) if documents.exists() else []) == documents_avant
    assert objets_metier() == objets_avant == {nom: 0 for nom in objets_avant}
    assert ParametresIA.objects.count() == reglages_avant


def test_limite(source, sortie):
    with essais.reponses_simulees({CODE: lecture()}) as client:
        texte = lancer(source, sortie, "--reel", "--limite", "2")
    assert len(client.requetes) == 2
    assert "Envoyés au modèle payant : 2" in texte
    assert "Photos au-delà de la limite (--limite 2) : 1" in texte
    assert "au-delà de la limite" in fichier_html(sortie).read_text(encoding="utf-8")


def test_limite_invalide(source, sortie):
    with pytest.raises(CommandError, match="--limite"):
        lancer(source, sortie, "--limite", "0")


def test_erreurs_ramenees_a_une_categorie(source, sortie, caplog):
    caplog.set_level(logging.DEBUG)
    erreurs = iter([IAInjoignable(f"{SECRET} réseau"), ReponseIAInvalide(f"{SECRET} invalide"),
                    ErreurIADefinitive(f"{SECRET} refus")])

    def repondre(requete):
        raise next(erreurs)

    with essais.reponses_simulees({CODE: repondre}):
        texte = lancer(source, sortie, "--reel")
    assert "Lus avec succès : 0" in texte
    assert "Erreurs réseau ou délai dépassé : 1" in texte
    assert "Réponses invalides : 1" in texte
    assert "Refusés par le modèle ou par le compte : 1" in texte
    assert SECRET not in texte and SECRET not in caplog.text
    html = fichier_html(sortie).read_text(encoding="utf-8")
    assert "réponse invalide" in html and f"{SECRET} invalide" not in html


def test_erreur_inattendue_sans_message(source, sortie, caplog):
    caplog.set_level(logging.DEBUG)

    def repondre(requete):
        raise ValueError(SECRET)

    with essais.reponses_simulees({CODE: repondre}):
        texte = lancer(source, sortie, "--reel")
    assert "Autres erreurs : 3" in texte
    assert SECRET not in texte and SECRET not in caplog.text


def test_arret_apres_trois_erreurs_reseau(tmp_path, sortie):
    dossier = tmp_path / "photos-fictives"
    dossier.mkdir()
    for rang in range(5):
        (dossier / f"photo-{rang}.png").write_bytes(image_fictive(("ORDONNANCE FICTIVE",)))

    def repondre(requete):
        raise IAInjoignable("coupure fictive")

    with essais.reponses_simulees({CODE: repondre}) as client:
        texte = lancer(dossier, sortie, "--reel")
    assert len(client.requetes) == 3
    assert "arrêté après 3 erreurs réseau" in texte


def test_interruption_ecrit_le_fichier(source, sortie):
    appels = []

    def repondre(requete):
        appels.append(requete)
        if len(appels) == 2:
            raise KeyboardInterrupt
        return lecture(patient_nom=SECRET)

    with essais.reponses_simulees({CODE: repondre}):
        texte = lancer(source, sortie, "--reel")
    assert "interrompu" in texte and "Lus avec succès : 1" in texte
    assert SECRET not in texte
    html = fichier_html(sortie).read_text(encoding="utf-8")
    assert "a-ordonnance.png" in html and SECRET in html
    assert Journal.objects.get(action="ia_essai_dossier").detail["interrompu"] is True


# --- Dossiers refusés ---------------------------------------------------------------------------


@pytest.mark.parametrize("cas", ["projet", "donnees", "source", "onedrive", "google",
                                 "dropbox"])
def test_dossiers_de_sortie_refuses(cas, source, tmp_path, settings):
    sorties = {
        "projet": Path(settings.BASE_DIR) / "zz-essai-sortie-fictive",
        "donnees": Path(settings.DATA_DIR) / "zz-essai-sortie-fictive",
        "source": source / "resultats",
        "onedrive": tmp_path / "OneDrive" / "Bureau",
        "google": tmp_path / "Mon Drive" / "essais",
        "dropbox": tmp_path / "Dropbox" / "essais",
    }
    refusee = sorties[cas]
    with essais.reponses_simulees({CODE: lecture()}) as client:
        with pytest.raises(CommandError, match="Essai refusé"):
            lancer(source, refusee, "--reel")
    assert client.requetes == []
    assert not refusee.exists()


def test_sans_reel_le_refus_est_annonce(source, tmp_path):
    texte = lancer(source, tmp_path / "OneDrive" / "Bureau")
    assert "avec --reel l'essai serait refusé" in texte and "synchronisé" in texte


def test_dossier_source_dans_le_projet_refuse(settings, sortie):
    with essais.reponses_simulees({CODE: lecture()}) as client:
        for options in ((), ("--reel",)):
            with pytest.raises(CommandError, match="à l'intérieur du projet"):
                lancer(Path(settings.BASE_DIR) / "docs", sortie, *options)
    assert client.requetes == []


def test_dossier_source_introuvable(tmp_path, sortie):
    with pytest.raises(CommandError, match="introuvable"):
        lancer(tmp_path / "absent", sortie)


# --- Garde-fous ----------------------------------------------------------------------------------


def test_envoi_reel_interdit_en_test(source, sortie):
    with pytest.raises(CommandError, match="interdit"):
        lancer(source, sortie, "--reel")
    assert not sortie.exists()
    assert not ConsommationIA.objects.exists()


def test_la_competence_et_la_commande_partagent_la_question(reductions):
    contenu = image_fictive(("ORDONNANCE FICTIVE",))
    requete = ia.requete_lecture(contenu, "image/png")
    assert (requete.systeme, requete.utilisateur, requete.schema, requete.max_jetons) == (
        ia.CONSIGNE, ia.QUESTION, ia.SCHEMA, ia.MAX_JETONS)
    assert requete.images[0].contenu == contenu and reductions == [ia.COTE_IMAGE]
    assert ia.type_image_des_octets(contenu[:16]) == "image/png"
    assert ia.type_image_des_octets(PDF_FICTIF[:16]) is None


def test_raisonnement_applique_comme_dans_la_file(source, sortie):
    essais.allumer(raisonnement=True)
    with essais.reponses_simulees({CODE: lecture()}) as client:
        lancer(source, sortie, "--reel", "--limite", "1")
    requete = client.requetes[0]
    from apps.assistant import services

    assert requete.raisonnement is True
    assert requete.max_jetons == ia.MAX_JETONS + services.RESERVE_RAISONNEMENT
