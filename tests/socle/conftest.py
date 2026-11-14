"""Fixtures du socle : comptes fictifs et horloge simulée."""
from datetime import datetime, timedelta, timezone as tz

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"


class Horloge:
    """Horloge simulée : remplace apps.socle.middleware.maintenant."""

    def __init__(self, instant: datetime):
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant

    def avancer(self, **duree) -> None:
        self.instant += timedelta(**duree)


@pytest.fixture(autouse=True)
def coffre_fictif(monkeypatch):
    """Jamais le vrai gestionnaire d'identifiants de Windows : la mise en route lit un
    coffre en mémoire (vide par défaut)."""
    from apps.sauvegarde.coffre import CoffreMemoire

    coffre = CoffreMemoire()
    monkeypatch.setattr("apps.socle.mise_en_route._coffre", lambda: coffre)
    return coffre


@pytest.fixture
def horloge(monkeypatch):
    h = Horloge(datetime(2026, 3, 2, 9, 0, tzinfo=tz.utc))
    monkeypatch.setattr("apps.socle.middleware.maintenant", h)
    return h


@pytest.fixture
def utilisateur(db):
    compte = get_user_model().objects.create_user(username="ortho-fictive", password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Orthophoniste"))
    return compte


@pytest.fixture
def connecte(client, utilisateur):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    return client
