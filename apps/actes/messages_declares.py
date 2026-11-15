"""E-mail de proposition de passage (annonce d'une visite) déclaré à l'écran « Messages »
(``apps.documents.modeles_messages``).

Les textes restent dans ``ParametresDemandes`` ; la validation est son ``clean()``
(``VARIABLES_ANNONCE``, ``VARIABLES_OBLIGATOIRES``). L'aperçu passe par
``demandes.composer_annonce``, la composition des vrais e-mails d'annonce ; elle lit une
visite, son lieu et ses demandes en base : l'aperçu les crée, fictifs (« EHPAD Exemple Les
Tilleuls », visite le matin, patients « EXEMPLE Paul » et « EXEMPLE Jeanne » en noms
libres plus deux bilans demandés sans nom, aucun patient enregistré), dans une TRANSACTION
ANNULÉE (``transaction_annulee``). Rien n'est gardé.
"""
from __future__ import annotations

from decimal import Decimal

from apps.documents import exemples
from apps.documents.modeles_messages import (
    PUBLIC_ETABLISSEMENT,
    ApercuMessage,
    ModeleMessage,
    Variable,
    champ_parametre,
    declarer,
    transaction_annulee,
    validation_parametres,
)

from .models import VARIABLES_ANNONCE, VARIABLES_OBLIGATOIRES, ParametresDemandes

EXPLICATIONS = {
    "date_visite": "la date de la visite en chiffres (03/12/2026)",
    "jour_visite": "le jour de la visite en toutes lettres (jeudi 3 décembre 2026)",
    "creneau": "« , dans la matinée » ou « , dans l'après-midi » selon le moment choisi, "
               "rien si le moment n'est pas précisé",
    "lieu": "le nom de l'établissement visité",
    "patient": "NOM Prénom du patient",
    "pieces": "la liste des pièces à préparer pour ce patient",
    "nombre": "le nombre de patients pas encore nommés (2, 3…)",
    "libelle": "l'intitulé exact à recopier sur l'ordonnance, entre guillemets",
    "signature": "votre nom et votre téléphone (paramètres du cabinet)",
}


def _champ(nom: str, libelle: str, **options):
    permises = sorted(VARIABLES_ANNONCE[nom])
    return champ_parametre(
        ParametresDemandes, nom, libelle,
        variables=tuple(Variable(v, EXPLICATIONS[v]) for v in permises),
        obligatoires=tuple(sorted(VARIABLES_OBLIGATOIRES.get(nom, ()))), **options)


def _apercu(valeurs: dict) -> ApercuMessage:
    from apps.referentiels.models import Lieu, ModeFacturation, TypeLieu

    from .demandes import composer_annonce
    from .models import (
        NOM_A_IDENTIFIER,
        CanalDemande,
        Demande,
        DemiJournee,
        Nomenclature,
        StatutDemande,
        TypeNomenclature,
        Visite,
    )

    resultat = None
    with transaction_annulee():
        ParametresDemandes.charger()
        ParametresDemandes.objects.filter(pk=ParametresDemandes.PK_UNIQUE).update(**valeurs)
        lieu = Lieu.objects.create(
            nom_affichage=exemples.ETABLISSEMENT, nom_simple="Exemple", type=TypeLieu.EHPAD,
            mode_facturation=ModeFacturation.ASSURANCE_MALADIE, km_aller_retour=Decimal("0"))
        nomenclature = Nomenclature.objects.create(
            code="EXEMPLE-APERCU-MESSAGES", libelle=exemples.INTITULE_ACTE,
            type=TypeNomenclature.BILAN)
        visite = Visite.objects.create(date=exemples.DATE_VISITE, lieu=lieu,
                                       demi_journee=DemiJournee.MATIN)
        noms = [(exemples.reference_patient(prenom="Paul"), nomenclature),
                (exemples.reference_patient(prenom="Jeanne"), None),
                (f"{NOM_A_IDENTIFIER} (1 sur 2)", nomenclature),
                (f"{NOM_A_IDENTIFIER} (2 sur 2)", nomenclature)]
        for nom, prevue in noms:
            Demande.objects.create(
                nom_patient_libre=nom, lieu=lieu, nomenclature_prevue=prevue,
                date=exemples.DATE_ORDONNANCE, canal=CanalDemande.EMAIL,
                statut=StatutDemande.PLANIFIEE, visite=visite)
        resultat = composer_annonce(visite)
    objet, corps = resultat
    return ApercuMessage(objet, corps, remarques=(
        "Exemple : visite proposée le matin ; un acte prévu est connu pour EXEMPLE Paul, pas "
        "pour EXEMPLE Jeanne ; deux autres bilans ont été demandés sans nom. Une ordonnance "
        "déjà reçue remplace la demande d'ordonnance par la phrase « ordonnance reçue… », et "
        "l'invitation à envoyer les ordonnances disparaît quand toutes sont reçues. Dans un "
        "lieu payé par l'établissement, ni carte Vitale ni payeur ne sont demandés.",))


EXEMPLE = ("EHPAD Exemple Les Tilleuls, visite proposée le 03/12/2026 au matin, EXEMPLE Paul, "
           "EXEMPLE Jeanne et deux patients pas encore nommés")
QUAND = ("Préparé quand vous choisissez le jour (et le moment) d'une visite ; envoyé à "
         "l'établissement après l'aperçu et votre confirmation, jamais le dimanche.")


def declarer_messages() -> None:
    """Appelé par ``ActesConfig.ready``."""
    valider = validation_parametres(ParametresDemandes)
    commun = {"groupe": "Visites", "destinataire": "l'établissement (IDEC ou secrétariat)",
              "quand": QUAND, "apercu": _apercu, "valider": valider,
              "public": PUBLIC_ETABLISSEMENT, "variables_reference": (),
              "controle_date_ordonnance": True, "exemple": EXEMPLE}
    declarer(ModeleMessage(
        code="actes.annonce_visite", libelle="Proposition de passage (annonce d'une visite)",
        champs=(
            _champ("objet_annonce", "Objet de l'e-mail"),
            _champ("introduction_annonce", "Introduction"),
            _champ("creneau_matin", "Moment : le matin"),
            _champ("creneau_apres_midi", "Moment : l'après-midi"),
            _champ("ligne_patient", "Ligne de chaque patient"),
            _champ("ligne_autre_un", "Ligne d'un patient pas encore nommé"),
            _champ("ligne_autres", "Ligne de plusieurs patients pas encore nommés"),
            _champ("invitation_ordonnances", "Invitation à envoyer les ordonnances"),
            _champ("rappel_a_domicile", "Rappel de la mention « à domicile »"),
            _champ("formule_fin", "Formule de fin"),
        ), **commun))
    declarer(ModeleMessage(
        code="actes.annonce_pieces", libelle="Proposition de passage : pièces à préparer",
        champs=(
            _champ("piece_vitale", "Pièce : carte Vitale"),
            _champ("piece_payeur", "Pièce : coordonnées du payeur"),
            _champ("piece_ordonnance", "Pièce : ordonnance, acte prévu connu"),
            _champ("piece_ordonnance_sans_intitule", "Pièce : ordonnance, acte prévu inconnu"),
            _champ("ordonnance_recue", "Ordonnance déjà reçue et conforme"),
            _champ("ordonnance_a_controler", "Ordonnance reçue, pas encore vérifiée"),
            _champ("ordonnance_non_conforme", "Ordonnance reçue mais à corriger"),
        ), **commun))
