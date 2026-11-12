"""Critère du lot 0 (brief §12) : une sauvegarde se restaure."""
import hashlib
import io
import json
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from apps.sauvegarde import service
from apps.sauvegarde.chiffrement import FichierCorrompu, PhraseIncorrecte, chiffrer_fichier
from apps.sauvegarde.service import (
    ErreurSauvegarde,
    EtatSauvegarde,
    RestaurationRefusee,
    SauvegardeInvalide,
    ecrire_etat,
    lire_etat,
    restaurer,
    sauvegarde_due,
    sauvegarder,
)

from .conftest import DOCUMENTS_FICTIFS, PARIS, PATIENTS_FICTIFS, contenu_base


def _empreintes(dossier: Path) -> dict[str, str]:
    return {
        p.relative_to(dossier).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in dossier.rglob("*")
        if p.is_file()
    }


def _sauver(donnees, destination, phrase, maintenant):
    return sauvegarder(
        base=donnees["base"], documents=donnees["documents"], destination=destination,
        phrase=phrase, maintenant=maintenant,
    )


def test_aller_retour_base_et_documents_identiques(donnees, destination, phrase, maintenant, tmp_path):
    fichier = _sauver(donnees, destination, phrase, maintenant)
    assert fichier == destination / "ortho-sauvegarde-20261112-213005.orthosav"
    assert [p.name for p in destination.iterdir()] == [fichier.name]

    vers = tmp_path / "restauration"
    rapport = restaurer(fichier=fichier, phrase=phrase, vers=vers)

    assert rapport.integrite_base == "ok"
    assert rapport.nombre_documents == len(DOCUMENTS_FICTIFS)
    assert rapport.date_sauvegarde == "2026-11-12T21:30:05+01:00"
    assert contenu_base(vers / "ortho.sqlite3") == PATIENTS_FICTIFS
    assert _empreintes(vers / "documents") == _empreintes(donnees["documents"])
    assert sorted(p.name for p in vers.iterdir()) == ["documents", "ortho.sqlite3"]
    # Rien ne traîne à côté du dossier restauré.
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".ortho-restauration-")]


def test_sauvegarde_sans_dossier_documents(donnees, destination, phrase, maintenant, tmp_path):
    fichier = sauvegarder(base=donnees["base"], documents=tmp_path / "absent",
                          destination=destination, phrase=phrase, maintenant=maintenant)
    rapport = restaurer(fichier=fichier, phrase=phrase, vers=tmp_path / "r")
    assert rapport.nombre_documents == 0
    assert contenu_base(rapport.base) == PATIENTS_FICTIFS


def test_base_wal_avec_transaction_ouverte_reste_coherente(donnees, destination, phrase, maintenant, tmp_path):
    base = donnees["base"]
    with closing(sqlite3.connect(base, isolation_level=None)) as ecrivain, \
            closing(sqlite3.connect(base, isolation_level=None)) as autre:
        # Données validées mais restées dans le -wal : une copie brute du fichier les perdrait.
        ecrivain.execute("PRAGMA wal_autocheckpoint=0")
        ecrivain.execute("INSERT INTO patient VALUES (4, 'FICTIF-DELTA', 'Gaël', '1933-04-04')")
        assert Path(str(base) + "-wal").stat().st_size > 0
        # Transaction ouverte ailleurs, non validée pendant la sauvegarde.
        autre.execute("BEGIN IMMEDIATE")
        autre.execute("INSERT INTO patient VALUES (5, 'FICTIF-EPSILON', 'Hugo', '1934-05-05')")
        autre.execute("UPDATE patient SET nom = 'MODIFIE' WHERE id = 1")
        fichier = _sauver(donnees, destination, phrase, maintenant)
        autre.execute("ROLLBACK")

    rapport = restaurer(fichier=fichier, phrase=phrase, vers=tmp_path / "r")
    assert rapport.integrite_base == "ok"
    assert contenu_base(rapport.base) == PATIENTS_FICTIFS + [(4, "FICTIF-DELTA", "Gaël", "1933-04-04")]
    assert not Path(str(rapport.base) + "-wal").exists()


def test_phrase_incorrecte(donnees, destination, phrase, maintenant, tmp_path):
    fichier = _sauver(donnees, destination, phrase, maintenant)
    vers = tmp_path / "r"
    with pytest.raises(PhraseIncorrecte):
        restaurer(fichier=fichier, phrase="mauvaise phrase fictive", vers=vers)
    assert not vers.exists()


@pytest.mark.parametrize(
    "abimer",
    [
        pytest.param(lambda b: b[: len(b) // 2], id="tronque"),
        pytest.param(lambda b: b[:-1], id="dernier-octet-retire"),
        pytest.param(lambda b: b[:200] + bytes([b[200] ^ 1]) + b[201:], id="octet-modifie"),
        pytest.param(lambda b: b[:-5] + bytes([b[-5] ^ 0x80]) + b[-4:], id="octet-final-modifie"),
        pytest.param(lambda b: b[:20] + bytes([b[20] ^ 1]) + b[21:], id="en-tete-modifie"),
        pytest.param(lambda b: b"PASUNESAUVEGARDE" + b[16:], id="magic-modifie"),
    ],
)
def test_fichier_corrompu(abimer, donnees, destination, phrase, maintenant, tmp_path):
    fichier = _sauver(donnees, destination, phrase, maintenant)
    fichier.write_bytes(abimer(fichier.read_bytes()))
    vers = tmp_path / "r"
    with pytest.raises(FichierCorrompu):
        restaurer(fichier=fichier, phrase=phrase, vers=vers)
    assert not vers.exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".ortho-restauration-")]


def test_rien_en_clair_dans_le_fichier_chiffre(donnees, destination, phrase, maintenant):
    contenu = _sauver(donnees, destination, phrase, maintenant).read_bytes()
    interdits = [b"manifeste", b"ortho.sqlite3", b"SQLite format", b"FICTIF-ALPHA",
                 "Élise".encode(), b"1930-01-01", b"image fictive"]
    for relatif in DOCUMENTS_FICTIFS:
        interdits += [relatif.encode(), Path(relatif).name.encode(), b"zebre", b"girafe", b"okapi"]
    for motif in interdits:
        assert motif not in contenu, motif


def test_restauration_refusee_dans_un_dossier_non_vide(donnees, destination, phrase, maintenant, tmp_path):
    fichier = _sauver(donnees, destination, phrase, maintenant)
    vers = tmp_path / "occupe"
    vers.mkdir()
    (vers / "existant.txt").write_text("à ne pas écraser")
    with pytest.raises(RestaurationRefusee):
        restaurer(fichier=fichier, phrase=phrase, vers=vers)
    assert [p.name for p in vers.iterdir()] == ["existant.txt"]


def test_restauration_dans_un_dossier_vide_existant(donnees, destination, phrase, maintenant, tmp_path):
    fichier = _sauver(donnees, destination, phrase, maintenant)
    vers = tmp_path / "vide"
    vers.mkdir()
    assert restaurer(fichier=fichier, phrase=phrase, vers=vers).integrite_base == "ok"


def test_restauration_refusee_sur_un_fichier(donnees, destination, phrase, maintenant, tmp_path):
    fichier = _sauver(donnees, destination, phrase, maintenant)
    cible = tmp_path / "fichier.txt"
    cible.write_text("x")
    with pytest.raises(RestaurationRefusee):
        restaurer(fichier=fichier, phrase=phrase, vers=cible)


def test_echec_du_chiffrement_ne_laisse_aucun_temporaire(donnees, destination, phrase, maintenant, monkeypatch, tmp_path):
    def chiffrement_en_panne(entree, sortie, phrase, **options):
        sortie.write(b"debut")
        raise OSError("support retiré pendant l'écriture (simulé)")

    temporaires = []
    mkdtemp = service.tempfile.mkdtemp

    def mkdtemp_suivi(*args, **kwargs):
        temporaires.append(Path(mkdtemp(*args, **kwargs)))
        return str(temporaires[-1])

    monkeypatch.setattr(service, "chiffrer_flux", chiffrement_en_panne)
    monkeypatch.setattr(service.tempfile, "mkdtemp", mkdtemp_suivi)
    with pytest.raises(OSError):
        _sauver(donnees, destination, phrase, maintenant)
    assert list(destination.iterdir()) == []
    assert temporaires and not any(t.exists() for t in temporaires)  # clair supprimé


def test_echec_de_la_relecture_ne_publie_rien(donnees, destination, phrase, maintenant, monkeypatch):
    def relecture_en_echec(entree, sortie, phrase):
        raise FichierCorrompu("relecture simulée en échec")

    monkeypatch.setattr(service, "dechiffrer_flux", relecture_en_echec)
    with pytest.raises(FichierCorrompu):
        _sauver(donnees, destination, phrase, maintenant)
    assert list(destination.iterdir()) == []


def test_aucune_ancienne_sauvegarde_supprimee_ni_ecrasee(donnees, destination, phrase, maintenant):
    premiere = _sauver(donnees, destination, phrase, maintenant)
    seconde = _sauver(donnees, destination, phrase, maintenant + timedelta(days=1))
    assert sorted(destination.iterdir()) == sorted([premiere, seconde])
    avant = premiere.read_bytes()
    with pytest.raises(ErreurSauvegarde):
        _sauver(donnees, destination, phrase, maintenant)  # même seconde : refus
    assert premiere.read_bytes() == avant


def test_base_ou_destination_absente(donnees, destination, phrase, maintenant, tmp_path):
    with pytest.raises(ErreurSauvegarde):
        sauvegarder(base=tmp_path / "absente.sqlite3", documents=donnees["documents"],
                    destination=destination, phrase=phrase, maintenant=maintenant)
    assert not (tmp_path / "absente.sqlite3").exists()
    with pytest.raises(ErreurSauvegarde):
        sauvegarder(base=donnees["base"], documents=donnees["documents"],
                    destination=tmp_path / "support-absent", phrase=phrase, maintenant=maintenant)


def _archive_piegee(tmp_path, phrase, entrees: dict[str, bytes], base="ortho.sqlite3",
                    hors_manifeste: dict[str, bytes] | None = None) -> Path:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        fichiers = []
        for nom, contenu in entrees.items():
            archive.writestr(nom, contenu)
            fichiers.append({"chemin": nom, "taille": len(contenu),
                             "sha256": hashlib.sha256(contenu).hexdigest()})
        for nom, contenu in (hors_manifeste or {}).items():
            archive.writestr(nom, contenu)
        archive.writestr("manifeste.json", json.dumps(
            {"format": 1, "date": "2026-11-12", "base": base, "fichiers": fichiers}))
    clair = tmp_path / "piege.zip"
    clair.write_bytes(tampon.getvalue())
    chiffre = tmp_path / "piege.orthosav"
    chiffrer_fichier(clair, chiffre, phrase)
    return chiffre


@pytest.mark.parametrize(
    "nom_piege",
    ["../evade.txt", "documents/../../evade.txt", "/evade.txt", "C:/evade.txt",
     "documents\\..\\..\\evade.txt", "documents/c:evade.txt"],
)
def test_chemins_sortant_du_dossier_refuses(nom_piege, donnees, phrase, tmp_path):
    fichier = _archive_piegee(
        tmp_path, phrase, {"ortho.sqlite3": donnees["base"].read_bytes(), nom_piege: b"piege"}
    )
    vers = tmp_path / "cible" / "r"
    with pytest.raises(SauvegardeInvalide):
        restaurer(fichier=fichier, phrase=phrase, vers=vers)
    assert not vers.exists()
    assert not list(tmp_path.rglob("evade.txt"))


def test_empreinte_incorrecte_refusee(donnees, phrase, tmp_path):
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        archive.writestr("ortho.sqlite3", donnees["base"].read_bytes())
        archive.writestr("documents/a.txt", b"contenu reel")
        archive.writestr("manifeste.json", json.dumps({"format": 1, "base": "ortho.sqlite3", "fichiers": [
            {"chemin": "ortho.sqlite3", "taille": donnees["base"].stat().st_size,
             "sha256": hashlib.sha256(donnees["base"].read_bytes()).hexdigest()},
            {"chemin": "documents/a.txt", "taille": 12, "sha256": "0" * 64},
        ]}))
    clair = tmp_path / "a.zip"
    clair.write_bytes(tampon.getvalue())
    chiffrer_fichier(clair, tmp_path / "a.orthosav", phrase)
    with pytest.raises(SauvegardeInvalide):
        restaurer(fichier=tmp_path / "a.orthosav", phrase=phrase, vers=tmp_path / "r")
    assert not (tmp_path / "r").exists()


def test_archive_construite_a_la_main_se_restaure(donnees, phrase, tmp_path):
    """Témoin des tests de pièges : sans piège, la même construction est acceptée."""
    fichier = _archive_piegee(tmp_path, phrase, {"ortho.sqlite3": donnees["base"].read_bytes()})
    assert restaurer(fichier=fichier, phrase=phrase, vers=tmp_path / "ok").integrite_base == "ok"


def test_entree_hors_manifeste_refusee(donnees, phrase, tmp_path):
    fichier = _archive_piegee(tmp_path, phrase, {"ortho.sqlite3": donnees["base"].read_bytes()},
                              hors_manifeste={"documents/intrus.txt": b"non declare"})
    with pytest.raises(SauvegardeInvalide):
        restaurer(fichier=fichier, phrase=phrase, vers=tmp_path / "r")
    assert not (tmp_path / "r").exists()


def test_base_restauree_non_integre_refusee(phrase, tmp_path):
    fichier = _archive_piegee(tmp_path, phrase, {"ortho.sqlite3": b"pas une base SQLite" * 100})
    with pytest.raises(SauvegardeInvalide):
        restaurer(fichier=fichier, phrase=phrase, vers=tmp_path / "r")
    assert not (tmp_path / "r").exists()


# --- sauvegarde_due ----------------------------------------------------------

M = datetime(2026, 11, 12, 9, 0, tzinfo=PARIS)


@pytest.mark.parametrize(
    ("derniere", "maintenant", "due"),
    [
        (None, M, True),
        (datetime(2026, 11, 12, 0, 0, tzinfo=PARIS), M, False),  # minuit pile aujourd'hui
        (datetime(2026, 11, 12, 8, 59, tzinfo=PARIS), M, False),
        (datetime(2026, 11, 11, 23, 59, 59, tzinfo=PARIS), M, True),  # hier soir
        (datetime(2026, 11, 1, 12, 0, tzinfo=PARIS), M, True),
        (datetime(2026, 11, 13, 1, 0, tzinfo=PARIS), M, True),  # horloge reculée
        # 23 h 30 UTC le 11 = 0 h 30 à Paris le 12 : même jour civil local.
        (datetime(2026, 11, 11, 23, 30, tzinfo=timezone.utc), M, False),
        # 22 h 30 UTC le 11 = 23 h 30 à Paris le 11 : veille.
        (datetime(2026, 11, 11, 22, 30, tzinfo=timezone.utc), M, True),
        (datetime(2026, 11, 12, 7, 0), datetime(2026, 11, 12, 9, 0), False),  # heures locales naïves
        (datetime(2026, 11, 11, 7, 0), datetime(2026, 11, 12, 9, 0), True),
    ],
)
def test_sauvegarde_due(derniere, maintenant, due):
    assert sauvegarde_due(derniere, maintenant) is due


# --- État local ----------------------------------------------------------------


def test_etat_absent_puis_aller_retour(tmp_path):
    assert lire_etat(tmp_path) == EtatSauvegarde()
    etat = EtatSauvegarde(derniere_reussie=M, destination=tmp_path / "support",
                          dernier_fichier="ortho-sauvegarde-20261112-090000.orthosav")
    ecrire_etat(tmp_path, etat)
    assert lire_etat(tmp_path) == etat
    assert [p.name for p in tmp_path.iterdir()] == ["sauvegarde_etat.json"]


def test_etat_illisible_ignore(tmp_path):
    (tmp_path / "sauvegarde_etat.json").write_text("{pas du json", encoding="utf-8")
    assert lire_etat(tmp_path) == EtatSauvegarde()
