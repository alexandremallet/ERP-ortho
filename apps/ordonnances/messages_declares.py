"""Courrier au médecin déclaré à l'écran « Messages » (``apps.documents.modeles_messages``).

Les formules restent dans ``ParametresOrdonnances`` ; la validation est la sienne
(``clean()`` : ``regles.demandes_medecin.ModeleCourrier`` vérifie les variables exactes de
chaque formule, et la phrase de régularisation n'en admet aucune : aucune date ne peut y
être imposée). L'aperçu passe par ``regles.demandes_medecin.composer_courrier``, la
composition des vrais courriers, avec une copie NON enregistrée des paramètres
(``vers_modele_courrier``) et trois patients fictifs.

# DÉCISION PROVISOIRE : l'aperçu appelle les règles de composition, pas
# ``demandes.composer`` (qui lit une demande enregistrée en base) ; le choix « patients
# chez eux » et le nom du canal suivent la même logique que ``demandes.composer``.
"""
from __future__ import annotations

import re

from apps.documents import exemples
from apps.documents.modeles_messages import (
    PUBLIC_MEDECIN,
    ApercuMessage,
    ModeleMessage,
    Variable,
    champ_parametre,
    declarer,
    parametres_avec,
    validation_parametres,
)
from regles import demandes_medecin as regles_demandes
from regles.ordonnances import NonConformite

from .models import CHAMPS_CORRECTIONS, ParametresOrdonnances

EXPLICATIONS = {
    "etablissement": "le nom de l'établissement qui a demandé les bilans",
    "patient": "NOM Prénom du patient",
    "date_naissance": "sa date de naissance",
    "date_acte": "la date du bilan déjà réalisé",
    "date_ordonnance": "la date de l'ordonnance actuelle",
    "defauts": "la liste des défauts constatés sur l'ordonnance",
    "corrections": "la liste de ce qu'il faut porter sur la nouvelle ordonnance",
    "canal": "le moyen de réponse (e-mail, Apicrypt…)",
    "signature": "votre signature (paramètres du cabinet)",
    "intitule": "l'intitulé exact de l'acte, entre guillemets",
    "libelle_ngap": "le libellé de la nomenclature (NGAP)",
}
NON_CONFORMITE_DU_CHAMP = {champ: nc for champ, nc in CHAMPS_CORRECTIONS}
CHAMP_DE_LA_CORRECTION = {nc.name: champ for champ, nc in CHAMPS_CORRECTIONS}
FORMULES_DOMICILE = {
    "introduction_domicile_realises": "introduction_actes_realises",
    "introduction_domicile_a_venir": "introduction_actes_a_venir",
}


def _attendues(nom: str) -> frozenset[str]:
    """Variables exactes d'une formule, lues dans les règles du courrier."""
    if nom in NON_CONFORMITE_DU_CHAMP:
        nc = NON_CONFORMITE_DU_CHAMP[nom]
        return frozenset({"intitule"}) if nc is NonConformite.LIBELLE_ABSENT_OU_INEXACT \
            else frozenset()
    if nom == "designation_domicile":
        return frozenset()
    return regles_demandes._CHAMPS_DES_FORMULES[FORMULES_DOMICILE.get(nom, nom)]


def _champ(nom: str, libelle: str, **options):
    attendues = sorted(_attendues(nom))
    return champ_parametre(
        ParametresOrdonnances, nom, libelle,
        variables=tuple(Variable(v, EXPLICATIONS[v]) for v in attendues),
        obligatoires=tuple(attendues), **options)


def _attribuer(message: str) -> str:
    """Champ visé par une erreur de ``ParametresOrdonnances.clean()``."""
    trouve = re.search(r":\s*(corrections\[([A-Z_]+)\]|[a-z_]+)\s*:", message)
    if not trouve:
        return ""
    if trouve.group(2):
        return CHAMP_DE_LA_CORRECTION.get(trouve.group(2), "")
    nom = trouve.group(1)
    if message.startswith("Texte pour les patients chez eux"):
        inverse = {v: k for k, v in FORMULES_DOMICILE.items()}
        return inverse.get(nom, nom)
    return nom


def _signature() -> tuple[str, tuple[str, ...]]:
    from .demandes import _signature as signature_des_courriers

    try:
        return signature_des_courriers(), ()
    except Exception:  # paramètres du cabinet incomplets : l'aperçu se fait quand même
        return "(votre signature)", ("Signature : renseignez votre nom dans les paramètres du "
                                     "cabinet.",)


def _points(*, avec_patients: bool = True) -> tuple[regles_demandes.PointPatient, ...]:
    if not avec_patients:
        return ()
    return (
        regles_demandes.PointPatient(
            reference_patient=exemples.reference_patient(), date_naissance=exemples.DATE_NAISSANCE,
            date_acte=exemples.DATE_ACTE, date_ordonnance_initiale=exemples.DATE_ORDONNANCE,
            intitule_acte=exemples.INTITULE_ACTE,
            non_conformites=(NonConformite.SIGNATURE_ABSENTE,
                             NonConformite.LIBELLE_ABSENT_OU_INEXACT,
                             NonConformite.MENTION_A_DOMICILE_ABSENTE),
            question_ald=False),
        regles_demandes.PointPatient(
            reference_patient=exemples.reference_patient(prenom="Jeanne"),
            date_naissance=exemples.DATE_NAISSANCE, date_acte=exemples.DATE_ACTE,
            date_ordonnance_initiale=exemples.DATE_ORDONNANCE,
            intitule_acte=exemples.INTITULE_ACTE, non_conformites=(), question_ald=True),
        regles_demandes.PointPatient(
            reference_patient=exemples.reference_patient(prenom="Louis"), date_naissance=None,
            date_acte=None, date_ordonnance_initiale=None,
            intitule_acte=exemples.INTITULE_ACTE, non_conformites=(), question_ald=False,
            ordonnance_absente=True),
    )


def _apercu(*, domicile: bool = False, avec_patients: bool = True):
    def apercu(valeurs: dict) -> ApercuMessage:
        parametres = parametres_avec(ParametresOrdonnances, valeurs)
        if domicile:
            modele = parametres.vers_modele_courrier_domicile()
            etablissements = (parametres.designation_domicile,)
        else:
            modele = parametres.vers_modele_courrier()
            etablissements = (exemples.ETABLISSEMENT,)
        signature, remarques = _signature()
        courrier = regles_demandes.composer_courrier(
            etablissements=etablissements, points=_points(avec_patients=avec_patients),
            adeli_manquant=True,
            canal_reponse=parametres.libelle_canal(regles_demandes.CanalMedecin.EMAIL),
            modele=modele, signature=signature)
        pieces = ("Photo de l'ordonnance actuelle de chaque patient",) if avec_patients else ()
        return ApercuMessage(courrier.objet, courrier.corps, pieces=pieces,
                             remarques=remarques)

    return apercu


EXEMPLE = ("trois patients inventés (EXEMPLE Paul, Jeanne et Louis) d'un médecin sans numéro "
           "ADELI")
QUAND = ("Un seul courrier par médecin, quand une ordonnance est à corriger ou absente ; "
         "envoyé par son moyen de contact préféré après votre validation.")


def declarer_messages() -> None:
    """Appelé par ``OrdonnancesConfig.ready``."""
    valider = validation_parametres(ParametresOrdonnances, attribuer=_attribuer)
    commun = {"groupe": "Médecins", "destinataire": "le médecin prescripteur",
              "valider": valider, "public": PUBLIC_MEDECIN, "controle_date_ordonnance": True,
              "variables_reference": ()}
    declarer(ModeleMessage(
        code="ordonnances.courrier", libelle="Courrier au médecin : ordonnances à corriger",
        quand=QUAND, exemple=EXEMPLE,
        champs=(
            _champ("objet", "Objet"),
            _champ("appel", "Formule d'appel"),
            _champ("introduction_actes_realises", "Introduction : bilans déjà réalisés"),
            _champ("phrase_regularisation", "Demande d'ordonnance : bilans déjà réalisés",
                   aide="Aucune variable ici : aucune date ne peut être imposée au médecin."),
            _champ("introduction_actes_a_venir", "Introduction : bilans à venir"),
            _champ("phrase_nouvelle_ordonnance", "Demande d'ordonnance : bilans à venir",
                   aide="Aucune variable ici : aucune date ne peut être imposée au médecin."),
            _champ("question_ald", "Question sur l'ALD"),
            _champ("demande_adeli", "Demande du numéro ADELI (avec d'autres demandes)"),
            _champ("gabarit_reponse", "Moyen de réponse"),
            _champ("remerciements", "Remerciements"),
            _champ("gabarit_signature", "Signature"),
        ),
        apercu=_apercu(), **commun))
    declarer(ModeleMessage(
        code="ordonnances.lignes_patient", libelle="Courrier au médecin : ligne de chaque patient",
        quand=QUAND, exemple=EXEMPLE,
        champs=(
            _champ("gabarit_identite", "Identité du patient"),
            _champ("gabarit_identite_sans_naissance", "Identité sans date de naissance"),
            _champ("gabarit_acte_realise", "Bilan déjà réalisé"),
            _champ("gabarit_acte_a_venir", "Bilan à venir"),
            _champ("gabarit_ordonnance_initiale", "Ordonnance actuelle"),
            _champ("gabarit_sans_ordonnance", "Sans ordonnance"),
            _champ("gabarit_defauts", "Défauts constatés"),
            _champ("gabarit_corrections", "Corrections demandées"),
            _champ("correction_signature", "Correction : signature"),
            _champ("correction_date", "Correction : date"),
            _champ("correction_prescripteur", "Correction : identification du médecin"),
            _champ("correction_patient", "Correction : identité du patient"),
            _champ("correction_libelle", "Correction : intitulé de l'acte"),
            _champ("correction_a_domicile", "Correction : mention « à domicile »"),
            _champ("gabarit_les_deux", "Les deux libellés (si réglé ainsi)"),
        ),
        apercu=_apercu(), **commun))
    declarer(ModeleMessage(
        code="ordonnances.courrier_domicile",
        libelle="Courrier au médecin : patients vus chez eux",
        quand=("Remplace les introductions quand tous les patients du courrier ont été vus à "
               "leur domicile."),
        exemple="trois patients inventés vus à leur domicile",
        champs=(
            _champ("introduction_domicile_realises", "Introduction : bilans déjà réalisés"),
            _champ("introduction_domicile_a_venir", "Introduction : bilans à venir"),
            _champ("designation_domicile", "Mot qui remplace {etablissement}"),
        ),
        apercu=_apercu(domicile=True), **commun))
    declarer(ModeleMessage(
        code="ordonnances.demande_adeli", libelle="Demande du numéro ADELI seule",
        quand=("Quand la fiche d'un médecin n'a pas de numéro ADELI et qu'aucune ordonnance "
               "n'est à corriger."),
        exemple="un médecin sans numéro ADELI",
        champs=(
            _champ("objet_adeli_seul", "Objet"),
            _champ("demande_adeli_seule", "Demande du numéro ADELI"),
        ),
        apercu=_apercu(avec_patients=False), **commun))
