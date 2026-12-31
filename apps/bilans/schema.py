"""Schéma VERSIONNÉ du bilan de déglutition (brief §6.9, §8, annexe B).

Stockage (docs/ARCHITECTURE.md, « Stockage des rubriques du bilan ») : les données
communes à tous les bilans (titre, observations générales, conclusion, projet
thérapeutique, indications, destinataire) sont des colonnes typées de ``Bilan`` ; les
rubriques à choix du type « déglutition » sont un JSON validé par ce schéma
(``BilanDeglutition.donnees``). Chaque bilan garde la version du schéma avec laquelle il
a été saisi : une retouche du formulaire crée une version 2 sans migration de base, et
les bilans déjà saisis restent lus avec leur version.

Le schéma suit l'annexe B bloc par bloc et rubrique par rubrique, dans l'ordre. Codes de
rubrique et de choix stables : ils ne changent jamais d'une version à l'autre pour une
même notion (le CRBO et la fiche-patient s'appuient dessus).

Types de rubrique :

- ``choix_unique``    {"choix": code | null, "commentaire": texte}
- ``choix_multiples`` {"choix": [codes], "commentaire": texte}
- ``choix_autre``     choix multiples + « autre » libre : {"choix": [...], "autre": texte,
                      "commentaire": texte}
- ``texte``           texte libre (chaîne)
- ``commun``          donnée commune (colonne de ``Bilan``, de l'acte ou du patient) : non
                      stockée dans le JSON, affichée au CRBO à sa place
- ``pied``            texte fixe des paramètres : non stocké

Options : ``etat`` (choix unique préalable « correcte ou altérée », clé "etat"),
``precisions`` (précision libre par choix retenu, clé "precisions" : {code: texte}).

Module pur : ni Django, ni base, ni réseau. ``valider`` est écrit à la main, sans
dépendance.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

CHOIX_UNIQUE = "choix_unique"
CHOIX_MULTIPLES = "choix_multiples"
CHOIX_AUTRE = "choix_autre"
TEXTE = "texte"
COMMUN = "commun"
PIED = "pied"

TYPES = (CHOIX_UNIQUE, CHOIX_MULTIPLES, CHOIX_AUTRE, TEXTE, COMMUN, PIED)
TYPES_STOCKES = (CHOIX_UNIQUE, CHOIX_MULTIPLES, CHOIX_AUTRE, TEXTE)
TYPES_A_CHOIX = (CHOIX_UNIQUE, CHOIX_MULTIPLES, CHOIX_AUTRE)

# Longueur maximale d'un texte libre (garde-fou contre une saisie démesurée).
LONGUEUR_TEXTE_MAX = 5000


@dataclass(frozen=True)
class Choix:
    code: str
    libelle: str
    # Choix d'une version précédente remplacé par d'autres (version 3 : « Toux : directe /
    # secondaire » devenu « Toux directe » et « Toux secondaire », décision D84). Toujours
    # valide (une saisie ancienne reste lisible avec son libellé d'origine), mais affiché
    # seulement quand il est déjà retenu, et jamais proposé par l'assistant.
    ancien: bool = False


@dataclass(frozen=True)
class Rubrique:
    code: str
    libelle: str
    type: str
    choix: tuple[Choix, ...] = ()
    etat: tuple[Choix, ...] = ()
    precisions: bool = False
    # Rubriques communes de l'en-tête : obligatoires pour finaliser le compte rendu.
    obligatoire: bool = False
    # --- Mise en page (version 2, modèle de compte rendu de l'orthophoniste) : ni stockées
    # ni validées, elles ne changent pas le sens des données.
    # Praxies évaluées d'une zone de la motricité bucco-faciale (texte fixe affiché).
    praxies: tuple[str, ...] = ()
    # Observations au repas : ligne du tableau (« Mise en bouche ») et colonne de l'état
    # (« solides » ou « liquides »).
    ligne: str = ""
    colonne: str = ""
    # Stratégies d'adaptation : rubriques regroupées sous la phrase d'introduction du bloc.
    sous_groupe: str = ""
    # Version 4 : rubrique sans zone de commentaire à l'écran (nature du trouble : le
    # commentaire du diagnostic se met sous la sévérité).
    avec_commentaire: bool = True

    def __post_init__(self):
        if self.type not in TYPES:
            raise ValueError(f"type de rubrique inconnu : {self.type}")
        codes = [c.code for c in self.choix]
        if len(codes) != len(set(codes)):
            raise ValueError(f"choix en double dans la rubrique {self.code}")
        if self.type in TYPES_A_CHOIX and not self.choix:
            raise ValueError(f"la rubrique {self.code} n'a aucun choix")

    @property
    def stockee(self) -> bool:
        return self.type in TYPES_STOCKES

    @property
    def a_choix(self) -> bool:
        return self.type in TYPES_A_CHOIX

    @property
    def multiple(self) -> bool:
        return self.type in (CHOIX_MULTIPLES, CHOIX_AUTRE)

    @property
    def codes_choix(self) -> tuple[str, ...]:
        return tuple(c.code for c in self.choix)

    @property
    def choix_proposes(self) -> tuple[Choix, ...]:
        """Choix offerts pour une nouvelle saisie (sans les choix anciens)."""
        return tuple(c for c in self.choix if not c.ancien)

    @property
    def codes_proposes(self) -> tuple[str, ...]:
        return tuple(c.code for c in self.choix_proposes)

    def choix_affiches(self, retenus) -> tuple[Choix, ...]:
        """Choix à afficher (formulaire, compte rendu) : les choix proposés, plus un choix
        ancien seulement s'il est retenu."""
        retenus = set(retenus or ())
        return tuple(c for c in self.choix if not c.ancien or c.code in retenus)

    @property
    def codes_etat(self) -> tuple[str, ...]:
        return tuple(c.code for c in self.etat)

    def libelle_choix(self, code: str) -> str:
        for c in self.choix:
            if c.code == code:
                return c.libelle
        raise KeyError(code)

    def libelle_etat(self, code: str) -> str:
        for c in self.etat:
            if c.code == code:
                return c.libelle
        raise KeyError(code)


@dataclass(frozen=True)
class Bloc:
    code: str
    libelle: str
    rubriques: tuple[Rubrique, ...]
    # Version 2 : intitulé et phrase du sous-groupe (stratégies d'adaptation : « Adaptation
    # des textures/de l’hydratation » — « Si accord médical, je propose… »).
    titre_sous_groupe: str = ""
    phrase: str = ""


@dataclass(frozen=True)
class Schema:
    version: int
    titre: str
    blocs: tuple[Bloc, ...]
    # Version 5 (décision D134) : le trouble (dysphagie ou presbyphagie) est exigé pour
    # finaliser, jamais déduit ; la presbyphagie n'a pas de degré de sévérité.
    trouble_exige: bool = False

    def __post_init__(self):
        codes = [r.code for r in self.rubriques]
        if len(codes) != len(set(codes)):
            raise ValueError("code de rubrique en double dans le schéma")

    @property
    def rubriques(self) -> tuple[Rubrique, ...]:
        return tuple(r for b in self.blocs for r in b.rubriques)

    @property
    def rubriques_stockees(self) -> tuple[Rubrique, ...]:
        return tuple(r for r in self.rubriques if r.stockee)

    def rubrique(self, code: str) -> Rubrique:
        for r in self.rubriques:
            if r.code == code:
                return r
        raise KeyError(code)

    def bloc_de(self, code: str) -> Bloc:
        for b in self.blocs:
            if any(r.code == code for r in b.rubriques):
                return b
        raise KeyError(code)


def _c(*paires: tuple[str, str]) -> tuple[Choix, ...]:
    return tuple(Choix(code, libelle) for code, libelle in paires)


# --- Listes réutilisées -------------------------------------------------------------------

ETAT_REPAS = _c(("correcte", "Correcte"), ("alteree", "Altérée"))

PERTURBATIONS = _c(
    ("tonicite", "Tonicité"),
    ("amplitude", "Amplitude"),
    ("precision", "Précision"),
    ("vitesse", "Vitesse"),
)

DIFFICULTES_MISE_EN_BOUCHE = _c(
    ("membre_superieur", "Difficultés motrices d'un membre supérieur"),
    ("ouverture_fermeture", "Difficultés d'ouverture ou de fermeture de bouche"),
    ("grosses_quantites", "Trop grosses quantités"),
)

DIFFICULTES_DEGLUTITION = _c(
    ("garde_en_bouche", "Garde en bouche"),
    ("effort_avaler", "Effort pour avaler"),
    ("deglutitions_multiples", "Déglutitions multiples"),
    ("elevation_laryngee", "Élévation laryngée absente, réduite ou ralentie"),
    ("toux", "Toux directe ou secondaire"),
    ("hemmage_voix_mouillee", "Hemmage ou voix mouillée"),
    ("stases_buccales", "Stases buccales"),
    ("incontinence_labiale", "Incontinence labiale"),
    ("reflux_nasal", "Reflux nasal"),
    ("retard_declenchement", "Retard de déclenchement pharyngé"),
)


# --- Version 1 : annexe B du brief du 12/11/2026 ----------------------------------------------

TITRE_DEGLUTITION = "Bilan des fonctions oro-myo-faciales et de l'oralité / déglutition"

SCHEMA_V1 = Schema(
    version=1,
    titre=TITRE_DEGLUTITION,
    blocs=(
        Bloc("entete", "En-tête", (
            # Données communes : patient et acte (lus à la date du rendu), colonnes du bilan.
            # DÉCISION PROVISOIRE : les sept rubriques de l'en-tête sont obligatoires pour
            # finaliser (le brief dit « rubriques obligatoires de l'en-tête » sans les lister).
            Rubrique("patient", "Patient", COMMUN, obligatoire=True),
            Rubrique("naissance", "Date de naissance", COMMUN, obligatoire=True),
            Rubrique("type_bilan", "Type de bilan", COMMUN, obligatoire=True),
            Rubrique("date_bilan", "Date du bilan", COMMUN, obligatoire=True),
            Rubrique("cotation", "Cotation", COMMUN, obligatoire=True),
            Rubrique("indications", "Indications", COMMUN, obligatoire=True),
            Rubrique("destinataire", "Destinataire", COMMUN, obligatoire=True),
        )),
        Bloc("observations_generales", "Observations générales", (
            # Donnée commune à tous les bilans (§6.9) : texte libre, colonne du bilan.
            Rubrique("observations_generales", "Observations générales", COMMUN),
            # DÉCISION PROVISOIRE : choix unique ou multiples déduit du sens de chaque
            # rubrique (l'annexe B ne le précise pas).
            Rubrique("installation", "Installation", CHOIX_UNIQUE, _c(
                ("allonge", "Allongé"),
                ("assis_lit", "Assis au lit"),
                ("assis_fauteuil", "Assis au fauteuil"),
                ("assis_chaise", "Assis sur chaise"),
            )),
            Rubrique("posture", "Posture", CHOIX_MULTIPLES, _c(
                ("droite", "Droite"),
                ("penchee", "Penchée"),
                ("extension", "En extension"),
                ("flexion", "Flexion"),
                ("voutee", "Voûtée"),
            )),
            Rubrique("type_alimentation", "Type d'alimentation", TEXTE),
            Rubrique("mode_alimentation", "Mode d'alimentation", CHOIX_MULTIPLES, _c(
                ("orale", "Orale"),
                ("per_os", "Per os"),
                ("sng", "SNG"),
                ("gastrostomie_jejunostomie", "Gastrostomie ou jéjunostomie"),
            )),
            Rubrique("respiration", "Respiration", CHOIX_UNIQUE, _c(
                ("normale", "Normale"),
                ("encombrements", "Encombrements"),
            )),
            Rubrique("vigilance", "Vigilance", CHOIX_UNIQUE, _c(
                ("normale", "Normale"),
                ("somnolence", "Somnolence"),
            )),
            Rubrique("paralysie_faciale", "Paralysie faciale", CHOIX_MULTIPLES, _c(
                ("droite", "Droite"),
                ("gauche", "Gauche"),
                ("totale", "Totale"),
                ("tiers_inferieur", "Tiers inférieur"),
                ("non_observee", "Non observée"),
            )),
            Rubrique("dissociation_auto_volontaire", "Dissociation auto-volontaire",
                     CHOIX_UNIQUE, _c(
                         ("presence", "Présence"),
                         ("non_observee", "Non observée"),
                     )),
            Rubrique("canule", "Canule", CHOIX_UNIQUE, _c(
                ("presence", "Présence"),
                ("absence", "Absence"),
            )),
            Rubrique("toux_volontaire", "Toux volontaire", CHOIX_UNIQUE, _c(
                ("efficace", "Efficace"),
                ("non_efficace", "Non efficace"),
                ("non_obtenue", "Non obtenue"),
            )),
            Rubrique("toux_reflexe", "Toux réflexe", CHOIX_UNIQUE, _c(
                ("presence", "Présence"),
                ("non_observee", "Non observée"),
                ("diminuee", "Diminuée"),
            )),
            Rubrique("dentition", "Dentition", CHOIX_MULTIPLES, _c(
                ("correcte", "Correcte"),
                ("edentement", "Édentement"),
                ("absente", "Absente"),
                ("appareil_haut_bas", "Appareil dentaire haut et bas"),
            )),
        )),
        # Une rubrique par zone, perturbations au choix (« par zone » dans l'annexe B).
        # DÉCISION PROVISOIRE : pas de choix « aucune perturbation » (l'annexe B n'en prévoit
        # pas) : une zone sans perturbation se précise dans son commentaire.
        Bloc("motricite_bucco_faciale", "Motricité bucco-faciale", (
            Rubrique("motricite_levres", "Lèvres", CHOIX_MULTIPLES, PERTURBATIONS),
            Rubrique("motricite_mandibule", "Mandibule", CHOIX_MULTIPLES, PERTURBATIONS),
            Rubrique("motricite_langue", "Langue", CHOIX_MULTIPLES, PERTURBATIONS),
            Rubrique("motricite_joues", "Joues", CHOIX_MULTIPLES, PERTURBATIONS),
        )),
        Bloc("commentaires_specifiques", "Commentaires spécifiques", (
            Rubrique("commentaire_specifique", "Commentaire", TEXTE),
        )),
        # DÉCISION PROVISOIRE : « solides et liquides » lu comme deux observations
        # distinctes (une rubrique pour les solides, une pour les liquides).
        Bloc("observations_repas", "Observations au repas", (
            Rubrique("mise_en_bouche_solides", "Mise en bouche — solides", CHOIX_AUTRE,
                     DIFFICULTES_MISE_EN_BOUCHE, etat=ETAT_REPAS),
            Rubrique("mise_en_bouche_liquides", "Mise en bouche — liquides", CHOIX_AUTRE,
                     DIFFICULTES_MISE_EN_BOUCHE, etat=ETAT_REPAS),
            Rubrique("mastication", "Mastication", CHOIX_AUTRE, _c(
                ("ralentie", "Ralentie"),
                ("asymetrique", "Asymétrique"),
                ("peu_efficace", "Peu efficace"),
                ("absente", "Absente"),
            ), etat=ETAT_REPAS),
            Rubrique("deglutition_solides", "Déglutition — solides", CHOIX_MULTIPLES,
                     DIFFICULTES_DEGLUTITION, etat=ETAT_REPAS),
            Rubrique("deglutition_liquides", "Déglutition — liquides", CHOIX_MULTIPLES,
                     DIFFICULTES_DEGLUTITION, etat=ETAT_REPAS),
        )),
        Bloc("diagnostic", "Diagnostic orthophonique", (
            # DÉCISION PROVISOIRE : l'annexe B ne donne pas l'échelle de sévérité ;
            # trois niveaux provisoires, à remplacer par ceux du modèle de l'orthophoniste.
            Rubrique("severite_dysphagie", "Sévérité de la dysphagie", CHOIX_UNIQUE, _c(
                ("legere", "Légère"),
                ("moderee", "Modérée"),
                ("severe", "Sévère"),
            )),
            Rubrique("defauts_retenus", "Défauts retenus", CHOIX_MULTIPLES, _c(
                ("transport_larynge", "Transport laryngé"),
                ("vidange_buccale", "Vidange buccale"),
                ("protection_voies_aeriennes", "Protection des voies aériennes"),
                ("mastication", "Mastication"),
                ("mecanisme_expulsion", "Mécanisme d'expulsion"),
                ("motricite_bucco_faciale", "Motricité bucco-faciale"),
                ("declenchement_pharynge", "Déclenchement pharyngé"),
                ("mise_en_bouche", "Mise en bouche"),
                ("installation_posture", "Installation ou posture"),
                ("pathologie_risque", "Pathologie à risque de fausses routes"),
                ("troubles_cognitifs", "Troubles cognitifs"),
                ("antecedents", "Antécédents de fausses routes ou de pneumopathies"),
            ), precisions=True),
        )),
        # « Choix alignés sur la fiche-patient » : les codes des choix sont ceux des
        # pictogrammes de l'annexe C (table de correspondance dans fiche.py).
        # DÉCISION PROVISOIRE : répartition des douze rubriques de la fiche entre les dix
        # stratégies (le brief ne la donne pas) : « autres boissons » = aides spécifiques à
        # la boisson ; « manœuvres » = commentaires spécifiques de la fiche ; « autres
        # stratégies » = aides spécifiques au repas, autonomie, plaisir alimentaire.
        Bloc("strategies", "Stratégies d'adaptation", (
            # DÉCISION PROVISOIRE : « trois niveaux de texture, libellés à fournir » ;
            # libellés provisoires normale / hachée / mixée.
            Rubrique("texture", "Texture", CHOIX_UNIQUE, _c(
                ("texture_normale", "Texture normale"),
                ("texture_hachee", "Texture hachée"),
                ("texture_mixee", "Texture mixée"),
            )),
            Rubrique("hydratation", "Hydratation", CHOIX_MULTIPLES, _c(
                ("eau_plate", "Eau plate"),
                ("eau_gazeuse", "Eau gazeuse"),
                ("eau_gelifiee", "Eau gélifiée"),
                ("liquides_epaissis", "Tout liquide à épaissir"),
            )),
            Rubrique("pain", "Pain", CHOIX_MULTIPLES, _c(
                ("pain_normal", "Normal ou baguette"),
                ("pain_de_mie", "Pain de mie"),
                ("pas_de_pain", "Pas de pain"),
                ("pain_petits_morceaux", "Coupé en petits morceaux"),
            )),
            Rubrique("medicaments", "Médicaments", CHOIX_MULTIPLES, _c(
                ("medicaments_ecrases", "Écrasés ou pilés"),
                ("medicaments_entiers", "Entiers"),
                ("medicaments_secables", "Sécables ou coupés"),
                ("medicaments_un_par_un", "Un par un dans la compote à la petite cuillère"),
            )),
            Rubrique("potages", "Potages", CHOIX_MULTIPLES, _c(
                ("potage_normal", "Normal"),
                ("potage_epaissi", "Épaissi"),
                ("potage_verre_paille", "Au verre à paille avec couvercle"),
            )),
            Rubrique("autres_boissons", "Autres boissons", CHOIX_MULTIPLES, _c(
                ("paille_coudee", "Paille coudée"),
                ("verre_couvercle_paille", "Verre avec couvercle et paille coudée intégrée"),
                ("verre_echancrure", "Verre à échancrure nasale"),
                ("verre_canard", "Verre canard"),
            )),
            Rubrique("aliments_a_eviter", "Aliments à éviter", CHOIX_MULTIPLES, _c(
                ("dispersibles", "Dispersibles sans sauce nappante"),
                ("doubles_textures", "Doubles textures"),
                ("friables", "Aliments friables"),
            )),
            Rubrique("postures", "Postures", CHOIX_MULTIPLES, _c(
                ("tete_flechie", "Tête fléchie"),
                ("dos_droit", "Dos droit à 90°"),
                ("tetiere", "Têtière et tête droite"),
            )),
            Rubrique("manoeuvres", "Manœuvres", CHOIX_MULTIPLES, _c(
                ("tousser_apres_boire", "Faire tousser volontairement après avoir bu"),
                ("hygiene_buccale", "Hygiène intra-buccale quotidienne stricte"),
                ("frazier", "Frazier Water Protocol"),
            )),
            Rubrique("autres_strategies", "Autres stratégies", CHOIX_MULTIPLES, _c(
                ("petite_cuillere", "Petite cuillère"),
                ("couverts_ergonomiques", "Couverts ergonomiques"),
                ("tour_assiette", "Tour d'assiette"),
                ("en_autonomie", "En autonomie"),
                ("sous_surveillance", "Sous surveillance"),
                ("demi_tasse_cafe", "Demi-tasse de café ou autre boisson appréciée"),
                ("petits_morceaux_mous", "Petits morceaux mous"),
            )),
        )),
        # Données communes à tous les bilans (§6.9).
        Bloc("conclusion", "Conclusion", (
            Rubrique("conclusion", "Conclusion", COMMUN),
            Rubrique("projet_therapeutique", "Projet thérapeutique", COMMUN),
        )),
        Bloc("pied", "Pied de page", (
            Rubrique("remise_equipe", "Remise à l'équipe soignante", PIED),
            Rubrique("confidentialite", "Mention de confidentialité", PIED),
            Rubrique("signature", "Signature", PIED),
        )),
    ),
)

# --- Version 2 : modèle de compte rendu fourni par l'utilisateur (décision D50) ------------
#
# Mêmes codes de rubrique et de choix que la version 1 (rien n'est renommé ni retiré : un
# bilan saisi en version 1 se relit tel quel, et la fiche-patient s'appuie sur ces codes) ;
# libellés recopiés du modèle (`templates/bilans/crbo.docx`, hors git), praxies évaluées
# de chaque zone, découpage du tableau des observations au repas (lignes, colonnes
# SOLIDES / LIQUIDES), intitulés du diagnostic et phrase des stratégies d'adaptation.

ETAT_REPAS_V2 = ETAT_REPAS

DIFFICULTES_MISE_EN_BOUCHE_V2 = _c(
    ("membre_superieur", "Difficultés motrices d’un membre supérieur"),
    ("ouverture_fermeture", "Difficultés d’ouverture / fermeture de bouche"),
    ("grosses_quantites", "Trop grosses quantités en bouche"),
)

DIFFICULTES_DEGLUTITION_V2 = _c(
    ("garde_en_bouche", "Le patient garde en bouche"),
    ("effort_avaler", "Le patient fait un effort pour avaler"),
    ("deglutitions_multiples", "Déglutitions multiples"),
    ("elevation_laryngee", "Elévation laryngée : absente / réduite / ralentie"),
    ("toux", "Toux : directe / secondaire"),
    ("hemmage_voix_mouillee", "Hemmage / Voix mouillée"),
    ("stases_buccales", "Stases buccales après déglutition"),
    ("incontinence_labiale", "Incontinence labiale"),
    ("reflux_nasal", "Reflux nasal"),
    ("retard_declenchement", "Retard de déclenchement pharyngé"),
)

PRAXIES_LEVRES = ("Pincement", "arrondir", "protrusion (baiser)", "étirement (sourire)",
                  "siffler", "/papapa/")
PRAXIES_MANDIBULE = ("Ouverture", "fermeture", "mouvements diduction",
                     "mouvements mastication")
PRAXIES_LANGUE = ("Tirer", "vers le haut", "vers le bas", "droite", "gauche", "reculer",
                  "balayage palais", "claquer", "lécher lèvres")
PRAXIES_JOUES = ("Gonfler", "creuser")

ADAPTATION = "adaptation"

SCHEMA_V2 = Schema(
    version=2,
    titre=TITRE_DEGLUTITION,
    blocs=(
        Bloc("entete", "Informations & Contexte", (
            Rubrique("patient", "Patient", COMMUN, obligatoire=True),
            Rubrique("naissance", "Naissance", COMMUN, obligatoire=True),
            Rubrique("type_bilan", "Type de bilan", COMMUN, obligatoire=True),
            Rubrique("date_bilan", "Date du bilan", COMMUN, obligatoire=True),
            Rubrique("cotation", "Facturation", COMMUN, obligatoire=True),
            Rubrique("indications", "Indications", COMMUN, obligatoire=True),
            Rubrique("destinataire", "Destinataire", COMMUN, obligatoire=True),
        )),
        Bloc("observations_generales", "Observations générales et clinique", (
            Rubrique("observations_generales", "Observations générales", COMMUN),
            Rubrique("installation", "Installation", CHOIX_UNIQUE, _c(
                ("allonge", "Allongé"),
                ("assis_lit", "Assis au lit"),
                ("assis_fauteuil", "Assis au fauteuil"),
                ("assis_chaise", "Assis sur chaise"),
            )),
            Rubrique("posture", "Posture", CHOIX_MULTIPLES, _c(
                ("droite", "Droite"),
                ("penchee", "Penchée"),
                ("extension", "En extension"),
                ("flexion", "Flexion"),
                ("voutee", "Voûtée"),
            )),
            Rubrique("type_alimentation", "Type d’alimentation", TEXTE),
            Rubrique("mode_alimentation", "Mode d’alimentation", CHOIX_MULTIPLES, _c(
                ("orale", "Orale"),
                ("per_os", "Per-os"),
                ("sng", "SNG"),
                ("gastrostomie_jejunostomie", "Gastrostomie / Jéjunostomie"),
            )),
            Rubrique("respiration", "Respiration", CHOIX_UNIQUE, _c(
                ("normale", "Normale"),
                ("encombrements", "Encombrements"),
            )),
            Rubrique("vigilance", "Vigilance", CHOIX_UNIQUE, _c(
                ("normale", "Normale"),
                ("somnolence", "Somnolence"),
            )),
            Rubrique("paralysie_faciale", "Paralysie faciale", CHOIX_MULTIPLES, _c(
                ("droite", "Droite"),
                ("gauche", "Gauche"),
                ("totale", "Totale"),
                ("tiers_inferieur", "⅓ inférieur"),
                ("non_observee", "Non observé"),
            )),
            Rubrique("dissociation_auto_volontaire", "Dissociation auto-volontaire",
                     CHOIX_UNIQUE, _c(
                         ("presence", "Présence"),
                         ("non_observee", "Non observée"),
                     )),
            Rubrique("canule", "Canule", CHOIX_UNIQUE, _c(
                ("presence", "Présence"),
                ("absence", "Absence"),
            )),
            Rubrique("toux_volontaire", "Toux volontaire", CHOIX_UNIQUE, _c(
                ("efficace", "Efficace"),
                ("non_efficace", "Non efficace"),
                ("non_obtenue", "Non obtenue"),
            )),
            Rubrique("toux_reflexe", "Toux réflexe", CHOIX_UNIQUE, _c(
                ("presence", "Présence"),
                ("non_observee", "Non observée"),
                ("diminuee", "Diminuée"),
            )),
            Rubrique("dentition", "Dentition", CHOIX_MULTIPLES, _c(
                ("correcte", "Correcte"),
                ("edentement", "Edentement"),
                ("absente", "Absente"),
                ("appareil_haut_bas", "App Dentaire haut+bas"),
            )),
        )),
        Bloc("motricite_bucco_faciale", "Motricité bucco-faciale", (
            Rubrique("motricite_levres", "Lèvres", CHOIX_MULTIPLES, PERTURBATIONS,
                     praxies=PRAXIES_LEVRES),
            Rubrique("motricite_mandibule", "Mandibule", CHOIX_MULTIPLES, PERTURBATIONS,
                     praxies=PRAXIES_MANDIBULE),
            Rubrique("motricite_langue", "Langue", CHOIX_MULTIPLES, PERTURBATIONS,
                     praxies=PRAXIES_LANGUE),
            Rubrique("motricite_joues", "Joues", CHOIX_MULTIPLES, PERTURBATIONS,
                     praxies=PRAXIES_JOUES),
        )),
        Bloc("commentaires_specifiques", "Commentaires spécifiques", (
            Rubrique("commentaire_specifique", "Commentaire", TEXTE),
        )),
        # Tableau du modèle : une ligne par observation, l'état (correcte ou altérée)
        # en colonne SOLIDES puis LIQUIDES, les difficultés en dernière colonne.
        Bloc("observations_repas", "Observations au repas", (
            Rubrique("mise_en_bouche_solides", "Mise en bouche — solides", CHOIX_AUTRE,
                     DIFFICULTES_MISE_EN_BOUCHE_V2, etat=ETAT_REPAS_V2,
                     ligne="Mise en bouche", colonne="solides"),
            Rubrique("mise_en_bouche_liquides", "Mise en bouche — liquides", CHOIX_AUTRE,
                     DIFFICULTES_MISE_EN_BOUCHE_V2, etat=ETAT_REPAS_V2,
                     ligne="Mise en bouche", colonne="liquides"),
            Rubrique("mastication", "Mastication", CHOIX_AUTRE, _c(
                ("ralentie", "Ralentie"),
                ("asymetrique", "Asymétrique"),
                ("peu_efficace", "Inefficace / peu efficace / efficacité altérée"),
                ("absente", "Absente"),
            ), etat=ETAT_REPAS_V2, ligne="Mastication", colonne="solides"),
            Rubrique("deglutition_solides", "Déglutition — solides", CHOIX_MULTIPLES,
                     DIFFICULTES_DEGLUTITION_V2, etat=ETAT_REPAS_V2,
                     ligne="Déglutition", colonne="solides"),
            Rubrique("deglutition_liquides", "Déglutition — liquides", CHOIX_MULTIPLES,
                     DIFFICULTES_DEGLUTITION_V2, etat=ETAT_REPAS_V2,
                     ligne="Déglutition", colonne="liquides"),
        )),
        Bloc("diagnostic", "Diagnostic Orthophonique", (
            # DÉCISION PROVISOIRE : le modèle montre « Sévérité de la dysphagie : Légère »
            # sans lister l'échelle ; les trois niveaux de la version 1 sont gardés.
            Rubrique("severite_dysphagie", "Sévérité de la dysphagie", CHOIX_UNIQUE, _c(
                ("legere", "Légère"),
                ("moderee", "Modérée"),
                ("severe", "Sévère"),
            )),
            Rubrique("defauts_retenus", "Défauts retenus", CHOIX_MULTIPLES, _c(
                ("transport_larynge", "Défaut de transport laryngé (ascension laryngée)"),
                ("vidange_buccale", "Défaut de vidange buccale"),
                ("protection_voies_aeriennes", "Défaut de protection des voies aériennes"),
                ("mastication", "Défaut de mastication"),
                ("mecanisme_expulsion", "Défaut de mécanisme d’expulsion"),
                ("motricite_bucco_faciale", "Défaut de motricité bucco-faciale impactant"),
                ("declenchement_pharynge", "Retard de déclenchement pharyngé"),
                ("mise_en_bouche", "Défaut de mise en bouche"),
                ("installation_posture", "Défaut d’installation / posture"),
                ("pathologie_risque", "Pathologie à risques de fausses routes"),
                ("troubles_cognitifs", "Troubles cognitifs"),
                ("antecedents", "Antécédents de fausses routes / pneumopathies"),
            ), precisions=True),
        )),
        # Ordre du modèle : texture, hydratation, pain, médicaments, aliments à éviter sous
        # « Adaptation des textures/de l’hydratation », puis postures, manœuvres, autres
        # stratégies. Potages et autres boissons (absents du modèle, nécessaires à la
        # fiche-patient) restent dans le sous-groupe, après les rubriques du modèle.
        Bloc("strategies", "Stratégies d’adaptation", (
            Rubrique("texture", "Texture", CHOIX_UNIQUE, _c(
                ("texture_normale", "Texture normale"),
                ("texture_hachee", "Texture hachée"),
                ("texture_mixee", "Texture mixée"),
            ), sous_groupe=ADAPTATION),
            Rubrique("hydratation", "Hydratation", CHOIX_MULTIPLES, _c(
                ("eau_plate", "Eau plate"),
                ("eau_gazeuse", "Eau gazeuse"),
                ("eau_gelifiee", "Eau gélifiée"),
                ("liquides_epaissis", "Tout liquide à épaissir"),
            ), sous_groupe=ADAPTATION),
            Rubrique("pain", "Pain", CHOIX_MULTIPLES, _c(
                ("pain_normal", "Normal ou baguette"),
                ("pain_de_mie", "Pain de mie"),
                ("pas_de_pain", "Pas de pain"),
                ("pain_petits_morceaux", "Coupé en petits morceaux"),
            ), sous_groupe=ADAPTATION),
            Rubrique("medicaments", "Médicaments", CHOIX_MULTIPLES, _c(
                ("medicaments_ecrases", "Écrasés ou pilés"),
                ("medicaments_entiers", "Entiers"),
                ("medicaments_secables", "Sécables ou coupés"),
                ("medicaments_un_par_un", "Un par un dans la compote à la petite cuillère"),
            ), sous_groupe=ADAPTATION),
            Rubrique("aliments_a_eviter", "Aliments à éviter", CHOIX_MULTIPLES, _c(
                ("dispersibles", "Dispersibles sans sauce nappante"),
                ("doubles_textures", "Doubles textures"),
                ("friables", "Aliments friables"),
            ), sous_groupe=ADAPTATION),
            Rubrique("potages", "Potages", CHOIX_MULTIPLES, _c(
                ("potage_normal", "Normal"),
                ("potage_epaissi", "Épaissi"),
                ("potage_verre_paille", "Au verre à paille avec couvercle"),
            ), sous_groupe=ADAPTATION),
            Rubrique("autres_boissons", "Autres boissons", CHOIX_MULTIPLES, _c(
                ("paille_coudee", "Paille coudée"),
                ("verre_couvercle_paille", "Verre avec couvercle et paille coudée intégrée"),
                ("verre_echancrure", "Verre à échancrure nasale"),
                ("verre_canard", "Verre canard"),
            ), sous_groupe=ADAPTATION),
            Rubrique("postures", "Postures", CHOIX_MULTIPLES, _c(
                ("tete_flechie", "Tête fléchie"),
                ("dos_droit", "Dos droit à 90°"),
                ("tetiere", "Têtière et tête droite"),
            )),
            Rubrique("manoeuvres", "Manœuvres", CHOIX_MULTIPLES, _c(
                ("tousser_apres_boire", "Faire tousser volontairement après avoir bu"),
                ("hygiene_buccale", "Hygiène intra-buccale quotidienne stricte"),
                ("frazier", "Frazier Water Protocol"),
            )),
            Rubrique("autres_strategies", "Autres stratégies", CHOIX_MULTIPLES, _c(
                ("petite_cuillere", "Petite cuillère"),
                ("couverts_ergonomiques", "Couverts ergonomiques"),
                ("tour_assiette", "Tour d'assiette"),
                ("en_autonomie", "En autonomie"),
                ("sous_surveillance", "Sous surveillance"),
                ("demi_tasse_cafe", "Demi-tasse de café ou autre boisson appréciée"),
                ("petits_morceaux_mous", "Petits morceaux mous"),
            )),
        ), titre_sous_groupe="Adaptation des textures/de l’hydratation",
           phrase="Si accord médical, je propose les adaptations suivantes"),
        # Données communes (brief §6.9) : absentes du modèle, placées dans la case grise
        # à droite du diagnostic quand elles sont remplies.
        Bloc("conclusion", "Conclusion", (
            Rubrique("conclusion", "Conclusion", COMMUN),
            Rubrique("projet_therapeutique", "Projet thérapeutique", COMMUN),
        )),
        Bloc("pied", "Remise et signature", (
            Rubrique("remise_equipe", "Remise à l’équipe soignante", PIED),
            Rubrique("confidentialite", "Mention de confidentialité", PIED),
            Rubrique("signature", "Signature", PIED),
        )),
    ),
)


# --- Version 3 : toux directe et toux secondaire séparées (décision D84, 15/11/2026) --------
#
# « Il faut mettre les 6 combinaisons, il faut pouvoir cocher toux direct et toux secondaire
# pour les liquides et solides. » Le choix unique « Toux : directe / secondaire » devient
# deux choix, cochables chacun pour les solides et pour les liquides. L'ancien choix reste
# connu (``ancien=True``) : un bilan qui le portait le garde, lisible avec son libellé
# d'origine, jusqu'à ce que l'orthophoniste le remplace. Tout le reste est identique à la
# version 2 (mêmes codes, mêmes libellés, même mise en page).


def _remplacer_toux(choix: tuple[Choix, ...]) -> tuple[Choix, ...]:
    resultat = []
    for c in choix:
        if c.code == "toux":
            resultat += [Choix("toux_directe", "Toux directe"),
                         Choix("toux_secondaire", "Toux secondaire"),
                         replace(c, ancien=True)]
        else:
            resultat.append(c)
    return tuple(resultat)


DIFFICULTES_DEGLUTITION_V3 = _remplacer_toux(DIFFICULTES_DEGLUTITION_V2)


def _derivee(base: Schema, version: int, choix: dict[str, tuple[Choix, ...]]) -> Schema:
    """Copie d'un schéma où seules les listes de choix des rubriques citées changent."""
    return Schema(version=version, titre=base.titre, blocs=tuple(
        replace(bloc, rubriques=tuple(replace(r, choix=choix[r.code]) if r.code in choix
                                      else r for r in bloc.rubriques))
        for bloc in base.blocs))


SCHEMA_V3 = _derivee(SCHEMA_V2, 3, {
    "deglutition_solides": DIFFICULTES_DEGLUTITION_V3,
    "deglutition_liquides": DIFFICULTES_DEGLUTITION_V3,
})

# --- Version 4 : dysphagie ou presbyphagie, cinq degrés de sévérité (décision D104, 22/11) --
#
# « C'est soit il a une dysphagie, soit il a une presbyphagie » ; « il faut rajouter des
# degrés "léger à modéré" et "modéré à sévère", donc ça fait 5 niveaux ». Le diagnostic porte
# deux choix : la NATURE du trouble (un seul des deux), puis sa SÉVÉRITÉ (cinq degrés, les
# mêmes pour les deux troubles). Le compte rendu n'écrit que le trouble retenu, suivi de sa
# sévérité : « Dysphagie légère à modérée », « Presbyphagie modérée » ; jamais l'autre.
#
# Codes stables : la sévérité garde son code ``severite_dysphagie`` et ses trois codes
# d'origine (``legere``, ``moderee``, ``severe``) ; deux degrés s'intercalent. Un bilan
# d'une version précédente (sans nature) se lit « dysphagie ». Tout le reste est identique
# à la version 3.

NATURE_TROUBLE = "nature_trouble"
SEVERITE = "severite_dysphagie"
DYSPHAGIE = "dysphagie"
PRESBYPHAGIE = "presbyphagie"

NATURES_TROUBLE = _c((DYSPHAGIE, "Dysphagie"), (PRESBYPHAGIE, "Presbyphagie"))
SEVERITES_V4 = _c(
    ("legere", "Légère"),
    ("legere_a_moderee", "Légère à modérée"),
    ("moderee", "Modérée"),
    ("moderee_a_severe", "Modérée à sévère"),
    ("severe", "Sévère"),
)


def _diagnostic_v4(bloc: Bloc) -> Bloc:
    rubriques = []
    for r in bloc.rubriques:
        if r.code == SEVERITE:
            rubriques.append(Rubrique(NATURE_TROUBLE, "Trouble", CHOIX_UNIQUE, NATURES_TROUBLE,
                                      avec_commentaire=False))
            rubriques.append(replace(r, libelle="Sévérité", choix=SEVERITES_V4))
        else:
            rubriques.append(r)
    return replace(bloc, rubriques=tuple(rubriques))


SCHEMA_V4 = Schema(version=4, titre=SCHEMA_V3.titre, blocs=tuple(
    _diagnostic_v4(b) if b.code == "diagnostic" else b for b in SCHEMA_V3.blocs))

# --- Version 5 : le trouble est exigé, la presbyphagie n'a pas de degré (décision D134, 23/11) -
#
# « Le logiciel doit exiger le choix du trouble. La presbyphagie n'a pas d'échelle,
# contrairement à la dysphagie qui en a 5. » Mêmes rubriques, mêmes codes et mêmes choix que
# la version 4 ; ce qui change :
#
# - le trouble n'est plus jamais déduit (la version 4 lisait « dysphagie » quand seul un degré
#   était coché) : tant qu'il n'est pas choisi, et pour une dysphagie tant que son degré ne
#   l'est pas, le compte rendu ne peut pas être finalisé (``manques_diagnostic``) ;
# - un degré n'est permis que pour une dysphagie : « presbyphagie » avec un degré est refusé
#   par ``valider`` ; choisir « presbyphagie » efface le degré déjà coché (le commentaire du
#   diagnostic, rangé avec la sévérité, reste) ;
# - la sévérité reprend le libellé du modèle : « Sévérité de la dysphagie ».
#
# Les comptes rendus finalisés en version 4 gardent leur version (leur PDF est archivé).

LIBELLE_SEVERITE_V5 = "Sévérité de la dysphagie"

SCHEMA_V5 = Schema(version=5, titre=SCHEMA_V4.titre, trouble_exige=True, blocs=tuple(
    replace(b, rubriques=tuple(replace(r, libelle=LIBELLE_SEVERITE_V5) if r.code == SEVERITE
                               else r for r in b.rubriques)) if b.code == "diagnostic" else b
    for b in SCHEMA_V4.blocs))

SCHEMAS: dict[int, Schema] = {1: SCHEMA_V1, 2: SCHEMA_V2, 3: SCHEMA_V3, 4: SCHEMA_V4,
                              5: SCHEMA_V5}
VERSION_COURANTE = 5

# Ce que le refus de finaliser cite, en mots simples (décision D134) ; l'écran du bilan le
# précise sous les boutons du diagnostic.
MANQUE_TROUBLE = "Trouble (dysphagie ou presbyphagie)"
MANQUE_SEVERITE = "Sévérité de la dysphagie"
MESSAGE_PRESBYPHAGIE_SANS_DEGRE = ("La presbyphagie n'a pas de degré : pour choisir une "
                                   "sévérité, cochez d'abord « Dysphagie ».")


class VersionInconnue(KeyError):
    pass


def schema(version: int | None = None) -> Schema:
    """Schéma d'une version (la version courante par défaut)."""
    version = VERSION_COURANTE if version is None else version
    try:
        return SCHEMAS[version]
    except (KeyError, TypeError):
        raise VersionInconnue(f"version de schéma inconnue : {version!r}") from None


# --- Validation ---------------------------------------------------------------------------


def _cles_permises(rubrique: Rubrique) -> set[str]:
    cles = {"choix", "commentaire"}
    if rubrique.type == CHOIX_AUTRE:
        cles.add("autre")
    if rubrique.etat:
        cles.add("etat")
    if rubrique.precisions:
        cles.add("precisions")
    return cles


def _erreur_texte(valeur, ou: str) -> list[str]:
    if not isinstance(valeur, str):
        return [f"{ou} : texte attendu"]
    if len(valeur) > LONGUEUR_TEXTE_MAX:
        return [f"{ou} : texte trop long ({LONGUEUR_TEXTE_MAX} caractères au plus)"]
    return []


def valider_rubrique(rubrique: Rubrique, valeur) -> list[str]:
    """Erreurs de la valeur d'une rubrique stockée. Les messages ne citent que des codes
    du schéma, jamais une valeur reçue (texte saisi ou code inconnu)."""
    code = rubrique.code
    if not rubrique.stockee:
        return [f"{code} : rubrique commune, non stockée dans les rubriques du bilan"]
    if rubrique.type == TEXTE:
        return _erreur_texte(valeur, code)
    if not isinstance(valeur, dict):
        return [f"{code} : objet attendu"]
    erreurs = []
    inconnues = sorted(set(valeur) - _cles_permises(rubrique))
    if inconnues:
        erreurs.append(f"{code} : clé inconnue")
    choix = valeur.get("choix")
    if rubrique.type == CHOIX_UNIQUE:
        if choix not in (None, "") and not isinstance(choix, str):
            erreurs.append(f"{code} : un seul choix attendu")
        elif choix and choix not in rubrique.codes_choix:
            erreurs.append(f"{code} : choix hors liste")
        retenus = [choix] if isinstance(choix, str) and choix else []
    else:
        if choix is None:
            choix = []
        if not isinstance(choix, list) or not all(isinstance(c, str) for c in choix):
            erreurs.append(f"{code} : liste de choix attendue")
            retenus = []
        else:
            hors = [c for c in choix if c not in rubrique.codes_choix]
            if hors:
                erreurs.append(f"{code} : choix hors liste")
            if len(set(choix)) != len(choix):
                erreurs.append(f"{code} : choix en double")
            retenus = choix
    if "commentaire" in valeur:
        erreurs += _erreur_texte(valeur["commentaire"], f"{code}.commentaire")
    if "autre" in valeur and rubrique.type == CHOIX_AUTRE:
        erreurs += _erreur_texte(valeur["autre"], f"{code}.autre")
    if "etat" in valeur and rubrique.etat:
        etat = valeur["etat"]
        if etat not in (None, "") and (not isinstance(etat, str)
                                       or etat not in rubrique.codes_etat):
            erreurs.append(f"{code}.etat : choix hors liste")
    if "precisions" in valeur and rubrique.precisions:
        precisions = valeur["precisions"]
        if not isinstance(precisions, dict):
            erreurs.append(f"{code}.precisions : objet attendu")
        else:
            for cle, texte in precisions.items():
                if cle not in retenus:
                    erreurs.append(f"{code}.precisions : précision d'un choix non retenu")
                erreurs += _erreur_texte(texte, f"{code}.precisions")
    return erreurs


def valider(donnees, version: int) -> list[str]:
    """Erreurs des rubriques d'un bilan pour une version du schéma (liste vide si valide) :
    code inconnu, rubrique commune stockée par erreur, type incorrect, choix hors liste."""
    try:
        sch = schema(version)
    except VersionInconnue as erreur:
        return [str(erreur.args[0])]
    if not isinstance(donnees, dict):
        return ["les rubriques du bilan forment un objet JSON"]
    erreurs = []
    for code, valeur in donnees.items():
        try:
            rubrique = sch.rubrique(code)
        except KeyError:
            erreurs.append(f"rubrique inconnue : {code}")
            continue
        erreurs += valider_rubrique(rubrique, valeur)
    if not erreurs and degre_interdit(sch, donnees):
        erreurs.append(f"{SEVERITE} : pas de degré pour une presbyphagie")
    return erreurs


# --- Diagnostic (décisions D104 et D134) ----------------------------------------------------


def _choix_de(donnees, code: str) -> str | None:
    valeur = donnees.get(code) if isinstance(donnees, dict) else None
    choix = valeur.get("choix") if isinstance(valeur, dict) else None
    return choix if isinstance(choix, str) and choix else None


def nature_choisie(donnees) -> str | None:
    """Code du trouble coché (« dysphagie », « presbyphagie ») ou None."""
    return _choix_de(donnees, NATURE_TROUBLE)


def sans_degre(schema_bilan: Schema, nature: str | None) -> bool:
    """Vrai quand le trouble choisi n'a pas d'échelle de sévérité (version 5 : la
    presbyphagie)."""
    return schema_bilan.trouble_exige and nature == PRESBYPHAGIE


def degre_interdit(schema_bilan: Schema, donnees) -> bool:
    """Vrai si un degré est coché pour un trouble qui n'en a pas (D134)."""
    return (sans_degre(schema_bilan, nature_choisie(donnees))
            and _choix_de(donnees, SEVERITE) is not None)


def accorder_diagnostic(schema_bilan: Schema, donnees: dict) -> dict:
    """Copie des données où un degré coché pour une presbyphagie est retiré (le
    commentaire du diagnostic, rangé avec la sévérité, est gardé). Rien d'autre ne
    change ; données inchangées pour un schéma sans cette règle."""
    donnees = dict(donnees or {})
    if not degre_interdit(schema_bilan, donnees):
        return donnees
    severite = {k: v for k, v in donnees[SEVERITE].items() if k != "choix"}
    if severite:
        donnees[SEVERITE] = severite
    else:
        donnees.pop(SEVERITE)
    return donnees


def manques_diagnostic(schema_bilan: Schema, donnees) -> list[tuple[str, str]]:
    """(code, libellé) de ce qui manque au diagnostic pour finaliser (version 5) : le
    trouble, puis, pour une dysphagie, son degré. Liste vide pour les versions
    précédentes (le trouble n'y était pas exigé)."""
    if not schema_bilan.trouble_exige:
        return []
    nature = nature_choisie(donnees)
    if nature is None:
        return [(NATURE_TROUBLE, MANQUE_TROUBLE)]
    if nature == DYSPHAGIE and _choix_de(donnees, SEVERITE) is None:
        return [(SEVERITE, MANQUE_SEVERITE)]
    return []


# --- Normalisation et lecture ----------------------------------------------------------------


def normaliser(rubrique: Rubrique, valeur):
    """Valeur VALIDE remise en forme : textes nettoyés, choix dans l'ordre du schéma,
    précisions des seuls choix retenus. ``None`` si la rubrique est vide."""
    if rubrique.type == TEXTE:
        texte = (valeur or "").strip()
        return texte or None
    resultat = {}
    if rubrique.type == CHOIX_UNIQUE:
        if valeur.get("choix"):
            resultat["choix"] = valeur["choix"]
    else:
        retenus = set(valeur.get("choix") or [])
        ordonnes = [c for c in rubrique.codes_choix if c in retenus]
        if ordonnes:
            resultat["choix"] = ordonnes
        if rubrique.precisions:
            precisions = {c: (valeur.get("precisions") or {}).get(c, "").strip()
                          for c in ordonnes}
            precisions = {c: t for c, t in precisions.items() if t}
            if precisions:
                resultat["precisions"] = precisions
    if rubrique.etat and valeur.get("etat"):
        resultat["etat"] = valeur["etat"]
    if rubrique.type == CHOIX_AUTRE and (valeur.get("autre") or "").strip():
        resultat["autre"] = valeur["autre"].strip()
    if (valeur.get("commentaire") or "").strip():
        resultat["commentaire"] = valeur["commentaire"].strip()
    return resultat or None


def choix_retenus(rubrique: Rubrique, valeur) -> list[str]:
    """Codes des choix retenus d'une rubrique à choix (liste vide sinon)."""
    if not rubrique.a_choix or not isinstance(valeur, dict):
        return []
    choix = valeur.get("choix")
    if rubrique.type == CHOIX_UNIQUE:
        return [choix] if choix else []
    return list(choix or [])


def lignes_valeur(rubrique: Rubrique, valeur) -> list[str]:
    """Texte lisible d'une rubrique stockée, ligne par ligne ; liste vide si non
    renseignée. Sert au CRBO."""
    if valeur in (None, "", {}):
        return []
    if rubrique.type == TEXTE:
        return [valeur]
    lignes = []
    etat = valeur.get("etat")
    retenus = choix_retenus(rubrique, valeur)
    precisions = valeur.get("precisions") or {}
    libelles = []
    for code in retenus:
        libelle = rubrique.libelle_choix(code)
        if precisions.get(code):
            libelle = f"{libelle} ({precisions[code]})"
        libelles.append(libelle)
    if valeur.get("autre"):
        libelles.append(f"autre : {valeur['autre']}")
    if etat:
        tete = rubrique.libelle_etat(etat)
        lignes.append(f"{tete} — {', '.join(libelles)}" if libelles else tete)
    elif libelles:
        lignes.append(", ".join(libelles))
    if valeur.get("commentaire"):
        lignes.append(valeur["commentaire"])
    return lignes


def diagnostic(schema_bilan: Schema, donnees) -> dict:
    """Trouble retenu et sévérité d'un bilan (décisions D104 et D134).

    ``{"nature": code ou None, "severite": code ou None, "texte": "Dysphagie légère à
    modérée"}`` : le texte ne nomme que le trouble retenu, suivi de sa sévérité en
    minuscules ; vide quand le trouble n'est pas connu.

    Version 5 (D134) : le trouble n'est jamais déduit ; sans trouble choisi, le texte est
    vide (le compte rendu ne peut pas être finalisé) ; la presbyphagie s'écrit seule,
    sans degré (« Presbyphagie »).

    Versions 1 à 4 (comptes rendus déjà finalisés, PDF archivé) : lus comme ils ont été
    imprimés ; un bilan sans nature (versions 1 à 3), ou dont seule la sévérité est saisie
    (version 4), se lit « dysphagie » (libellé historique « Sévérité de la dysphagie »).
    """
    donnees = donnees if isinstance(donnees, dict) else {}
    resultat = {"nature": None, "severite": None, "texte": "", "libelle_nature": "",
                "libelle_severite": ""}
    libelle_nature = libelle_severite = ""
    try:
        rubrique = schema_bilan.rubrique(NATURE_TROUBLE)
    except KeyError:
        rubrique = None
    if rubrique is not None:
        retenus = choix_retenus(rubrique, donnees.get(NATURE_TROUBLE))
        if retenus and retenus[0] in rubrique.codes_choix:
            resultat["nature"] = retenus[0]
            libelle_nature = rubrique.libelle_choix(retenus[0])
    try:
        rubrique = schema_bilan.rubrique(SEVERITE)
    except KeyError:
        rubrique = None
    if rubrique is not None and not sans_degre(schema_bilan, resultat["nature"]):
        retenus = choix_retenus(rubrique, donnees.get(SEVERITE))
        if retenus and retenus[0] in rubrique.codes_choix:
            resultat["severite"] = retenus[0]
            libelle_severite = rubrique.libelle_choix(retenus[0])
    if schema_bilan.trouble_exige and not libelle_nature:
        # D134 : jamais déduit ; le degré éventuel reste connu, le texte reste vide.
        resultat["libelle_severite"] = libelle_severite.lower()
        return resultat
    if libelle_severite and not libelle_nature:
        resultat["nature"] = DYSPHAGIE
        libelle_nature = dict((c.code, c.libelle) for c in NATURES_TROUBLE)[DYSPHAGIE]
    resultat["libelle_nature"] = libelle_nature
    resultat["libelle_severite"] = libelle_severite.lower()
    if libelle_nature:
        resultat["texte"] = " ".join(p for p in (libelle_nature, libelle_severite.lower()) if p)
    return resultat
