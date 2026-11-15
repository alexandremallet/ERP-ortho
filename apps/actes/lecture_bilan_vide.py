"""Compétence de l'assistant « Lire l'ordonnance d'un bilan à identifier » (décision D75).

Le jour J, un « bilan vide » (demande de bilan dont le patient n'est pas encore nommé) peut
recevoir la photo de son ordonnance (``jour_j.garder_photo``). L'assistant la lit QUAND IL
EST JOIGNABLE (sur place, en 5G, il ne l'est pas : la lecture attend en file) et :

- dépose la fiche à relire du PATIENT lu (nom, prénom, date de naissance), avec la demande
  pour cible : relue (créée, ou « c'est cette personne »), elle devient le patient de la
  demande (``fiches_proposees.rattacher_patient`` → ``demandes.identifier_patient``) ; la
  suite (ordonnance rangée dans le dossier du patient, acte, compte rendu) est faite par
  ``jour_j.apres_identification`` ;
- si le médecin lu est absent du logiciel, ou s'il y a plusieurs fiches possibles, dépose
  aussi la fiche à relire du MÉDECIN (rattaché à l'établissement) ; quand le patient est
  identifié, cette fiche passe sur l'ordonnance pour en devenir le prescripteur.

Consigne et schéma : ceux de la lecture d'ordonnance (``apps.ordonnances.ia``), éprouvés
sur le modèle local. ``interpreter`` ne propose rien et n'écrit rien ; ``apres`` dépose
les fiches (jamais une création directe, décision D79). Journal : identifiants seulement.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from apps.assistant import services as assistant
from apps.assistant.images import reduire
from apps.assistant.registre import Competence, ErreurDefinitive, enregistrer
from apps.socle import horloge
from connecteurs.ia import RequeteIA

logger = logging.getLogger("ortho.actes.assistant")

CODE = "actes.lecture_bilan_vide"
LIBELLE = "Lire l'ordonnance d'un bilan à identifier"
ROLE_PATIENT = "patient"
ROLE_MEDECIN = "prescripteur"  # même rôle que la fiche déposée sur une ordonnance

EXPLICATION_PATIENT = (
    "Patient lu sur l'ordonnance scannée d'un bilan à identifier : vérifiez sa fiche. Une "
    "fois la fiche créée ou choisie, l'ordonnance va dans son dossier, et le bilan (acte et "
    "compte rendu) est préparé.")
EXPLICATION_MEDECIN = (
    "Médecin lu sur l'ordonnance scannée d'un bilan à identifier, absent du logiciel (ou "
    "plusieurs fiches possibles) : vérifiez sa fiche. Il deviendra le prescripteur de "
    "l'ordonnance une fois le patient identifié.")
MESSAGE_DEJA_IDENTIFIE = "Le patient de ce bilan est déjà identifié : rien à lire."
MESSAGE_SANS_PHOTO = "Ce bilan n'a pas d'ordonnance scannée."


def cle(demande) -> str:
    """Une seule lecture ouverte par demande."""
    return f"{CODE}:{demande.pk}"


def demander(demande, utilisateur=None):
    """Met la lecture en file si l'assistant est allumé et que la photo est une image.
    None sinon (rien n'est créé). Jamais bloquant pour l'appelant."""
    from apps.ordonnances.ia import type_image

    if not assistant.actif() or demande.photo_ordonnance_id is None:
        return None
    if type_image(demande.photo_ordonnance) is None:
        return None
    return assistant.demander(CODE, objet=demande, utilisateur=utilisateur, cle=cle(demande))


def abandonner(demande, utilisateur=None) -> None:
    """Le patient est identifié : une lecture encore en file n'a plus d'objet."""
    assistant.perimer(demande, competences=[CODE], utilisateur=utilisateur)


# --- Compétence ---------------------------------------------------------------------------


def preparer(demande_ia) -> RequeteIA:
    from apps.documents.stockage import DocumentAltere, ouvrir
    from apps.ordonnances import ia as lecture

    demande = demande_ia.objet()
    if demande is None or demande.patient_id is not None:
        raise ErreurDefinitive(MESSAGE_DEJA_IDENTIFIE)
    if demande.photo_ordonnance_id is None:
        raise ErreurDefinitive(MESSAGE_SANS_PHOTO)
    type_mime = lecture.type_image(demande.photo_ordonnance)
    if type_mime is None:
        raise ErreurDefinitive(lecture.MESSAGE_PAS_UNE_PHOTO)
    try:
        contenu = ouvrir(demande.photo_ordonnance).read_bytes()
    except (DocumentAltere, OSError):
        raise ErreurDefinitive(lecture.MESSAGE_FICHIER_ALTERE) from None
    image = reduire(contenu, type_mime, cote_max=lecture.COTE_IMAGE)
    return RequeteIA(systeme=lecture.CONSIGNE, utilisateur=lecture.QUESTION, images=(image,),
                     schema=lecture.SCHEMA, max_jetons=lecture.MAX_JETONS)


def interpreter(demande_ia, reponse) -> list:
    """Rien à proposer ici : les fiches à relire sont déposées par ``apres``."""
    return []


def _naissance(texte):
    from apps.ordonnances.ia import lire_date

    jour = lire_date(texte)
    if jour is None or jour >= horloge.aujourdhui() or jour.year < 1900:
        return None
    return jour


def valeurs_patient(donnees: dict) -> dict | None:
    """Valeurs de la fiche patient lue, ou None si aucun nom n'est lu."""
    from apps.ordonnances.ia import separer_nom

    nom, prenom = separer_nom(donnees.get("patient_nom"), donnees.get("patient_prenom"))
    if not nom:
        return None
    naissance = _naissance(donnees.get("patient_naissance"))
    return {"nom": nom, "prenom": prenom,
            "date_naissance": naissance.isoformat() if naissance else ""}


def valeurs_medecin(donnees: dict) -> dict | None:
    """Valeurs de la fiche médecin à relire : médecin lu absent du logiciel, ou plusieurs
    fiches possibles ; None si une seule fiche correspond (ou rien de lu)."""
    from apps.ordonnances.ia import lire_rpps, medecins_correspondants, separer_nom

    nom, prenom = separer_nom(donnees.get("medecin_nom"), donnees.get("medecin_prenom"),
                              prenom_d_abord=True)
    if not nom:
        return None
    rpps = lire_rpps(donnees.get("rpps"))
    trouves, _ = medecins_correspondants(nom, prenom, rpps)
    if len(trouves) == 1:
        return None
    return {"type": "medecin", "nom": nom, "prenom": prenom, "rpps": rpps or ""}


def apres(demande_ia) -> None:
    """Après la lecture (contexte qui peut écrire) : fiches à relire du patient et, si
    besoin, du médecin. Rien si le patient a été identifié entre-temps."""
    from apps.referentiels import fiches_proposees as fiches

    from .models import Demande

    objet = demande_ia.objet()
    donnees = (demande_ia.resultat or {}).get("donnees") \
        if isinstance(demande_ia.resultat, dict) else None
    if not isinstance(objet, Demande) or not isinstance(donnees, dict):
        return
    demande = Demande.objects.get(pk=objet.pk)
    if demande.patient_id is not None or not demande.ouverte or donnees.get("lisible") is False:
        return
    patient = valeurs_patient(donnees)
    if patient is not None:
        fiches.proposer(
            "patient", patient, objet=demande,
            cibles={"lieu": demande.lieu_id, "demande": demande.pk}, role=ROLE_PATIENT,
            libelle="Fiche à relire : patient (ordonnance scannée)",
            explication=EXPLICATION_PATIENT, origine=demande_ia)
    medecin = valeurs_medecin(donnees)
    if medecin is not None:
        fiches.proposer(
            "contact", medecin, objet=demande, cibles={"lieu": demande.lieu_id},
            role=ROLE_MEDECIN, libelle="Fiche à relire : médecin (ordonnance scannée)",
            explication=EXPLICATION_MEDECIN, origine=demande_ia)
    else:
        fiches.retirer(demande, ROLE_MEDECIN)
    logger.info("bilan_vide lu demande=%s patient=%s medecin=%s", demande.pk,
                patient is not None, medecin is not None)


def exemple(demande_ia) -> dict:
    """Réponse d'exemple FICTIVE (mode simulé, démonstration)."""
    from apps.ordonnances.ia import CHAMPS_TEXTE

    jour = horloge.aujourdhui() - timedelta(days=7)
    return {
        **{nom: None for nom in CHAMPS_TEXTE},
        "date_ordonnance": f"{jour:%d/%m/%Y}",
        "medecin_nom": "EXEMPLAIRE", "medecin_prenom": "Alexis",
        "patient_nom": "FICTIVAL", "patient_prenom": "Odile",
        "patient_naissance": "03/03/1938",
        "texte_prescription": "Bilan orthophonique de la déglutition",
        "signature_presente": True, "mention_a_domicile": False, "zone_ald": "pas_de_zone",
        "lisible": True,
    }


def titre_objet(demande) -> str:
    return (f"Ordonnance scannée d'un bilan à identifier "
            f"(demande du {demande.date:%d/%m/%Y})")


def url_objet(demande) -> str:
    from django.urls import reverse

    from .journee import url_journee

    if demande.visite_id is not None:
        return url_journee(demande.visite.date, f"demande-{demande.pk}")
    return reverse("actes:demande", args=[demande.pk])


def brancher() -> None:
    """Déclare la compétence (appelé par ActesConfig.ready)."""
    enregistrer(Competence(
        code=CODE, libelle=LIBELLE, preparer=preparer, interpreter=interpreter, apres=apres,
        exemple=exemple, presentation="propre", titre_objet=titre_objet, url_objet=url_objet,
        description=("Lit l'ordonnance scannée d'un bilan dont le patient n'est pas encore "
                     "connu et prépare les fiches à relire du patient et, si besoin, du "
                     "médecin ; rien n'est créé sans votre relecture.")))
