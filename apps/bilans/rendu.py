"""Contenu du compte rendu (CRBO) et de la fiche-patient, prêts pour les gabarits.

Les deux gabarits PDF sont autonomes (A4, aucune ressource externe) : les images des
pictogrammes, quand elles existent sous ``static/bilans/pictos/``, sont intégrées en
``data:`` ; sinon une vignette provisoire en SVG est dessinée.
"""
from __future__ import annotations

import base64
import mimetypes
from decimal import Decimal
from pathlib import Path

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.safestring import mark_safe

from apps.actes.models import BasePriseEnCharge, GrilleTarifaire, TypeActe
from apps.documents.envois import adresse_postale_du_contact
from apps.socle import horloge
from apps.socle.models import ParametresCabinet
from regles.tarifs import AucuneGrilleEnVigueur

from . import fiche as fiche_mod
from . import schema as sch
from .models import Bilan, ParametresBilans

NON_RENSEIGNE = "non renseigné"
GABARIT_CRBO = "bilans/pdf/crbo.html"
GABARIT_FICHE = "bilans/pdf/fiche_patient.html"

LIBELLE_TYPE = {
    TypeActe.BILAN_INITIAL: "Bilan initial",
    TypeActe.BILAN_RENOUVELLEMENT: "Bilan de renouvellement",
}


def _decimal_fr(valeur: Decimal) -> str:
    return f"{valeur:.2f}".replace(".", ",")


def coefficient_de(acte) -> Decimal | None:
    """Coefficient de l'acte : calculé, sinon lu dans la grille en vigueur à sa date."""
    if acte.coefficient is not None:
        return Decimal(acte.coefficient)
    try:
        grille = GrilleTarifaire.objects.en_vigueur(acte.date)
    except AucuneGrilleEnVigueur:
        return None
    tarif = acte.tarif_applicable(grille)
    return Decimal(tarif.coefficient) if tarif is not None else None


def cotation_de(acte) -> str:
    """« AMO 33,99 » : cotation saisie sur le bilan (lettre-clé et coefficient)."""
    coefficient = coefficient_de(acte)
    return f"AMO {_decimal_fr(coefficient)}" if coefficient is not None else ""


def nom_medecin(contact) -> str:
    if contact is None:
        return ""
    return " ".join(p for p in ("Dr", contact.prenom, contact.nom.upper()) if p)


def _valeur_commune(bilan: Bilan, code: str) -> list[str]:
    acte = bilan.acte
    patient = acte.patient
    if code == "patient":
        return [patient.reference]
    if code == "naissance":
        return [f"{patient.date_naissance:%d/%m/%Y}"] if patient.date_naissance else []
    if code == "type_bilan":
        libelle = LIBELLE_TYPE.get(acte.type, "")
        return [libelle] if libelle else []
    if code == "date_bilan":
        return [f"{acte.date:%d/%m/%Y}"]
    if code == "cotation":
        cotation = cotation_de(acte)
        if not cotation:
            return []
        return [f"{cotation} — {acte.nomenclature.libelle}"]
    if code == "destinataire":
        return [nom_medecin(bilan.destinataire)] if bilan.destinataire_id else []
    texte = getattr(bilan, code, "")
    return [texte] if (texte or "").strip() else []


def _valeur_pied(bilan: Bilan, code: str, cabinet, parametres) -> list[str]:
    if code == "remise_equipe":
        texte = (parametres.texte_remise_equipe if bilan.copie_equipe_soignante
                 else parametres.texte_sans_remise)
    elif code == "confidentialite":
        texte = cabinet.mention_confidentialite
    else:
        texte = cabinet.signature_comptes_rendus
    return [texte] if (texte or "").strip() else []


def lignes_rubrique(bilan: Bilan, rubrique: sch.Rubrique, *, cabinet=None, parametres=None
                    ) -> list[str]:
    """Valeur d'une rubrique, ligne par ligne (liste vide = non renseignée)."""
    if rubrique.type == sch.COMMUN:
        return _valeur_commune(bilan, rubrique.code)
    if rubrique.type == sch.PIED:
        return _valeur_pied(bilan, rubrique.code, cabinet or ParametresCabinet.charger(),
                            parametres or ParametresBilans.charger())
    donnees = bilan.deglutition.donnees or {}
    return sch.lignes_valeur(rubrique, donnees.get(rubrique.code))


def blocs_crbo(bilan: Bilan, *, cabinet=None, parametres=None) -> list[dict]:
    """Toutes les rubriques du schéma du bilan, dans l'ordre, chacune avec sa valeur."""
    cabinet = cabinet or ParametresCabinet.charger()
    parametres = parametres or ParametresBilans.charger()
    schema = bilan.deglutition.schema
    blocs = []
    for bloc in schema.blocs:
        rubriques = []
        for rubrique in bloc.rubriques:
            lignes = lignes_rubrique(bilan, rubrique, cabinet=cabinet, parametres=parametres)
            rubriques.append({
                "code": rubrique.code,
                "libelle": rubrique.libelle,
                "type": rubrique.type,
                "lignes": lignes,
                "renseignee": bool(lignes),
            })
        blocs.append({"code": bloc.code, "libelle": bloc.libelle, "rubriques": rubriques})
    return blocs


def _cabinet(cabinet) -> dict:
    identite = " ".join(p for p in (cabinet.civilite, cabinet.prenom, cabinet.nom) if p)
    ville = " ".join(p for p in (cabinet.code_postal, cabinet.ville) if p)
    identifiants = []
    if cabinet.numero_adeli:
        identifiants.append(f"ADELI {cabinet.numero_adeli}")
    if cabinet.numero_rpps:
        identifiants.append(f"RPPS {cabinet.numero_rpps}")
    return {
        "identite": identite,
        "lignes": [l for l in (cabinet.adresse_ligne1, cabinet.adresse_ligne2, ville) if l],
        "telephone": cabinet.telephone,
        "email": cabinet.email,
        "identifiants": " · ".join(identifiants),
    }


def _destinataire(contact) -> dict | None:
    if contact is None:
        return None
    adresse = adresse_postale_du_contact(contact)
    lignes = []
    if adresse is not None:
        lignes = [*adresse.lignes, f"{adresse.code_postal} {adresse.ville}"]
    return {"nom": nom_medecin(contact), "lignes": lignes}


def contexte_crbo(bilan: Bilan, *, apercu: bool = False) -> dict:
    bilan = Bilan.objects.select_related(
        "acte__patient", "acte__nomenclature", "acte__visite__lieu", "destinataire",
        "deglutition",
    ).get(pk=bilan.pk)
    cabinet = ParametresCabinet.charger()
    parametres = ParametresBilans.charger()
    blocs = blocs_crbo(bilan, cabinet=cabinet, parametres=parametres)
    par_code = {b["code"]: b for b in blocs}
    return {
        "bilan": bilan,
        "titre": bilan.titre,
        "cabinet": _cabinet(cabinet),
        "destinataire": _destinataire(bilan.destinataire),
        "lieu": bilan.acte.visite.lieu.nom_affichage,
        # Date du courrier : celle de la finalisation (aujourd'hui pour un aperçu).
        "date_redaction": (timezone.localdate(bilan.finalise_le) if bilan.finalise_le
                           else horloge.aujourdhui()),
        "entete": par_code["entete"],
        "corps": [b for b in blocs if b["code"] not in ("entete", "pied")],
        "pied": par_code["pied"],
        "acces_direct": bilan.acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT,
        "non_renseigne": NON_RENSEIGNE,
        "apercu": apercu,
        "version_schema": bilan.deglutition.version_schema,
        "revision": bilan.revision,
    }


def html_crbo(bilan: Bilan, *, apercu: bool = False) -> str:
    return render_to_string(GABARIT_CRBO, contexte_crbo(bilan, apercu=apercu))


# --- Fiche-patient -----------------------------------------------------------------------

# Vignettes provisoires : un symbole simple par rubrique de la fiche (viewBox 0 0 48 48).
SYMBOLES_SVG = {
    "assiette": '<circle cx="24" cy="24" r="17" fill="none" stroke="#333" stroke-width="2"/>'
                '<circle cx="24" cy="24" r="10" fill="none" stroke="#333" stroke-width="1.5"/>',
    "interdit": '<circle cx="24" cy="24" r="17" fill="none" stroke="#333" stroke-width="3"/>'
                '<line x1="12" y1="36" x2="36" y2="12" stroke="#333" stroke-width="3"/>',
    "cuillere": '<ellipse cx="24" cy="13" rx="7" ry="9" fill="none" stroke="#333" '
                'stroke-width="2"/><line x1="24" y1="22" x2="24" y2="42" stroke="#333" '
                'stroke-width="3"/>',
    "bol": '<path d="M7 20 H41 Q39 40 24 40 Q9 40 7 20 Z" fill="none" stroke="#333" '
           'stroke-width="2"/><path d="M18 14 q3 -4 0 -8 M26 14 q3 -4 0 -8" fill="none" '
           'stroke="#333" stroke-width="1.5"/>',
    "bulle": '<path d="M8 10 H40 V32 H22 L13 40 V32 H8 Z" fill="none" stroke="#333" '
             'stroke-width="2"/>',
    "personne": '<circle cx="24" cy="12" r="6" fill="none" stroke="#333" stroke-width="2"/>'
                '<path d="M12 42 V30 Q12 21 24 21 Q36 21 36 30 V42" fill="none" stroke="#333" '
                'stroke-width="2"/>',
    "goutte": '<path d="M24 6 Q36 24 36 30 A12 12 0 0 1 12 30 Q12 24 24 6 Z" fill="none" '
              'stroke="#333" stroke-width="2"/>',
    "verre": '<path d="M12 8 H36 L32 42 H16 Z" fill="none" stroke="#333" stroke-width="2"/>'
             '<line x1="30" y1="4" x2="26" y2="20" stroke="#333" stroke-width="2"/>',
    "gelule": '<rect x="8" y="17" width="32" height="14" rx="7" fill="none" stroke="#333" '
              'stroke-width="2"/><line x1="24" y1="17" x2="24" y2="31" stroke="#333" '
              'stroke-width="2"/>',
    "pain": '<path d="M8 30 Q8 14 24 14 Q40 14 40 30 Z" fill="none" stroke="#333" '
            'stroke-width="2"/><line x1="8" y1="34" x2="40" y2="34" stroke="#333" '
            'stroke-width="2"/>',
    "coeur": '<path d="M24 40 L10 25 A8 8 0 0 1 24 15 A8 8 0 0 1 38 25 Z" fill="none" '
             'stroke="#333" stroke-width="2"/>',
    "fauteuil": '<path d="M14 6 V30 H34 V42 M14 30 V42 M14 30 H10" fill="none" stroke="#333" '
                'stroke-width="2"/><circle cx="22" cy="10" r="4" fill="none" stroke="#333" '
                'stroke-width="2"/>',
}


def image_pictogramme(code: str) -> str:
    """``data:`` de l'image fournie pour ce pictogramme, ou chaîne vide (vignette provisoire)."""
    for extension in ("svg", "png"):
        chemin = finders.find(f"bilans/pictos/{code}.{extension}")
        if chemin:
            type_mime = mimetypes.guess_type(chemin)[0] or (
                "image/svg+xml" if extension == "svg" else "image/png")
            contenu = base64.b64encode(Path(chemin).read_bytes()).decode("ascii")
            return f"data:{type_mime};base64,{contenu}"
    return ""


def contexte_fiche(bilan: Bilan) -> dict:
    bilan = Bilan.objects.select_related("acte__patient", "deglutition").get(pk=bilan.pk)
    retenus = fiche_mod.pictogrammes_retenus(bilan)
    rubriques = []
    for rubrique in fiche_mod.RUBRIQUES_FICHE:
        rubriques.append({
            "code": rubrique.code,
            "libelle": rubrique.libelle,
            "pictogrammes": [{
                "code": p.code,
                "libelle": p.libelle,
                "retenu": p.code in retenus,
                "image": image_pictogramme(p.code),
                "symbole": mark_safe(SYMBOLES_SVG[rubrique.symbole]),
            } for p in rubrique.pictogrammes],
        })
    cabinet = ParametresCabinet.charger()
    return {
        "patient": bilan.acte.patient.reference,
        "date": bilan.acte.date,
        "rubriques": rubriques,
        "cabinet": _cabinet(cabinet),
        "titre": "Fiche-patient déglutition",
    }


def html_fiche(bilan: Bilan) -> str:
    return render_to_string(GABARIT_FICHE, contexte_fiche(bilan))
