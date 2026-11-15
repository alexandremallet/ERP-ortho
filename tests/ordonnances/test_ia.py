"""Assistant : lecture de l'ordonnance photographiée (décision D60). Données fictives,
réponses du modèle simulées (``apps.assistant.essais``) : aucun appel réseau."""
import hashlib
import json
import logging
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.assistant import essais, images
from apps.assistant import services as assistant
from apps.assistant.models import DemandeIA, ParametresIA, Proposition
from apps.ordonnances import demandes, ia, services
from apps.ordonnances.models import ModeLibelle, Ordonnance, ParametresOrdonnances, Verdict
from apps.referentiels.models import ALD, Contact, Patient, TypeContact
from apps.socle.models import Journal
from connecteurs.ia import ImageIA, ReponseIA
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import IMAGE, renseigner

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4\n% ordonnance fictive\n%%EOF\n"
TEMOIN = "TEMOIN-CONFIDENTIEL-ORDO-7731"  # ne doit JAMAIS apparaître dans un journal
HX = {"HTTP_HX_REQUEST": "true"}


def lecture(**valeurs) -> dict:
    """Réponse du modèle, schéma complet ; rien de lu par défaut."""
    base = {nom: None for nom in ia.CHAMPS_TEXTE}
    base.update(signature_presente=False, mention_a_domicile=False, zone_ald="incertain",
                lisible=True)
    base.update(valeurs)
    return base


def reponse(donnees: dict) -> ReponseIA:
    return ReponseIA(texte=json.dumps(donnees), donnees=donnees, duree_ms=1,
                     jetons_entree=None, jetons_sortie=None, modele="simulé", simule=True)


def interpreter(ordonnance, **valeurs) -> dict:
    """{champ : proposition} rendues par la compétence pour cette lecture."""
    demande = DemandeIA(competence=ia.CODE, objet_type=ia.OBJET_TYPE, objet_id=ordonnance.pk)
    return {p.champ: p for p in ia.interpreter(demande, reponse(lecture(**valeurs)))}


def lire(ordonnance, **valeurs):
    """Pipeline complet : demande en file, traitement avec la réponse simulée."""
    demande = ia.demander_lecture(ordonnance)
    assert demande is not None
    with essais.reponses_simulees({ia.CODE: lecture(**valeurs)}) as client:
        demande = assistant.traiter(demande)
    assert demande.statut == "terminee", demande.message_erreur
    return client


def ouvertes(ordonnance) -> dict:
    return {p.champ: p for p in assistant.propositions_de(ordonnance)}


@pytest.fixture
def allume(db):
    return essais.allumer()


@pytest.fixture
def patient(lieu, creer_patient, medecin):
    return creer_patient(lieu, medecin=medecin)


@pytest.fixture
def acte(patient, creer_acte, medecin):
    return creer_acte(patient, prescripteur=medecin)


@pytest.fixture
def ordonnance(importer, patient, acte):
    """Ordonnance photographiée, sans prescripteur ni case cochée."""
    return importer(patient, actes=[acte], date_ordonnance=None)


def _intitule(ordonnance) -> str:
    return services.intitules_actes(ordonnance)[0]


# --- Déclenchement -----------------------------------------------------------------------------


def test_import_met_la_lecture_en_file(allume, ordonnance):
    demande = DemandeIA.objects.get(competence=ia.CODE)
    assert demande.cle == f"ordonnances.lecture:{ordonnance.pk}"
    assert (demande.objet_type, demande.objet_id) == ("ordonnances.ordonnance", ordonnance.pk)
    assert demande.statut == "en_attente"
    assert demande.entree == {}  # jamais d'image dans la demande


def test_eteint_rien_n_est_demande_ni_affiche(connecte, ordonnance):  # noqa: F811
    assert not DemandeIA.objects.exists()
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "L&#x27;assistant propose" not in page and "assistant propose" not in page
    assert "Relire avec l" not in page and "Tout accepter et contrôler" not in page
    assert "assistant-change" not in page


def test_l_import_reussit_meme_si_la_mise_en_file_leve(allume, importer, patient, monkeypatch,
                                                       caplog):
    def panne(*args, **kwargs):
        raise RuntimeError(TEMOIN)

    monkeypatch.setattr("apps.assistant.services.demander", panne)
    with caplog.at_level(logging.INFO):
        ordonnance = importer(patient)
    assert Ordonnance.objects.filter(pk=ordonnance.pk).exists()
    assert ordonnance.verdict == Verdict.A_CONTROLER
    assert not DemandeIA.objects.exists()
    assert TEMOIN not in caplog.text and "RuntimeError" in caplog.text


def test_un_pdf_n_est_pas_mis_en_file(allume, importer, patient):
    importer(patient, contenu=PDF, nom="ordonnance.pdf")
    assert not DemandeIA.objects.exists()


def test_ordonnance_corrigee_recue_est_lue_aussi(allume, ordonnance_controlee, patient, acte,
                                                 medecin):
    initiale, _ = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                                       signature_presente=False)
    demande_medecin = demandes.preparer_demandes()[0]
    point = demande_medecin.points.get()
    corrigee = demandes.recevoir_ordonnance_corrigee(point, IMAGE, nom="corrigee.png")
    assert DemandeIA.objects.filter(competence=ia.CODE, objet_id=corrigee.pk,
                                    cle=ia.cle(corrigee)).exists()


def test_relire_ne_cree_pas_de_doublon(allume, ordonnance):
    assert ia.demander_lecture(ordonnance) == DemandeIA.objects.get(competence=ia.CODE)
    assert DemandeIA.objects.count() == 1


# --- preparer ------------------------------------------------------------------------------------


def test_preparer_reduit_l_image_consigne_et_schema(allume, ordonnance):
    recu = []

    def reducteur(contenu, type_mime, cote_max):
        recu.append((contenu, type_mime, cote_max))
        return ImageIA(b"\x89PNG-reduite", "image/png")

    demande = DemandeIA.objects.get(competence=ia.CODE)
    with images.reducteur_impose(reducteur):
        with essais.reponses_simulees({ia.CODE: lecture()}) as client:
            demande = assistant.traiter(demande)
    assert recu == [(IMAGE, "image/png", ia.COTE_IMAGE)] and ia.COTE_IMAGE == 1100
    (requete,) = client.requetes
    assert requete.images == (ImageIA(b"\x89PNG-reduite", "image/png"),)
    assert requete.systeme == ia.CONSIGNE and requete.schema == ia.SCHEMA
    assert requete.max_jetons == 400 and requete.raisonnement is False
    assert set(ia.SCHEMA["required"]) == set(ia.SCHEMA["properties"])
    assert ia.SCHEMA["additionalProperties"] is False
    demande.refresh_from_db()
    assert demande.entree == {}
    assert "PNG" not in json.dumps(demande.entree) + json.dumps(demande.resultat)


def test_pdf_message_simple_sans_nouvel_essai(allume, importer, patient):
    ordonnance = importer(patient, contenu=PDF, nom="ordonnance.pdf")
    demande = assistant.demander(ia.CODE, objet=ordonnance, cle=ia.cle(ordonnance))
    with essais.reponses_simulees({ia.CODE: lecture()}) as client:
        demande = assistant.traiter(demande)
    assert client.requetes == []  # le modèle n'est pas dérangé
    assert demande.statut == "echec"
    assert demande.message_erreur == ia.MESSAGE_PAS_UNE_PHOTO
    assert demande.essais == 1  # erreur définitive du socle : un seul passage
    assert assistant.traiter_file() == 0  # aucun nouvel essai en file


def test_fichier_altere_message_simple(allume, ordonnance):
    ordonnance.document.chemin_absolu.write_bytes(IMAGE + b"modifie")
    demande = DemandeIA.objects.get(competence=ia.CODE)
    with essais.reponses_simulees({ia.CODE: lecture()}) as client:
        demande = assistant.traiter(demande)
    assert client.requetes == [] and demande.statut == "echec"
    assert demande.message_erreur == ia.MESSAGE_FICHIER_ALTERE


# --- Lecture des valeurs ---------------------------------------------------------------------


@pytest.mark.parametrize("texte,attendu", [
    ("12 mars 2026", date(2026, 3, 12)),
    ("03/03/2026", date(2026, 3, 3)),
    ("2026-03-12", date(2026, 3, 12)),
    ("1er avril 2026", date(2026, 4, 1)),
    ("Le jeudi 12 mars 2026", date(2026, 3, 12)),
    ("12 févr. 2026", date(2026, 2, 12)),
    ("3.3.26", date(2026, 3, 3)),
    ("03/03/40", date(1940, 3, 3)),
    ("illisible", None),
    ("31/02/2026", None),
    ("mars 2026", None),
    ("", None),
    (None, None),
])
def test_lire_date(texte, attendu):
    assert ia.lire_date(texte) == attendu


@pytest.mark.parametrize("nom,prenom,medecin,attendu", [
    ("Alexis REGULFICTIF", None, True, ("REGULFICTIF", "Alexis")),
    ("Dr Alexis REGULFICTIF", None, True, ("REGULFICTIF", "Alexis")),
    ("REGULFICTIF", "Alexis", True, ("REGULFICTIF", "Alexis")),
    ("Alexis REGULFICTIF", "Alexis", True, ("REGULFICTIF", "Alexis")),
    ("Alexis Regulfictif", None, True, ("Regulfictif", "Alexis")),
    ("Alexis Regulfictif", None, False, ("Alexis Regulfictif", "")),
    (None, "Paul EXEMPLE", False, ("EXEMPLE", "Paul")),
    ("Jean-Paul DE LA FICTION", None, False, ("DE LA FICTION", "Jean-Paul")),
    (None, None, False, ("", "")),
])
def test_separer_nom_et_prenom(nom, prenom, medecin, attendu):
    assert ia.separer_nom(nom, prenom, prenom_d_abord=medecin) == attendu


@pytest.mark.parametrize("texte,attendu", [
    ("10101234567", "10101234567"), ("1 0101 234 567", "10101234567"),
    ("1234", None), ("101012345678", None), (None, None), ("illisible", None),
])
def test_lire_rpps(texte, attendu):
    assert ia.lire_rpps(texte) == attendu


# --- interpreter : table de cas --------------------------------------------------------------


def test_date_lue_en_toutes_lettres(ordonnance):
    p = interpreter(ordonnance, date_ordonnance="12 mars 2026")["date_ordonnance"]
    assert p.valeur == "2026-03-12" and p.valeur_affichee == "12/03/2026"
    assert "12 mars 2026" in p.explication


def test_date_illisible_aucune_proposition(ordonnance):
    assert "date_ordonnance" not in interpreter(ordonnance, date_ordonnance="illisible")


def test_valeurs_identiques_aucune_proposition(ordonnance, patient):
    services.enregistrer_case(ordonnance, "date_ordonnance", date(2026, 3, 12))
    services.enregistrer_case(ordonnance, "signature_presente", True)
    services.enregistrer_case(ordonnance, "zone_ald", "hors_ald")
    services.enregistrer_case(ordonnance, "mention_a_domicile", True)
    services.enregistrer_case(ordonnance, "patient_identifie", True)
    projets = interpreter(ordonnance, date_ordonnance="12/03/2026", signature_presente=True,
                          zone_ald="hors_ald", mention_a_domicile=True,
                          patient_nom=patient.nom.upper(), patient_prenom=patient.prenom)
    for champ in ("date_ordonnance", "signature_presente", "zone_ald", "mention_a_domicile",
                  "patient_identifie"):
        assert champ not in projets, champ


def test_valeur_differente_proposee_avec_explication(ordonnance):
    services.enregistrer_case(ordonnance, "date_ordonnance", date(2026, 3, 1))
    services.enregistrer_case(ordonnance, "signature_presente", False)
    projets = interpreter(ordonnance, date_ordonnance="12 mars 2026", signature_presente=True)
    assert projets["date_ordonnance"].valeur == "2026-03-12"
    assert "lit autre chose" in projets["date_ordonnance"].explication
    assert "01/03/2026" in projets["date_ordonnance"].explication
    assert projets["signature_presente"].valeur is True
    assert "lit autre chose" in projets["signature_presente"].explication


def test_case_vide_proposee_sans_dire_autre_chose(ordonnance):
    p = interpreter(ordonnance, signature_presente=True)["signature_presente"]
    assert p.valeur is True and p.valeur_affichee == "Oui"
    assert "autre chose" not in p.explication


@pytest.mark.parametrize("zone,attendu", [
    ("ald", "ald"), ("hors_ald", "hors_ald"), ("incertain", None),
])
def test_zone_ald(ordonnance, zone, attendu):
    projets = interpreter(ordonnance, zone_ald=zone)
    if attendu is None:
        assert "zone_ald" not in projets
    else:
        assert projets["zone_ald"].valeur == attendu


# Décision D80 : ordonnance sans partie ni mention ALD → fiche du patient, sinon choix.
@pytest.mark.parametrize("ald,attendu,affiche", [
    (ALD.OUI, "ald", "ALD"), (ALD.NON, "hors_ald", "Hors ALD"),
])
def test_sans_zone_la_fiche_du_patient_decide(ordonnance, patient, ald, attendu, affiche):
    Patient.objects.filter(pk=patient.pk).update(ald=ald)
    p = interpreter(ordonnance, zone_ald="pas_de_zone")["zone_ald"]
    assert p.valeur == attendu and p.valeur_affichee == affiche
    assert "d'après la fiche du patient" in p.explication


def test_sans_zone_ni_information_l_utilisateur_choisit(allume, ordonnance, patient,
                                                        utilisateur):  # noqa: F811
    Patient.objects.filter(pk=patient.pk).update(ald=ALD.INCONNUE)
    p = interpreter(ordonnance, zone_ald="pas_de_zone")["zone_ald"]
    assert p.valeur == {"choix": [["ald", "ALD"], ["hors_ald", "Hors ALD"],
                                  ["inconnu", "Inconnu"]]}
    lire(ordonnance, zone_ald="pas_de_zone", signature_presente=True)
    choix = ouvertes(ordonnance)["zone_ald"]
    assert choix.choix == [("ald", "ALD"), ("hors_ald", "Hors ALD"), ("inconnu", "Inconnu")]
    # Rien n'est pré-coché : ni « Tout accepter », ni « Accepter » sans réponse.
    assert choix not in ia.propositions_acceptables(ordonnance)
    ia.tout_accepter(ordonnance, utilisateur)
    assert assistant.tout_accepter(ordonnance, utilisateur) == []
    choix.refresh_from_db()
    assert choix.ouverte and Ordonnance.objects.get(pk=ordonnance.pk).zone_ald == ""
    with pytest.raises(ValidationError, match="Choisissez"):
        assistant.accepter(choix, utilisateur)
    # « Inconnu » : la question ALD reste ouverte pour le courrier au médecin.
    assistant.accepter(choix, utilisateur, "inconnu")
    choix.refresh_from_db()
    assert choix.statut == "acceptee" and choix.valeur_retenue == "inconnu"
    o = Ordonnance.objects.get(pk=ordonnance.pk)
    assert o.zone_ald == "hors_ald"
    renseigner(o, zone_ald="hors_ald")
    assert services.controler(o).question_ald is True


def test_choix_ald_par_l_ecran_trois_boutons(allume, connecte, ordonnance, patient):  # noqa: F811
    Patient.objects.filter(pk=patient.pk).update(ald=ALD.INCONNUE)
    lire(ordonnance, zone_ald="pas_de_zone")
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    for libelle in (">ALD</button>", ">Hors ALD</button>", ">Inconnu</button>"):
        assert libelle in page
    choix = ouvertes(ordonnance)["zone_ald"]
    reponse = connecte.post(reverse("assistant:accepter", args=[choix.pk]),
                            {"valeur": "ald"}, **HX)
    assert reponse.status_code == 200
    assert Ordonnance.objects.get(pk=ordonnance.pk).zone_ald == "ald"


def test_inconnu_refuse_si_l_ald_suit_l_ordonnance(allume, ordonnance, patient,
                                                   utilisateur):  # noqa: F811
    Patient.objects.filter(pk=patient.pk).update(ald=ALD.INCONNUE)
    parametres = ParametresOrdonnances.charger()
    parametres.ald_inconnue_suit_ordonnance = True
    parametres.save()
    lire(ordonnance, zone_ald="pas_de_zone")
    choix = ouvertes(ordonnance)["zone_ald"]
    with pytest.raises(ValidationError, match="choisissez « ALD » ou « Hors ALD »"):
        assistant.accepter(choix, utilisateur, "inconnu")
    assert Ordonnance.objects.get(pk=ordonnance.pk).zone_ald == ""


def test_sans_zone_deja_choisie_rien_n_est_demande(ordonnance, patient):
    Patient.objects.filter(pk=patient.pk).update(ald=ALD.INCONNUE)
    services.enregistrer_case(ordonnance, "zone_ald", "ald")
    assert "zone_ald" not in interpreter(ordonnance, zone_ald="pas_de_zone")


def test_mention_a_domicile(ordonnance):
    assert interpreter(ordonnance, mention_a_domicile=True)["mention_a_domicile"].valeur is True
    assert "mention_a_domicile" not in interpreter(ordonnance, mention_a_domicile=False)


def test_photo_illisible_une_seule_information(ordonnance):
    projets = interpreter(ordonnance, lisible=False, signature_presente=True,
                          date_ordonnance="12/03/2026")
    assert list(projets) == ["info_illisible"]
    assert "refaites-la ou saisissez à la main" in projets["info_illisible"].valeur_affichee


def test_patient_nom_et_prenom_meles(ordonnance, patient):
    projets = interpreter(ordonnance,
                          patient_nom=f"{patient.prenom} {patient.nom.upper()}",
                          patient_naissance=patient.date_naissance.strftime("%d/%m/%Y"))
    assert projets["patient_identifie"].valeur is True
    assert "info_patient" not in projets


def test_patient_sans_prenom_non_identifie(ordonnance, patient):
    p = interpreter(ordonnance, patient_nom=patient.nom.upper())["patient_identifie"]
    assert p.valeur is False and "prénom" in p.explication


def test_patient_different_information_seulement(allume, ordonnance, patient, utilisateur):  # noqa: F811
    projets = interpreter(ordonnance, patient_nom="EXEMPLE", patient_prenom="Paul")
    info = projets["info_patient"]
    assert "EXEMPLE Paul" in info.valeur_affichee and patient.reference in info.valeur_affichee
    assert "rangée au bon endroit" in info.valeur_affichee
    assert "patient_identifie" not in projets  # jamais « oui » pour un autre nom
    lire(ordonnance, patient_nom="EXEMPLE", patient_prenom="Paul")
    proposition = ouvertes(ordonnance)["info_patient"]
    with pytest.raises(ValidationError):
        assistant.accepter(proposition, utilisateur)
    proposition.refresh_from_db()
    assert proposition.statut == "proposee"
    assert Ordonnance.objects.get(pk=ordonnance.pk).patient_id == patient.pk
    assistant.ignorer(proposition, utilisateur)


def test_date_de_naissance_differente_information(ordonnance, patient):
    projets = interpreter(ordonnance, patient_nom=patient.nom.upper(),
                          patient_prenom=patient.prenom, patient_naissance="01/01/1901")
    assert "info_naissance" in projets and "patient_identifie" not in projets


def test_medecin_trouve_par_rpps(ordonnance, creer_medecin):
    autre = creer_medecin(rpps="10101234567")
    projets = interpreter(ordonnance, medecin_nom="NOMMALLU", medecin_prenom="X",
                          rpps="1010 123 4567")
    p = projets["prescripteur"]
    assert p.valeur == autre.pk and "RPPS" in p.explication
    assert projets["prescripteur_identifie"].valeur is True


def test_medecin_trouve_par_nom_sans_accents_ni_majuscules(ordonnance):
    medecin = Contact.objects.create(type=TypeContact.MEDECIN, nom="Écrivainfictif",
                                     prenom="Hélène")
    projets = interpreter(ordonnance, medecin_nom="Hélène ECRIVAINFICTIF")
    assert projets["prescripteur"].valeur == medecin.pk
    assert ia.CHAMP_CREER_MEDECIN not in projets


def test_medecin_introuvable_fiche_a_relire_rpps_invalide_ignore(allume, ordonnance):
    # Décision D79 : plus de création directe ; une fiche à relire, déposée après lecture.
    projets = interpreter(ordonnance, medecin_nom="Alexis REGULFICTIF", rpps="1234")
    assert ia.CHAMP_CREER_MEDECIN not in projets and "prescripteur" not in projets
    valeurs, explication = ia.medecin_a_relire(
        ordonnance, lecture(medecin_nom="Alexis REGULFICTIF", rpps="1234"))
    assert valeurs == {"type": "medecin", "nom": "REGULFICTIF", "prenom": "Alexis", "rpps": ""}
    assert "absent du logiciel" in explication
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF", rpps="1234")
    fiche = ouvertes(ordonnance)["fiche:contact:prescripteur"]
    assert fiche.a_relire and fiche.valeur_affichee == "Dr Alexis REGULFICTIF"
    assert fiche.valeur["cibles"] == {"ordonnance": ordonnance.pk,
                                      "patient": ordonnance.patient_id,
                                      "lieu": ordonnance.patient.lieu_de_vie_id}
    assert not Contact.objects.filter(nom="REGULFICTIF").exists()


def test_plusieurs_medecins_du_meme_nom_fiche_a_relire_avec_homonymes(allume, connecte,  # noqa: F811
                                                                      ordonnance):
    for prenom in ("Alexis", "Alexis"):
        Contact.objects.create(type=TypeContact.MEDECIN, nom="Regulfictif", prenom=prenom)
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF")
    fiche = ouvertes(ordonnance)["fiche:contact:prescripteur"]
    assert "Plusieurs fiches" in fiche.explication
    page = connecte.get(fiche.url_relecture).content.decode()
    assert page.count('name="existant"') == 2


def test_medecin_different_du_prescripteur_rattache(ordonnance, medecin):
    services.enregistrer_case(ordonnance, "prescripteur", medecin)
    projets = interpreter(ordonnance, medecin_nom="AUTREFICTIF", medecin_prenom="Claude")
    info = projets["info_medecin"]
    assert "autre médecin" in info.valeur_affichee and "AUTREFICTIF" in info.valeur_affichee
    assert "prescripteur" not in projets and ia.CHAMP_CREER_MEDECIN not in projets


def test_rpps_propose_pour_le_prescripteur_rattache(ordonnance, medecin):
    services.enregistrer_case(ordonnance, "prescripteur", medecin)
    projets = interpreter(ordonnance, medecin_nom=medecin.nom.upper(),
                          medecin_prenom=medecin.prenom, rpps="10101234567")
    p = projets[f"{ia.PREFIXE_RPPS}{medecin.pk}"]
    assert p.valeur == "10101234567"
    assert "info_medecin" not in projets and "prescripteur" not in projets


def test_libelle_conforme_ou_non_avec_le_texte_lu(ordonnance):
    intitule = _intitule(ordonnance)
    oui = interpreter(ordonnance, texte_prescription=f"{intitule.upper()}, à domicile")
    assert oui["libelle_conforme"].valeur is True
    assert "lu : « " in oui["libelle_conforme"].explication
    assert oui["indication"].valeur == f"{intitule.upper()}, à domicile"
    non = interpreter(ordonnance, texte_prescription="Bilan de la déglutition")
    assert non["libelle_conforme"].valeur is False
    assert "lu : « Bilan de la déglutition »" in non["libelle_conforme"].explication


def test_libelle_suit_le_parametre(ordonnance):
    parametres = ParametresOrdonnances.charger()
    parametres.mode_libelle = ModeLibelle.LIBELLE_NGAP
    parametres.save()
    ngap = parametres.libelle_ngap
    assert interpreter(ordonnance, texte_prescription=ngap)["libelle_conforme"].valeur is True
    parametres.mode_libelle = ModeLibelle.LES_DEUX
    parametres.save()
    assert interpreter(ordonnance, texte_prescription=ngap)["libelle_conforme"].valeur is False
    deux = f"{ngap} : {_intitule(ordonnance)}"
    assert interpreter(ordonnance, texte_prescription=deux)["libelle_conforme"].valeur is True


def test_indication_identique_non_reproposee(ordonnance):
    services.enregistrer_case(ordonnance, "indication", "Bilan de la déglutition")
    assert "indication" not in interpreter(ordonnance,
                                           texte_prescription="bilan de la DEGLUTITION")


# --- accepter --------------------------------------------------------------------------------


def _empreinte(ordonnance) -> str:
    return hashlib.sha256(ordonnance.document.chemin_absolu.read_bytes()).hexdigest()


def test_accepter_applique_chaque_case_par_le_service(allume, ordonnance, patient, utilisateur,  # noqa: F811
                                                      caplog):
    avant = _empreinte(ordonnance)
    intitule = _intitule(ordonnance)
    texte = f"{intitule} {TEMOIN}"
    with caplog.at_level(logging.DEBUG):
        lire(ordonnance, date_ordonnance="20 février 2026", signature_presente=True,
             mention_a_domicile=True, zone_ald="hors_ald", texte_prescription=texte,
             patient_nom=patient.nom.upper(), patient_prenom=patient.prenom,
             medecin_nom=f"Alexis {TEMOIN.split('-')[0]}FICTIF")
        propositions = ouvertes(ordonnance)
        assert set(propositions) >= {"signature_presente", "mention_a_domicile", "zone_ald",
                                     "libelle_conforme", "patient_identifie",
                                     "prescripteur_identifie", "date_ordonnance", "indication"}
        assert "fiche:contact:prescripteur" in propositions  # médecin inconnu : à relire
        for proposition in propositions.values():
            if not proposition.a_relire:
                assistant.accepter(proposition, utilisateur)
    o = Ordonnance.objects.get(pk=ordonnance.pk)
    assert (o.signature_presente, o.mention_a_domicile, o.zone_ald, o.libelle_conforme,
            o.patient_identifie, o.prescripteur_identifie, o.date_ordonnance, o.indication) == (
        True, True, "hors_ald", True, True, True, date(2026, 2, 20), texte)
    # L'assistant ne lance jamais le contrôle lui-même.
    assert o.verdict == Verdict.A_CONTROLER
    # Mêmes traces que l'écran : la case, jamais sa valeur.
    traces = Journal.objects.filter(objet_type="ordonnances.ordonnance", objet_id=o.pk)
    champs = set(traces.filter(action=services.ACTION_CASE).values_list("detail__champ",
                                                                       flat=True))
    assert champs >= {"signature_presente", "zone_ald", "date_ordonnance", "libelle_conforme"}
    assert traces.filter(action=services.ACTION_CHAMP, detail__champ="indication").exists()
    tout = json.dumps(list(Journal.objects.values_list("detail", flat=True)), ensure_ascii=False)
    assert TEMOIN not in tout and patient.nom not in tout
    assert TEMOIN not in caplog.text and patient.nom not in caplog.text
    # Le fichier de l'ordonnance n'a pas bougé.
    assert _empreinte(o) == avant == o.document.empreinte


def _relire_et_creer(connecte, fiche, **corrections):  # noqa: F811
    valeurs = {**fiche.valeur["valeurs"], **corrections}
    return connecte.post(reverse("referentiels:fiche_a_relire_creer", args=[fiche.pk]),
                         {f"fiche-{nom}": v for nom, v in valeurs.items()})


def test_relecture_cree_le_medecin_et_le_rattache(allume, connecte, ordonnance, patient):  # noqa: F811
    traitant = patient.medecin_traitant
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF", rpps="10101234567")
    fiche = ouvertes(ordonnance)["fiche:contact:prescripteur"]
    # Aucune fiche avant la relecture, même par « Tout accepter et contrôler ».
    connecte.post(reverse("ordonnances:tout_accepter_et_controler", args=[ordonnance.pk]))
    assert not Contact.objects.filter(nom="REGULFICTIF").exists()
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "Relire la fiche" in page and fiche.url_relecture in page
    reponse = _relire_et_creer(connecte, fiche)
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("ordonnances:fiche", args=[ordonnance.pk])
    contact = Contact.objects.get(nom="REGULFICTIF")
    assert (contact.type, contact.prenom, contact.rpps) == (TypeContact.MEDECIN, "Alexis",
                                                            "10101234567")
    assert Ordonnance.objects.get(pk=ordonnance.pk).prescripteur_id == contact.pk
    patient.refresh_from_db()
    assert patient.medecin_traitant == traitant          # déjà renseigné : inchangé
    assert patient.prescripteur_habituel == contact      # vide : renseigné
    assert contact.rattachements.filter(lieu=patient.lieu_de_vie).exists()
    trace = Journal.objects.get(action="creation", objet_type="referentiels.contact")
    assert trace.detail == {"doublon_signale": False, "source": "assistant"}


def test_relecture_corrigee_par_l_utilisateur(allume, connecte, ordonnance):  # noqa: F811
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF")
    fiche = ouvertes(ordonnance)["fiche:contact:prescripteur"]
    _relire_et_creer(connecte, fiche, nom="REGULFICTIVE", prenom="Alexia",
                     rpps="1010 123 4568")
    contact = Contact.objects.get(nom="REGULFICTIVE")
    assert (contact.prenom, contact.rpps) == ("Alexia", "10101234568")
    assert Ordonnance.objects.get(pk=ordonnance.pk).prescripteur_id == contact.pk


def test_relecture_c_est_ce_medecin(allume, connecte, ordonnance):  # noqa: F811
    for _ in range(2):
        Contact.objects.create(type=TypeContact.MEDECIN, nom="Regulfictif", prenom="Alexis")
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF")
    fiche = ouvertes(ordonnance)["fiche:contact:prescripteur"]
    choisi = Contact.objects.filter(nom="Regulfictif").order_by("pk").last()
    avant = Contact.objects.count()
    connecte.post(reverse("referentiels:fiche_a_relire_reprendre", args=[fiche.pk]),
                  {"existant": choisi.pk})
    assert Contact.objects.count() == avant
    assert Ordonnance.objects.get(pk=ordonnance.pk).prescripteur_id == choisi.pk


def test_relire_apres_avoir_choisi_le_prescripteur_retire_la_fiche(allume, ordonnance,
                                                                   medecin):
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF")
    fiche = ouvertes(ordonnance)["fiche:contact:prescripteur"]
    services.enregistrer_case(ordonnance, "prescripteur", medecin)
    lire(ordonnance, medecin_nom="Alexis REGULFICTIF")
    fiche.refresh_from_db()
    assert fiche.statut == "perimee"
    assert "fiche:contact:prescripteur" not in ouvertes(ordonnance)


def test_ancienne_proposition_de_creation_directe_refusee(allume, ordonnance,
                                                          utilisateur):  # noqa: F811
    demande = DemandeIA.objects.get(competence=ia.CODE)
    vieille = Proposition.objects.create(
        demande=demande, objet_type=ia.OBJET_TYPE, objet_id=ordonnance.pk,
        champ=ia.CHAMP_CREER_MEDECIN, libelle="Prescripteur",
        valeur={"nom": "REGULFICTIF", "prenom": "Alexis", "rpps": ""})
    with pytest.raises(ValidationError, match="relecture des fiches"):
        assistant.accepter(vieille, utilisateur)
    assert not Contact.objects.filter(nom="REGULFICTIF").exists()


def test_accepter_rattache_le_medecin_trouve_et_son_rpps(allume, ordonnance, medecin,
                                                         utilisateur):  # noqa: F811
    lire(ordonnance, medecin_nom=medecin.nom.upper(), medecin_prenom=medecin.prenom,
         rpps="10101234567")
    propositions = ouvertes(ordonnance)
    assistant.accepter(propositions["prescripteur"], utilisateur)
    assistant.accepter(propositions[f"{ia.PREFIXE_RPPS}{medecin.pk}"], utilisateur)
    assert Ordonnance.objects.get(pk=ordonnance.pk).prescripteur_id == medecin.pk
    medecin.refresh_from_db()
    assert medecin.rpps == "10101234567"
    assert Journal.objects.filter(action="modification", objet_type="referentiels.contact",
                                  objet_id=medecin.pk, detail__champ="rpps").exists()


def test_valeur_corrigee_refusee_message_simple(allume, ordonnance, utilisateur):  # noqa: F811
    lire(ordonnance, date_ordonnance="12/03/2026")
    proposition = ouvertes(ordonnance)["date_ordonnance"]
    with pytest.raises(ValidationError, match="12/03/2026"):
        assistant.accepter(proposition, utilisateur, "le douze")
    assistant.accepter(proposition, utilisateur, "13/03/2026")
    assert Ordonnance.objects.get(pk=ordonnance.pk).date_ordonnance == date(2026, 3, 13)


def _lecture_complete(patient, ordonnance, medecin, **autres):
    return dict(date_ordonnance="20/02/2026", signature_presente=True, mention_a_domicile=True,
                zone_ald="hors_ald", texte_prescription=_intitule(ordonnance),
                patient_nom=patient.nom.upper(), patient_prenom=patient.prenom,
                medecin_nom=medecin.nom.upper(), medecin_prenom=medecin.prenom, **autres)


def test_tout_accepter_et_controler(allume, connecte, ordonnance, patient, medecin, acte):  # noqa: F811
    avant = _empreinte(ordonnance)
    lire(ordonnance, **_lecture_complete(patient, ordonnance, medecin))
    reponse = connecte.post(reverse("ordonnances:tout_accepter_et_controler",
                                    args=[ordonnance.pk]))
    assert reponse.status_code == 302 and reponse["Location"].endswith("#resultat")
    o = Ordonnance.objects.get(pk=ordonnance.pk)
    assert o.prescripteur_id == medecin.pk and o.cases_renseignees
    # Verdict calculé par le contrôle existant, rien d'autre.
    attendu = services.controler(o)
    assert o.verdict == attendu.verdict == Verdict.CONFORME
    assert not assistant.propositions_de(o).exists()
    assert _empreinte(o) == avant
    page = connecte.get(reverse("ordonnances:fiche", args=[o.pk])).content.decode()
    assert "acceptée(s), puis contrôle lancé" in page


def test_tout_accepter_s_arrete_a_la_premiere_erreur(allume, connecte, ordonnance, patient,  # noqa: F811
                                                     medecin):
    lire(ordonnance, **_lecture_complete(patient, ordonnance, medecin))
    medecin.archiver()  # la fiche proposée n'est plus utilisable
    reponse = connecte.post(reverse("ordonnances:tout_accepter_et_controler",
                                    args=[ordonnance.pk]))
    assert reponse.status_code == 422
    page = reponse.content.decode()
    assert "« Prescripteur » n&#x27;a pas pu être enregistré" in page
    assert "le contrôle n&#x27;a pas été lancé" in page
    o = Ordonnance.objects.get(pk=ordonnance.pk)
    assert o.verdict == Verdict.A_CONTROLER and o.prescripteur_id is None
    restantes = ouvertes(o)
    assert "prescripteur" in restantes and "signature_presente" in restantes


def test_tout_accepter_garde_les_informations(allume, ordonnance, patient, utilisateur):  # noqa: F811
    lire(ordonnance, signature_presente=True, patient_nom="EXEMPLE", patient_prenom="Paul")
    resultat = ia.tout_accepter(ordonnance, utilisateur)
    assert resultat.echec is None and resultat.acceptees >= 1
    assert list(ouvertes(ordonnance)) == ["info_patient"]


def test_exemple_du_mode_simule_coherent_avec_le_dossier(allume, ordonnance, patient, medecin):
    """Mode simulé (démonstration) : l'exemple reprend le dossier, les propositions ont
    du sens, et le contrôle peut aboutir."""
    demande = DemandeIA.objects.get(competence=ia.CODE)
    exemple = ia.exemple(demande)
    assert exemple["patient_nom"] == patient.nom.upper()
    assert exemple["medecin_nom"] == medecin.nom.upper()  # médecin traitant du patient
    demande = assistant.traiter(demande)  # client simulé par défaut des tests
    assert demande.statut == "terminee"
    propositions = ouvertes(ordonnance)
    assert "info_patient" not in propositions and "prescripteur" in propositions
    assert propositions["libelle_conforme"].valeur is True


# --- Écrans ----------------------------------------------------------------------------------


def test_fiche_bloc_des_propositions(allume, connecte, ordonnance, patient):  # noqa: F811
    lire(ordonnance, signature_presente=True, patient_nom="EXEMPLE", patient_prenom="Paul")
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "assistant propose" in page
    assert "Tout accepter et contrôler" in page and "Relire avec l" in page
    assert "rangée au bon endroit" in page
    assert 'hx-trigger="assistant-change from:body"' in page
    # Le bloc est à côté de l'image : avant la liste de contrôle, dans la colonne de droite.
    assert page.index("assistant propose") < page.index("<h2>Liste de contrôle</h2>")


def test_fiche_pdf_assistant_allume(allume, connecte, importer, patient):  # noqa: F811
    ordonnance = importer(patient, contenu=PDF, nom="ordonnance.pdf")
    page = connecte.get(reverse("ordonnances:fiche", args=[ordonnance.pk])).content.decode()
    assert "ne sait lire que les photos" in page and "Relire avec l" not in page


def test_fragments_liste_de_controle_et_bouton(allume, connecte, ordonnance):  # noqa: F811
    lire(ordonnance, signature_presente=True)
    cases = connecte.get(reverse("ordonnances:cases", args=[ordonnance.pk]), **HX)
    assert cases.status_code == 200
    html = cases.content.decode()
    assert f'id="case-{ordonnance.pk}-signature_presente"' in html
    # Une seule requête par nouveauté : le bouton suit hors bande.
    assert 'hx-swap-oob="true"' in html and "Tout accepter et contrôler" in html
    assert html.count("assistant-change") == 1
    actions = connecte.get(reverse("ordonnances:actions_assistant", args=[ordonnance.pk]), **HX)
    assert "Tout accepter et contrôler" in actions.content.decode()


def test_liste_indicateur(allume, connecte, ordonnance, importer, patient):  # noqa: F811
    lire(ordonnance, signature_presente=True, mention_a_domicile=True)
    importer(patient)  # seconde ordonnance : lecture en file
    page = connecte.get(reverse("ordonnances:liste")).content.decode()
    assert "propositions à vérifier" in page and "lecture en cours" in page


def test_liste_sans_indicateur_si_eteint(connecte, ordonnance):  # noqa: F811
    page = connecte.get(reverse("ordonnances:liste")).content.decode()
    assert "à vérifier" not in page and "lecture en cours" not in page


def test_texte_de_la_prescription_sur_l_ecran(connecte, ordonnance):  # noqa: F811
    nom = f"ordonnance-{ordonnance.pk}-indication"
    reponse = connecte.post(reverse("ordonnances:case", args=[ordonnance.pk, "indication"]),
                            {nom: "Bilan de la déglutition"}, **HX)
    assert reponse.status_code == 200
    assert Ordonnance.objects.get(pk=ordonnance.pk).indication == "Bilan de la déglutition"
    # Hors verdict : n'invite pas à recontrôler.
    assert Journal.objects.filter(action=services.ACTION_CHAMP).exists()
    assert not Journal.objects.filter(action=services.ACTION_CASE).exists()


@pytest.mark.parametrize("nom,methode", [
    ("ordonnances:cases", "get"),
    ("ordonnances:actions_assistant", "get"),
    ("ordonnances:tout_accepter_et_controler", "post"),
])
def test_session_exigee(client, utilisateur, ordonnance, nom, methode):  # noqa: F811
    reponse = getattr(client, methode)(reverse(nom, args=[ordonnance.pk]))
    assert reponse.status_code == 302
    assert reponse["Location"].startswith(reverse("socle:connexion"))


def test_tout_accepter_refuse_si_eteint(connecte, ordonnance):  # noqa: F811
    reponse = connecte.post(reverse("ordonnances:tout_accepter_et_controler",
                                    args=[ordonnance.pk]))
    assert reponse.status_code == 302
    assert Ordonnance.objects.get(pk=ordonnance.pk).verdict == Verdict.A_CONTROLER
    assert not Proposition.objects.exists()
