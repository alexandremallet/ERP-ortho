"""Jeu de données fictives des référentiels (brief §10 « Développement »).

Tout est inventé : noms composés de syllabes sans rapport avec des personnes réelles,
établissements « fictifs », villes imaginaires, codes postaux en 99xxx (aucun
département 99 en France métropolitaine), e-mails en `@exemple.invalid` (domaine
réservé, RFC 2606), téléphones en `01 99 00 xx xx`, RPPS et ADELI préfixés par 99.

`generer(graine)` est déterministe ; `enregistrer(jeu)` est idempotent ;
`exporter_csv(jeu, dossier)` écrit trois CSV de même forme que le Google Sheet,
avec des doublons réalistes pour éprouver l'import.

# DÉCISION PROVISOIRE : un lieu fictif se reconnaît à `MARQUEUR_FICTIF` dans ses
# `notes`, et un patient fictif à son lieu de vie fictif. Aucun champ nouveau n'est
# nécessaire ; un lieu réel ne porte jamais cette mention.
"""
from __future__ import annotations

import csv
import io
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.db import transaction

from .importation import ecrire_texte_atomiquement
from .models import (
    ALD,
    Canal,
    Contact,
    ContactLieu,
    ContactPatient,
    EntiteFacturation,
    Lieu,
    MesureProtection,
    ModeFacturation,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)

MARQUEUR_FICTIF = "[jeu de données fictives]"
DOMAINE = "exemple.invalid"

# Syllabes choisies pour ne former que des noms visiblement inventés.
_DEBUTS = ["Fict", "Bidul", "Exempl", "Imagin", "Invent", "Simul", "Factic", "Postich",
           "Chimér", "Fantais", "Illus", "Pseud"]
_FINS = ["ard", "elin", "ier", "onnet", "eau", "ot", "inette", "audin", "ois", "ebert"]
_PRENOMS_F = ["Odette", "Éliane", "Hélène", "Germaine", "Simone", "Andrée", "Lucienne",
              "Mireille", "Josette", "Renée", "Thérèse", "Paulette"]
_PRENOMS_H = ["Marcel", "René", "Gérard", "Lucien", "André", "Raymond", "Émile", "Roger",
              "Fernand", "Gaston"]
_VILLES = ["Villefictive", "Bourg-l'Exemple", "Saint-Imaginaire", "Testeville", "Fauxmont"]
_RUES = ["rue des Essais", "avenue de l'Exemple", "chemin du Brouillon", "place du Prototype",
         "allée des Maquettes", "impasse du Gabarit"]
_MUTUELLES = ["Mutuelle Fictive Alpha", "Complémentaire Imaginaire", ""]

ETABLISSEMENTS_CSV = "etablissements.csv"
CONTACTS_CSV = "contacts.csv"
PATIENTS_CSV = "patients.csv"

# Forme du Google Sheet (schéma draw.io du prototype).
# DÉCISION PROVISOIRE : en-têtes à confirmer sur les vrais exports.
COLONNES_ETABLISSEMENTS = ["ID", "Nom_Affichage", "Type", "Nom_Simple", "Telephone", "Adresse",
                           "Email", "Type facturation"]
COLONNES_CONTACTS = ["ID", "Nom", "Prenom", "Type", "Etablissement", "Adresse_N°", "Adresse_Rue",
                     "Adresse_CP", "Adresse_Ville", "Email", "Preference_contact", "RPPS", "ADELI"]
COLONNES_PATIENTS = ["ID", "Nom", "Prenom", "Date_Naissance", "Medecin_Traitant",
                     "Medecin_Prescripteur", "Réferent_Familial", "Date_ALD", "Etablissement",
                     "Date_Deces"]


class BaseNonFictive(Exception):
    """La base contient des patients qui ne viennent pas du jeu fictif."""


@dataclass
class LieuFictif:
    ref: str
    champs: dict
    entites: list[str] = field(default_factory=list)


@dataclass
class ContactFictif:
    ref: str
    champs: dict
    lieux: list[str] = field(default_factory=list)


@dataclass
class LienFictif:
    contact: str
    role: str
    payeur_par_defaut: bool = False


@dataclass
class PatientFictif:
    ref: str
    champs: dict
    lieu: str
    entite: str | None = None
    medecin_traitant: str | None = None
    prescripteur: str | None = None
    liens: list[LienFictif] = field(default_factory=list)


@dataclass
class JeuFictif:
    graine: int
    lieux: list[LieuFictif]
    contacts: list[ContactFictif]
    patients: list[PatientFictif]

    def lieu(self, ref: str) -> LieuFictif:
        return next(l for l in self.lieux if l.ref == ref)

    def contact(self, ref: str) -> ContactFictif:
        return next(c for c in self.contacts if c.ref == ref)


# --- Génération ----------------------------------------------------------------------


class _Generateur:
    def __init__(self, graine: int):
        self.r = random.Random(graine)
        self.noms_pris: set[str] = set()
        self.compteur_tel = 0

    def nom(self) -> str:
        while True:
            nom = self.r.choice(_DEBUTS) + self.r.choice(_FINS)
            if nom not in self.noms_pris:
                self.noms_pris.add(nom)
                return nom

    def telephone(self) -> str:
        self.compteur_tel += 1
        n = self.compteur_tel
        return f"01 99 00 {n // 100:02d} {n % 100:02d}"

    def code_postal(self) -> str:
        return f"99{self.r.randint(100, 989):03d}"

    def email(self, *parties: str) -> str:
        from .normalisation import cle

        local = ".".join(cle(p).replace(" ", "-") for p in parties if p)
        return f"{local}@{DOMAINE}"

    def chiffres(self, n: int) -> str:
        return "".join(str(self.r.randint(0, 9)) for _ in range(n))

    def naissance(self) -> date:
        return date(1925, 1, 1) + timedelta(days=self.r.randint(0, 25 * 365))


def generer(graine: int = 1) -> JeuFictif:
    g = _Generateur(graine)
    r = g.r

    # Lieux : ~8, modes de facturation variés, un site EHPAD + SMR à deux entités.
    modeles_lieux = [
        ("L1", "Résidence fictive Les Quatre Vents", "Quatre Vents", TypeLieu.EHPAD,
         ModeFacturation.ASSURANCE_MALADIE, []),
        ("L2", "Résidence fictive Le Clos Imaginaire", "Clos Imaginaire", TypeLieu.EHPAD,
         ModeFacturation.ETABLISSEMENT_PAR_PATIENT, []),
        ("L3", "Pôle fictif des Sources", "Sources", TypeLieu.SMR,
         ModeFacturation.ETABLISSEMENT_MENSUEL, ["EHPAD des Sources (fictif)", "SMR des Sources (fictif)"]),
        ("L4", "Résidence fictive Les Tilleuls Bleus", "Tilleuls Bleus", TypeLieu.EHPAD,
         ModeFacturation.ASSURANCE_MALADIE, []),
        ("L5", "ESAD fictif du Val Inventé", "Val Inventé", TypeLieu.ESAD,
         ModeFacturation.ASSURANCE_MALADIE, []),
        ("L6", "SSIAD fictif de Testeville", "SSIAD Testeville", TypeLieu.SSIAD,
         ModeFacturation.ASSURANCE_MALADIE, []),
        ("L7", "Domicile fictif n° 1", "Domicile 1", TypeLieu.DOMICILE,
         ModeFacturation.ASSURANCE_MALADIE, []),
        ("L8", "Domicile fictif n° 2", "Domicile 2", TypeLieu.DOMICILE,
         ModeFacturation.ASSURANCE_MALADIE, []),
    ]
    lieux = []
    for ref, nom_affichage, nom_simple, type_lieu, mode, entites in modeles_lieux:
        domicile = type_lieu == TypeLieu.DOMICILE
        champs = {
            "nom_affichage": nom_affichage,
            "nom_simple": nom_simple,
            "type": type_lieu,
            "telephone": "" if domicile else g.telephone(),
            "adresse_ligne1": f"{r.randint(1, 99)} {r.choice(_RUES)}",
            "code_postal": g.code_postal(),
            "ville": r.choice(_VILLES),
            "email": "" if domicile else g.email("accueil", nom_simple),
            "email_facturation": g.email("facturation", nom_simple)
            if mode != ModeFacturation.ASSURANCE_MALADIE else "",
            "mode_facturation": mode,
            "km_aller_retour": Decimal(r.choice([8, 12, 18, 24, 30, 36, 42])),
            "notes": MARQUEUR_FICTIF,
        }
        lieux.append(LieuFictif(ref, champs, list(entites)))

    # Contacts : ~16.
    contacts: list[ContactFictif] = []

    def ajouter_contact(ref, type_contact, *, lieux_ref=(), nom=None, **champs):
        prenom = champs.pop("prenom", None) or r.choice(_PRENOMS_F + _PRENOMS_H)
        nom = nom or g.nom()
        base = {
            "type": type_contact, "nom": nom, "prenom": prenom, "notes": MARQUEUR_FICTIF,
            "email": "", "adresse_apicrypt": "", "telephone_portable": "", "telephone_fixe": "",
            "telephone_secretariat": "", "adresse_numero": "", "adresse_rue": "",
            "code_postal": "", "ville": "", "rpps": "", "adeli": "",
            "canal_prefere": Canal.NON_PRECISE,
        }
        base.update(champs)
        contacts.append(ContactFictif(ref, base, list(lieux_ref)))
        return ref

    def adresse():
        return {"adresse_numero": str(r.randint(1, 60)), "adresse_rue": r.choice(_RUES),
                "code_postal": g.code_postal(), "ville": r.choice(_VILLES)}

    # Médecins : avec et sans e-mail, Apicrypt, ADELI.
    m1 = ajouter_contact("M1", TypeContact.MEDECIN, civilite="Dr", rpps="99" + g.chiffres(9),
                         adeli="990" + g.chiffres(6), canal_prefere=Canal.APICRYPT,
                         telephone_secretariat=g.telephone(), **adresse())
    contacts[-1].champs["email"] = g.email("dr", contacts[-1].champs["nom"])
    contacts[-1].champs["adresse_apicrypt"] = g.email("apicrypt", contacts[-1].champs["nom"])
    m2 = ajouter_contact("M2", TypeContact.MEDECIN, civilite="Dr", rpps="99" + g.chiffres(9),
                         canal_prefere=Canal.EMAIL, **adresse())
    contacts[-1].champs["email"] = g.email("cabinet", contacts[-1].champs["nom"])
    m3 = ajouter_contact("M3", TypeContact.MEDECIN, civilite="Dr", adeli="990" + g.chiffres(6),
                         canal_prefere=Canal.APICRYPT, **adresse())
    contacts[-1].champs["adresse_apicrypt"] = g.email("apicrypt", contacts[-1].champs["nom"])
    # M4 : injoignable par écrit — ni e-mail, ni Apicrypt, ni MSSanté, ni adresse postale
    # (décision D22 : le courrier est aussi un moyen de contact). Il ne reste que l'appel.
    telephone_m4 = g.telephone()
    adresse()  # tirage conservé : la suite du jeu fictif reste la même
    m4 = ajouter_contact("M4", TypeContact.MEDECIN, civilite="Dr",
                         telephone_secretariat=telephone_m4)
    m5 = ajouter_contact("M5", TypeContact.MEDECIN, civilite="Dr", rpps="99" + g.chiffres(9),
                         adeli="990" + g.chiffres(6), canal_prefere=Canal.EMAIL, **adresse())
    contacts[-1].champs["email"] = g.email("dr", contacts[-1].champs["nom"])
    medecins = [m1, m2, m3, m4, m5]

    # IDEC, secrétariat, tuteur.
    for ref, lieu_ref in (("I1", "L1"), ("I2", "L2"), ("I3", "L3")):
        ajouter_contact(ref, TypeContact.IDEC, lieux_ref=[lieu_ref], prenom=r.choice(_PRENOMS_F),
                        telephone_fixe=g.telephone(), canal_prefere=Canal.EMAIL)
        contacts[-1].champs["email"] = g.email("idec", contacts[-1].champs["nom"])
    ajouter_contact("S1", TypeContact.SECRETARIAT, lieux_ref=["L3"], nom="Secrétariat fictif",
                    prenom="", telephone_fixe=g.telephone(), canal_prefere=Canal.EMAIL)
    contacts[-1].champs["prenom"] = ""
    contacts[-1].champs["email"] = g.email("secretariat", "sources")
    ajouter_contact("T1", TypeContact.TUTEUR_CURATEUR, canal_prefere=Canal.COURRIER,
                    telephone_fixe=g.telephone(), **adresse())
    contacts[-1].champs["email"] = g.email("mandataire", contacts[-1].champs["nom"])

    # Patients : ~25 répartis sur les lieux.
    repartition = (["L1"] * 6 + ["L2"] * 5 + ["L3"] * 6 + ["L4"] * 3 + ["L5"] * 2
                   + ["L6"] + ["L7"] + ["L8"])
    patients: list[PatientFictif] = []
    cycle_ald = [ALD.OUI, ALD.NON, ALD.INCONNUE]
    for rang, lieu_ref in enumerate(repartition, start=1):
        femme = r.random() < 0.65
        naissance = g.naissance()
        ald = cycle_ald[rang % 3]
        champs = {
            "nom": g.nom(),
            "prenom": r.choice(_PRENOMS_F if femme else _PRENOMS_H),
            "date_naissance": naissance,
            "ald": ald,
            "ald_date": date(r.randint(2010, 2025), r.randint(1, 12), r.randint(1, 28))
            if ald == ALD.OUI else None,
            "mutuelle": r.choice(_MUTUELLES),
            "mesure_protection": MesureProtection.AUCUNE,
            "date_deces": None,
        }
        traitant = r.choice(medecins)
        prescripteur = traitant if r.random() < 0.6 else r.choice(medecins)
        entite = None
        if lieu_ref == "L3":
            entite = lieux[2].entites[rang % 2]
        patients.append(PatientFictif(f"P{rang}", champs, lieu_ref, entite, traitant, prescripteur))

    # Cas particuliers.
    sans_naissance = patients[4]  # homonymie possible : aucune date de naissance connue
    sans_naissance.champs["date_naissance"] = None
    protege = patients[7]  # tutelle : facture au représentant légal
    protege.champs["mesure_protection"] = MesureProtection.TUTELLE
    protege.liens.append(LienFictif("T1", RoleContact.REPRESENTANT_LEGAL))
    protege.liens.append(LienFictif("T1", RoleContact.PAYEUR, payeur_par_defaut=True))
    decede = patients[10]
    # Année passée fixe : le jeu reste importable quelle que soit la date du jour.
    decede.champs["date_deces"] = date(2025, r.randint(1, 9), r.randint(1, 28))

    # Aidants : payeurs par défaut avec et sans coordonnées ; certains référents familiaux.
    beneficiaires = [patients[i] for i in (0, 3, 15, 19, 23, 24)]
    for rang, patient in enumerate(beneficiaires, start=1):
        coordonnees = {}
        if rang in (1, 2, 4):
            coordonnees["telephone_portable"] = f"06 99 00 {rang:02d} {rang * 7:02d}"
        if rang in (3, 4):
            coordonnees.update(adresse())
        ref = ajouter_contact(f"A{rang}", TypeContact.AIDANT, nom=patient.champs["nom"],
                              canal_prefere=Canal.EMAIL if rang in (1, 2) else Canal.NON_PRECISE,
                              **coordonnees)
        if rang in (1, 2):
            contacts[-1].champs["email"] = g.email(contacts[-1].champs["prenom"],
                                                   contacts[-1].champs["nom"])
        # rang 5 et 6 : payeurs sans aucune coordonnée (tâche « obtenir les coordonnées »).
        patient.liens.append(LienFictif(ref, RoleContact.PAYEUR, payeur_par_defaut=True))
        if rang % 2:
            patient.liens.append(LienFictif(ref, RoleContact.REFERENT_FAMILIAL))
        else:
            patient.liens.append(LienFictif(ref, RoleContact.AIDANT))
    return JeuFictif(graine, lieux, contacts, patients)


# --- Enregistrement en base --------------------------------------------------------------


def base_contient_des_donnees_non_fictives() -> bool:
    return Patient.objects.exclude(lieu_de_vie__notes__contains=MARQUEUR_FICTIF).exists()


def _obtenir(modele, champs: dict):
    """Rend (objet, créé ?) en rapprochant par `cle_rapprochement`."""
    candidat = modele(**champs)
    existant = modele.objects.filter(cle_rapprochement=candidat.calculer_cle()).order_by("pk").first()
    if existant is not None:
        return existant, False
    candidat.full_clean(exclude=["cle_rapprochement"], validate_unique=False,
                        validate_constraints=False)
    candidat.save()
    return candidat, True


def enregistrer(jeu: JeuFictif, *, forcer: bool = False) -> dict[str, int]:
    """Écrit le jeu en base, dans une transaction ; un second appel ne crée rien.

    Refuse (BaseNonFictive) si la base contient des patients hors jeu fictif, sauf
    `forcer=True`. Rend le nombre d'objets créés par type.
    """
    if not forcer and base_contient_des_donnees_non_fictives():
        raise BaseNonFictive(
            "La base contient des patients qui ne viennent pas du jeu fictif : rien n'a été écrit."
        )
    crees = dict.fromkeys(
        ["lieux", "entites", "contacts", "rattachements", "patients", "liens_patient"], 0
    )
    with transaction.atomic():
        lieux, entites, contacts = {}, {}, {}
        for lf in jeu.lieux:
            lieu, cree = _obtenir(Lieu, lf.champs)
            lieux[lf.ref] = lieu
            crees["lieux"] += cree
            for nom in lf.entites:
                entite, cree = EntiteFacturation.objects.get_or_create(lieu=lieu, nom=nom)
                entites[nom] = entite
                crees["entites"] += cree
        for cf in jeu.contacts:
            contact, cree = _obtenir(Contact, cf.champs)
            contacts[cf.ref] = contact
            crees["contacts"] += cree
            for ref in cf.lieux:
                _, cree = ContactLieu.objects.get_or_create(contact=contact, lieu=lieux[ref])
                crees["rattachements"] += cree
        for pf in jeu.patients:
            champs = dict(pf.champs, lieu_de_vie=lieux[pf.lieu])
            if pf.entite:
                champs["entite_facturation"] = entites[pf.entite]
            if pf.medecin_traitant:
                champs["medecin_traitant"] = contacts[pf.medecin_traitant]
            if pf.prescripteur:
                champs["prescripteur_habituel"] = contacts[pf.prescripteur]
            patient, cree = _obtenir(Patient, champs)
            crees["patients"] += cree
            for lien in pf.liens:
                defaut = lien.payeur_par_defaut and not patient.liens_contacts.filter(
                    payeur_par_defaut=True
                ).exists()
                _, cree = ContactPatient.objects.get_or_create(
                    patient=patient, contact=contacts[lien.contact], role=lien.role,
                    defaults={"payeur_par_defaut": defaut},
                )
                crees["liens_patient"] += cree
    return crees


# --- Export CSV de même forme que le Google Sheet -------------------------------------------


_LIBELLES_TYPE_LIEU = dict(TypeLieu.choices)
_LIBELLES_TYPE_CONTACT = dict(TypeContact.choices)
_LIBELLES_CANAL = {Canal.EMAIL: "Mail", Canal.APICRYPT: "Apicrypt", Canal.MSSANTE: "MSSanté",
                   Canal.COURRIER: "Courrier", Canal.TELEPHONE: "Téléphone", Canal.NON_PRECISE: ""}
_LIBELLES_MODE = {
    ModeFacturation.ASSURANCE_MALADIE: "Assurance Maladie",
    ModeFacturation.ETABLISSEMENT_PAR_PATIENT: "Facture par patient",
    ModeFacturation.ETABLISSEMENT_MENSUEL: "Facture mensuelle",
}


def _jjmmaaaa(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else ""


def _majuscules_sans_accent(texte: str) -> str:
    import unicodedata

    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c)).upper()


def _csv(colonnes: list[str], lignes: list[list[str]]) -> str:
    tampon = io.StringIO(newline="")
    ecrivain = csv.writer(tampon, delimiter=",", lineterminator="\r\n")
    ecrivain.writerow(colonnes)
    ecrivain.writerows(lignes)
    return tampon.getvalue()


def lignes_csv(jeu: JeuFictif, *, avec_doublons: bool = True) -> dict[str, str]:
    """Contenus des trois CSV (nom de fichier -> texte)."""
    id_lieu = {lf.ref: str(rang) for rang, lf in enumerate(jeu.lieux, start=1)}
    id_contact = {cf.ref: str(rang) for rang, cf in enumerate(jeu.contacts, start=1)}

    etablissements = []
    for lf in jeu.lieux:
        c = lf.champs
        etablissements.append([
            id_lieu[lf.ref], c["nom_affichage"], _LIBELLES_TYPE_LIEU[c["type"]], c["nom_simple"],
            c["telephone"], f"{c['adresse_ligne1']}, {c['code_postal']} {c['ville']}", c["email"],
            _LIBELLES_MODE[c["mode_facturation"]],
        ])

    contacts = []
    for rang, cf in enumerate(jeu.contacts):
        c = cf.champs
        # Rattachements tantôt par ID, tantôt par nom d'affichage, comme dans le prototype.
        references = [id_lieu[ref] if rang % 2 else jeu.lieu(ref).champs["nom_affichage"]
                      for ref in cf.lieux]
        contacts.append([
            id_contact[cf.ref], c["nom"], c["prenom"], _LIBELLES_TYPE_CONTACT[c["type"]],
            "; ".join(references), c["adresse_numero"], c["adresse_rue"], c["code_postal"],
            c["ville"], c["email"], _LIBELLES_CANAL[c["canal_prefere"]], c["rpps"], c["adeli"],
        ])

    def nom_medecin(ref):
        c = jeu.contact(ref).champs
        return f"Dr {c['nom'].upper()} {c['prenom']}"

    patients = []
    for rang, pf in enumerate(jeu.patients, start=1):
        c = pf.champs
        referent = next((l.contact for l in pf.liens if l.role == RoleContact.REFERENT_FAMILIAL), None)
        par_nom = rang % 3 == 0  # une ligne sur trois référence en clair, les autres par ID
        if referent:
            rc = jeu.contact(referent).champs
            referent_txt = f"{rc['nom'].upper()} {rc['prenom']}" if par_nom else id_contact[referent]
        else:
            referent_txt = ""
        patients.append([
            str(rang), c["nom"], c["prenom"], _jjmmaaaa(c["date_naissance"]),
            nom_medecin(pf.medecin_traitant) if par_nom else id_contact[pf.medecin_traitant],
            id_contact[pf.prescripteur] if pf.prescripteur else "",
            referent_txt, _jjmmaaaa(c["ald_date"]),
            jeu.lieu(pf.lieu).champs["nom_affichage"] if par_nom else id_lieu[pf.lieu],
            _jjmmaaaa(c["date_deces"]),
        ])

    if avec_doublons:
        _ajouter_doublons(jeu, etablissements, contacts, patients)

    return {
        ETABLISSEMENTS_CSV: _csv(COLONNES_ETABLISSEMENTS, etablissements),
        CONTACTS_CSV: _csv(COLONNES_CONTACTS, contacts),
        PATIENTS_CSV: _csv(COLONNES_PATIENTS, patients),
    }


def _ajouter_doublons(jeu, etablissements, contacts, patients):
    """Doublons et anomalies réalistes, toujours les mêmes pour une graine donnée."""
    # Même établissement écrit deux fois : capitales, sans accent, espaces en trop.
    original = etablissements[0]
    id_doublon = str(len(etablissements) + 1)
    etablissements.append([
        id_doublon, "  " + _majuscules_sans_accent(original[1]).replace(" ", "  ") + " ",
        original[2].lower(), original[3].upper() + "  ", original[4], original[5], "",
        original[7],
    ])
    # Ligne copiée à l'identique.
    etablissements.append([str(len(etablissements) + 1), *etablissements[1][1:]])

    # Médecin écrit deux fois : casse et accents différents, ADELI ajouté avec espaces.
    medecin = next(l for l in contacts if l[3] == "Médecin" and not l[12])
    adeli = "990 " + medecin[0].zfill(6)[-6:]
    contacts.append([
        str(len(contacts) + 1), medecin[1].upper(), _majuscules_sans_accent(medecin[2]).lower(),
        "medecin", "", medecin[5], medecin[6], medecin[7], medecin[8], medecin[9], medecin[10],
        medecin[11], adeli,
    ])

    suivant = len(patients) + 1
    # Patient saisi deux fois : nom en capitales sans accent, espaces, date ISO, lieu par ID
    # du doublon d'établissement.
    p = next(l for l in patients if l[8] == "1")
    jour, mois, annee = p[3].split("/")
    patients.append([str(suivant), " " + _majuscules_sans_accent(p[1]) + " ", p[2].lower() + " ",
                     f"{annee}-{mois}-{jour}", p[4], p[5], "", p[7], id_doublon, p[9]])
    # Homonyme sans date de naissance : doublon probable.
    sans_date = next(l for l in patients if not l[3])
    patients.append([str(suivant + 1), sans_date[1], sans_date[2], "", "", "", "", "",
                     sans_date[8], ""])
    # Date de naissance illisible : la ligne est écartée, la date n'est pas devinée.
    patients.append([str(suivant + 2), "Brouillonnier", "Rose", "31/02/1938", "", "", "", "",
                     "1", ""])
    # Établissement inconnu : la ligne est écartée.
    patients.append([str(suivant + 3), "Maquettard", "Gaston", "14/07/1931", "", "", "", "",
                     "Résidence fictive Introuvable", ""])


def exporter_csv(jeu: JeuFictif, dossier: str | Path, *, avec_doublons: bool = True) -> list[Path]:
    """Écrit etablissements.csv, contacts.csv et patients.csv (UTF-8, virgule)."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemins = []
    for nom, texte in lignes_csv(jeu, avec_doublons=avec_doublons).items():
        chemin = dossier / nom
        ecrire_texte_atomiquement(chemin, texte)
        chemins.append(chemin)
    return chemins
