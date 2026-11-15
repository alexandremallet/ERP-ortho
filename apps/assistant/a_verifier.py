"""Écran « À vérifier » : tout ce que l'assistant a préparé et qui attend un geste.

Les propositions ouvertes sont regroupées par objet (une ordonnance, un compte rendu, un
e-mail collé…), les plus anciennes d'abord. Le titre et le lien de chaque objet viennent
de la compétence (`Competence.titre_objet`, `Competence.url_objet`) ; le socle ne les
devine pas. Un objet introuvable, ou une fonction de compétence qui échoue, ne casse
jamais l'écran : on se replie sur le libellé de la compétence, sans lien.

Lecture seule : rien ici n'écrit en base.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from django.db.models import Count, Min, Q

from . import registre
from .models import (
    STATUTS_OUVERTS,
    DemandeIA,
    Proposition,
    StatutDemande,
    StatutProposition,
    objet_depuis,
)

logger = logging.getLogger("ortho.assistant")

TITRE_INCONNU = "Proposition de l'assistant"
SUFFIXE_INTROUVABLE = " (élément introuvable)"
LONGUEUR_TITRE = 200
GROUPES_AFFICHES = 50
ECHECS_AFFICHES = 30


@dataclass
class Groupe:
    """Les propositions ouvertes d'un objet."""

    objet_type: str
    objet_id: int | None
    nombre: int
    premiere: datetime | None = None
    codes: list[str] = field(default_factory=list)   # compétences, ordre d'apparition
    titre: str = ""
    url: str = ""
    introuvable: bool = False
    propositions: list[Proposition] = field(default_factory=list)

    @property
    def standard(self) -> list[Proposition]:
        """Propositions affichées et acceptées par la présentation du socle (hors fiches à
        relire, listées à part)."""
        return [p for p in self.propositions if registre.est_standard(p.demande.competence)
                and not registre.est_a_relire(p.demande.competence)]

    @property
    def relectures(self) -> list[Proposition]:
        """Fiches à relire (décision D79) : affichées avec « Relire la fiche » et
        « Ignorer », jamais acceptées d'un geste groupé."""
        return [p for p in self.propositions if registre.est_a_relire(p.demande.competence)]

    @property
    def autres(self) -> int:
        """Propositions qui se vérifient sur l'écran de l'application (« propre »), hors
        fiches à relire (listées à part)."""
        return self.nombre - len(self.standard) - len(self.relectures)


# --- Comptes (requêtes légères) ------------------------------------------------------------


def _ouvertes():
    return Proposition.objects.filter(statut=StatutProposition.PROPOSEE)


def nombre_groupes() -> int:
    """Nombre d'objets qui ont au moins une proposition ouverte : UNE requête."""
    return _ouvertes().values("objet_type", "objet_id").distinct().count()


# --- Titre et lien d'un objet ----------------------------------------------------------------


def _url_sure(url) -> str:
    """Seulement une adresse de l'application (« /… »), jamais un autre site."""
    if not isinstance(url, str):
        return ""
    url = url.strip()
    if not url.startswith("/") or url.startswith("//") or "\\" in url:
        return ""
    return url


def presenter(objet_type: str, objet_id, codes: list[str]) -> tuple[str, str, bool]:
    """(titre, adresse « Ouvrir », introuvable) d'un objet, d'après ses compétences (la
    première qui sait donner un titre, puis la première qui sait donner un lien)."""
    competences = [c for c in (registre.competence_ou_none(code) for code in codes) if c]
    libelle = competences[0].libelle if competences else TITRE_INCONNU
    if not objet_type:
        # Propositions sans objet métier (un e-mail collé, par exemple) : rien n'est
        # « introuvable » ; le titre est le libellé de la compétence et le lien vient de
        # `url_objet(None)` si la compétence en donne un.
        url = ""
        for competence in competences:
            if competence.url_objet is None:
                continue
            try:
                url = _url_sure(competence.url_objet(None))
            except Exception as exc:
                logger.warning("assistant a_verifier url_objet competence=%s en échec (%s)",
                               competence.code, type(exc).__name__)
                url = ""
            if url:
                break
        return libelle[:LONGUEUR_TITRE], url, False
    try:
        objet = objet_depuis(objet_type, objet_id)
    except Exception as exc:  # jamais l'écran cassé par un objet illisible
        logger.warning("assistant a_verifier objet=%s#%s illisible (%s)", objet_type, objet_id,
                       type(exc).__name__)
        objet = None
    if objet is None:
        return (libelle + SUFFIXE_INTROUVABLE)[:LONGUEUR_TITRE], "", True
    titre, url = "", ""
    for competence in competences:
        if competence.titre_objet is None:
            continue
        try:
            titre = str(competence.titre_objet(objet) or "").strip()
        except Exception as exc:
            logger.warning("assistant a_verifier titre_objet competence=%s en échec (%s)",
                           competence.code, type(exc).__name__)
            titre = ""
        if titre:
            break
    for competence in competences:
        if competence.url_objet is None:
            continue
        try:
            url = _url_sure(competence.url_objet(objet))
        except Exception as exc:
            logger.warning("assistant a_verifier url_objet competence=%s en échec (%s)",
                           competence.code, type(exc).__name__)
            url = ""
        if url:
            break
    return (titre or libelle)[:LONGUEUR_TITRE], url, False


# --- Groupes ------------------------------------------------------------------------------------


def _filtre_references(references) -> Q:
    filtre = Q(pk__in=[])
    for objet_type, objet_id in references:
        filtre |= Q(objet_type=objet_type, objet_id=objet_id)
    return filtre


def groupes(limite: int | None = GROUPES_AFFICHES, *,
            avec_propositions: bool = True) -> tuple[list[Groupe], int]:
    """(groupes affichés, nombre total de groupes), les plus anciens d'abord.

    `avec_propositions` : charge aussi les propositions des groupes affichés (écran) ;
    sinon seulement les compétences, pour le titre (bloc d'accueil)."""
    lignes = list(_ouvertes().values("objet_type", "objet_id")
                  .annotate(premiere=Min("cree_le"), premier_id=Min("id"), nombre=Count("id"))
                  .order_by("premiere", "premier_id"))
    total = len(lignes)
    if limite is not None:
        lignes = lignes[:limite]
    if not lignes:
        return [], total
    par_reference = {(l["objet_type"], l["objet_id"]): Groupe(
        objet_type=l["objet_type"], objet_id=l["objet_id"], nombre=l["nombre"],
        premiere=l["premiere"]) for l in lignes}
    filtre = _filtre_references(par_reference)
    if avec_propositions:
        for p in _ouvertes().filter(filtre).select_related("demande").order_by("cree_le", "id"):
            groupe = par_reference[(p.objet_type, p.objet_id)]
            groupe.propositions.append(p)
            if p.demande.competence not in groupe.codes:
                groupe.codes.append(p.demande.competence)
    else:
        for objet_type, objet_id, code in (_ouvertes().filter(filtre)
                                            .order_by("cree_le", "id")
                                            .values_list("objet_type", "objet_id",
                                                         "demande__competence")):
            groupe = par_reference[(objet_type, objet_id)]
            if code not in groupe.codes:
                groupe.codes.append(code)
    resultat = list(par_reference.values())
    for groupe in resultat:
        groupe.titre, groupe.url, groupe.introuvable = presenter(
            groupe.objet_type, groupe.objet_id, groupe.codes)
    return resultat, total


def groupe(objet_type: str, objet_id) -> Groupe:
    """Le groupe d'un objet, rechargé (après un geste) ; `nombre` = 0 s'il est vide."""
    propositions = list(_ouvertes().filter(objet_type=objet_type, objet_id=objet_id)
                        .select_related("demande").order_by("cree_le", "id"))
    codes: list[str] = []
    for p in propositions:
        if p.demande.competence not in codes:
            codes.append(p.demande.competence)
    resultat = Groupe(objet_type=objet_type, objet_id=objet_id, nombre=len(propositions),
                      premiere=propositions[0].cree_le if propositions else None,
                      codes=codes, propositions=propositions)
    if propositions:
        resultat.titre, resultat.url, resultat.introuvable = presenter(objet_type, objet_id,
                                                                       codes)
    return resultat


def codes_standard(objet_type: str, objet_id) -> list[str]:
    """Compétences « standard » des propositions ouvertes de l'objet (« Tout accepter » de
    l'écran « À vérifier » n'accepte que celles-là)."""
    codes = (_ouvertes().filter(objet_type=objet_type, objet_id=objet_id)
             .values_list("demande__competence", flat=True).distinct())
    return sorted(c for c in set(codes) if registre.est_standard(c)
                  and not registre.est_a_relire(c))


# --- File de l'assistant -------------------------------------------------------------------------


@dataclass
class EtatFile:
    ouvertes: int                    # demandes en file ou en cours
    plus_ancienne: DemandeIA | None  # la plus ancienne demande ouverte
    en_attente: int                  # demandes en file
    injoignable: bool                # au moins une demande attend le retour du réseau
    echecs: list[DemandeIA]
    echecs_total: int


def etat_file() -> EtatFile:
    ouvertes = DemandeIA.objects.filter(statut__in=STATUTS_OUVERTS)
    en_attente = DemandeIA.objects.filter(statut=StatutDemande.EN_ATTENTE)
    echecs_qs = DemandeIA.objects.filter(statut=StatutDemande.ECHEC).order_by("-fin_le", "-id")
    echecs = list(echecs_qs[:ECHECS_AFFICHES])
    for demande in echecs:
        codes = [demande.competence]
        if demande.objet_type:
            demande.titre_objet, demande.url_objet, _ = presenter(demande.objet_type,
                                                                  demande.objet_id, codes)
            if demande.titre_objet == demande.libelle_competence:
                demande.titre_objet = ""  # pas de titre propre : le libellé suffit
        else:
            demande.titre_objet, demande.url_objet = "", ""
    return EtatFile(
        ouvertes=ouvertes.count(),
        plus_ancienne=ouvertes.order_by("cree_le", "id").first(),
        en_attente=en_attente.count(),
        injoignable=en_attente.filter(essais_injoignable__gt=0)
        .exclude(message_erreur="").exists(),
        echecs=echecs,
        echecs_total=echecs_qs.count(),
    )


def nouvelles_depuis(depuis: int | None) -> int:
    """Nombre d'objets dont une proposition ouverte est arrivée après `depuis` (plus grand
    identifiant de proposition affiché à l'ouverture de l'écran)."""
    if depuis is None:
        return 0
    return (_ouvertes().filter(pk__gt=depuis).values("objet_type", "objet_id")
            .distinct().count())


def dernier_identifiant() -> int:
    dernier = _ouvertes().order_by("-id").values_list("id", flat=True).first()
    return dernier or 0
