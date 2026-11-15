"""Décision D92 (15/11/2026) : l'e-mail qui annonce une visite à un établissement ne part
pas le dimanche. Confirmé un dimanche, il attend et part tout seul le lundi
(``expedier_en_attente``), avec un message clair à l'écran. Les factures et relances
restent refusées le dimanche (rien ne se confirme) ; les courriers aux médecins et les
comptes rendus partent. Horloge simulée, données fictives (adresses en « .invalid »)."""
import html
from datetime import date, datetime, timedelta, timezone as tz
from pathlib import Path

import pytest
from django.urls import reverse

from apps.actes.models import Visite
from apps.documents import envois
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.referentiels.models import Contact, Lieu, TypeContact, TypeLieu
from apps.relances.models import ParametresRelances

pytestmark = pytest.mark.django_db

SAMEDI = datetime(2026, 3, 7, 9, 0, tzinfo=tz.utc)
DIMANCHE = datetime(2026, 3, 8, 9, 0, tzinfo=tz.utc)
LUNDI = datetime(2026, 3, 9, 9, 0, tzinfo=tz.utc)


class Horloge:
    def __init__(self, instant):
        self.instant = instant

    def __call__(self):
        return self.instant


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    h = Horloge(SAMEDI)
    monkeypatch.setattr("apps.socle.horloge.maintenant", h)
    return h


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture
def utilisateur(django_user_model):
    return django_user_model.objects.create_user(username="gestion-annonce-fictive",
                                                 password="mot-de-passe-fictif")


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


@pytest.fixture
def visite(db):
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Annonces",
                               nom_simple="Annonces", type=TypeLieu.EHPAD, code_postal="00000",
                               email="secretariat@exemple.invalid")
    return Visite.objects.create(date=date(2026, 3, 12), lieu=lieu)


@pytest.fixture
def annonce(visite):
    """Annonce préparée le samedi : rien ne part."""
    idec = Contact.objects.create(type=TypeContact.IDEC, nom="Idecfictive", prenom="Lucie",
                                  email="idec@exemple.invalid")
    return envois.preparer(canal=CanalEnvoi.EMAIL, destinataire=idec,
                           objet="Visite du 12/03/2026", corps="Texte fictif d'annonce.",
                           objet_lie=visite)


def test_annonce_confirmee_le_dimanche_attend_le_lundi(annonce, horloge, utilisateur):
    assert annonce.objet_type == "actes.visite"
    horloge.instant = DIMANCHE
    envoi = envois.confirmer(annonce, utilisateur)  # se confirme : elle attendra
    assert envoi.statut == StatutEnvoi.CONFIRME
    envoi = envois.expedier(envoi)
    assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU and envoi.envoye_le is None
    assert envoi.detail == envois.DETAIL_JOUR_SANS_ENVOI
    assert envois.message_report(envoi) == "Pas d'envoi le dimanche : cela partira lundi."
    assert envois.expedier(envoi).statut == StatutEnvoi.EN_ATTENTE_RESEAU  # toujours rien
    assert envois.expedier_en_attente() == 0
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.EN_ATTENTE_RESEAU
    horloge.instant = LUNDI
    assert envois.expedier_en_attente() == 1
    envoi = Envoi.objects.get(pk=envoi.pk)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule and envoi.erreur == ""
    assert envois.message_report(envoi) == ""


def test_annonce_part_tout_de_suite_en_semaine(annonce, utilisateur):
    envoi = envois.expedier(envois.confirmer(annonce, utilisateur))
    assert envoi.statut == StatutEnvoi.ENVOYE


def test_jours_sans_envoi_parametres(annonce, horloge, utilisateur):
    """Les jours sans envoi sont ceux des paramètres des relances (lus à chaque envoi)."""
    parametres = ParametresRelances.charger()
    parametres.jours_sans_envoi = [5, 6]  # samedi et dimanche
    parametres.save()
    envoi = envois.expedier(envois.confirmer(annonce, utilisateur))  # samedi
    assert envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU
    assert envois.message_report(envoi) == "Pas d'envoi le samedi : cela partira lundi."
    parametres.jours_sans_envoi = []
    parametres.save()
    assert envois.expedier_en_attente() == 1


def test_ecran_annonce_le_dimanche_dit_qu_elle_partira_lundi(connecte, annonce, visite,
                                                              horloge):
    horloge.instant = DIMANCHE
    reponse = connecte.post(reverse("actes:confirmer_annonce", args=[visite.pk, annonce.pk]),
                            follow=True)
    page = html.unescape(reponse.content.decode())
    assert "Pas d'envoi le dimanche : cela partira lundi." in page
    assert "Pas de réseau" not in page
    assert Envoi.objects.get(pk=annonce.pk).statut == StatutEnvoi.EN_ATTENTE_RESEAU


def test_factures_toujours_refusees_le_dimanche(horloge, utilisateur):
    """La règle des factures et relances ne change pas : rien ne se confirme."""
    payeur = Contact.objects.create(type=TypeContact.AIDANT, nom="Payeusefictive",
                                    prenom="Anne", email="payeuse@exemple.invalid")
    envoi = envois.preparer(canal=CanalEnvoi.EMAIL, destinataire=payeur, objet="Facture",
                            corps="Texte fictif.")
    Envoi.objects.filter(pk=envoi.pk).update(objet_type="facturation.facture", objet_id=1)
    horloge.instant = DIMANCHE
    with pytest.raises(envois.JourSansEnvoi):
        envois.confirmer(Envoi.objects.get(pk=envoi.pk), utilisateur)
