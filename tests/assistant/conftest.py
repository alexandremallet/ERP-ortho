"""Fixtures de l'assistant : garde-fou réseau, comptes fictifs, horloge simulée, faux
serveur, compétence factice."""
from datetime import datetime, timedelta, timezone as tz

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError

from apps.assistant import registre
from apps.assistant.registre import Competence, ProjetProposition
from connecteurs import ia
from connecteurs.ia import RequeteIA

from .faux_serveur import FauxServeurIA

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"
TEMOIN = "TEMOIN-CONFIDENTIEL-4242"  # ne doit JAMAIS apparaître dans un journal
CODE = "test.factice"
SCHEMA = {
    "type": "object",
    "properties": {"libelle": {"type": "string", "minLength": 1},
                   "note": {"type": ["string", "null"]}},
    "required": ["libelle"],
    "additionalProperties": False,
}


# --- Garde-fou : rien hors de la boucle locale --------------------------------------------

@pytest.fixture(autouse=True)
def _reseau_local_seulement(monkeypatch):
    import socket

    origine = socket.create_connection
    violations = []

    def connexion(adresse, *args, **kwargs):
        if adresse[0] not in ("127.0.0.1", "::1", "localhost"):
            violations.append(adresse[0])
            raise ConnectionRefusedError("Test : connexion hors de la boucle locale interdite.")
        return origine(adresse, *args, **kwargs)

    def resoudre(hote, port):
        if hote == "localhost":
            return ["127.0.0.1"]
        violations.append(hote)
        raise socket.gaierror("Test : résolution de nom interdite.")

    monkeypatch.setattr(socket, "create_connection", connexion)
    monkeypatch.setattr(ia, "_resoudre", resoudre)
    yield
    assert not violations, f"Tentative de connexion sortante : {violations}"


# --- Comptes et horloge -----------------------------------------------------------------------

@pytest.fixture
def utilisateur(db):
    compte = get_user_model().objects.create_user(username="ortho-fictive",
                                                  password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Orthophoniste"))
    return compte


@pytest.fixture
def connecte(client, utilisateur):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    return client


class Horloge:
    def __init__(self, instant):
        self.instant = instant

    def __call__(self):
        return self.instant

    def avancer(self, **duree):
        self.instant += timedelta(**duree)


@pytest.fixture
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 11, 14, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


# --- Faux serveur -------------------------------------------------------------------------------

@pytest.fixture
def faux_serveur():
    serveur = FauxServeurIA()
    yield serveur
    serveur.arreter()


# --- Compétence factice : l'objet métier est une tâche du socle -------------------------------

def _preparer(demande):
    return RequeteIA(systeme="Lis le texte et propose un libellé.",
                     utilisateur=str(demande.entree.get("texte", "")), schema=SCHEMA,
                     max_jetons=100)


def _interpreter(demande, reponse):
    projets = [ProjetProposition(champ="libelle", libelle="Libellé de la tâche",
                                 valeur=reponse.donnees["libelle"],
                                 valeur_affichee=reponse.donnees["libelle"],
                                 explication="lu au début du texte")]
    if reponse.donnees.get("note"):
        projets.append(ProjetProposition(champ="note", libelle="Note",
                                         valeur=reponse.donnees["note"]))
    return projets


def _accepter(proposition, utilisateur, valeur):
    if valeur == "refus":
        raise ValidationError("Valeur refusée par le métier.")
    tache = proposition.objet()
    if proposition.champ == "libelle":
        tache.libelle = valeur
        tache.save(update_fields=["libelle"])


APRES = []


def _apres(demande):
    APRES.append(demande.pk)


def _exemple(demande):
    return {"libelle": "Libellé d'exemple"}


@pytest.fixture(autouse=True)
def competence_factice():
    competence = Competence(code=CODE, libelle="Lire la tâche (test)", preparer=_preparer,
                            interpreter=_interpreter, accepter=_accepter, exemple=_exemple,
                            apres=_apres)
    registre.enregistrer(competence)
    APRES.clear()
    yield competence
    registre._competences.pop(CODE, None)


@pytest.fixture
def tache(db):
    from apps.socle.models import Tache

    return Tache.objects.create(type=Tache.Type.LIBRE, libelle="Tâche fictive")
