"""Relances et recouvrement des factures (brief §6.7, §7 « Calendrier de relance »,
« Règles de relance », « Référence de paiement », §8 « Relance »).

- ``ParametresRelances`` : calendrier (étapes, jours, canaux, ton), délais, seuils et
  modèles de messages. Aucune de ces valeurs n'est écrite en dur ailleurs ; le
  calendrier est validé par ``regles.relances.CalendrierRelance``.
- ``SuiviRecouvrement`` : contestation, abandon, décision de fin de procédure d'une
  facture (créé à la demande).
- ``Relance`` : une étape du calendrier pour une facture, ses destinataires choisis,
  ses envois (``apps.documents``), sa tâche d'appel, ses preuves.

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
    EtapeCalendrier,
)


def _montant(verbose_name, **kwargs):
    return models.DecimalField(verbose_name, max_digits=9, decimal_places=2, **kwargs)


# --- Calendrier --------------------------------------------------------------------


def calendrier_defaut() -> list[dict]:
    """Calendrier proposé par le brief (§7 « Calendrier de relance des factures »).

    Ce sont des paramètres, modifiables dans l'écran des paramètres ; le brief les
    soumet à validation (§14).
    """
    return [
        {"code": "relance_1", "jour": 30, "canaux": ["email", "sms"], "ton": "courtois"},
        {"code": "relance_2", "jour": 45, "canaux": ["email", "sms"], "ton": "ferme"},
        {"code": "relance_3", "jour": 60, "canaux": ["courrier_simple", "tache_appel"], "ton": ""},
        {"code": "mise_en_demeure", "jour": 75, "canaux": ["recommande_ar", "email"], "ton": ""},
        {"code": "fin_amiable", "jour": 90, "canaux": ["tache_decision"], "ton": ""},
    ]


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
    # DÉCISION PROVISOIRE : 0,00 € = jamais d'abandon proposé d'office ; montant à fixer
    # par l'utilisateur (brief §7 règle 5, §14).
    seuil_mise_en_demeure = _montant(
        "montant minimal pour une mise en demeure", default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text="Sous ce solde, la procédure s'arrête à la relance 3 et propose l'abandon.",
    )
    # DÉCISION PROVISOIRE : 7 jours, rythme de la revue hebdomadaire (absent du brief).
    ecart_minimal_jours = models.PositiveIntegerField(
        "écart minimal entre deux étapes (jours)", default=7, validators=[MinValueValidator(1)],
    )
    # Option soumise à décision (brief §14) : désactivée par défaut.
    sms_actif = models.BooleanField("SMS dans les relances", default=False)
    # DÉCISION PROVISOIRE : deux ans (Legalstart, facture à un particulier) et deux mois
    # de préavis ; durée à confirmer pour des soins (brief §7 règle 7, §14).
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

        return CalendrierRelance(
            echeance_jours=int(ParametresFacturation.charger().echeance_jours),
            etapes=etapes_depuis_json(self.calendrier),
            delai_mise_en_demeure_jours=int(self.delai_mise_en_demeure_jours),
            seuil_mise_en_demeure=Decimal(self.seuil_mise_en_demeure),
            ecart_minimal_jours=int(self.ecart_minimal_jours),
        )

    def modeles_etape(self, code: CodeEtape) -> tuple[str, str]:
        """(objet, corps) de l'étape ; ValueError pour une étape sans message."""
        return {
            CodeEtape.RELANCE_1: (self.objet_relance_1, self.corps_relance_1),
            CodeEtape.RELANCE_2: (self.objet_relance_2, self.corps_relance_2),
            CodeEtape.RELANCE_3: (self.objet_relance_3, self.corps_relance_3),
            CodeEtape.MISE_EN_DEMEURE: (self.objet_mise_en_demeure, self.corps_mise_en_demeure),
        }[code]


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


class Relance(SansSuppression):
    """Une étape du calendrier de relance pour une facture (brief §8 « Relance »).

    ``envoyee_le`` est la date qui compte pour l'étape suivante. ``montant`` est le solde
    relancé au moment de la préparation (un paiement partiel ne relance que le solde).
    """

    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="relances")
    etape = models.CharField("étape", max_length=20,
                             choices=[(c.value, c.value) for c in CodeEtape])
    statut = models.CharField(max_length=12, choices=StatutRelance.choices,
                              default=StatutRelance.A_CONFIRMER, db_index=True)
    date_due = models.DateField("due le")
    montant = _montant("solde relancé")
    destinataires = models.ManyToManyField(Contact, blank=True, related_name="relances")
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
            models.UniqueConstraint(
                fields=["facture", "etape"], condition=~Q(statut="annulee"),
                name="une_relance_active_par_etape",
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
    def code(self) -> CodeEtape:
        return CodeEtape(self.etape)

    @property
    def en_cours(self) -> bool:
        return self.statut in STATUTS_EN_COURS

    @property
    def est_mise_en_demeure(self) -> bool:
        return self.etape == CodeEtape.MISE_EN_DEMEURE.value


__all__ = [
    "ParametresRelances", "SuiviRecouvrement", "DecisionFinale", "Relance", "StatutRelance",
    "STATUTS_EN_COURS", "calendrier_defaut", "valider_calendrier", "etapes_depuis_json",
]
