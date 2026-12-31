"""`manage.py assistant_essai_dossier "<dossier>" --sortie "<dossier de sortie>" [--limite N]
[--reel]` : essai de lecture d'ordonnances par le modèle payant (décision D131 du 23/11/2026).

Protocole choisi par l'utilisateur : « Le logiciel lit lui-même, sans rien modifier, les
ordonnances d'un dossier que je désigne, les envoie au modèle payant et écrit le détail dans
un fichier sur ce poste, hors du projet. L'assistant de développement ne voit que des
compteurs. Je relis le fichier. »

- Dossier source en lecture seule stricte : fichiers ouverts en lecture binaire, jamais
  écrits, renommés, déplacés ni copiés dans le projet ou le dossier des données. Aucun objet
  métier n'est créé (ni patient, ni ordonnance, ni document, ni demande de l'assistant).
- Même question que la compétence « Lire l'ordonnance » : `apps.ordonnances.ia.requete_lecture`
  (consigne, schéma, réduction d'image), avec le même réglage « laisser réfléchir » que la
  file de l'assistant (`apps.assistant.services.traiter`).
- Sans `--reel`, rien n'est envoyé : compte des fichiers et estimation du coût.
- À l'écran, dans les journaux techniques et dans le journal d'audit : des COMPTEURS
  seulement. Jamais un nom ou un chemin de fichier du dossier source, ni une valeur lue, ni
  un message d'erreur brut (les erreurs sont ramenées à une catégorie).
- Le détail (chemins relatifs, vignettes, champs lus) va dans un fichier HTML autonome du
  dossier de sortie, pour l'utilisateur seul ; la commande n'en affiche que le chemin.
"""
from __future__ import annotations

import dataclasses
import logging
import math
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.template.loader import render_to_string
from django.utils import timezone

from apps.assistant import images, services
from apps.assistant.models import ParametresIA
from apps.socle import horloge
from apps.socle.journal import tracer
from connecteurs.ia import (
    ErreurIA,
    ErreurIADefinitive,
    IAInjoignable,
    ReponseIAInvalide,
)

logger = logging.getLogger("ortho.assistant.essai_dossier")

COMPETENCE_ESSAI = "assistant.essai_dossier"
LIMITE_DEFAUT = 10
LIMITE_MAX = 500
TAILLE_MAX_LUE = 50 * 1024 * 1024  # au-delà : fichier écarté (« trop lourd »)
ERREURS_RESEAU_DE_SUITE_MAX = 3   # réseau coupé : inutile d'attendre le délai pour chacun
GABARIT = "assistant/essai_dossier.html"
AVERTISSEMENT = ("Ce fichier contient des données de santé réelles : ne le déposez pas dans "
                 "un dossier partagé, supprimez-le après relecture.")

# Dossiers synchronisés sur Internet : un mot de cette liste dans un des dossiers du chemin
# (sans tenir compte des majuscules) suffit à refuser. « drive » couvre Google Drive,
# « Mon Drive », « Drive partagés » et OneDrive. (apps/documents/models.py::_valider_dossier
# ne contrôle que le chemin complet : pas de liste à reprendre.)
MOTS_SYNCHRONISES = ("drive", "dropbox", "icloud", "nextcloud", "owncloud", "pcloud")

# Estimation du coût sans rien envoyer : environ 750 pixels par jeton d'image (règle publiée
# par Anthropic), plus la consigne et le schéma ; réponse typique et réponse la plus longue.
PIXELS_PAR_JETON = 750
JETONS_FIXES_ESTIMES = 700
JETONS_REPONSE_TYPIQUE = 250

LIBELLES_CHAMPS = {
    "date_ordonnance": "Date de l'ordonnance",
    "medecin_nom": "Nom du médecin",
    "medecin_prenom": "Prénom du médecin",
    "rpps": "Numéro RPPS",
    "patient_nom": "Nom du patient",
    "patient_prenom": "Prénom du patient",
    "patient_naissance": "Date de naissance du patient",
    "texte_prescription": "Texte de la prescription",
    "signature_presente": "Signature présente",
    "mention_a_domicile": "Mention « à domicile »",
    "zone_ald": "Zone ALD",
    "lisible": "Photo lisible",
}
LIBELLES_ZONES = {"ald": "partie ALD", "hors_ald": "hors ALD", "pas_de_zone": "pas de zones",
                  "incertain": "incertain"}

# Catégories d'échec (jamais le message de l'erreur).
LU = "lu"
RESEAU = "reseau"
REFUS = "refus"
INVALIDE = "invalide"
AUTRE = "autre"
INTERNE = "interne"
ILLISIBLE = "illisible"
TEXTES_STATUTS = {
    LU: "lu",
    RESEAU: "erreur réseau ou délai dépassé",
    REFUS: "refusé par le modèle ou par le compte",
    INVALIDE: "réponse invalide",
    AUTRE: "autre erreur du modèle",
    INTERNE: "erreur interne du logiciel",
    ILLISIBLE: "fichier impossible à ouvrir",
}


def _virgule(nombre: float, decimales: int = 1) -> str:
    return f"{nombre:.{decimales}f}".replace(".", ",")


def _milliers(nombre: int) -> str:
    return f"{nombre:,}".replace(",", " ")


def _secondes(ms: float) -> str:
    return _virgule(ms / 1000) + " s"


def _cout(entree: int, sortie: int, parametres: ParametresIA) -> Decimal:
    return (Decimal(entree) * (parametres.prix_entree_million or 0)
            + Decimal(sortie) * (parametres.prix_sortie_million or 0)) / Decimal(1_000_000)


def _texte_cout(cout: Decimal) -> str:
    if not cout:
        return "rien"
    if cout < Decimal("0.01"):
        return "presque rien (moins d'un centime de dollar)"
    return f"environ {_virgule(float(cout), 2)} $ (dollars américains)"


# --- Dossiers ---------------------------------------------------------------------------------


def _chemin(valeur: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(valeur)))).resolve(strict=False)


def _dedans(chemin: Path, dossier: Path) -> bool:
    try:
        return chemin == dossier or chemin.is_relative_to(dossier)
    except (TypeError, ValueError):
        return False


def _synchronise(chemin: Path) -> bool:
    return any(mot in partie.casefold() for partie in chemin.parts[1:]
               for mot in MOTS_SYNCHRONISES)


def refus_dossiers(source: Path, sortie: Path) -> list[str]:
    """Raisons de refuser l'essai réel (textes simples, sans aucun chemin)."""
    projet = _chemin(settings.BASE_DIR)
    donnees = _chemin(settings.DATA_DIR)
    raisons = []
    if _dedans(source, projet):
        raisons.append("Le dossier des ordonnances est à l'intérieur du projet du logiciel : "
                       "désignez un dossier à vous, hors du projet.")
    if _dedans(sortie, source):
        raisons.append("Le dossier de sortie est à l'intérieur du dossier des ordonnances : "
                       "rien ne doit être écrit dans ce dossier. Choisissez-en un autre.")
    if _dedans(sortie, projet):
        raisons.append("Le dossier de sortie est à l'intérieur du projet du logiciel : "
                       "choisissez un dossier hors du projet, par exemple sur le bureau.")
    if _dedans(sortie, donnees):
        raisons.append("Le dossier de sortie est à l'intérieur du dossier des données du "
                       "logiciel : choisissez un autre dossier.")
    if _synchronise(sortie):
        raisons.append("Le dossier de sortie semble synchronisé sur Internet (Google Drive, "
                       "OneDrive, Dropbox…) : le fichier produit contiendra des données de "
                       "santé. Choisissez un dossier qui reste sur ce poste.")
    return raisons


def _cle_tri(nom: str) -> tuple[str, str]:
    return nom.casefold(), nom


def parcourir(source: Path):
    """Fichiers du dossier, récursivement, dans un ordre stable (sans tenir compte des
    majuscules) ; rend aussi le nombre de sous-dossiers impossibles à ouvrir."""
    erreurs = []
    fichiers = []
    for racine, dossiers, noms in os.walk(source, onerror=erreurs.append):
        dossiers.sort(key=_cle_tri)
        for nom in sorted(noms, key=_cle_tri):
            fichiers.append(Path(racine) / nom)
    return fichiers, len(erreurs)


def _lire_debut(chemin: Path) -> bytes:
    with open(chemin, "rb") as fichier:  # lecture seule
        return fichier.read(16)


def _lire_tout(chemin: Path) -> bytes:
    with open(chemin, "rb") as fichier:  # lecture seule
        return fichier.read(TAILLE_MAX_LUE + 1)


# --- Résultats --------------------------------------------------------------------------------


@dataclass
class Fiche:
    """Résultat d'un fichier : pour le fichier HTML seulement (jamais à l'écran)."""

    chemin_relatif: str
    statut: str = ""
    donnees: dict | None = None
    duree_ms: int | None = None
    vignette: str = ""
    envoye: bool = False
    jetons_entree: int = 0
    jetons_sortie: int = 0


@dataclass
class Bilan:
    vus: int = 0
    images: int = 0
    pas_image: int = 0
    pdf: int = 0
    trop_lourds: int = 0
    au_dela: int = 0
    dossiers_illisibles: int = 0
    fiches: list[Fiche] = field(default_factory=list)
    ecartes: list[tuple[str, str]] = field(default_factory=list)  # (chemin relatif, raison)
    interrompu: bool = False
    arret_reseau: bool = False

    @property
    def envoyees(self) -> list[Fiche]:
        return [f for f in self.fiches if f.envoye]

    @property
    def lues(self) -> list[Fiche]:
        return [f for f in self.fiches if f.statut == LU]


def _jetons(source, nom: str) -> int:
    valeur = getattr(source, nom, None)
    return valeur if isinstance(valeur, int) and not isinstance(valeur, bool) \
        and valeur >= 0 else 0


def categorie(exc: BaseException) -> str:
    if isinstance(exc, IAInjoignable):
        return RESEAU
    if isinstance(exc, ErreurIADefinitive):
        return REFUS
    if isinstance(exc, ReponseIAInvalide):
        return INVALIDE
    if isinstance(exc, ErreurIA):
        return AUTRE
    return INTERNE


def _rempli(valeur) -> bool:
    return isinstance(valeur, str) and bool(valeur.strip())


def _schema():
    from apps.ordonnances import ia

    return ia.SCHEMA["properties"]


def lignes_champs(lues: list[Fiche]) -> list[str]:
    """Pour chaque champ du schéma : sur combien de lectures il a été trouvé ou laissé
    vide. Des nombres seulement."""
    from apps.ordonnances import ia

    total = len(lues)
    lignes = []
    for nom, definition in _schema().items():
        libelle = LIBELLES_CHAMPS.get(nom, nom)
        valeurs = [(f.donnees or {}).get(nom) for f in lues]
        if "enum" in definition:
            comptes = Counter(v for v in valeurs if isinstance(v, str))
            detail = ", ".join(f"{LIBELLES_ZONES.get(code, code)} {comptes.get(code, 0)}"
                               for code in definition["enum"])
            vides = total - sum(comptes.values())
            lignes.append(f"{libelle} : {detail}" + (f", vide {vides}" if vides else "")
                          + f" (sur {total})")
        elif definition.get("type") == "boolean":
            oui = sum(1 for v in valeurs if v is True)
            non = sum(1 for v in valeurs if v is False)
            lignes.append(f"{libelle} : oui {oui} sur {total}, non {non}"
                          + (f", vide {total - oui - non}" if total - oui - non else ""))
        else:
            trouves = sum(1 for v in valeurs if _rempli(v))
            ligne = f"{libelle} : trouvé {trouves} sur {total}, vide {total - trouves}"
            if nom in ("date_ordonnance", "patient_naissance"):
                comprises = sum(1 for v in valeurs if ia.lire_date(v) is not None)
                ligne += f" (date comprise par le logiciel : {comprises})"
            elif nom == "rpps":
                bons = sum(1 for v in valeurs if ia.lire_rpps(v) is not None)
                ligne += f" (numéro à 11 chiffres : {bons})"
            lignes.append(ligne)
    return lignes


def lignes_compteurs(bilan: Bilan, parametres: ParametresIA, limite: int) -> list[str]:
    """Les compteurs, à l'écran et en tête du fichier : des nombres, jamais un nom."""
    envoyees = bilan.envoyees
    statuts = Counter(f.statut for f in bilan.fiches)
    lignes = [
        f"Fichiers vus : {bilan.vus}",
        f"  Photos (PNG, JPEG, WebP) : {bilan.images}",
        f"  Non lus (pas une image) : {bilan.pas_image}, dont PDF : {bilan.pdf}",
    ]
    if bilan.trop_lourds:
        lignes.append(f"  Non lus (plus de {TAILLE_MAX_LUE // (1024 * 1024)} Mo) : "
                      f"{bilan.trop_lourds}")
    lignes.append(f"  Photos au-delà de la limite (--limite {limite}) : {bilan.au_dela}")
    if bilan.dossiers_illisibles:
        lignes.append(f"  Sous-dossiers impossibles à ouvrir : {bilan.dossiers_illisibles}")
    lignes += [
        f"Envoyés au modèle payant : {len(envoyees)}",
        f"  Lus avec succès : {statuts[LU]}",
        f"  Refusés par le modèle ou par le compte : {statuts[REFUS]}",
        f"  Réponses invalides : {statuts[INVALIDE]}",
        f"  Erreurs réseau ou délai dépassé : {statuts[RESEAU]}",
        f"  Autres erreurs : {statuts[AUTRE] + statuts[INTERNE]}",
        f"Fichiers impossibles à ouvrir : {statuts[ILLISIBLE]}",
    ]
    durees = [f.duree_ms for f in envoyees if f.duree_ms is not None]
    if durees:
        lignes.append(f"Durée par fichier : moyenne {_secondes(sum(durees) / len(durees))}, "
                      f"au plus {_secondes(max(durees))}")
    entree = sum(f.jetons_entree for f in bilan.fiches)
    sortie = sum(f.jetons_sortie for f in bilan.fiches)
    lignes.append(f"Jetons lus : {_milliers(entree)} ; jetons écrits : {_milliers(sortie)}")
    lignes.append(f"Coût estimé : {_texte_cout(_cout(entree, sortie, parametres))}")
    if bilan.lues:
        lignes.append(f"Champs trouvés (sur {len(bilan.lues)} lecture(s) réussie(s)) :")
        lignes += ["  " + ligne for ligne in lignes_champs(bilan.lues)]
    if bilan.arret_reseau:
        lignes.append(f"Essai arrêté après {ERREURS_RESEAU_DE_SUITE_MAX} erreurs réseau de "
                      "suite : vérifiez la connexion à Internet.")
    if bilan.interrompu:
        lignes.append("Essai interrompu (Ctrl+C) : le fichier contient ce qui a été lu.")
    if envoyees and statuts[REFUS] == len(envoyees):
        lignes.append("Tout a été refusé : vérifiez la clé et le nom du modèle (écran Plus → "
                      "Assistant), puis lancez « manage.py assistant_essai_payant --reel » "
                      "pour un diagnostic sans aucune donnée.")
    return lignes


# --- Fichier HTML -----------------------------------------------------------------------------


def _affiche(nom: str, valeur) -> str:
    if valeur is True:
        return "oui"
    if valeur is False:
        return "non"
    if valeur is None or (isinstance(valeur, str) and not valeur.strip()):
        return ""
    if nom == "zone_ald":
        return LIBELLES_ZONES.get(valeur, str(valeur))
    return str(valeur)


def _lignes_fichier(bilan: Bilan) -> list[dict]:
    lignes = []
    for numero, fiche in enumerate(bilan.fiches, start=1):
        champs = []
        if fiche.statut == LU:
            for nom in _schema():
                valeur = _affiche(nom, (fiche.donnees or {}).get(nom))
                champs.append({"nom": nom, "libelle": LIBELLES_CHAMPS.get(nom, nom),
                               "valeur": valeur})
        lignes.append({
            "numero": numero, "chemin": fiche.chemin_relatif, "vignette": fiche.vignette,
            "statut": TEXTES_STATUTS.get(fiche.statut, fiche.statut), "lu": fiche.statut == LU,
            "duree": _secondes(fiche.duree_ms) if fiche.duree_ms is not None else "",
            "champs": champs,
        })
    return lignes


def ecrire_fichier(dossier: Path, bilan: Bilan, compteurs: list[str], modele: str) -> Path:
    """Écrit le fichier HTML autonome (jamais par-dessus un fichier existant)."""
    local = timezone.localtime(horloge.maintenant())
    contenu = render_to_string(GABARIT, {
        "avertissement": AVERTISSEMENT, "date": f"{local:%d/%m/%Y à %H:%M}",
        "modele": modele, "compteurs": compteurs, "lignes": _lignes_fichier(bilan),
        "ecartes": bilan.ecartes,
    })
    base = f"essai-ordonnances-{local:%Y%m%d-%H%M%S}"
    for rang in range(1, 100):
        chemin = dossier / (f"{base}.html" if rang == 1 else f"{base}-{rang}.html")
        try:
            with open(chemin, "x", encoding="utf-8", newline="\n") as fichier:
                fichier.write(contenu)
            return chemin
        except FileExistsError:
            continue
    raise CommandError("Impossible de nommer le fichier de sortie : videz le dossier de "
                       "sortie et recommencez.")


# --- Estimation sans envoi --------------------------------------------------------------------


def jetons_image_estimes(contenu: bytes, type_mime: str) -> int:
    from apps.ordonnances import ia

    taille = images.dimensions(contenu, type_mime)
    largeur, hauteur = (images.taille_cible(*taille, ia.COTE_IMAGE) if taille
                        else (ia.COTE_IMAGE, ia.COTE_IMAGE))
    return math.ceil(largeur * hauteur / PIXELS_PAR_JETON)


# --- Commande ---------------------------------------------------------------------------------


class Command(BaseCommand):
    help = ("Essai de lecture d'ordonnances par le modèle payant, sur un dossier que vous "
            "désignez : rien n'y est modifié ; le détail va dans un fichier du dossier de "
            "sortie, l'écran ne montre que des compteurs. Sans --reel, rien n'est envoyé.")

    def add_arguments(self, parser):
        parser.add_argument("dossier", help="Dossier des ordonnances à lire (lecture seule).")
        parser.add_argument("--sortie", required=True,
                            help="Dossier où écrire le fichier de résultats (hors du projet, "
                                 "hors d'un dossier synchronisé).")
        parser.add_argument("--limite", type=int, default=LIMITE_DEFAUT,
                            help=f"Nombre de photos envoyées au plus (défaut "
                                 f"{LIMITE_DEFAUT}).")
        parser.add_argument("--reel", action="store_true",
                            help="Faire vraiment l'essai (appels payants).")

    def handle(self, *args, dossier, sortie, limite=LIMITE_DEFAUT, reel=False, **options):
        ecrire = self.stdout.write
        if not 1 <= limite <= LIMITE_MAX:
            raise CommandError(f"--limite doit être entre 1 et {LIMITE_MAX}.")
        source = _chemin(dossier)
        dossier_sortie = _chemin(sortie)
        if not source.is_dir():
            raise CommandError("Le dossier des ordonnances est introuvable (ou n'est pas un "
                               "dossier).")
        raisons = refus_dossiers(source, dossier_sortie)
        if raisons and (reel or _dedans(source, _chemin(settings.BASE_DIR))):
            # Dossier source dans le projet : refusé même sans --reel (rien n'y est lu).
            raise CommandError("Essai refusé. " + " ".join(raisons))
        if reel and dossier_sortie.exists() and not dossier_sortie.is_dir():
            raise CommandError("Le dossier de sortie indiqué est un fichier : indiquez un "
                               "dossier.")
        # Lecture sans écriture : la commande ne crée ni ne modifie aucun réglage.
        parametres = (ParametresIA.objects.filter(pk=ParametresIA.PK_UNIQUE).first()
                      or ParametresIA())
        etat = services.etat_payant(parametres)
        ecrire("Essai de lecture d'ordonnances par le modèle payant")
        ecrire(f"Modèle payant : {etat.modele or '(aucun)'}")

        bilan = Bilan()
        fichiers, bilan.dossiers_illisibles = parcourir(source)
        selection = self._trier(source, fichiers, bilan, limite)

        if not reel:
            self._estimer(bilan, selection, parametres, raisons, etat)
            return

        client = self._client(parametres, etat)
        dossier_sortie.mkdir(parents=True, exist_ok=True)
        try:
            self._lire_tout(client, source, selection, bilan, parametres)
        finally:
            compteurs = lignes_compteurs(bilan, parametres, limite)
            try:
                chemin = ecrire_fichier(dossier_sortie, bilan, compteurs, etat.modele)
            except OSError:
                raise CommandError("Impossible d'écrire le fichier dans le dossier de "
                                   "sortie : vérifiez qu'il existe et qu'on peut y "
                                   "écrire.") from None
            tracer("ia_essai_dossier", fichiers=len(bilan.envoyees), lus=len(bilan.lues),
                   interrompu=bilan.interrompu)
            logger.info("assistant essai dossier : %d fichier(s) envoyé(s), %d lu(s)",
                        len(bilan.envoyees), len(bilan.lues))
            for ligne in compteurs:
                ecrire(ligne)
            ecrire(f"Détail à relire : {chemin}")
            ecrire(AVERTISSEMENT)

    # --- étapes ---

    def _trier(self, source: Path, fichiers: list[Path], bilan: Bilan,
               limite: int) -> list[tuple[Path, str, str]]:
        """Classe chaque fichier (photo ou non) ; rend les photos retenues :
        (chemin, chemin relatif, type MIME)."""
        from apps.ordonnances import ia

        selection = []
        for chemin in fichiers:
            bilan.vus += 1
            relatif = chemin.relative_to(source).as_posix()
            try:
                debut = _lire_debut(chemin)
                taille = chemin.stat().st_size
            except OSError:
                bilan.fiches.append(Fiche(relatif, statut=ILLISIBLE))
                continue
            type_mime = ia.type_image_des_octets(debut)
            if type_mime is None:
                bilan.pas_image += 1
                est_pdf = debut.startswith(b"%PDF-")
                bilan.pdf += int(est_pdf)
                bilan.ecartes.append((relatif, "PDF : pas une image" if est_pdf
                                      else "pas une image"))
                continue
            bilan.images += 1
            if taille > TAILLE_MAX_LUE:
                bilan.trop_lourds += 1
                bilan.ecartes.append((relatif, "trop lourd"))
                continue
            if len(selection) >= limite:
                bilan.au_dela += 1
                bilan.ecartes.append((relatif, "au-delà de la limite"))
                continue
            selection.append((chemin, relatif, type_mime))
        return selection

    def _estimer(self, bilan: Bilan, selection, parametres: ParametresIA, raisons: list[str],
                 etat) -> None:
        from apps.ordonnances import ia

        ecrire = self.stdout.write
        entree = 0
        for chemin, _relatif, type_mime in selection:
            try:
                contenu = _lire_tout(chemin)
            except OSError:
                contenu = b""
            entree += jetons_image_estimes(contenu, type_mime) + JETONS_FIXES_ESTIMES
        n = len(selection)
        maxi = ia.MAX_JETONS + (services.RESERVE_RAISONNEMENT if parametres.raisonnement else 0)
        ecrire(f"Fichiers vus : {bilan.vus}")
        ecrire(f"  Photos (PNG, JPEG, WebP) : {bilan.images}")
        ecrire(f"  Non lus (pas une image) : {bilan.pas_image}, dont PDF : {bilan.pdf}")
        if bilan.trop_lourds:
            ecrire(f"  Non lus (plus de {TAILLE_MAX_LUE // (1024 * 1024)} Mo) : "
                   f"{bilan.trop_lourds}")
        ecrire(f"  Photos au-delà de la limite : {bilan.au_dela}")
        if bilan.dossiers_illisibles:
            ecrire(f"  Sous-dossiers impossibles à ouvrir : {bilan.dossiers_illisibles}")
        illisibles = sum(1 for f in bilan.fiches if f.statut == ILLISIBLE)
        if illisibles:
            ecrire(f"Fichiers impossibles à ouvrir : {illisibles}")
        ecrire(f"Seraient envoyés au modèle payant : {n}")
        ecrire("Coût estimé : " + _texte_cout(_cout(entree, n * JETONS_REPONSE_TYPIQUE,
                                                    parametres))
               + " ; au plus " + _texte_cout(_cout(entree, n * maxi, parametres))
               + " (d'après les prix réglés sur l'écran Assistant).")
        ecrire("Modèle payant : " + ("prêt." if etat.pret else etat.raison))
        for raison in raisons:
            ecrire("Attention, avec --reel l'essai serait refusé : " + raison)
        ecrire("Rien n'a été envoyé. Ajoutez --reel pour faire l'essai (appels payants).")

    def _client(self, parametres: ParametresIA, etat):
        if services._client_impose is not None:  # tests : apps.assistant.essais
            return services._client_impose
        if getattr(settings, "ASSISTANT_CLIENT_REEL_INTERDIT", False):
            raise CommandError("Essai réel interdit par les réglages (tests).")
        if not etat.pret:
            raise CommandError(etat.raison)
        try:
            return services.client_payant(parametres)
        except ErreurIA as exc:  # messages fixes du logiciel (bibliothèque, clé absente)
            raise CommandError(str(exc)) from None

    def _requete(self, contenu: bytes, type_mime: str, parametres: ParametresIA):
        """La question de la compétence « Lire l'ordonnance », avec le réglage « laisser
        réfléchir » appliqué comme dans la file de l'assistant (services.traiter)."""
        from apps.ordonnances import ia

        requete = ia.requete_lecture(contenu, type_mime)
        raisonnement = requete.raisonnement or parametres.raisonnement
        return dataclasses.replace(
            requete, competence=COMPETENCE_ESSAI, raisonnement=raisonnement,
            max_jetons=requete.max_jetons + (services.RESERVE_RAISONNEMENT
                                             if raisonnement and not requete.raisonnement
                                             else 0))

    def _lire_tout(self, client, source: Path, selection, bilan: Bilan,
                   parametres: ParametresIA) -> None:
        reseau_de_suite = 0
        try:
            for chemin, relatif, type_mime in selection:
                fiche = self._lire_un(client, chemin, relatif, type_mime, parametres)
                bilan.fiches.append(fiche)
                reseau_de_suite = reseau_de_suite + 1 if fiche.statut == RESEAU else 0
                if reseau_de_suite >= ERREURS_RESEAU_DE_SUITE_MAX:
                    bilan.arret_reseau = True
                    break
        except KeyboardInterrupt:
            bilan.interrompu = True

    def _lire_un(self, client, chemin: Path, relatif: str, type_mime: str,
                 parametres: ParametresIA) -> Fiche:
        fiche = Fiche(relatif)
        try:
            contenu = _lire_tout(chemin)
        except OSError:
            fiche.statut = ILLISIBLE
            return fiche
        if len(contenu) > TAILLE_MAX_LUE:
            fiche.statut = ILLISIBLE
            return fiche
        try:
            requete = self._requete(contenu, type_mime, parametres)
            fiche.vignette = requete.images[0].url_de_donnees()
        except Exception:  # jamais le message (il pourrait citer le fichier)
            fiche.statut = INTERNE
            return fiche
        fiche.envoye = True
        debut = time.monotonic()
        try:
            reponse = client.completer(requete)
        except ErreurIA as exc:
            fiche.duree_ms = int((time.monotonic() - debut) * 1000)
            services.noter_consommation(None, exc, False, competence=COMPETENCE_ESSAI)
            fiche.jetons_entree = _jetons(exc, "jetons_entree")
            fiche.jetons_sortie = _jetons(exc, "jetons_sortie")
            fiche.statut = categorie(exc)
            return fiche
        except Exception as exc:
            fiche.duree_ms = int((time.monotonic() - debut) * 1000)
            fiche.statut = categorie(exc)
            return fiche
        fiche.duree_ms = int((time.monotonic() - debut) * 1000)
        services.noter_consommation(None, reponse, True, competence=COMPETENCE_ESSAI)
        fiche.jetons_entree = _jetons(reponse, "jetons_entree")
        fiche.jetons_sortie = _jetons(reponse, "jetons_sortie")
        if isinstance(reponse.donnees, dict):
            fiche.statut, fiche.donnees = LU, reponse.donnees
        else:
            fiche.statut = INVALIDE
        return fiche
