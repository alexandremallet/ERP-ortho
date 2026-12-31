"""Fiche-patient déglutition (brief §6.9, annexe C ; décision D106 du 22/11/2026).

Une page A4 laissée aux aidants et aux soignants, lisible en dix secondes devant un
plateau-repas. Depuis la décision D106, on n'imprime QUE les consignes retenues dans les
« stratégies d'adaptation » du bilan : une rubrique sans consigne n'apparaît pas, rien
n'est entouré.

- ``RUBRIQUES_FICHE`` : les douze rubriques de l'annexe C et leurs consignes (une carte
  par rubrique sur la page) ;
- ``GROUPES_FICHE`` : l'ordre de lecture de la page (installation, assiette, verre,
  médicaments, pendant et après le repas) ;
- ``correspondances(version)`` : (rubrique du bilan, choix) → consigne de la fiche ;
- ``pictogrammes_retenus(bilan)`` : les codes des consignes imprimées ;
- ``contexte(bilan)`` / ``html(bilan)`` : la page prête pour Chrome sans interface.

Pictogrammes : un jeu original, dessiné pour le logiciel, dans
``static/bilans/pictos/<code>.svg``. Une image déposée par l'orthophoniste dans le
dossier ``pictos`` du dossier des données (même nom, SVG ou PNG) remplace le dessin. Une
consigne sans image s'imprime en texte seul.

Mise en page : choisie ici, sans navigateur, par une estimation prudente de la hauteur
des cartes (``choisir_gabarit``) : peu de consignes → grandes cartes ; beaucoup → grille
plus serrée, jamais de texte sous 12 points. Toujours une seule page.
"""
from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string

from . import schema as sch

logger = logging.getLogger("ortho.bilans")

GABARIT = "bilans/pdf/fiche_patient.html"


@dataclass(frozen=True)
class Pictogramme:
    code: str
    libelle: str


@dataclass(frozen=True)
class RubriqueFiche:
    code: str
    libelle: str
    pictogrammes: tuple[Pictogramme, ...]


def _p(*paires: tuple[str, str]) -> tuple[Pictogramme, ...]:
    return tuple(Pictogramme(code, libelle) for code, libelle in paires)


# Libellés des consignes : exactement ceux des stratégies d'adaptation du bilan (vérifié
# par les tests) ; la fiche n'invente aucun texte de soin.
RUBRIQUES_FICHE: tuple[RubriqueFiche, ...] = (
    # DÉCISION PROVISOIRE : « trois niveaux de texture, libellés à fournir ».
    RubriqueFiche("texture", "Texture", _p(
        ("texture_normale", "Texture normale"),
        ("texture_hachee", "Texture hachée"),
        ("texture_mixee", "Texture mixée"),
    )),
    RubriqueFiche("aliments_a_eviter", "Aliments à éviter", _p(
        ("dispersibles", "Dispersibles sans sauce nappante"),
        ("doubles_textures", "Doubles textures"),
        ("friables", "Aliments friables"),
    )),
    RubriqueFiche("aides_repas", "Aides spécifiques au repas", _p(
        ("petite_cuillere", "Petite cuillère"),
        ("couverts_ergonomiques", "Couverts ergonomiques"),
        ("tour_assiette", "Tour d'assiette"),
    )),
    RubriqueFiche("potage", "Potage", _p(
        ("potage_normal", "Normal"),
        ("potage_epaissi", "Épaissi"),
        ("potage_verre_paille", "Au verre à paille avec couvercle"),
    )),
    RubriqueFiche("commentaires_specifiques", "Commentaires spécifiques", _p(
        ("tousser_apres_boire", "Faire tousser volontairement après avoir bu"),
        ("hygiene_buccale", "Hygiène intra-buccale quotidienne stricte"),
        ("frazier", "Frazier Water Protocol"),
    )),
    RubriqueFiche("autonomie", "Autonomie", _p(
        ("en_autonomie", "En autonomie"),
        ("sous_surveillance", "Sous surveillance"),
    )),
    RubriqueFiche("hydratation", "Hydratation", _p(
        ("eau_plate", "Eau plate"),
        ("eau_gazeuse", "Eau gazeuse"),
        ("eau_gelifiee", "Eau gélifiée"),
        ("liquides_epaissis", "Tout liquide à épaissir"),
    )),
    RubriqueFiche("aides_boisson", "Aides spécifiques à la boisson", _p(
        ("paille_coudee", "Paille coudée"),
        ("verre_couvercle_paille", "Verre avec couvercle et paille coudée intégrée"),
        ("verre_echancrure", "Verre à échancrure nasale"),
        ("verre_canard", "Verre canard"),
    )),
    RubriqueFiche("medicaments", "Médicaments", _p(
        ("medicaments_ecrases", "Écrasés ou pilés"),
        ("medicaments_entiers", "Entiers"),
        ("medicaments_secables", "Sécables ou coupés"),
        ("medicaments_un_par_un", "Un par un dans la compote à la petite cuillère"),
    )),
    RubriqueFiche("pain", "Pain", _p(
        ("pain_normal", "Normal ou baguette"),
        ("pain_de_mie", "Pain de mie"),
        ("pas_de_pain", "Pas de pain"),
        ("pain_petits_morceaux", "Coupé en petits morceaux"),
    )),
    RubriqueFiche("plaisir_alimentaire", "Plaisir alimentaire", _p(
        ("demi_tasse_cafe", "Demi-tasse de café ou autre boisson appréciée"),
        ("petits_morceaux_mous", "Petits morceaux mous"),
    )),
    RubriqueFiche("posture", "Posture", _p(
        ("tete_flechie", "Tête fléchie"),
        ("dos_droit", "Dos droit à 90°"),
        ("tetiere", "Têtière et tête droite"),
    )),
)

TOUS_LES_PICTOGRAMMES: frozenset[str] = frozenset(
    p.code for r in RUBRIQUES_FICHE for p in r.pictogrammes
)
_RUBRIQUES_PAR_CODE = {r.code: r for r in RUBRIQUES_FICHE}

# Consignes « à ne pas faire » : traitement visuel distinct (dessin barré, liseré en
# tirets, mention « À éviter »), lisible aussi en noir et blanc.
A_EVITER: frozenset[str] = frozenset({"dispersibles", "doubles_textures", "friables",
                                      "pas_de_pain"})


@dataclass(frozen=True)
class GroupeFiche:
    code: str
    libelle: str
    rubriques: tuple[str, ...]


# Ordre de lecture de la page : on installe la personne, on sert l'assiette et le verre,
# on donne les médicaments, puis ce qui vaut pendant et après le repas.
GROUPES_FICHE: tuple[GroupeFiche, ...] = (
    GroupeFiche("installation", "Installation", ("posture",)),
    GroupeFiche("assiette", "Dans l'assiette",
                ("texture", "pain", "potage", "aliments_a_eviter", "aides_repas")),
    GroupeFiche("verre", "Dans le verre", ("hydratation", "aides_boisson")),
    GroupeFiche("medicaments", "Médicaments", ("medicaments",)),
    GroupeFiche("pendant_apres", "Pendant et après le repas",
                ("autonomie", "commentaires_specifiques", "plaisir_alimentaire")),
)

BLOC_STRATEGIES = "strategies"


# --- Correspondance avec les stratégies d'adaptation du bilan ---------------------------


def correspondances(version: int) -> dict[tuple[str, str], str]:
    """(rubrique des stratégies d'adaptation, choix) → consigne de la fiche, pour une
    version du schéma. « Choix alignés sur la fiche-patient » (annexe B) : un choix des
    stratégies porte le code de sa consigne ; toutes les versions connues l'observent
    (vérifié par les tests), y compris celles créées après cette table."""
    schema = sch.schema(version)
    bloc = next(b for b in schema.blocs if b.code == BLOC_STRATEGIES)
    return {(r.code, c.code): c.code
            for r in bloc.rubriques for c in r.choix if c.code in TOUS_LES_PICTOGRAMMES}


def pictogrammes_des_donnees(donnees: dict, version: int) -> set[str]:
    """Codes des consignes retenues dans des rubriques de bilan (dictionnaire du JSON)."""
    schema = sch.schema(version)
    retenus = set()
    for (code_rubrique, code_choix), picto in correspondances(version).items():
        valeur = (donnees or {}).get(code_rubrique)
        if code_choix in sch.choix_retenus(schema.rubrique(code_rubrique), valeur):
            retenus.add(picto)
    return retenus


def _deglutition(bilan):
    from .models import Bilan, BilanDeglutition

    if isinstance(bilan, Bilan) and bilan.pk is not None:
        return BilanDeglutition.objects.get(bilan_id=bilan.pk)
    return bilan


def pictogrammes_retenus(bilan) -> set[str]:
    """Codes des consignes imprimées pour ce bilan (``Bilan`` ou ``BilanDeglutition``),
    lus en base pour un ``Bilan`` enregistré."""
    deglutition = _deglutition(bilan)
    return pictogrammes_des_donnees(deglutition.donnees, deglutition.version_schema)


# Titre des précisions libres de l'orthophoniste, quand le nom de la rubrique du bilan
# n'est pas parlant pour un aidant.
TITRES_PRECISIONS = {
    "potages": "Potage",
    "autres_boissons": "Aides à la boisson",
    "postures": "Posture",
    "manoeuvres": "Commentaires spécifiques",
    "autres_strategies": "Autres consignes",
}


def precisions_des_donnees(donnees: dict, version: int) -> list[dict]:
    """Commentaires libres des stratégies d'adaptation, dans l'ordre du bilan, imprimés
    tels quels (aucune autre rubrique du bilan n'est lue : pas de donnée clinique)."""
    schema = sch.schema(version)
    bloc = next(b for b in schema.blocs if b.code == BLOC_STRATEGIES)
    precisions = []
    for rubrique in bloc.rubriques:
        valeur = (donnees or {}).get(rubrique.code)
        texte = valeur.get("commentaire") if isinstance(valeur, dict) else None
        if isinstance(texte, str) and texte.strip():
            precisions.append({"titre": TITRES_PRECISIONS.get(rubrique.code, rubrique.libelle),
                               "texte": texte.strip()})
    return precisions


# --- Images des pictogrammes -------------------------------------------------------------

EXTENSIONS = (("svg", "image/svg+xml"), ("png", "image/png"))
TAILLE_MAX_IMAGE = 2 * 1024 * 1024
DOSSIER_PERSONNEL = "pictos"
PERSONNELLE = "personnelle"
LOGICIEL = "logiciel"


def dossier_pictos_personnels() -> Path:
    """Dossier où l'orthophoniste dépose ses propres images (dans le dossier des données,
    donc dans la sauvegarde ; jamais dans le logiciel)."""
    return Path(settings.DATA_DIR) / DOSSIER_PERSONNEL


def _image_valide(contenu: bytes, extension: str) -> bool:
    if not contenu or len(contenu) > TAILLE_MAX_IMAGE:
        return False
    if extension == "png":
        return contenu.startswith(b"\x89PNG\r\n\x1a\n")
    return b"<svg" in contenu[:4096].lower()


def _data_uri(chemin: Path, extension: str, type_mime: str) -> str:
    try:
        contenu = chemin.read_bytes()
    except OSError:
        return ""
    if not _image_valide(contenu, extension):
        # Journal technique : le code de la consigne seulement.
        logger.warning("Image de pictogramme ignorée (format ou taille) : %s.%s",
                       chemin.stem, extension)
        return ""
    return f"data:{type_mime};base64,{base64.b64encode(contenu).decode('ascii')}"


def image_pictogramme(code: str) -> tuple[str, str]:
    """(``data:`` de l'image, origine) d'une consigne : l'image personnelle d'abord, puis
    le dessin du logiciel ; ``("", "")`` si aucune (carte texte)."""
    if code not in TOUS_LES_PICTOGRAMMES:
        return "", ""
    dossier = dossier_pictos_personnels()
    for extension, type_mime in EXTENSIONS:
        chemin = dossier / f"{code}.{extension}"
        if chemin.is_file():
            uri = _data_uri(chemin, extension, type_mime)
            if uri:
                return uri, PERSONNELLE
    for extension, type_mime in EXTENSIONS:
        trouve = finders.find(f"bilans/pictos/{code}.{extension}")
        if trouve:
            uri = _data_uri(Path(trouve), extension, type_mime)
            if uri:
                return uri, LOGICIEL
    return "", ""


# --- Cartes et groupes -------------------------------------------------------------------


def groupes_imprimes(retenus: set[str]) -> list[dict]:
    """Groupes de la page, chacun avec ses cartes ; seules les consignes retenues y
    figurent, une rubrique sans consigne n'a pas de carte, un groupe vide disparaît."""
    groupes = []
    for groupe in GROUPES_FICHE:
        cartes = []
        for code_rubrique in groupe.rubriques:
            rubrique = _RUBRIQUES_PAR_CODE[code_rubrique]
            consignes = []
            for p in rubrique.pictogrammes:
                if p.code not in retenus:
                    continue
                image, origine = image_pictogramme(p.code)
                consignes.append({"code": p.code, "libelle": p.libelle, "image": image,
                                  "origine": origine, "a_eviter": p.code in A_EVITER})
            if consignes:
                cartes.append({
                    "code": rubrique.code,
                    "libelle": rubrique.libelle,
                    # Nom de la carte inutile quand il répète celui du groupe.
                    "titre_visible": rubrique.libelle != groupe.libelle,
                    "consignes": consignes,
                    "a_eviter": (rubrique.code == "aliments_a_eviter"
                                 or all(c["a_eviter"] for c in consignes)),
                })
        if cartes:
            groupes.append({"code": groupe.code, "libelle": groupe.libelle,
                            "cartes": cartes, "premiere": cartes[0], "suite": cartes[1:]})
    return groupes


# --- Mise en page --------------------------------------------------------------------------

# Page A4 : 297 mm moins les marges sûres d'une imprimante de bureau (12 mm), l'en-tête et
# le pied ; largeur utile 186 mm. Les cotes ci-dessous reprennent celles du gabarit HTML.
MARGE_MM = 12
LARGEUR_MM = 210 - 2 * MARGE_MM
HAUTEUR_MM = 297 - 2 * MARGE_MM
ENTETE_MM = 27   # une ligne pour le nom ; voir hauteur_entete
PIED_MM = 5.5
TEXTE_MIN_PT = 12
PT_MM = 0.3528
# Largeur moyenne d'un caractère, en fraction de la taille de police (Segoe UI, arrondie
# vers le haut : l'estimation doit rester prudente).
CHASSE_GRAS = 0.56
CHASSE = 0.53
ECART_COLONNES_MM = 5
ECART_CARTES_MM = 3.5
TITRE_GROUPE_MM = 8.2  # une ligne (13 pt, capitales espacées) et sa marge
CHASSE_CAPITALES = 0.74
MARGE_CARTE_MM = 3.2   # intérieur de la carte
BORDURE_CARTE_MM = 0.8
LISERE_MM = 2


@dataclass(frozen=True)
class Gabarit:
    nom: str
    colonnes: int
    picto_mm: float        # carte à une consigne : dessin à gauche
    texte_pt: float
    picto_multi_mm: float  # carte à plusieurs consignes : dessins côte à côte
    texte_multi_pt: float
    # Consignes d'une carte multiple en lignes (dessin à gauche du texte) plutôt que
    # côte à côte : grilles serrées.
    en_lignes: bool = False
    # Espacements réduits (dernier recours, toutes les consignes cochées).
    resserre: bool = False

    @property
    def largeur_carte(self) -> float:
        return (LARGEUR_MM - (self.colonnes - 1) * ECART_COLONNES_MM) / self.colonnes

    @property
    def marge_carte(self) -> float:
        return 2 if self.resserre else MARGE_CARTE_MM

    @property
    def ecart_cartes(self) -> float:
        return 2.5 if self.resserre else ECART_CARTES_MM

    @property
    def unite_min(self) -> float:
        return max(self.picto_multi_mm + 8, 30)


# Du plus confortable au plus serré : le premier qui tient est retenu.
GABARITS: tuple[Gabarit, ...] = (
    Gabarit("tres-grand", 1, 46, 30, 38, 22),
    Gabarit("grand", 1, 36, 24, 30, 18),
    Gabarit("moyen", 2, 28, 18, 24, 15),
    Gabarit("compact", 2, 21, 15, 18, 13),
    Gabarit("lignes", 2, 18, 15, 16, 14, en_lignes=True),
    Gabarit("lignes-serrees", 2, 14, 13, 13, 12.5, en_lignes=True),
    Gabarit("serre", 3, 15, 13, 14, 12.5, en_lignes=True),
    Gabarit("tres-serre", 3, 12, 12, 11, 12, en_lignes=True),
    Gabarit("liste", 3, 10, 12, 9.5, 12, en_lignes=True, resserre=True),
)
assert all(min(g.texte_pt, g.texte_multi_pt) >= TEXTE_MIN_PT for g in GABARITS)


def _lignes(texte: str, largeur_mm: float, taille_pt: float, chasse: float = CHASSE_GRAS
            ) -> int:
    """Nombre de lignes d'un texte coupé aux espaces (estimation prudente)."""
    par_ligne = max(1, int(largeur_mm / (taille_pt * PT_MM * chasse)))
    lignes, courante = 1, 0
    for mot in texte.split():
        if courante and courante + 1 + len(mot) > par_ligne:
            lignes += 1
            courante = len(mot)
        else:
            courante += len(mot) + (1 if courante else 0)
        while courante > par_ligne:  # mot plus long que la ligne
            lignes += 1
            courante -= par_ligne
    return lignes


def _ligne(taille_pt: float, interligne: float = 1.18) -> float:
    return taille_pt * PT_MM * interligne


def _titre_carte(carte: dict, largeur: float) -> float:
    if not (carte["titre_visible"] or carte["a_eviter"]):
        return 0.0
    texte = carte["libelle"]
    if carte["a_eviter"]:  # mention « ✕ À éviter » sur fond plein (gabarit _fiche_carte)
        texte = "X " + texte if carte["code"] == "aliments_a_eviter" else "X À éviter " + texte
    return (_lignes(texte, largeur, TEXTE_MIN_PT, CHASSE) * _ligne(TEXTE_MIN_PT) + 1.6
            + (0.8 if carte["a_eviter"] else 0))


def hauteur_carte(carte: dict, g: Gabarit) -> float:
    """Hauteur estimée d'une carte (mm), d'après les règles du gabarit HTML."""
    interieur = g.largeur_carte - LISERE_MM - 2 * g.marge_carte
    cadre = 2 * g.marge_carte + BORDURE_CARTE_MM + (1 if carte["a_eviter"] else 0)
    consignes = carte["consignes"]
    if len(consignes) == 1:
        c = consignes[0]
        picto = g.picto_mm if c["image"] else 0
        largeur = interieur - (picto + 4 if picto else 0)
        texte = (_titre_carte(carte, largeur)
                 + _lignes(c["libelle"], largeur, g.texte_pt) * _ligne(g.texte_pt, 1.12))
        return max(picto, texte) + cadre
    titre = _titre_carte(carte, interieur)
    if g.en_lignes:
        corps = 0.0
        for i, c in enumerate(consignes):
            picto = g.picto_multi_mm if c["image"] else 0
            largeur = interieur - (picto + 3 if picto else 0)
            n = _lignes(c["libelle"], largeur, g.texte_multi_pt)
            corps += max(picto, n * _ligne(g.texte_multi_pt, 1.15)) + (2 if i else 0)
        return titre + corps + cadre
    # Côte à côte : autant par rang que la largeur le permet.
    par_rang = max(1, min(len(consignes), int((interieur + 3) // (g.unite_min + 3))))
    largeur_unite = (interieur - (par_rang - 1) * 3) / par_rang
    corps = 0.0
    for i in range(0, len(consignes), par_rang):
        rang = consignes[i:i + par_rang]
        n = max(_lignes(c["libelle"], largeur_unite, g.texte_multi_pt) for c in rang)
        picto = g.picto_multi_mm + 2 if any(c["image"] for c in rang) else 0
        corps += 2 + picto + n * _ligne(g.texte_multi_pt, 1.15) + (3 if i else 0)
    return titre + corps + cadre


def hauteur_precisions(precisions: list[dict]) -> float:
    if not precisions:
        return 0.0
    largeur = LARGEUR_MM - 9
    hauteur = 2 + 1 + 5.5 + _ligne(TEXTE_MIN_PT) + 1  # marge, cadre, intérieur, titre
    for p in precisions:
        lignes = sum(_lignes(paragraphe, largeur, TEXTE_MIN_PT, CHASSE)
                     for paragraphe in f"{p['titre']} : {p['texte']}".splitlines() or [""])
        hauteur += lignes * _ligne(TEXTE_MIN_PT) + 0.8
    return hauteur


def _colonnes_equilibrees(blocs: list[float], colonnes: int) -> float:
    """Hauteur de colonne la plus basse qui range les blocs, dans l'ordre et sans les
    couper, en ``colonnes`` colonnes (ce que fait le navigateur en équilibrant)."""
    def tient(h: float) -> bool:
        utilisees, courante = 1, 0.0
        for b in blocs:
            if courante and courante + b > h:
                utilisees, courante = utilisees + 1, b
            else:
                courante += b
        return utilisees <= colonnes

    bas, haut = max(blocs), sum(blocs)
    while haut - bas > 0.25:
        milieu = (bas + haut) / 2
        bas, haut = (bas, milieu) if tient(milieu) else (milieu, haut)
    return haut


def hauteur_consignes(groupes: list[dict], g: Gabarit) -> float:
    """Hauteur estimée de la zone des consignes."""
    blocs = []
    for groupe in groupes:
        for i, carte in enumerate(groupe["cartes"]):
            h = hauteur_carte(carte, g) + g.ecart_cartes
            if i == 0:
                lignes = _lignes(groupe["libelle"], g.largeur_carte - 12, 13, CHASSE_CAPITALES)
                h += TITRE_GROUPE_MM + (lignes - 1) * _ligne(13)
            blocs.append(h)
    if not blocs:
        return 0.0
    # Marge de prudence : 2 mm (polices, arrondis du navigateur).
    return _colonnes_equilibrees(blocs, g.colonnes) + 2


def hauteur_entete(nom_complet: str = "", lieu: str = "") -> float:
    """En-tête : le nom (27 pt) peut passer sur deux lignes, le lieu sur plusieurs."""
    gauche = 5 + _lignes(nom_complet, LARGEUR_MM - 60, 27) * _ligne(27, 1.08)
    droite = 5 + 7.5 + (_lignes(lieu, 70, TEXTE_MIN_PT, CHASSE) * _ligne(TEXTE_MIN_PT) + 1
                        if lieu else 0)
    return ENTETE_MM - 15.5 + max(gauche, droite)


def place_disponible(precisions: list[dict], entete: float = ENTETE_MM) -> float:
    return HAUTEUR_MM - entete - PIED_MM - hauteur_precisions(precisions)


def choisir_gabarit(groupes: list[dict], precisions: list[dict], entete: float = ENTETE_MM
                    ) -> Gabarit:
    """Le plus grand gabarit qui tient sur la page ; le plus serré sinon."""
    place = place_disponible(precisions, entete)
    for g in GABARITS:
        if hauteur_consignes(groupes, g) <= place:
            return g
    return GABARITS[-1]


# Précisions libres : au-delà de la place restante, le texte est raccourci et le dit,
# plutôt que d'être coupé sans prévenir ou de déborder sur une seconde page.
SUITE_RACCOURCIE = "[…] (texte raccourci : la suite est dans le compte rendu du bilan)"


def raccourcir_precisions(precisions: list[dict], groupes: list[dict], g: Gabarit,
                          entete: float = ENTETE_MM) -> tuple[list[dict], bool]:
    place = HAUTEUR_MM - entete - PIED_MM - hauteur_consignes(groupes, g)
    if hauteur_precisions(precisions) <= place:
        return precisions, False
    gardees: list[dict] = []
    for p in precisions:
        essai = gardees + [p]
        if hauteur_precisions(essai) <= place:
            gardees = essai
            continue
        mots = p["texte"].split()
        bas, haut = 0, len(mots)
        while bas < haut:  # plus long début de texte qui tient
            milieu = (bas + haut + 1) // 2
            texte = " ".join(mots[:milieu]) + " " + SUITE_RACCOURCIE
            if hauteur_precisions(gardees + [{**p, "texte": texte}]) <= place:
                bas = milieu
            else:
                haut = milieu - 1
        if bas:
            gardees.append({**p, "texte": " ".join(mots[:bas]) + " " + SUITE_RACCOURCIE})
        elif gardees:
            dernier = gardees[-1]
            gardees[-1] = {**dernier, "texte": dernier["texte"] + " " + SUITE_RACCOURCIE}
        break
    return gardees, True


# --- Contexte et rendu -------------------------------------------------------------------


def _fmt(valeur: float) -> str:
    return f"{valeur:g}"


def contexte(bilan, *, apercu: bool = False, controle_debordement: bool = False,
             gabarit: str | None = None) -> dict:
    """Tout ce que le gabarit imprime. ``apercu`` : écran du logiciel (feuille sur fond
    gris, tableau des images sous la page). ``controle_debordement`` : la page ne coupe
    plus ce qui dépasse (un débordement devient une seconde page : contrôle des tests)."""
    from apps.socle.models import ParametresCabinet
    from apps.referentiels.models import TypeLieu

    from .models import Bilan

    bilan = Bilan.objects.select_related("acte__patient__lieu_de_vie", "deglutition").get(
        pk=bilan.pk)
    deglutition = bilan.deglutition
    retenus = pictogrammes_des_donnees(deglutition.donnees, deglutition.version_schema)
    groupes = groupes_imprimes(retenus)
    precisions = precisions_des_donnees(deglutition.donnees, deglutition.version_schema)
    patient = bilan.acte.patient
    lieu = patient.lieu_de_vie
    nom_lieu = lieu.nom_affichage if lieu and lieu.type != TypeLieu.DOMICILE else ""
    entete = hauteur_entete(patient.reference, nom_lieu)
    if gabarit is None:
        gabarit = choisir_gabarit(groupes, precisions, entete)
    else:  # imposé (contrôles) : nom d'un des GABARITS
        gabarit = next(g for g in GABARITS if g.nom == gabarit)
    precisions, raccourcies = raccourcir_precisions(precisions, groupes, gabarit, entete)

    cabinet = ParametresCabinet.charger()
    orthophoniste = " ".join(p for p in (cabinet.civilite, cabinet.prenom, cabinet.nom) if p)
    consignes = [c for g in groupes for carte in g["cartes"] for c in carte["consignes"]]
    return {
        "titre": f"Consignes repas — {patient.reference}",
        "nom": (patient.nom or "").upper(),
        "prenom": patient.prenom,
        "date": bilan.acte.date,
        "lieu": nom_lieu,
        "groupes": groupes,
        "nb_consignes": len(consignes),
        "precisions": precisions,
        "precisions_raccourcies": raccourcies,
        "gabarit": gabarit,
        "variables": {
            "colonnes": gabarit.colonnes,
            "picto": f"{_fmt(gabarit.picto_mm)}mm",
            "texte": f"{_fmt(gabarit.texte_pt)}pt",
            "picto_multi": f"{_fmt(gabarit.picto_multi_mm)}mm",
            "texte_multi": f"{_fmt(gabarit.texte_multi_pt)}pt",
            "unite_min": f"{_fmt(gabarit.unite_min)}mm",
            "marge_carte": f"{_fmt(gabarit.marge_carte)}mm",
            "ecart_cartes": f"{_fmt(gabarit.ecart_cartes)}mm",
        },
        "orthophoniste": orthophoniste,
        "telephone": cabinet.telephone,
        "apercu": apercu,
        "controle_debordement": controle_debordement,
        "images": [{"libelle": c["libelle"], "fichier": f"{c['code']}.svg ou {c['code']}.png",
                    "origine": c["origine"]} for c in consignes] if apercu else [],
        "dossier_pictos": str(dossier_pictos_personnels()) if apercu else "",
    }


def html(bilan, *, apercu: bool = False, controle_debordement: bool = False,
         gabarit: str | None = None) -> str:
    return render_to_string(GABARIT, contexte(bilan, apercu=apercu, gabarit=gabarit,
                                              controle_debordement=controle_debordement))
