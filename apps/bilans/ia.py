"""Assistant du compte rendu de bilan (décision D60 : « l'assistant prépare, l'utilisateur
vérifie »).

Deux compétences, branchées sur le socle ``apps.assistant`` :

- **Dictée** (``bilans.dictee.<bloc>``, une compétence par bloc du formulaire) : à partir
  des notes libres de l'orthophoniste (``Bilan.notes_dictees``), propose les cases de CE
  bloc. Le modèle local est lent (0,15 s par jeton lu, 0,5 s par jeton écrit) : une
  demande par bloc, avec la description compacte de ses seules rubriques (codes, pas de
  phrases), pour que les premières propositions arrivent vite et que les suivantes
  s'ajoutent au fil de l'eau. Les consignes système sont IDENTIQUES d'un bloc à l'autre et
  les notes viennent en tête du message : le serveur réutilise ce début déjà lu (cache du
  préfixe), seule la description du bloc est relue.
- **Rédaction** (``bilans.redaction``) : à partir des cases cochées (libellés retenus,
  forme compacte) et des notes, propose les commentaires spécifiques, la conclusion et le
  projet thérapeutique, chacun modifiable avant acceptation.

Tout est généré DEPUIS ``schema.py`` (description, schéma de réponse, vocabulaire) : si le
formulaire évolue, les consignes suivent. Rien n'est écrit sans acceptation ; l'acceptation
passe par ``services.enregistrer_rubrique`` / ``services.enregistrer_texte`` (validation du
métier comprise). La cotation (en-tête, donnée commune qui alimente la facturation) n'est
jamais proposée : elle n'appartient à aucun bloc dicté.

Confidentialité : les notes et les textes proposés ne vont jamais au journal d'audit ni
aux journaux techniques (identifiants et codes seulement).
"""
from __future__ import annotations

import logging
import re
import unicodedata

from django.core.exceptions import ValidationError

from apps.assistant.registre import Competence, ProjetProposition, enregistrer
from connecteurs.ia import RequeteIA

from . import schema as sch

logger = logging.getLogger("ortho.bilans")

PREFIXE_DICTEE = "bilans.dictee."
CODE_REDACTION = "bilans.redaction"
# Blocs remplis par la dictée, dans l'ordre du formulaire (une demande par bloc).
BLOCS_DICTEE = ("observations_generales", "motricite_bucco_faciale", "observations_repas",
                "diagnostic", "strategies")
# Rubriques stockées laissées à la rédaction (texte de synthèse) plutôt qu'à la dictée.
RUBRIQUES_REDACTION = ("commentaire_specifique",)
# Textes proposés par la rédaction : une rubrique stockée et deux colonnes du bilan.
CHAMPS_REDACTION = ("commentaire_specifique", "conclusion", "projet_therapeutique")
LIBELLES_REDACTION = {
    "commentaire_specifique": "Commentaires spécifiques",
    "conclusion": "Conclusion",
    "projet_therapeutique": "Projet thérapeutique",
}
LONGUEURS_REDACTION = {"commentaire_specifique": 600, "conclusion": 600,
                       "projet_therapeutique": 400}
JETONS_REDACTION = 400
ETAT_CORRECT = "correcte"
LONGUEUR_MOTS = 160
LONGUEUR_TEXTE_DICTEE = 300
LONGUEUR_LIBRE = 200
MESSAGE_CORRIGER = ("Pour changer ce choix, ignorez la proposition et touchez directement "
                    "la rubrique dans le formulaire.")
EFFACE_DEGRE = "Le degré déjà coché sera effacé : la presbyphagie n'a pas de degré"

# Essai réel du 14/11/2026 (notes fictives) : sans citation exigée, le modèle coche tout
# quand les notes ne disent rien d'un bloc, et déduit (« mange seule » → mise en bouche
# altérée). La réponse commence donc par « mots » : la citation exacte des notes pour
# chaque rubrique ; `projets_dictee` écarte toute case dont la citation n'est pas dans les
# notes, mot pour mot.
SYSTEME_DICTEE = (
    "Tu aides une orthophoniste à remplir un bilan de déglutition à partir de ses notes. "
    "Réponds en JSON selon le schéma. "
    "D'abord « mots » : pour chaque rubrique, recopie mot pour mot le ou les passages des "
    "notes qui en parlent, séparés par « / » (15 mots au plus) ; null si les notes n'en "
    "parlent pas. "
    "Ensuite « rubriques » : remplis seulement les rubriques qui ont un passage, avec les "
    "codes donnés ; les autres restent null ou []. "
    "Ne déduis rien, n'invente rien. Si etat vaut correcte, choix reste []."
)
# Précision propre à un bloc, ajoutée à son message (courte : chaque jeton d'entrée coûte).
CONSIGNES_BLOC = {
    # Décisions D104 et D134 : dysphagie OU presbyphagie, jamais déduit ; cinq degrés pour
    # la dysphagie seulement.
    "diagnostic": "nature_trouble : dysphagie ou presbyphagie seulement si les notes le "
                  "disent. severite_dysphagie : seulement pour une dysphagie, jamais pour une "
                  "presbyphagie (elle n'a pas de degré). "
                  "Défauts : seulement ceux que les notes nomment comme défaut, trouble ou "
                  "diagnostic retenu.",
    # Décision D84 : toux directe et toux secondaire se cochent séparément.
    # DÉCISION PROVISOIRE : sans précision dans les notes, aucune des deux n'est cochée
    # (l'orthophoniste choisit à la main) plutôt que de deviner.
    "observations_repas": "Une rubrique est alteree seulement si les notes décrivent une "
                          "difficulté. toux_directe ou toux_secondaire seulement si les notes "
                          "disent laquelle.",
}
SYSTEME_REDACTION = (
    "Tu rédiges trois textes courts du compte rendu d'un bilan de déglutition, pour une "
    "orthophoniste qui les relira. Style professionnel sobre, phrases courtes, 1 à 3 "
    "phrases par texte. N'affirme rien qui ne soit dans les cases cochées ou les notes ; "
    "aucun nom de personne ; null si rien à dire. "
    "commentaire_specifique : observations utiles que les cases ne disent pas. "
    "conclusion : synthèse du trouble. projet_therapeutique : suite proposée."
)


def code_dictee(bloc: str) -> str:
    return PREFIXE_DICTEE + bloc


def bloc_du_code(code: str) -> str:
    return code[len(PREFIXE_DICTEE):] if code.startswith(PREFIXE_DICTEE) else ""


def cle_dictee(bilan_id: int, bloc: str) -> str:
    return f"bilans.dictee:{bilan_id}:{bloc}"


def cle_redaction(bilan_id: int) -> str:
    return f"bilans.redaction:{bilan_id}"


def bloc_de(schema: sch.Schema, code: str) -> sch.Bloc:
    for bloc in schema.blocs:
        if bloc.code == code:
            return bloc
    raise KeyError(code)


def rubriques_dictee(bloc: sch.Bloc) -> tuple[sch.Rubrique, ...]:
    """Rubriques d'un bloc que la dictée remplit : les rubriques stockées, sauf celles
    laissées à la rédaction. Jamais une donnée commune (cotation, destinataire…)."""
    return tuple(r for r in bloc.rubriques if r.stockee and r.code not in RUBRIQUES_REDACTION)


# --- Description compacte et schéma de réponse (générés depuis schema.py) ----------------


def ligne_rubrique(rubrique: sch.Rubrique) -> str:
    """« installation 1: allonge, assis_lit… » ; « mastication etat correcte|alteree ;
    n: ralentie… ; autre: texte »."""
    if rubrique.type == sch.TEXTE:
        return f"{rubrique.code}: texte"
    parties = []
    if rubrique.etat:
        parties.append("etat " + "|".join(rubrique.codes_etat))
    nombre = "1" if rubrique.type == sch.CHOIX_UNIQUE else "n"
    if rubrique.precisions:
        nombre += "+precision"
    parties.append(f"{nombre}: " + ", ".join(rubrique.codes_proposes))
    if rubrique.type == sch.CHOIX_AUTRE:
        parties.append("autre: texte")
    return f"{rubrique.code} " + " ; ".join(parties)


def description_bloc(bloc: sch.Bloc) -> str:
    """Description compacte des rubriques du bloc. Une rubrique de même forme qu'une
    précédente (solides / liquides) s'écrit « comme … » : moins de jetons à lire."""
    lignes = [f"Bloc {bloc.libelle}. Rubriques (1 = un choix, n = plusieurs) :"]
    deja: dict[str, str] = {}
    for r in rubriques_dictee(bloc):
        forme = ligne_rubrique(r)[len(r.code):]
        if r.type != sch.TEXTE and forme in deja:
            lignes.append(f"{r.code} comme {deja[forme]}")
        else:
            deja.setdefault(forme, r.code)
            lignes.append(r.code + forme)
    return "\n".join(lignes)


def _enum_ou_null(codes) -> dict:
    return {"type": ["string", "null"], "enum": [*codes, None]}


def _liste(codes) -> dict:
    return {"type": "array", "items": {"type": "string", "enum": list(codes)},
            "maxItems": len(codes)}


def _liste_precisions(codes) -> dict:
    return {"type": "array", "maxItems": len(codes), "items": {
        "type": "object",
        "properties": {"code": {"type": "string", "enum": list(codes)},
                       "precision": {"type": ["string", "null"], "maxLength": LONGUEUR_LIBRE}},
        "required": ["code", "precision"], "additionalProperties": False}}


def schema_valeur(rubrique: sch.Rubrique) -> dict:
    """Forme de la réponse pour une rubrique : un code ou null (choix unique), une liste de
    codes (choix multiples), une liste {code, precision} (précision libre), un objet ou null
    quand la rubrique a un état (correcte / altérée) ou un « autre » libre ; texte ou null."""
    if rubrique.type == sch.TEXTE:
        return {"type": ["string", "null"], "maxLength": LONGUEUR_TEXTE_DICTEE}
    # Jamais un choix ancien (remplacé dans la version courante du formulaire).
    if rubrique.precisions:
        choix = _liste_precisions(rubrique.codes_proposes)
    elif rubrique.type == sch.CHOIX_UNIQUE:
        choix = _enum_ou_null(rubrique.codes_proposes)
    else:
        choix = _liste(rubrique.codes_proposes)
    if not rubrique.etat and rubrique.type != sch.CHOIX_AUTRE:
        return choix
    proprietes = {}
    if rubrique.etat:
        proprietes["etat"] = _enum_ou_null(rubrique.codes_etat)
    proprietes["choix"] = choix
    if rubrique.type == sch.CHOIX_AUTRE:
        proprietes["autre"] = {"type": ["string", "null"], "maxLength": LONGUEUR_LIBRE}
    return {"type": ["object", "null"], "properties": proprietes,
            "required": list(proprietes), "additionalProperties": False}


def valeur_vide(rubrique: sch.Rubrique):
    """Réponse « les notes n'en disent rien » : [] pour une liste, sinon null."""
    return [] if schema_valeur(rubrique).get("type") == "array" else None


def schema_reponse(bloc: sch.Bloc) -> dict:
    rubriques = rubriques_dictee(bloc)
    return {
        "type": "object",
        "properties": {
            # D'abord la citation des notes pour chaque rubrique (ou null) : le modèle doit
            # montrer le passage avant de cocher ; une case sans citation vraie est écartée.
            "mots": {
                "type": "object",
                "properties": {r.code: {"type": ["string", "null"], "maxLength": LONGUEUR_MOTS}
                               for r in rubriques},
                "required": [r.code for r in rubriques],
                "additionalProperties": False,
            },
            "rubriques": {
                "type": "object",
                "properties": {r.code: schema_valeur(r) for r in rubriques},
                "required": [r.code for r in rubriques],
                "additionalProperties": False,
            },
        },
        "required": ["mots", "rubriques"],
        "additionalProperties": False,
    }


def jetons_max(bloc: sch.Bloc) -> int:
    """Plafond de jetons de la réponse d'un bloc, estimé depuis ses rubriques (le modèle
    s'arrête de lui-même avant : ce n'est qu'un garde-fou contre une réponse sans fin)."""
    total = 40
    for r in rubriques_dictee(bloc):
        total += 45  # nom de la rubrique (deux fois), null, et sa citation des notes
        if r.type == sch.TEXTE:
            total += 80
            continue
        total += 4 * len(r.choix_proposes) if r.multiple else 6
        if r.precisions:
            total += 15 * min(len(r.choix_proposes), 4)
        if r.etat:
            total += 8
        if r.type == sch.CHOIX_AUTRE:
            total += 30
    return total


def consigne(bloc: sch.Bloc, notes: str) -> tuple[str, str]:
    """(système, message) d'une demande de dictée. Les notes d'abord : le début du message,
    identique pour tous les blocs, est déjà lu par le serveur au deuxième bloc."""
    message = f"Notes :\n{notes.strip()}\n\n{description_bloc(bloc)}"
    precision = CONSIGNES_BLOC.get(bloc.code)
    if precision:
        message += "\n" + precision
    return SYSTEME_DICTEE, message


# --- Le bloc est-il concerné par les notes ? -----------------------------------------------
#
# Test simple et PRUDENT : un bloc est envoyé dès qu'un seul mot des notes ressemble (début
# commun) à un mot de son vocabulaire : libellés et codes de ses rubriques et de ses choix,
# praxies (tout vient de schema.py), plus quelques mots du langage parlé. Dans le doute, on
# envoie. Seul un bloc dont AUCUN mot n'apparaît n'est pas envoyé (bouton « Demander quand
# même » à l'écran).

_MOTS_VIDES = frozenset("""
les des une est pas par sur qui que son ses aux mais avec dans pour plus tres bien elle
elles ils lui leur tout tous toute toutes sans sous non oui fait faire etre avoir peu ont
ete etait avait cette ces mon mes nos vos the and puis donc car ainsi aussi lors quand
""".split())
# Trop généraux pour désigner un bloc (« normale » se dit de tout).
_TROP_GENERAUX = frozenset("""
normal normale normales normaux correct correcte correctes autre autres presence absence
absent absente observe observee observees
""".split())
# Mots parlés, en plus de ceux du formulaire (déclencheurs seulement, jamais proposés).
SYNONYMES = {
    "observations_generales": """assise assis allongee couchee lit fauteuil chaise tete dos
        penche respire respiratoire encombre encombree somnolent somnolente eveille eveillee
        vigilant reveille sonde gastro tracheo dents dentier prothese edente mange
        alimentation alimente toux tousse paralysie""",
    "motricite_bucco_faciale": """levre levres langue joue joues machoire praxie
        praxies motricite tonus tonicite amplitude bisou sourire""",
    "observations_repas": """repas mange manger avale avaler boit boire verre gorgee
        bouchee bouchees cuillere solide solides liquide liquides eau compote yaourt mache
        macher mastique fausse fausses route routes tousse toux voix mouillee raclement
        stase stases reflux bave bavage""",
    "diagnostic": """dysphagie presbyphagie trouble troubles risque risques fausse fausses
        pneumopathie pneumopathies cognitif cognitifs demence severe moderee legere""",
    "strategies": """propose proposer conseille conseil preconise texture mixe mixee hache
        hachee mouline eau gelifiee epaissir epaissie epaissi pain medicament medicaments
        comprime comprimes ecrase cuillere couvert couverts paille verre canard posture tete
        surveillance autonomie aide cafe""",
}


def normaliser_texte(texte: str) -> str:
    """Minuscules, sans accents (œ → oe), espaces simplifiés."""
    texte = (texte or "").lower().replace("œ", "oe").replace("æ", "ae")
    texte = unicodedata.normalize("NFD", texte)
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texte).strip()


def _mots(texte: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", normaliser_texte(texte))


def racines(texte: str) -> set[str]:
    """Débuts de mots (5 lettres) significatifs d'un texte."""
    return {m[:5] for m in _mots(texte) if len(m) >= 3 and m not in _MOTS_VIDES}


def vocabulaire_bloc(bloc: sch.Bloc) -> frozenset[str]:
    sources = [bloc.libelle, SYNONYMES.get(bloc.code, "")]
    for r in rubriques_dictee(bloc):
        sources += [r.libelle, r.code.replace("_", " ")]
        for c in (*r.choix_proposes, *r.etat):
            sources += [c.libelle, c.code.replace("_", " ")]
    mots = {m for s in sources for m in _mots(s)
            if len(m) >= 3 and m not in _MOTS_VIDES and m not in _TROP_GENERAUX}
    return frozenset(m[:5] for m in mots)


def bloc_concerne(notes: str, bloc: sch.Bloc) -> bool:
    """Vrai si un mot des notes ressemble à un mot du bloc (début commun) ; faux seulement
    quand les notes ne disent manifestement rien de ce bloc."""
    dans_notes = racines(notes)
    if not dans_notes:
        return False
    vocabulaire = vocabulaire_bloc(bloc)
    return any(a.startswith(b) or b.startswith(a) for a in dans_notes for b in vocabulaire)


# --- Lecture de la réponse ------------------------------------------------------------------


def _lire(rubrique: sch.Rubrique, brut):
    """Valeur lue pour une rubrique (partielle : seulement ce que les notes disent), ou None.

    None aussi dès qu'un code est hors de la liste du formulaire : toute la rubrique est
    écartée (prudence, le modèle s'est trompé de rubrique)."""
    if brut is None:
        return None
    if rubrique.type == sch.TEXTE:
        if not isinstance(brut, str):
            return None
        return brut.strip()[:LONGUEUR_TEXTE_DICTEE] or None
    etat, autre, choix_brut = None, "", brut
    if rubrique.etat or rubrique.type == sch.CHOIX_AUTRE:
        if not isinstance(brut, dict) or set(brut) - {"etat", "choix", "autre"}:
            return None
        etat = brut.get("etat")
        if etat is not None and (not isinstance(etat, str) or etat not in rubrique.codes_etat):
            return None
        autre = brut.get("autre") or ""
        if not isinstance(autre, str):
            return None
        choix_brut = brut.get("choix")
    precisions: dict[str, str] = {}
    retenus: list[str] = []
    if rubrique.type == sch.CHOIX_UNIQUE:
        if choix_brut is not None:
            if not isinstance(choix_brut, str) or choix_brut not in rubrique.codes_proposes:
                return None
            retenus = [choix_brut]
    else:
        if choix_brut is None:
            choix_brut = []
        if not isinstance(choix_brut, list):
            return None
        for element in choix_brut:
            if rubrique.precisions and isinstance(element, dict):
                code, precision = element.get("code"), element.get("precision")
                if precision is not None and not isinstance(precision, str):
                    return None
                if isinstance(precision, str) and precision.strip() \
                        and code in rubrique.codes_proposes:
                    precisions[code] = precision.strip()[:LONGUEUR_LIBRE]
            else:
                code = element
            if not isinstance(code, str) or code not in rubrique.codes_proposes:
                return None
            if code not in retenus:
                retenus.append(code)
    partiel: dict = {}
    if etat:
        partiel["etat"] = etat
    if retenus:
        partiel["choix"] = (retenus[0] if rubrique.type == sch.CHOIX_UNIQUE
                            else [c for c in rubrique.codes_proposes if c in retenus])
    elif etat == ETAT_CORRECT and rubrique.multiple:
        partiel["choix"] = []  # « correcte » : plus aucune difficulté cochée
    if precisions:
        partiel["precisions"] = precisions
    if autre.strip():
        partiel["autre"] = autre.strip()[:LONGUEUR_LIBRE]
    return partiel or None


def fusionner(rubrique: sch.Rubrique, actuelle, partiel):
    """Valeur complète après acceptation : ce que l'assistant a lu remplace les choix (et
    l'état, « autre », les précisions lues) ; le commentaire saisi à la main est gardé.

    # DÉCISION PROVISOIRE : les choix lus REMPLACENT ceux déjà cochés de la rubrique (et
    # non s'y ajoutent) ; la proposition affiche « Déjà saisi : … » pour qu'on le voie.
    """
    if rubrique.type == sch.TEXTE:
        return partiel
    valeur = dict(actuelle) if isinstance(actuelle, dict) else {}
    if "etat" in partiel:
        valeur["etat"] = partiel["etat"]
    if "choix" in partiel:
        valeur["choix"] = partiel["choix"]
        if rubrique.precisions:
            retenus = partiel["choix"] if isinstance(partiel["choix"], list) else []
            precisions = {c: t for c, t in (valeur.get("precisions") or {}).items()
                          if c in retenus}
            precisions.update(partiel.get("precisions") or {})
            valeur["precisions"] = precisions
    if "autre" in partiel:
        valeur["autre"] = partiel["autre"]
    return valeur


def texte_valeur(rubrique: sch.Rubrique, valeur, *, avec_commentaire: bool = True) -> str:
    """Valeur lisible (libellés du formulaire)."""
    if isinstance(valeur, dict) and not avec_commentaire:
        valeur = {k: v for k, v in valeur.items() if k != "commentaire"}
    try:
        lignes = sch.lignes_valeur(rubrique, valeur)
    except KeyError:
        return ""
    return " ; ".join(l for l in lignes if l)


def _sans_ponctuation(texte: str) -> str:
    """Texte normalisé, ponctuation retirée : « ralentie. » et « ralentie » se valent."""
    return " ".join(_mots(texte))


def mots_dans_notes(mots, notes: str) -> str:
    """Les passages cités par l'assistant qui figurent VRAIMENT dans les notes, mot pour
    mot (une citation inventée n'est jamais affichée, et sa case est écartée).

    Essai réel du 14/11/2026 : le modèle réunit parfois plusieurs passages dans une même
    citation (« mastication est ralentie, voix devient mouillée »). La citation entière
    est cherchée d'abord ; sinon chacun de ses morceaux (séparés par / ; … ou une virgule)
    d'au moins deux mots ; seuls les morceaux trouvés sont gardés."""
    if not isinstance(mots, str):
        return ""
    cites = mots.strip().strip("«»\"'“”").strip()
    if not cites:
        return ""
    dans = " " + _sans_ponctuation(notes) + " "
    if f" {_sans_ponctuation(cites)} " in dans and _sans_ponctuation(cites):
        return cites[:LONGUEUR_MOTS]
    trouves = []
    for morceau in re.split(r"\s*(?:/|;|…|\.\.\.|,)\s*", cites):
        morceau = morceau.strip().strip("«»\"'“”").strip()
        net = _sans_ponctuation(morceau)
        if len(net.split()) >= 2 and f" {net} " in dans and morceau not in trouves:
            trouves.append(morceau)
    return " … ".join(trouves)[:LONGUEUR_MOTS]


def _bilan_de(demande):
    from .models import Bilan

    bilan = (Bilan.objects.select_related("deglutition", "acte")
             .filter(pk=demande.objet_id).first()
             if demande.objet_type == Bilan._meta.label_lower else None)
    if bilan is None:
        raise LookupError("bilan introuvable")
    return bilan


def projets_dictee(bilan, bloc: sch.Bloc, donnees) -> list[ProjetProposition]:
    """Propositions d'un bloc à partir de la réponse (dictionnaire déjà conforme au
    schéma, ou n'importe quoi : tout ce qui sort du formulaire est écarté)."""
    if not bilan.est_brouillon or not isinstance(donnees, dict):
        return []
    lues = donnees.get("rubriques")
    mots = donnees.get("mots") if isinstance(donnees.get("mots"), dict) else {}
    if not isinstance(lues, dict):
        return []
    actuelles = bilan.deglutition.donnees or {}
    notes = bilan.notes_dictees or ""
    schema = bilan.deglutition.schema
    nature_lue = None
    if any(r.code == sch.NATURE_TROUBLE for r in rubriques_dictee(bloc)):
        lue = _lire(schema.rubrique(sch.NATURE_TROUBLE), lues.get(sch.NATURE_TROUBLE))
        if lue and mots_dans_notes(mots.get(sch.NATURE_TROUBLE), notes):
            nature_lue = lue.get("choix")
    # Décision D134 : la presbyphagie n'a pas de degré (celle lue dans les notes, sinon
    # celle déjà cochée).
    presbyphagie = sch.sans_degre(schema, nature_lue or sch.nature_choisie(actuelles))
    projets = []
    for rubrique in rubriques_dictee(bloc):
        partiel = _lire(rubrique, lues.get(rubrique.code))
        if partiel is None:
            continue
        if rubrique.code == sch.SEVERITE and presbyphagie:
            continue  # jamais de degré proposé pour une presbyphagie
        cites = mots_dans_notes(mots.get(rubrique.code), notes)
        if not cites:
            continue  # aucune citation vraie des notes : le modèle a déduit ou inventé
        if isinstance(partiel, dict) and partiel.get("etat") == ETAT_CORRECT:
            # « correcte » exclut toute difficulté cochée et toute précision.
            partiel = {"etat": ETAT_CORRECT, **({"choix": []} if rubrique.multiple else {})}
        actuelle = actuelles.get(rubrique.code)
        complete = fusionner(rubrique, actuelle, partiel)
        if sch.valider_rubrique(rubrique, complete):
            continue
        if sch.normaliser(rubrique, complete) == actuelle:
            continue  # déjà saisi à l'identique
        explications = [f"Dans vos notes : « {cites} »"]
        if actuelle not in (None, "", {}):
            ancien = texte_valeur(rubrique, actuelle, avec_commentaire=False)
            if ancien:
                explications.append(f"Déjà saisi : {ancien} (sera remplacé)")
        if (rubrique.code == sch.NATURE_TROUBLE and sch.sans_degre(schema, partiel.get("choix"))
                and sch.choix_retenus(schema.rubrique(sch.SEVERITE),
                                      actuelles.get(sch.SEVERITE))):
            explications.append(EFFACE_DEGRE)
        affiche = texte_valeur(rubrique, partiel)
        if not affiche and isinstance(partiel, dict) and partiel.get("choix") == []:
            affiche = "aucune difficulté cochée"
        projets.append(ProjetProposition(
            champ=rubrique.code, libelle=rubrique.libelle, valeur=partiel,
            valeur_affichee=affiche[:500], explication=" · ".join(explications)[:300]))
    return projets


# --- Compétence « dictée » --------------------------------------------------------------------


def preparer_dictee(demande) -> RequeteIA:
    bilan = _bilan_de(demande)
    bloc = bloc_de(bilan.deglutition.schema, bloc_du_code(demande.competence))
    systeme, message = consigne(bloc, bilan.notes_dictees or "")
    return RequeteIA(systeme=systeme, utilisateur=message, schema=schema_reponse(bloc),
                     max_jetons=jetons_max(bloc))


def interpreter_dictee(demande, reponse) -> list[ProjetProposition]:
    bilan = _bilan_de(demande)
    try:
        bloc = bloc_de(bilan.deglutition.schema, bloc_du_code(demande.competence))
    except KeyError:
        return []
    return projets_dictee(bilan, bloc, reponse.donnees)


def _bilan_de_proposition(proposition):
    from .models import Bilan

    bilan = (Bilan.objects.select_related("deglutition").filter(pk=proposition.objet_id).first()
             if proposition.objet_type == Bilan._meta.label_lower else None)
    if bilan is None:
        raise ValidationError("Ce compte rendu est introuvable.")
    if not bilan.est_brouillon:
        raise ValidationError("Compte rendu finalisé : rouvrez-le pour le corriger.")
    return bilan


def accepter_dictee(proposition, utilisateur, valeur) -> None:
    from . import services

    bilan = _bilan_de_proposition(proposition)
    try:
        rubrique = bilan.deglutition.schema.rubrique(proposition.champ)
    except KeyError:
        raise ValidationError("Rubrique inconnue du formulaire.") from None
    actuelle = (bilan.deglutition.donnees or {}).get(rubrique.code)
    if rubrique.type == sch.TEXTE:
        if not isinstance(valeur, str):
            raise ValidationError("Texte attendu.")
        complete = valeur
    else:
        if not isinstance(valeur, dict):
            raise ValidationError(MESSAGE_CORRIGER)
        try:
            complete = fusionner(rubrique, actuelle, valeur)
        except (AttributeError, TypeError):
            raise ValidationError("Valeur proposée illisible.") from None
    try:
        services.enregistrer_rubrique(bilan, rubrique.code, complete, utilisateur)
    except services.ErreurBilan as erreur:
        raise ValidationError(str(erreur)) from None


def _segments(notes: str) -> list[str]:
    return [s.strip() for s in re.split(r"[,;.\n]+", notes or "") if s.strip()]


def exemple_dictee(demande) -> dict:
    """Réponse du mode simulé (démonstration, tests) : quelques mots-clés des notes →
    quelques cases, jamais rien d'inventé. Une case est retenue quand un passage des notes
    (entre deux virgules) contient le mot propre au choix et le nom de la rubrique, ou
    tous les mots d'un choix qui en a au moins deux (« eau gélifiée »)."""
    bilan = _bilan_de(demande)
    bloc = bloc_de(bilan.deglutition.schema, bloc_du_code(demande.competence))
    segments = [(s, racines(s)) for s in _segments(bilan.notes_dictees or "")]
    lues, mots = {}, {}
    for rubrique in rubriques_dictee(bloc):
        lues[rubrique.code] = valeur_vide(rubrique)
        mots[rubrique.code] = None
        if rubrique.type == sch.TEXTE:
            continue
        propres = racines(rubrique.libelle) - {m[:5] for m in _TROP_GENERAUX}
        trouves, passage = [], ""
        proposes = rubrique.choix_proposes
        colonne_opposee = {"solides": "liquides", "liquides": "solides"}.get(rubrique.colonne)
        for choix in proposes:
            specifiques = racines(choix.libelle) - propres
            if not specifiques:
                continue
            # Mots qui distinguent ce choix de ses voisins (« directe » pour « Toux
            # directe ») : quand il y en a, l'un d'eux doit figurer dans le passage, sinon
            # « toux aux liquides » cocherait à la fois toux directe et toux secondaire.
            voisins = set().union(*(racines(c.libelle) for c in proposes if c is not choix))
            distinctifs = specifiques - voisins
            for texte, dans in segments:
                if distinctifs and not distinctifs & dans:
                    continue
                if colonne_opposee and racines(colonne_opposee) & dans \
                        and not racines(rubrique.colonne) & dans:
                    continue  # « … aux liquides » ne remplit pas la rubrique des solides
                if (propres & dans and specifiques & dans) or \
                        (len(specifiques) >= 2 and specifiques <= dans):
                    trouves.append(choix.code)
                    passage = passage or texte
                    break
        if not trouves:
            continue
        if rubrique.type == sch.CHOIX_UNIQUE:
            choix = trouves[0]
        elif rubrique.precisions:
            choix = [{"code": c, "precision": None} for c in trouves]
        else:
            choix = trouves
        if rubrique.etat or rubrique.type == sch.CHOIX_AUTRE:
            valeur = {"choix": choix}
            if rubrique.etat:
                valeur["etat"] = "alteree" if "alteree" in rubrique.codes_etat else None
            if rubrique.type == sch.CHOIX_AUTRE:
                valeur["autre"] = None
            lues[rubrique.code] = valeur
        else:
            lues[rubrique.code] = choix
        mots[rubrique.code] = passage[:LONGUEUR_MOTS]
    return {"mots": mots, "rubriques": lues}


# --- Compétence « rédaction » -------------------------------------------------------------------


def resume_cases(bilan) -> str:
    """Forme compacte de ce qui est saisi : libellés retenus seulement, bloc par bloc (pas
    le schéma entier). Les textes à rédiger eux-mêmes n'y figurent pas."""
    from .rendu import LIBELLE_TYPE

    deglutition = bilan.deglutition
    donnees = deglutition.donnees or {}
    lignes = []
    type_bilan = LIBELLE_TYPE.get(bilan.acte.type, "")
    if type_bilan:
        lignes.append(type_bilan)
    if (bilan.observations_generales or "").strip():
        lignes.append(f"Observations générales : {bilan.observations_generales.strip()}")
    diagnostic = sch.diagnostic(deglutition.schema, donnees)
    for bloc in deglutition.schema.blocs:
        du_bloc = []
        for rubrique in bloc.rubriques:
            if not rubrique.stockee or rubrique.code in RUBRIQUES_REDACTION:
                continue
            if rubrique.code in (sch.NATURE_TROUBLE, sch.SEVERITE):
                # Décision D104 : une seule ligne, le trouble retenu et sa sévérité.
                valeur = donnees.get(rubrique.code)
                commentaire = (valeur.get("commentaire") or "").strip() \
                    if isinstance(valeur, dict) else ""
                if rubrique.code == sch.SEVERITE and (diagnostic["texte"] or commentaire):
                    du_bloc.append("Diagnostic : " + " ; ".join(
                        t for t in (diagnostic["texte"], commentaire) if t))
                continue
            texte = texte_valeur(rubrique, donnees.get(rubrique.code))
            if texte:
                du_bloc.append(f"{rubrique.libelle} : {texte}")
        if du_bloc:
            lignes.append(f"[{bloc.libelle}]")
            lignes += du_bloc
    return "\n".join(lignes)


def schema_redaction() -> dict:
    return {
        "type": "object",
        "properties": {c: {"type": ["string", "null"], "maxLength": LONGUEURS_REDACTION[c]}
                       for c in CHAMPS_REDACTION},
        "required": list(CHAMPS_REDACTION),
        "additionalProperties": False,
    }


def preparer_redaction(demande) -> RequeteIA:
    bilan = _bilan_de(demande)
    message = f"Cases cochées :\n{resume_cases(bilan) or '(aucune)'}"
    notes = (bilan.notes_dictees or "").strip()
    if notes:
        message += f"\n\nNotes :\n{notes}"
    return RequeteIA(systeme=SYSTEME_REDACTION, utilisateur=message,
                     schema=schema_redaction(), max_jetons=JETONS_REDACTION)


def texte_actuel(bilan, champ: str) -> str:
    if champ in RUBRIQUES_REDACTION:
        valeur = (bilan.deglutition.donnees or {}).get(champ)
        return valeur if isinstance(valeur, str) else ""
    return getattr(bilan, champ, "") or ""


def projets_redaction(bilan, donnees) -> list[ProjetProposition]:
    if not bilan.est_brouillon or not isinstance(donnees, dict):
        return []
    projets = []
    for champ in CHAMPS_REDACTION:
        texte = donnees.get(champ)
        if not isinstance(texte, str) or not texte.strip():
            continue
        texte = texte.strip()[:LONGUEURS_REDACTION[champ]]
        actuel = texte_actuel(bilan, champ).strip()
        if texte == actuel:
            continue
        explication = ""
        if actuel:
            extrait = actuel if len(actuel) <= 120 else actuel[:119] + "…"
            explication = f"Déjà saisi : {extrait} (sera remplacé)"
        projets.append(ProjetProposition(
            champ=champ, libelle=LIBELLES_REDACTION[champ], valeur=texte,
            valeur_affichee=texte[:500], explication=explication[:300]))
    return projets


def interpreter_redaction(demande, reponse) -> list[ProjetProposition]:
    return projets_redaction(_bilan_de(demande), reponse.donnees)


def accepter_redaction(proposition, utilisateur, valeur) -> None:
    from . import services

    bilan = _bilan_de_proposition(proposition)
    champ = proposition.champ
    if champ not in CHAMPS_REDACTION:
        raise ValidationError("Champ inconnu.")
    if not isinstance(valeur, str) or not valeur.strip():
        raise ValidationError("Texte vide : utilisez plutôt « Ignorer ».")
    try:
        if champ in RUBRIQUES_REDACTION:
            services.enregistrer_rubrique(bilan, champ, valeur.strip(), utilisateur)
        else:
            services.enregistrer_texte(bilan, champ, valeur, utilisateur)
    except services.ErreurBilan as erreur:
        raise ValidationError(str(erreur)) from None


def exemple_redaction(demande) -> dict:
    """Mode simulé : textes sobres construits avec les seules cases cochées."""
    bilan = _bilan_de(demande)
    schema = bilan.deglutition.schema
    donnees = bilan.deglutition.donnees or {}

    def libelles(code) -> list[str]:
        try:
            rubrique = schema.rubrique(code)
        except KeyError:
            return []
        return [rubrique.libelle_choix(c).lower()
                for c in sch.choix_retenus(rubrique, donnees.get(code))]

    # Décisions D104 et D134 : le trouble retenu, jamais déduit (sans trouble coché, la
    # conclusion ne cite que les défauts).
    trouble = sch.diagnostic(schema, donnees)["texte"]
    defauts = libelles("defauts_retenus")
    conclusion = None
    if trouble:
        conclusion = trouble + (" : " + ", ".join(defauts) + "." if defauts else ".")
    elif defauts:
        conclusion = "Défauts retenus : " + ", ".join(defauts) + "."
    adaptations = []
    for bloc in schema.blocs:
        if bloc.code == "strategies":
            for rubrique in bloc.rubriques:
                adaptations += libelles(rubrique.code)
    projet = ("Adaptations proposées, si accord médical : " + ", ".join(adaptations) + "."
              if adaptations else None)
    return {"commentaire_specifique": None, "conclusion": conclusion,
            "projet_therapeutique": projet}


# --- Mise en file (appelée par les vues) ----------------------------------------------------------


def _verifier_brouillon(bilan):
    from . import services

    if not bilan.est_brouillon:
        raise services.BilanFige("Compte rendu finalisé : l'assistant ne propose plus rien.")


def demander_dictee(bilan, utilisateur, *, bloc: str | None = None):
    """Met en file une demande par bloc dont les notes parlent (``bloc`` : ce bloc seul,
    sans le test des notes). Rend ``(demandes, blocs_ecartes)``, ou None si l'assistant est
    éteint. Relancer remplace les propositions encore ouvertes du même bloc ; une demande
    déjà en file pour un bloc est rendue telle quelle (elle lira les notes à jour)."""
    from apps.assistant import services as assistant

    from . import services
    from .models import Bilan

    bilan = Bilan.objects.select_related("deglutition").get(pk=bilan.pk)
    _verifier_brouillon(bilan)
    if not assistant.actif():
        return None
    notes = (bilan.notes_dictees or "").strip()
    if not notes:
        raise services.ErreurBilan("Écrivez ou dictez d'abord vos notes dans la zone "
                                   "« Notes libres ».")
    schema = bilan.deglutition.schema
    demandes, ecartes = [], []
    for code in ([bloc] if bloc else BLOCS_DICTEE):
        partie = bloc_de(schema, code)
        if bloc is None and not bloc_concerne(notes, partie):
            ecartes.append(code)
            continue
        demande = assistant.demander(code_dictee(code), objet=bilan, entree={"bloc": code},
                                     utilisateur=utilisateur, cle=cle_dictee(bilan.pk, code))
        if demande is not None:
            demandes.append(demande)
    return demandes, ecartes


def demander_redaction(bilan, utilisateur):
    """Met en file la proposition des textes ; None si l'assistant est éteint."""
    from apps.assistant import services as assistant

    from . import services
    from .models import Bilan

    bilan = Bilan.objects.select_related("deglutition", "acte").get(pk=bilan.pk)
    _verifier_brouillon(bilan)
    if not assistant.actif():
        return None
    cases = any(r.stockee and r.code not in RUBRIQUES_REDACTION
                and (bilan.deglutition.donnees or {}).get(r.code) not in (None, "", {})
                for r in bilan.deglutition.schema.rubriques)
    if not cases and not (bilan.notes_dictees or "").strip():
        raise services.ErreurBilan("Rien à résumer pour l'instant : cochez des cases ou "
                                   "écrivez vos notes d'abord.")
    return assistant.demander(CODE_REDACTION, objet=bilan, utilisateur=utilisateur,
                              cle=cle_redaction(bilan.pk))


# --- Enregistrement --------------------------------------------------------------------------


def titre_bilan(bilan) -> str:
    """Titre affiché dans l'écran « À vérifier » (à l'écran seulement)."""
    acte = bilan.acte
    return f"Compte rendu de {acte.patient} du {acte.date:%d/%m/%Y}"


def url_bilan(bilan) -> str:
    from django.urls import reverse

    return reverse("bilans:bilan", args=[bilan.pk])


def brancher() -> None:
    """Déclare les compétences (appelé par BilansConfig.ready)."""
    schema = sch.schema()
    for code in BLOCS_DICTEE:
        bloc = bloc_de(schema, code)
        enregistrer(Competence(
            code=code_dictee(code), libelle=f"Remplir : {bloc.libelle}",
            preparer=preparer_dictee, interpreter=interpreter_dictee,
            accepter=accepter_dictee, exemple=exemple_dictee,
            titre_objet=titre_bilan, url_objet=url_bilan, presentation="propre",
            description=("Remplit cette partie du compte rendu à partir de vos notes "
                         "dictées ; chaque case proposée cite vos notes.")))
    enregistrer(Competence(
        code=CODE_REDACTION, libelle="Proposer les textes du compte rendu",
        preparer=preparer_redaction, interpreter=interpreter_redaction,
        accepter=accepter_redaction, exemple=exemple_redaction,
        titre_objet=titre_bilan, url_objet=url_bilan, presentation="propre",
        description=("Propose les commentaires, la conclusion et le projet thérapeutique "
                     "à partir des cases cochées ; vous les relisez un par un.")))
