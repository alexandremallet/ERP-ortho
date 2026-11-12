"""Téléchargement des fichiers publics de l'Annuaire Santé (brief §9, ligne « Annuaire
Santé » ; §6.3 « Envoi »). Aucun import de Django ici.

Deux fichiers en libre accès de l'Agence du numérique en santé, publiés sur data.gouv.fr,
téléchargés puis interrogés EN LOCAL par ``apps.referentiels.annuaire`` : rien ne sort
du poste.

- ``ps-libreacces-personne-activite.txt`` (~830 Mo, une ligne par activité d'un
  professionnel, 56 colonnes) : https://www.data.gouv.fr/datasets/69025e6c73d1f9b79ca3c365
- ``extraction-correspondance-mssante.txt`` (~95 Mo, une ligne par boîte aux lettres
  MSSanté, 31 colonnes) : https://www.data.gouv.fr/datasets/6902546dfc27585fa038d104

Format : UTF-8, séparateur « | », une ligne d'en-tête. Les colonnes se lisent par leur
NOM, jamais par leur rang.

- ``AnnuaireSimule`` (défaut en développement et dans les tests) dépose de petits
  fichiers FICTIFS de même forme (mêmes en-têtes complets).
- Le téléchargement réel n'existe pas encore : ``registre.annuaire()`` lève
  ``ConnecteurReelIndisponible`` hors simulation ; d'ici là, les deux fichiers se
  téléchargent à la main et se passent à ``manage.py importer_annuaire``.

# DÉCISION PROVISOIRE : seuls les noms de colonnes cités par la tâche ont été vérifiés
# sur les en-têtes réels ; les autres noms des en-têtes ci-dessous servent à produire des
# fichiers fictifs de même largeur (56 et 31 colonnes) et ne sont jamais lus.
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from .base import ErreurReseau

NOM_FICHIER_PERSONNES = "ps-libreacces-personne-activite.txt"
NOM_FICHIER_MSSANTE = "extraction-correspondance-mssante.txt"
SOURCE_PERSONNES = "https://www.data.gouv.fr/datasets/69025e6c73d1f9b79ca3c365"
SOURCE_MSSANTE = "https://www.data.gouv.fr/datasets/6902546dfc27585fa038d104"
SEPARATEUR = "|"

ENTETE_PERSONNES: tuple[str, ...] = (
    "Type d'identifiant PP",
    "Identifiant PP",
    "Identification nationale PP",
    "Code civilité d'exercice",
    "Libellé civilité d'exercice",
    "Code civilité",
    "Libellé civilité",
    "Nom d'exercice",
    "Prénom d'exercice",
    "Code profession",
    "Libellé profession",
    "Code catégorie professionnelle",
    "Libellé catégorie professionnelle",
    "Code type savoir-faire",
    "Libellé type savoir-faire",
    "Code savoir-faire",
    "Libellé savoir-faire",
    "Code mode exercice",
    "Libellé mode exercice",
    "Numéro SIRET site",
    "Numéro SIREN site",
    "Numéro FINESS site",
    "Numéro FINESS établissement juridique",
    "Identifiant technique de la structure",
    "Raison sociale site",
    "Enseigne commerciale site",
    "Complément destinataire (coord. structure)",
    "Complément point géographique (coord. structure)",
    "Numéro Voie (coord. structure)",
    "Indice répétition voie (coord. structure)",
    "Code type de voie (coord. structure)",
    "Libellé type de voie (coord. structure)",
    "Libellé Voie (coord. structure)",
    "Mention distribution (coord. structure)",
    "Bureau cedex (coord. structure)",
    "Code postal (coord. structure)",
    "Code commune (coord. structure)",
    "Libellé commune (coord. structure)",
    "Code pays (coord. structure)",
    "Libellé pays (coord. structure)",
    "Téléphone (coord. structure)",
    "Téléphone 2 (coord. structure)",
    "Télécopie (coord. structure)",
    "Adresse e-mail (coord. structure)",
    "Code Département (structure)",
    "Libellé Département (structure)",
    "Ancien identifiant de la structure",
    "Autorité d'enregistrement",
    "Code secteur d'activité",
    "Libellé secteur d'activité",
    "Code section tableau pharmaciens",
    "Libellé section tableau pharmaciens",
    "Code rôle",
    "Libellé rôle",
    "Code genre activité",
    "Libellé genre activité",
)

ENTETE_MSSANTE: tuple[str, ...] = (
    "Type de BAL",
    "Adresse BAL",
    "Type d'identifiant PP",
    "Identifiant PP",
    "Identification nationale PP",
    "Type d'identifiant structure",
    "Identification Structure",
    "Service de rattachement",
    "Civilité d'exercice",
    "Nom d'exercice",
    "Prénom d'exercice",
    "Catégorie professionnelle",
    "Libellé catégorie professionnelle",
    "Code Profession",
    "Libellé Profession",
    "Code savoir-faire",
    "Libellé savoir-faire",
    "Dématérialisation",
    "Raison Sociale structure BAL",
    "Enseigne commerciale structure BAL",
    "Complément localisation structure BAL",
    "Complément distribution structure BAL",
    "Numéro Voie structure BAL",
    "Complément Numéro Voie structure BAL",
    "Type Voie structure BAL",
    "Libellé Voie structure BAL",
    "Lieu-dit / Mention structure BAL",
    "Ligne Acheminement structure BAL",
    "Code postal structure BAL",
    "Département structure BAL",
    "Pays structure BAL",
)

assert len(ENTETE_PERSONNES) == 56 and len(set(ENTETE_PERSONNES)) == 56
assert len(ENTETE_MSSANTE) == 31 and len(set(ENTETE_MSSANTE)) == 31


# --- Écriture de fichiers de même forme (simulation et tests) ------------------------


def _ligne(entete: tuple[str, ...], valeurs: Mapping[str, str]) -> str:
    inconnues = set(valeurs) - set(entete)
    if inconnues:
        raise KeyError(f"Colonnes inconnues : {sorted(inconnues)}")
    return SEPARATEUR.join(str(valeurs.get(nom, "") or "") for nom in entete) + "\n"


def _ecrire_en_flux(destination: Path, entete: tuple[str, ...],
                    lignes: Iterable[Mapping[str, str]]) -> Path:
    """Écrit l'en-tête puis chaque ligne au fil de l'eau (jamais tout en mémoire), dans
    un fichier temporaire remplacé atomiquement."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.",
                                      suffix=".partiel")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as sortie:
            sortie.write(SEPARATEUR.join(entete) + "\n")
            for valeurs in lignes:
                sortie.write(_ligne(entete, valeurs))
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise
    return destination


def ecrire_fichier_personnes(destination: Path, lignes: Iterable[Mapping[str, str]]) -> Path:
    """Fichier de même forme que ``ps-libreacces-personne-activite.txt`` ; chaque ligne
    est un dictionnaire {nom de colonne: valeur}, les colonnes absentes restent vides."""
    return _ecrire_en_flux(destination, ENTETE_PERSONNES, lignes)


def ecrire_fichier_mssante(destination: Path, lignes: Iterable[Mapping[str, str]]) -> Path:
    """Fichier de même forme que ``extraction-correspondance-mssante.txt``."""
    return _ecrire_en_flux(destination, ENTETE_MSSANTE, lignes)


def ligne_personne(*, rpps: str, nom: str, prenom: str, code_profession: str = "10",
                   civilite: str = "Docteur", savoir_faire: str = "Médecine générale",
                   mode_exercice: str = "Libéral", raison_sociale: str = "",
                   numero_voie: str = "", type_voie: str = "", voie: str = "",
                   code_postal: str = "", commune: str = "", telephone: str = "",
                   telephone2: str = "", email: str = "") -> dict[str, str]:
    """Une ligne « personne-activité » fictive, par noms de colonnes."""
    libelle_profession = {"10": "Médecin", "91": "Orthophoniste", "60": "Infirmier"}.get(
        code_profession, "Autre profession")
    return {
        "Type d'identifiant PP": "8",
        "Identifiant PP": rpps,
        "Identification nationale PP": f"8{rpps}",
        "Libellé civilité d'exercice": civilite,
        "Nom d'exercice": nom,
        "Prénom d'exercice": prenom,
        "Code profession": code_profession,
        "Libellé profession": libelle_profession,
        "Libellé savoir-faire": savoir_faire,
        "Libellé mode exercice": mode_exercice,
        "Raison sociale site": raison_sociale,
        "Numéro Voie (coord. structure)": numero_voie,
        "Libellé type de voie (coord. structure)": type_voie,
        "Libellé Voie (coord. structure)": voie,
        "Code postal (coord. structure)": code_postal,
        "Libellé commune (coord. structure)": commune,
        "Téléphone (coord. structure)": telephone,
        "Téléphone 2 (coord. structure)": telephone2,
        "Adresse e-mail (coord. structure)": email,
    }


def ligne_mssante(*, rpps: str, adresse: str, nom: str = "", prenom: str = "",
                  code_profession: str = "10", type_bal: str = "PER",
                  raison_sociale: str = "", code_postal: str = "") -> dict[str, str]:
    """Une ligne « boîte MSSanté » fictive, par noms de colonnes."""
    return {
        "Type de BAL": type_bal,
        "Adresse BAL": adresse,
        "Type d'identifiant PP": "8" if rpps else "",
        "Identifiant PP": rpps,
        "Identification nationale PP": f"8{rpps}" if rpps else "",
        "Nom d'exercice": nom,
        "Prénom d'exercice": prenom,
        "Code Profession": code_profession,
        "Raison Sociale structure BAL": raison_sociale,
        "Code postal structure BAL": code_postal,
    }


# --- Jeu fictif de la simulation ------------------------------------------------------
# Noms, numéros et adresses inventés : RPPS « 1999999xxxx », téléphones « 0100000xxx »,
# domaines « .invalid » (sauf la forme d'interopérabilité Apicrypt, dont seul le domaine
# est réel : rien n'y est jamais envoyé).

PERSONNES_FICTIVES: tuple[dict[str, str], ...] = (
    ligne_personne(rpps="19999990001", nom="LEFICTIF", prenom="Hélène",
                   raison_sociale="Cabinet médical des Tilleuls (fictif)", numero_voie="12",
                   type_voie="Rue", voie="des Exemples", code_postal="99001",
                   commune="Villefictive", telephone="0100000001"),
    ligne_personne(rpps="19999990001", nom="LEFICTIF", prenom="Hélène",
                   savoir_faire="Gériatrie", mode_exercice="Salarié",
                   raison_sociale="EHPAD Les Fictifs", numero_voie="3", type_voie="Avenue",
                   voie="Imaginaire", code_postal="99002", commune="Bourgfictif",
                   telephone="0100000002", telephone2="0100000003"),
    ligne_personne(rpps="19999990002", nom="DUPRÉ-EXEMPLE", prenom="Jean-Noël",
                   raison_sociale="Maison de santé fictive", numero_voie="1", type_voie="Place",
                   voie="du Modèle", code_postal="99001", commune="Villefictive",
                   telephone="0100000004"),
    ligne_personne(rpps="19999990003", nom="MARTINFICTIF", prenom="Claire",
                   code_postal="99003", commune="Hameaufictif", telephone="0100000005",
                   raison_sociale="Cabinet fictif du Bourg", numero_voie="7", type_voie="Rue",
                   voie="Inventée"),
    ligne_personne(rpps="19999990004", nom="MARTINFICTIF", prenom="Claire",
                   code_postal="99004", commune="Autrefictif", telephone="0100000006",
                   raison_sociale="Centre fictif", numero_voie="9", type_voie="Chemin",
                   voie="Supposé"),
    ligne_personne(rpps="19999990005", nom="ORTHOFICTIVE", prenom="Paule",
                   code_profession="91", savoir_faire="", code_postal="99001",
                   commune="Villefictive"),
)

MSSANTE_FICTIVES: tuple[dict[str, str], ...] = (
    ligne_mssante(rpps="19999990001", adresse="helene.lefictif@mssante.invalid",
                  nom="LEFICTIF", prenom="Hélène", raison_sociale="Cabinet médical des Tilleuls (fictif)",
                  code_postal="99001"),
    ligne_mssante(rpps="19999990002", adresse="jean-noel.dupre-exemple@interop-mssante.apicrypt.org",
                  nom="DUPRÉ-EXEMPLE", prenom="Jean-Noël"),
    ligne_mssante(rpps="19999990005", adresse="paule.orthofictive@mssante.invalid",
                  code_profession="91"),
    ligne_mssante(rpps="", adresse="secretariat@structure-fictive.invalid", type_bal="ORG",
                  code_profession=""),
)


# --- Interface et simulation ----------------------------------------------------------


@dataclass(frozen=True)
class FichiersAnnuaire:
    """Fichiers déposés par un téléchargement ; ``mssante`` peut manquer."""

    personnes: Path
    mssante: Path | None
    simule: bool


@runtime_checkable
class ConnecteurAnnuaire(Protocol):
    simule: bool

    def telecharger(self, destination: Path) -> FichiersAnnuaire:
        """Dépose les deux fichiers dans ``destination`` ; lève ErreurReseau."""
        ...


class AnnuaireSimule:
    """Dépose de petits fichiers fictifs de même forme : aucun appel réseau.

    ``personnes`` / ``mssante`` : lignes à écrire (jeu fictif par défaut) ;
    ``hors_ligne = True`` simule une panne réseau.
    """

    simule = True

    def __init__(self, personnes: Iterable[Mapping[str, str]] | None = None,
                 mssante: Iterable[Mapping[str, str]] | None = None):
        self.personnes = tuple(PERSONNES_FICTIVES if personnes is None else personnes)
        self.mssante = tuple(MSSANTE_FICTIVES if mssante is None else mssante)
        self.hors_ligne = False
        self.telechargements: list[FichiersAnnuaire] = []

    def telecharger(self, destination: Path) -> FichiersAnnuaire:
        if self.hors_ligne:
            raise ErreurReseau("Simulation : Annuaire Santé injoignable.")
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        fichiers = FichiersAnnuaire(
            personnes=ecrire_fichier_personnes(destination / NOM_FICHIER_PERSONNES, self.personnes),
            mssante=ecrire_fichier_mssante(destination / NOM_FICHIER_MSSANTE, self.mssante),
            simule=True,
        )
        self.telechargements.append(fichiers)
        return fichiers


__all__ = [
    "NOM_FICHIER_PERSONNES", "NOM_FICHIER_MSSANTE", "SOURCE_PERSONNES", "SOURCE_MSSANTE",
    "ENTETE_PERSONNES", "ENTETE_MSSANTE", "SEPARATEUR",
    "ecrire_fichier_personnes", "ecrire_fichier_mssante", "ligne_personne", "ligne_mssante",
    "PERSONNES_FICTIVES", "MSSANTE_FICTIVES",
    "FichiersAnnuaire", "ConnecteurAnnuaire", "AnnuaireSimule",
]
