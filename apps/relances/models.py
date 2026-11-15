"""Relances et recouvrement des factures (brief §6.7, §7 « Calendrier de relance »,
« Règles de relance », « Référence de paiement », §8 « Relance »).

- ``ParametresRelances`` : calendrier (étapes, jours, canaux, ton), délais, seuils, jours
  sans envoi, moyens gratuits, rappels périodiques et modèles de messages. Aucune de ces
  valeurs n'est écrite en dur ailleurs ; le calendrier est validé par
  ``regles.relances.CalendrierRelance`` (décisions D40 à D46).
- ``SuiviRecouvrement`` : contestation, abandon, décision de fin de procédure d'une
  facture (créé à la demande).
- ``Relance`` : une étape du calendrier (ou un rappel périodique, répétable) pour une
  facture, ses destinataires choisis, ses envois (``apps.documents``), sa tâche d'appel,
  ses preuves. Un code d'étape enregistré se relit par ``regles.relances.code_etape``.

Les règles sont dans ``regles.relances`` ; ``services`` fournit les faits et stocke les
résultats. Rien ne se supprime (brief §7 « Données »).
"""
from __future__ import annotations

import string
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.actes.models import SansSuppression
from apps.documents.models import Document, Envoi
from apps.facturation.models import Facture
from apps.referentiels.models import Contact
from apps.socle.models import Tache
from regles.relances import (
    CalendrierInvalide,
    CalendrierRelance,
    Canal,
    CodeEtape,
    CodeRappel,
    EtapeCalendrier,
    code_etape,
)


def _montant(verbose_name, **kwargs):
    return models.DecimalField(verbose_name, max_digits=9, decimal_places=2, **kwargs)


# --- Calendrier --------------------------------------------------------------------


def calendrier_defaut() -> list[dict]:
    """Calendrier proposé par le brief (§7 « Calendrier de relance des factures »).

    Ce sont des paramètres, modifiables dans l'écran des paramètres. Décision D43 : plus
    de « fin de la procédure amiable » par défaut ; après la mise en demeure, des rappels
    périodiques continuent sans fin (``rappel_periode_jours``), jusqu'au paiement ou
    jusqu'à ce que l'utilisatrice arrête les relances. L'étape reste activable.
    """
    return [
        {"code": "relance_1", "jour": 30, "canaux": ["email", "sms"], "ton": "courtois"},
        {"code": "relance_2", "jour": 45, "canaux": ["email", "sms"], "ton": "ferme"},
        {"code": "relance_3", "jour": 60, "canaux": ["courrier_simple", "tache_appel"], "ton": ""},
        {"code": "mise_en_demeure", "jour": 75, "canaux": ["recommande_ar", "email"], "ton": ""},
    ]


def calendrier_notaire_defaut() -> list[dict]:
    """Calendrier propre au notaire chargé de la succession (décision D91 du 15/11/2026 :
    « on reprend from scratch avec le notaire mais rapidement ») ; les jours se comptent
    depuis l'envoi de la déclaration de créance. Ensuite, rappels comme pour un payeur.

    # DÉCISION PROVISOIRE : relance 1 à J+10, relance 2 à J+20, relance 3 à J+30, mise en
    # demeure à J+40 (rythme « rapide » non chiffré par l'utilisateur) ; pas de SMS vers
    # une étude notariale. Modifiable dans les paramètres des relances.
    """
    return [
        {"code": "relance_1", "jour": 10, "canaux": ["email"], "ton": "courtois"},
        {"code": "relance_2", "jour": 20, "canaux": ["email"], "ton": "ferme"},
        {"code": "relance_3", "jour": 30, "canaux": ["courrier_simple", "tache_appel"], "ton": ""},
        {"code": "mise_en_demeure", "jour": 40, "canaux": ["recommande_ar", "email"], "ton": ""},
    ]


def jours_sans_envoi_defaut() -> list[int]:
    """Décision D41 : aucun envoi le dimanche (lundi = 0, dimanche = 6)."""
    return [6]


def canaux_gratuits_defaut() -> list[str]:
    """Décision D42 : sous le montant minimal, seulement l'e-mail et l'appel téléphonique."""
    return [Canal.EMAIL.value, Canal.TACHE_APPEL.value]


def rappel_canaux_defaut() -> list[str]:
    """Décision D43 : les rappels périodiques partent par e-mail."""
    return [Canal.EMAIL.value]


NOMS_JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def valider_jours_sans_envoi(valeur) -> None:
    if not isinstance(valeur, list) or any(
            isinstance(j, bool) or not isinstance(j, int) or not 0 <= j <= 6 for j in valeur):
        raise ValidationError("Les jours sans envoi sont des jours de la semaine.")
    if len(set(valeur)) >= 7:
        raise ValidationError("Il faut au moins un jour de la semaine où les relances partent.")


def _valider_liste_canaux(valeur, *, vide_permis: bool) -> None:
    permis = {c.value for c in Canal}
    if not isinstance(valeur, list) or any(c not in permis for c in valeur):
        raise ValidationError("Moyen de relance inconnu.")
    if not vide_permis and not valeur:
        raise ValidationError("Choisissez au moins un moyen.")


def valider_canaux_gratuits(valeur) -> None:
    _valider_liste_canaux(valeur, vide_permis=True)


def valider_rappel_canaux(valeur) -> None:
    _valider_liste_canaux(valeur, vide_permis=False)


_ORDRE_CODES = [c.value for c in CodeEtape]


def etapes_depuis_json(valeur) -> tuple[EtapeCalendrier, ...]:
    """Liste JSON ``[{code, jour, canaux, ton}]`` → étapes ; lève ValidationError."""
    if not isinstance(valeur, list) or not valeur:
        raise ValidationError("Le calendrier est une liste non vide d'étapes.")
    etapes = []
    for rang, element in enumerate(valeur, start=1):
        if not isinstance(element, dict):
            raise ValidationError(f"Étape {rang} : objet {{code, jour, canaux, ton}} attendu.")
        inconnues = set(element) - {"code", "jour", "canaux", "ton"}
        if inconnues:
            raise ValidationError(f"Étape {rang} : clés inconnues {', '.join(sorted(inconnues))}.")
        try:
            code = CodeEtape(element.get("code"))
        except ValueError:
            raise ValidationError(
                f"Étape {rang} : code inconnu ; codes permis : {', '.join(_ORDRE_CODES)}."
            ) from None
        canaux = element.get("canaux")
        if not isinstance(canaux, list):
            raise ValidationError(f"Étape {rang} : « canaux » est une liste.")
        try:
            canaux = tuple(Canal(c) for c in canaux)
        except ValueError:
            raise ValidationError(
                f"Étape {rang} : canal inconnu ; canaux permis : "
                f"{', '.join(c.value for c in Canal)}."
            ) from None
        try:
            etapes.append(EtapeCalendrier(code, element.get("jour"), canaux,
                                          element.get("ton", "") or ""))
        except (TypeError, ValueError) as erreur:
            raise ValidationError(f"Étape {rang} : {erreur}.") from None
    codes = [e.code.value for e in etapes]
    # Garde-fou : les étapes gardent l'ordre du brief (relance 1 → fin de procédure).
    if codes != sorted(codes, key=_ORDRE_CODES.index):
        raise ValidationError("Les étapes doivent suivre l'ordre : "
                              + " → ".join(_ORDRE_CODES) + ".")
    return tuple(etapes)


def valider_calendrier(valeur) -> None:
    etapes = etapes_depuis_json(valeur)
    try:
        CalendrierRelance(echeance_jours=0, etapes=etapes, delai_mise_en_demeure_jours=0,
                          seuil_mise_en_demeure=Decimal("0"), ecart_minimal_jours=1)
    except CalendrierInvalide as erreur:
        raise ValidationError(f"Calendrier invalide : {erreur}.") from None


# --- Modèles de messages -----------------------------------------------------------

# Variables permises dans les messages aux familles et aux établissements : aucune ne
# porte de donnée clinique (brief §6.7 « Contenu », §7 Factures, règle 3).
VARIABLES_MESSAGE = frozenset({
    "reference", "numero", "date_facture", "montant", "solde", "deja_regle", "echeance",
    "iban", "bic", "ordre_cheque", "signature", "telephone",
})
VARIABLES_MISE_EN_DEMEURE = VARIABLES_MESSAGE | {"date_limite", "delai_jours", "date_lettre"}
# Déclaration de créance à la succession (décision du 14/11/2026) : la liste des factures
# et le total sont imprimés par l'application ; aucune variable ne porte de donnée clinique.
VARIABLES_DECLARATION = frozenset({
    "defunt", "date_deces", "reference", "total", "nombre_factures", "factures", "iban", "bic",
    "ordre_cheque", "signature", "telephone", "date_lettre",
})
# SMS : texte court, référence et montant seulement (brief §9 « SMS »).
VARIABLES_SMS = frozenset({"reference", "solde", "montant"})


def _variables(modele: str) -> set[str]:
    try:
        champs = [nom for _, nom, _, _ in string.Formatter().parse(modele) if nom is not None]
    except ValueError as erreur:
        raise ValidationError(f"Modèle mal formé : {erreur}.") from None
    if any(nom == "" or nom.isdigit() for nom in champs):
        raise ValidationError("Les variables se nomment, par exemple {reference}.")
    return {nom.split(".")[0].split("[")[0] for nom in champs}


def _controler(modele: str, permises: frozenset, exigees: tuple[str, ...]) -> None:
    variables = _variables(modele)
    inconnues = variables - permises
    if inconnues:
        raise ValidationError(f"Variables inconnues : {', '.join(sorted(inconnues))}.")
    manquantes = [v for v in exigees if v not in variables]
    if manquantes:
        raise ValidationError(
            "Le modèle doit contenir " + ", ".join(f"{{{v}}}" for v in manquantes) + "."
        )


def valider_objet(modele: str) -> None:
    """Objet d'un e-mail : la référence y figure toujours (§7 Référence de paiement, règle 2)."""
    _controler(modele, VARIABLES_MISE_EN_DEMEURE, ("reference",))


def valider_corps_relance(modele: str) -> None:
    """Corps d'une relance : référence, date de la facture, montant relancé (§6.7 Contenu)."""
    _controler(modele, VARIABLES_MESSAGE, ("reference", "date_facture", "solde"))
    variables = _variables(modele)
    if not variables & {"iban", "ordre_cheque"}:
        raise ValidationError("Le modèle doit rappeler un moyen de paiement : {iban} ou {ordre_cheque}.")


def valider_corps_mise_en_demeure(modele: str) -> None:
    """Demande de paiement avec un délai précis (§7 Règles de relance, règle 6)."""
    _controler(modele, VARIABLES_MISE_EN_DEMEURE,
               ("reference", "date_facture", "solde", "delai_jours", "date_limite"))


def valider_corps_copie(modele: str) -> None:
    _controler(modele, VARIABLES_MISE_EN_DEMEURE, ("reference",))


def valider_suite(modele: str) -> None:
    _controler(modele, VARIABLES_MISE_EN_DEMEURE, ())


def valider_objet_declaration(modele: str) -> None:
    """Objet de la déclaration : la référence « NOM Prénom – n° de facture » y figure
    toujours (décision D93 du 15/11/2026)."""
    _controler(modele, VARIABLES_DECLARATION, ("reference",))


def valider_corps_declaration(modele: str) -> None:
    """Texte de la déclaration : total déclaré, référence à rappeler, moyen de paiement."""
    _controler(modele, VARIABLES_DECLARATION, ("defunt", "factures", "total", "reference"))
    if not _variables(modele) & {"iban", "ordre_cheque"}:
        raise ValidationError("Le modèle doit rappeler un moyen de paiement : {iban} ou "
                              "{ordre_cheque}.")


def valider_sms(modele: str) -> None:
    _controler(modele, VARIABLES_SMS, ("reference",))
    if not _variables(modele) & {"solde", "montant"}:
        raise ValidationError("Le SMS doit contenir {solde} ou {montant}.")


_PAIEMENT = (
    "Moyens de paiement :\n"
    "- par virement sur le compte IBAN {iban} (BIC {bic}) ;\n"
    "- par chèque à l'ordre de {ordre_cheque}.\n\n"
    "Merci de recopier la référence « {reference} » dans le libellé de votre virement "
    "ou au dos de votre chèque : elle permet de rattacher votre paiement.\n\n"
)

# DÉCISION PROVISOIRE : textes sobres rédigés pour le lot 4 ; les textes définitifs
# partiront des messages actuels de l'orthophoniste (brief §14, annexe G).
OBJET_RAPPEL = "Nouveau rappel : facture {reference}"
CORPS_RAPPEL = (
    "Madame, Monsieur,\n\n"
    "La facture {reference} du {date_facture}, d'un montant de {montant}, n'est toujours "
    "pas réglée. Le montant restant dû est de {solde}. Je vous remercie de le régler dès "
    "que possible.\n\n"
    "Si votre règlement est déjà parti, merci de ne pas tenir compte de ce message.\n\n"
    + _PAIEMENT
    + "Vous trouverez la facture en pièce jointe.\n\n"
    "Avec mes remerciements,\n\n"
    "{signature}"
)
# DÉCISION PROVISOIRE (D45) : texte sobre adressé au notaire chargé de la succession ;
# le modèle définitif est demandé à l'utilisateur.
OBJET_SUCCESSION = "Succession : facture {reference} restant due"
CORPS_SUCCESSION = (
    "Maître,\n\n"
    "Vous êtes chargé(e) de la succession de la personne à qui des soins ont été donnés. "
    "La facture {reference} du {date_facture}, d'un montant de {montant}, n'était pas "
    "réglée au jour du décès. Le montant restant dû est de {solde}.\n\n"
    "Je vous remercie de bien vouloir prendre en compte cette somme dans le règlement de "
    "la succession.\n\n"
    + _PAIEMENT
    + "Vous trouverez la facture en pièce jointe.\n\n"
    "Avec mes remerciements,\n\n"
    "{signature}"
)
# DÉCISION PROVISOIRE (décision du 14/11/2026, « c'est une déclaration de créance à la
# succession ») : l'utilisateur n'a pas fourni de modèle ; texte sobre, modifiable dans les
# paramètres des relances. {factures} : une ligne par facture due (numéro, date, montant,
# reste à payer) ; le patient n'a pas de civilité en fiche : « décédé(e) ».
# Décision D93 (15/11/2026) : l'objet porte la référence « NOM Prénom – n° de facture »
# (plusieurs factures : « NOM Prénom – n° X, n° Y », voir ``messages.reference_succession``).
OBJET_DECLARATION_14_NOVEMBRE = ("Succession de {defunt}, décédé(e) le {date_deces} — "
                                 "déclaration de créance")
OBJET_DECLARATION = "Déclaration de créance à la succession — {reference} — décès le {date_deces}"
CORPS_DECLARATION = (
    "Maître,\n\n"
    "Vous êtes chargé(e) de la succession de {defunt}, décédé(e) le {date_deces}. Des "
    "soins lui ont été donnés et facturés avant son décès ; les factures suivantes restent "
    "dues :\n\n"
    "{factures}\n\n"
    "Par la présente, je vous déclare ma créance sur la succession, pour un montant total "
    "de {total}, et vous remercie de bien vouloir la prendre en compte dans le règlement "
    "de la succession.\n\n"
    "Moyens de paiement :\n"
    "- par virement sur le compte IBAN {iban} (BIC {bic}) ;\n"
    "- par chèque à l'ordre de {ordre_cheque}.\n\n"
    "Merci de rappeler la référence « {reference} » avec votre paiement.\n\n"
    "Pour toute question, vous pouvez me joindre au {telephone}.\n\n"
    "Avec mes remerciements,\n\n"
    "{signature}"
)
OBJET_RELANCE_1 = "Rappel : facture {reference}"
CORPS_RELANCE_1 = (
    "Madame, Monsieur,\n\n"
    "Sauf erreur de ma part, la facture {reference} du {date_facture}, d'un montant de "
    "{montant}, n'est pas encore réglée. Le montant restant dû est de {solde}.\n\n"
    "Si votre règlement est déjà parti, merci de ne pas tenir compte de ce message.\n\n"
    + _PAIEMENT
    + "Vous trouverez la facture en pièce jointe.\n\n"
    "Avec mes remerciements,\n\n"
    "{signature}"
)
OBJET_RELANCE_2 = "Deuxième rappel : facture {reference}"
CORPS_RELANCE_2 = (
    "Madame, Monsieur,\n\n"
    "Malgré mon précédent rappel, la facture {reference} du {date_facture}, d'un montant "
    "de {montant}, reste impayée. Je vous demande de régler sans tarder le montant restant "
    "dû de {solde}.\n\n"
    + _PAIEMENT
    + "Vous trouverez la facture en pièce jointe.\n\n"
    "{signature}"
)
OBJET_RELANCE_3 = "Troisième rappel : facture {reference}"
CORPS_RELANCE_3 = (
    "Madame, Monsieur,\n\n"
    "La facture {reference} du {date_facture}, d'un montant de {montant}, reste impayée "
    "malgré deux rappels. Le montant restant dû est de {solde}. Je vous demande de le "
    "régler dès réception de ce courrier.\n\n"
    + _PAIEMENT
    + "Pour toute question, vous pouvez me joindre au {telephone}.\n\n"
    "{signature}"
)
OBJET_MISE_EN_DEMEURE = "Mise en demeure : facture {reference}"
CORPS_MISE_EN_DEMEURE = (
    "Par la présente, je vous mets en demeure de me régler la somme de {solde}, restant "
    "due au titre de la facture {reference} du {date_facture}, d'un montant de {montant}, "
    "demeurée impayée malgré mes relances.\n\n"
    "Je vous demande de procéder à ce paiement dans un délai de {delai_jours} jours à "
    "compter de la date de la présente lettre, soit au plus tard le {date_limite}."
)
SUITE_MISE_EN_DEMEURE = (
    "À défaut de paiement dans ce délai, je me réserve le droit d'engager une procédure "
    "de recouvrement judiciaire, sans autre avis."
)
CORPS_COPIE_MISE_EN_DEMEURE = (
    "Madame, Monsieur,\n\n"
    "Vous trouverez ci-joint la copie de la mise en demeure qui vous est adressée ce jour "
    "par lettre recommandée avec avis de réception, au sujet de la facture {reference}, "
    "ainsi que la facture.\n\n"
    "{signature}"
)
TEXTE_SMS = "Rappel : facture {reference}, reste à régler {solde}. Merci d'indiquer cette référence avec votre paiement."


# --- Paramètres --------------------------------------------------------------------


class ParametresRelances(SansSuppression):
    """Paramètres des relances : une seule ligne (pk = 1), éditable en ligne."""

    PK_UNIQUE = 1

    calendrier = models.JSONField(
        "calendrier de relance", default=calendrier_defaut, validators=[valider_calendrier],
        help_text='Liste JSON d\'étapes {"code", "jour" (après l\'envoi), "canaux", "ton"}.',
    )
    delai_mise_en_demeure_jours = models.PositiveIntegerField(
        "délai laissé par la mise en demeure (jours)", default=15,
    )
    # Décision D42, montant fixé le 14/11/2026 (« 20€ ») : sous ce solde, seulement des
    # moyens gratuits (e-mail, appel) ; jamais de mise en demeure ni d'abandon proposé ; un
    # courrier payant seulement si l'utilisateur coche exprès « Envoyer exceptionnellement
    # par courrier (payant) » pour un destinataire sans e-mail.
    seuil_mise_en_demeure = _montant(
        "montant minimal pour un courrier payant ou une mise en demeure",
        default=Decimal("20.00"), validators=[MinValueValidator(Decimal("0.00"))],
        help_text="Sous ce reste à payer, seulement des relances gratuites (e-mail, appel), "
                  "sauf courrier coché exprès.",
    )
    # Décision D40 : dix jours calendaires au moins entre deux relances.
    ecart_minimal_jours = models.PositiveIntegerField(
        "écart minimal entre deux relances (jours)", default=10,
        validators=[MinValueValidator(1)],
    )
    # Décision D41 : aucun envoi le dimanche.
    jours_sans_envoi = models.JSONField(
        "jours sans envoi", default=jours_sans_envoi_defaut, blank=True,
        validators=[valider_jours_sans_envoi],
        help_text="Jours de la semaine où rien ne part (lundi = 0, dimanche = 6).",
    )
    # Décision D42 : moyens gratuits, seuls permis sous le montant minimal.
    canaux_gratuits = models.JSONField(
        "moyens de relance gratuits", default=canaux_gratuits_defaut, blank=True,
        validators=[valider_canaux_gratuits],
    )
    # Décision D43 : rappels sans fin après les étapes du calendrier.
    # DÉCISION PROVISOIRE : un rappel tous les 30 jours (rythme demandé à l'utilisateur).
    rappel_periode_jours = models.PositiveIntegerField(
        "rappel tous les (jours)", default=30, validators=[MinValueValidator(1)],
    )
    rappel_canaux = models.JSONField(
        "moyens des rappels", default=rappel_canaux_defaut, validators=[valider_rappel_canaux],
    )
    # Décision D91 (15/11/2026) : après un décès, les relances reprennent de zéro pour le
    # notaire, plus vite, depuis la déclaration de créance (calendrier propre).
    calendrier_notaire = models.JSONField(
        "calendrier de relance du notaire", default=calendrier_notaire_defaut,
        validators=[valider_calendrier],
        help_text='Comme le calendrier ; « jour » = jours après la déclaration de créance.',
    )
    # Décision D91 : la déclaration part d'abord par e-mail seul ; sans réponse du notaire
    # notée dans ce délai, son courrier postal est proposé (« dans les 7 jours »).
    delai_courrier_declaration_jours = models.PositiveIntegerField(
        "courrier au notaire s'il n'a pas répondu après (jours)", default=7,
        validators=[MinValueValidator(1)],
    )
    # Option soumise à décision (brief §14) : désactivée par défaut.
    sms_actif = models.BooleanField("SMS dans les relances", default=False)
    # Décision D43 : plus d'alerte ni d'arrêt pour prescription ; ces deux réglages ne
    # servent plus (``services.alertes_prescription`` n'est plus appelée) et ne sont plus
    # affichés. Gardés pour ne rien supprimer.
    duree_prescription_jours = models.PositiveIntegerField(
        "durée de prescription d'une créance (jours)", default=730,
    )
    preavis_prescription_jours = models.PositiveIntegerField(
        "alerte avant la prescription (jours)", default=60,
    )
    telephone_rappel = models.CharField(
        "téléphone pour joindre l'orthophoniste (relance 3)", max_length=30, blank=True,
    )
    objet_relance_1 = models.CharField("relance 1 : objet", max_length=200,
                                       default=OBJET_RELANCE_1, validators=[valider_objet])
    corps_relance_1 = models.TextField("relance 1 (ton courtois) : texte",
                                       default=CORPS_RELANCE_1, validators=[valider_corps_relance])
    objet_relance_2 = models.CharField("relance 2 : objet", max_length=200,
                                       default=OBJET_RELANCE_2, validators=[valider_objet])
    corps_relance_2 = models.TextField("relance 2 (ton ferme) : texte",
                                       default=CORPS_RELANCE_2, validators=[valider_corps_relance])
    objet_relance_3 = models.CharField("relance 3 : objet", max_length=200,
                                       default=OBJET_RELANCE_3, validators=[valider_objet])
    corps_relance_3 = models.TextField("relance 3 (courrier) : texte",
                                       default=CORPS_RELANCE_3, validators=[valider_corps_relance])
    objet_mise_en_demeure = models.CharField(
        "mise en demeure : objet de la copie par e-mail", max_length=200,
        default=OBJET_MISE_EN_DEMEURE, validators=[valider_objet],
    )
    corps_mise_en_demeure = models.TextField(
        "mise en demeure : demande de paiement", default=CORPS_MISE_EN_DEMEURE,
        validators=[valider_corps_mise_en_demeure],
    )
    suite_mise_en_demeure = models.TextField(
        "mise en demeure : suite envisagée", default=SUITE_MISE_EN_DEMEURE,
        validators=[valider_suite],
    )
    corps_copie_mise_en_demeure = models.TextField(
        "mise en demeure : texte de la copie par e-mail", default=CORPS_COPIE_MISE_EN_DEMEURE,
        validators=[valider_corps_copie],
    )
    texte_sms = models.CharField("texte du SMS", max_length=300, default=TEXTE_SMS,
                                 validators=[valider_sms])
    objet_rappel = models.CharField("rappel : objet", max_length=200, default=OBJET_RAPPEL,
                                    validators=[valider_objet])
    corps_rappel = models.TextField("rappel : texte", default=CORPS_RAPPEL,
                                    validators=[valider_corps_relance])
    objet_succession = models.CharField(
        "message au notaire : objet", max_length=200, default=OBJET_SUCCESSION,
        validators=[valider_objet])
    corps_succession = models.TextField(
        "message au notaire : texte", default=CORPS_SUCCESSION,
        validators=[valider_corps_relance])
    objet_declaration = models.CharField(
        "déclaration de créance à la succession : objet", max_length=200,
        default=OBJET_DECLARATION, validators=[valider_objet_declaration])
    corps_declaration = models.TextField(
        "déclaration de créance à la succession : texte", default=CORPS_DECLARATION,
        validators=[valider_corps_declaration])

    class Meta:
        verbose_name = "paramètres des relances"
        verbose_name_plural = "paramètres des relances"

    def __str__(self):
        return "Paramètres des relances"

    @classmethod
    def charger(cls) -> "ParametresRelances":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def clean(self):
        super().clean()
        if self.preavis_prescription_jours > self.duree_prescription_jours:
            raise ValidationError(
                {"preavis_prescription_jours": "Le préavis dépasse la durée de prescription."}
            )

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        # Un calendrier ou un modèle invalide ne s'enregistre jamais, quel que soit le chemin.
        self.full_clean(validate_unique=False)
        super().save(*args, **kwargs)

    def vers_calendrier(self) -> CalendrierRelance:
        """Calendrier pour ``regles.relances`` ; l'échéance vient des paramètres de
        facturation (même valeur que celle imprimée sur la facture)."""
        from apps.facturation.models import ParametresFacturation

        communs = dict(
            echeance_jours=int(ParametresFacturation.charger().echeance_jours),
            delai_mise_en_demeure_jours=int(self.delai_mise_en_demeure_jours),
            seuil_mise_en_demeure=Decimal(self.seuil_mise_en_demeure),
            ecart_minimal_jours=int(self.ecart_minimal_jours),
            jours_sans_envoi=frozenset(int(j) for j in (self.jours_sans_envoi or ())),
            canaux_gratuits=frozenset(Canal(c) for c in (self.canaux_gratuits or ())),
            rappel_periode_jours=int(self.rappel_periode_jours),
            rappel_canaux=tuple(Canal(c) for c in self.rappel_canaux),
        )
        # Décision D91 : le notaire a son propre calendrier (mêmes délais, seuil, jours
        # sans envoi et rappels que pour un payeur).
        notaire = CalendrierRelance(etapes=etapes_depuis_json(self.calendrier_notaire),
                                    **communs)
        return CalendrierRelance(etapes=etapes_depuis_json(self.calendrier), succession=notaire,
                                 **communs)

    def modeles_etape(self, code) -> tuple[str, str]:
        """(objet, corps) de l'étape ou du rappel ; KeyError pour une étape sans message."""
        return {
            CodeEtape.RELANCE_1: (self.objet_relance_1, self.corps_relance_1),
            CodeEtape.RELANCE_2: (self.objet_relance_2, self.corps_relance_2),
            CodeEtape.RELANCE_3: (self.objet_relance_3, self.corps_relance_3),
            CodeEtape.MISE_EN_DEMEURE: (self.objet_mise_en_demeure, self.corps_mise_en_demeure),
            CodeRappel.RAPPEL: (self.objet_rappel, self.corps_rappel),
        }[code_etape(code)]

    def modeles_succession(self) -> tuple[str, str]:
        """(objet, corps) du message au notaire chargé de la succession (D45)."""
        return self.objet_succession, self.corps_succession

    def modeles_declaration(self) -> tuple[str, str]:
        """(objet, corps) de la déclaration de créance à la succession (14/11/2026)."""
        return self.objet_declaration, self.corps_declaration


# --- Suivi du recouvrement ------------------------------------------------------------


class DecisionFinale(models.TextChoices):
    AUCUNE = "", "Aucune"
    ABANDON = "abandon", "Abandon de créance"
    ACTION_EN_JUSTICE = "action_en_justice", "Action en justice"


class SuiviRecouvrement(SansSuppression):
    """État du recouvrement d'une facture hors calendrier : contestation, abandon,
    décision de fin de procédure (brief §6.7 « Arrêts », « Fin de procédure »)."""

    facture = models.OneToOneField(Facture, on_delete=models.PROTECT, related_name="recouvrement")
    contestee_le = models.DateTimeField("contestée le", null=True, blank=True)
    motif_contestation = models.TextField("motif de la contestation", blank=True)
    contestation_levee_le = models.DateTimeField("contestation levée le", null=True, blank=True)
    abandonnee_le = models.DateTimeField("créance abandonnée le", null=True, blank=True)
    motif_abandon = models.TextField("motif de l'abandon", blank=True)
    decision_finale = models.CharField(
        "décision de fin de procédure", max_length=20, choices=DecisionFinale.choices,
        blank=True, default=DecisionFinale.AUCUNE,
    )
    decidee_le = models.DateTimeField("décidée le", null=True, blank=True)
    dossier_exporte_le = models.DateTimeField("dossier exporté le", null=True, blank=True)

    class Meta:
        verbose_name = "suivi du recouvrement"
        verbose_name_plural = "suivis du recouvrement"

    def __str__(self):
        return f"Recouvrement de la facture n°{self.facture_id}"

    @property
    def contestee(self) -> bool:
        if self.contestee_le is None:
            return False
        return self.contestation_levee_le is None or self.contestation_levee_le < self.contestee_le


# --- Relances --------------------------------------------------------------------------


class StatutRelance(models.TextChoices):
    PROPOSEE = "proposee", "Proposée"
    A_CONFIRMER = "a_confirmer", "À confirmer"
    ENVOYEE = "envoyee", "Envoyée"
    ANNULEE = "annulee", "Annulée"


STATUTS_EN_COURS = (StatutRelance.PROPOSEE, StatutRelance.A_CONFIRMER)


CHOIX_ETAPES = [(c.value, c.value) for c in CodeEtape] + [(CodeRappel.RAPPEL.value,
                                                             CodeRappel.RAPPEL.value)]


class Relance(SansSuppression):
    """Une étape du calendrier de relance pour une facture (brief §8 « Relance »), ou un
    rappel périodique (décision D43) : il peut y en avoir plusieurs par facture.

    ``envoyee_le`` est la date qui compte pour l'étape suivante. ``montant`` est le solde
    relancé au moment de la préparation (un paiement partiel ne relance que le solde).
    """

    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="relances")
    etape = models.CharField("étape", max_length=20, choices=CHOIX_ETAPES)
    statut = models.CharField(max_length=12, choices=StatutRelance.choices,
                              default=StatutRelance.A_CONFIRMER, db_index=True)
    date_due = models.DateField("due le")
    montant = _montant("solde relancé")
    destinataires = models.ManyToManyField(Contact, blank=True, related_name="relances")
    # Décision D91 (15/11/2026) : relance du cycle repris de zéro avec le notaire, après la
    # déclaration de créance à la succession (calendrier propre au notaire).
    succession = models.BooleanField("relance au notaire (succession)", default=False)
    # Facture d'établissement : destinataire sans contact (brief §6.8), copie des
    # coordonnées de facturation au moment de la préparation.
    destinataire_nom = models.CharField("établissement destinataire", max_length=300,
                                        blank=True)
    destinataire_email = models.EmailField("e-mail de facturation", blank=True)
    destinataire_adresse = models.TextField("adresse postale de l'établissement", blank=True)
    canaux = models.JSONField(
        default=dict, blank=True,
        help_text="Canaux retenus par destinataire : {identifiant du contact: [canaux]}.",
    )
    signalements = models.JSONField(
        default=list, blank=True,
        help_text="Destinataires ou canaux impossibles : [{contact, canal, motif}].",
    )
    envois = models.ManyToManyField(Envoi, blank=True, related_name="relances")
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="+", null=True, blank=True,
        help_text="Lettre de mise en demeure (le courrier d'une relance 3 est sur l'envoi).",
    )
    date_lettre = models.DateField("date de la lettre", null=True, blank=True)
    date_limite = models.DateField("date limite de paiement (mise en demeure)",
                                   null=True, blank=True)
    tache_appel = models.ForeignKey(Tache, on_delete=models.PROTECT, related_name="+",
                                    null=True, blank=True)
    numero_suivi = models.CharField("numéro de suivi du courrier", max_length=200, blank=True)
    avis_reception = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="+", null=True, blank=True,
        verbose_name="avis de réception",
    )
    validee_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="+", null=True, blank=True)
    validee_le = models.DateTimeField("validée le", null=True, blank=True)
    envoyee_le = models.DateTimeField("envoyée le", null=True, blank=True)
    annulee_le = models.DateTimeField("annulée le", null=True, blank=True)
    motif_annulation = models.CharField("motif de l'annulation", max_length=40, blank=True)

    class Meta:
        verbose_name = "relance"
        ordering = ["facture", "date_due", "pk"]
        constraints = [
            # Une seule relance non annulée par étape du calendrier, et par cycle (famille,
            # puis notaire repris de zéro : D91) ; les rappels se répètent (D43), mais un
            # seul est en préparation à la fois.
            models.UniqueConstraint(
                fields=["facture", "etape", "succession"],
                condition=~Q(statut="annulee") & ~Q(etape="rappel"),
                name="une_relance_active_par_etape",
            ),
            models.UniqueConstraint(
                fields=["facture"],
                condition=Q(etape="rappel") & Q(statut__in=["proposee", "a_confirmer"]),
                name="un_rappel_en_cours_par_facture",
            ),
            models.CheckConstraint(
                condition=~Q(statut="envoyee") | Q(envoyee_le__isnull=False),
                name="relance_envoyee_datee",
            ),
        ]

    def __str__(self):
        # Jamais de nom : peut apparaître dans un journal technique.
        return f"Relance n°{self.pk} ({self.etape}, facture n°{self.facture_id})"

    @property
    def code(self) -> CodeEtape | CodeRappel:
        return code_etape(self.etape)

    @property
    def est_rappel(self) -> bool:
        return self.etape == CodeRappel.RAPPEL.value

    @property
    def en_cours(self) -> bool:
        return self.statut in STATUTS_EN_COURS

    @property
    def est_mise_en_demeure(self) -> bool:
        return self.etape == CodeEtape.MISE_EN_DEMEURE.value


# --- Déclaration de créance à la succession ----------------------------------------------


class DeclarationCreance(SansSuppression):
    """Déclaration de créance à la succession d'un patient décédé (décision du
    14/11/2026) : le premier message au notaire chargé de la succession, une lettre (PDF)
    qui regroupe toutes les factures dues du patient, après aperçu et confirmation.

    Décision D91 (15/11/2026) : elle part d'abord par e-mail seul (notaire sans e-mail :
    courrier seulement s'il est coché exprès). Sans réponse du notaire notée
    (``reponse_recue_le``) dans le délai réglé, le courrier postal (une page : la lettre
    et le tableau des factures, sans les factures) est proposé dans la revue et ne part
    qu'après validation (``courrier_document``, ``courrier_envoye_le``). Ensuite, les
    relances reprennent de zéro pour le notaire, selon son propre calendrier.
    """

    patient = models.ForeignKey("referentiels.Patient", on_delete=models.PROTECT,
                                related_name="declarations_creance")
    notaire = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="+")
    factures = models.ManyToManyField(Facture, related_name="declarations_creance")
    montant = _montant("total déclaré")
    statut = models.CharField(max_length=12, choices=StatutRelance.choices,
                              default=StatutRelance.A_CONFIRMER, db_index=True)
    canaux = models.JSONField(default=list, blank=True)
    signalements = models.JSONField(default=list, blank=True)
    envois = models.ManyToManyField(Envoi, blank=True, related_name="declarations_creance")
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="+",
                                 null=True, blank=True, help_text="Lettre de déclaration.")
    date_lettre = models.DateField("date de la lettre", null=True, blank=True)
    validee_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="+", null=True, blank=True)
    validee_le = models.DateTimeField("validée le", null=True, blank=True)
    envoyee_le = models.DateTimeField("envoyée le", null=True, blank=True)
    annulee_le = models.DateTimeField("annulée le", null=True, blank=True)
    motif_annulation = models.CharField("motif de l'annulation", max_length=40, blank=True)
    # Décision D91 : réponse du notaire (notée à la main, ou plus tard par la relève de la
    # boîte mail : ``services.noter_reponse_du_notaire``) ; vide par défaut.
    reponse_recue_le = models.DateField("réponse du notaire reçue le", null=True, blank=True)
    courrier_document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="+", null=True, blank=True,
        help_text="Lettre envoyée par courrier, faute de réponse du notaire à l'e-mail.")
    courrier_date_lettre = models.DateField("date de la lettre du courrier", null=True,
                                            blank=True)
    courrier_envoye_le = models.DateTimeField("courrier envoyé le", null=True, blank=True)

    class Meta:
        verbose_name = "déclaration de créance à la succession"
        verbose_name_plural = "déclarations de créance à la succession"
        ordering = ["patient", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["patient"], condition=Q(statut__in=["proposee", "a_confirmer"]),
                name="une_declaration_en_cours_par_patient",
            ),
            models.CheckConstraint(
                condition=~Q(statut="envoyee") | Q(envoyee_le__isnull=False),
                name="declaration_envoyee_datee",
            ),
        ]

    def __str__(self):
        # Jamais de nom : peut apparaître dans un journal technique.
        return f"Déclaration de créance n°{self.pk} (patient n°{self.patient_id})"

    @property
    def en_cours(self) -> bool:
        return self.statut in STATUTS_EN_COURS


__all__ = [
    "DeclarationCreance",
    "ParametresRelances", "SuiviRecouvrement", "DecisionFinale", "Relance", "StatutRelance",
    "STATUTS_EN_COURS", "calendrier_defaut", "calendrier_notaire_defaut",
    "valider_calendrier", "etapes_depuis_json",
    "jours_sans_envoi_defaut", "canaux_gratuits_defaut", "rappel_canaux_defaut", "NOMS_JOURS",
]
