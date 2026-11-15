"""Fiche-patient déglutition (brief §4, §6.9, annexe C).

Une page A4 de pictogrammes laissée aux aidants : l'application entoure ceux qui
correspondent aux stratégies d'adaptation retenues dans le bilan.

- ``RUBRIQUES_FICHE`` : les douze rubriques de l'annexe C, dans l'ordre, avec exactement
  leurs pictogrammes ;
- ``CORRESPONDANCES`` : table (version du schéma) → (rubrique du bilan, choix) →
  pictogramme ; « choix alignés sur la fiche-patient » (annexe B, stratégies) ;
- ``pictogrammes_retenus(bilan)`` : l'ensemble des codes de pictogrammes à entourer.

Les images des pictogrammes ne sont pas fournies (pièce à joindre, brief §14) : le
gabarit dessine une vignette provisoire, remplacée par ``static/bilans/pictos/<code>.svg``
(ou ``.png``) dès que le fichier existe. Module sans base ni réseau.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import schema as sch


@dataclass(frozen=True)
class Pictogramme:
    code: str
    libelle: str


@dataclass(frozen=True)
class RubriqueFiche:
    code: str
    libelle: str
    pictogrammes: tuple[Pictogramme, ...]
    # Symbole de la vignette provisoire (voir templatetags/bilans_fiche.py).
    symbole: str


def _p(*paires: tuple[str, str]) -> tuple[Pictogramme, ...]:
    return tuple(Pictogramme(code, libelle) for code, libelle in paires)


RUBRIQUES_FICHE: tuple[RubriqueFiche, ...] = (
    # DÉCISION PROVISOIRE : « trois niveaux de texture, libellés à fournir ».
    RubriqueFiche("texture", "Texture", _p(
        ("texture_normale", "Texture normale"),
        ("texture_hachee", "Texture hachée"),
        ("texture_mixee", "Texture mixée"),
    ), "assiette"),
    RubriqueFiche("aliments_a_eviter", "Aliments à éviter", _p(
        ("dispersibles", "Dispersibles sans sauce nappante"),
        ("doubles_textures", "Doubles textures"),
        ("friables", "Aliments friables"),
    ), "interdit"),
    RubriqueFiche("aides_repas", "Aides spécifiques au repas", _p(
        ("petite_cuillere", "Petite cuillère"),
        ("couverts_ergonomiques", "Couverts ergonomiques"),
        ("tour_assiette", "Tour d'assiette"),
    ), "cuillere"),
    RubriqueFiche("potage", "Potage", _p(
        ("potage_normal", "Normal"),
        ("potage_epaissi", "Épaissi"),
        ("potage_verre_paille", "Au verre à paille avec couvercle"),
    ), "bol"),
    RubriqueFiche("commentaires_specifiques", "Commentaires spécifiques", _p(
        ("tousser_apres_boire", "Faire tousser volontairement après avoir bu"),
        ("hygiene_buccale", "Hygiène intra-buccale quotidienne stricte"),
        ("frazier", "Frazier Water Protocol"),
    ), "bulle"),
    RubriqueFiche("autonomie", "Autonomie", _p(
        ("en_autonomie", "En autonomie"),
        ("sous_surveillance", "Sous surveillance"),
    ), "personne"),
    RubriqueFiche("hydratation", "Hydratation", _p(
        ("eau_plate", "Eau plate"),
        ("eau_gazeuse", "Eau gazeuse"),
        ("eau_gelifiee", "Eau gélifiée"),
        ("liquides_epaissis", "Tout liquide à épaissir"),
    ), "goutte"),
    RubriqueFiche("aides_boisson", "Aides spécifiques à la boisson", _p(
        ("paille_coudee", "Paille coudée"),
        ("verre_couvercle_paille", "Verre avec couvercle et paille coudée intégrée"),
        ("verre_echancrure", "Verre à échancrure nasale"),
        ("verre_canard", "Verre canard"),
    ), "verre"),
    RubriqueFiche("medicaments", "Médicaments", _p(
        ("medicaments_ecrases", "Écrasés ou pilés"),
        ("medicaments_entiers", "Entiers"),
        ("medicaments_secables", "Sécables ou coupés"),
        ("medicaments_un_par_un", "Un par un dans la compote à la petite cuillère"),
    ), "gelule"),
    RubriqueFiche("pain", "Pain", _p(
        ("pain_normal", "Normal ou baguette"),
        ("pain_de_mie", "Pain de mie"),
        ("pas_de_pain", "Pas de pain"),
        ("pain_petits_morceaux", "Coupé en petits morceaux"),
    ), "pain"),
    RubriqueFiche("plaisir_alimentaire", "Plaisir alimentaire", _p(
        ("demi_tasse_cafe", "Demi-tasse de café ou autre boisson appréciée"),
        ("petits_morceaux_mous", "Petits morceaux mous"),
    ), "coeur"),
    RubriqueFiche("posture", "Posture", _p(
        ("tete_flechie", "Tête fléchie"),
        ("dos_droit", "Dos droit à 90°"),
        ("tetiere", "Têtière et tête droite"),
    ), "fauteuil"),
)

TOUS_LES_PICTOGRAMMES: frozenset[str] = frozenset(
    p.code for r in RUBRIQUES_FICHE for p in r.pictogrammes
)


def _identite(rubrique_bilan: str, codes: tuple[str, ...]) -> dict:
    return {(rubrique_bilan, code): code for code in codes}


# Table de correspondance : (rubrique des stratégies d'adaptation, choix) → pictogramme.
# Écrite en clair : un pictogramme renommé ne change que cette table.
CORRESPONDANCES: dict[int, dict[tuple[str, str], str]] = {
    1: {
        **_identite("texture", ("texture_normale", "texture_hachee", "texture_mixee")),
        **_identite("hydratation", ("eau_plate", "eau_gazeuse", "eau_gelifiee",
                                    "liquides_epaissis")),
        **_identite("pain", ("pain_normal", "pain_de_mie", "pas_de_pain",
                             "pain_petits_morceaux")),
        **_identite("medicaments", ("medicaments_ecrases", "medicaments_entiers",
                                    "medicaments_secables", "medicaments_un_par_un")),
        **_identite("potages", ("potage_normal", "potage_epaissi", "potage_verre_paille")),
        **_identite("autres_boissons", ("paille_coudee", "verre_couvercle_paille",
                                        "verre_echancrure", "verre_canard")),
        **_identite("aliments_a_eviter", ("dispersibles", "doubles_textures", "friables")),
        **_identite("postures", ("tete_flechie", "dos_droit", "tetiere")),
        **_identite("manoeuvres", ("tousser_apres_boire", "hygiene_buccale", "frazier")),
        **_identite("autres_strategies", ("petite_cuillere", "couverts_ergonomiques",
                                          "tour_assiette", "en_autonomie",
                                          "sous_surveillance", "demi_tasse_cafe",
                                          "petits_morceaux_mous")),
    },
}
# Version 2 (modèle de compte rendu, décision D50) : mêmes rubriques et mêmes codes de
# choix que la version 1 ; seuls des libellés et la mise en page ont changé.
CORRESPONDANCES[2] = dict(CORRESPONDANCES[1])
# Version 3 (décision D84) : seule la toux des observations au repas change ; les
# stratégies d'adaptation, donc la fiche-patient, sont identiques.
CORRESPONDANCES[3] = dict(CORRESPONDANCES[2])


def pictogrammes_des_donnees(donnees: dict, version: int) -> set[str]:
    """Pictogrammes à entourer pour des rubriques de bilan (dictionnaire du JSON)."""
    table = CORRESPONDANCES[version]
    schema = sch.schema(version)
    retenus = set()
    for (code_rubrique, code_choix), picto in table.items():
        valeur = (donnees or {}).get(code_rubrique)
        if code_choix in sch.choix_retenus(schema.rubrique(code_rubrique), valeur):
            retenus.add(picto)
    return retenus


def pictogrammes_retenus(bilan) -> set[str]:
    """Codes des pictogrammes à entourer pour ce bilan (``Bilan`` ou ``BilanDeglutition``),
    lus en base pour un ``Bilan`` enregistré."""
    from .models import Bilan, BilanDeglutition

    if isinstance(bilan, Bilan) and bilan.pk is not None:
        deglutition = BilanDeglutition.objects.get(bilan_id=bilan.pk)
    else:
        deglutition = bilan
    return pictogrammes_des_donnees(deglutition.donnees, deglutition.version_schema)
