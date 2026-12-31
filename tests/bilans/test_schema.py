"""Schéma versionné du bilan de déglutition (brief §8, annexe B) — sans donnée réelle."""
import pytest
from django.core.exceptions import ValidationError

from apps.bilans import schema as sch
from apps.bilans import services
from apps.bilans.models import BilanDeglutition

# Rubriques de l'annexe B, recopiées du brief dans l'ordre (bloc, libellé). Les données
# communes à tous les bilans (§6.9 : observations générales, conclusion, projet
# thérapeutique) sont à leur place. Une rubrique oubliée ou ajoutée au schéma fait échouer
# ce test.
ANNEXE_B = [
    ("En-tête", "Patient"),
    ("En-tête", "Date de naissance"),
    ("En-tête", "Type de bilan"),
    ("En-tête", "Date du bilan"),
    ("En-tête", "Cotation"),
    ("En-tête", "Indications"),
    ("En-tête", "Destinataire"),
    ("Observations générales", "Observations générales"),
    ("Observations générales", "Installation"),
    ("Observations générales", "Posture"),
    ("Observations générales", "Type d'alimentation"),
    ("Observations générales", "Mode d'alimentation"),
    ("Observations générales", "Respiration"),
    ("Observations générales", "Vigilance"),
    ("Observations générales", "Paralysie faciale"),
    ("Observations générales", "Dissociation auto-volontaire"),
    ("Observations générales", "Canule"),
    ("Observations générales", "Toux volontaire"),
    ("Observations générales", "Toux réflexe"),
    ("Observations générales", "Dentition"),
    ("Motricité bucco-faciale", "Lèvres"),
    ("Motricité bucco-faciale", "Mandibule"),
    ("Motricité bucco-faciale", "Langue"),
    ("Motricité bucco-faciale", "Joues"),
    ("Commentaires spécifiques", "Commentaire"),
    ("Observations au repas", "Mise en bouche — solides"),
    ("Observations au repas", "Mise en bouche — liquides"),
    ("Observations au repas", "Mastication"),
    ("Observations au repas", "Déglutition — solides"),
    ("Observations au repas", "Déglutition — liquides"),
    ("Diagnostic orthophonique", "Sévérité de la dysphagie"),
    ("Diagnostic orthophonique", "Défauts retenus"),
    ("Stratégies d'adaptation", "Texture"),
    ("Stratégies d'adaptation", "Hydratation"),
    ("Stratégies d'adaptation", "Pain"),
    ("Stratégies d'adaptation", "Médicaments"),
    ("Stratégies d'adaptation", "Potages"),
    ("Stratégies d'adaptation", "Autres boissons"),
    ("Stratégies d'adaptation", "Aliments à éviter"),
    ("Stratégies d'adaptation", "Postures"),
    ("Stratégies d'adaptation", "Manœuvres"),
    ("Stratégies d'adaptation", "Autres stratégies"),
    ("Conclusion", "Conclusion"),
    ("Conclusion", "Projet thérapeutique"),
    ("Pied de page", "Remise à l'équipe soignante"),
    ("Pied de page", "Mention de confidentialité"),
    ("Pied de page", "Signature"),
]

PERTURBATIONS = ("Tonicité", "Amplitude", "Précision", "Vitesse")
DEGLUTITION = (
    "Garde en bouche", "Effort pour avaler", "Déglutitions multiples",
    "Élévation laryngée absente, réduite ou ralentie", "Toux directe ou secondaire",
    "Hemmage ou voix mouillée", "Stases buccales", "Incontinence labiale", "Reflux nasal",
    "Retard de déclenchement pharyngé",
)
MISE_EN_BOUCHE = ("Difficultés motrices d'un membre supérieur",
                  "Difficultés d'ouverture ou de fermeture de bouche", "Trop grosses quantités")

# Choix de l'annexe B, recopiés du brief (stratégies : pictogrammes de l'annexe C).
CHOIX_ANNEXE_B = {
    "installation": ("Allongé", "Assis au lit", "Assis au fauteuil", "Assis sur chaise"),
    "posture": ("Droite", "Penchée", "En extension", "Flexion", "Voûtée"),
    "mode_alimentation": ("Orale", "Per os", "SNG", "Gastrostomie ou jéjunostomie"),
    "respiration": ("Normale", "Encombrements"),
    "vigilance": ("Normale", "Somnolence"),
    "paralysie_faciale": ("Droite", "Gauche", "Totale", "Tiers inférieur", "Non observée"),
    "dissociation_auto_volontaire": ("Présence", "Non observée"),
    "canule": ("Présence", "Absence"),
    "toux_volontaire": ("Efficace", "Non efficace", "Non obtenue"),
    "toux_reflexe": ("Présence", "Non observée", "Diminuée"),
    "dentition": ("Correcte", "Édentement", "Absente", "Appareil dentaire haut et bas"),
    "motricite_levres": PERTURBATIONS,
    "motricite_mandibule": PERTURBATIONS,
    "motricite_langue": PERTURBATIONS,
    "motricite_joues": PERTURBATIONS,
    "mise_en_bouche_solides": MISE_EN_BOUCHE,
    "mise_en_bouche_liquides": MISE_EN_BOUCHE,
    "mastication": ("Ralentie", "Asymétrique", "Peu efficace", "Absente"),
    "deglutition_solides": DEGLUTITION,
    "deglutition_liquides": DEGLUTITION,
    "severite_dysphagie": ("Légère", "Modérée", "Sévère"),  # provisoire
    "defauts_retenus": (
        "Transport laryngé", "Vidange buccale", "Protection des voies aériennes", "Mastication",
        "Mécanisme d'expulsion", "Motricité bucco-faciale", "Déclenchement pharyngé",
        "Mise en bouche", "Installation ou posture", "Pathologie à risque de fausses routes",
        "Troubles cognitifs", "Antécédents de fausses routes ou de pneumopathies",
    ),
    "texture": ("Texture normale", "Texture hachée", "Texture mixée"),  # provisoire
    "hydratation": ("Eau plate", "Eau gazeuse", "Eau gélifiée", "Tout liquide à épaissir"),
    "pain": ("Normal ou baguette", "Pain de mie", "Pas de pain", "Coupé en petits morceaux"),
    "medicaments": ("Écrasés ou pilés", "Entiers", "Sécables ou coupés",
                    "Un par un dans la compote à la petite cuillère"),
    "potages": ("Normal", "Épaissi", "Au verre à paille avec couvercle"),
    "autres_boissons": ("Paille coudée", "Verre avec couvercle et paille coudée intégrée",
                        "Verre à échancrure nasale", "Verre canard"),
    "aliments_a_eviter": ("Dispersibles sans sauce nappante", "Doubles textures",
                          "Aliments friables"),
    "postures": ("Tête fléchie", "Dos droit à 90°", "Têtière et tête droite"),
    "manoeuvres": ("Faire tousser volontairement après avoir bu",
                   "Hygiène intra-buccale quotidienne stricte", "Frazier Water Protocol"),
    "autres_strategies": ("Petite cuillère", "Couverts ergonomiques", "Tour d'assiette",
                          "En autonomie", "Sous surveillance",
                          "Demi-tasse de café ou autre boisson appréciée",
                          "Petits morceaux mous"),
}


def test_rubriques_du_schema_egales_a_l_annexe_b():
    """Version 1 : annexe B du brief (toujours lisible pour les bilans déjà saisis)."""
    schema = sch.schema(1)
    obtenu = [(b.libelle, r.libelle) for b in schema.blocs for r in b.rubriques]
    assert obtenu == ANNEXE_B


def test_choix_identiques_a_l_annexe_b():
    schema = sch.schema(1)
    a_choix = {r.code for r in schema.rubriques if r.a_choix}
    assert a_choix == set(CHOIX_ANNEXE_B)
    for code, libelles in CHOIX_ANNEXE_B.items():
        assert tuple(c.libelle for c in schema.rubrique(code).choix) == libelles, code


def test_repas_correcte_ou_alteree_et_autre():
    schema = sch.schema()
    for code in ("mise_en_bouche_solides", "mise_en_bouche_liquides", "mastication",
                 "deglutition_solides", "deglutition_liquides"):
        assert [c.libelle for c in schema.rubrique(code).etat] == ["Correcte", "Altérée"]
    assert {r.code for r in schema.rubriques if r.type == sch.CHOIX_AUTRE} == {
        "mise_en_bouche_solides", "mise_en_bouche_liquides", "mastication"}
    assert schema.rubrique("defauts_retenus").precisions  # précision libre pour chacun


def test_codes_stables_et_uniques():
    schema = sch.schema()
    codes = [r.code for r in schema.rubriques]
    assert len(codes) == len(set(codes))
    for r in schema.rubriques:
        assert r.code.isascii() and r.code.replace("_", "").isalnum()
        for c in (*r.choix, *r.etat):
            assert c.code.isascii() and c.code.replace("_", "").isalnum()


def test_entete_obligatoire():
    obligatoires = [r.code for r in sch.schema().rubriques if r.obligatoire]
    assert obligatoires == ["patient", "naissance", "type_bilan", "date_bilan", "cotation",
                            "indications", "destinataire"]


@pytest.mark.parametrize("donnees, motif", [
    ({"inconnue": "x"}, "rubrique inconnue"),
    ({"installation": {"choix": "debout"}}, "choix hors liste"),
    ({"posture": {"choix": ["droite", "couchee"]}}, "choix hors liste"),
    ({"installation": {"choix": ["allonge"]}}, "un seul choix attendu"),
    ({"posture": {"choix": "droite"}}, "liste de choix attendue"),
    ({"posture": ["droite"]}, "objet attendu"),
    ({"type_alimentation": {"choix": "x"}}, "texte attendu"),
    ({"posture": {"choix": ["droite"], "inattendue": 1}}, "clé inconnue"),
    ({"posture": {"choix": ["droite", "droite"]}}, "choix en double"),
    ({"mastication": {"etat": "moyenne"}}, "etat : choix hors liste"),
    ({"installation": {"autre": "x"}}, "clé inconnue"),
    ({"defauts_retenus": {"choix": ["mastication"], "precisions": {"vidange_buccale": "x"}}},
     "précision d'un choix non retenu"),
    ({"patient": "x"}, "rubrique commune"),
    ({"commentaire_specifique": "x" * (sch.LONGUEUR_TEXTE_MAX + 1)}, "texte trop long"),
])
def test_valider_refuse(donnees, motif):
    erreurs = sch.valider(donnees, 1)
    assert erreurs and any(motif in e for e in erreurs), erreurs


def test_valider_accepte_une_saisie_complete():
    from .conftest import valeur_complete

    donnees = {r.code: valeur_complete(r) for r in sch.schema().rubriques_stockees}
    assert sch.valider(donnees, sch.VERSION_COURANTE) == []
    codes_v1 = {r.code for r in sch.schema(1).rubriques}
    donnees_v1 = {r.code: valeur_complete(r) for r in sch.schema(1).rubriques_stockees}
    assert set(donnees_v1) <= codes_v1 and sch.valider(donnees_v1, 1) == []
    assert sch.valider({}, 1) == []


def test_version_inconnue_et_type_incorrect():
    assert sch.valider({}, 99) == ["version de schéma inconnue : 99"]
    assert sch.valider(["x"], 1)


def test_messages_d_erreur_sans_texte_saisi():
    secret = "Texte clinique fictif à ne pas recopier"
    erreurs = sch.valider({"posture": {"choix": ["droite"], "commentaire": 3, secret: secret}}, 1)
    assert erreurs and not any(secret in e for e in erreurs)


def test_normaliser_ordonne_et_nettoie():
    rubrique = sch.schema().rubrique("defauts_retenus")
    valeur = {"choix": ["troubles_cognitifs", "mastication"], "commentaire": "  ",
              "precisions": {"mastication": "  lente ", "troubles_cognitifs": ""}}
    assert sch.normaliser(rubrique, valeur) == {
        "choix": ["mastication", "troubles_cognitifs"], "precisions": {"mastication": "lente"}}
    assert sch.normaliser(rubrique, {"choix": [], "commentaire": ""}) is None


def test_enregistrement_valide_a_chaque_fois(bilan_vide):
    bilan = bilan_vide
    deglutition = bilan.deglutition
    deglutition.donnees = {"installation": {"choix": "debout"}}
    with pytest.raises(ValidationError):
        deglutition.save()
    deglutition.refresh_from_db()
    assert deglutition.donnees == {}


def test_enregistrer_rubrique_refuse_hors_liste(bilan_vide, utilisateur):
    bilan = bilan_vide
    with pytest.raises(services.RubriqueInvalide):
        services.enregistrer_rubrique(bilan, "installation", {"choix": "debout"}, utilisateur)
    with pytest.raises(services.RubriqueInvalide):
        services.enregistrer_rubrique(bilan, "code_inconnu", {"choix": "x"}, utilisateur)
    with pytest.raises(services.RubriqueInvalide):
        services.enregistrer_rubrique(bilan, "destinataire", "x", utilisateur)
    assert BilanDeglutition.objects.get(bilan=bilan).donnees == {}


def test_sauvegarde_partielle(bilan_vide, utilisateur):
    bilan = bilan_vide
    services.enregistrer_rubrique(bilan, "installation", {"choix": "assis_fauteuil"}, utilisateur)
    services.enregistrer_rubrique(bilan, "posture", {"choix": ["droite"]}, utilisateur)
    services.enregistrer_rubrique(bilan, "installation", {"choix": None}, utilisateur)
    assert BilanDeglutition.objects.get(bilan=bilan).donnees == {"posture": {"choix": ["droite"]}}


def test_version_gardee_par_le_bilan(bilan, utilisateur, monkeypatch):
    """Un bilan saisi dans une version reste lu et validé dans cette version quand une
    version suivante apparaît."""
    services.enregistrer_rubrique(bilan, "installation", {"choix": "allonge"}, utilisateur)
    courante = sch.schema()
    suivante = sch.Schema(version=courante.version + 1, titre=courante.titre, blocs=tuple(
        sch.Bloc(b.code, b.libelle, tuple(r for r in b.rubriques if r.code != "installation"))
        for b in courante.blocs
    ))
    monkeypatch.setitem(sch.SCHEMAS, suivante.version, suivante)
    monkeypatch.setattr(sch, "VERSION_COURANTE", suivante.version)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == courante.version
    assert deglutition.schema is courante
    deglutition.save()  # toujours valide dans sa version
    services.enregistrer_rubrique(bilan, "installation", {"choix": "assis_lit"}, utilisateur)
    assert sch.valider({"installation": {"choix": "assis_lit"}}, suivante.version) == [
        "rubrique inconnue : installation"]


# --- Version 2 : modèle de compte rendu de l'orthophoniste (décision D50) ------------------

# Libellés recopiés du modèle (templates/bilans/crbo.docx) — aucune coordonnée réelle.
CHOIX_DU_MODELE = {
    "mode_alimentation": ("Orale", "Per-os", "SNG", "Gastrostomie / Jéjunostomie"),
    "paralysie_faciale": ("Droite", "Gauche", "Totale", "⅓ inférieur", "Non observé"),
    "dentition": ("Correcte", "Edentement", "Absente", "App Dentaire haut+bas"),
    "mise_en_bouche_solides": ("Difficultés motrices d’un membre supérieur",
                               "Difficultés d’ouverture / fermeture de bouche",
                               "Trop grosses quantités en bouche"),
    "mastication": ("Ralentie", "Asymétrique", "Inefficace / peu efficace / efficacité altérée",
                    "Absente"),
    "deglutition_liquides": (
        "Le patient garde en bouche", "Le patient fait un effort pour avaler",
        "Déglutitions multiples", "Elévation laryngée : absente / réduite / ralentie",
        "Toux : directe / secondaire", "Hemmage / Voix mouillée",
        "Stases buccales après déglutition", "Incontinence labiale", "Reflux nasal",
        "Retard de déclenchement pharyngé"),
    "defauts_retenus": (
        "Défaut de transport laryngé (ascension laryngée)", "Défaut de vidange buccale",
        "Défaut de protection des voies aériennes", "Défaut de mastication",
        "Défaut de mécanisme d’expulsion", "Défaut de motricité bucco-faciale impactant",
        "Retard de déclenchement pharyngé", "Défaut de mise en bouche",
        "Défaut d’installation / posture", "Pathologie à risques de fausses routes",
        "Troubles cognitifs", "Antécédents de fausses routes / pneumopathies"),
}
PRAXIES_DU_MODELE = {
    "motricite_levres": ("Pincement", "arrondir", "protrusion (baiser)", "étirement (sourire)",
                         "siffler", "/papapa/"),
    "motricite_mandibule": ("Ouverture", "fermeture", "mouvements diduction",
                            "mouvements mastication"),
    "motricite_langue": ("Tirer", "vers le haut", "vers le bas", "droite", "gauche", "reculer",
                         "balayage palais", "claquer", "lécher lèvres"),
    "motricite_joues": ("Gonfler", "creuser"),
}
BLOCS_DU_MODELE = ["Informations & Contexte", "Observations générales et clinique",
                   "Motricité bucco-faciale", "Commentaires spécifiques",
                   "Observations au repas", "Diagnostic Orthophonique",
                   "Stratégies d’adaptation", "Conclusion", "Remise et signature"]


def test_v2_libelles_du_modele():
    v2 = sch.schema(2)
    assert v2.version == 2
    assert [b.libelle for b in v2.blocs] == BLOCS_DU_MODELE
    for code, libelles in CHOIX_DU_MODELE.items():
        assert tuple(c.libelle for c in v2.rubrique(code).choix) == libelles, code
    for code, praxies in PRAXIES_DU_MODELE.items():
        assert v2.rubrique(code).praxies == praxies, code
    strategies = v2.bloc_de("texture")
    assert strategies.phrase == "Si accord médical, je propose les adaptations suivantes"
    assert strategies.titre_sous_groupe == "Adaptation des textures/de l’hydratation"
    assert [r.code for r in strategies.rubriques if r.sous_groupe][:5] == [
        "texture", "hydratation", "pain", "medicaments", "aliments_a_eviter"]
    assert [(r.ligne, r.colonne) for r in v2.bloc_de("mastication").rubriques] == [
        ("Mise en bouche", "solides"), ("Mise en bouche", "liquides"),
        ("Mastication", "solides"), ("Déglutition", "solides"), ("Déglutition", "liquides")]


def test_v2_garde_tous_les_codes_de_la_v1():
    """Aucun code de rubrique ni de choix de la version 1 ne disparaît ni ne change de
    type : une saisie valide en version 1 l'est en version 2."""
    from .conftest import valeur_complete

    v1, v2 = sch.schema(1), sch.schema(2)
    # Mêmes codes ; seul l'ordre des stratégies suit le modèle (aliments à éviter avant
    # potages et autres boissons).
    assert sorted(r.code for r in v1.rubriques) == sorted(r.code for r in v2.rubriques)
    for r1 in v1.rubriques:
        r2 = v2.rubrique(r1.code)
        assert (r2.type, r2.codes_choix, r2.codes_etat, r2.precisions) == (
            r1.type, r1.codes_choix, r1.codes_etat, r1.precisions), r1.code
    donnees = {r.code: valeur_complete(r) for r in v1.rubriques_stockees}
    assert sch.valider(donnees, 1) == [] and sch.valider(donnees, 2) == []


def test_v1_reste_lisible_avec_ses_libelles():
    v1 = sch.schema(1)
    assert v1.version == 1
    assert v1.rubrique("mode_alimentation").libelle_choix("per_os") == "Per os"
    assert sch.lignes_valeur(v1.rubrique("paralysie_faciale"),
                             {"choix": ["tiers_inferieur"]}) == ["Tiers inférieur"]
    assert sch.lignes_valeur(sch.schema(2).rubrique("paralysie_faciale"),
                             {"choix": ["tiers_inferieur"]}) == ["⅓ inférieur"]


# --- Version 3 : toux directe et toux secondaire séparées (décision D84) -----------------------


def test_v3_version_courante_toux_directe_et_secondaire():
    v2, v3 = sch.schema(2), sch.schema(3)
    assert v3.version == 3
    for code in ("deglutition_solides", "deglutition_liquides"):
        rubrique = v3.rubrique(code)
        assert rubrique.type == sch.CHOIX_MULTIPLES  # les deux se cochent ensemble
        proposes = [c.libelle for c in rubrique.choix_proposes]
        assert "Toux directe" in proposes and "Toux secondaire" in proposes
        assert "Toux : directe / secondaire" not in proposes
        # L'ancien choix reste connu (lisible), sans être proposé.
        assert rubrique.libelle_choix("toux") == "Toux : directe / secondaire"
        assert "toux" in rubrique.codes_choix and "toux" not in rubrique.codes_proposes
        # Les autres choix de la version 2 sont inchangés, dans le même ordre.
        assert [c for c in rubrique.codes_proposes if not c.startswith("toux_")] == [
            c for c in v2.rubrique(code).codes_choix if c != "toux"]
    # Les six combinaisons : directe, secondaire ou les deux, pour les solides et les liquides.
    for solides in (["toux_directe"], ["toux_secondaire"], ["toux_directe", "toux_secondaire"]):
        for liquides in (["toux_directe"], ["toux_secondaire"],
                         ["toux_directe", "toux_secondaire"]):
            donnees = {"deglutition_solides": {"etat": "alteree", "choix": solides},
                       "deglutition_liquides": {"etat": "alteree", "choix": liquides}}
            assert sch.valider(donnees, 3) == []
    # Rien d'autre ne change : mêmes rubriques, même mise en page que la version 2.
    assert [(b.code, b.libelle) for b in v3.blocs] == [(b.code, b.libelle) for b in v2.blocs]
    for r2 in v2.rubriques:
        r3 = v3.rubrique(r2.code)
        assert (r3.type, r3.libelle, r3.codes_etat, r3.ligne, r3.colonne, r3.praxies) == (
            r2.type, r2.libelle, r2.codes_etat, r2.ligne, r2.colonne, r2.praxies)
        if r2.code not in ("deglutition_solides", "deglutition_liquides"):
            assert r3.choix == r2.choix, r2.code


def test_v3_accepte_toute_saisie_de_la_v2():
    from .conftest import valeur_complete

    v2 = sch.schema(2)
    donnees = {r.code: valeur_complete(r) for r in v2.rubriques_stockees}
    donnees["deglutition_liquides"] = {"etat": "alteree", "choix": ["toux"]}
    assert sch.valider(donnees, 2) == [] and sch.valider(donnees, 3) == []
    assert sch.lignes_valeur(sch.schema(3).rubrique("deglutition_liquides"),
                             donnees["deglutition_liquides"]) == [
        "Altérée — Toux : directe / secondaire"]


def test_v3_choix_ancien_affiche_seulement_s_il_est_retenu():
    rubrique = sch.schema(3).rubrique("deglutition_solides")
    assert "toux" not in [c.code for c in rubrique.choix_affiches([])]
    assert "toux" in [c.code for c in rubrique.choix_affiches(["toux"])]


def test_v3_migration_passe_les_brouillons_v2_et_garde_les_finalises(bilan, utilisateur,
                                                                      faux_pdf):
    """Migration 0005 : un compte rendu en cours saisi en version 2 passe en version 3 avec
    ses données (l'ancien choix reste lisible) ; un compte rendu finalisé garde sa version."""
    import importlib

    from django.apps import apps as registre

    from apps.bilans.models import Bilan

    migration = importlib.import_module(
        "apps.bilans.migrations.0005_envoi_signature_dictee_toux")
    BilanDeglutition.objects.filter(bilan=bilan).update(
        version_schema=2, donnees={"deglutition_liquides": {"etat": "alteree",
                                                            "choix": ["toux"]}})
    migration.passer_les_brouillons_en_v3(registre, None)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == 3
    assert deglutition.donnees == {"deglutition_liquides": {"etat": "alteree",
                                                            "choix": ["toux"]}}
    # L'orthophoniste remplace l'ancien choix.
    services.enregistrer_rubrique(bilan, "deglutition_liquides", {
        "etat": "alteree", "choix": ["toux_directe", "toux_secondaire"]}, utilisateur)
    # Finalisé en version 2 : inchangé.
    BilanDeglutition.objects.filter(bilan=bilan).update(version_schema=2, donnees={})
    finalise = services.finaliser(Bilan.objects.get(pk=bilan.pk), utilisateur,
                                  generer_pdf=faux_pdf)
    migration.passer_les_brouillons_en_v3(registre, None)
    assert BilanDeglutition.objects.get(bilan=finalise).version_schema == 2


# --- Version 4 : dysphagie OU presbyphagie, cinq degrés (décision D104) -----------------------

CINQ_DEGRES = ("Légère", "Légère à modérée", "Modérée", "Modérée à sévère", "Sévère")


def test_v4_nature_puis_cinq_degres():
    v3, v4 = sch.schema(3), sch.schema(4)
    assert v4.version == 4 and not v4.trouble_exige
    diagnostic = v4.bloc_de("severite_dysphagie")
    assert [r.code for r in diagnostic.rubriques] == [
        "nature_trouble", "severite_dysphagie", "defauts_retenus"]
    nature = v4.rubrique("nature_trouble")
    assert nature.type == sch.CHOIX_UNIQUE  # un seul des deux troubles
    assert [(c.code, c.libelle) for c in nature.choix] == [
        ("dysphagie", "Dysphagie"), ("presbyphagie", "Presbyphagie")]
    assert not nature.avec_commentaire
    severite = v4.rubrique("severite_dysphagie")
    assert severite.type == sch.CHOIX_UNIQUE
    assert tuple(c.libelle for c in severite.choix) == CINQ_DEGRES
    # Codes stables : les trois degrés d'origine gardent leur code.
    assert {"legere", "moderee", "severe"} <= set(severite.codes_choix)
    # Rien d'autre ne change par rapport à la version 3.
    assert [(b.code, b.libelle) for b in v4.blocs] == [(b.code, b.libelle) for b in v3.blocs]
    for r3 in v3.rubriques:
        r4 = v4.rubrique(r3.code)
        if r3.code == "severite_dysphagie":
            continue
        assert r4 == r3, r3.code


def test_v4_accepte_toute_saisie_de_la_v3():
    from .conftest import valeur_complete

    v3 = sch.schema(3)
    donnees = {r.code: valeur_complete(r) for r in v3.rubriques_stockees}
    assert sch.valider(donnees, 3) == [] and sch.valider(donnees, 4) == []
    # Les nouveaux degrés et la nature n'existent pas avant la version 4.
    assert sch.valider({"severite_dysphagie": {"choix": "legere_a_moderee"}}, 3)
    assert sch.valider({"nature_trouble": {"choix": "presbyphagie"}}, 3)


@pytest.mark.parametrize("version, donnees, texte", [
    (4, {"nature_trouble": {"choix": "dysphagie"},
         "severite_dysphagie": {"choix": "legere_a_moderee"}}, "Dysphagie légère à modérée"),
    (4, {"nature_trouble": {"choix": "presbyphagie"},
         "severite_dysphagie": {"choix": "moderee"}}, "Presbyphagie modérée"),
    (4, {"nature_trouble": {"choix": "presbyphagie"},
         "severite_dysphagie": {"choix": "moderee_a_severe"}}, "Presbyphagie modérée à sévère"),
    (4, {"nature_trouble": {"choix": "presbyphagie"}}, "Presbyphagie"),
    (4, {"severite_dysphagie": {"choix": "severe"}}, "Dysphagie sévère"),
    (4, {}, ""),
    # Bilans saisis avant la version 4 : « dysphagie », avec leur sévérité.
    (3, {"severite_dysphagie": {"choix": "moderee"}}, "Dysphagie modérée"),
    (1, {"severite_dysphagie": {"choix": "legere"}}, "Dysphagie légère"),
])
def test_v4_diagnostic_n_ecrit_que_le_trouble_retenu(version, donnees, texte):
    resultat = sch.diagnostic(sch.schema(version), donnees)
    assert resultat["texte"] == texte
    autre = "ysphagie" if "Presbyphagie" in texte else "Presbyphagie"
    assert autre not in resultat["texte"]


def test_v4_migration_passe_les_brouillons_v3_et_garde_les_finalises(bilan, utilisateur,
                                                                      faux_pdf):
    """Migration 0006 : un compte rendu en cours (version 3) passe en version 4 ; s'il avait
    une sévérité, il devient « dysphagie ». Un compte rendu finalisé garde sa version."""
    import importlib

    from django.apps import apps as registre

    from apps.bilans.models import Bilan

    migration = importlib.import_module("apps.bilans.migrations.0006_diagnostic_presbyphagie")
    BilanDeglutition.objects.filter(bilan=bilan).update(
        version_schema=3, donnees={"severite_dysphagie": {"choix": "moderee"}})
    migration.passer_les_brouillons_en_v4(registre, None)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == 4
    assert deglutition.donnees == {"severite_dysphagie": {"choix": "moderee"},
                                   "nature_trouble": {"choix": "dysphagie"}}
    # Les nouveaux degrés sont alors disponibles.
    services.enregistrer_rubrique(bilan, "severite_dysphagie", {"choix": "legere_a_moderee"},
                                  utilisateur)
    # Retour arrière : la version 3 ne connaît pas « légère à modérée » : le brouillon reste
    # en version 4.
    migration.revenir_en_v3(registre, None)
    assert BilanDeglutition.objects.get(bilan=bilan).version_schema == 4
    # Finalisé en version 3 : inchangé, relu « dysphagie ».
    BilanDeglutition.objects.filter(bilan=bilan).update(
        version_schema=3, donnees={"severite_dysphagie": {"choix": "severe"}})
    finalise = services.finaliser(Bilan.objects.get(pk=bilan.pk), utilisateur,
                                  generer_pdf=faux_pdf)
    migration.passer_les_brouillons_en_v4(registre, None)
    deglutition = BilanDeglutition.objects.get(bilan=finalise)
    assert deglutition.version_schema == 3
    assert "nature_trouble" not in deglutition.donnees
    assert sch.diagnostic(deglutition.schema, deglutition.donnees)["texte"] == "Dysphagie sévère"


# --- Version 5 : trouble exigé, presbyphagie sans degré (décision D134) -----------------------


def test_v5_version_courante_memes_rubriques_que_la_v4():
    v4, v5 = sch.schema(4), sch.schema()
    assert v5.version == 5 and sch.VERSION_COURANTE == 5 and v5.trouble_exige
    assert [r.code for r in v5.rubriques] == [r.code for r in v4.rubriques]
    for r4 in v4.rubriques:
        r5 = v5.rubrique(r4.code)
        if r4.code == "severite_dysphagie":
            # Libellé du modèle ; mêmes cinq degrés, mêmes codes.
            assert r5.libelle == "Sévérité de la dysphagie" and r5.choix == r4.choix
            continue
        assert r5 == r4, r4.code


def test_v5_presbyphagie_avec_degre_refusee():
    presbyphagie = {"nature_trouble": {"choix": "presbyphagie"}}
    assert sch.valider({**presbyphagie, "severite_dysphagie": {"choix": "moderee"}}, 5) == [
        "severite_dysphagie : pas de degré pour une presbyphagie"]
    # Le commentaire du diagnostic reste permis ; la version 4 acceptait le degré.
    assert sch.valider({**presbyphagie, "severite_dysphagie": {"commentaire": "x"}}, 5) == []
    assert sch.valider({**presbyphagie, "severite_dysphagie": {"choix": "moderee"}}, 4) == []
    # Dysphagie : les cinq degrés.
    for degre in ("legere", "legere_a_moderee", "moderee", "moderee_a_severe", "severe"):
        assert sch.valider({"nature_trouble": {"choix": "dysphagie"},
                            "severite_dysphagie": {"choix": degre}}, 5) == []


def test_v5_accorder_diagnostic_retire_seulement_le_degre():
    donnees = {"nature_trouble": {"choix": "presbyphagie"},
               "severite_dysphagie": {"choix": "severe", "commentaire": "Commentaire fictif"},
               "installation": {"choix": "allonge"}}
    assert sch.accorder_diagnostic(sch.schema(5), donnees) == {
        "nature_trouble": {"choix": "presbyphagie"},
        "severite_dysphagie": {"commentaire": "Commentaire fictif"},
        "installation": {"choix": "allonge"}}
    sans_commentaire = {"nature_trouble": {"choix": "presbyphagie"},
                        "severite_dysphagie": {"choix": "severe"}}
    assert sch.accorder_diagnostic(sch.schema(5), sans_commentaire) == {
        "nature_trouble": {"choix": "presbyphagie"}}
    assert sch.accorder_diagnostic(sch.schema(4), sans_commentaire) == sans_commentaire


@pytest.mark.parametrize("donnees, manques", [
    ({}, ["nature_trouble"]),
    ({"severite_dysphagie": {"choix": "severe"}}, ["nature_trouble"]),  # jamais déduit
    ({"nature_trouble": {"choix": "dysphagie"}}, ["severite_dysphagie"]),
    ({"nature_trouble": {"choix": "dysphagie"}, "severite_dysphagie": {"choix": "legere"}}, []),
    ({"nature_trouble": {"choix": "presbyphagie"}}, []),  # pas de degré à demander
])
def test_v5_trouble_exige(donnees, manques):
    assert [c for c, _ in sch.manques_diagnostic(sch.schema(5), donnees)] == manques
    # Rien n'était exigé avant la version 5.
    assert sch.manques_diagnostic(sch.schema(4), donnees) == []


@pytest.mark.parametrize("donnees, texte", [
    ({"nature_trouble": {"choix": "dysphagie"},
      "severite_dysphagie": {"choix": "legere_a_moderee"}}, "Dysphagie légère à modérée"),
    ({"nature_trouble": {"choix": "dysphagie"}}, "Dysphagie"),
    ({"nature_trouble": {"choix": "presbyphagie"}}, "Presbyphagie"),
    # Données d'avant la règle (jamais enregistrables en version 5) : le degré est ignoré.
    ({"nature_trouble": {"choix": "presbyphagie"},
      "severite_dysphagie": {"choix": "moderee"}}, "Presbyphagie"),
    # Jamais déduit : un degré sans trouble n'écrit rien.
    ({"severite_dysphagie": {"choix": "severe"}}, ""),
    ({}, ""),
])
def test_v5_diagnostic(donnees, texte):
    resultat = sch.diagnostic(sch.schema(5), donnees)
    assert resultat["texte"] == texte
    if not texte:
        assert resultat["nature"] is None


def test_v5_migration_passe_les_brouillons_v4_et_garde_les_finalises(bilan_vide, utilisateur,
                                                                       faux_pdf):
    """Migration 0007 : un compte rendu en cours (version 4) passe en version 5 ;
    « presbyphagie » avec un degré perd son degré (le commentaire reste) ; un degré sans
    trouble reste, le trouble est simplement demandé. Un compte rendu finalisé garde sa
    version et se relit comme il a été imprimé."""
    import importlib

    from django.apps import apps as registre

    from apps.bilans.models import Bilan

    bilan = bilan_vide
    migration = importlib.import_module(
        "apps.bilans.migrations.0007_trouble_exige_presbyphagie_sans_degre")
    BilanDeglutition.objects.filter(bilan=bilan).update(version_schema=4, donnees={
        "nature_trouble": {"choix": "presbyphagie"},
        "severite_dysphagie": {"choix": "moderee", "commentaire": "Commentaire fictif"}})
    migration.passer_les_brouillons_en_v5(registre, None)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == 5
    assert deglutition.donnees == {"nature_trouble": {"choix": "presbyphagie"},
                                   "severite_dysphagie": {"commentaire": "Commentaire fictif"}}
    # Degré sans trouble : gardé, rien n'est déduit, le trouble est demandé.
    BilanDeglutition.objects.filter(bilan=bilan).update(
        version_schema=4, donnees={"severite_dysphagie": {"choix": "severe"}})
    migration.passer_les_brouillons_en_v5(registre, None)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == 5
    assert deglutition.donnees == {"severite_dysphagie": {"choix": "severe"}}
    assert [c for c, _ in services.manquants_entete(bilan)] == ["nature_trouble"]
    # Retour arrière : version 4 de nouveau.
    migration.revenir_en_v4(registre, None)
    assert BilanDeglutition.objects.get(bilan=bilan).version_schema == 4
    # Finalisé en version 4 (« presbyphagie modérée » imprimé) : inchangé.
    BilanDeglutition.objects.filter(bilan=bilan).update(version_schema=4, donnees={
        "nature_trouble": {"choix": "presbyphagie"}, "severite_dysphagie": {"choix": "moderee"}})
    finalise = services.finaliser(Bilan.objects.get(pk=bilan.pk), utilisateur,
                                  generer_pdf=faux_pdf)
    migration.passer_les_brouillons_en_v5(registre, None)
    deglutition = BilanDeglutition.objects.get(bilan=finalise)
    assert deglutition.version_schema == 4
    assert sch.diagnostic(deglutition.schema, deglutition.donnees)["texte"] == \
        "Presbyphagie modérée"


def test_v5_compte_rendu_v4_rouvert_passe_en_v5(bilan_vide, utilisateur, faux_pdf):
    """Décision D134 : un compte rendu finalisé en version 4 et rouvert pour correction
    suit les nouvelles règles (version 5), comme les brouillons à la migration."""
    from apps.bilans.models import Bilan

    bilan = bilan_vide
    BilanDeglutition.objects.filter(bilan=bilan).update(version_schema=4, donnees={
        "nature_trouble": {"choix": "presbyphagie"}, "severite_dysphagie": {"choix": "moderee"}})
    finalise = services.finaliser(Bilan.objects.get(pk=bilan.pk), utilisateur,
                                  generer_pdf=faux_pdf)
    services.rouvrir(finalise, "Correction fictive", utilisateur)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == 5
    assert deglutition.donnees == {"nature_trouble": {"choix": "presbyphagie"}}
    # Un compte rendu d'une version plus ancienne garde sa version, comme avant.
    BilanDeglutition.objects.filter(bilan=bilan).update(version_schema=3, donnees={
        "severite_dysphagie": {"choix": "moderee"}})
    finalise = services.finaliser(Bilan.objects.get(pk=bilan.pk), utilisateur,
                                  generer_pdf=faux_pdf)
    services.rouvrir(finalise, "Correction fictive", utilisateur)
    assert BilanDeglutition.objects.get(bilan=bilan).version_schema == 3


def test_v5_copie_d_un_precedent_v4_presbyphagie_perd_son_degre(bilan_vide, utilisateur,
                                                                 faux_pdf, patient, creer_acte,
                                                                 medecin):
    from datetime import date

    from apps.actes.models import TypeActe
    from apps.bilans.models import Bilan

    bilan = bilan_vide
    BilanDeglutition.objects.filter(bilan=bilan).update(version_schema=4, donnees={
        "nature_trouble": {"choix": "presbyphagie"},
        "severite_dysphagie": {"choix": "moderee", "commentaire": "Commentaire fictif"}})
    precedent = services.finaliser(Bilan.objects.get(pk=bilan.pk), utilisateur,
                                   generer_pdf=faux_pdf)
    acte2 = creer_acte(patient, date=date(2026, 9, 1), type=TypeActe.BILAN_RENOUVELLEMENT,
                       prescripteur=medecin)
    nouveau = services.copier_pour_renouvellement(precedent, acte2, utilisateur)
    assert nouveau.deglutition.version_schema == 5
    assert nouveau.deglutition.donnees == {
        "nature_trouble": {"choix": "presbyphagie"},
        "severite_dysphagie": {"commentaire": "Commentaire fictif"}}
