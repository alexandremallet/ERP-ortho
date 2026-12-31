"""Le dossier « secrets » du dossier des données (clé du modèle payant de l'assistant,
décision D108) n'entre jamais dans une sauvegarde : seuls la base, les documents et les
journaux y vont.

Clé FICTIVE, base et documents fictifs, dans tmp_path ; CoffreMemoire, jamais le vrai coffre.
"""
import pytest

from apps.sauvegarde import automatique, service
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, CoffreMemoire

pytestmark = pytest.mark.django_db

CLE_FICTIVE = b"cle-fictive-de-test-0000-TEMOIN"


def test_la_cle_du_modele_payant_n_est_jamais_sauvegardee(donnees, destination, phrase,
                                                           maintenant, monkeypatch, settings,
                                                           tmp_path):
    monkeypatch.setattr(automatique, "chemins",
                        lambda: (donnees["base"], donnees["documents"], donnees["dossier"]))
    settings.DATA_DIR = donnees["dossier"]
    secrets = donnees["dossier"] / "secrets"
    secrets.mkdir()
    (secrets / "anthropic.key").write_bytes(CLE_FICTIVE)
    (secrets / "LISEZ-MOI.txt").write_text("mode d'emploi fictif", encoding="utf-8")
    service.ecrire_etat(donnees["dossier"], service.EtatSauvegarde(derniere_reussie=None,
                                                                  destination=destination))

    resultat = automatique.sauvegarder_si_due(
        maintenant, coffre=CoffreMemoire({NOM_PHRASE_SAUVEGARDE: phrase}))
    assert resultat.faite

    restauree = tmp_path / "restauree"
    service.restaurer(fichier=resultat.fichier, phrase=phrase, vers=restauree)
    noms = {p.relative_to(restauree).as_posix() for p in restauree.rglob("*")}
    assert not [n for n in noms if "secrets" in n or n.endswith(".key")]
    for fichier in restauree.rglob("*"):
        if fichier.is_file():
            assert CLE_FICTIVE not in fichier.read_bytes(), fichier
