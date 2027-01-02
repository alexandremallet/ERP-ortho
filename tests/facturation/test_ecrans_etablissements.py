"""Écrans du lot 6 « Factures d'établissement » (brief §3, §6.8, §7 Factures, §12 lot 6) —
données fictives, faux générateur de PDF, envois en simulation."""
import html as html_lib
import re
from datetime import date, datetime, timezone as tz

import pytest
from django.urls import reverse

from apps.actes.models import NoteSeance, Realisation
from apps.documents.models import Envoi, StatutEnvoi
from apps.facturation import urls as urls_facturation
from apps.facturation.models import Facture, StatutFacture, TypeFacture
from apps.referentiels.models import EntiteFacturation, ModeFacturation
from apps.socle.models import Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import D, acte_sans_rattachement

pytestmark = pytest.mark.django_db

CONFIRME = {"confirmation": "on"}
SECRET = "Observation confidentielle fictive 5151"
MARS = {"debut": "2026-03-01", "fin": "2026-03-31"}


@pytest.fixture(autouse=True)
def generateur(settings, faux_pdf):
    settings.FACTURATION_GENERATEUR_PDF = faux_pdf
    return faux_pdf


@pytest.fixture(autouse=True)
def avril(horloge):
    horloge.instant = datetime(2026, 4, 2, 9, 0, tzinfo=tz.utc)
    return horloge


def _page(client, url, status=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == status, (url, reponse.status_code)
    return reponse.content.decode()


def _url(lieu=None, **periode) -> str:
    params = {**MARS, **periode}
    if lieu is not None:
        params["lieu"] = lieu.pk
    return reverse("facturation:etablissements") + "?" + "&".join(
        f"{k}={v}" for k, v in params.items())


@pytest.fixture
def site(creer_lieu, creer_patient, creer_acte, cabinet):
    """Mars 2026 sur un site fictif EHPAD + SMR à 30 km, facture mensuelle."""
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_MENSUEL, km=D("30"))
    lieu.email_facturation = "compta-site@exemple.invalid"
    lieu.save()
    ehpad = EntiteFacturation.objects.create(lieu=lieu, nom="EHPAD Les Charmes Fictifs",
                                             email_facturation="compta-ehpad@exemple.invalid")
    smr = EntiteFacturation.objects.create(lieu=lieu, nom="SMR Les Charmes Fictifs",
                                           email_facturation="compta-smr@exemple.invalid")
    e1, e2 = (creer_patient(lieu, payeur=None, entite_facturation=ehpad) for _ in range(2))
    s1 = creer_patient(lieu, payeur=None, entite_facturation=smr)
    orphelin = creer_patient(lieu, payeur=None)
    actes = [
        creer_acte(e1, date=date(2026, 3, 3), carte_vitale=False),   # porte le déplacement
        creer_acte(s1, date=date(2026, 3, 3), carte_vitale=False),
        creer_acte(e2, date=date(2026, 3, 10), carte_vitale=False, realisation=Realisation.ANNULE),
        creer_acte(s1, date=date(2026, 3, 10), carte_vitale=False),  # porte le déplacement
        creer_acte(e2, date=date(2026, 3, 24), carte_vitale=False),  # porte le déplacement
        acte_sans_rattachement(creer_acte, orphelin, date=date(2026, 3, 24),
                               carte_vitale=False),
    ]
    NoteSeance.objects.create(acte=actes[0], texte=SECRET)
    return lieu, ehpad, smr, orphelin, actes


# --- Session et URL ------------------------------------------------------------------------


def test_pages_exigent_une_session(client, utilisateur, site):  # noqa: F811
    for methode, url in (("get", reverse("facturation:etablissements")),
                         ("post", reverse("facturation:preparer_etablissement"))):
        reponse = getattr(client, methode)(url, {"lieu": site[0].pk, **MARS})
        assert reponse.status_code == 302
        assert reponse["Location"].startswith(reverse("socle:connexion"))
    assert not Facture.objects.exists()


def test_aucune_url_de_suppression():
    for motif in urls_facturation.urlpatterns:
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in str(motif.pattern).lower()


def test_onglet_et_periode_par_defaut_mois_precedent(connecte, site):  # noqa: F811
    page = _page(connecte, reverse("facturation:etablissements"))
    assert 'href="/facturation/etablissements/"' in page and 'aria-current="page"' in page
    assert 'value="2026-03-01"' in page and 'value="2026-03-31"' in page
    assert site[0].nom_affichage in page  # liste des lieux en dotation globale


def test_lieu_a_l_assurance_maladie_non_propose(connecte, creer_lieu):  # noqa: F811
    lieu = creer_lieu()
    page = _page(connecte, reverse("facturation:etablissements"))
    choix = re.search(r"<select.*?</select>", page, re.S).group(0)
    assert lieu.nom_affichage not in choix
    assert _page(connecte, _url(lieu), status=422)


# --- Parcours du critère -------------------------------------------------------------------------


def test_parcours_mois_ehpad_et_smr(connecte, site, generateur, donnees):  # noqa: F811
    lieu, ehpad, smr, orphelin, actes = site
    page = _page(connecte, _url(lieu))
    assert "EHPAD Les Charmes Fictifs" in page and "SMR Les Charmes Fictifs" in page
    # EHPAD : 03/03 bilan + déplacement (100,75) ; 24/03 bilan + déplacement (100,75).
    # SMR : 03/03 bilan (88,37) ; 10/03 bilan + déplacement (100,75).
    assert "201,50" in page and "189,12" in page
    rattacher = re.search(r'id="a-rattacher".*?</section>', page, re.S).group(0)
    assert orphelin.reference in rattacher
    assert reverse("referentiels:patient", args=[orphelin.pk]) in rattacher
    assert "Préparer les factures" in page
    assert SECRET not in page

    reponse = connecte.post(reverse("facturation:preparer_etablissement"),
                            {"lieu": lieu.pk, **MARS})
    assert reponse.status_code == 302 and reponse["Location"].endswith("#brouillons")
    brouillons = list(Facture.objects.brouillons().filter(type=TypeFacture.ETABLISSEMENT))
    assert len(brouillons) == 2
    totaux = {f.entite_id: f.total for f in brouillons}
    assert totaux == {ehpad.pk: D("201.50"), smr.pk: D("189.12")}
    # Une seconde préparation ne change rien.
    connecte.post(reverse("facturation:preparer_etablissement"), {"lieu": lieu.pk, **MARS})
    assert set(Facture.objects.brouillons().values_list("pk", flat=True)) == {
        f.pk for f in brouillons}
    assert Tache.objects.filter(cle__startswith="rattacher:entite:", statut="a_faire").count() == 1

    page = _page(connecte, _url(lieu))
    section = re.search(r'id="brouillons".*?</section>', page, re.S).group(0)
    for brouillon in brouillons:
        assert reverse("facturation:facture", args=[brouillon.pk]) in section

    facture = next(f for f in brouillons if f.entite_id == ehpad.pk)
    apercu = _page(connecte, reverse("facturation:facture", args=[facture.pk]))
    assert "Établissement" in apercu and "du 01/03/2026 au 31/03/2026" in apercu
    assert "compta-ehpad@exemple.invalid" in apercu
    assert "aucun payeur" not in apercu
    srcdoc = html_lib.unescape(re.search(r'srcdoc="([^"]*)"', apercu).group(1))
    assert "BROUILLON" in srcdoc and "MONTANT TOTAL À PAYER" in srcdoc and SECRET not in srcdoc

    refus = connecte.post(reverse("facturation:emettre", args=[facture.pk]))
    assert refus.status_code == 422
    facture.refresh_from_db()
    assert facture.est_brouillon and facture.numero == ""

    reponse = connecte.post(reverse("facturation:emettre", args=[facture.pk]), CONFIRME)
    assert reponse.status_code == 302
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE and facture.numero == "2026-0001"
    fiche = _page(connecte, reverse("facturation:facture", args=[facture.pk]))
    assert "2026-0001" in fiche and "EHPAD Les Charmes Fictifs" in fiche
    assert "Résident" in fiche and "201,50" in fiche and SECRET not in fiche
    assert 'name="total"' not in fiche  # figée : aucun champ de modification
    assert SECRET not in generateur.html[-1]

    # Envoi : aperçu, puis confirmation explicite.
    reponse = connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]))
    envoi = Envoi.objects.get(objet_type="facturation.facture", objet_id=facture.pk)
    assert reponse["Location"] == reverse("facturation:envoi", args=[facture.pk, envoi.pk])
    apercu_envoi = _page(connecte, reponse["Location"])
    assert "compta-ehpad@exemple.invalid" in apercu_envoi and "2026-0001" in apercu_envoi
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE
    connecte.post(reverse("facturation:confirmer_envoi", args=[facture.pk, envoi.pk]))
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ENVOYEE

    # « Factures émises » : le nom de l'établissement à la place du patient.
    tableau = _page(connecte, reverse("facturation:tableau"))
    emises = re.search(r'id="emises".*?</section>', tableau, re.S).group(0)
    assert "EHPAD Les Charmes Fictifs" in emises and "2026-0001" in emises
    recherche = _page(connecte, reverse("facturation:tableau") + "?q=Charmes")
    assert "2026-0001" in recherche
    page = _page(connecte, _url(lieu))
    assert "2026-0001" in re.search(r'id="emises".*?</section>', page, re.S).group(0)
    for contenu in (tableau, page):
        assert SECRET not in contenu and "supprimer" not in contenu.lower()


def test_envoi_sans_adresse_de_facturation_message_clair(connecte, creer_lieu,  # noqa: F811
                                                         creer_patient, creer_acte, cabinet):
    lieu = creer_lieu(mode=ModeFacturation.ETABLISSEMENT_PAR_PATIENT)
    creer_acte(creer_patient(lieu, payeur=None), date=date(2026, 3, 5), carte_vitale=False)
    connecte.post(reverse("facturation:preparer_etablissement"), {"lieu": lieu.pk, **MARS})
    (brouillon,) = Facture.objects.brouillons()
    assert brouillon.patient is not None  # facture par patient
    connecte.post(reverse("facturation:emettre", args=[brouillon.pk]), CONFIRME)
    fiche = _page(connecte, reverse("facturation:facture", args=[brouillon.pk]))
    assert "Ni l'entité ni le lieu n'ont d'e-mail de facturation" in fiche
    reponse = connecte.post(reverse("facturation:preparer_envoi", args=[brouillon.pk]),
                            follow=True)
    assert "tâche « coordonnées manquantes » est ouverte" in reponse.content.decode()
    assert not Envoi.objects.exists()
    assert Tache.objects.get(cle=f"coordonnees:facturation:lieu:{lieu.pk}").ouverte


def test_preparation_refusee_sans_lieu(connecte, site):  # noqa: F811
    reponse = connecte.post(reverse("facturation:preparer_etablissement"), MARS, follow=True)
    assert "Choisissez un établissement" in reponse.content.decode()
    assert not Facture.objects.exists()


def test_periode_invalide(connecte, site):  # noqa: F811
    page = _page(connecte, _url(site[0], debut="2026-03-31", fin="2026-03-01"), status=422)
    assert "Le début de la période doit précéder sa fin." in page


def test_creances_etablissement_dans_l_ecran_des_creances(connecte, site):  # noqa: F811
    page = _page(connecte, reverse("facturation:creances"))
    assert "Facture d'établissement à préparer" in html_lib.unescape(page)
    assert SECRET not in page
