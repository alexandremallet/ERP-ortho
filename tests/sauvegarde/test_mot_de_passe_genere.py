"""Décision D113 (réponse du 22/11/2026 à la question 34) : mot de passe de la sauvegarde
fabriqué par le logiciel, sur le poste.

- 64 caractères, lettres sans accent, chiffres et signes ASCII que 7-Zip relit ;
- affiché une fois, avec « Copier » et la consigne KeePass ; rangé dans le coffre de
  Windows seulement après la case « Je l'ai enregistré… » cochée et confirmée ;
- jamais dans un journal, le journal d'audit, une URL ou la session ; page non mise en cache ;
- aller-retour sauvegarde → restauration avec un mot de passe fabriqué, par le logiciel et
  par le vrai 7-Zip s'il est installé ;
- mot de passe tapé à la main : 16 caractères au moins ; un ancien plus court fonctionne.

CoffreMemoire partout (jamais le vrai coffre) ; données fictives dans tmp_path. Aucun vrai
mot de passe : chaque mot de passe est tiré pendant le test.
"""
import json
import logging
import string

import pytest
from django.urls import reverse

from apps.sauvegarde import mot_de_passe, service, zip_aes
from apps.sauvegarde.chiffrement import PhraseIncorrecte
from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE
from apps.sauvegarde.mot_de_passe import (
    ALPHABET,
    LONGUEUR_GENERE,
    est_mot_de_passe_genere,
    generer_mot_de_passe,
)
from apps.socle.models import Journal

from .test_7zip import SEPT_ZIP, _7z
from .test_ecrans import (  # noqa: F401  (fixtures : session, coffre en mémoire, données)
    coffre,
    connecte,
    environnement,
    sans_google_drive,
    utilisateur,
)

CONSIGNE = "Collez-le maintenant dans votre gestionnaire de mots de passe (KeePass)"
CASE = "enregistré dans mon gestionnaire de mots de passe"


def _journal_brut() -> str:
    return json.dumps(list(Journal.objects.values("action", "detail", "objet_type")),
                      ensure_ascii=False)


def _mot_de_passe_affiche(page: str) -> str:
    debut = page.index('id="mot-de-passe-genere"')
    valeur = page.index('value="', debut) + len('value="')
    return page[valeur:page.index('"', valeur)]


# --- Fabrication ------------------------------------------------------------------------


def test_forme_du_mot_de_passe_fabrique():
    tires = {generer_mot_de_passe() for _ in range(200)}
    assert len(tires) == 200  # jamais deux fois le même
    for mot in tires:
        assert len(mot) == LONGUEUR_GENERE == 64
        assert set(mot) <= set(ALPHABET)
        assert zip_aes.mot_de_passe_portable(mot)
        assert mot == mot.strip() and " " not in mot
        assert est_mot_de_passe_genere(mot)
        for classe in (string.ascii_lowercase, string.ascii_uppercase, string.digits,
                       mot_de_passe.SIGNES):
            assert any(c in classe for c in mot)
    # Aucun caractère qui surprendrait 7-Zip, KeePass ou l'invite de commandes.
    for interdit in " \"'`\\%^&|<>!(){}[]":
        assert interdit not in ALPHABET
    assert all(c.isascii() for c in ALPHABET)


def test_tirage_par_le_module_secrets(monkeypatch):
    appels = []
    vrai_choix = mot_de_passe.secrets.choice

    def choix(sequence):
        appels.append(1)
        return vrai_choix(sequence)

    monkeypatch.setattr(mot_de_passe.secrets, "choice", choix)
    generer_mot_de_passe()
    assert len(appels) >= LONGUEUR_GENERE


@pytest.mark.parametrize("mot", ["", "a" * 63, "a" * 65, "é" * 64, " " + "a" * 63,
                                 "a" * 63 + "!"])
def test_forme_refusee(mot):
    assert not est_mot_de_passe_genere(mot)


def test_aller_retour_sauvegarde_restauration(donnees, destination, maintenant, tmp_path):
    mot = generer_mot_de_passe()
    fichier = service.sauvegarder(base=donnees["base"], documents=donnees["documents"],
                                  destination=destination, phrase=mot, maintenant=maintenant)
    rapport = service.restaurer(fichier=fichier, phrase=mot, vers=tmp_path / "restauree")
    assert rapport.integrite_base == "ok"
    with pytest.raises(PhraseIncorrecte):
        service.restaurer(fichier=fichier, phrase=generer_mot_de_passe(),
                          vers=tmp_path / "refusee")


@pytest.mark.skipif(SEPT_ZIP is None, reason="7-Zip n'est pas installé sur ce poste")
def test_aller_retour_avec_le_vrai_7zip(donnees, destination, maintenant, tmp_path):
    """Le mot de passe fabriqué ouvre la sauvegarde dans 7-Zip, et une archive faite par
    7-Zip avec ce mot de passe se relit par le logiciel."""
    mot = generer_mot_de_passe()
    fichier = service.sauvegarder(base=donnees["base"], documents=donnees["documents"],
                                  destination=destination, phrase=mot, maintenant=maintenant)
    assert _7z("t", "-p" + mot, str(fichier), cwd=tmp_path).returncode == 0
    externe = tmp_path / "externe"
    assert _7z("x", "-p" + mot, f"-o{externe}", str(fichier), cwd=tmp_path).returncode == 0
    assert (externe / service.NOM_INTERNE).is_file()
    autre = generer_mot_de_passe()
    assert _7z("t", "-p" + autre, str(fichier), cwd=tmp_path).returncode != 0

    source = tmp_path / "source"
    source.mkdir()
    contenu = b"contenu fictif " * 500
    (source / "essai.bin").write_bytes(contenu)
    archive = tmp_path / "par-7zip.zip"
    creation = _7z("a", "-tzip", "-mem=AES256", "-p" + mot, str(archive), "essai.bin",
                   cwd=source)
    assert creation.returncode == 0, creation.stdout.decode("utf-8", "replace")
    sortie = tmp_path / "relu.bin"
    with open(archive, "rb") as entree, open(sortie, "wb") as ecrit:
        zip_aes.extraire(entree, "essai.bin", ecrit, mot)
    assert sortie.read_bytes() == contenu


# --- Écran ------------------------------------------------------------------------------

avec_base = pytest.mark.django_db


@avec_base
def test_bouton_sur_l_ecran(connecte, coffre):
    page = connecte.get(reverse("sauvegarde:ecran")).content.decode()
    assert "Générer un mot de passe fort" in page
    assert reverse("sauvegarde:generer") in page
    assert "16 caractères au moins" in page
    # Une seule <form> dans la section du mot de passe (saisie à la main) : le bouton
    # « Générer » soumet un formulaire placé hors de la section (attribut form=).
    debut = page.index('id="phrase"')
    section = page[debut:page.index("</section>", debut)]
    assert section.count("<form") == 1
    assert 'form="form-generer-mot-de-passe"' in section
    assert 'id="form-generer-mot-de-passe"' in page


@avec_base
def test_generer_affiche_une_fois_sans_rien_enregistrer(connecte, coffre, caplog):
    caplog.set_level(logging.DEBUG)
    reponse = connecte.post(reverse("sauvegarde:generer"))
    assert reponse.status_code == 200  # pas de redirection : rien dans une URL
    assert "no-store" in reponse["Cache-Control"]
    page = reponse.content.decode()
    mot = _mot_de_passe_affiche(page)
    assert est_mot_de_passe_genere(mot)
    assert page.count(mot) == 1  # affiché une seule fois, dans le champ
    assert CONSIGNE in page and CASE in page and ">Copier<" in page
    assert "sauvegarde/mot_de_passe.js" in page and "<script>" not in page
    # Rien d'enregistré, rien de journalisé, rien en session.
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None
    assert not Journal.objects.filter(action="sauvegarde_phrase_definie").exists()
    assert mot not in _journal_brut() and mot not in caplog.text
    assert mot not in json.dumps(dict(connecte.session.items()), default=str)

    # Un second clic fabrique un autre mot de passe.
    autre = _mot_de_passe_affiche(connecte.post(reverse("sauvegarde:generer")).content.decode())
    assert autre != mot


@avec_base
def test_case_non_cochee_rien_n_est_enregistre(connecte, coffre):
    mot = _mot_de_passe_affiche(connecte.post(reverse("sauvegarde:generer")).content.decode())
    reponse = connecte.post(reverse("sauvegarde:confirmer_generee"), {"phrase": mot})
    assert reponse.status_code == 200 and "no-store" in reponse["Cache-Control"]
    page = reponse.content.decode()
    assert "Cochez la case" in page
    assert _mot_de_passe_affiche(page) == mot  # même étape, même mot de passe
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None


@avec_base
def test_confirmation_range_dans_le_coffre_sans_journaliser(connecte, coffre, caplog):
    caplog.set_level(logging.DEBUG)
    mot = _mot_de_passe_affiche(connecte.post(reverse("sauvegarde:generer")).content.decode())
    reponse = connecte.post(reverse("sauvegarde:confirmer_generee"),
                            {"phrase": mot, "enregistre": "on"})
    assert reponse.status_code == 302 and reponse["Location"] == reverse("sauvegarde:ecran")
    assert mot not in reponse["Location"]
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) == mot
    page = connecte.get(reponse["Location"]).content.decode()
    assert mot not in page and "Mot de passe : <strong>défini</strong>" in page
    assert Journal.objects.get(action="sauvegarde_phrase_definie").detail == {
        "remplacement": False, "genere": True}
    assert mot not in _journal_brut() and mot not in caplog.text
    assert mot not in json.dumps(dict(connecte.session.items()), default=str)


@avec_base
def test_remplacement_previent_pour_les_anciennes_sauvegardes(connecte, coffre):
    coffre.ecrire(NOM_PHRASE_SAUVEGARDE, "ancien mot de passe fictif assez long")
    page = connecte.post(reverse("sauvegarde:generer")).content.decode()
    assert "Il remplacera le mot de passe actuel" in page
    mot = _mot_de_passe_affiche(page)
    page = connecte.post(reverse("sauvegarde:confirmer_generee"),
                         {"phrase": mot, "enregistre": "on"}, follow=True).content.decode()
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) == mot
    assert "ancien" in page and mot not in page


@avec_base
@pytest.mark.parametrize("modifie", ["court-fictif", "x" * 64 + "y", "é" * 64])
def test_mot_de_passe_modifie_refuse(connecte, coffre, modifie):
    page = connecte.post(reverse("sauvegarde:confirmer_generee"),
                         {"phrase": modifie, "enregistre": "on"}, follow=True).content.decode()
    assert "pas celui fabriqué par le logiciel" in page
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None
    assert modifie not in page


@avec_base
def test_session_exigee(client, utilisateur, coffre):  # noqa: F811
    for nom in ("generer", "confirmer_generee"):
        reponse = client.post(reverse(f"sauvegarde:{nom}"),
                              {"phrase": generer_mot_de_passe(), "enregistre": "on"})
        assert reponse.status_code == 302 and reverse("socle:connexion") in reponse["Location"]
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None


@avec_base
def test_get_refuse(connecte, coffre):
    assert connecte.get(reverse("sauvegarde:generer")).status_code == 405
    assert connecte.get(reverse("sauvegarde:confirmer_generee")).status_code == 405


# --- Mot de passe tapé à la main : 16 caractères au moins (D113) -------------------------


@avec_base
def test_saisie_a_la_main_16_caracteres_au_moins(connecte, coffre):
    quinze = "fictif-15-carac"
    assert len(quinze) == 15
    page = connecte.post(reverse("sauvegarde:phrase"),
                         {"phrase": quinze, "confirmation": quinze}).content.decode()
    assert "Mot de passe trop court : 16 caractères au moins" in page and quinze not in page
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) is None

    seize = quinze + "!"
    connecte.post(reverse("sauvegarde:phrase"), {"phrase": seize, "confirmation": seize})
    assert coffre.lire(NOM_PHRASE_SAUVEGARDE) == seize


@avec_base
def test_ancien_mot_de_passe_plus_court_continue_de_fonctionner(connecte, coffre, destination):
    ancien = "fictif-12car"
    assert len(ancien) == 12
    coffre.ecrire(NOM_PHRASE_SAUVEGARDE, ancien)
    page = connecte.get(reverse("sauvegarde:ecran")).content.decode()
    assert "Mot de passe : <strong>défini</strong>" in page
    assert "il continue de fonctionner" in page and ancien not in page
    connecte.post(reverse("sauvegarde:destination"), {"chemin": str(destination)})
    page = connecte.post(reverse("sauvegarde:maintenant"), follow=True).content.decode()
    assert "Sauvegarde réussie" in page
    (fichier,) = destination.iterdir()
    assert service.restaurer(fichier=fichier, phrase=ancien,
                             vers=destination.parent / "restauree").integrite_base == "ok"


def test_commande_exige_16_caracteres(monkeypatch):
    from django.core.management.base import CommandError

    from apps.sauvegarde.management.commands import sauvegarder

    saisies = iter(["fictif-15-carac"])
    monkeypatch.setattr(sauvegarder.getpass, "getpass", lambda invite="": next(saisies))
    with pytest.raises(CommandError, match="16 caractères au moins"):
        sauvegarder.demander_nouvelle_phrase()
