"""Assistant « Expliquer une ligne du relevé » (décision du 14/11/2026 ; brief §6.6, §7
« Rapprochement ») : candidats préparés par le logiciel, choix du modèle (réponses
simulées, aucun réseau), contrôles d'``interpreter``, validation par le service existant,
écrans. Noms et libellés fictifs."""
import json
from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.assistant import essais, services
from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.facturation.models import StatutFacture
from apps.paiements import ia, rapprochement, releves
from apps.paiements.models import Allocation, LigneReleve, Paiement, StatutLigne
from apps.paiements.releves import importer_releve
from apps.socle.models import Journal
from connecteurs.ia import ReponseIA

from .conftest import D, creance_payeur, ofx

pytestmark = pytest.mark.django_db

JOUR = date(2026, 3, 9)
APPROCHE = "VIR SEPA DUPON J P"       # nom tronqué par la banque : la règle ne le reconnaît pas
TEMOINS = ("DUPON", "Dupond", "Marie", "Jean", "SEPA")


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture
def facture(acte_d, facturer):
    """Facture du ticket modérateur (35,35 €) de DUPOND Marie, payée par DUPOND Jean."""
    patient = acte_d.patient
    patient.nom, patient.prenom = "Dupond", "Marie"
    patient.save()
    payeur = patient.payeur_par_defaut()
    payeur.nom, payeur.prenom = "Dupond", "Jean"
    payeur.save()
    return facturer(acte_d)


@pytest.fixture
def allume(db):
    return essais.allumer()


_IMPORTS = iter(range(1, 10_000))


def importer(*lignes, utilisateur=None):
    """``lignes`` : (montant, libellé) ; rend TOUTES les lignes, dans l'ordre d'import."""
    lot = next(_IMPORTS)
    contenu = ofx([(JOUR, montant, libelle, f"A{lot:04d}-{i}")
                   for i, (montant, libelle) in enumerate(lignes)])
    importer_releve(contenu, nom="releve.ofx", utilisateur=utilisateur)
    return list(LigneReleve.objects.order_by("pk"))


def demandes():
    return DemandeIA.objects.filter(competence=ia.CODE)


def numero_de(demande, reference="DUPOND Marie") -> int:
    return next(c["n"] for c in demande.entree["candidats"] if reference in c["patients"])


def traiter(demande, reponse):
    with essais.reponses_simulees({ia.CODE: reponse}) as client:
        services.traiter(demande)
    demande.refresh_from_db()
    return client


def reponse(**donnees):
    return ReponseIA(texte=json.dumps(donnees), donnees=donnees, duree_ms=1, jetons_entree=None,
                     jetons_sortie=None, modele="simulé", simule=True)


# --- Mise en file à l'import ----------------------------------------------------------------


def test_mise_en_file_seulement_sans_proposition_des_regles_et_avec_candidats(facture, allume):
    regle, approchee, sans_candidat = importer(
        ("35.35", "VIR DUPOND MARIE"),        # la règle propose : pas d'assistant
        ("35.35", APPROCHE),                  # rien de proposé, des candidats : assistant
        ("999.00", "VIR INCONNU"),            # aucun candidat : rien
    )
    assert rapprochement.propositions(regle)
    (demande,) = demandes()
    assert demande.objet() == approchee
    assert demande.cle == f"{ia.CODE}:{approchee.pk}"
    assert demande.statut == StatutDemande.EN_ATTENTE
    candidats = demande.entree["candidats"]
    assert 1 <= len(candidats) <= 8
    assert any(c["factures"] == [facture.numero] for c in candidats)
    assert not DemandeIA.objects.filter(objet_id=sans_candidat.pk, competence=ia.CODE).exists()


def test_rien_si_l_assistant_est_eteint(facture):
    importer(("35.35", APPROCHE))
    assert not demandes().exists()
    ligne = LigneReleve.objects.get()
    assert ia.demander_explication(ligne) == (None, ia.MESSAGE_ETEINT)


def test_l_import_reussit_meme_si_la_mise_en_file_leve(facture, allume, monkeypatch):
    def panne(*args, **kwargs):
        raise RuntimeError("panne fictive")

    monkeypatch.setattr(ia, "demander_explication", panne)
    (ligne,) = importer(("35.35", APPROCHE))
    assert ligne.statut == StatutLigne.A_RAPPROCHER
    monkeypatch.setattr(ia, "demander_pour_releve", panne)
    contenu = ofx([(JOUR, "12.00", "VIR AUTRE", "B1")])
    rapport = importer_releve(contenu, nom="releve-2.ofx")
    assert rapport.nouvelles == 1
    assert not demandes().exists()


def test_mise_en_file_d_office_une_seule_fois_par_ligne(facture, allume):
    """D123 : sans bouton, et un second passage ne crée pas de seconde demande, même
    quand la première est terminée ou annulée."""
    (ligne,) = importer(("35.35", APPROCHE))
    releve = ligne.releve
    (demande,) = demandes()
    assert ia.demander_pour_releve(releve) == 0  # demande encore en file
    for statut in (StatutDemande.TERMINEE, StatutDemande.ECHEC, StatutDemande.ANNULEE):
        demandes().update(statut=statut)
        assert ia.demander_pour_releve(releve) == 0
    assert list(demandes()) == [demande]
    assert ia.deja_demandees([ligne.pk]) == {ligne.pk}
    # Le bouton de la ligne reste pour relancer.
    nouvelle, message = ia.demander_explication(ligne)
    assert nouvelle is not None and nouvelle != demande and message == ""


def test_rapport_d_import_compte_les_virements_confies(facture, allume):
    contenu = ofx([(JOUR, "35.35", APPROCHE, "R1"), (JOUR, "35.35", "VIR DUPOND MARIE", "R2")])
    rapport = importer_releve(contenu, nom="releve.ofx")
    assert rapport.assistant == 1
    assert "confiés à l'assistant  : 1" in rapport.en_texte()
    essais.allumer(active=False)
    rapport = importer_releve(ofx([(JOUR, "35.35", APPROCHE, "R3")]), nom="releve-2.ofx")
    assert rapport.assistant == 0 and "assistant" not in rapport.en_texte()


def test_l_ecran_dit_combien_de_virements_l_assistant_regarde(facture, allume, connecte):
    from django.core.files.uploadedfile import SimpleUploadedFile

    contenu = ofx([(JOUR, "35.35", APPROCHE, "E1"), (JOUR, "35.35", "VIR SEPA DUPON M", "E2")])
    reponse = connecte.post(reverse("paiements:importer_releve"),
                            {"fichier": SimpleUploadedFile("releve.ofx",
                                                           contenu.encode("cp1252"))},
                            follow=True)
    page = reponse.content.decode().replace("&#x27;", "'").replace("&quot;", '"')
    assert ("L'assistant regarde 2 virements : ses propositions arriveront dans « À vérifier »"
            in page)
    assert 'id="paiements-assistant-zone"' in page and "Ouvrir « À vérifier »" in page
    lignes = list(LigneReleve.objects.order_by("pk"))
    zone = connecte.get(reverse("paiements:assistant_zone")
                        + "?lignes=" + ",".join(str(l.pk) for l in lignes)).content.decode()
    zone = zone.replace("&#x27;", "'")
    assert "L'assistant regarde 2 virements" in zone and "every 4s" in zone
    demandes().filter(objet_id=lignes[0].pk).update(statut=StatutDemande.TERMINEE)
    zone = connecte.get(reverse("paiements:assistant_zone")
                        + "?lignes=" + ",".join(str(l.pk) for l in lignes)).content.decode()
    assert "L&#x27;assistant regarde 1 virement : sa proposition arrivera dans" in zone \
        or "L'assistant regarde 1 virement : sa proposition arrivera dans" in zone
    demandes().update(statut=StatutDemande.TERMINEE)
    html = ia.rendre_zone([l.pk for l in lignes])
    assert "regarde" not in html and " hidden" in html and "every 4s" not in html


def test_bouton_sur_une_ligne_a_expliquer(facture, allume, utilisateur):
    (ligne,) = importer(("35.35", APPROCHE))
    demandes().update(statut=StatutDemande.ANNULEE)
    rapprochement.classer_a_expliquer(ligne, "", utilisateur)
    demande, message = ia.demander_explication(ligne, utilisateur)
    assert demande is not None and message == ""
    # Une demande déjà en file est rendue telle quelle.
    assert ia.demander_explication(ligne, utilisateur)[0] == demande


# --- Question posée au modèle ----------------------------------------------------------------


def test_question_et_schema_enum_des_numeros(facture, allume):
    importer(("35.35", APPROCHE))
    demande = demandes().get()
    n = numero_de(demande)
    client = traiter(demande, {"mots": None, "candidat": 0, "niveau": "possible"})
    (requete,) = client.requetes
    numeros = [c["n"] for c in demande.entree["candidats"]]
    assert requete.schema["properties"]["candidat"]["enum"] == [0, *numeros]
    assert requete.schema["properties"]["niveau"]["enum"] == ["sûr", "possible"]
    assert requete.schema["additionalProperties"] is False
    assert APPROCHE in requete.utilisateur
    assert f"{n}. patient DUPOND Marie ; payeur DUPOND Jean ; facture {facture.numero}" \
        in requete.utilisateur
    assert requete.max_jetons <= 80
    assert len(requete.systeme) < 600
    assert demande.statut == StatutDemande.TERMINEE
    assert not Proposition.objects.exists()  # « aucun » : rien n'est proposé


def test_candidat_hors_liste_refuse_par_le_schema(facture, allume):
    importer(("35.35", APPROCHE))
    demande = demandes().get()
    traiter(demande, {"mots": "DUPON", "candidat": 99, "niveau": "sûr"})
    assert demande.statut != StatutDemande.TERMINEE
    assert not Proposition.objects.exists()


# --- interpreter -------------------------------------------------------------------------------


@pytest.fixture
def demande_approchee(facture, allume):
    importer(("35.35", APPROCHE))
    return demandes().get()


@pytest.mark.parametrize("mots, attendu", [
    ("DUPON J P", 1),        # citation exacte du libellé, mot du nom tronqué
    ("dupon j.p.", 1),       # sans casse ni ponctuation
    ("MARTIN", 0),           # absente du libellé
    ("SEPA", 0),             # dans le libellé mais sans rapport avec le candidat
    ("DUP", 0),              # trop court pour un nom tronqué
    (None, 0),
])
def test_interpreter_controle_la_citation(demande_approchee, mots, attendu):
    n = numero_de(demande_approchee)
    projets = ia.interpreter(demande_approchee, reponse(mots=mots, candidat=n, niveau="sûr"))
    assert len(projets) == attendu


def test_interpreter_aucun_et_hors_liste(demande_approchee):
    assert ia.interpreter(demande_approchee, reponse(mots="DUPON", candidat=0,
                                                     niveau="sûr")) == []
    assert ia.interpreter(demande_approchee, reponse(mots="DUPON", candidat=42,
                                                     niveau="sûr")) == []


def test_interpreter_un_autre_candidat_que_celui_cite(demande_approchee):
    autres = [c["n"] for c in demande_approchee.entree["candidats"]
              if "DUPOND Marie" not in c["patients"]]
    assert autres, "le jeu fictif doit offrir un autre candidat"
    assert ia.interpreter(demande_approchee, reponse(mots="DUPON", candidat=autres[0],
                                                     niveau="sûr")) == []


def test_proposition_lisible(demande_approchee, facture):
    n = numero_de(demande_approchee)
    (projet,) = ia.interpreter(demande_approchee, reponse(mots="DUPON J P", candidat=n,
                                                          niveau="sûr"))
    assert projet.valeur_affichee == (f"Rapprocher cette ligne de la facture {facture.numero} — "
                                      "DUPOND Marie (35,35 €)")
    assert projet.explication == ("dans le libellé : « DUPON J P » · montant identique · "
                                  "l'assistant est sûr")
    assert projet.valeur["partiel"] is False


def test_candidat_regle_entre_temps_est_ecarte(demande_approchee, facture, utilisateur):
    n = numero_de(demande_approchee)
    autre = importer(("35.35", "VIR DUPOND MARIE"))[-1]
    (proposition,) = rapprochement.propositions(autre)
    rapprochement.valider(autre, proposition, utilisateur)
    assert ia.interpreter(demande_approchee, reponse(mots="DUPON", candidat=n,
                                                     niveau="sûr")) == []


# --- accepter --------------------------------------------------------------------------------


def _proposer(demande, mots="DUPON J P"):
    traiter(demande, {"mots": mots, "candidat": numero_de(demande), "niveau": "sûr"})
    return Proposition.objects.get(demande=demande)


def test_accepter_rapproche_par_le_service_existant(demande_approchee, facture, acte_d,
                                                     utilisateur):
    ligne = demande_approchee.objet()
    debut = Journal.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
    proposition = _proposer(demande_approchee)
    services.accepter(proposition, utilisateur)
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.RAPPROCHEE
    paiement = Paiement.objects.get(ligne_releve=ligne)
    assert paiement.montant == D("35.35")
    (allocation,) = Allocation.objects.filter(paiement=paiement)
    assert allocation.creance == creance_payeur(acte_d)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.ACCEPTEE
    trace = Journal.objects.get(action="ligne_rapprochee", objet_id=ligne.pk)
    assert trace.detail["type"] == "assistant"
    # Journal sans libellé ni nom.
    for entree in Journal.objects.filter(pk__gt=debut):
        texte = json.dumps(entree.detail, ensure_ascii=False) + entree.action + entree.objet_type
        for temoin in TEMOINS:
            assert temoin not in texte, (entree.action, temoin)


def test_ligne_rapprochee_entre_temps_proposition_perimee(demande_approchee, facture, acte_d,
                                                          utilisateur):
    ligne = demande_approchee.objet()
    proposition = _proposer(demande_approchee)
    rapprochement.rapprocher_manuellement(ligne, [(creance_payeur(acte_d), D("35.35"))],
                                          utilisateur)
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.PERIMEE
    with pytest.raises(ValidationError):
        services.accepter(proposition, utilisateur)
    assert Paiement.objects.filter(ligne_releve=ligne).count() == 1


def test_ligne_ignoree_perime_et_annule_la_demande(demande_approchee, utilisateur):
    ligne = demande_approchee.objet()
    rapprochement.ignorer(ligne, "virement personnel fictif", utilisateur)
    demande_approchee.refresh_from_db()
    assert demande_approchee.statut == StatutDemande.ANNULEE


def test_montant_different_jamais_valide_d_un_clic(facture, allume, utilisateur, client):
    (ligne,) = importer(("25.35", "VIR DUPON"))
    demande = demandes().get()
    proposition = _proposer(demande, mots="DUPON")
    assert proposition.valeur["partiel"] is True
    assert proposition.valeur_affichee.startswith("Répartir cette ligne sur la facture")
    assert "montant inférieur de 10,00 € au reste dû : paiement partiel ?"         in proposition.explication
    with pytest.raises(ValidationError, match="Répartir à la main"):
        services.accepter(proposition, utilisateur)
    assert not Paiement.objects.exists()
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.PROPOSEE
    # Le bouton mène à la répartition manuelle pré-remplie.
    client.force_login(utilisateur)
    html = client.get(reverse("paiements:assistant_ligne", args=[ligne.pk])).content.decode()
    url = reverse("paiements:rapprocher", args=[ligne.pk]) + f"?assistant={proposition.pk}"
    assert url in html and "Répartir à la main" in html
    assert reverse("paiements:assistant_valider", args=[proposition.pk]) not in html
    page = client.get(url).content.decode()
    assert "Montants pré-remplis d'après la proposition de l'assistant" in page
    assert 'value="25,35"' in page
    assert not Paiement.objects.exists()


def test_exemple_du_mode_simule(demande_approchee):
    services.traiter(demande_approchee)  # réponse d'exemple (ASSISTANT_SIMULE)
    (proposition,) = Proposition.objects.filter(demande=demande_approchee)
    assert "DUPOND Marie" in proposition.valeur_affichee
    sans_nom = importer(("35.35", "VIR INCONNU"))[-1]
    demande, _ = ia.demander_explication(sans_nom)
    services.traiter(demande)
    assert not Proposition.objects.filter(demande=demande).exists()


# --- Écrans --------------------------------------------------------------------------------------


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


def test_bloc_present_allume_absent_eteint(facture, connecte):
    (ligne,) = importer(("35.35", APPROCHE))
    url = reverse("paiements:rapprocher", args=[ligne.pk])
    assert f"assistant-ligne-{ligne.pk}" not in connecte.get(url).content.decode()
    assert connecte.get(reverse("paiements:assistant_ligne", args=[ligne.pk])).content == b""
    essais.allumer()
    page = connecte.get(url).content.decode()
    assert f'id="assistant-ligne-{ligne.pk}"' in page
    assert 'id="paiements-assistant-zone"' in page
    assert "Demander à l&#x27;assistant" in page or "Demander à l'assistant" in page


def test_demander_puis_proposition_puis_valider(facture, allume, connecte):
    (ligne,) = importer(("35.35", APPROCHE))
    demandes().update(statut=StatutDemande.ANNULEE)
    url_demander = reverse("paiements:assistant_demander", args=[ligne.pk])
    reponse_htmx = connecte.post(url_demander, {"suite": "/relances/revue/?etape=2"},
                                 HTTP_HX_REQUEST="true")
    assert reponse_htmx.status_code == 200
    assert reponse_htmx["HX-Trigger-After-Swap"] == "assistant-change"
    assert "L&#x27;assistant cherche" in reponse_htmx.content.decode() \
        or "L'assistant cherche" in reponse_htmx.content.decode()
    zone = connecte.get(reverse("paiements:assistant_zone") + f"?lignes={ligne.pk}",
                        HTTP_HX_REQUEST="true").content.decode()
    assert "every 4s" in zone and 'hx-swap-oob="true"' in zone
    demande = demandes().get(statut=StatutDemande.EN_ATTENTE)
    proposition = _proposer(demande)
    html = connecte.get(reverse("paiements:assistant_ligne", args=[ligne.pk])).content.decode()
    assert "L&#x27;assistant propose" in html or "L'assistant propose" in html
    assert facture.numero in html
    reponse_valider = connecte.post(reverse("paiements:assistant_valider", args=[proposition.pk]),
                                    {"suite": "/relances/revue/?etape=2"})
    assert reponse_valider.status_code == 302
    assert reponse_valider["Location"] == "/relances/revue/?etape=2"
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.RAPPROCHEE


def test_ignorer_en_htmx(demande_approchee, connecte):
    proposition = _proposer(demande_approchee)
    ligne = demande_approchee.objet()
    reponse_htmx = connecte.post(reverse("paiements:assistant_ignorer", args=[proposition.pk]),
                                 HTTP_HX_REQUEST="true")
    assert reponse_htmx.status_code == 200
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.IGNOREE
    ligne.refresh_from_db()
    assert ligne.statut == StatutLigne.A_RAPPROCHER
    assert "aucune facture" in reponse_htmx.content.decode() or "Demander" in \
        reponse_htmx.content.decode()


def test_suite_hors_application_refusee(demande_approchee, connecte):
    proposition = _proposer(demande_approchee)
    reponse_valider = connecte.post(reverse("paiements:assistant_valider", args=[proposition.pk]),
                                    {"suite": "https://exemple.invalid/"})
    assert reponse_valider["Location"].startswith("/relances/revue/")


def test_balises_pour_l_etape_2(facture, allume, rf, utilisateur):
    from django.template import Context, Template

    (ligne,) = importer(("35.35", APPROCHE))
    requete = rf.get("/relances/revue/?etape=2")
    requete.user = utilisateur
    gabarit = Template("{% load paiements_ecrans %}{% assistant_ligne ligne %}"
                       "{% zone_assistant_releve lignes %}")
    html = gabarit.render(Context({"ligne": ligne, "lignes": [ligne], "request": requete}))
    assert f'id="assistant-ligne-{ligne.pk}"' in html
    assert html.count('id="paiements-assistant-zone"') == 1
    assert "assistant-change from:body delay:400ms" in html


def test_a_verifier_presentation_propre():
    from apps.assistant import registre

    competence = registre.competence(ia.CODE)
    assert competence.presentation == "propre"
    assert competence.accepter is ia.accepter
