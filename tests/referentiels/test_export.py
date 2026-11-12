"""Export complet des données d'un patient (demande d'accès, brief §10).

Deux patients FICTIFS du même lieu, vus le même jour, avec le même médecin : l'export du
premier contient tout ce qui le concerne et rien du second.
"""
import io
import json
import zipfile
from datetime import date, datetime, timezone as tz
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.actes.models import (Acte, BasePriseEnCharge, EtatOrdonnance, Nomenclature,
                               NoteSeance, TypeActe, ZoneALDOrdonnance)
from apps.actes.services import enregistrer_acte
from apps.bilans.models import Bilan, BilanDeglutition
from apps.documents.models import CanalEnvoi, Envoi
from apps.facturation.models import Creance, Debiteur, Facture, LigneFacture, NatureLigne, TypeFacture
from apps.ordonnances.models import DemandeMedecin, PointDemande
from apps.ordonnances.services import importer_ordonnance
from apps.paiements.models import Allocation, ModePaiement, Paiement
from apps.referentiels import export
from apps.referentiels.models import (ALD, Contact, ContactPatient, Lieu, ModeFacturation,
                                      Patient, RoleContact, TypeContact, TypeLieu)
from apps.socle.models import Journal

from .conftest import MOT_DE_PASSE

DATE_ACTE = date(2026, 3, 2)
INSTANT = datetime(2026, 3, 3, 10, 0, tzinfo=tz.utc)
IMAGE_P = b"\x89PNG\r\n\x1a\n ordonnance fictive du patient exporte "
IMAGE_Q = b"\x89PNG\r\n\x1a\n ordonnance fictive de l'autre patient "

# Marqueurs de l'AUTRE patient : aucun ne doit apparaître dans l'export.
NOM_Q, PRENOM_Q, NIR_Q = "Zorglubiak", "Ermenegilde", "299017512345678"
NOTE_Q = "Note clinique fictive de l'autre patient : quinquina"
CONCLUSION_Q = "Conclusion fictive de l'autre patient : tamarin"


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path, monkeypatch):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: INSTANT)
    return Path(settings.DATA_DIR)


def _acte(patient, prescripteur, **kwargs):
    valeurs = dict(date=DATE_ACTE, type=TypeActe.BILAN_INITIAL,
                   nomenclature=Nomenclature.objects.get(code="BILAN_OMF_ORALITE"),
                   base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
                   etat_ordonnance=EtatOrdonnance.CONFORME,
                   zone_ald_ordonnance=ZoneALDOrdonnance.HORS_ALD, carte_vitale=True,
                   prescripteur=prescripteur)
    valeurs.update(kwargs)
    return enregistrer_acte(Acte(patient=patient, **valeurs))


@pytest.fixture
def dossiers(db):
    call_command("charger_grille", stdout=StringIO())
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive des Essais", nom_simple="Essais",
                               type=TypeLieu.EHPAD, code_postal="00000", km_aller_retour=Decimal("30"),
                               mode_facturation=ModeFacturation.ASSURANCE_MALADIE)
    medecin = Contact.objects.create(type=TypeContact.MEDECIN, nom="Docfictif", prenom="Paule",
                                     email="docfictif@exemple.invalid")
    payeur_p = Contact.objects.create(type=TypeContact.AIDANT, nom="Payeurfictif", prenom="Alix",
                                      email="payeur-p@exemple.invalid")
    payeur_q = Contact.objects.create(type=TypeContact.AIDANT, nom="Payeurautre", prenom="Brune",
                                      email="payeur-q@exemple.invalid")
    p = Patient.objects.create(nom="Exportable", prenom="Camille", date_naissance=date(1935, 4, 5),
                               lieu_de_vie=lieu, ald=ALD.NON, medecin_traitant=medecin,
                               numero_securite_sociale="135047512345678")
    q = Patient.objects.create(nom=NOM_Q, prenom=PRENOM_Q, date_naissance=date(1936, 6, 7),
                               lieu_de_vie=lieu, ald=ALD.OUI, medecin_traitant=medecin,
                               numero_securite_sociale=NIR_Q)
    ContactPatient.objects.create(patient=p, contact=payeur_p, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    ContactPatient.objects.create(patient=q, contact=payeur_q, role=RoleContact.PAYEUR,
                                  payeur_par_defaut=True)
    # L'acte de l'autre patient porte le déplacement de la visite commune.
    acte_q = _acte(q, medecin, mention_a_domicile=True, zone_ald_ordonnance=ZoneALDOrdonnance.ALD)
    acte_p = _acte(p, medecin)
    assert acte_p.visite_id == acte_q.visite_id
    NoteSeance.objects.create(acte=acte_p, texte="Note clinique fictive du patient exporté")
    NoteSeance.objects.create(acte=acte_q, texte=NOTE_Q)
    ordo_p = importer_ordonnance(IMAGE_P, nom="ordonnance-p.png", patient=p, prescripteur=medecin,
                                 actes=[acte_p], date_ordonnance=date(2026, 2, 20))
    ordo_q = importer_ordonnance(IMAGE_Q, nom="ordonnance-q.png", patient=q, prescripteur=medecin,
                                 actes=[acte_q], date_ordonnance=date(2026, 2, 21))
    bilan_p = Bilan.objects.create(acte=acte_p, titre="Bilan fictif",
                                   conclusion="Conclusion fictive du patient exporté")
    BilanDeglutition.objects.create(bilan=bilan_p)
    Bilan.objects.create(acte=acte_q, titre="Bilan fictif", conclusion=CONCLUSION_Q)

    # Facture du patient, avec une ligne, une créance et un paiement alloué.
    facture_p = Facture.objects.create(type=TypeFacture.TOTAL, patient=p, destinataire=payeur_p,
                                       total=Decimal("88.37"))
    LigneFacture.objects.create(facture=facture_p, acte=acte_p, ordre=1, nature=NatureLigne.ACTE,
                                date_acte=DATE_ACTE, libelle="Bilan fictif", tarif=Decimal("88.37"),
                                montant_du=Decimal("88.37"))
    creance_p = Creance.objects.filter(acte=acte_p).first() or Creance.objects.create(
        debiteur=Debiteur.PAYEUR, patient=p, payeur=payeur_p, acte=acte_p, montant=Decimal("35.35"))
    paiement = Paiement.objects.create(date=date(2026, 3, 10), montant=Decimal("10.00"),
                                       mode=ModePaiement.VIREMENT, payeur=payeur_p)
    Allocation.objects.create(paiement=paiement, creance=creance_p, montant=Decimal("10.00"))

    # Facture mensuelle d'établissement : une ligne par patient.
    mensuelle = Facture.objects.create(type=TypeFacture.ETABLISSEMENT, lieu=lieu,
                                       destinataire_nom="Résidence fictive des Essais")
    for ordre, (acte, patient) in enumerate(((acte_p, p), (acte_q, q)), start=1):
        LigneFacture.objects.create(facture=mensuelle, acte=acte, ordre=ordre,
                                    nature=NatureLigne.ACTE, date_acte=DATE_ACTE,
                                    libelle="Bilan fictif", resident=patient.reference,
                                    tarif=Decimal("88.37"), montant_du=Decimal("88.37"))

    # Courrier unique au médecin, qui cite les deux patients : jamais exporté.
    demande = DemandeMedecin.objects.create(
        medecin=medecin, corps=f"Docteur, pour {NOM_Q} {PRENOM_Q} et Exportable Camille…")
    PointDemande.objects.create(demande=demande, patient=p, acte=acte_p, ordonnance=ordo_p,
                                question_ald=True)
    PointDemande.objects.create(demande=demande, patient=q, acte=acte_q, ordonnance=ordo_q)
    envoi = Envoi.objects.create(canal=CanalEnvoi.EMAIL, destinataire=medecin,
                                 adresse="docfictif@exemple.invalid", corps=demande.corps,
                                 objet_type="ordonnances.demandemedecin", objet_id=demande.pk)
    envoi.pieces.add(ordo_p.document)
    # Envoi de la facture du patient : exporté.
    envoi_facture = Envoi.objects.create(canal=CanalEnvoi.EMAIL, destinataire=payeur_p,
                                         adresse="payeur-p@exemple.invalid",
                                         objet="Facture fictive", objet_type="facturation.facture",
                                         objet_id=facture_p.pk)
    return {"p": p, "q": q, "acte_p": acte_p, "acte_q": acte_q, "ordo_p": ordo_p,
            "ordo_q": ordo_q, "facture_p": facture_p, "mensuelle": mensuelle,
            "demande": demande, "envoi_demande": envoi, "envoi_facture": envoi_facture,
            "medecin": medecin, "payeur_p": payeur_p, "payeur_q": payeur_q, "lieu": lieu}


def _lire(chemin):
    with zipfile.ZipFile(chemin) as archive:
        noms = archive.namelist()
        donnees = json.loads(archive.read(export.NOM_DONNEES).decode("utf-8"))
        lisez_moi = archive.read(export.NOM_LISEZ_MOI).decode("utf-8")
        brut = b"".join(archive.read(n) for n in noms)
    return noms, donnees, lisez_moi, brut


def _section(sections, modele):
    return next((s for s in sections if s["modele"] == modele), None)


def _ids(sections, modele):
    section = _section(sections, modele)
    return {o["id"] for o in section["objets"]} if section else set()


def _references(noeud):
    """Toutes les références {modele, id} de l'arbre JSON."""
    if isinstance(noeud, dict):
        if "modele" in noeud and "id" in noeud:
            yield noeud["modele"], noeud["id"]
        for valeur in noeud.values():
            yield from _references(valeur)
    elif isinstance(noeud, list):
        for valeur in noeud:
            yield from _references(valeur)


@pytest.fixture
def archive(dossiers, tmp_path, django_user_model):
    sortie = tmp_path / "sortie"
    sortie.mkdir()
    compte = django_user_model.objects.create_user(username="gestion-fictive", password="x" * 12)
    chemin = export.exporter_patient(dossiers["p"], sortie, compte)
    return chemin, _lire(chemin)


def test_nom_du_fichier_sans_nom_de_patient(archive, dossiers):
    chemin, _ = archive
    assert chemin.name == f"export-patient-{dossiers['p'].pk}-2026-03-03.zip"
    assert "Exportable" not in chemin.name


def test_contient_la_fiche_et_tout_ce_qui_s_y_rattache(archive, dossiers):
    _, (noms, donnees, lisez_moi, _) = archive
    sections = donnees["donnees"]
    assert sections[0]["modele"] == "referentiels.patient"
    fiche = sections[0]["objets"][0]
    assert fiche["id"] == dossiers["p"].pk
    assert fiche["champs"]["Nom"] == "Exportable"
    assert fiche["champs"]["ALD"] == "Non"  # valeur du choix en clair
    assert fiche["champs"]["Médecin traitant"]["libelle"] == "DOCFICTIF Paule"

    assert _ids(sections, "referentiels.contactpatient")
    assert _ids(sections, "actes.acte") == {dossiers["acte_p"].pk}
    acte = _section(sections, "actes.acte")["objets"][0]
    assert acte["champs"]["Type"] == "Bilan initial"
    notes = _section(sections, "actes.noteseance")["objets"]
    assert [n["champs"]["Texte"] for n in notes] == ["Note clinique fictive du patient exporté"]
    assert _ids(sections, "ordonnances.ordonnance") == {dossiers["ordo_p"].pk}
    assert _ids(sections, "ordonnances.pointdemande")
    assert _ids(sections, "bilans.bilan") and _ids(sections, "bilans.bilandeglutition")
    assert dossiers["facture_p"].pk in _ids(sections, "facturation.facture")
    assert _ids(sections, "facturation.creance") and _ids(sections, "paiements.allocation")
    assert _ids(sections, "documents.envoi") == {dossiers["envoi_facture"].pk}
    assert _ids(sections, "documents.document") == {dossiers["ordo_p"].document_id}

    # Références neutres exportées en entier : le payeur, le médecin partagé, le lieu.
    refs = donnees["references"]
    assert dossiers["payeur_p"].pk in _ids(refs, "referentiels.contact")
    assert dossiers["medecin"].pk in _ids(refs, "referentiels.contact")
    assert dossiers["lieu"].pk in _ids(refs, "referentiels.lieu")
    payeur = next(o for o in _section(refs, "referentiels.contact")["objets"]
                  if o["id"] == dossiers["payeur_p"].pk)
    assert payeur["champs"]["E-mail"] == "payeur-p@exemple.invalid"

    assert "LISEZ-MOI.txt" in noms and "03/03/2026" in lisez_moi


def test_lignes_de_la_facture_mensuelle_de_ce_patient_seulement(archive, dossiers):
    _, (_, donnees, _, _) = archive
    lignes = _section(donnees["donnees"], "facturation.lignefacture")["objets"]
    mensuelles = [l for l in lignes if l["champs"]["Facture"]["id"] == dossiers["mensuelle"].pk]
    assert len(mensuelles) == 1
    assert mensuelles[0]["champs"]["Résident (figé)"] == "EXPORTABLE Camille"
    # La facture mensuelle n'est citée que par son numéro interne.
    assert dossiers["mensuelle"].pk not in _ids(donnees["donnees"], "facturation.facture")
    assert "libelle" not in mensuelles[0]["champs"]["Facture"]


def test_aucune_donnee_d_un_autre_patient(archive, dossiers):
    _, (noms, donnees, _, brut) = archive
    texte = brut.decode("utf-8", errors="replace")
    for marqueur in (NOM_Q, NOM_Q.upper(), PRENOM_Q, NIR_Q, NOTE_Q, CONCLUSION_Q,
                     "payeur-q@exemple.invalid", "Payeurautre", "ordonnance fictive de l'autre"):
        assert marqueur not in texte, marqueur
    q = dossiers["q"]
    references = set(_references(donnees))
    assert ("referentiels.patient", q.pk) not in references
    assert ("actes.acte", dossiers["acte_q"].pk) not in references
    assert ("ordonnances.ordonnance", dossiers["ordo_q"].pk) not in references
    # Ni la visite (portée par l'acte de l'autre patient), ni le courrier groupé au
    # médecin, ni son envoi ne sont exportés comme objets du patient.
    assert not _ids(donnees["donnees"], "actes.visite")
    assert not _ids(donnees["donnees"], "ordonnances.demandemedecin")
    assert dossiers["envoi_demande"].pk not in _ids(donnees["donnees"], "documents.envoi")
    assert all(not n.startswith("documents/") or n.startswith(f"documents/{dossiers['ordo_p'].document_id}-")
               for n in noms)


def test_fichiers_copies_avec_leur_empreinte(archive, dossiers):
    _, (noms, donnees, _, _) = archive
    (fichier,) = donnees["fichiers"]
    document = dossiers["ordo_p"].document
    assert fichier["sha256"] == document.empreinte
    assert fichier["statut"] == "copié, empreinte vérifiée"
    chemin = archive[0]
    with zipfile.ZipFile(chemin) as z:
        assert z.read(fichier["chemin_dans_archive"]) == IMAGE_P


def test_trace_au_journal_sans_contenu(archive, dossiers):
    entree = Journal.objects.filter(action="export_patient").get()
    assert entree.objet_type == "referentiels.patient" and entree.objet_id == dossiers["p"].pk
    assert set(entree.detail) == {"objets", "fichiers"}
    assert entree.detail["fichiers"] == 1 and entree.detail["objets"] > 10
    assert "Exportable" not in json.dumps(entree.detail)


def test_un_patient_ajoute_plus_tard_l_application_l_est_d_office(dossiers, tmp_path):
    """L'introspection ne connaît pas les applications : Soins 2000 et bilans en font foi."""
    perimetre = export._Perimetre(dossiers["p"])
    retenus = perimetre.decouvrir()
    assert {cle[0] for cle in retenus} >= {"bilans.bilan", "bilans.bilandeglutition",
                                            "paiements.allocation", "facturation.lignefacture"}


def test_ecriture_atomique(dossiers, tmp_path, monkeypatch):
    sortie = tmp_path / "sortie"
    sortie.mkdir()

    def panne(*args, **kwargs):
        raise OSError("panne simulée")

    monkeypatch.setattr(export, "_copier_document", panne)
    with pytest.raises(OSError):
        export.exporter_patient(dossiers["p"], sortie, None)
    assert list(sortie.iterdir()) == []
    assert not Journal.objects.filter(action="export_patient").exists()


def test_destination_absente_refusee(dossiers, tmp_path):
    with pytest.raises(FileNotFoundError):
        export.exporter_patient(dossiers["p"], tmp_path / "absent", None)
    assert not (tmp_path / "absent").exists()


# --- Écrans -----------------------------------------------------------------------------


def test_session_exigee(client, utilisateur, dossiers):
    url = reverse("referentiels:exporter_patient", args=[dossiers["p"].pk])
    for reponse in (client.get(url), client.post(url, {"confirmer": "oui"})):
        assert reponse.status_code == 302
        assert reverse("socle:connexion") in reponse["Location"]
    assert not Journal.objects.filter(action="export_patient").exists()


def test_bouton_sur_la_fiche_patient(connecte, dossiers):
    reponse = connecte.get(reverse("referentiels:patient", args=[dossiers["p"].pk]))
    assert reverse("referentiels:exporter_patient", args=[dossiers["p"].pk]).encode() in reponse.content
    assert "Exporter les données de ce patient" in reponse.content.decode()


def test_confirmation_obligatoire(connecte, dossiers):
    url = reverse("referentiels:exporter_patient", args=[dossiers["p"].pk])
    page = connecte.get(url)
    assert page.status_code == 200 and "Content-Disposition" not in page
    assert "données de santé" in page.content.decode()
    refus = connecte.post(url, {})
    assert refus.status_code == 422 and "Content-Disposition" not in refus
    assert not Journal.objects.filter(action="export_patient").exists()


def test_telechargement_apres_confirmation(connecte, dossiers, settings):
    p = dossiers["p"]
    reponse = connecte.post(reverse("referentiels:exporter_patient", args=[p.pk]), {"confirmer": "oui"})
    assert reponse.status_code == 200
    assert reponse["Content-Type"] == "application/zip"
    assert reponse["Content-Disposition"] == \
        f'attachment; filename="export-patient-{p.pk}-2026-03-03.zip"'
    assert "Exportable" not in reponse["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(reponse.content)) as archive:
        assert export.NOM_DONNEES in archive.namelist()
    entree = Journal.objects.get(action="export_patient")
    assert entree.utilisateur.username == "ortho-fictive"
    # Le dossier temporaire a disparu du dossier des données.
    assert not [c for c in Path(settings.DATA_DIR).iterdir() if c.name.startswith(".export-")]
