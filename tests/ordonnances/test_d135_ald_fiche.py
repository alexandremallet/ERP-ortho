"""Décision D135 (23/11/2026, question 31, réponse « b ») : un choix d'ALD fait à la main
synchronise l'ordonnance et la fiche du patient (« quand je coche ALD ou que ce soit cela
synchronise tout »). Données fictives, envois simulés, réponses de l'assistant simulées.

- ordonnance → fiche : case « Zone ALD » de la liste de contrôle, proposition de
  l'assistant validée (fenêtre « ALD / Hors ALD / Inconnu », zone lue sur le papier) ;
- fiche « inconnue » : écrite aussitôt ; fiche contraire : « Mettre la fiche à jour ? » ;
  « Inconnu » : rien ne change ;
- fiche → ordonnances : édition de la fiche, réponse du médecin ; un courrier en
  préparation perd la question ALD, un courrier parti ne change pas.
"""
import json
from datetime import date

import pytest
from django.urls import reverse

from apps.actes.models import Acte
from apps.assistant import essais
from apps.assistant import services as assistant
from apps.documents.models import StatutEnvoi
from apps.ordonnances import ald_fiche, demandes, ia, services
from apps.ordonnances.models import DemandeMedecin, Ordonnance, PointDemande, StatutDemande
from apps.referentiels.models import ALD, Lieu, ModeFacturation, Patient
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import renseigner

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
QUESTION_ALD = "rapport avec une ALD"
PROMPT = "Mettre la fiche à jour ?"


# --- Outils ------------------------------------------------------------------------------------


def _case(client, ordonnance, champ, valeur):
    return client.post(reverse("ordonnances:case", args=[ordonnance.pk, champ]),
                       {f"ordonnance-{ordonnance.pk}-{champ}": valeur}, **HX)


def _fiche(client, ordonnance) -> str:
    return client.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()


def _ald(patient) -> str:
    return Patient.objects.get(pk=patient.pk).ald


def _ordo(ordonnance) -> Ordonnance:
    return Ordonnance.objects.get(pk=ordonnance.pk)


def _acte(acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


def _completer(ordonnance, **cases):
    """Coche les autres cases sans passer par l'écran (la zone choisie est gardée)."""
    ordonnance = _ordo(ordonnance)
    cases.setdefault("zone_ald", ordonnance.zone_ald)
    return renseigner(ordonnance, **cases)


def _editer_fiche(client, patient, ald):
    reponse = client.post(reverse("referentiels:edition", args=["patient", patient.pk, "ald"]),
                          {"ald": ald}, **HX)
    assert reponse.status_code == 200, reponse.content.decode()[:500]


def lecture(**valeurs) -> dict:
    base = {nom: None for nom in ia.CHAMPS_TEXTE}
    base.update(signature_presente=False, mention_a_domicile=False, zone_ald="incertain",
                lisible=True)
    base.update(valeurs)
    return base


def lire(ordonnance, **valeurs) -> dict:
    """Lecture simulée de la photo ; rend les propositions ouvertes par champ."""
    demande = ia.demander_lecture(ordonnance)
    with essais.reponses_simulees({ia.CODE: lecture(**valeurs)}):
        demande = assistant.traiter(demande)
    assert demande.statut == "terminee", demande.message_erreur
    return {p.champ: p for p in assistant.propositions_de(ordonnance)}


@pytest.fixture
def allume(db):
    return essais.allumer()


@pytest.fixture
def dossier(lieu, creer_patient, creer_acte, importer, medecin):
    """Fabrique : patient (ALD de la fiche au choix), un acte, son ordonnance importée."""

    def _faire(ald, *, jour=None, patient=None):
        patient = patient or creer_patient(lieu, ald=ald)
        valeurs = {"prescripteur": medecin}
        if jour is not None:
            valeurs["date"] = jour
        acte = creer_acte(patient, **valeurs)
        ordonnance = importer(patient, actes=[acte], prescripteur=medecin)
        return patient, acte, ordonnance

    return _faire


# --- Ordonnance → fiche : la case « Zone ALD » de la liste de contrôle ------------------------


def test_fiche_inconnue_ecrite_aussitot(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    reponse = _case(connecte, ordonnance, "zone_ald", "ald")
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert f"La fiche de {patient.reference} est mise à jour : ALD oui." in html
    assert 'id="ald-fiche-' in html and 'hx-swap-oob="true"' in html
    assert "HX-Refresh" not in reponse  # pas encore contrôlée : rien d'autre à relire
    fiche = Patient.objects.get(pk=patient.pk)
    assert fiche.ald == ALD.OUI and fiche.ald_date is None  # la date n'est pas inventée
    assert _ordo(ordonnance).zone_ald_suit_fiche is False  # cochée à la main
    # Contrôle : la fiche et l'ordonnance concordent, aucune question au médecin.
    resultat = services.controler(_completer(ordonnance))
    assert resultat.conforme and resultat.question_ald is False
    assert _acte(acte).circuit == "C"
    assert demandes.preparer_demandes() == []


def test_hors_ald_coche_ecrit_non(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    _case(connecte, ordonnance, "zone_ald", "hors_ald")
    assert _ald(patient) == ALD.NON
    services.controler(_completer(ordonnance))
    assert _acte(acte).circuit == "D"


def test_journal_codes_seulement(connecte, dossier):  # noqa: F811
    patient, _, ordonnance = dossier(ALD.INCONNUE)
    _case(connecte, ordonnance, "zone_ald", "ald")
    entree = Journal.objects.get(action=ald_fiche.ACTION_FICHE, objet_id=patient.pk)
    assert entree.objet_type == "referentiels.patient"
    assert entree.detail == {"source": ald_fiche.SOURCE_CHOIX, "ordonnance": ordonnance.pk,
                             "decision": "D135"}
    assert entree.utilisateur is not None
    synchro = Journal.objects.get(action=ald_fiche.ACTION_SYNCHRO, objet_id=ordonnance.pk)
    assert synchro.detail == {"patient": patient.pk, "decision": "D135"}
    tout = json.dumps(list(Journal.objects.values_list("detail", flat=True)))
    assert patient.nom not in tout and patient.prenom not in tout


def test_fiche_identique_rien_ne_change(connecte, dossier):  # noqa: F811
    patient, _, ordonnance = dossier(ALD.OUI)
    html = _case(connecte, ordonnance, "zone_ald", "ald").content.decode()
    assert PROMPT not in html and "est mise à jour" not in html
    assert not Journal.objects.filter(action=ald_fiche.ACTION_FICHE).exists()


def test_case_apres_controle_recontrole_et_relit_l_ecran(connecte, dossier):  # noqa: F811
    """Ordonnance déjà contrôlée avec la question ALD (fiche inconnue) : cocher « Partie
    ALD » met la fiche à jour, recontrôle l'ordonnance et relit tout l'écran."""
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    renseigner(ordonnance, zone_ald="hors_ald")
    assert services.controler(ordonnance).question_ald is True
    reponse = _case(connecte, ordonnance, "zone_ald", "ald")
    assert reponse["HX-Refresh"] == "true"
    assert _ald(patient) == ALD.OUI
    o = _ordo(ordonnance)
    assert o.question_ald is False and o.verdict == "conforme"
    assert _acte(acte).circuit == "C"
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert f"La fiche de {patient.reference} est mise à jour : ALD oui." in page


@pytest.mark.parametrize("mode", [ModeFacturation.ETABLISSEMENT_PAR_PATIENT,
                                  ModeFacturation.ETABLISSEMENT_MENSUEL])
def test_dotation_globale_rien_ne_change(connecte, lieu, dossier, mode):  # noqa: F811
    Lieu.objects.filter(pk=lieu.pk).update(mode_facturation=mode)
    patient, _, ordonnance = dossier(ALD.INCONNUE)
    html = _case(connecte, ordonnance, "zone_ald", "ald").content.decode()
    assert _ald(patient) == ALD.INCONNUE
    assert PROMPT not in html and "est mise à jour" not in html


# --- Fiche contraire : confirmation sur place ---------------------------------------------------


def test_fiche_contraire_confirmation_oui(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.NON)
    html = _case(connecte, ordonnance, "zone_ald", "ald").content.decode()
    assert _ald(patient) == ALD.NON  # jamais écrasée en silence
    assert "La fiche du patient dit « ALD : non »" in html and PROMPT in html
    assert "Oui, mettre à jour" in html and "Non, poser la question au médecin" in html
    assert reverse("ordonnances:ald_fiche", args=[ordonnance.pk]) in html
    assert PROMPT in _fiche(connecte, ordonnance)  # toujours proposée tant qu'on n'a pas répondu

    reponse = connecte.post(reverse("ordonnances:ald_fiche", args=[ordonnance.pk]),
                            {"choix": "oui"})
    assert reponse.status_code == 302
    assert reponse["Location"].startswith(reverse("ordonnances:fiche", args=[ordonnance.pk]))
    assert _ald(patient) == ALD.OUI
    page = connecte.get(reponse["Location"]).content.decode()
    assert f"La fiche de {patient.reference} est mise à jour : ALD oui." in page
    assert PROMPT not in page
    resultat = services.controler(_completer(ordonnance))
    assert resultat.question_ald is False and _acte(acte).circuit == "C"


def test_fiche_contraire_confirmation_non(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.NON)
    _case(connecte, ordonnance, "zone_ald", "ald")
    reponse = connecte.post(reverse("ordonnances:ald_fiche", args=[ordonnance.pk]),
                            {"choix": "non"}, follow=True)
    assert "le courrier au médecin lui demandera" in reponse.content.decode()
    assert _ald(patient) == ALD.NON
    assert PROMPT not in _fiche(connecte, ordonnance)
    assert Journal.objects.filter(action=ald_fiche.ACTION_DESACCORD,
                                  objet_id=ordonnance.pk).exists()
    # Comportement d'avant D135 : désaccord → question au médecin, acte en attente.
    resultat = services.controler(_completer(ordonnance))
    assert resultat.question_ald is True and _acte(acte).circuit == "E"
    demande = demandes.preparer_demandes()[0]
    assert QUESTION_ALD in demandes.composer(demande).corps
    # Une nouvelle zone contraire repose la question.
    _case(connecte, ordonnance, "zone_ald", "hors_ald")
    assert PROMPT not in _fiche(connecte, ordonnance)  # concordante
    _case(connecte, ordonnance, "zone_ald", "ald")
    assert PROMPT in _fiche(connecte, ordonnance)


def test_confirmation_reponse_invalide(connecte, dossier):  # noqa: F811
    patient, _, ordonnance = dossier(ALD.NON)
    _case(connecte, ordonnance, "zone_ald", "ald")
    reponse = connecte.post(reverse("ordonnances:ald_fiche", args=[ordonnance.pk]),
                            {"choix": "peut-etre"}, follow=True)
    assert "Réponse attendue : oui ou non." in reponse.content.decode()
    assert _ald(patient) == ALD.NON
    assert connecte.get(reverse("ordonnances:ald_fiche", args=[ordonnance.pk])).status_code == 405


# --- Ordonnance → fiche : propositions de l'assistant -------------------------------------------


@pytest.mark.parametrize("choix,ald", [("ald", ALD.OUI), ("hors_ald", ALD.NON)])
def test_fenetre_trois_boutons_synchronise(allume, utilisateur, dossier, choix, ald):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    proposition = lire(ordonnance, zone_ald="pas_de_zone")["zone_ald"]
    assert proposition.choix
    assistant.accepter(proposition, utilisateur, choix)
    assert _ald(patient) == ald
    o = _ordo(ordonnance)
    assert o.zone_ald == choix and o.zone_ald_suit_fiche is True


def test_inconnu_ne_change_rien(allume, utilisateur, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    proposition = lire(ordonnance, zone_ald="pas_de_zone")["zone_ald"]
    assistant.accepter(proposition, utilisateur, "inconnu")
    assert _ald(patient) == ALD.INCONNUE
    o = _ordo(ordonnance)
    assert o.zone_ald == "hors_ald" and o.zone_ald_suit_fiche is True
    assert ald_fiche.etat(o).mode == ald_fiche.AUCUN
    assert not Journal.objects.filter(action=ald_fiche.ACTION_FICHE).exists()
    assert services.controler(_completer(o)).question_ald is True  # question au médecin


@pytest.mark.parametrize("reponse,circuit", [(True, "C"), (False, "D")])
def test_inconnu_puis_reponse_du_medecin_debloque(allume, utilisateur, dossier, reponse,  # noqa: F811
                                                  circuit):
    """« Inconnu » : la zone n'est pas imposée par le papier ; la réponse du médecin sur
    l'ALD la fixe (avant D135, « ALD : oui » laissait l'acte « ALD à préciser »)."""
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    proposition = lire(ordonnance, zone_ald="pas_de_zone")["zone_ald"]
    assistant.accepter(proposition, utilisateur, "inconnu")
    services.controler(_completer(ordonnance))
    point = demandes.preparer_demandes()[0].points.get()
    demandes.repondre_ald(point, reponse, utilisateur)
    assert _ald(patient) == (ALD.OUI if reponse else ALD.NON)
    o = _ordo(ordonnance)
    assert o.zone_ald == ("ald" if reponse else "hors_ald") and o.question_ald is False
    assert _acte(acte).circuit == circuit
    assert demandes.preparer_demandes() == []  # plus rien à redemander


def test_zone_lue_sur_le_papier_validee_compte_comme_un_choix(allume, utilisateur,  # noqa: F811
                                                               dossier):
    patient, _, ordonnance = dossier(ALD.INCONNUE)
    proposition = lire(ordonnance, zone_ald="hors_ald")["zone_ald"]
    assistant.accepter(proposition, utilisateur)
    assert _ald(patient) == ALD.NON
    assert _ordo(ordonnance).zone_ald_suit_fiche is False  # lue sur le papier


def test_proposition_non_validee_ne_synchronise_rien(allume, dossier):
    patient, _, ordonnance = dossier(ALD.INCONNUE)
    assert "zone_ald" in lire(ordonnance, zone_ald="ald")
    assert _ald(patient) == ALD.INCONNUE and _ordo(ordonnance).zone_ald == ""


def test_zone_lue_contraire_confirmation_dans_la_liste(allume, connecte, utilisateur,  # noqa: F811
                                                      dossier):
    patient, _, ordonnance = dossier(ALD.NON)
    proposition = lire(ordonnance, zone_ald="ald")["zone_ald"]
    assistant.accepter(proposition, utilisateur)
    assert _ald(patient) == ALD.NON
    assert ald_fiche.etat(ordonnance).a_confirmer
    fragment = connecte.get(reverse("ordonnances:cases", args=[ordonnance.pk]), **HX)
    assert PROMPT in fragment.content.decode()


def test_zone_reprise_de_la_fiche_suit_la_fiche(allume, utilisateur, dossier):  # noqa: F811
    patient, _, ordonnance = dossier(ALD.OUI)
    proposition = lire(ordonnance, zone_ald="pas_de_zone")["zone_ald"]
    assert ia.REPERE_FICHE in proposition.explication
    assistant.accepter(proposition, utilisateur)
    o = _ordo(ordonnance)
    assert o.zone_ald == "ald" and o.zone_ald_suit_fiche is True


# --- Fiche → ordonnances : édition de la fiche du patient ---------------------------------------


def test_fiche_editee_courrier_en_preparation_perd_la_question(connecte, dossier, donnees):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    renseigner(ordonnance, zone_ald="ald", signature_presente=False)
    services.controler(ordonnance)
    demande = demandes.preparer_demandes()[0]
    ancien = demandes.preparer_envoi(demande)
    assert QUESTION_ALD in ancien.corps and "signature" in ancien.corps

    _editer_fiche(connecte, patient, "oui")

    o = _ordo(ordonnance)
    assert o.question_ald is False and o.non_conformites == ["signature_absente"]
    point = PointDemande.objects.get(demande=demande)
    assert point.actif and point.question_ald is False
    ancien.refresh_from_db()
    assert ancien.statut == StatutEnvoi.ANNULE  # rien n'était parti
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.A_ENVOYER
    assert demande.envoi.statut == StatutEnvoi.A_CONFIRMER
    assert QUESTION_ALD not in demande.envoi.corps and "signature" in demande.envoi.corps
    assert _acte(acte).circuit == "E"  # la signature manque toujours


def test_fiche_editee_seule_question_acte_debloque(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    renseigner(ordonnance, zone_ald="ald")
    services.controler(ordonnance)
    demande = demandes.preparer_demandes()[0]
    _editer_fiche(connecte, patient, "oui")
    assert _acte(acte).circuit == "C"
    assert not PointDemande.objects.filter(demande=demande, actif=True).exists()
    assert DemandeMedecin.objects.get(pk=demande.pk).statut == StatutDemande.ANNULEE


def test_fiche_editee_courrier_parti_inchange(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    renseigner(ordonnance, zone_ald="ald", signature_presente=False)
    services.controler(ordonnance)
    demande = demandes.preparer_demandes()[0]
    envoi = demandes.preparer_envoi(demande)
    connecte.post(reverse("ordonnances:confirmer_envoi", args=[demande.pk, envoi.pk]))
    demande.refresh_from_db()
    assert demande.statut == StatutDemande.ENVOYEE
    corps = demande.corps

    _editer_fiche(connecte, patient, "oui")

    demande.refresh_from_db()
    envoi.refresh_from_db()
    assert demande.corps == corps and QUESTION_ALD in corps
    assert envoi.statut == StatutEnvoi.ENVOYE
    point = PointDemande.objects.get(demande=demande)
    assert point.question_ald is True and point.ald_repondue_le is not None  # réglée
    assert point.actif  # l'ordonnance signée est toujours attendue
    assert _ordo(ordonnance).question_ald is False


def test_fiche_editee_zone_choisie_suit_la_fiche(connecte, dossier):  # noqa: F811
    patient, acte, ordonnance = dossier(ALD.INCONNUE)
    services.enregistrer_case(ordonnance, "zone_ald", "hors_ald", zone_suit_fiche=True)
    services.controler(_completer(ordonnance))
    assert _ordo(ordonnance).question_ald is True
    _editer_fiche(connecte, patient, "oui")
    o = _ordo(ordonnance)
    assert o.zone_ald == "ald" and o.question_ald is False
    assert _acte(acte).circuit == "C" and _acte(acte).zone_ald_ordonnance == "ald"


def test_fiche_editee_zone_du_papier_gardee(connecte, dossier):  # noqa: F811
    """Zone lue sur le papier (ou cochée à la main) : elle ne suit pas la fiche ; le
    désaccord est recontrôlé (question au médecin) et la confirmation est proposée."""
    patient, acte, ordonnance = dossier(ALD.NON)
    renseigner(ordonnance, zone_ald="hors_ald")
    services.controler(ordonnance)
    assert _acte(acte).circuit == "D"
    _editer_fiche(connecte, patient, "oui")
    o = _ordo(ordonnance)
    assert o.zone_ald == "hors_ald" and o.question_ald is True
    assert _acte(acte).circuit == "E"
    assert PROMPT in _fiche(connecte, ordonnance)


def test_fiche_editee_ordonnance_pas_encore_controlee(connecte, dossier):  # noqa: F811
    patient, _, ordonnance = dossier(ALD.INCONNUE)
    _editer_fiche(connecte, patient, "oui")
    o = _ordo(ordonnance)
    assert o.verdict == "a_controler" and o.controlee_le is None


def test_choix_sur_une_ordonnance_recontrole_les_autres(connecte, dossier):  # noqa: F811
    """Deux ordonnances du même patient : le choix fait sur la seconde met la fiche à jour,
    la première est recontrôlée et sa question disparaît du courrier en préparation."""
    patient, acte_1, premiere = dossier(ALD.INCONNUE)
    renseigner(premiere, zone_ald="ald", signature_presente=False)
    services.controler(premiere)
    demande = demandes.preparer_demandes()[0]
    assert QUESTION_ALD in demandes.composer(demande).corps

    _, acte_2, seconde = dossier(None, patient=patient, jour=date(2026, 3, 9))
    _case(connecte, seconde, "zone_ald", "ald")

    assert _ald(patient) == ALD.OUI
    assert _ordo(premiere).question_ald is False
    assert QUESTION_ALD not in demandes.composer(demande).corps
    assert "signature" in demandes.composer(demande).corps
