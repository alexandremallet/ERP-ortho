"""Fixtures des écrans des référentiels : compte fictif connecté (comme tests/socle)."""
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

MOT_DE_PASSE = "Fictif-mot-de-passe-2026"


@pytest.fixture
def utilisateur(db):
    compte = get_user_model().objects.create_user(username="ortho-fictive", password=MOT_DE_PASSE)
    compte.groups.add(Group.objects.get(name="Orthophoniste"))
    return compte


@pytest.fixture
def connecte(client, utilisateur):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    return client
