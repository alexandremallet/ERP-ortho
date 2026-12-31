"""Jeu de démonstration complet et FICTIF (brief §10 « Développement » : jeux de données
fictifs générés par script ; §12 : de quoi essayer chaque lot à la main).

``peupler(graine=…, aujourd_hui=…)`` construit, dans une base vide ou déjà fictive, une
activité cohérente des six dernières semaines, datée par rapport à ``aujourd_hui`` :
référentiels de ``apps.referentiels.fictif`` (noms inventés, e-mails en
``@exemple.invalid``), visites couvrant les six circuits, ordonnances conformes et non
conformes (images fictives générées ici, jamais un vrai document), demandes aux
médecins dont une en attente d'appel, factures à chaque stade, facture mensuelle
d'établissement, relevé bancaire à moitié rapproché, chèques et remise, bilans en
brouillon, finalisé et envoyé, saisies Soins 2000 à chaque statut, demandes de bilan
(dont une visite annoncée), reprise du classeur de suivi fictif, quelques tâches.

Tout passe par les services des applications, comme à l'écran : rien n'est écrit en
base « à la main ». Les envois partent vers les connecteurs de SIMULATION (le mode réel
est refusé). L'horloge du socle est simulée le temps du peuplement, pour que les dates
(émission, envoi, relance, paiement) suivent l'histoire ; elle est rendue à la fin.

Idempotent pour une graine donnée : la fin du peuplement est inscrite au journal
(action ``demonstration_peuplee``) ; un second appel avec la même graine ne crée rien et
rend le même résumé.
# DÉCISION PROVISOIRE : marque d'idempotence au journal d'audit (ajout seul, déjà
# sauvegardé) plutôt qu'un champ nouveau ; une autre graine dans la même base est refusée.
"""
from __future__ import annotations

import re
import secrets
import struct
import unicodedata
import zlib
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from html import unescape
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from . import horloge
from .journal import tracer
from .models import GROUPE_ORTHOPHONISTE, Journal, ParametresCabinet, Tache

ACTION_MARQUEUR = "demonstration_peuplee"
NOM_UTILISATEUR = "demonstration"
# Plus ancienne date d'acte du jeu, par rapport à aujourd'hui (six semaines).
RECUL_JOURS = 42
IBAN_FICTIF = "FR7630006000011234567890189"  # exemple de documentation, aucun compte réel
CODE_BILAN = "BILAN_OMF_ORALITE"

GenerateurPDF = Callable[[str, Path], object]


class DemonstrationImpossible(Exception):
    """Le jeu de démonstration ne peut pas être construit dans cette base."""


@dataclass(frozen=True)
class Resume:
    """Ce que contient la base de démonstration (compteurs, jamais de nom)."""

    graine: int
    aujourd_hui: date
    deja_present: bool
    compteurs: dict[str, int] = field(default_factory=dict)
    pdf_minimaux: bool = False
    utilisateur: str = ""
    mot_de_passe: str = ""  # seulement si le compte de démonstration vient d'être créé

    def lignes(self) -> list[str]:
        etat = "déjà présent (rien de créé)" if self.deja_present else "construit"
        lignes = [f"Jeu de démonstration fictif (graine {self.graine}, daté du "
                  f"{self.aujourd_hui:%d/%m/%Y}) : {etat}."]
        largeur = max((len(k) for k in self.compteurs), default=0)
        lignes += [f"  {quoi:<{largeur}} : {nombre}" for quoi, nombre in self.compteurs.items()]
        if self.pdf_minimaux:
            lignes.append("  PDF : minimaux (aucun navigateur Edge ou Chrome trouvé).")
        return lignes


# --- Fichiers fictifs ----------------------------------------------------------------------


def _bloc_png(type_: bytes, donnees: bytes) -> bytes:
    return (struct.pack(">I", len(donnees)) + type_ + donnees
            + struct.pack(">I", zlib.crc32(type_ + donnees) & 0xFFFFFFFF))


def image_ordonnance_fictive(rang: int, *, largeur: int = 210, hauteur: int = 297) -> bytes:
    """PNG d'une « ordonnance » visiblement fictive : page blanche, cadre et bandeau
    diagonal rouges, lignes grises tenant lieu de texte. Aucun vrai document."""
    longueurs = [(rang * 37 + i * 53) % 90 + 60 for i in range(16)]
    lignes = bytearray()
    for y in range(hauteur):
        lignes.append(0)
        rangee = (y - 40) // 14 if y >= 40 else -1
        for x in range(largeur):
            pixel = (255, 255, 255)
            if x < 4 or y < 4 or x >= largeur - 4 or y >= hauteur - 4:
                pixel = (200, 30, 30)
            elif abs((x - y * largeur // hauteur)) < 6:
                pixel = (240, 170, 170)
            elif 0 <= rangee < len(longueurs) and (y - 40) % 14 < 4 \
                    and 20 <= x < 20 + longueurs[rangee]:
                pixel = (150, 150, 150)
            lignes.extend(pixel)
    entete = struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _bloc_png(b"IHDR", entete)
            + _bloc_png(b"IDAT", zlib.compress(bytes(lignes), 9)) + _bloc_png(b"IEND", b""))


def _ascii(texte: str) -> str:
    texte = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")
    return texte.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_minimal(html: str, destination: Path) -> None:
    """Générateur de repli, sans navigateur : PDF d'une page qui dit être un PDF minimal
    de démonstration et cite le titre du document. Écriture atomique."""
    trouve = re.search(r"<title>(.*?)</title>", html or "", re.IGNORECASE | re.DOTALL)
    titre = " ".join(unescape(trouve.group(1)).split())[:90] if trouve else "Document"
    textes = ["Document de demonstration (PDF minimal)", titre,
              "Aucun navigateur Edge ou Chrome n'a ete trouve : le rendu complet",
              "sera produit par le navigateur sur le poste."]
    flux = "BT /F1 13 Tf 60 780 Td " + " 0 -22 Td ".join(f"({_ascii(t)}) Tj" for t in textes) \
        + " ET"
    objets = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(flux) + flux.encode("ascii") + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    contenu = bytearray(b"%PDF-1.4\n")
    positions = []
    for numero, objet in enumerate(objets, start=1):
        positions.append(len(contenu))
        contenu += b"%d 0 obj\n" % numero + objet + b"\nendobj\n"
    debut_xref = len(contenu)
    contenu += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objets) + 1)
    contenu += b"".join(b"%010d 00000 n \n" % p for p in positions)
    contenu += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objets) + 1, debut_xref)
    destination = Path(destination)
    temporaire = destination.with_name(f".{destination.name}.partiel")
    temporaire.write_bytes(bytes(contenu))
    temporaire.replace(destination)


def generateur_par_defaut() -> tuple[GenerateurPDF, bool]:
    """(générateur, minimal ?) : le navigateur du poste s'il existe, sinon le repli."""
    from apps.documents.navigateur import trouver_navigateur
    from apps.documents.pdf import html_vers_pdf

    if trouver_navigateur() is not None:
        return html_vers_pdf, False
    return pdf_minimal, True


# --- Horloge simulée le temps du peuplement --------------------------------------------------


class _Horloge:
    def __init__(self):
        self.instant = horloge.maintenant()

    def __call__(self) -> datetime:
        return self.instant

    def le(self, jour: date, heure: int = 10) -> None:
        self.instant = timezone.make_aware(datetime.combine(jour, time(heure, 0)))


@contextmanager
def _horloge_simulee():
    precedente = horloge.maintenant
    simulee = _Horloge()
    horloge.maintenant = simulee
    try:
        yield simulee
    finally:
        horloge.maintenant = precedente


# --- Garde-fous et résumé ------------------------------------------------------------------


def marqueur() -> Journal | None:
    return Journal.objects.filter(action=ACTION_MARQUEUR).order_by("pk").first()


def compter() -> dict[str, int]:
    """Compteurs de la base (identifiants et statuts seulement)."""
    from apps.actes.models import Acte, Visite
    from apps.bilans.models import Bilan
    from apps.documents.models import Document, Envoi
    from apps.facturation.models import Creance, Facture
    from apps.ordonnances.models import DemandeMedecin, Ordonnance
    from apps.paiements.models import LigneReleve, Paiement, ReleveBancaire, RemiseCheques
    from apps.referentiels.models import Contact, Lieu, Patient
    from apps.relances.models import Relance
    from apps.soins2000.models import SaisieSoins2000

    def par_statut(qs, champ="statut") -> str:
        compte = Counter(qs.values_list(champ, flat=True))
        return ", ".join(f"{k or '—'} {v}" for k, v in sorted(compte.items()))

    compteurs = {
        "lieux": Lieu.objects.count(),
        "contacts": Contact.objects.count(),
        "patients": Patient.objects.count(),
        "visites": Visite.objects.count(),
        "actes": Acte.objects.count(),
        "ordonnances": Ordonnance.objects.count(),
        "demandes aux médecins": DemandeMedecin.objects.count(),
        "factures": Facture.objects.count(),
        "factures annulées": Facture.objects.filter(statut="annulee").count(),
        "créances": Creance.objects.count(),
        "relevés bancaires": ReleveBancaire.objects.count(),
        "lignes de relevé": LigneReleve.objects.count(),
        "paiements": Paiement.objects.count(),
        "remises de chèques": RemiseCheques.objects.count(),
        "relances": Relance.objects.count(),
        "bilans": Bilan.objects.count(),
        "saisies Soins 2000": SaisieSoins2000.objects.count(),
        "envois": Envoi.objects.count(),
        "documents": Document.objects.count(),
        "tâches ouvertes": Tache.objects.filter(statut=Tache.Statut.A_FAIRE).count(),
    }
    # Détail des statuts, en texte : utile à l'écran, jamais un nom.
    compteurs_detail = {
        "factures par statut": par_statut(Facture.objects.all()),
        "lignes de relevé par statut": par_statut(LigneReleve.objects.all()),
        "saisies Soins 2000 par statut": par_statut(SaisieSoins2000.objects.all()),
        "circuits des actes": par_statut(Acte.objects.all(), "circuit"),
    }
    return {**compteurs, **compteurs_detail}


def _utilisateur(utilisateur) -> tuple[object, str]:
    """Utilisateur des actions (émission, validation…) : celui fourni, sinon le premier
    compte actif, sinon un compte « demonstration » créé avec un mot de passe aléatoire.

    # DÉCISION PROVISOIRE : sans compte, le compte de démonstration est créé (groupe
    # Orthophoniste) ; son mot de passe n'est rendu qu'une fois, dans le résumé.
    """
    if utilisateur is not None:
        return utilisateur, ""
    modele = get_user_model()
    existant = modele.objects.filter(is_active=True).order_by("pk").first()
    if existant is not None:
        return existant, ""
    mot_de_passe = secrets.token_urlsafe(12)
    compte = modele.objects.create_user(username=NOM_UTILISATEUR, password=mot_de_passe)
    compte.groups.add(Group.objects.get(name=GROUPE_ORTHOPHONISTE))
    return compte, mot_de_passe


# --- Peuplement -------------------------------------------------------------------------------


def peupler(*, graine: int = 1, aujourd_hui: date | None = None,
            generer_pdf: GenerateurPDF | None = None, forcer: bool = False,
            utilisateur=None) -> Resume:
    """Construit la base de démonstration (voir l'en-tête du module).

    Lève ``apps.referentiels.fictif.BaseNonFictive`` si la base contient des patients
    qui ne viennent pas du jeu fictif (sauf ``forcer``), ``DemonstrationImpossible``
    si un jeu d'une autre graine est déjà là ou si les connecteurs réels sont actifs.
    """
    from apps.referentiels import fictif

    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    existant = marqueur()
    if existant is not None:
        if existant.detail.get("graine") != graine:
            raise DemonstrationImpossible(
                f"Un jeu de démonstration de graine {existant.detail.get('graine')} est déjà "
                "dans cette base : rien n'a été écrit.")
        return Resume(graine=graine, aujourd_hui=date.fromisoformat(existant.detail["date"]),
                      deja_present=True, compteurs=compter())
    if not forcer and fictif.base_contient_des_donnees_non_fictives():
        raise fictif.BaseNonFictive(
            "La base contient des patients qui ne viennent pas du jeu fictif : rien n'a été écrit.")
    if not getattr(settings, "CONNECTEURS_MODE_SIMULATION", True):
        raise DemonstrationImpossible(
            "Connecteurs réels actifs : la démonstration n'envoie qu'en simulation.")
    minimal = False
    if generer_pdf is None:
        generer_pdf, minimal = generateur_par_defaut()

    with transaction.atomic(), _horloge_simulee() as h:
        h.le(aujourd_hui - timedelta(days=RECUL_JOURS + 5), heure=8)
        compte, mot_de_passe = _utilisateur(utilisateur)
        _Peuplement(graine, aujourd_hui, h, compte, generer_pdf, forcer).executer()
        h.le(aujourd_hui, heure=12)
        tracer(ACTION_MARQUEUR, utilisateur=compte, graine=graine, date=aujourd_hui.isoformat())
    return Resume(graine=graine, aujourd_hui=aujourd_hui, deja_present=False,
                  compteurs=compter(), pdf_minimaux=minimal, utilisateur=compte.get_username(),
                  mot_de_passe=mot_de_passe)


class _Peuplement:
    """Les étapes du jeu, dans l'ordre chronologique."""

    def __init__(self, graine, aujourd_hui, h, utilisateur, generer_pdf, forcer):
        self.graine = graine
        self.T = aujourd_hui
        self.h = h
        self.u = utilisateur
        self.pdf = generer_pdf
        self.forcer = forcer
        self.rang_image = 0
        self.rang_releve = 0

    def jour(self, recul: int) -> date:
        return self.T - timedelta(days=recul)

    def avant_envoi(self) -> None:
        """Décision D68 : ni facture ni relance un jour sans envoi (le dimanche).

        Les dates du jeu dépendent du jour où on le lance : si l'heure simulée tombe un
        jour sans envoi, l'envoi de la démonstration se fait le premier jour suivant."""
        from apps.relances.models import ParametresRelances

        sans = {int(j) for j in (ParametresRelances.charger().jours_sans_envoi or ())}
        if len(sans) >= 7:
            return
        instant = self.h.instant
        jour = instant.date()
        while jour.weekday() in sans:
            jour += timedelta(days=1)
        if jour != instant.date():
            self.h.le(jour, heure=instant.hour)

    # --- Mise en place ---------------------------------------------------------------------

    def executer(self) -> None:
        self.mise_en_place()
        self.visite_ehpad()            # J-38 : circuits C, D, F, E (non signée)
        self.visite_par_patient()      # J-33 : circuit A
        self.mois_precedent()          # circuit B, deux entités
        self.visite_tilleuls()         # J-24 : C rejeté, D émise, F en brouillon
        self.visite_domicile_bascule()  # J-20 : F, facture annulée, bascule
        self.visite_domicile_appel()   # J-17 : E, médecin injoignable par écrit
        self.facture_mensuelle()       # 1er du mois : facture mensuelle EHPAD + SMR
        self.visite_esad()             # J-10 : bilan passé dans Soins 2000, brouillon sans payeur
        self.relance_et_cheques()      # J-8 à J-6
        self.releve_de_la_semaine()    # J-5 : relevé à moitié rapproché
        self.visite_ssiad()            # J-3 : acte manqué
        self.demandes_de_bilan()       # J-4 à J-1 : demandes reçues, une visite annoncée
        self.reprise_du_classeur()     # aujourd'hui : factures reprises du classeur fictif
        self.taches_du_jour()          # aujourd'hui

    def mise_en_place(self) -> None:
        from apps.actes.models import GrilleTarifaire, Nomenclature
        from apps.referentiels import fictif
        from apps.referentiels.models import Contact, Lieu, Patient

        cabinet = ParametresCabinet.charger()
        if not cabinet.nom:
            for champ, valeur in {
                "civilite": "Mme", "prenom": "Camille", "nom": "Orthofictive",
                "adresse_ligne1": "1 rue de l'Exemple", "code_postal": "99100",
                "ville": "Villefictive", "telephone": "01 99 00 00 01",
                "email": "cabinet@exemple.invalid", "iban": IBAN_FICTIF,
                "bic": "ABCDFRPPXXX", "ordre_cheques": "Camille Orthofictive",
                "pied_de_page_factures": "Cabinet fictif de démonstration — aucune donnée réelle",
                "mention_confidentialite": "Document confidentiel (mention de démonstration).",
                "signature_comptes_rendus": "Camille Orthofictive, orthophoniste (fictive)",
            }.items():
                setattr(cabinet, champ, valeur)
            cabinet.full_clean()
            cabinet.save()
        call_command("charger_grille", stdout=StringIO())
        premiere = min(GrilleTarifaire.objects.values_list("date_effet", flat=True))
        if self.jour(RECUL_JOURS) < premiere:
            raise DemonstrationImpossible(
                f"Aucune grille tarifaire avant le {premiere:%d/%m/%Y} : choisissez une date "
                f"à partir du {premiere + timedelta(days=RECUL_JOURS):%d/%m/%Y}.")
        self.bilan = Nomenclature.objects.get(code=CODE_BILAN)

        self.jeu = fictif.generer(self.graine)
        fictif.enregistrer(self.jeu, forcer=self.forcer)

        def trouver(modele, champs):
            return modele.objects.filter(
                cle_rapprochement=modele(**champs).calculer_cle()).order_by("pk").first()

        self.L = {lf.ref: trouver(Lieu, lf.champs) for lf in self.jeu.lieux}
        self.C = {cf.ref: trouver(Contact, cf.champs) for cf in self.jeu.contacts}
        self.P = {pf.ref: trouver(Patient, pf.champs) for pf in self.jeu.patients}
        # Décès du jeu (daté de 2026) : ramené avant la démonstration s'il tombait après.
        for patient in self.P.values():
            if patient.date_deces and patient.date_deces > self.jour(1):
                patient.date_deces = self.jour(RECUL_JOURS + 60)
                patient.save()

    # --- Outils ------------------------------------------------------------------------------

    def acte(self, ref, jour, lieu_ref, *, prescripteur=None, carte_vitale=True,
             attestation=False, type_acte=None, base=None, ald_declare=None,
             realisation=None):
        from apps.actes.models import (Acte, BasePriseEnCharge, EtatOrdonnance, Realisation,
                                       TypeActe)
        from apps.actes.services import enregistrer_acte, visite_pour

        self.h.le(jour, heure=9)
        return enregistrer_acte(Acte(
            patient=self.P[ref], date=jour, visite=visite_pour(jour, self.L[lieu_ref]),
            type=type_acte or TypeActe.BILAN_INITIAL, nomenclature=self.bilan,
            prescripteur=self.C[prescripteur] if prescripteur else None,
            base_prise_en_charge=base or BasePriseEnCharge.ORDONNANCE,
            etat_ordonnance=EtatOrdonnance.ABSENTE, carte_vitale=carte_vitale,
            attestation_droits=attestation, ald_en_rapport_declare=ald_declare,
            realisation=realisation or Realisation.REALISE,
        ))

    def ordonnance(self, acte, *, prescripteur, date_ordonnance, zone_ald="hors_ald",
                   a_domicile=False, signature=True, indication=""):
        from apps.ordonnances import services

        self.rang_image += 1
        ordonnance = services.importer_ordonnance(
            image_ordonnance_fictive(self.rang_image),
            nom=f"ordonnance-fictive-{self.rang_image}.png", patient=acte.patient,
            prescripteur=self.C[prescripteur], actes=[acte], date_ordonnance=date_ordonnance,
            utilisateur=self.u)
        ordonnance.indication = indication
        ordonnance.signature_presente = signature
        ordonnance.prescripteur_identifie = True
        ordonnance.patient_identifie = True
        ordonnance.libelle_conforme = True
        ordonnance.zone_ald = zone_ald
        ordonnance.mention_a_domicile = a_domicile
        ordonnance.save()
        services.controler(ordonnance, self.u)
        if signature:
            # Image redressée pour l'import SCOR de Soins 2000 (document dérivé).
            services.enregistrer_export(ordonnance, image_ordonnance_fictive(self.rang_image + 50),
                                        nom=f"ordonnance-fictive-{self.rang_image}-scor.png",
                                        utilisateur=self.u)
        acte.refresh_from_db()
        return ordonnance

    def emettre(self, patient_ref, *, envoyer=True):
        from apps.facturation import services

        (brouillon,) = services.preparer_brouillons(patient=self.P[patient_ref])
        facture = services.emettre(brouillon, self.u, generer_pdf=self.pdf)
        if envoyer:
            envoi = services.preparer_envoi(facture)
            if envoi is not None:
                self.avant_envoi()
                facture = services.envoyer(facture, envoi, self.u)
        return facture

    def note(self, acte, texte):
        from apps.actes.models import NoteSeance

        NoteSeance.objects.create(acte=acte, texte=texte)

    def importer_releve(self, operations):
        from apps.paiements.models import LigneReleve
        from apps.paiements.releves import importer_releve

        self.rang_releve += 1
        jour = self.h.instant.date()
        blocs = "".join(
            "<STMTTRN>\n<TRNTYPE>CREDIT\n"
            f"<DTPOSTED>{jour:%Y%m%d}\n<TRNAMT>{montant:.2f}\n"
            f"<FITID>DEMO-{self.graine}-{self.rang_releve}-{rang}\n<NAME>{libelle}\n</STMTTRN>\n"
            for rang, (montant, libelle) in enumerate(operations, start=1))
        texte = ("OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n<OFX>\n"
                 "<BANKMSGSRSV1>\n<STMTTRNRS>\n<STMTRS>\n<BANKTRANLIST>\n"
                 f"{blocs}</BANKTRANLIST>\n</STMTRS>\n</STMTTRNRS>\n</BANKMSGSRSV1>\n</OFX>\n")
        importer_releve(texte, nom=f"releve-demonstration-{self.rang_releve}.ofx",
                        utilisateur=self.u)
        return [LigneReleve.objects.get(identifiant_banque=f"DEMO-{self.graine}-"
                                        f"{self.rang_releve}-{rang}")
                for rang in range(1, len(operations) + 1)]

    # --- Les visites ---------------------------------------------------------------------------

    def visite_ehpad(self) -> None:
        """J-38, Résidence des Quatre Vents (Assurance Maladie)."""
        from apps.bilans import services as bilans
        from apps.ordonnances import demandes
        from apps.soins2000 import services as soins2000
        from apps.soins2000.models import SaisieSoins2000

        jour = self.jour(38)
        self.a_ald = self.acte("P3", jour, "L1", prescripteur="M1")       # ALD : circuit C
        self.a_tm = self.acte("P1", jour, "L1", prescripteur="M1")        # hors ALD : D
        self.a_total = self.acte("P4", jour, "L1", prescripteur="M1", carte_vitale=False)  # F
        self.a_attente = self.acte("P2", jour, "L1", prescripteur="M1")   # E : non signée
        initiale = jour - timedelta(days=9)
        self.ordonnance(self.a_ald, prescripteur="M1", date_ordonnance=initiale, zone_ald="ald",
                        a_domicile=True, indication="Bilan de la déglutition (prescription fictive)")
        self.ordonnance(self.a_tm, prescripteur="M1", date_ordonnance=initiale)
        self.ordonnance(self.a_total, prescripteur="M1", date_ordonnance=initiale)
        self.ordonnance(self.a_attente, prescripteur="M1", date_ordonnance=initiale,
                        signature=False)
        self.note(self.a_ald, "Note de séance fictive : texte de démonstration.")
        self.note(self.a_tm, "Note de séance fictive : texte de démonstration.")

        # Le soir : factures du ticket modérateur et du montant total, envoyées par e-mail.
        self.h.le(jour, heure=18)
        self.f_tm = self.emettre("P1")
        self.f_total = self.emettre("P4")
        # Demande unique au médecin (ordonnance non signée, question ALD), partie par Apicrypt.
        self.h.le(jour, heure=19)
        for demande in demandes.preparer_demandes(self.u):
            envoi = demandes.preparer_envoi(demande, self.u)
            if envoi is not None:
                from apps.documents import envois

                envois.expedier(envois.confirmer(envoi, self.u))
        demandes.synchroniser_envois()

        # Lendemain : compte rendu du patient en ALD, finalisé, fiche, envoi Apicrypt ;
        # saisie Soins 2000 des deux actes Assurance Maladie.
        self.h.le(jour + timedelta(days=1), heure=14)
        bilan = bilans.creer_pour_acte(self.a_ald, self.u)
        for code, valeur in {
            "texture": {"choix": "texture_hachee"}, "hydratation": {"choix": ["eau_gelifiee"]},
            "pain": {"choix": ["pas_de_pain"]}, "postures": {"choix": ["tete_flechie"]},
            "autres_strategies": {"choix": ["sous_surveillance"]},
            "installation": {"choix": "assis_fauteuil"},
            # D134 : le trouble est exigé pour finaliser ; la dysphagie a un degré.
            "nature_trouble": {"choix": "dysphagie"},
            "severite_dysphagie": {"choix": "legere"},
        }.items():
            bilans.enregistrer_rubrique(bilan, code, valeur, self.u)
        bilan.observations_generales = "Observations fictives de démonstration."
        bilan.conclusion = "Conclusion fictive de démonstration."
        bilan.save()
        bilan = bilans.finaliser(bilan, self.u, generer_pdf=self.pdf)
        bilans.generer_fiche(bilan, self.u, generer_pdf=self.pdf)
        canaux = [c.canal for c in bilans.canaux_possibles(bilan)]  # ordre du médecin (D23)
        if canaux:
            bilans.envoyer(bilan, bilans.preparer_envoi(bilan, canaux[0]), self.u)
        brouillon = bilans.creer_pour_acte(self.a_tm, self.u)  # compte rendu en cours
        bilans.enregistrer_rubrique(brouillon, "texture", {"choix": "texture_normale"}, self.u)
        self.h.le(jour + timedelta(days=1), heure=20)
        for acte in (self.a_ald, self.a_tm):
            soins2000.marquer_facture(SaisieSoins2000.objects.get(acte=acte), self.u)

        # J-28 : le médecin n'a pas répondu, la relance part.
        self.h.le(self.jour(28), heure=9)
        for action in demandes.actions_dues():
            if action.envoi is not None:
                from apps.documents import envois

                envois.expedier(envois.confirmer(action.envoi, self.u))
        demandes.synchroniser_envois()

    def visite_par_patient(self) -> None:
        """J-33, Résidence du Clos Imaginaire : facture à l'établissement, par patient."""
        from apps.facturation import etablissements, services

        jour = self.jour(33)
        self.a_etab = [self.acte("P7", jour, "L2", prescripteur="M2"),
                       self.acte("P9", jour, "L2", prescripteur="M2")]
        self.h.le(jour, heure=18)
        self.f_etab = []
        for brouillon in etablissements.preparer_brouillons_etablissement(self.L["L2"], jour, jour):
            facture = services.emettre(brouillon, self.u, generer_pdf=self.pdf)
            envoi = services.preparer_envoi(facture)
            if envoi is not None:
                self.avant_envoi()
                facture = services.envoyer(facture, envoi, self.u)
            self.f_etab.append(facture)

    def mois_precedent(self) -> None:
        """Pôle des Sources (EHPAD + SMR, facture mensuelle) : deux journées le mois dernier."""
        premier = self.T.replace(day=1)
        fin = premier - timedelta(days=1)
        debut = fin.replace(day=1)
        j1 = max(debut, self.jour(RECUL_JOURS - 1))
        j2 = min(j1 + timedelta(days=7), fin)
        if j2 == j1:
            j1 = max(debut, j1 - timedelta(days=3))
        from apps.actes.models import TypeActe

        self.acte("P12", j1, "L3", prescripteur="M5")
        self.acte("P13", j1, "L3", prescripteur="M5")
        self.acte("P14", j2, "L3", prescripteur="M5", type_acte=TypeActe.BILAN_RENOUVELLEMENT)
        self.mois = (debut, fin)

    def visite_tilleuls(self) -> None:
        """J-24, Résidence des Tilleuls Bleus : un acte ALD (rejeté par Soins 2000), un
        ticket modérateur émis (envoi par courrier à confirmer), un montant total sans
        payeur connu (brouillon)."""
        from apps.bilans import services as bilans
        from apps.facturation import services
        from apps.soins2000 import services as soins2000
        from apps.soins2000.models import SaisieSoins2000

        from apps.referentiels.models import ALD

        jour = self.jour(24)
        patient = self.P["P20"]  # ALD « inconnue » au jeu : précisée sur la fiche
        patient.ald = ALD.NON
        patient.save()
        ald = self.acte("P18", jour, "L4", prescripteur="M3")
        tm = self.acte("P20", jour, "L4", prescripteur="M3")
        sans_payeur = self.acte("P19", jour, "L4", prescripteur="M3", carte_vitale=False)
        for acte in (ald, tm, sans_payeur):
            self.ordonnance(acte, prescripteur="M3", date_ordonnance=jour - timedelta(days=5),
                            zone_ald="ald" if acte is ald else "hors_ald",
                            a_domicile=acte is ald)
        self.h.le(jour, heure=18)
        self.f_emise = self.emettre("P20", envoyer=False)
        services.preparer_envoi(self.f_emise)  # courrier à confirmer, rien ne part
        services.preparer_brouillons(patient=self.P["P19"])  # sans payeur : brouillon
        bilan = bilans.creer_pour_acte(ald, self.u)
        bilan.indications = "Bilan de la déglutition (indication fictive)"
        bilan.save()
        bilans.enregistrer_rubrique(bilan, "texture", {"choix": "texture_mixee"}, self.u)
        # D134 : presbyphagie, donc sans degré.
        bilans.enregistrer_rubrique(bilan, "nature_trouble", {"choix": "presbyphagie"}, self.u)
        bilan = bilans.finaliser(bilan, self.u, generer_pdf=self.pdf)
        # Corrigé après coup : la première version reste archivée (révision 1).
        bilan = bilans.rouvrir(bilan, "Correction fictive de démonstration", self.u)
        bilans.finaliser(bilan, self.u, generer_pdf=self.pdf)  # finalisé, pas encore envoyé
        self.h.le(jour + timedelta(days=2), heure=20)
        saisie = soins2000.marquer_facture(SaisieSoins2000.objects.get(acte=ald), self.u)
        self.h.le(jour + timedelta(days=9), heure=20)
        soins2000.marquer_rejete(saisie, "Rejet fictif de démonstration : droits à vérifier",
                                 self.u)
        self.a_rejete = ald

    def visite_domicile_bascule(self) -> None:
        """J-20, domicile : facture du montant total (payeur sans coordonnées), puis
        attestation obtenue, facture annulée et bascule vers l'Assurance Maladie."""
        from apps.facturation import services
        from apps.facturation.models import DemandeAttestation

        jour = self.jour(20)
        acte = self.acte("P25", jour, "L8", prescripteur="M5", carte_vitale=False)
        self.ordonnance(acte, prescripteur="M5", date_ordonnance=jour - timedelta(days=3),
                        a_domicile=True)
        self.h.le(jour, heure=18)
        self.emettre("P25")  # envoi impossible : tâche « coordonnées du payeur »
        self.h.le(self.jour(15), heure=11)
        demande = DemandeAttestation.objects.get(acte=acte)
        services.relancer_attestation(demande, self.u)
        resultat = services.attestation_obtenue(demande, self.u)
        if resultat.bascule_possible:
            services.basculer_apres_attestation(demande, self.u, generer_pdf=self.pdf)
        services.preparer_brouillons(patient=self.P["P25"])  # ticket modérateur, en brouillon

    def visite_domicile_appel(self) -> None:
        """J-17, domicile : carte Vitale lue, pas d'ordonnance ; le médecin n'a ni e-mail
        ni Apicrypt : la demande attend une tâche d'appel au secrétariat."""
        from apps.ordonnances import demandes

        jour = self.jour(17)
        self.acte("P24", jour, "L7", prescripteur="M4")
        self.h.le(jour, heure=19)
        for demande in demandes.preparer_demandes(self.u):
            if demande.statut == "a_envoyer" and demande.envoi_id is None:
                demandes.preparer_envoi(demande, self.u)

    def facture_mensuelle(self) -> None:
        from apps.facturation import etablissements, services

        self.h.le(max(self.T.replace(day=1), self.mois[1] + timedelta(days=1)), heure=8)
        self.f_mensuelles = []
        for brouillon in etablissements.preparer_brouillons_etablissement(self.L["L3"],
                                                                          *self.mois):
            facture = services.emettre(brouillon, self.u, generer_pdf=self.pdf)
            envoi = services.preparer_envoi(facture)
            if envoi is not None:
                self.avant_envoi()
                facture = services.envoyer(facture, envoi, self.u)
            self.f_mensuelles.append(facture)

    def visite_esad(self) -> None:
        """J-10, ESAD : un bilan sur ordonnance déjà passé dans Soins 2000, et un
        renouvellement hors ALD dont le payeur n'est pas connu (brouillon).

        Décision D69 : pas d'accès direct — la démonstration n'en montre plus."""
        from apps.actes.models import TypeActe
        from apps.facturation import services
        from apps.soins2000 import services as soins2000
        from apps.soins2000.models import SaisieSoins2000

        jour = self.jour(10)
        premier = self.acte("P21", jour, "L5", prescripteur="M2")
        self.ordonnance(premier, prescripteur="M2", date_ordonnance=jour - timedelta(days=6),
                        zone_ald="ald", a_domicile=True)  # patient en ALD, 100 %
        renouvellement = self.acte("P22", jour, "L5", prescripteur="M2",
                                   type_acte=TypeActe.BILAN_RENOUVELLEMENT)
        self.ordonnance(renouvellement, prescripteur="M2", date_ordonnance=jour - timedelta(days=4))
        self.h.le(jour, heure=18)
        services.preparer_brouillons(patient=self.P["P22"])
        saisie = SaisieSoins2000.objects.filter(acte=premier).first()
        if saisie is not None and saisie.statut == "pret_a_facturer":
            soins2000.marquer_facture(saisie, self.u)

    def relance_et_cheques(self) -> None:
        """J-8 : relance 1 de la facture du montant total (J+30) ; J-7 : chèque d'un
        établissement ; J-6 : remise en banque ; un second chèque reste hors remise."""
        from apps.facturation.models import Creance, Debiteur
        from apps.paiements import cheques
        from apps.relances import services as relances

        self.h.le(self.jour(8), heure=10)
        self.avant_envoi()
        for due in relances.relances_dues():
            if due.facture.pk == self.f_total.pk and not due.mise_en_demeure:
                relance = relances.preparer_relance(due.facture, due.code,
                                                    due.destinataires_coches, utilisateur=self.u,
                                                    generer_pdf=self.pdf)
                relances.valider_lot([relance], self.u)
        self.h.le(self.jour(7), heure=11)
        payee, *_ = self.f_etab
        creances = list(Creance.objects.filter(facture=payee, debiteur=Debiteur.ETABLISSEMENT))
        cheque = cheques.saisir_cheque(date=self.h.instant.date(), montant=payee.total,
                                       payeur=None, creances=creances,
                                       numero_cheque="DEMO0001", utilisateur=self.u)
        self.h.le(self.jour(6), heure=11)
        self.remise = cheques.creer_remise([cheque], self.h.instant.date(), self.u)
        smr = self.f_mensuelles[-1]
        cheques.saisir_cheque(date=self.h.instant.date(), montant=smr.total, payeur=None,
                              creances=list(Creance.objects.filter(facture=smr)),
                              numero_cheque="DEMO0002", utilisateur=self.u)

    def releve_de_la_semaine(self) -> None:
        """J-5 : relevé à moitié rapproché (famille et CPAM validés ; un établissement,
        la remise et un virement inconnu restent à traiter)."""
        from apps.facturation.models import Creance, Debiteur
        from apps.paiements import rapprochement

        self.h.le(self.jour(5), heure=9)
        cpam = [Creance.objects.get(acte=a, debiteur=Debiteur.CPAM) for a in (self.a_ald, self.a_tm)]
        montant_cpam = sum((c.montant for c in cpam), Decimal(0))
        a_attendre = self.f_etab[-1]
        famille, virement_cpam, _etab, _remise, _inconnu = self.importer_releve([
            (self.f_tm.total, f"VIR SEPA FAMILLE REF {self.f_tm.reference_paiement}"),
            (montant_cpam, "VIR CPAM DU FICTIF REMBOURSEMENT SOINS"),
            (a_attendre.total, f"VIR RESIDENCE FICTIVE FACTURE {a_attendre.numero}"),
            (self.remise.total, "REMISE CHEQUES DEMONSTRATION"),
            (Decimal("42.00"), "VIR INCONNU SANS REFERENCE"),
        ])
        directes = [p for p in rapprochement.propositions(famille) if p.type == "directe"]
        rapprochement.valider(famille, directes[0] if directes else
                              list(Creance.objects.filter(facture=self.f_tm)), self.u)
        groupees = [p for p in rapprochement.propositions(virement_cpam)
                    if {c.pk for c in p.creances} == {c.pk for c in cpam}]
        rapprochement.valider(virement_cpam, groupees[0] if groupees else cpam, self.u)

    def visite_ssiad(self) -> None:
        from apps.actes.models import Realisation

        self.acte("P23", self.jour(3), "L6", prescripteur="M2", realisation=Realisation.MANQUE)
        # J-2 : l'attestation de droits du patient facturé en totalité arrive ; la bascule
        # vers l'Assurance Maladie (facture annulée) est proposée, en attente de confirmation.
        from apps.facturation import services as facturation
        from apps.facturation.models import DemandeAttestation

        self.h.le(self.jour(2), heure=15)
        facturation.attestation_obtenue(DemandeAttestation.objects.get(acte=self.a_total), self.u)

    def demandes_de_bilan(self) -> None:
        """Demandes de bilan (brief §6.2) : une à planifier, une planifiée dans trois jours
        avec son e-mail d'annonce préparé (à confirmer, rien ne part), une dont le patient
        reste à identifier."""
        from apps.actes import demandes

        idec = self.C["I1"]
        self.h.le(self.jour(4), heure=9)
        demandes.creer_demande(date=self.jour(4), canal="email", motif="Bilan de déglutition",
                               patient=self.P["P5"], demandeur=idec,
                               nomenclature_prevue=self.bilan, utilisateur=self.u)
        self.h.le(self.jour(3), heure=9)
        planifiee = demandes.creer_demande(date=self.jour(3), canal="repondeur",
                                           motif="Bilan de déglutition", patient=self.P["P6"],
                                           demandeur=idec, nomenclature_prevue=self.bilan,
                                           utilisateur=self.u)
        self.h.le(self.jour(1), heure=17)
        visite = demandes.planifier([planifiee], self.T + timedelta(days=3), self.L["L1"],
                                    utilisateur=self.u)
        destinataires = demandes.destinataires_annonce(visite)
        if destinataires:
            demandes.preparer_annonce(visite, destinataires[0].cle, utilisateur=self.u)
        self.h.le(self.jour(2), heure=10)
        demandes.creer_demande(date=self.jour(2), canal="telephone",
                               motif="Bilan de déglutition",
                               nom_patient_libre="Patient à identifier (fictif)",
                               lieu=self.L["L4"], utilisateur=self.u)

    def reprise_du_classeur(self) -> None:
        """Reprise du classeur de suivi FICTIF (annexe F) : factures reprises avec leur
        statut. Les lieux que la reprise crée reçoivent la marque du jeu fictif, pour que
        la base reste reconnue comme fictive.

        # DÉCISION PROVISOIRE : seulement si la démonstration est datée après la date de
        # référence du classeur fictif (ses factures datent de 2026).
        """
        import tempfile

        from apps.facturation import classeur_fictif, reprise
        from apps.referentiels.fictif import MARQUEUR_FICTIF
        from apps.referentiels.models import Lieu

        if self.T < classeur_fictif.REFERENCE:
            return
        self.h.le(self.T, heure=7)
        avant = set(Lieu.objects.values_list("pk", flat=True))
        with tempfile.TemporaryDirectory(prefix="ortho-demo-classeur-") as dossier:
            chemin = Path(dossier) / "classeur-fictif.xlsx"
            classeur_fictif.generer(chemin, graine=self.graine)
            reprise.reprendre(chemin, utilisateur=self.u, aujourd_hui=self.T)
        for lieu in Lieu.objects.exclude(pk__in=avant):
            if MARQUEUR_FICTIF not in lieu.notes:
                lieu.notes = "\n".join(t for t in (lieu.notes, MARQUEUR_FICTIF) if t)
                lieu.save(update_fields=["notes", "modifie_le"])

    def taches_du_jour(self) -> None:
        from apps.ordonnances import demandes
        from apps.socle import entretien, taches

        self.h.le(self.T, heure=8)
        demandes.actions_dues()  # médecin sans réponse : facture totale proposée
        # Une mise en demeure préparée, à valider à part (facture reprise du classeur, à
        # J+75 ou plus) : rien ne part.
        from apps.relances import services as relances

        for due in relances.relances_dues():
            if due.mise_en_demeure:
                try:
                    relances.preparer_mise_en_demeure(due.facture, utilisateur=self.u,
                                                      generer_pdf=self.pdf)
                except relances.ErreurRelance:
                    continue
                break
        taches.ajouter_libre("Commander des fiches-patient vierges (tâche fictive)",
                             self.T + timedelta(days=7), utilisateur=self.u)
        taches.ajouter_libre("Rappeler l'IDEC pour la prochaine visite (tâche fictive)",
                             self.T + timedelta(days=2), utilisateur=self.u)
        # Tâches de la liste « à faire » nées des règles (revue, veille, CPAM, décisions),
        # sans la sauvegarde automatique ni aucun envoi.
        entretien.executer_tout([
            "apps.paiements.cpam.verifier_creances_cpam",
            "apps.relances.services.ouvrir_taches_decision",
            "apps.relances.revue.ouvrir_tache_revue",
            "apps.actes.veille.ouvrir_tache_de_veille",
            "apps.referentiels.coordonnees.verifier_tout",
        ])
