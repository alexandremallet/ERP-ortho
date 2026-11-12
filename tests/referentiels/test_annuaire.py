"""Annuaire Santé local (brief §9 « Annuaire Santé », §6.3 « Envoi », §6.11) : import en
flux et atomique, recherche, proposition, reprise sur clic, écrans.

Fichiers FICTIFS de même forme que les fichiers publics (mêmes en-têtes complets, 56 et
31 colonnes), générés dans ``tmp_path`` ; aucun appel réseau, aucune donnée réelle.
"""
import json
from datetime import date
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.forms.models import model_to_dict
from django.urls import reverse

from apps.referentiels import annuaire
from apps.referentiels.models import Contact, Lieu, Patient, TypeContact, TypeLieu
from apps.socle.models import Journal
from connecteurs import registre
from connecteurs.annuaire import (ENTETE_MSSANTE, ENTETE_PERSONNES, MSSANTE_FICTIVES,
                                  NOM_FICHIER_MSSANTE, NOM_FICHIER_PERSONNES, PERSONNES_FICTIVES,
                                  AnnuaireSimule, ecrire_fichier_mssante,
                                  ecrire_fichier_personnes, ligne_mssante, ligne_personne)

pytestmark = pytest.mark.django_db

RPPS_LEFICTIF = "19999990001"      # deux sites, une boîte MSSanté
RPPS_DUPRE = "19999990002"         # boîte d'interopérabilité Apicrypt
RPPS_ORTHO = "19999990005"         # orthophoniste : écartée


@pytest.fixture(autouse=True)
def donnees(settings, tmp_path):
    settings.DATA_DIR = tmp_path / "donnees"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DATA_DIR).mkdir(parents=True)
    return Path(settings.DATA_DIR)


@pytest.fixture
def sources(tmp_path):
    dossier = tmp_path / "sources"
    dossier.mkdir()

    def _ecrire(personnes=PERSONNES_FICTIVES, mssante=MSSANTE_FICTIVES, suffixe=""):
        p = ecrire_fichier_personnes(dossier / f"personnes{suffixe}.txt", personnes)
        m = ecrire_fichier_mssante(dossier / f"mssante{suffixe}.txt", mssante) \
            if mssante is not None else None
        return p, m

    return _ecrire


@pytest.fixture
def importe(sources):
    personnes, mssante = sources()
    return annuaire.importer(personnes=personnes, mssante=mssante)


def _ecrire_brut(chemin: Path, entete, lignes, *, fin="") -> Path:
    """Fichier « | » avec un en-tête choisi (ordre changé, colonne retirée…)."""
    with open(chemin, "w", encoding="utf-8", newline="") as f:
        f.write("|".join(entete) + fin + "\n")
        for valeurs in lignes:
            f.write("|".join(valeurs.get(c, "") for c in entete) + fin + "\n")
    return chemin


def _medecin(nom="Lefictif", prenom="Hélène", **champs) -> Contact:
    return Contact.objects.create(type=TypeContact.MEDECIN, nom=nom, prenom=prenom, **champs)


def _residus(donnees: Path) -> list[str]:
    dossier = donnees / "annuaire"
    return [p.name for p in dossier.iterdir() if p.name != annuaire.NOM_FICHIER] \
        if dossier.exists() else []


# =====================================================================================
# Import
# =====================================================================================


def test_import_ne_garde_que_les_medecins_et_leurs_boites(importe, donnees):
    rapport = importe
    assert rapport.lignes_personnes_lues == 6
    assert rapport.lignes_gardees == 5 and rapport.lignes_hors_profession == 1
    assert rapport.medecins == 4 and rapport.sites == 5
    assert rapport.lignes_mssante_lues == 4
    assert rapport.boites_gardees == 2 and rapport.boites == 2
    assert rapport.lignes_mssante_hors_champ == 2  # boîte d'orthophoniste, boîte d'organisation
    assert rapport.lignes_ignorees == 0 and not rapport.colonnes_absentes
    assert {r for r, *_ in rapport.fichiers} == {"personnes", "mssante"}
    assert (donnees / "annuaire" / "annuaire.sqlite3").is_file()
    assert _residus(donnees) == []
    assert annuaire.rechercher(rpps=RPPS_ORTHO) == []
    etat = annuaire.etat()
    assert etat.present and etat.nb_medecins == 4 and etat.nb_sites == 5 and etat.nb_boites == 2
    assert etat.date_import is not None
    assert "4 médecins" in etat.en_texte() and "importé le" in etat.en_texte()


def test_entetes_complets_lus_par_nom_quel_que_soit_l_ordre(tmp_path):
    assert len(ENTETE_PERSONNES) == 56 and len(ENTETE_MSSANTE) == 31
    personnes = _ecrire_brut(tmp_path / "p.txt", tuple(reversed(ENTETE_PERSONNES)),
                             PERSONNES_FICTIVES, fin="|")  # « | » final, comme certains exports
    mssante = _ecrire_brut(tmp_path / "m.txt", tuple(reversed(ENTETE_MSSANTE)), MSSANTE_FICTIVES)
    rapport = annuaire.importer(personnes=personnes, mssante=mssante)
    assert rapport.medecins == 4 and rapport.boites_gardees == 2
    fiche, = annuaire.rechercher(rpps=RPPS_LEFICTIF)
    assert (fiche.nom, fiche.prenom, fiche.civilite) == ("LEFICTIF", "Hélène", "Docteur")
    site = fiche.sites[0]
    assert (site.numero_voie, site.voie_complete, site.code_postal, site.commune) == (
        "12", "Rue des Exemples", "99001", "Villefictive")
    assert fiche.adresses_mssante == ("helene.lefictif@mssante.invalid",)


def test_boites_mssante_rattachees_par_rpps(importe):
    lefictif, = annuaire.rechercher(rpps=RPPS_LEFICTIF)
    dupre, = annuaire.rechercher(rpps=RPPS_DUPRE)
    assert lefictif.adresses_mssante == ("helene.lefictif@mssante.invalid",)
    assert lefictif.apicrypt_interop is False
    assert dupre.adresses_mssante == ("jean-noel.dupre-exemple@interop-mssante.apicrypt.org",)
    assert dupre.apicrypt_interop is True


def test_un_medecin_regroupe_ses_sites_et_savoir_faire(importe):
    fiche, = annuaire.rechercher(rpps=RPPS_LEFICTIF)
    assert [s.raison_sociale for s in fiche.sites] == ["Cabinet médical des Tilleuls (fictif)",
                                                       "EHPAD Les Fictifs"]
    assert fiche.savoir_faire == ("Médecine générale", "Gériatrie")
    assert fiche.telephones == ("0100000001", "0100000002", "0100000003")
    assert fiche.sites[1].mode_exercice == "Salarié"


def test_meme_site_vu_deux_fois_une_seule_ligne(sources):
    ligne = ligne_personne(rpps="19999991000", nom="DOUBLEFICTIF", prenom="Ana",
                           raison_sociale="Cabinet fictif", code_postal="99001")
    autre = dict(ligne, **{"Libellé savoir-faire": "Gériatrie"})
    personnes, _ = sources(personnes=[ligne, ligne, autre], mssante=None)
    rapport = annuaire.importer(personnes=personnes)
    assert rapport.lignes_gardees == 3 and rapport.sites == 1
    fiche, = annuaire.rechercher(rpps="19999991000")
    assert fiche.savoir_faire == ("Médecine générale", "Gériatrie")


def test_lecture_en_flux_et_insertion_par_lots(tmp_path, monkeypatch):
    """Plusieurs milliers de lignes : le fichier est lu par un itérateur (jamais en
    entier), et inséré par lots bornés pendant la lecture."""
    n = 4000

    def personnes():
        for i in range(n):
            yield ligne_personne(rpps=f"1{i:010d}", nom=f"NOMFICTIF{i % 700}", prenom=f"Prenom{i}",
                                 raison_sociale=f"Cabinet fictif {i}", code_postal="99001",
                                 commune="Villefictive", telephone=f"01{i:08d}")
            yield ligne_personne(rpps=f"2{i:010d}", nom=f"INFIRMIERFICTIF{i}", prenom="Lou",
                                 code_profession="60")

    def boites():
        for i in range(0, n, 2):
            yield ligne_mssante(rpps=f"1{i:010d}", adresse=f"medecin{i}@mssante.invalid")
            yield ligne_mssante(rpps=f"2{i:010d}", adresse=f"infirmier{i}@mssante.invalid",
                                code_profession="60")

    fichier_p = ecrire_fichier_personnes(tmp_path / NOM_FICHIER_PERSONNES, personnes())
    fichier_m = ecrire_fichier_mssante(tmp_path / NOM_FICHIER_MSSANTE, boites())
    taille = fichier_p.stat().st_size

    # Aucune lecture du fichier d'un seul bloc.
    def interdit(*args, **kwargs):
        raise AssertionError("lecture d'un fichier en entier")

    monkeypatch.setattr(Path, "read_bytes", interdit)
    monkeypatch.setattr(Path, "read_text", interdit)

    lecteurs = []

    class Espion(annuaire._LecteurEmpreinte):
        def __init__(self, p):
            super().__init__(p)
            lecteurs.append(self)

    monkeypatch.setattr(annuaire, "_LecteurEmpreinte", Espion)
    monkeypatch.setattr(annuaire, "TAILLE_LOT", 500)
    monkeypatch.setattr(annuaire, "TAILLE_TAMPON", 64 * 1024)
    lots = []
    vrai = annuaire._inserer_lot

    def espion_lot(cnx, sql, lot):
        lots.append((len(lot), lecteurs[-1].octets_lus))
        vrai(cnx, sql, lot)

    monkeypatch.setattr(annuaire, "_inserer_lot", espion_lot)

    rapport = annuaire.importer(personnes=fichier_p, mssante=fichier_m)

    assert rapport.lignes_personnes_lues == 2 * n
    assert rapport.medecins == n and rapport.lignes_hors_profession == n
    assert rapport.boites_gardees == n // 2
    assert len(lots) >= (n + n // 2) // 500
    assert max(t for t, _ in lots) <= 500
    # Premier lot inséré alors que l'essentiel du fichier n'est pas encore lu.
    assert lots[0][1] < taille / 4
    assert len(annuaire.rechercher(nom="nomfictif7", limite=100)) == len(range(7, n, 700))


def test_colonne_indispensable_absente_erreur_qui_la_nomme(tmp_path, donnees):
    entete = tuple(c for c in ENTETE_PERSONNES if c != "Identifiant PP")
    fichier = _ecrire_brut(tmp_path / "p.txt", entete, PERSONNES_FICTIVES)
    with pytest.raises(annuaire.FormatAnnuaireInvalide, match="« Identifiant PP »"):
        annuaire.importer(personnes=fichier)
    entete_m = tuple(c for c in ENTETE_MSSANTE if c != "Adresse BAL")
    personnes = _ecrire_brut(tmp_path / "ok.txt", ENTETE_PERSONNES, PERSONNES_FICTIVES)
    mssante = _ecrire_brut(tmp_path / "m.txt", entete_m, MSSANTE_FICTIVES)
    with pytest.raises(annuaire.FormatAnnuaireInvalide, match="« Adresse BAL »"):
        annuaire.importer(personnes=personnes, mssante=mssante)
    assert not annuaire.etat().present and _residus(donnees) == []


def test_colonne_facultative_absente_signalee(tmp_path):
    entete = tuple(c for c in ENTETE_PERSONNES if c != "Téléphone 2 (coord. structure)")
    rapport = annuaire.importer(personnes=_ecrire_brut(tmp_path / "p.txt", entete, PERSONNES_FICTIVES))
    assert rapport.medecins == 4
    assert any("Téléphone 2" in c for c in rapport.colonnes_absentes)


def test_fichier_vide_ou_mal_separe(tmp_path):
    vide = tmp_path / "vide.txt"
    vide.write_bytes(b"")
    with pytest.raises(annuaire.FormatAnnuaireInvalide, match="vide"):
        annuaire.importer(personnes=vide)
    virgules = tmp_path / "virgules.txt"
    virgules.write_text(";".join(ENTETE_PERSONNES) + "\n", encoding="utf-8")
    with pytest.raises(annuaire.FormatAnnuaireInvalide, match="séparateur"):
        annuaire.importer(personnes=virgules)


def test_lignes_mal_formees_ignorees_et_comptees(tmp_path):
    fichier = _ecrire_brut(tmp_path / "p.txt", ENTETE_PERSONNES, PERSONNES_FICTIVES)
    with open(fichier, "a", encoding="utf-8", newline="") as f:
        f.write("trop|court\n")
        f.write("|".join(ligne_personne(rpps="ABC", nom="X", prenom="Y").get(c, "")
                         for c in ENTETE_PERSONNES) + "\n")
    rapport = annuaire.importer(personnes=fichier)
    assert rapport.lignes_personnes_ignorees == 2 and rapport.medecins == 4


def test_identification_nationale_ramenee_au_rpps(tmp_path):
    ligne = ligne_personne(rpps=f"8{RPPS_LEFICTIF}", nom="LEFICTIF", prenom="Hélène")
    rapport = annuaire.importer(personnes=_ecrire_brut(tmp_path / "p.txt", ENTETE_PERSONNES, [ligne]))
    assert rapport.medecins == 1
    assert annuaire.rechercher(rpps=RPPS_LEFICTIF)[0].rpps == RPPS_LEFICTIF


def test_import_atomique_un_fichier_mal_forme_laisse_l_annuaire_intact(
        importe, sources, tmp_path, donnees, monkeypatch):
    avant = annuaire.etat()
    # 1. En-tête MSSanté incomplet : rien ne change.
    personnes, _ = sources(personnes=[ligne_personne(rpps="19999992000", nom="NOUVEAUFICTIF",
                                                     prenom="Lin")], mssante=None, suffixe="-2")
    mssante = _ecrire_brut(tmp_path / "m-bad.txt", ENTETE_MSSANTE[2:], MSSANTE_FICTIVES)
    with pytest.raises(annuaire.FormatAnnuaireInvalide):
        annuaire.importer(personnes=personnes, mssante=mssante)
    # 2. Panne au milieu de l'écriture : rien ne change non plus.
    monkeypatch.setattr(annuaire, "_inserer_lot", lambda *a: (_ for _ in ()).throw(OSError("disque plein")))
    with pytest.raises(OSError):
        annuaire.importer(personnes=personnes)
    assert annuaire.etat() == avant
    assert annuaire.rechercher(rpps=RPPS_LEFICTIF) and not annuaire.rechercher(rpps="19999992000")
    assert _residus(donnees) == []


def test_reimport_remplace_l_annuaire(importe, sources):
    personnes, mssante = sources(
        personnes=[ligne_personne(rpps="19999993000", nom="REMPLACANTFICTIF", prenom="Noé")],
        mssante=[ligne_mssante(rpps="19999993000", adresse="noe@mssante.invalid")], suffixe="-b")
    rapport = annuaire.importer(personnes=personnes, mssante=mssante)
    assert rapport.medecins == 1 and rapport.boites == 1
    assert annuaire.rechercher(rpps=RPPS_LEFICTIF) == []
    assert annuaire.rechercher(nom="remplacantfictif")[0].adresses_mssante == ("noe@mssante.invalid",)
    assert annuaire.etat().nb_medecins == 1


def test_fichier_mssante_omis_boites_reprises_de_l_annuaire_en_place(importe, sources):
    personnes, _ = sources(mssante=None, suffixe="-c")
    rapport = annuaire.importer(personnes=personnes)
    assert "boîtes MSSanté" in rapport.reprises and rapport.boites == 2
    assert annuaire.rechercher(rpps=RPPS_DUPRE)[0].apicrypt_interop is True


def test_fichier_personnes_omis_sans_annuaire_en_place(sources):
    _, mssante = sources()
    with pytest.raises(annuaire.ErreurAnnuaire, match="importez d'abord"):
        annuaire.importer(mssante=mssante)


def test_dry_run_compte_sans_rien_ecrire(sources, donnees):
    personnes, mssante = sources()
    rapport = annuaire.importer(personnes=personnes, mssante=mssante, dry_run=True)
    assert rapport.dry_run and rapport.medecins == 4 and rapport.boites_gardees == 2
    assert "rien n'a été écrit" in rapport.en_texte()
    assert not (donnees / "annuaire").exists()
    assert not annuaire.disponible()


# --- Commande ----------------------------------------------------------------------------


def test_commande_importe_et_affiche_le_rapport(sources):
    personnes, mssante = sources()
    sortie = StringIO()
    call_command("importer_annuaire", "--personnes", str(personnes), "--mssante", str(mssante),
                 stdout=sortie)
    texte = sortie.getvalue()
    assert "Médecins : 4" in texte and "boîtes gardées 2" in texte and "importé le" in texte
    assert annuaire.disponible()


def test_commande_dry_run_n_ecrit_rien(sources, donnees):
    personnes, mssante = sources()
    sortie = StringIO()
    call_command("importer_annuaire", "--personnes", str(personnes), "--mssante", str(mssante),
                 "--dry-run", stdout=sortie)
    assert "rien n'a été écrit" in sortie.getvalue()
    assert not (donnees / "annuaire").exists()


def test_commande_erreurs_claires(tmp_path, sources):
    with pytest.raises(CommandError, match="--personnes"):
        call_command("importer_annuaire", stdout=StringIO())
    entete = tuple(c for c in ENTETE_PERSONNES if c != "Nom d'exercice")
    mauvais = _ecrire_brut(tmp_path / "p.txt", entete, PERSONNES_FICTIVES)
    with pytest.raises(CommandError, match="« Nom d'exercice »"):
        call_command("importer_annuaire", "--personnes", str(mauvais), stdout=StringIO())
    with pytest.raises(CommandError, match="introuvable"):
        call_command("importer_annuaire", "--personnes", str(tmp_path / "absent.txt"),
                     stdout=StringIO())


def test_commande_telecharger_en_simulation(donnees):
    sortie = StringIO()
    call_command("importer_annuaire", "--telecharger", stdout=sortie)
    assert "Simulation" in sortie.getvalue()
    assert annuaire.etat().nb_medecins == 4
    assert sorted(p.name for p in donnees.iterdir()) == ["annuaire"]  # sources supprimées


def test_commande_telecharger_hors_simulation(settings, donnees):
    settings.CONNECTEURS_MODE_SIMULATION = False
    with pytest.raises(CommandError, match=NOM_FICHIER_PERSONNES):
        call_command("importer_annuaire", "--telecharger", stdout=StringIO())
    assert not annuaire.disponible()


def test_aide_de_la_commande_donne_le_mode_d_emploi():
    from apps.referentiels.management.commands.importer_annuaire import Command

    aide = Command().create_parser("manage.py", "importer_annuaire").format_help()
    assert NOM_FICHIER_PERSONNES in aide and NOM_FICHIER_MSSANTE in aide
    assert "data.gouv.fr" in aide and "--dry-run" in aide


# =====================================================================================
# Recherche
# =====================================================================================


def test_recherche_par_rpps(importe):
    fiche, = annuaire.rechercher(rpps=RPPS_LEFICTIF)
    assert fiche.nom_complet == "LEFICTIF Hélène"
    assert annuaire.rechercher(rpps=f"8{RPPS_LEFICTIF}")[0].rpps == RPPS_LEFICTIF
    assert annuaire.rechercher(rpps="19999999999") == []
    assert annuaire.rechercher(rpps="pas un rpps", nom="LEFICTIF") == []


@pytest.mark.parametrize("nom, prenom", [
    ("Dupré-Exemple", "Jean-Noël"), ("DUPRE EXEMPLE", "jean noel"), ("dupreexemple", "JEANNOEL"),
    ("Dupré Exemple", "Jean"), ("dupre-exemple", ""),
])
def test_recherche_par_nom_sans_accent_ni_casse(importe, nom, prenom):
    assert [f.rpps for f in annuaire.rechercher(nom=nom, prenom=prenom)] == [RPPS_DUPRE]


def test_recherche_nom_entier_et_prenom_exact(importe):
    assert annuaire.rechercher(nom="Dupré") == []
    assert annuaire.rechercher(nom="Lefictif", prenom="Hélènette") == []


def test_homonymes_et_filtre_par_code_postal_ou_departement(importe):
    assert [f.rpps for f in annuaire.rechercher(nom="Martinfictif", prenom="Claire")] == [
        "19999990003", "19999990004"]
    assert [f.rpps for f in annuaire.rechercher(nom="Martinfictif", code_postal="99003")] == [
        "19999990003"]
    assert len(annuaire.rechercher(nom="Martinfictif", code_postal="99")) == 2
    assert annuaire.rechercher(nom="Martinfictif", code_postal="98000") == []


def test_limite(sources):
    personnes, _ = sources(personnes=[ligne_personne(rpps=f"1999998{i:04d}", nom="HOMONYMEFICTIF",
                                                     prenom="Sam") for i in range(30)], mssante=None)
    annuaire.importer(personnes=personnes)
    assert len(annuaire.rechercher(nom="homonymefictif", limite=5)) == 5
    assert len(annuaire.rechercher(nom="homonymefictif")) == 20
    assert len(annuaire.rechercher(nom="homonymefictif", limite=100)) == 30


def test_annuaire_absent_ou_illisible_liste_vide_sans_erreur(donnees):
    assert annuaire.rechercher(nom="Lefictif") == []
    assert annuaire.rechercher(rpps=RPPS_LEFICTIF) == []
    assert not annuaire.disponible()
    assert "non importé" in annuaire.etat().en_texte()
    (donnees / "annuaire").mkdir()
    (donnees / "annuaire" / "annuaire.sqlite3").write_bytes(b"ceci n'est pas une base")
    assert annuaire.rechercher(nom="Lefictif") == []
    assert not annuaire.etat().present and annuaire.etat().erreur


# =====================================================================================
# Proposition et reprise
# =====================================================================================


def test_proposition_par_rpps(importe):
    medecin = _medecin(nom="Autrenom", prenom="", rpps=RPPS_LEFICTIF)
    p = annuaire.proposer(medecin)
    assert p.trouve and p.par == "rpps" and p.fiche.rpps == RPPS_LEFICTIF
    champs = {r.champ for r in p.candidats[0].reprises}
    assert champs == {"telephone_secretariat", "adresse_mssante", "adresse_postale"}


def test_proposition_par_nom_et_prenom_si_un_seul_resultat(importe):
    p = annuaire.proposer(_medecin())
    assert p.trouve and p.par == "nom" and p.fiche.rpps == RPPS_LEFICTIF
    assert "rpps" in {r.champ for r in p.candidats[0].reprises}


def test_homonymes_aucune_proposition_automatique(importe):
    p = annuaire.proposer(_medecin(nom="MARTINFICTIF", prenom="Claire"))
    assert p.homonymes and p.fiche is None
    assert [c.fiche.rpps for c in p.candidats] == ["19999990003", "19999990004"]


def test_sans_prenom_liste_au_choix_meme_pour_un_resultat(importe):
    p = annuaire.proposer(_medecin(prenom=""))
    assert p.homonymes and p.fiche is None and len(p.candidats) == 1


def test_proposition_annuaire_absent():
    assert annuaire.proposer(_medecin()).absent


def test_proposition_n_ecrit_rien(importe):
    medecin = _medecin()
    avant = model_to_dict(medecin)
    annuaire.proposer(medecin)
    annuaire.proposer_recherche(medecin, nom="Lefictif")
    medecin.refresh_from_db()
    assert model_to_dict(medecin) == avant
    assert not Journal.objects.filter(action="annuaire_reprise").exists()


def test_reprise_du_rpps_tracee_sans_la_valeur(importe):
    medecin = _medecin()
    assert annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="rpps",
                              choix=RPPS_LEFICTIF) == ("rpps",)
    medecin.refresh_from_db()
    assert medecin.rpps == RPPS_LEFICTIF
    entree = Journal.objects.get(action="annuaire_reprise")
    assert entree.objet_id == medecin.pk and entree.detail["champ"] == "rpps"
    assert RPPS_LEFICTIF not in json.dumps(entree.detail)


def test_reprise_du_telephone_de_la_boite_et_de_l_adresse(importe):
    medecin = _medecin(rpps=RPPS_LEFICTIF)
    annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="telephone_secretariat",
                       choix="0100000002")
    annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="adresse_mssante",
                       choix="helene.lefictif@mssante.invalid")
    site = annuaire.rechercher(rpps=RPPS_LEFICTIF)[0].sites[1]
    champs = annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="adresse_postale", choix=site.cle)
    assert set(champs) == {"adresse_numero", "adresse_rue", "adresse_complement", "code_postal", "ville"}
    medecin.refresh_from_db()
    assert medecin.telephone_secretariat == "0100000002"
    assert medecin.adresse_mssante == "helene.lefictif@mssante.invalid"
    assert (medecin.adresse_numero, medecin.adresse_rue, medecin.adresse_complement,
            medecin.code_postal, medecin.ville) == ("3", "Avenue Imaginaire", "EHPAD Les Fictifs",
                                                    "99002", "Bourgfictif")
    details = [e.detail for e in Journal.objects.filter(action="annuaire_reprise").order_by("pk")]
    assert [d["champ"] for d in details] == ["telephone_secretariat", "adresse_mssante",
                                            "adresse_postale"]
    texte = json.dumps(details)
    assert "0100000002" not in texte and "mssante.invalid" not in texte and "Imaginaire" not in texte
    # Plus rien à reprendre : tout est renseigné (sauf ce que l'annuaire n'a pas).
    assert annuaire.proposer(medecin).candidats[0].reprises == ()


def test_reprise_n_ecrase_jamais_un_champ_rempli(importe):
    medecin = _medecin(rpps=RPPS_LEFICTIF, telephone_secretariat="0199999999")
    with pytest.raises(annuaire.RepriseImpossible, match="déjà renseignée"):
        annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="telephone_secretariat",
                           choix="0100000001")
    medecin.refresh_from_db()
    assert medecin.telephone_secretariat == "0199999999"
    assert not Journal.objects.filter(action="annuaire_reprise").exists()


def test_reprise_refusee_si_autre_rpps_valeur_forgee_archive_ou_non_medecin(importe):
    autre = _medecin(rpps=RPPS_DUPRE)
    with pytest.raises(annuaire.RepriseImpossible, match="autre RPPS"):
        annuaire.reprendre(autre, rpps=RPPS_LEFICTIF, champ="telephone_secretariat",
                           choix="0100000001")
    medecin = _medecin()
    with pytest.raises(annuaire.RepriseImpossible):
        annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="telephone_secretariat",
                           choix="0612345678")  # numéro absent de l'annuaire
    with pytest.raises(annuaire.RepriseImpossible):
        annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="email", choix="x@exemple.invalid")
    with pytest.raises(annuaire.RepriseImpossible, match="introuvable"):
        annuaire.reprendre(medecin, rpps="19999999999", champ="rpps", choix="19999999999")
    medecin.archiver()
    with pytest.raises(annuaire.RepriseImpossible, match="archivé"):
        annuaire.reprendre(medecin, rpps=RPPS_LEFICTIF, champ="rpps", choix=RPPS_LEFICTIF)
    aidant = Contact.objects.create(type=TypeContact.AIDANT, nom="Lefictif", prenom="Hélène")
    with pytest.raises(annuaire.RepriseImpossible, match="médecins"):
        annuaire.reprendre(aidant, rpps=RPPS_LEFICTIF, champ="rpps", choix=RPPS_LEFICTIF)
    assert Contact.objects.filter(rpps=RPPS_LEFICTIF).count() == 0


# =====================================================================================
# Écrans
# =====================================================================================


def test_ecrans_exigent_une_session(client, utilisateur, importe):
    medecin = _medecin()
    assert client.get(reverse("referentiels:contact", args=[medecin.pk])).status_code == 302
    reponse = client.post(reverse("referentiels:annuaire_reprendre", args=[medecin.pk]),
                          {"rpps": RPPS_LEFICTIF, "champ": "rpps", "choix": RPPS_LEFICTIF})
    assert reponse.status_code == 302 and "connexion" in reponse["Location"]
    medecin.refresh_from_db()
    assert medecin.rpps == ""


def test_fiche_medecin_bloc_annuaire_et_reprise_par_clic(connecte, importe):
    medecin = _medecin()
    url = reverse("referentiels:contact", args=[medecin.pk])
    page = connecte.get(url).content.decode()
    assert "Annuaire Santé importé le" in page and "4 médecins" in page
    assert "Trouvé dans l&#x27;Annuaire Santé" in page or "Trouvé dans l'Annuaire Santé" in page
    assert 'name="annuaire_nom" value="Lefictif"' in page
    assert "Reprendre sur la fiche" in page and 'href="tel:0100000001"' in page
    medecin.refresh_from_db()
    assert medecin.rpps == "" and medecin.telephone_secretariat == ""  # affichage sans écriture

    reponse = connecte.post(reverse("referentiels:annuaire_reprendre", args=[medecin.pk]),
                            {"rpps": RPPS_LEFICTIF, "champ": "rpps", "choix": RPPS_LEFICTIF,
                             "retour": url})
    assert reponse.status_code == 302 and reponse["Location"] == url
    medecin.refresh_from_db()
    assert medecin.rpps == RPPS_LEFICTIF
    page = connecte.get(url).content.decode()
    assert "Repris de l&#x27;Annuaire Santé" in page or "Repris de l'Annuaire Santé" in page
    assert "(par le RPPS de la fiche)" in page


def test_reprise_par_ecran_refusee_affiche_un_message(connecte, importe):
    medecin = _medecin(telephone_secretariat="0199999999")
    reponse = connecte.post(reverse("referentiels:annuaire_reprendre", args=[medecin.pk]),
                            {"rpps": RPPS_LEFICTIF, "champ": "telephone_secretariat",
                             "choix": "0100000001", "retour": "https://exemple.invalid/ailleurs"},
                            follow=True)
    assert reponse.redirect_chain[-1][0] == reverse("referentiels:contact", args=[medecin.pk])
    assert "rien n&#x27;a été repris" in reponse.content.decode() \
        or "rien n'a été repris" in reponse.content.decode()
    medecin.refresh_from_db()
    assert medecin.telephone_secretariat == "0199999999"


def test_recherche_saisie_et_homonymes_a_l_ecran(connecte, importe):
    medecin = _medecin(nom="Martinfictif", prenom="Claire")
    url = reverse("referentiels:contact", args=[medecin.pk])
    page = connecte.get(url).content.decode()
    assert "2 médecins trouvés" in page and "19999990003" in page and "19999990004" in page
    page = connecte.get(url, {"annuaire_nom": "martinfictif", "annuaire_code_postal": "99004"}
                        ).content.decode()
    assert "19999990004" in page and "19999990003" not in page
    assert 'name="annuaire_code_postal" value="99004"' in page


def test_annuaire_non_importe_a_l_ecran(connecte):
    page = connecte.get(reverse("referentiels:contact", args=[_medecin().pk])).content.decode()
    assert "non importé" in page and "importer_annuaire" in page
    assert 'class="reprise-annuaire"' not in page


def test_pas_de_bloc_annuaire_hors_medecins(connecte, importe):
    aidant = Contact.objects.create(type=TypeContact.AIDANT, nom="Lefictif", prenom="Hélène")
    page = connecte.get(reverse("referentiels:contact", args=[aidant.pk])).content.decode()
    assert 'id="annuaire"' not in page


def test_medecins_a_appeler_affiche_le_numero_du_site(connecte, importe):
    lieu = Lieu.objects.create(nom_affichage="Résidence fictive", type=TypeLieu.EHPAD,
                               code_postal="99000")
    medecin = _medecin(rpps=RPPS_LEFICTIF)
    Patient.objects.create(nom="Patientfictif", prenom="Alix", date_naissance=date(1940, 1, 1),
                           lieu_de_vie=lieu, medecin_traitant=medecin)
    page = connecte.get(reverse("referentiels:medecins_a_appeler")).content.decode()
    assert f"Dr {medecin}" in page
    assert "Annuaire Santé importé le" in page
    assert 'href="tel:0100000001"' in page and 'href="tel:0100000002"' in page
    medecin.refresh_from_db()
    assert medecin.telephone_secretariat == ""


def test_medecins_a_appeler_sans_annuaire(connecte):
    page = connecte.get(reverse("referentiels:medecins_a_appeler")).content.decode()
    assert "non importé" in page


def test_registre_simulation_et_import_bout_a_bout(tmp_path):
    fichiers = registre.annuaire().telecharger(tmp_path / "telechargement")
    assert isinstance(registre.annuaire(), AnnuaireSimule)
    annuaire.importer(personnes=fichiers.personnes, mssante=fichiers.mssante)
    assert annuaire.proposer(_medecin(nom="Dupré-Exemple", prenom="Jean-Noël")).fiche.apicrypt_interop
