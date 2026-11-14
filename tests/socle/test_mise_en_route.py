"""Assistant de première mise en route : chaque étape « à faire » puis « fait » d'après
les données ; bandeau de l'accueil et « Ne plus afficher » ; session exigée."""
from datetime import datetime, timezone as tz
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.actes.models import GrilleTarifaire
from apps.documents.models import ModeMessagerie, ParametresMessagerie
from apps.sauvegarde import service
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE
from apps.socle import mise_en_route
from apps.socle.models import ParametresCabinet

pytestmark = pytest.mark.django_db

IBAN_FICTIF = "FR7630006000011234567890189"  # exemple de documentation, aucun compte réel


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DATA_DIR.mkdir()
    return settings.DATA_DIR


def etat(code, detail=False):
    return next(e for e in mise_en_route.etats(detail=detail) if e.code == code)


def remplir_cabinet():
    p = ParametresCabinet.charger()
    for champ, valeur in {"nom": "Orthofictive", "prenom": "Camille",
                          "adresse_ligne1": "1 rue des Essais", "code_postal": "00100",
                          "ville": "Ville-Test", "telephone": "0100000000",
                          "email": "cabinet@exemple.invalid", "numero_rpps": "10000000000",
                          "numero_assurance_maladie": "000000000"}.items():
        setattr(p, champ, valeur)
    p.save()


def remplir_banque():
    p = ParametresCabinet.charger()
    p.iban, p.bic, p.ordre_cheques = IBAN_FICTIF, "ABCDFRPPXXX", "Camille Orthofictive"
    p.save()


def test_au_depart_les_cinq_etapes_sont_a_faire():
    etapes = mise_en_route.etats()
    assert [e.code for e in etapes] == ["cabinet", "banque", "tarifs", "sauvegarde",
                                        "messagerie"]
    assert [e.numero for e in etapes] == [1, 2, 3, 4, 5]
    assert not any(e.fait for e in etapes)
    assert mise_en_route.restantes(etapes) == 5
    assert "nom" in etapes[0].resume.lower()


def test_cabinet_fait_quand_les_champs_importants_sont_remplis():
    remplir_cabinet()
    assert etat("cabinet").fait
    assert not etat("banque").fait
    p = ParametresCabinet.charger()
    p.telephone = ""
    p.save()
    cabinet = etat("cabinet")
    assert not cabinet.fait and "téléphone" in cabinet.resume


def test_banque_faite_avec_iban_bic_et_ordre():
    p = ParametresCabinet.charger()
    p.iban, p.bic = IBAN_FICTIF, "ABCDFRPPXXX"
    p.save()
    assert not etat("banque").fait
    remplir_banque()
    assert etat("banque").fait


def test_tarifs_charges_puis_valides():
    assert "Aucune grille" in etat("tarifs").resume
    call_command("charger_grille", stdout=StringIO())
    tarifs = etat("tarifs")
    assert not tarifs.fait and "pas encore validée" in tarifs.resume
    assert tarifs.url.startswith("/actes/tarifs/")
    GrilleTarifaire.objects.update(validee_le=timezone.now())
    assert etat("tarifs").fait


def test_sauvegarde_faite_apres_une_premiere_reussite(donnees, tmp_path, coffre_fictif):
    sauvegarde = etat("sauvegarde", detail=True)
    assert not sauvegarde.fait
    assert any("pas encore choisi" in d for d in sauvegarde.details)
    assert any("pas encore enregistrée" in d for d in sauvegarde.details)
    support = tmp_path / "cle-usb-fictive"
    support.mkdir()
    service.ecrire_etat(donnees, service.EtatSauvegarde(destination=support))
    coffre_fictif.ecrire(NOM_PHRASE_SAUVEGARDE, "phrase fictive de test")
    sauvegarde = etat("sauvegarde", detail=True)
    assert not sauvegarde.fait
    assert any("enregistrée dans Windows" in d for d in sauvegarde.details)
    service.ecrire_etat(donnees, service.EtatSauvegarde(
        destination=support, derniere_reussie=datetime(2026, 11, 13, 20, 0, tzinfo=tz.utc),
        dernier_fichier="ortho-sauvegarde-fictive.orthosav"))
    assert etat("sauvegarde").fait


def test_le_bandeau_ne_lit_jamais_le_coffre(monkeypatch):
    def interdit():
        raise AssertionError("Le coffre ne doit pas être lu pour le bandeau.")
    monkeypatch.setattr("apps.socle.mise_en_route._coffre", interdit)
    bandeau = mise_en_route.bandeau()
    assert (bandeau["restantes"], bandeau["total"]) == (5, 5)
    assert bandeau["titres"] == ["le cabinet", "le compte bancaire", "les tarifs",
                                 "la sauvegarde", "la messagerie"]


def test_messagerie_faite_quand_le_compte_est_regle():
    assert not etat("messagerie").fait
    ParametresMessagerie.objects.create(pk=1, mode=ModeMessagerie.SMTP)
    messagerie = etat("messagerie")
    assert not messagerie.fait and any("À compléter" in d for d in messagerie.details)
    ParametresMessagerie.objects.filter(pk=1).update(
        mode=ModeMessagerie.BROUILLON, expediteur_adresse="cabinet@exemple.invalid")
    assert etat("messagerie").fait


def test_une_etape_cassee_ne_masque_pas_les_autres(monkeypatch):
    def casse():
        raise RuntimeError("panne fictive")
    monkeypatch.setattr(mise_en_route, "_etape_tarifs", casse)
    etapes = mise_en_route.etats()
    assert [e.code for e in etapes][2] == "tarifs" and not etapes[2].fait
    assert len(etapes) == 5


# --- Écrans --------------------------------------------------------------------------------


def test_session_exigee(client, utilisateur):
    for url in ("/mise-en-route/", "/mise-en-route/progression/", "/lexique/"):
        reponse = client.get(url)
        assert reponse.status_code == 302 and reponse["Location"].startswith("/connexion/")
    reponse = client.post("/mise-en-route/masquer/")
    assert reponse.status_code in (302, 403)
    assert not ParametresCabinet.charger().mise_en_route_masquee


def test_ecran_ouvre_la_premiere_etape_a_faire(connecte):
    remplir_cabinet()
    page = connecte.get("/mise-en-route/").content.decode()
    assert "Étape 2 sur 5 : Le compte bancaire" in page
    assert "4 étapes sur 5 restent à faire." in page
    assert 'aria-current="step"' in page
    # Édition en ligne réutilisée (sauvegarde à la perte de focus).
    assert 'hx-post="/edition/socle/parametrescabinet/1/iban/"' in page
    assert 'hx-trigger="champ-enregistre from:body"' in page


@pytest.mark.parametrize("numero, attendu", [
    (1, "/edition/socle/parametrescabinet/1/nom/"),
    (3, "Ouvrir l&#x27;écran des tarifs"),
    (4, "/sauvegarde/"),
    (5, "/envois/messagerie/"),
])
def test_chaque_etape_s_ouvre_et_renvoie_vers_son_ecran(connecte, numero, attendu):
    page = connecte.get(f"/mise-en-route/?etape={numero}").content.decode()
    assert f"Étape {numero} sur 5" in page
    assert attendu in page


def test_on_peut_passer_une_etape(connecte):
    page = connecte.get("/mise-en-route/?etape=2").content.decode()
    assert "Passer à l'étape suivante" in page and 'href="?etape=3"' in page
    assert 'href="?etape=1"' in page
    page = connecte.get("/mise-en-route/?etape=5").content.decode()
    assert "Terminer et revenir à l'accueil" in page
    assert "Étape 1 sur 5" in connecte.get("/mise-en-route/?etape=99").content.decode()


def test_progression_se_recalcule_apres_un_champ_enregistre(connecte):
    ParametresCabinet.charger()
    reponse = connecte.post("/edition/socle/parametrescabinet/1/iban/", {"iban": IBAN_FICTIF})
    assert reponse.status_code == 200 and reponse["HX-Trigger"] == "champ-enregistre"
    fragment = connecte.get("/mise-en-route/progression/?etape=2").content.decode()
    assert fragment.lstrip().startswith("<nav") and "5 étapes sur 5" in fragment
    remplir_banque()
    fragment = connecte.get("/mise-en-route/progression/?etape=2").content.decode()
    assert "4 étapes sur 5 restent" in fragment and "etape-fait" in fragment


def test_bandeau_accueil_et_ne_plus_afficher(connecte):
    page = connecte.get("/").content.decode()
    assert "Mise en route :" in page and "5 étapes sur 5 restent à faire : le cabinet," in page
    reponse = connecte.post("/mise-en-route/masquer/", {"next": "/"})
    assert reponse.status_code == 302 and reponse["Location"] == "/"
    assert ParametresCabinet.charger().mise_en_route_masquee
    assert "Mise en route :" not in connecte.get("/").content.decode()
    page = connecte.get("/mise-en-route/").content.decode()
    assert "L'afficher de nouveau" in page
    connecte.post("/mise-en-route/masquer/", {"afficher": "oui", "next": "/"})
    assert "Mise en route :" in connecte.get("/").content.decode()


def test_bandeau_disparait_quand_tout_est_fait(connecte, donnees, tmp_path, monkeypatch):
    remplir_cabinet()
    remplir_banque()
    call_command("charger_grille", stdout=StringIO())
    GrilleTarifaire.objects.update(validee_le=timezone.now())
    support = tmp_path / "support-fictif"
    support.mkdir()
    service.ecrire_etat(donnees, service.EtatSauvegarde(
        destination=support, derniere_reussie=datetime(2026, 11, 13, 20, 0, tzinfo=tz.utc)))
    ParametresMessagerie.objects.create(pk=1, mode=ModeMessagerie.BROUILLON,
                                        expediteur_adresse="cabinet@exemple.invalid")
    assert mise_en_route.restantes() == 0
    assert mise_en_route.bandeau() is None
    assert "Mise en route :" not in connecte.get("/").content.decode()
    assert "Tout est fait" in connecte.get("/mise-en-route/").content.decode()
