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
    schema = sch.schema()
    obtenu = [(b.libelle, r.libelle) for b in schema.blocs for r in b.rubriques]
    assert obtenu == ANNEXE_B


def test_choix_identiques_a_l_annexe_b():
    schema = sch.schema()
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
    assert sch.valider(donnees, 1) == []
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


def test_enregistrement_valide_a_chaque_fois(bilan):
    deglutition = bilan.deglutition
    deglutition.donnees = {"installation": {"choix": "debout"}}
    with pytest.raises(ValidationError):
        deglutition.save()
    deglutition.refresh_from_db()
    assert deglutition.donnees == {}


def test_enregistrer_rubrique_refuse_hors_liste(bilan, utilisateur):
    with pytest.raises(services.RubriqueInvalide):
        services.enregistrer_rubrique(bilan, "installation", {"choix": "debout"}, utilisateur)
    with pytest.raises(services.RubriqueInvalide):
        services.enregistrer_rubrique(bilan, "code_inconnu", {"choix": "x"}, utilisateur)
    with pytest.raises(services.RubriqueInvalide):
        services.enregistrer_rubrique(bilan, "destinataire", "x", utilisateur)
    assert BilanDeglutition.objects.get(bilan=bilan).donnees == {}


def test_sauvegarde_partielle(bilan, utilisateur):
    services.enregistrer_rubrique(bilan, "installation", {"choix": "assis_fauteuil"}, utilisateur)
    services.enregistrer_rubrique(bilan, "posture", {"choix": ["droite"]}, utilisateur)
    services.enregistrer_rubrique(bilan, "installation", {"choix": None}, utilisateur)
    assert BilanDeglutition.objects.get(bilan=bilan).donnees == {"posture": {"choix": ["droite"]}}


def test_version_gardee_par_le_bilan(bilan, utilisateur, monkeypatch):
    """Un bilan saisi en v1 reste lu et validé en v1 quand une v2 apparaît."""
    services.enregistrer_rubrique(bilan, "installation", {"choix": "allonge"}, utilisateur)
    v1 = sch.SCHEMA_V1
    blocs_v2 = tuple(
        sch.Bloc(b.code, b.libelle, tuple(r for r in b.rubriques if r.code != "installation"))
        for b in v1.blocs
    )
    v2 = sch.Schema(version=2, titre=v1.titre, blocs=blocs_v2)
    monkeypatch.setitem(sch.SCHEMAS, 2, v2)
    monkeypatch.setattr(sch, "VERSION_COURANTE", 2)
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    assert deglutition.version_schema == 1
    assert deglutition.schema is v1
    deglutition.save()  # toujours valide en v1
    services.enregistrer_rubrique(bilan, "installation", {"choix": "assis_lit"}, utilisateur)
    assert sch.valider({"installation": {"choix": "assis_lit"}}, 2) == [
        "rubrique inconnue : installation"]
