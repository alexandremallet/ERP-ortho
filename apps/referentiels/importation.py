"""Import initial des référentiels depuis les exports CSV du Google Sheet (brief §6.1).

Trois onglets, importés dans cet ordre et dans UNE transaction : Etablissements,
Contacts, Patients. Chaque ligne est soit créée, soit reconnue comme doublon (d'une
fiche déjà en base ou d'une ligne précédente du fichier), soit écartée avec son motif.

Dédoublonnage sur `cle_rapprochement` des modèles. Un doublon ne crée rien : il complète
les champs vides de la fiche existante et n'écrase jamais une valeur déjà renseignée.

Confidentialité (brief §10) : le rapport et les journaux techniques ne citent jamais la
valeur d'une cellule ; ils désignent les lignes par onglet et numéro de ligne, et les
fiches par leur numéro interne.

# DÉCISION PROVISOIRE : en-têtes et synonymes tirés du schéma draw.io du prototype,
# à confirmer sur les vrais exports du Google Sheet.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

from .models import (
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
from .normalisation import chiffres, cle

logger = logging.getLogger("ortho.import")

ETABLISSEMENTS = "Etablissements"
CONTACTS = "Contacts"
PATIENTS = "Patients"
ONGLETS = (ETABLISSEMENTS, CONTACTS, PATIENTS)

ECARTE = "ecarte"
AVERTISSEMENT = "avertissement"
INFO = "info"
_LIBELLES_NIVEAU = {ECARTE: "écartée", AVERTISSEMENT: "avertissement", INFO: "info"}


# --- Rapport -------------------------------------------------------------------


@dataclass(frozen=True)
class LigneRapport:
    onglet: str
    numero_ligne: int | None  # numéro de ligne du fichier (en-tête = 1) ; None : tout l'onglet
    niveau: str  # "ecarte" | "avertissement" | "info"
    motif: str


@dataclass
class CompteurOnglet:
    """`crees + doublons + ecartes = lues` ; `completes` compte les doublons qui ont
    complété une fiche existante (champ vide renseigné ou rattachement ajouté)."""

    lues: int = 0
    crees: int = 0
    completes: int = 0
    doublons: int = 0
    ecartes: int = 0


@dataclass
class RapportImport:
    simulation: bool = False
    onglets: dict[str, CompteurOnglet] = field(default_factory=dict)
    lignes: list[LigneRapport] = field(default_factory=list)
    colonnes_ignorees: dict[str, list[str]] = field(default_factory=dict)

    def compteur(self, onglet: str) -> CompteurOnglet:
        return self.onglets.setdefault(onglet, CompteurOnglet())

    def ajouter(self, onglet, numero_ligne, niveau, motif):
        self.lignes.append(LigneRapport(onglet, numero_ligne, niveau, motif))

    def filtrer(self, *, onglet: str | None = None, niveau: str | None = None) -> list[LigneRapport]:
        return [
            ligne
            for ligne in self.lignes
            if (onglet is None or ligne.onglet == onglet) and (niveau is None or ligne.niveau == niveau)
        ]

    def en_texte(self) -> str:
        sortie = ["Import des référentiels"]
        if self.simulation:
            sortie[0] += " — SIMULATION : rien n'a été écrit"
        sortie.append("")
        for onglet in ONGLETS:
            if onglet not in self.onglets:
                continue
            c = self.onglets[onglet]
            sortie.append(
                f"{onglet} : {c.lues} ligne(s) lue(s) — {c.crees} créée(s), "
                f"{c.doublons} doublon(s) dont {c.completes} fiche(s) complétée(s), "
                f"{c.ecartes} écartée(s)"
            )
        for titre, niveau in (
            ("Lignes écartées", ECARTE),
            ("Avertissements", AVERTISSEMENT),
            ("Informations", INFO),
        ):
            lignes = self.filtrer(niveau=niveau)
            if not lignes:
                continue
            sortie.append("")
            sortie.append(f"{titre} ({len(lignes)}) :")
            for ligne in lignes:
                position = f"ligne {ligne.numero_ligne}" if ligne.numero_ligne else "en-tête"
                sortie.append(f"  {ligne.onglet}, {position} : {ligne.motif}")
        return "\n".join(sortie) + "\n"


class FichierIllisible(Exception):
    """Fichier CSV impossible à lire ou sans les colonnes indispensables."""

    def __init__(self, onglet: str, motif: str):
        super().__init__(f"{onglet} : {motif}")
        self.onglet = onglet
        self.motif = motif


# --- Lecture tolérante des CSV ------------------------------------------------------


def _synonymes(table: dict[str, list[str]]) -> dict[str, str]:
    index = {}
    for champ, libelles in table.items():
        for libelle in [champ, *libelles]:
            k = cle(libelle)
            index.setdefault(k, champ)
            index.setdefault(k.replace(" ", ""), champ)
    return index


COLONNES_ETABLISSEMENTS = _synonymes(
    {
        "id": ["ID", "Identifiant", "Id etablissement"],
        "nom_affichage": ["Nom_Affichage", "Nom affichage", "Nom d'affichage", "Nom affiché",
                          "Nom", "Etablissement", "Nom de l'établissement"],
        "nom_simple": ["Nom_Simple", "Nom simple", "Nom court", "Nom abrégé"],
        "type": ["Type", "Type d'établissement", "Type de lieu", "Catégorie"],
        "telephone": ["Telephone", "Téléphone", "Tel", "Tél"],
        "adresse": ["Adresse", "Adresse postale"],
        "code_postal": ["Code postal", "CP", "Adresse_CP"],
        "ville": ["Ville", "Commune", "Adresse_Ville"],
        "email": ["Email", "E-mail", "Mail", "Courriel"],
        "email_facturation": ["Email facturation", "E-mail de facturation", "Mail facturation"],
        "mode_facturation": ["Type facturation", "Type de facturation", "Mode facturation",
                             "Mode de facturation", "Facturation"],
        "km_aller_retour": ["Km", "Km aller-retour", "Km A/R", "Distance", "Distance aller-retour"],
    }
)

COLONNES_CONTACTS = _synonymes(
    {
        "id": ["ID", "Identifiant", "Id contact"],
        "nom": ["Nom"],
        "prenom": ["Prenom", "Prénom"],
        "type": ["Type", "Type de contact", "Catégorie"],
        "civilite": ["Civilité", "Civ"],
        "etablissement": ["Etablissement", "Etablissements", "Établissement(s)", "Lieu", "Lieux"],
        "adresse_numero": ["Adresse_N°", "Adresse_No", "Adresse_Nº", "Adresse numéro", "N°", "Numéro"],
        "adresse_rue": ["Adresse_Rue", "Rue", "Voie", "Adresse"],
        "code_postal": ["Adresse_CP", "Code postal", "CP"],
        "ville": ["Adresse_Ville", "Ville", "Commune"],
        "email": ["Email", "E-mail", "Mail", "Courriel"],
        "adresse_apicrypt": ["Apicrypt", "Adresse Apicrypt", "Email Apicrypt"],
        "adresse_mssante": ["MSSanté", "Adresse MSSanté", "Mailiz"],
        "telephone": ["Telephone", "Téléphone", "Tel", "Tél"],
        "telephone_portable": ["Portable", "Téléphone portable", "Mobile"],
        "telephone_fixe": ["Fixe", "Téléphone fixe"],
        "telephone_secretariat": ["Téléphone secrétariat", "Tel secrétariat"],
        "canal_prefere": ["Preference_contact", "Préférence de contact", "Canal préféré", "Canal"],
        "rpps": ["RPPS", "N° RPPS", "Numéro RPPS"],
        "adeli": ["ADELI", "N° ADELI", "Numéro ADELI"],
    }
)

COLONNES_PATIENTS = _synonymes(
    {
        "id": ["ID", "Identifiant", "Id patient"],
        "nom": ["Nom"],
        "prenom": ["Prenom", "Prénom"],
        "date_naissance": ["Date_Naissance", "Date de naissance", "Naissance", "Né le", "DDN"],
        "medecin_traitant": ["Medecin_Traitant", "Médecin traitant"],
        "prescripteur_habituel": ["Medecin_Prescripteur", "Médecin prescripteur", "Prescripteur"],
        "referent_familial": ["Réferent_Familial", "Référent familial", "Référent"],
        "date_ald": ["Date_ALD", "Date de l'ALD", "Date ALD"],
        "etablissement": ["Etablissement", "Lieu de vie", "Résidence", "Lieu"],
        "date_deces": ["Date_Deces", "Date de décès", "Décès", "Décédé le"],
        "mutuelle": ["Mutuelle", "Complémentaire"],
        "numero_securite_sociale": ["Numéro de sécurité sociale", "NIR", "N° SS", "Numéro SS"],
    }
)

_COLONNES = {ETABLISSEMENTS: COLONNES_ETABLISSEMENTS, CONTACTS: COLONNES_CONTACTS,
             PATIENTS: COLONNES_PATIENTS}

# Au moins un champ de chaque groupe doit avoir sa colonne.
_COLONNES_INDISPENSABLES = {
    ETABLISSEMENTS: [("nom_affichage", "nom_simple")],
    CONTACTS: [("nom",)],
    PATIENTS: [("nom",), ("prenom",), ("etablissement",)],
}


@dataclass
class TableCSV:
    onglet: str
    colonnes: dict[str, str]  # champ -> en-tête d'origine
    ignorees: list[str]
    lignes: list[tuple[int, dict[str, str]]]  # (numéro de ligne, champ -> valeur brute)


def decoder(contenu: str | bytes) -> str:
    """UTF-8 avec ou sans BOM, sinon cp1252 (export Excel sous Windows)."""
    if isinstance(contenu, bytes):
        try:
            texte = contenu.decode("utf-8-sig")
        except UnicodeDecodeError:
            texte = contenu.decode("cp1252")  # peut lever UnicodeDecodeError : fichier illisible
    else:
        texte = contenu
    return texte.removeprefix("﻿")


def _separateur(texte: str) -> str:
    premiere = next((l for l in texte.splitlines() if l.strip()), "")
    return ";" if premiere.count(";") > premiere.count(",") else ","


def lire_csv(contenu: str | bytes, onglet: str) -> TableCSV:
    try:
        texte = decoder(contenu)
    except UnicodeDecodeError as erreur:
        raise FichierIllisible(onglet, "encodage illisible (ni UTF-8 ni Windows-1252)") from erreur
    if not texte.strip():
        raise FichierIllisible(onglet, "fichier vide")
    lecteur = csv.reader(io.StringIO(texte, newline=""), delimiter=_separateur(texte))
    try:
        en_tetes = next(lecteur)
        while not any(c.strip() for c in en_tetes):
            en_tetes = next(lecteur)
    except StopIteration as erreur:
        raise FichierIllisible(onglet, "aucune ligne d'en-tête") from erreur
    except csv.Error as erreur:
        raise FichierIllisible(onglet, f"format CSV invalide ({erreur})") from erreur

    index_synonymes = _COLONNES[onglet]
    colonnes: dict[str, str] = {}
    positions: dict[int, str] = {}
    ignorees: list[str] = []
    for position, en_tete in enumerate(en_tetes):
        k = cle(en_tete)
        champ = index_synonymes.get(k) or index_synonymes.get(k.replace(" ", ""))
        if champ and champ not in colonnes:
            colonnes[champ] = en_tete.strip()
            positions[position] = champ
        elif en_tete.strip():
            ignorees.append(en_tete.strip())
    for groupe in _COLONNES_INDISPENSABLES[onglet]:
        if not any(champ in colonnes for champ in groupe):
            raise FichierIllisible(onglet, f"colonne indispensable absente ({' ou '.join(groupe)})")

    lignes = []
    try:
        for cellules in lecteur:
            if not any(c.strip() for c in cellules):
                continue
            valeurs = {champ: "" for champ in colonnes}
            for position, champ in positions.items():
                if position < len(cellules):
                    valeurs[champ] = cellules[position]
            lignes.append((lecteur.line_num, valeurs))
    except csv.Error as erreur:
        raise FichierIllisible(onglet, f"format CSV invalide ligne {lecteur.line_num}") from erreur
    return TableCSV(onglet, colonnes, ignorees, lignes)


# --- Conversions ------------------------------------------------------------------------


class _Ecartee(Exception):
    """La ligne en cours est écartée ; le message est le motif (sans valeur de cellule)."""


def _texte(valeur: str | None) -> str:
    return re.sub(r"\s+", " ", valeur or "").strip()


def _equivalences(choices, supplementaires: dict[str, str]) -> dict[str, str]:
    index = {}
    for valeur, libelle in choices:
        if valeur:
            index[cle(valeur)] = valeur
            index[cle(libelle)] = valeur
    index.update({cle(k): v for k, v in supplementaires.items()})
    return index


TYPES_LIEU = _equivalences(
    TypeLieu.choices,
    {
        # SSR : ancien nom des SMR (soins médicaux et de réadaptation) depuis 2023.
        "SSR": TypeLieu.SMR,
        "Hopital": TypeLieu.HOPITAL,
        "CH": TypeLieu.HOPITAL,
        "Centre hospitalier": TypeLieu.HOPITAL,
        "Maison": TypeLieu.DOMICILE,
        "Particulier": TypeLieu.DOMICILE,
    },
)

TYPES_CONTACT = _equivalences(
    TypeContact.choices,
    {
        "Docteur": TypeContact.MEDECIN,
        "Dr": TypeContact.MEDECIN,
        "Médecin traitant": TypeContact.MEDECIN,
        "Généraliste": TypeContact.MEDECIN,
        "Infirmière coordinatrice": TypeContact.IDEC,
        "Infirmier coordinateur": TypeContact.IDEC,
        "Infirmier": TypeContact.INFIRMIERE,
        "IDE": TypeContact.INFIRMIERE,
        "Famille": TypeContact.AIDANT,
        "Tuteur": TypeContact.TUTEUR_CURATEUR,
        "Curateur": TypeContact.TUTEUR_CURATEUR,
        "Tutrice": TypeContact.TUTEUR_CURATEUR,
        "Curatrice": TypeContact.TUTEUR_CURATEUR,
        "Mandataire judiciaire": TypeContact.TUTEUR_CURATEUR,
        "Secrétaire": TypeContact.SECRETARIAT,
        "Diététicien": TypeContact.DIETETICIENNE,
    },
)

MODES_FACTURATION = _equivalences(
    ModeFacturation.choices,
    {
        "AM": ModeFacturation.ASSURANCE_MALADIE,
        "CPAM": ModeFacturation.ASSURANCE_MALADIE,
        "Sécu": ModeFacturation.ASSURANCE_MALADIE,
        "Sécurité sociale": ModeFacturation.ASSURANCE_MALADIE,
        "Par patient": ModeFacturation.ETABLISSEMENT_PAR_PATIENT,
        "Facture par patient": ModeFacturation.ETABLISSEMENT_PAR_PATIENT,
        "Unitaire": ModeFacturation.ETABLISSEMENT_PAR_PATIENT,
        "Mensuel": ModeFacturation.ETABLISSEMENT_MENSUEL,
        "Mensuelle": ModeFacturation.ETABLISSEMENT_MENSUEL,
        "Facture mensuelle": ModeFacturation.ETABLISSEMENT_MENSUEL,
    },
)

CANAUX = _equivalences(
    Canal.choices,
    {
        "Mail": Canal.EMAIL,
        "Courriel": Canal.EMAIL,
        "Email": Canal.EMAIL,
        "MSS": Canal.MSSANTE,
        "Mailiz": Canal.MSSANTE,
        "Poste": Canal.COURRIER,
        "Postal": Canal.COURRIER,
        "Tel": Canal.TELEPHONE,
        "Tél": Canal.TELEPHONE,
        "Appel": Canal.TELEPHONE,
    },
)

_CIVILITES = {"dr", "docteur", "doc", "pr", "professeur", "m", "mr", "monsieur", "mme", "madame",
              "mlle", "mademoiselle"}


def lire_date(texte: str, aujourd_hui: date) -> date | None:
    """`jj/mm/aaaa`, `aaaa-mm-jj` ou `jj-mm-aa` ; vide -> None ; sinon ValueError.

    Une date n'est jamais devinée : tout autre format, une date impossible (31/02) ou
    une date postérieure au jour de l'import lève ValueError.
    """
    t = texte.strip()
    if not t:
        return None
    try:
        resultat = _construire_date(t, aujourd_hui)
    except ValueError as erreur:
        if str(erreur) == "format de date non reconnu":
            raise
        raise ValueError("date impossible") from erreur
    if resultat > aujourd_hui:
        raise ValueError("date dans le futur")
    return resultat


def _construire_date(t: str, aujourd_hui: date) -> date:
    if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", t):
        j, mo, a = map(int, m.groups())
        resultat = date(a, mo, j)
    elif m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        a, mo, j = map(int, m.groups())
        resultat = date(a, mo, j)
    elif m := re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{2})", t):
        j, mo, aa = map(int, m.groups())
        # DÉCISION PROVISOIRE : année sur deux chiffres -> le siècle qui ne place pas la
        # date dans le futur (naissance, ALD et décès sont toujours passés).
        resultat = date(2000 + aa, mo, j)
        if resultat > aujourd_hui:
            resultat = date(1900 + aa, mo, j)
    else:
        raise ValueError("format de date non reconnu")
    return resultat


def _separer_adresse(adresse: str) -> tuple[str, str, str]:
    """« 12 rue X, 99001 Ville » -> (« 12 rue X », « 99001 », « Ville »)."""
    if m := re.fullmatch(r"(.*?)[\s,]*\b(\d{5})\s+(.+)", adresse):
        return m.group(1).strip(" ,"), m.group(2), m.group(3).strip()
    return adresse, "", ""


# --- Importateur -------------------------------------------------------------------------


class _Annulation(Exception):
    """Annule la transaction d'une simulation."""


@dataclass
class _Ligne:
    rapport: RapportImport
    onglet: str
    numero: int

    def avertir(self, motif: str):
        self.rapport.ajouter(self.onglet, self.numero, AVERTISSEMENT, motif)

    def informer(self, motif: str):
        self.rapport.ajouter(self.onglet, self.numero, INFO, motif)


def _libelle(modele, champ: str) -> str:
    return str(modele._meta.get_field(champ).verbose_name)


def _equivalent(actuel, nouveau) -> bool:
    if isinstance(actuel, str) and isinstance(nouveau, str):
        if "@" in actuel or "@" in nouveau:
            return actuel.strip().casefold() == nouveau.strip().casefold()
        return cle(actuel) == cle(nouveau)
    return actuel == nouveau


def _champs_en_erreur(erreur: ValidationError, modele) -> str:
    champs = getattr(erreur, "message_dict", {}) or {}
    noms = [_libelle(modele, c) if c != "__all__" else "ensemble" for c in champs]
    return ", ".join(noms) or "fiche"


class _Importateur:
    def __init__(self, rapport: RapportImport, aujourd_hui: date):
        self.rapport = rapport
        self.aujourd_hui = aujourd_hui
        self.lieux_par_id: dict[str, Lieu] = {}
        self.contacts_par_id: dict[str, Contact] = {}
        self.vus: dict[tuple[str, str], int] = {}  # (onglet, clé) -> 1re ligne du fichier
        self.crees: set[tuple[str, int]] = set()  # (modèle, pk) créés par cet import
        self._index_lieux: dict[str, set[int]] | None = None
        self._index_contacts: tuple[dict, dict] | None = None
        self._colonnes_patients: dict[str, str] = {}

    # -- Mécanique commune -------------------------------------------------------------

    def _onglet(self, table: TableCSV, traiter_ligne):
        compteur = self.rapport.compteur(table.onglet)
        if table.ignorees:
            self.rapport.colonnes_ignorees[table.onglet] = list(table.ignorees)
            self.rapport.ajouter(
                table.onglet, None, AVERTISSEMENT,
                f"colonne(s) inconnue(s) ignorée(s) : {', '.join(table.ignorees)}",
            )
        ids_vus: dict[str, int] = {}
        for numero, cellules in table.lignes:
            compteur.lues += 1
            ligne = _Ligne(self.rapport, table.onglet, numero)
            ident = cellules.get("id", "").strip()
            if ident and ident in ids_vus:
                ligne.avertir(f"identifiant déjà utilisé ligne {ids_vus[ident]}")
            elif ident:
                ids_vus[ident] = numero
            try:
                resultat = traiter_ligne(ligne, cellules)
            except _Ecartee as motif:
                compteur.ecartes += 1
                self.rapport.ajouter(table.onglet, numero, ECARTE, str(motif))
                continue
            if resultat == "cree":
                compteur.crees += 1
            else:
                compteur.doublons += 1
                if resultat == "complete":
                    compteur.completes += 1

    def _rapprocher(self, ligne: _Ligne, modele, valeurs: dict, defauts: dict):
        """Crée la fiche, ou complète le doublon existant. Rend (objet, existant?)."""
        candidat = modele(**{**defauts, **valeurs})
        try:
            candidat.full_clean(exclude=["cle_rapprochement"], validate_unique=False,
                                validate_constraints=False)
        except ValidationError as erreur:
            raise _Ecartee(f"valeur refusée ({_champs_en_erreur(erreur, modele)})") from erreur
        k = candidat.calculer_cle()
        existant = modele.objects.filter(cle_rapprochement=k).order_by("pk").first()
        cle_fichier = (ligne.onglet, k)
        if existant is None:
            candidat.save()
            self.crees.add((modele.__name__, candidat.pk))
            self.vus[cle_fichier] = ligne.numero
            return candidat, False
        if cle_fichier in self.vus:
            origine = f"doublon de la ligne {self.vus[cle_fichier]}"
        else:
            self.vus[cle_fichier] = ligne.numero
            origine = (
                "doublon d'une fiche créée par cet import"
                if (modele.__name__, existant.pk) in self.crees
                else f"doublon de la fiche existante n° {existant.pk}"
            )
        if existant.est_archive:
            origine += " (fiche archivée)"
        completes = self._completer(ligne, existant, valeurs)
        existant._origine_doublon = origine
        existant._champs_completes = completes
        return existant, True

    def _completer(self, ligne: _Ligne, existant, valeurs: dict) -> list[str]:
        modele = type(existant)
        modifies = []
        conflit_ald = False
        for champ, nouveau in valeurs.items():
            fk = modele._meta.get_field(champ)
            if fk.is_relation:
                actuel = getattr(existant, f"{champ}_id")
                nouveau_cmp = nouveau.pk if nouveau is not None else None
            else:
                actuel, nouveau_cmp = getattr(existant, champ), nouveau
            if nouveau_cmp in ("", None):
                continue
            if champ == "ald_date" and conflit_ald:
                continue
            vide = actuel in ("", None) or (champ == "ald" and actuel == ALD.INCONNUE)
            if vide:
                setattr(existant, champ, nouveau)
                modifies.append(champ)
            elif not _equivalent(actuel, nouveau_cmp):
                if champ == "ald":
                    conflit_ald = True
                ligne.avertir(f"conflit sur « {_libelle(modele, champ)} » : valeur existante conservée")
        if modifies:
            existant.save(update_fields=modifies)
        return [_libelle(modele, c) for c in modifies]

    def _conclure(self, ligne: _Ligne, objet, existant: bool, liens_ajoutes: list[str]) -> str:
        if not existant:
            return "cree"
        ajouts = objet._champs_completes + liens_ajoutes
        if ajouts:
            ligne.informer(f"{objet._origine_doublon} : fiche complétée ({', '.join(ajouts)})")
            return "complete"
        ligne.informer(f"{objet._origine_doublon} : rien à compléter")
        return "doublon"

    def _email(self, ligne: _Ligne, valeur: str, libelle: str) -> str:
        valeur = valeur.strip()
        if not valeur:
            return ""
        try:
            validate_email(valeur)
        except ValidationError:
            ligne.avertir(f"{libelle} mal formé : champ laissé vide")
            return ""
        return valeur

    def _choix(self, ligne, valeur, index, libelle, repli):
        """Rend (valeur, fiable) ; une valeur inconnue rend le repli, signalé."""
        if not valeur.strip():
            return repli, False
        trouve = index.get(cle(valeur))
        if trouve:
            return trouve, True
        ligne.avertir(f"{libelle} non reconnu : « {repli or 'non précisé'} » retenu")
        return repli, False

    # -- Établissements ----------------------------------------------------------------

    def importer_lieux(self, table: TableCSV):
        self._onglet(table, self._lieu)
        self._index_lieux = None

    def _lieu(self, ligne: _Ligne, c: dict) -> str:
        nom_affichage, nom_simple = _texte(c.get("nom_affichage")), _texte(c.get("nom_simple"))
        if not (nom_affichage or nom_simple):
            raise _Ecartee("nom de l'établissement manquant")
        valeurs: dict = {"nom_affichage": nom_affichage or nom_simple}
        defauts: dict = {}
        if nom_simple:
            valeurs["nom_simple"] = nom_simple
        type_lieu, fiable = self._choix(ligne, c.get("type", ""), TYPES_LIEU, "type d'établissement",
                                        TypeLieu.AUTRE)
        if not c.get("type", "").strip():
            ligne.avertir("type d'établissement vide : « autre » retenu")
        (valeurs if fiable else defauts)["type"] = type_lieu
        mode, fiable = self._choix(ligne, c.get("mode_facturation", ""), MODES_FACTURATION,
                                   "type de facturation", ModeFacturation.ASSURANCE_MALADIE)
        (valeurs if fiable else defauts)["mode_facturation"] = mode

        adresse, cp, ville = _separer_adresse(_texte(c.get("adresse")))
        cp = _texte(c.get("code_postal")) or cp
        ville = _texte(c.get("ville")) or ville
        valeurs.update(adresse_ligne1=adresse, code_postal=cp, ville=ville)
        if not cp:
            ligne.avertir("code postal introuvable : le dédoublonnage se fait sur le seul nom")
        valeurs["telephone"] = _texte(c.get("telephone"))
        valeurs["email"] = self._email(ligne, c.get("email", ""), "e-mail")
        valeurs["email_facturation"] = self._email(
            ligne, c.get("email_facturation", ""), "e-mail de facturation"
        )
        km = _texte(c.get("km_aller_retour")).replace(",", ".").removesuffix("km").strip()
        if km:
            try:
                valeurs["km_aller_retour"] = Decimal(km).quantize(Decimal("0.1"))
                if valeurs["km_aller_retour"] < 0:
                    raise InvalidOperation
            except InvalidOperation:
                valeurs.pop("km_aller_retour", None)
                ligne.avertir("distance aller-retour illisible : champ laissé vide")

        lieu, existant = self._rapprocher(ligne, Lieu, valeurs, defauts)
        ident = c.get("id", "").strip()
        if ident:
            self.lieux_par_id[ident] = lieu
        return self._conclure(ligne, lieu, existant, [])

    def _trouver_lieu(self, reference: str) -> tuple[Lieu | None, str]:
        """Par ID de l'onglet Etablissements, sinon par nom. Rend (lieu, motif d'échec)."""
        reference = reference.strip()
        if not reference:
            return None, "non renseigné"
        if reference in self.lieux_par_id:
            return self.lieux_par_id[reference], ""
        if self._index_lieux is None:
            self._index_lieux = {}
            for pk, nom_affichage, nom_simple in Lieu.objects.values_list(
                "pk", "nom_affichage", "nom_simple"
            ):
                for nom in {cle(nom_affichage), cle(nom_simple)} - {""}:
                    self._index_lieux.setdefault(nom, set()).add(pk)
        trouves = self._index_lieux.get(cle(reference), set())
        if len(trouves) == 1:
            return Lieu.objects.get(pk=next(iter(trouves))), ""
        return None, "ambigu (plusieurs établissements de ce nom)" if trouves else "introuvable"

    # -- Contacts ----------------------------------------------------------------------

    def importer_contacts(self, table: TableCSV):
        self._onglet(table, self._contact)
        self._index_contacts = None

    def _contact(self, ligne: _Ligne, c: dict) -> str:
        nom = _texte(c.get("nom"))
        if not nom:
            raise _Ecartee("nom du contact manquant")
        type_contact, _ = self._choix(ligne, c.get("type", ""), TYPES_CONTACT, "type de contact",
                                      TypeContact.AUTRE)
        if not c.get("type", "").strip():
            ligne.avertir("type de contact vide : « autre » retenu")
        valeurs: dict = {
            "nom": nom,
            "prenom": _texte(c.get("prenom")),
            "type": type_contact,  # fait partie de la clé de rapprochement
            "civilite": _texte(c.get("civilite")),
            "adresse_numero": _texte(c.get("adresse_numero")),
            "adresse_rue": _texte(c.get("adresse_rue")),
            "code_postal": _texte(c.get("code_postal")),
            "ville": _texte(c.get("ville")),
            "email": self._email(ligne, c.get("email", ""), "e-mail"),
            "adresse_apicrypt": self._email(ligne, c.get("adresse_apicrypt", ""), "adresse Apicrypt"),
            "adresse_mssante": self._email(ligne, c.get("adresse_mssante", ""), "adresse MSSanté"),
            "telephone_portable": _texte(c.get("telephone_portable")),
            "telephone_fixe": _texte(c.get("telephone_fixe")),
            "telephone_secretariat": _texte(c.get("telephone_secretariat")),
        }
        telephone = _texte(c.get("telephone"))
        if telephone:
            # Un numéro en 06/07 (ou +33 6/7) est un portable, tout autre un fixe.
            portable = re.match(r"^(?:0|33|0033)[67]", chiffres(telephone))
            champ = "telephone_portable" if portable else "telephone_fixe"
            valeurs[champ] = valeurs[champ] or telephone
        canal, fiable = self._choix(ligne, c.get("canal_prefere", ""), CANAUX,
                                    "préférence de contact", Canal.NON_PRECISE)
        if fiable:
            valeurs["canal_prefere"] = canal
        for champ, longueur, libelle in (("rpps", 11, "RPPS"), ("adeli", 9, "ADELI")):
            brut = re.sub(r"\s+", "", c.get(champ, ""))
            if brut and not re.fullmatch(rf"\d{{{longueur}}}", brut):
                ligne.avertir(f"{libelle} mal formé ({longueur} chiffres attendus) : champ laissé vide")
                brut = ""
            valeurs[champ] = brut

        lieux = []
        for reference in re.split(r"[;|\n]", c.get("etablissement", "")):
            if not reference.strip():
                continue
            lieu, echec = self._trouver_lieu(reference)
            if lieu is None:
                ligne.avertir(f"établissement du contact {echec} : rattachement ignoré")
            elif lieu not in lieux:
                lieux.append(lieu)

        contact, existant = self._rapprocher(ligne, Contact, valeurs, {})
        liens_ajoutes = []
        for lieu in lieux:
            _, cree = ContactLieu.objects.get_or_create(contact=contact, lieu=lieu)
            if cree and existant:
                liens_ajoutes.append("rattachement à un établissement")
        ident = c.get("id", "").strip()
        if ident:
            self.contacts_par_id[ident] = contact
        return self._conclure(ligne, contact, existant, liens_ajoutes)

    def _index(self):
        if self._index_contacts is None:
            complets: dict[str, set[int]] = {}
            noms: dict[str, set[int]] = {}
            for pk, nom, prenom in Contact.objects.values_list("pk", "nom", "prenom"):
                self._indexer(complets, noms, pk, nom, prenom)
            self._index_contacts = (complets, noms)
        return self._index_contacts

    @staticmethod
    def _indexer(complets, noms, pk, nom, prenom):
        for variante in {cle(f"{nom} {prenom}"), cle(f"{prenom} {nom}")} - {""}:
            complets.setdefault(variante, set()).add(pk)
        noms.setdefault(cle(nom), set()).add(pk)

    @staticmethod
    def _sans_civilite(reference: str) -> str:
        mots = cle(reference).split()
        while mots and mots[0] in _CIVILITES:
            mots.pop(0)
        return " ".join(mots)

    def _trouver_contact(self, reference: str, *, medecin: bool) -> tuple[Contact | None, str]:
        reference = reference.strip()
        if not reference:
            return None, "non renseigné"
        if reference in self.contacts_par_id:
            contact = self.contacts_par_id[reference]
            if medecin and contact.type != TypeContact.MEDECIN:
                return None, "référence un contact qui n'est pas un médecin"
            return contact, ""
        complets, noms = self._index()
        recherche = self._sans_civilite(reference)
        candidats = Contact.objects.filter(pk__in=complets.get(recherche, set()))
        if not candidats.exists():
            candidats = Contact.objects.filter(pk__in=noms.get(recherche, set()))
        if medecin:
            candidats = candidats.filter(type=TypeContact.MEDECIN)
        else:
            candidats = candidats.exclude(type=TypeContact.MEDECIN)
        candidats = list(candidats[:2])
        if len(candidats) == 1:
            return candidats[0], ""
        return None, "ambigu (plusieurs contacts de ce nom)" if candidats else "introuvable"

    # -- Patients ----------------------------------------------------------------------

    def importer_patients(self, table: TableCSV):
        self._onglet(table, self._patient)

    def _date(self, c: dict, champ: str, table_colonnes: dict) -> date | None:
        try:
            return lire_date(c.get(champ, ""), self.aujourd_hui)
        except ValueError as erreur:
            colonne = table_colonnes.get(champ, champ)
            raise _Ecartee(f"{colonne} illisible ({erreur}) : date non devinée") from erreur

    def _patient(self, ligne: _Ligne, c: dict) -> str:
        nom, prenom = _texte(c.get("nom")), _texte(c.get("prenom"))
        if not nom or not prenom:
            raise _Ecartee("nom ou prénom du patient manquant")
        colonnes = self._colonnes_patients
        naissance = self._date(c, "date_naissance", colonnes)
        date_ald = self._date(c, "date_ald", colonnes)
        date_deces = self._date(c, "date_deces", colonnes)
        lieu, echec = self._trouver_lieu(c.get("etablissement", ""))
        if lieu is None:
            raise _Ecartee(f"établissement du patient {echec} : lieu de vie obligatoire")

        valeurs: dict = {"nom": nom, "prenom": prenom, "date_naissance": naissance,
                         "lieu_de_vie": lieu, "date_deces": date_deces,
                         "mutuelle": _texte(c.get("mutuelle"))}
        defauts: dict = {}
        if date_ald:
            valeurs.update(ald=ALD.OUI, ald_date=date_ald)
        else:
            defauts["ald"] = ALD.INCONNUE
        nir = re.sub(r"\s+", "", c.get("numero_securite_sociale", ""))
        if nir and not re.fullmatch(r"\d{15}", nir):
            ligne.avertir("numéro de sécurité sociale mal formé (15 chiffres) : champ laissé vide")
            nir = ""
        valeurs["numero_securite_sociale"] = nir
        for champ, libelle in (("medecin_traitant", "médecin traitant"),
                               ("prescripteur_habituel", "médecin prescripteur")):
            if not c.get(champ, "").strip():
                continue
            medecin, echec = self._trouver_contact(c[champ], medecin=True)
            if medecin is None:
                ligne.avertir(f"{libelle} {echec} : champ laissé vide")
            else:
                valeurs[champ] = medecin

        prefixe = f"{cle(nom)}|{cle(prenom)}|"
        homonymes = Patient.objects.filter(cle_rapprochement__startswith=prefixe)
        if naissance is None and homonymes.filter(date_naissance__isnull=True).exists():
            ligne.avertir("doublon probable : homonyme sans date de naissance, à vérifier")
        elif homonymes.exclude(date_naissance=naissance).exists() and not homonymes.filter(
            date_naissance=naissance
        ).exists():
            ligne.avertir("homonyme avec une autre date de naissance (ou sans) : à vérifier")

        patient, existant = self._rapprocher(ligne, Patient, valeurs, defauts)

        liens_ajoutes = []
        reference = c.get("referent_familial", "").strip()
        if reference:
            referent, echec = self._trouver_contact(reference, medecin=False)
            if referent is None and re.fullmatch(r"[\w-]*\d[\w-]*", reference):
                # Une référence qui ressemble à un ID n'est pas un nom : rien n'est créé.
                ligne.avertir("référent familial introuvable (identifiant inconnu) : lien non créé")
            elif referent is None and echec.startswith("ambigu"):
                ligne.avertir(f"référent familial {echec} : lien non créé")
            else:
                if referent is None:
                    referent = self._creer_referent(ligne, reference)
                _, cree = ContactPatient.objects.get_or_create(
                    patient=patient, contact=referent, role=RoleContact.REFERENT_FAMILIAL
                )
                if cree and existant:
                    liens_ajoutes.append("référent familial")
        return self._conclure(ligne, patient, existant, liens_ajoutes)

    def _creer_referent(self, ligne: _Ligne, reference: str) -> Contact:
        # DÉCISION PROVISOIRE : un référent écrit en clair suit la forme « NOM Prénom » :
        # les mots en capitales du début forment le nom ; à défaut, le premier mot.
        mots = _texte(reference).split()
        while mots and cle(mots[0]) in _CIVILITES:
            mots.pop(0)
        if not mots:
            mots = [_texte(reference)]
        en_capitales = []
        for mot in mots:
            if mot.isupper() and any(ch.isalpha() for ch in mot):
                en_capitales.append(mot)
            else:
                break
        if not en_capitales or len(en_capitales) == len(mots) and len(mots) > 1:
            en_capitales = mots[:1]
        nom, prenom = " ".join(en_capitales), " ".join(mots[len(en_capitales):])
        contact = Contact(nom=nom, prenom=prenom, type=TypeContact.AIDANT)
        existant = Contact.objects.filter(cle_rapprochement=contact.calculer_cle()).first()
        if existant:
            return existant
        contact.save()
        complets, noms = self._index()
        self._indexer(complets, noms, contact.pk, nom, prenom)
        ligne.informer("référent familial absent des contacts : contact « aidant » créé")
        return contact


# --- API publique --------------------------------------------------------------------------


def importer(
    *,
    etablissements: str | bytes | None = None,
    contacts: str | bytes | None = None,
    patients: str | bytes | None = None,
    simulation: bool = False,
    aujourd_hui: date | None = None,
) -> RapportImport:
    """Importe les onglets fournis (contenus CSV) dans une seule transaction.

    `simulation=True` déroule tout l'import puis annule la transaction : le rapport
    décrit ce qui serait fait, rien n'est écrit. Lève `FichierIllisible` avant toute
    écriture si un fichier ne peut pas être lu.
    """
    contenus = {ETABLISSEMENTS: etablissements, CONTACTS: contacts, PATIENTS: patients}
    if all(v is None for v in contenus.values()):
        raise ValueError("Au moins un fichier à importer est nécessaire.")
    tables = {onglet: lire_csv(contenu, onglet) for onglet, contenu in contenus.items()
              if contenu is not None}
    if aujourd_hui is None:
        from apps.socle.horloge import aujourdhui

        aujourd_hui = aujourdhui()

    rapport = RapportImport(simulation=simulation)
    try:
        with transaction.atomic():
            importateur = _Importateur(rapport, aujourd_hui)
            if ETABLISSEMENTS in tables:
                importateur.importer_lieux(tables[ETABLISSEMENTS])
            if CONTACTS in tables:
                importateur.importer_contacts(tables[CONTACTS])
            if PATIENTS in tables:
                importateur._colonnes_patients = tables[PATIENTS].colonnes
                importateur.importer_patients(tables[PATIENTS])
            if simulation:
                raise _Annulation
    except _Annulation:
        pass
    # Journal technique : compteurs seulement, jamais de nom ni de valeur (brief §10).
    for onglet, c in rapport.onglets.items():
        logger.info(
            "import onglet=%s simulation=%s lues=%d crees=%d doublons=%d completes=%d ecartes=%d",
            onglet, simulation, c.lues, c.crees, c.doublons, c.completes, c.ecartes,
        )
    return rapport


def ecrire_texte_atomiquement(chemin: str | Path, texte: str, *, encodage: str = "utf-8") -> None:
    """Écrit via un fichier temporaire du même dossier, puis `os.replace`."""
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=chemin.parent, prefix=f".{chemin.name}.", suffix=".partiel")
    try:
        with os.fdopen(fd, "w", encoding=encodage, newline="") as sortie:
            sortie.write(texte)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, chemin)
    except BaseException:
        try:
            os.unlink(temporaire)
        except FileNotFoundError:
            pass
        raise
