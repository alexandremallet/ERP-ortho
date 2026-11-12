"""Import initial des référentiels (brief §6.1, §12 lot 1) — données entièrement fictives."""
from datetime import date

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Count

from apps.referentiels import fictif, importation
from apps.referentiels.importation import (
    AVERTISSEMENT,
    CONTACTS,
    ECARTE,
    ETABLISSEMENTS,
    PATIENTS,
    FichierIllisible,
    importer,
    lire_date,
)
from apps.referentiels.models import (
    ALD,
    Canal,
    Contact,
    ContactLieu,
    ContactPatient,
    Lieu,
    ModeFacturation,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)

pytestmark = pytest.mark.django_db

AUJOURD_HUI = date(2026, 11, 12)

LIEUX = (
    "ID,Nom_Affichage,Type,Nom_Simple,Telephone,Adresse,Email,Type facturation\n"
    "1,Résidence fictive Les Tilleuls,EHPAD,Les Tilleuls,01 99 00 00 01,"
    "\"3 rue des Essais, 99001 Villefictive\",accueil@exemple.invalid,Facture mensuelle\n"
)
CONTACTS_CSV = (
    "ID,Nom,Prenom,Type,Etablissement,Adresse_N°,Adresse_Rue,Adresse_CP,Adresse_Ville,Email,"
    "Preference_contact,RPPS,ADELI\n"
    "10,Fictard,Odile,Médecin,1,2,rue du Brouillon,99002,Testeville,,Apicrypt,99123456789,\n"
    "11,Bidulot,Anne,IDEC,Résidence fictive Les Tilleuls,,,,,idec@exemple.invalid,Mail,,\n"
)
PATIENTS_CSV = (
    "ID,Nom,Prenom,Date_Naissance,Medecin_Traitant,Medecin_Prescripteur,Réferent_Familial,"
    "Date_ALD,Etablissement,Date_Deces\n"
    "100,Exemplier,Gaston,02/04/1935,10,Dr FICTARD Odile,INVENTOT Claire,15/01/2020,1,\n"
    "101,Simulard,Odette,1938-05-06,,,,,Les Tilleuls,\n"
)


def importer_texte(**kwargs):
    kwargs.setdefault("aujourd_hui", AUJOURD_HUI)
    return importer(**kwargs)


def sans_doublon_en_base():
    for modele in (Lieu, Contact, Patient):
        distinctes = modele.objects.values("cle_rapprochement").distinct().count()
        assert distinctes == modele.objects.count(), modele.__name__


def motifs(rapport, onglet, niveau=None):
    return [l.motif for l in rapport.filtrer(onglet=onglet, niveau=niveau)]


# --- Critère du lot 1 -------------------------------------------------------------


def _importer_dossier(dossier, **kwargs):
    return importer_texte(
        etablissements=(dossier / "etablissements.csv").read_bytes(),
        contacts=(dossier / "contacts.csv").read_bytes(),
        patients=(dossier / "patients.csv").read_bytes(),
        **kwargs,
    )


def test_critere_du_lot_export_fictif_avec_doublons(tmp_path):
    jeu = fictif.generer(1)
    fictif.exporter_csv(jeu, tmp_path, avec_doublons=True)
    rapport = _importer_dossier(tmp_path)

    sans_doublon_en_base()
    assert Lieu.objects.count() == len(jeu.lieux)
    assert Contact.objects.count() == len(jeu.contacts)
    assert Patient.objects.count() == len(jeu.patients)

    for onglet in (ETABLISSEMENTS, CONTACTS, PATIENTS):
        c = rapport.onglets[onglet]
        assert c.doublons >= 1, onglet
        assert c.crees + c.doublons + c.ecartes == c.lues
    assert rapport.onglets[CONTACTS].completes >= 1  # ADELI ajouté par le doublon
    ecartes = motifs(rapport, PATIENTS, ECARTE)
    assert rapport.onglets[PATIENTS].ecartes == 2
    assert any("Date_Naissance illisible" in m for m in ecartes)
    assert any("établissement du patient introuvable" in m for m in ecartes)
    assert any("doublon probable" in m for m in motifs(rapport, PATIENTS, AVERTISSEMENT))

    # Les liens du Google Sheet sont repris, par ID comme par nom.
    assert ContactLieu.objects.count() == sum(len(c.lieux) for c in jeu.contacts)
    assert Patient.objects.filter(medecin_traitant__isnull=False).count() == len(jeu.patients)
    attendus = sum(1 for p in jeu.patients for l in p.liens if l.role == RoleContact.REFERENT_FAMILIAL)
    assert ContactPatient.objects.filter(role=RoleContact.REFERENT_FAMILIAL).count() == attendus

    # Second import identique : rien de créé, rien de complété.
    second = _importer_dossier(tmp_path)
    for onglet in (ETABLISSEMENTS, CONTACTS, PATIENTS):
        assert second.onglets[onglet].crees == 0
        assert second.onglets[onglet].completes == 0
    sans_doublon_en_base()
    assert Patient.objects.count() == len(jeu.patients)


def test_le_rapport_ne_cite_aucun_patient(tmp_path):
    jeu = fictif.generer(1)
    fictif.exporter_csv(jeu, tmp_path)
    texte = _importer_dossier(tmp_path).en_texte()
    lignes = (tmp_path / "patients.csv").read_text(encoding="utf-8").splitlines()[1:]
    noms = {l.split(",")[1].strip() for l in lignes}
    assert noms
    for nom in noms:
        assert nom.casefold() not in texte.casefold()
    for p in jeu.patients:
        assert f"{p.champs['nom']} {p.champs['prenom']}" not in texte
    for c in jeu.contacts:
        assert c.champs["nom"] not in texte


# --- Dédoublonnage et complétion ----------------------------------------------------


def test_un_doublon_complete_sans_ecraser():
    existant = Lieu.objects.create(nom_affichage="Résidence fictive Les Tilleuls",
                                   nom_simple="Les Tilleuls", code_postal="99001",
                                   telephone="01 99 00 00 09")
    rapport = importer_texte(etablissements=LIEUX)
    existant.refresh_from_db()
    assert Lieu.objects.count() == 1
    assert existant.telephone == "01 99 00 00 09"  # valeur existante conservée
    assert existant.email == "accueil@exemple.invalid"  # champ vide complété
    assert existant.ville == "Villefictive"
    c = rapport.onglets[ETABLISSEMENTS]
    assert (c.crees, c.doublons, c.completes) == (0, 1, 1)
    assert any("conflit sur « téléphone »" in m for m in motifs(rapport, ETABLISSEMENTS))
    # Le mode de facturation par défaut (Assurance Maladie) est une valeur renseignée :
    # il n'est pas écrasé par le fichier, le conflit est signalé.
    assert existant.mode_facturation == ModeFacturation.ASSURANCE_MALADIE
    assert any("mode de facturation" in m for m in motifs(rapport, ETABLISSEMENTS))


def test_doublons_a_l_interieur_du_fichier():
    contenu = LIEUX + (
        "2,RESIDENCE FICTIVE LES TILLEULS ,ehpad,  les tilleuls,,\"3 rue des Essais, 99001 "
        "Villefictive\",,Facture mensuelle\n"
    )
    rapport = importer_texte(etablissements=contenu)
    assert Lieu.objects.count() == 1
    assert any("doublon de la ligne 2" in m for m in motifs(rapport, ETABLISSEMENTS))


def test_homonymes_sans_date_de_naissance():
    contenu = (
        "ID,Nom,Prenom,Date_Naissance,Etablissement\n"
        "1,Exemplier,Rose,,Les Tilleuls\n"
        "2,EXEMPLIER,rose,,Les Tilleuls\n"
    )
    rapport = importer_texte(etablissements=LIEUX, patients=contenu)
    assert Patient.objects.count() == 1
    assert rapport.onglets[PATIENTS].doublons == 1
    assert any("doublon probable" in m for m in motifs(rapport, PATIENTS, AVERTISSEMENT))


def test_idempotence():
    importer_texte(etablissements=LIEUX, contacts=CONTACTS_CSV, patients=PATIENTS_CSV)
    avant = {m: list(m.objects.values()) for m in (Lieu, Contact, Patient)}
    second = importer_texte(etablissements=LIEUX, contacts=CONTACTS_CSV, patients=PATIENTS_CSV)
    assert all(c.crees == 0 and c.completes == 0 for c in second.onglets.values())
    assert {m: list(m.objects.values()) for m in (Lieu, Contact, Patient)} == avant


# --- Conversions et liens -------------------------------------------------------------


def test_conversions_et_liens_par_id_et_par_nom():
    rapport = importer_texte(etablissements=LIEUX, contacts=CONTACTS_CSV, patients=PATIENTS_CSV)
    lieu = Lieu.objects.get()
    assert (lieu.type, lieu.mode_facturation) == (TypeLieu.EHPAD, ModeFacturation.ETABLISSEMENT_MENSUEL)
    assert (lieu.adresse_ligne1, lieu.code_postal, lieu.ville) == ("3 rue des Essais", "99001",
                                                                   "Villefictive")
    medecin = Contact.objects.get(type=TypeContact.MEDECIN)
    assert medecin.canal_prefere == Canal.APICRYPT and medecin.rpps == "99123456789"
    idec = Contact.objects.get(type=TypeContact.IDEC)
    assert list(medecin.lieux.all()) == [lieu] == list(idec.lieux.all())  # par ID, par nom
    assert idec.canal_prefere == Canal.EMAIL

    gaston = Patient.objects.get(prenom="Gaston")
    assert gaston.lieu_de_vie == lieu
    assert gaston.medecin_traitant == medecin  # par ID
    assert gaston.prescripteur_habituel == medecin  # par nom « Dr NOM Prénom »
    assert (gaston.ald, gaston.ald_date) == (ALD.OUI, date(2020, 1, 15))
    referent = gaston.liens_contacts.get(role=RoleContact.REFERENT_FAMILIAL).contact
    assert (referent.type, referent.nom, referent.prenom) == (TypeContact.AIDANT, "INVENTOT", "Claire")

    odette = Patient.objects.get(prenom="Odette")
    assert odette.date_naissance == date(1938, 5, 6) and odette.ald == ALD.INCONNUE
    assert rapport.onglets[PATIENTS].crees == 2


@pytest.mark.parametrize(
    "texte, attendu",
    [("02/04/1935", date(1935, 4, 2)), ("1935-04-02", date(1935, 4, 2)),
     ("02-04-35", date(1935, 4, 2)), ("02-04-20", date(2020, 4, 2)), ("", None)],
)
def test_formats_de_date(texte, attendu):
    assert lire_date(texte, AUJOURD_HUI) == attendu


@pytest.mark.parametrize("texte", ["31/02/1940", "2 avril 1935", "04/02/35", "1935/04/02",
                                   "01/01/2030"])
def test_date_illisible_jamais_devinee(texte):
    with pytest.raises(ValueError):
        lire_date(texte, AUJOURD_HUI)


def test_une_date_illisible_ecarte_la_ligne():
    contenu = "Nom,Prenom,Date_Naissance,Date_Deces,Etablissement\nFictard,Lou,01/01/1940,hier,1\n"
    rapport = importer_texte(etablissements=LIEUX, patients=contenu)
    assert Patient.objects.count() == 0
    assert any("Date_Deces illisible" in m for m in motifs(rapport, PATIENTS, ECARTE))


def test_patient_sans_etablissement_ecarte():
    contenu = "Nom,Prenom,Etablissement\nFictard,Lou,Résidence Inexistante\nFictard,Léa,\n"
    rapport = importer_texte(etablissements=LIEUX, patients=contenu)
    assert Patient.objects.count() == 0 and rapport.onglets[PATIENTS].ecartes == 2


def test_medecin_introuvable_laisse_le_champ_vide():
    contenu = "Nom,Prenom,Medecin_Traitant,Etablissement\nFictard,Lou,Dr INCONNU Paul,1\n"
    rapport = importer_texte(etablissements=LIEUX, patients=contenu)
    assert Patient.objects.get().medecin_traitant is None
    assert any("médecin traitant introuvable" in m for m in motifs(rapport, PATIENTS))


def test_rpps_et_adeli_mal_formes():
    contenu = (
        "Nom,Prenom,Type,RPPS,ADELI\n"
        "Fictard,Odile,Médecin,123,99 0000 001\n"
        "Bidulot,Paul,Médecin,99 123 456 789,12345678A\n"
    )
    rapport = importer_texte(contacts=contenu)
    odile, paul = Contact.objects.get(prenom="Odile"), Contact.objects.get(prenom="Paul")
    assert (odile.rpps, odile.adeli) == ("", "990000001")
    assert (paul.rpps, paul.adeli) == ("99123456789", "")
    avertissements = motifs(rapport, CONTACTS, AVERTISSEMENT)
    assert any("RPPS mal formé" in m for m in avertissements)
    assert any("ADELI mal formé" in m for m in avertissements)
    assert rapport.onglets[CONTACTS].ecartes == 0


def test_types_inconnus_et_modes_vides():
    contenus = (
        "Nom_Affichage,Type,Type facturation\nSite fictif A,Kiosque,\nSite fictif B,EHPAD,Troc\n"
    )
    rapport = importer_texte(etablissements=contenus)
    a, b = Lieu.objects.get(nom_affichage="Site fictif A"), Lieu.objects.get(nom_affichage="Site fictif B")
    assert a.type == TypeLieu.AUTRE and a.mode_facturation == ModeFacturation.ASSURANCE_MALADIE
    assert b.mode_facturation == ModeFacturation.ASSURANCE_MALADIE
    avertissements = motifs(rapport, ETABLISSEMENTS, AVERTISSEMENT)
    assert any("type d'établissement non reconnu" in m for m in avertissements)
    assert any("type de facturation non reconnu" in m for m in avertissements)


# --- Lecture tolérante ------------------------------------------------------------------


def test_synonymes_point_virgule_bom_et_colonne_inconnue():
    contenu = (
        "﻿Identifiant;Nom d'affichage;Catégorie;Nom simple;Code postal;Ville;Commentaire\n"
        "1;Résidence fictive Les Glycines;EHPAD;Glycines;99003;Fauxmont;à revoir\n"
        ";;;;;;\n"
    ).encode("utf-8")
    rapport = importer_texte(etablissements=contenu)
    lieu = Lieu.objects.get()
    assert (lieu.nom_affichage, lieu.code_postal, lieu.ville) == (
        "Résidence fictive Les Glycines", "99003", "Fauxmont")
    assert rapport.onglets[ETABLISSEMENTS].lues == 1  # ligne vide ignorée
    assert rapport.colonnes_ignorees[ETABLISSEMENTS] == ["Commentaire"]
    assert "Commentaire" in rapport.en_texte()


def test_encodage_windows_1252():
    contenu = "Nom;Prénom;Type;Code postal\nFictard;Hélène;Médecin;99004\n".encode("cp1252")
    importer_texte(contacts=contenu)
    contact = Contact.objects.get()
    assert (contact.prenom, contact.type, contact.code_postal) == ("Hélène", TypeContact.MEDECIN, "99004")


def test_fichier_illisible():
    with pytest.raises(FichierIllisible):
        importer_texte(patients="Colonne1,Colonne2\na,b\n")
    with pytest.raises(FichierIllisible):
        importer_texte(etablissements=b"\x81\x8d\x8f\x90\x9d")
    with pytest.raises(FichierIllisible):
        importer_texte(contacts="")


# --- Simulation et transaction ----------------------------------------------------------


def test_simulation_n_ecrit_rien():
    rapport = importer_texte(etablissements=LIEUX, contacts=CONTACTS_CSV, patients=PATIENTS_CSV,
                             simulation=True)
    assert rapport.onglets[PATIENTS].crees == 2
    assert "SIMULATION" in rapport.en_texte()
    assert (Lieu.objects.count(), Contact.objects.count(), Patient.objects.count()) == (0, 0, 0)


def test_import_transactionnel(monkeypatch):
    def panne(*args, **kwargs):
        raise RuntimeError("panne simulée")

    monkeypatch.setattr(importation._Importateur, "_patient", panne)
    with pytest.raises(RuntimeError):
        importer_texte(etablissements=LIEUX, contacts=CONTACTS_CSV, patients=PATIENTS_CSV)
    assert (Lieu.objects.count(), Contact.objects.count(), ContactLieu.objects.count()) == (0, 0, 0)


# --- Commande -------------------------------------------------------------------------------


def test_commande_importer_csv(tmp_path, capsys):
    (tmp_path / "e.csv").write_text(LIEUX, encoding="utf-8")
    (tmp_path / "p.csv").write_text(PATIENTS_CSV, encoding="utf-8")
    call_command("importer_csv", "--etablissements", str(tmp_path / "e.csv"), "--dry-run")
    assert Lieu.objects.count() == 0
    rapport = tmp_path / "rapport.txt"
    call_command("importer_csv", "--etablissements", str(tmp_path / "e.csv"),
                 "--patients", str(tmp_path / "p.csv"), "--rapport", str(rapport))
    assert Lieu.objects.count() == 1
    assert "Patients" in rapport.read_text(encoding="utf-8")
    assert "Exemplier" not in rapport.read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".*partiel"))
    assert "SIMULATION" in capsys.readouterr().out


def test_commande_importer_csv_fichier_illisible(tmp_path):
    with pytest.raises(CommandError):
        call_command("importer_csv", "--patients", str(tmp_path / "absent.csv"))
    (tmp_path / "vide.csv").write_text("", encoding="utf-8")
    with pytest.raises(CommandError):
        call_command("importer_csv", "--patients", str(tmp_path / "vide.csv"))
    with pytest.raises(CommandError):
        call_command("importer_csv")
