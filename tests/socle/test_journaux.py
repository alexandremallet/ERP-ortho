"""Gestion des journaux (décision D78 du 15/11/2026) : journal technique sur disque,
consolidation mensuelle, archives de lignes, incidents, écran « Journal », rapport de
problème sans aucune donnée personnelle (brief §10).

Tout s'écrit dans un dossier temporaire (``tmp_path``) : jamais le dossier des données.
"""
from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import date

import pytest
from django.conf import settings as reglages
from django.http import Http404, HttpResponse
from django.urls import include, path

from apps.socle import entretien, horloge, journaux
from apps.socle.journal import tracer
from apps.socle.models import Incident, Journal

ICI = "tests.socle.test_journaux"
NOM = "Kwartzmann"
PRENOM = "Zorglubine"


# --- Vues d'essai (urlconf de ce module, marqueur `urls`) ------------------------------------

def vue_qui_plante(request):
    raise ValueError(f"donnée de {PRENOM} {NOM} : {request.GET.get('q', '')}")


def vue_introuvable(request):
    raise Http404(f"{NOM} introuvable")


def vue_reponse_500(request):
    return HttpResponse("", status=500)


urlpatterns = [
    path("essai-incident/", vue_qui_plante),
    path("essai-404/", vue_introuvable),
    path("essai-500/", vue_reponse_500),
    path("", include("config.urls")),
]


def fonction_entretien_qui_plante():
    raise KeyError(f"{PRENOM} {NOM}")


# --- Fixtures ---------------------------------------------------------------------------------

@pytest.fixture
def dossier(settings, tmp_path):
    """Dossier des journaux du test, et un gestionnaire de fichier branché sur la racine."""
    cible = tmp_path / "journaux"
    settings.JOURNAUX_DIR = cible
    gestionnaire = journaux.FichierJournalier(cible)
    racine = logging.getLogger()
    racine.addHandler(gestionnaire)
    yield cible
    racine.removeHandler(gestionnaire)


def _fichier_du_jour(dossier_journaux):
    return dossier_journaux / journaux.nom_fichier_du_jour(date.today())


# --- 1. Journal technique sur disque ----------------------------------------------------------

def test_le_journal_technique_s_ecrit_dans_un_fichier_par_jour(dossier):
    logging.getLogger("ortho.essai").info("essai id=%s", 42)
    try:
        raise ValueError(f"message avec {NOM}")
    except ValueError:
        logging.getLogger("ortho.essai").exception("échec id=%s", 43)
    texte = _fichier_du_jour(dossier).read_text(encoding="utf-8")
    lignes = [l for l in texte.splitlines() if "ortho.essai" in l]
    assert len(lignes) == 2
    assert lignes[0].endswith("INFO ortho.essai essai id=42")
    assert " ERROR ortho.essai échec id=43 | exception=ValueError pile=" in lignes[1]
    assert "test_journaux.py:" in lignes[1] and "dans test_le_journal" in lignes[1]
    # Jamais le message de l'exception, jamais la trace complète.
    assert NOM not in texte and "Traceback" not in texte


def test_les_requetes_de_django_sont_reecrites_sans_parametres(dossier):
    from django.test import RequestFactory

    requete = RequestFactory().get(f"/patients/12/Dupont-{NOM}.pdf?nom={NOM}")
    logging.getLogger("django.request").warning("Not Found: %s", requete.path,
                                                extra={"status_code": 404, "request": requete})
    texte = _fichier_du_jour(dossier).read_text(encoding="utf-8")
    assert "WARNING django.request réponse 404 chemin=/patients/12/*" in texte
    assert NOM not in texte


def test_dossier_non_inscriptible_rien_n_echoue(tmp_path):
    bloquant = tmp_path / "fichier"
    bloquant.write_text("x", encoding="utf-8")
    gestionnaire = journaux.FichierJournalier(bloquant / "journaux")
    enregistrement = logging.LogRecord("ortho.essai", logging.ERROR, __file__, 1, "x", (), None)
    gestionnaire.handle(enregistrement)  # aucune exception
    assert not (bloquant / "journaux").exists()


def test_le_reglage_branche_le_fichier_et_l_entretien():
    racine = logging.getLogger()
    fichiers = [g for g in racine.handlers if isinstance(g, journaux.FichierJournalier)]
    assert fichiers and fichiers[0].dossier == reglages.JOURNAUX_DIR
    for nom in journaux.LOGGERS_INCIDENTS:
        assert any(isinstance(g, journaux.GestionnaireIncidents)
                   for g in logging.getLogger(nom).handlers)
    fonctions = list(reglages.ENTRETIEN_FONCTIONS)
    assert "apps.socle.journaux.consolider_journaux" in fonctions
    assert fonctions[-1].endswith("sauvegarder_si_due")
    assert "apps.socle.middleware.IncidentsMiddleware" in reglages.MIDDLEWARE


# --- 2. Consolidation tous les 30 jours ------------------------------------------------------

def _journal(dossier_journaux, jour: str, texte: str | None = None):
    dossier_journaux.mkdir(parents=True, exist_ok=True)
    fichier = dossier_journaux / f"technique-{jour}.log"
    fichier.write_bytes((texte or f"2026 INFO ortho.essai ligne du {jour}\n").encode("utf-8"))
    return fichier


def _contenu(archive):
    with zipfile.ZipFile(archive) as zf:
        assert zf.testzip() is None
        return {n: zf.read(n).decode("utf-8") for n in zf.namelist()}


def test_consolidation_regroupe_par_mois_sans_rien_perdre(dossier):
    aujourd_hui = date(2026, 11, 15)
    for jour in ("2026-09-01", "2026-09-30", "2026-10-10", "2026-10-20", "2026-11-15"):
        _journal(dossier, jour)
    assert journaux.consolider_journaux(aujourd_hui=aujourd_hui, jours=30) == 3
    # Le gestionnaire branché par la fixture écrit le journal du jour RÉEL (celui de la
    # machine) dans le même dossier : on le met de côté, pour que le test ne dépende pas de
    # la date du jour.
    du_jour = journaux.nom_fichier_du_jour(date.today())
    restants = {f.name for f in dossier.glob("technique-*.log")} - {du_jour}
    assert restants == {"technique-2026-10-20.log", "technique-2026-11-15.log"} - {du_jour}
    septembre = _contenu(dossier / "archives" / "technique-2026-09.zip")
    assert septembre == {"technique-2026-09-01.log": "2026 INFO ortho.essai ligne du 2026-09-01\n",
                         "technique-2026-09-30.log": "2026 INFO ortho.essai ligne du 2026-09-30\n"}
    assert list(_contenu(dossier / "archives" / "technique-2026-10.zip")) == [
        "technique-2026-10-10.log"]
    # Idempotent.
    assert journaux.consolider_journaux(aujourd_hui=aujourd_hui, jours=30) == 0
    # Le journal d'un jour consolidé se relit toujours.
    assert "ligne du 2026-09-01" in journaux.lire_journal(date(2026, 9, 1))
    assert not list(dossier.rglob("*.tmp"))


def test_consolidation_complete_une_archive_existante(dossier):
    aujourd_hui = date(2026, 11, 15)
    _journal(dossier, "2026-09-01")
    journaux.consolider_journaux(aujourd_hui=aujourd_hui, jours=30)
    _journal(dossier, "2026-09-15")
    # Même nom, contenu différent : les deux versions sont gardées.
    _journal(dossier, "2026-09-01", "autre contenu\n")
    assert journaux.consolider_journaux(aujourd_hui=aujourd_hui, jours=30) == 2
    contenu = _contenu(dossier / "archives" / "technique-2026-09.zip")
    assert contenu == {"technique-2026-09-01.log": "2026 INFO ortho.essai ligne du 2026-09-01\n",
                       "technique-2026-09-15.log": "2026 INFO ortho.essai ligne du 2026-09-15\n",
                       "technique-2026-09-01-2.log": "autre contenu\n"}
    assert "autre contenu" in journaux.lire_journal(date(2026, 9, 1))


def test_passage_interrompu_le_fichier_deja_archive_est_retire_sans_doublon(dossier):
    aujourd_hui = date(2026, 11, 15)
    fichier = _journal(dossier, "2026-09-01")
    contenu = fichier.read_bytes()
    journaux.consolider_journaux(aujourd_hui=aujourd_hui, jours=30)
    fichier.write_bytes(contenu)  # retrait raté au passage précédent
    assert journaux.consolider_journaux(aujourd_hui=aujourd_hui, jours=30) == 1
    assert not fichier.exists()
    assert list(_contenu(dossier / "archives" / "technique-2026-09.zip")) == [fichier.name]


def test_archive_illisible_jamais_ecrasee_et_fichiers_gardes(dossier):
    (dossier / "archives").mkdir(parents=True)
    abimee = dossier / "archives" / "technique-2026-08.zip"
    abimee.write_bytes(b"pas une archive")
    fichier = _journal(dossier, "2026-08-05")
    assert journaux.consolider_journaux(aujourd_hui=date(2026, 11, 15), jours=30) == 0
    assert abimee.read_bytes() == b"pas une archive"
    assert fichier.exists()


def test_duree_parametree(dossier, settings):
    settings.JOURNAUX_CONSOLIDATION_JOURS = 60
    _journal(dossier, "2026-09-30")
    assert journaux.consolider_journaux(aujourd_hui=date(2026, 11, 15)) == 0
    settings.JOURNAUX_CONSOLIDATION_JOURS = 30
    assert journaux.consolider_journaux(aujourd_hui=date(2026, 11, 15)) == 1


def test_consolidation_sans_dossier():
    # Fonction d'entretien : hors transaction, et rien à faire sans journaux.
    assert journaux.consolider_journaux.entretien_sans_transaction is True


# --- 3. Archives de lignes pour les autres applications ---------------------------------------

def test_archiver_lignes_ajoute_sans_perdre(dossier):
    assert journaux.archiver_lignes("assistant", [{"id": 1, "texte": "é"}, {"id": 2}],
                                    mois=date(2026, 11, 3)) == 2
    assert journaux.archiver_lignes("assistant", [{"id": 3, "montant": __import__(
        "decimal").Decimal("1.50")}], mois="2026-11") == 1
    archive = dossier / "archives" / "assistant-2026-11.jsonl.zip"
    contenu = _contenu(archive)
    lignes = contenu["assistant-2026-11.jsonl"].splitlines()
    assert [json.loads(l) for l in lignes] == [{"id": 1, "texte": "é"}, {"id": 2},
                                               {"id": 3, "montant": "1.50"}]
    assert journaux.archiver_lignes("assistant", [], mois="2026-11") == 0
    assert not list(dossier.rglob("*.tmp"))


def test_archiver_lignes_refuse_sans_rien_ecrire(dossier):
    with pytest.raises(ValueError):
        journaux.archiver_lignes("../evasion", [{"a": 1}], mois="2026-11")
    with pytest.raises(ValueError):
        journaux.archiver_lignes("assistant", [{"a": 1}], mois="novembre")
    with pytest.raises(TypeError):
        journaux.archiver_lignes("assistant", [{"a": 1}, {"b": object()}], mois="2026-11")
    assert not (dossier / "archives").exists()
    (dossier / "archives").mkdir(parents=True)
    abimee = dossier / "archives" / "assistant-2026-11.jsonl.zip"
    abimee.write_bytes(b"abime")
    with pytest.raises(OSError):
        journaux.archiver_lignes("assistant", [{"a": 1}], mois="2026-11")
    assert abimee.read_bytes() == b"abime"


# --- 4. Incidents ------------------------------------------------------------------------------

@pytest.mark.django_db
def test_noter_incident_sans_message_ni_valeur():
    try:
        raise ValueError(f"{PRENOM} {NOM}")
    except ValueError as erreur:
        incident = journaux.noter_incident("entretien", erreur, chemin="apps.x.y")
        assert journaux.noter_incident("entretien", erreur) is None  # une seule fois
    assert incident.origine == "entretien" and incident.chemin == "apps.x.y"
    assert incident.type_exception == "ValueError" and not incident.vu
    assert "tests/socle/test_journaux.py:" in incident.pile
    assert "dans test_noter_incident_sans_message_ni_valeur" in incident.pile
    assert NOM not in incident.pile and PRENOM not in str(incident.__dict__)
    assert incident.version
    with pytest.raises(Exception):
        incident.delete()


def test_noter_incident_ne_leve_jamais_sans_base():
    assert journaux.noter_incident("page", RuntimeError("x")) is None


@pytest.mark.urls(ICI)
@pytest.mark.django_db
def test_une_page_en_erreur_laisse_un_incident_sans_masquer_l_erreur(connecte, dossier):
    with pytest.raises(ValueError):
        connecte.get(f"/essai-incident/?q={NOM}")
    connecte.raise_request_exception = False
    reponse = connecte.get(f"/essai-incident/?q={NOM}")
    assert reponse.status_code == 500
    incidents = list(Incident.objects.order_by("pk"))
    assert len(incidents) == 2
    incident = incidents[-1]
    assert (incident.origine, incident.chemin, incident.methode) == ("page", "/essai-incident/",
                                                                     "GET")
    assert incident.type_exception == "ValueError"
    assert "dans vue_qui_plante" in incident.pile
    for valeur in incident.__dict__.values():
        assert NOM not in str(valeur)
    # Refus prévus : pas d'incident ; réponse 500 sans exception : un incident sans type.
    assert connecte.get("/essai-404/").status_code == 404
    assert Incident.objects.count() == 2
    assert connecte.get("/essai-500/").status_code == 500
    sans_type = Incident.objects.order_by("pk").last()
    assert sans_type.chemin == "/essai-500/" and sans_type.type_exception == ""
    texte = _fichier_du_jour(dossier).read_text(encoding="utf-8")
    assert "réponse 500 chemin=/essai-incident/" in texte
    assert NOM not in texte and "Traceback" not in texte


@pytest.mark.django_db
def test_une_fonction_d_entretien_en_echec_laisse_un_incident():
    rapport = entretien.executer_tout([f"{ICI}.fonction_entretien_qui_plante"])
    assert not rapport.reussi
    incident = Incident.objects.get()
    assert incident.origine == "entretien"
    assert incident.chemin == f"{ICI}.fonction_entretien_qui_plante"
    assert incident.type_exception == "KeyError"
    assert "dans fonction_entretien_qui_plante" in incident.pile
    assert NOM not in incident.pile


@pytest.mark.django_db
def test_une_erreur_du_travailleur_laisse_un_incident():
    try:
        raise RuntimeError(NOM)
    except RuntimeError as erreur:
        # Comme apps/assistant/travailleur.py : type seulement, dans le bloc except.
        logging.getLogger("ortho.assistant.travailleur").error(
            "assistant travailleur passage en échec (%s)", type(erreur).__name__)
    incident = Incident.objects.get()
    assert (incident.origine, incident.type_exception) == ("travailleur", "RuntimeError")
    # Une erreur journalisée hors de tout traitement d'exception n'est pas un incident.
    logging.getLogger("ortho.entretien").error("entretien sans exception")
    assert Incident.objects.count() == 1


# --- 5. Écran « Journal » ------------------------------------------------------------------------

@pytest.mark.django_db
def test_ecran_journal(connecte, dossier):
    jour = horloge.aujourdhui()
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / journaux.nom_fichier_du_jour(jour)).write_text(
        "2026-11-15 10:00:00,000 INFO ortho.essai tout va bien\n"
        "2026-11-15 10:01:00,000 ERROR ortho.essai quelque chose a échoué\n", encoding="utf-8")
    try:
        raise ValueError("x")
    except ValueError as erreur:
        incident = journaux.noter_incident("page", erreur, chemin="/factures/3/")
    tracer("action_essai", numero="2026-0001")

    page = connecte.get("/journal/").content.decode()
    for texte in ("Créer le rapport de problème", "Problèmes enregistrés", "/factures/3/",
                  "1 non vu", "Activité technique d'aujourd'hui", "tout va bien",
                  "quelque chose a échoué", "Actions enregistrées", "<td>action_essai</td>",
                  "Fichiers des journaux", journaux.nom_fichier_du_jour(jour)):
        assert texte in page, texte
    erreurs = connecte.get("/journal/?erreurs=1").content.decode()
    assert "quelque chose a échoué" in erreurs and "tout va bien" not in erreurs

    reponse = connecte.post("/journal/incidents/vu/", {"incident": incident.pk})
    assert reponse.status_code == 302
    incident.refresh_from_db()
    assert incident.vu and incident.vu_le
    assert Journal.objects.filter(action="incidents_vus").exists()
    assert "Tout est vu." in connecte.get("/journal/").content.decode()
    assert connecte.post("/journal/incidents/vu/", {"incident": "abc"}).status_code == 302
    assert connecte.get("/journal/incidents/vu/").status_code == 405


@pytest.mark.django_db
def test_tout_marquer_vu(connecte):
    for _ in range(2):
        journaux.noter_incident("autre", None)
    connecte.post("/journal/incidents/vu/", {"tous": "1"})
    assert not Incident.objects.filter(vu=False).exists()


# --- 6. Rapport de problème : rien de personnel ---------------------------------------------------

@pytest.mark.urls(ICI)
@pytest.mark.django_db
def test_rapport_de_probleme_sans_aucun_nom(connecte, dossier):
    from apps.referentiels.models import Contact, Lieu, Patient

    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Essais")
    Patient.objects.create(nom=NOM, prenom=PRENOM, lieu_de_vie=lieu)
    Patient.objects.create(nom="Plouffington", prenom="Hermenegilde", lieu_de_vie=lieu)
    Contact.objects.create(nom="Grabuchard", prenom="Philémon", email="contact@exemple.invalid")
    noms = (NOM, PRENOM, "Plouffington", "Hermenegilde", "Grabuchard", "Philémon")

    # Des erreurs dont le message contient un nom : page, entretien.
    connecte.raise_request_exception = False
    assert connecte.get(f"/essai-incident/?q={NOM}").status_code == 500
    entretien.executer_tout([f"{ICI}.fonction_entretien_qui_plante"])
    tracer("action_essai", numero="2026-0001")
    brut = _fichier_du_jour(dossier).read_text(encoding="utf-8")
    assert all(n not in brut for n in noms)  # la règle tient sans le filet
    # Une application fautive qui écrirait un nom : le filet du rapport le masque.
    logging.getLogger("ortho.essai").warning("oubli %s %s contact@exemple.invalid 06 12 34 56 78",
                                             PRENOM, NOM.upper())

    reponse = connecte.post("/journal/rapport/", {
        "description": f"La facture de {PRENOM} n'est pas partie (écrire à moi@exemple.invalid)."})
    assert reponse.status_code == 200
    assert reponse["Content-Type"] == "application/zip"
    assert "attachment" in reponse["Content-Disposition"]
    contenu_zip = b"".join(reponse.streaming_content)
    with zipfile.ZipFile(io.BytesIO(contenu_zip)) as zf:
        membres = {n: zf.read(n).decode("utf-8") for n in zf.namelist()}
    attendus = {"LISEZMOI.txt", "description.txt", "incidents.json", "audit.json",
                "systeme.json", "connecteurs.json", "entretien.txt",
                f"journaux/{journaux.nom_fichier_du_jour(horloge.aujourdhui())}"}
    assert attendus <= set(membres), set(membres)
    tout = "\n".join(membres.values())
    for nom in noms:
        assert nom.casefold() not in tout.casefold(), nom
    assert "exemple.invalid" not in tout and "06 12 34 56 78" not in tout
    assert "La facture de [masqué] n'est pas partie" in membres["description.txt"]

    incidents = json.loads(membres["incidents.json"])
    assert {i["type"] for i in incidents} == {"ValueError", "KeyError"}
    assert any(i["chemin"] == "/essai-incident/" for i in incidents)
    audit = json.loads(membres["audit.json"])
    assert any(e["action"] == "action_essai" and e["detail"] == {"numero": "2026-0001"}
               for e in audit)
    systeme = json.loads(membres["systeme.json"])
    assert {"version_logiciel", "python", "django", "windows"} <= set(systeme)
    connecteurs = json.loads(membres["connecteurs.json"])
    assert connecteurs["email"] == "simulé" and connecteurs["garde_fou_simulation"] is True
    assert "@" not in membres["connecteurs.json"]

    # Rangé aussi dans journaux/rapports, et tracé au journal d'audit.
    ranges = list((dossier / "rapports").glob("rapport-probleme-*.zip"))
    assert len(ranges) == 1 and ranges[0].read_bytes() == contenu_zip
    trace = Journal.objects.get(action="rapport_probleme")
    assert trace.detail["fichier"] == ranges[0].name


def test_masqueur():
    masquer = journaux.Masqueur(["Hélène Dupont-Lajoie", "Secrétariat des Lilas"],
                                expressions=["ortho-fictive", "cabinet"])
    texte = masquer("HELENE dupont et lajoie ; des Lilas ; ortho-fictive ; cabinet ; ortho.journal")
    assert texte == "[masqué] [masqué] et [masqué] ; des [masqué] ; [masqué] ; cabinet ; ortho.journal"
    assert masquer("FR76 3000 6000 0112 3456 7890 189") == "[IBAN masqué]"
    assert masquer("2 84 05 75 123 456 78") == "[numéro masqué]"


def test_version_du_logiciel():
    version = journaux.version_logiciel()
    assert isinstance(version, str) and version
