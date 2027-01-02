"""Facturation des patients (brief §6.5, §6.6 « Créances », §7 « Factures », §8).

- ``Creance`` : somme attendue de la CPAM, d'un payeur ou d'un établissement pour un
  acte, facturée ou non. Créée et tenue à jour par ``creances.synchroniser_creances``.
- ``Facture`` / ``LigneFacture`` : brouillon sans numéro, puis facture émise, figée
  (numéro, PDF archivé avec son empreinte). Une facture fausse est annulée (elle garde
  son numéro, qui ne resservira jamais) puis refaite (décision D30 : jamais d'avoir).
  ``Avoir`` est un modèle hérité : il ne sert plus qu'à consulter les avoirs anciens.
- ``DemandeAttestation`` : suivie en parallèle d'un acte facturé en totalité (circuit F).
- ``ParametresFacturation`` et ``Compteur`` : formats, délais, textes et séries de
  numéros ; aucune de ces valeurs n'est écrite en dur ailleurs.

Règle transversale : rien ne se supprime (brief §7 « Données »).
"""
from __future__ import annotations

import string
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.actes.models import (
    MESSAGE_SANS_SUPPRESSION,
    Acte,
    SansSuppression,
    SansSuppressionQuerySet,
)
from apps.documents.models import Document
from apps.referentiels.models import Contact, EntiteFacturation, Lieu, Patient
from apps.socle import horloge


def _montant(verbose_name, **kwargs):
    return models.DecimalField(verbose_name, max_digits=9, decimal_places=2, **kwargs)


class ContenuFige(ValidationError):
    """Une facture émise, ses lignes et un avoir (hérité) ne se modifient plus (brief §7
    Factures, règle 2)."""


# --- Validation des paramètres -----------------------------------------------------

VARIABLES_NUMERO = frozenset({"annee", "sequence"})
# Variables disponibles dans les modèles d'objet et de corps des e-mails de facture.
VARIABLES_MESSAGE = frozenset({
    "reference", "montant", "echeance", "iban", "bic", "ordre_cheque", "signature",
    "numero", "date_facture",
})


def _variables(modele: str) -> set[str]:
    try:
        champs = [nom for _, nom, _, _ in string.Formatter().parse(modele) if nom is not None]
    except ValueError as erreur:
        raise ValidationError(f"Modèle mal formé : {erreur}.") from None
    return {nom.split(".")[0].split("[")[0] for nom in champs}


def valider_format_numero(modele: str) -> None:
    """Le format doit contenir ``{sequence}`` et seulement ``{annee}`` / ``{sequence}``."""
    variables = _variables(modele)
    if "sequence" not in variables:
        raise ValidationError("Le format doit contenir {sequence}.")
    inconnues = variables - VARIABLES_NUMERO
    if inconnues:
        raise ValidationError(f"Variables inconnues : {', '.join(sorted(inconnues))}.")
    try:
        exemple = modele.format(annee=2026, sequence=1)
    except (ValueError, KeyError, IndexError) as erreur:
        raise ValidationError(f"Format inutilisable : {erreur}.") from None
    if not exemple.strip() or len(exemple) > 40:
        raise ValidationError("Le numéro produit doit faire 1 à 40 caractères.")


def valider_modele_message(modele: str) -> None:
    """Un modèle d'e-mail doit citer ``{reference}`` (brief §7 Référence de paiement, règle 2)."""
    variables = _variables(modele)
    inconnues = variables - VARIABLES_MESSAGE
    if inconnues:
        raise ValidationError(f"Variables inconnues : {', '.join(sorted(inconnues))}.")
    if "reference" not in variables:
        raise ValidationError("Le modèle doit contenir {reference}.")


# Variables des messages de facture d'établissement (lot 6) : celles des factures des
# patients, plus le nom de l'établissement et la période facturée.
VARIABLES_MESSAGE_ETABLISSEMENT = VARIABLES_MESSAGE | {"etablissement", "periode"}


def valider_modele_message_etablissement(modele: str) -> None:
    """Un modèle d'e-mail de facture d'établissement cite le numéro de facture, seul ou
    dans la référence (brief §7 Référence de paiement, règle 3)."""
    variables = _variables(modele)
    inconnues = variables - VARIABLES_MESSAGE_ETABLISSEMENT
    if inconnues:
        raise ValidationError(f"Variables inconnues : {', '.join(sorted(inconnues))}.")
    if not variables & {"numero", "reference"}:
        raise ValidationError("Le modèle doit contenir {numero} ou {reference}.")


# --- Paramètres --------------------------------------------------------------------

# DÉCISION PROVISOIRE : textes sobres écrits pour le lot 3 ; les textes définitifs
# partiront des messages actuels de l'orthophoniste (brief §14, annexe G).
OBJET_FACTURE_DEFAUT = "Facture {reference}"
CORPS_FACTURE_DEFAUT = (
    "Madame, Monsieur,\n\n"
    "Veuillez trouver ci-joint la facture {reference}, d'un montant de {montant}, "
    "à régler avant le {echeance}.\n\n"
    "Moyens de paiement :\n"
    "- par virement sur le compte IBAN {iban} (BIC {bic}) ;\n"
    "- par chèque à l'ordre de {ordre_cheque}.\n\n"
    "Merci de recopier la référence « {reference} » dans le libellé de votre virement "
    "ou au dos de votre chèque : elle permet de rattacher votre paiement.\n\n"
    "Avec mes remerciements,\n\n"
    "{signature}"
)
# DÉCISION PROVISOIRE (lot 6) : textes sobres en attendant le message actuel aux
# établissements (brief §14, annexe G). {reference} vaut le numéro de facture sur une
# facture mensuelle, « NOM Prénom – n° » sur une facture par patient.
OBJET_FACTURE_ETABLISSEMENT_DEFAUT = "Facture {reference}"
CORPS_FACTURE_ETABLISSEMENT_DEFAUT = (
    "Madame, Monsieur,\n\n"
    "Veuillez trouver ci-joint la facture n° {numero} du {date_facture} adressée à "
    "{etablissement}, pour les actes réalisés {periode}, d'un montant de {montant}, "
    "à régler avant le {echeance}.\n\n"
    "Moyens de paiement :\n"
    "- par virement sur le compte IBAN {iban} (BIC {bic}) ;\n"
    "- par chèque à l'ordre de {ordre_cheque}.\n\n"
    "Merci d'indiquer le numéro de facture « {numero} » dans le libellé de votre virement "
    "ou avec votre règlement : il permet de rattacher votre paiement.\n\n"
    "Avec mes remerciements,\n\n"
    "{signature}"
)


class ParametresFacturation(SansSuppression):
    """Paramètres de la facturation des patients : une seule ligne (pk = 1)."""

    PK_UNIQUE = 1

    format_numero = models.CharField(
        "format du numéro de facture", max_length=60, default="{annee}-{sequence:04d}",
        validators=[valider_format_numero],
        help_text="Variables : {annee} (année d'émission), {sequence} (numéro continu).",
    )
    numero_depart = models.PositiveIntegerField(
        "premier numéro de la série des factures", default=1, validators=[MinValueValidator(1)],
        help_text="Pris en compte tant qu'aucune facture n'a été émise.",
    )
    format_numero_avoir = models.CharField(
        "format du numéro d'avoir", max_length=60, default="AV-{annee}-{sequence:04d}",
        validators=[valider_format_numero],
    )
    # DÉCISION PROVISOIRE : la série des avoirs a son propre numéro de départ.
    numero_depart_avoir = models.PositiveIntegerField(
        "premier numéro de la série des avoirs", default=1, validators=[MinValueValidator(1)],
        help_text="Pris en compte tant qu'aucun avoir n'a été émis.",
    )
    echeance_jours = models.PositiveIntegerField("échéance (jours après émission)", default=30)
    regroupement_jours = models.PositiveIntegerField(
        "regroupement des actes (jours)", default=0,
        help_text="0 : une facture par patient, payeur et jour d'acte ; N : les actes du "
                  "même patient et du même payeur distants d'au plus N jours se regroupent.",
    )
    modele_objet_facture = models.CharField(
        "objet de l'e-mail de facture", max_length=200, default=OBJET_FACTURE_DEFAUT,
        validators=[valider_modele_message],
    )
    modele_corps_facture = models.TextField(
        "corps de l'e-mail de facture", default=CORPS_FACTURE_DEFAUT,
        validators=[valider_modele_message],
    )
    mention_legale_facture = models.TextField("mention légale des factures", blank=True)
    # Décision D156 : présentation des factures d'établissement.
    banque = models.CharField("nom de la banque", max_length=100, blank=True)
    logo = models.ForeignKey("documents.Document", on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+", editable=False)
    modele_objet_facture_etablissement = models.CharField(
        "objet de l'e-mail de facture d'établissement", max_length=200,
        default=OBJET_FACTURE_ETABLISSEMENT_DEFAUT,
        validators=[valider_modele_message_etablissement],
    )
    modele_corps_facture_etablissement = models.TextField(
        "corps de l'e-mail de facture d'établissement",
        default=CORPS_FACTURE_ETABLISSEMENT_DEFAUT,
        validators=[valider_modele_message_etablissement],
    )

    class Meta:
        verbose_name = "paramètres de facturation"
        verbose_name_plural = "paramètres de facturation"

    def __str__(self):
        return "Paramètres de facturation"

    @classmethod
    def charger(cls) -> "ParametresFacturation":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)


class SerieNumero(models.TextChoices):
    FACTURE = "facture", "Factures"
    AVOIR = "avoir", "Avoirs"
    # Factures reprises du classeur de suivi (annexe F) : série à part, hors de la série
    # légale des factures émises par l'application (aucun trou, aucun doublon dans celle-ci).
    REPRISE = "reprise", "Factures reprises du classeur"


class Compteur(SansSuppression):
    """Dernier numéro attribué d'une série (0 : aucun encore). Ne se modifie que par
    ``numerotation.suivant``, dans la transaction de l'émission."""

    serie = models.CharField(max_length=20, choices=SerieNumero.choices, unique=True)
    dernier_numero = models.PositiveIntegerField("dernier numéro attribué", default=0)

    class Meta:
        verbose_name = "compteur de numéros"
        verbose_name_plural = "compteurs de numéros"

    def __str__(self):
        return f"Série {self.serie} : {self.dernier_numero}"


# --- Factures ----------------------------------------------------------------------


class TypeFacture(models.TextChoices):
    TICKET_MODERATEUR = "ticket_moderateur", "Ticket modérateur"
    TOTAL = "total", "Montant total"
    ETABLISSEMENT = "etablissement", "Établissement"
    # Facture reprise du classeur de suivi : le classeur ne dit pas s'il s'agit d'un
    # ticket modérateur ou d'un montant total ; le type n'est pas deviné.
    REPRISE = "reprise", "Reprise du classeur (type d'origine inconnu)"


class OrigineFacture(models.TextChoices):
    """D'où vient une facture, ou une créance : émise par l'application, ou reprise du
    classeur de suivi « Comptes Factures Cab Ortho » (brief §6.6, annexe F)."""

    APPLICATION = "", "Émise par l'application"
    CLASSEUR = "classeur", "Reprise du classeur de suivi"


class StatutFacture(models.TextChoices):
    BROUILLON = "brouillon", "Brouillon"
    EMISE = "emise", "Émise"
    ENVOYEE = "envoyee", "Envoyée"
    PAYEE = "payee", "Payée"
    ANNULEE = "annulee", "Annulée"


class StatutFeuilleSoins(models.TextChoices):
    VIDE = "", "Sans objet"
    A_FAIRE = "a_faire", "À faire"
    ENVOYEE = "envoyee", "Envoyée"
    PAS_BESOIN = "pas_besoin", "Pas besoin"


# Seuls ces champs évoluent encore sur une facture émise (suivi).
CHAMPS_SUIVI_FACTURE = frozenset({
    "statut", "statut_feuille_soins", "envoyee_le", "payee_le", "annulee_le", "modifie_le",
    "motif_annulation", "annulee_par", "annulee_par_id", "remise_papier_le",
})


class FactureQuerySet(SansSuppressionQuerySet):
    def brouillons(self):
        return self.filter(statut=StatutFacture.BROUILLON)

    def emises(self):
        """Factures numérotées non annulées (émises, envoyées ou payées)."""
        return self.filter(statut__in=STATUTS_EMIS)

    def update(self, **kwargs):
        if set(kwargs) - CHAMPS_SUIVI_FACTURE:
            raise ContenuFige("Le contenu d'une facture ne se modifie pas en masse.")
        return super().update(**kwargs)


class Facture(SansSuppression):
    """Facture d'un patient à un payeur (brief §6.5), ou facture d'établissement
    (brief §6.8 : par patient, ou mensuelle multi-patients sans ``patient``). Figée dès
    l'émission."""

    numero = models.CharField("numéro", max_length=40, blank=True, default="")
    type = models.CharField(max_length=20, choices=TypeFacture.choices)
    # Vide sur une facture d'établissement mensuelle, qui porte N patients (lot 6).
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="factures",
                                null=True, blank=True)
    # Facture d'établissement (lot 6) : lieu facturé, entité éventuelle, période.
    lieu = models.ForeignKey(Lieu, on_delete=models.PROTECT, related_name="factures",
                             null=True, blank=True)
    entite = models.ForeignKey(EntiteFacturation, on_delete=models.PROTECT,
                               related_name="factures", null=True, blank=True,
                               verbose_name="entité de facturation")
    periode_debut = models.DateField("début de la période facturée", null=True, blank=True)
    periode_fin = models.DateField("fin de la période facturée", null=True, blank=True)
    destinataire_email = models.EmailField(
        "e-mail de facturation (figé à l'émission)", blank=True)
    destinataire = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="factures", null=True, blank=True
    )
    destinataire_nom = models.CharField("nom du destinataire (figé)", max_length=300, blank=True)
    destinataire_adresse = models.TextField("adresse du destinataire (figée)", blank=True)
    reference_paiement = models.CharField("référence de paiement", max_length=300, blank=True)
    date_emission = models.DateField("date d'émission", null=True, blank=True)
    echeance = models.DateField("échéance", null=True, blank=True)
    total = _montant("total", default=Decimal("0.00"))
    statut = models.CharField(
        max_length=10, choices=StatutFacture.choices, default=StatutFacture.BROUILLON,
        db_index=True,
    )
    statut_feuille_soins = models.CharField(
        "feuille de soins papier", max_length=12, choices=StatutFeuilleSoins.choices,
        blank=True, default=StatutFeuilleSoins.VIDE,
    )
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    empreinte_pdf = models.CharField("empreinte SHA-256 du PDF", max_length=64, blank=True)
    emise_le = models.DateTimeField("émise le", null=True, blank=True)
    emise_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
        null=True, blank=True,
    )
    envoyee_le = models.DateTimeField("envoyée le", null=True, blank=True)
    # Décision D155 : imprimée et remise à l'établissement, sans e-mail.
    remise_papier_le = models.DateTimeField("remise sur papier le", null=True, blank=True)
    payee_le = models.DateTimeField("payée le", null=True, blank=True)
    annulee_le = models.DateTimeField("annulée le", null=True, blank=True)
    # Annulation d'une facture fausse (décision D30) : motif et auteur. Le numéro reste.
    motif_annulation = models.TextField("motif de l'annulation", blank=True)
    annulee_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
        null=True, blank=True, verbose_name="annulée par",
    )
    # Reprise du classeur de suivi (lot 4, annexe F) : origine, clé d'idempotence (empreinte
    # SHA-256 de « patient normalisé | date | montant | rang », sans nom en clair) et note
    # de reprise (valeurs interprétées, jamais le texte brut des cellules).
    origine = models.CharField(
        max_length=10, choices=OrigineFacture.choices, blank=True,
        default=OrigineFacture.APPLICATION,
    )
    cle_origine = models.CharField("clé d'origine (reprise)", max_length=64, blank=True,
                                   default="", editable=False)
    note_reprise = models.TextField("note de reprise", blank=True)

    objects = FactureQuerySet.as_manager()

    class Meta:
        verbose_name = "facture"
        ordering = ["-date_emission", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["numero"], condition=~Q(numero=""), name="facture_numero_unique"
            ),
            models.CheckConstraint(
                condition=Q(statut="brouillon") | ~Q(numero="") | Q(emise_le__isnull=True),
                name="facture_emise_numerotee",
            ),
            # Une facture au payeur a toujours un patient ; une facture d'établissement
            # a toujours un lieu (lot 6).
            models.CheckConstraint(
                condition=Q(type="etablissement") | Q(patient__isnull=False),
                name="facture_payeur_avec_patient",
            ),
            models.CheckConstraint(
                condition=~Q(type="etablissement") | Q(lieu__isnull=False),
                name="facture_etablissement_avec_lieu",
            ),
            # Reprise du classeur : une clé d'origine par facture reprise ; le type
            # « reprise » est réservé aux factures reprises.
            models.UniqueConstraint(
                fields=["cle_origine"], condition=~Q(cle_origine=""),
                name="facture_cle_origine_unique",
            ),
            models.CheckConstraint(
                condition=~Q(type="reprise") | Q(origine="classeur"),
                name="facture_type_reprise_reprise",
            ),
        ]

    def __str__(self):
        # Jamais le nom du patient : peut apparaître dans un journal technique.
        if self.numero:
            return f"Facture {self.numero}"
        return f"Brouillon de facture n°{self.pk}"

    @property
    def est_etablissement(self) -> bool:
        return self.type == TypeFacture.ETABLISSEMENT

    @property
    def nom_affiche(self) -> str:
        """Ce que les listes affichent à la place du patient : « NOM Prénom » d'une facture
        au payeur, nom de l'établissement (ou de l'entité) d'une facture d'établissement."""
        if self.est_etablissement:
            if self.destinataire_nom:
                return self.destinataire_nom
            if self.entite_id:
                return self.entite.nom
            return self.lieu.nom_affichage if self.lieu_id else ""
        return self.patient.reference if self.patient_id else ""

    @property
    def est_brouillon(self) -> bool:
        return self.statut == StatutFacture.BROUILLON

    @property
    def est_emise(self) -> bool:
        """Numérotée et non annulée."""
        return self.statut in STATUTS_EMIS

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values().first()
            if avant and avant["statut"] != StatutFacture.BROUILLON:
                modifies = [
                    champ.attname for champ in self._meta.concrete_fields
                    if champ.attname not in CHAMPS_SUIVI_FACTURE
                    and avant[champ.attname] != getattr(self, champ.attname)
                ]
                if modifies:
                    raise ContenuFige(
                        "Une facture émise ne se modifie plus : pour la corriger, "
                        "annulez-la puis refaites-la."
                    )
        super().save(*args, **kwargs)


STATUTS_EMIS = (StatutFacture.EMISE, StatutFacture.ENVOYEE, StatutFacture.PAYEE)


class NatureLigne(models.TextChoices):
    ACTE = "acte", "Acte"
    INDEMNITE_FORFAITAIRE = "indemnite_forfaitaire", "Indemnité forfaitaire"
    INDEMNITE_KILOMETRIQUE = "indemnite_kilometrique", "Indemnité kilométrique"


class LigneFactureQuerySet(SansSuppressionQuerySet):
    def update(self, **kwargs):
        raise ContenuFige("Les lignes d'une facture ne se modifient pas en masse.")

    def bulk_create(self, *args, **kwargs):
        raise ContenuFige("Les lignes d'une facture se créent une à une.")


class LigneFacture(SansSuppression):
    """Ligne d'une facture. Aucune note de séance ni donnée clinique (brief §7 Factures, règle 3)."""

    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="lignes")
    acte = models.ForeignKey(
        Acte, on_delete=models.PROTECT, related_name="lignes_facture", null=True, blank=True
    )
    ordre = models.PositiveIntegerField()
    nature = models.CharField(max_length=25, choices=NatureLigne.choices)
    date_acte = models.DateField("date de l'acte")
    libelle = models.CharField("intitulé", max_length=300)
    cotation = models.CharField(max_length=40, blank=True)
    prescripteur = models.CharField(max_length=300, blank=True)
    # « NOM Prénom » figé du patient de la ligne sur une facture d'établissement (lot 6) ;
    # vide sur les factures des patients.
    resident = models.CharField("résident (figé)", max_length=300, blank=True)
    tarif = _montant("tarif")
    part_cpam = _montant("part CPAM", default=Decimal("0.00"))
    montant_du = _montant("montant dû")

    objects = LigneFactureQuerySet.as_manager()

    class Meta:
        verbose_name = "ligne de facture"
        verbose_name_plural = "lignes de facture"
        ordering = ["facture", "ordre"]
        constraints = [
            models.UniqueConstraint(fields=["facture", "ordre"], name="ligne_ordre_unique"),
        ]

    def __str__(self):
        return f"Ligne {self.ordre} de la facture n°{self.facture_id}"

    def save(self, *args, **kwargs):
        statut = Facture.objects.filter(pk=self.facture_id).values_list("statut", flat=True).first()
        if statut != StatutFacture.BROUILLON:
            raise ContenuFige("Les lignes d'une facture émise ne se modifient ni ne s'ajoutent.")
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values_list("facture_id", flat=True).first()
            if avant is not None and avant != self.facture_id:
                raise ContenuFige("Une ligne ne change pas de facture.")
        super().save(*args, **kwargs)


class Avoir(SansSuppression):
    """HÉRITÉ (décision D30 : jamais d'avoir). Avoir du montant total d'une facture émise,
    tel qu'en émettaient les premières versions. Figé ; conservé pour consulter les avoirs
    existants (rien ne se supprime). Aucun écran ni service n'en crée plus : une facture
    fausse s'annule par ``services.annuler_facture``."""

    numero = models.CharField("numéro", max_length=40, unique=True)
    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="avoirs")
    montant = _montant("montant")
    motif = models.TextField()
    date_emission = models.DateField("date d'émission")
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    empreinte_pdf = models.CharField("empreinte SHA-256 du PDF", max_length=64, blank=True)
    emis_le = models.DateTimeField("émis le", default=horloge.maintenant)
    emis_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        verbose_name = "avoir"
        ordering = ["-date_emission", "-pk"]
        constraints = [
            # Un avoir annule la facture entière : un seul par facture.
            models.UniqueConstraint(fields=["facture"], name="un_avoir_par_facture"),
        ]

    def __str__(self):
        return f"Avoir {self.numero}"

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            raise ContenuFige("Un avoir émis ne se modifie plus.")
        super().save(*args, **kwargs)


# --- Créances ----------------------------------------------------------------------


class Debiteur(models.TextChoices):
    CPAM = "cpam", "CPAM"
    PAYEUR = "payeur", "Payeur"
    ETABLISSEMENT = "etablissement", "Établissement"


class StatutCreance(models.TextChoices):
    OUVERTE = "ouverte", "Ouverte"
    SOLDEE = "soldee", "Soldée"
    ANNULEE = "annulee", "Annulée"
    ABANDONNEE = "abandonnee", "Abandonnée"


class Creance(SansSuppression):
    """Somme attendue d'un débiteur pour un acte (brief §6.6, §8). Ne se supprime pas :
    elle se solde, s'annule (facture annulée, circuit modifié) ou s'abandonne avec un motif."""

    debiteur = models.CharField("débiteur", max_length=15, choices=Debiteur.choices)
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="creances")
    payeur = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="creances", null=True, blank=True
    )
    # Vide seulement pour une créance reprise du classeur de suivi (contrainte ci-dessous).
    acte = models.ForeignKey(Acte, on_delete=models.PROTECT, related_name="creances",
                             null=True, blank=True)
    facture = models.ForeignKey(
        Facture, on_delete=models.PROTECT, related_name="creances", null=True, blank=True
    )
    origine = models.CharField(
        max_length=10, choices=OrigineFacture.choices, blank=True,
        default=OrigineFacture.APPLICATION,
    )
    montant = _montant("montant")
    echeance = models.DateField("échéance", null=True, blank=True)
    statut = models.CharField(
        max_length=12, choices=StatutCreance.choices, default=StatutCreance.OUVERTE,
        db_index=True,
    )
    motif = models.CharField(max_length=300, blank=True)
    close_le = models.DateTimeField("close le", null=True, blank=True)

    class Meta:
        verbose_name = "créance"
        ordering = ["cree_le", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["acte", "debiteur"], condition=~Q(statut="annulee"),
                name="une_creance_par_acte_et_debiteur",
            ),
            models.CheckConstraint(condition=Q(montant__gt=0), name="creance_montant_positif"),
            # Toute créance naît d'un acte, sauf une créance reprise du classeur (rattachée
            # à sa facture reprise).
            models.CheckConstraint(
                condition=Q(acte__isnull=False)
                | (Q(origine="classeur") & Q(facture__isnull=False)),
                name="creance_acte_ou_reprise",
            ),
        ]

    def __str__(self):
        return f"Créance n°{self.pk} ({self.get_debiteur_display()}, {self.montant} €)"

    @property
    def date_origine(self) -> date:
        """Point de départ de l'ancienneté.

        # DÉCISION PROVISOIRE : date d'émission de la facture si la créance est
        # facturée, sinon date de l'acte (le brief ne fixe pas l'origine).
        """
        if self.facture_id and self.facture.date_emission:
            return self.facture.date_emission
        if self.acte_id is None:
            # Créance reprise sans date de facture (ne devrait pas arriver) : sa création.
            return horloge.aujourdhui() if self.cree_le is None else self.cree_le.date()
        return self.acte.date

    def anciennete(self, aujourd_hui: date | None = None) -> int:
        """Ancienneté en jours à la date ``aujourd_hui`` (horloge du socle par défaut)."""
        aujourd_hui = aujourd_hui or horloge.aujourdhui()
        return max(0, (aujourd_hui - self.date_origine).days)

    @property
    def est_ouverte(self) -> bool:
        return self.statut == StatutCreance.OUVERTE


# --- Attestation de droits --------------------------------------------------------


class StatutAttestation(models.TextChoices):
    DEMANDEE = "demandee", "Demandée"
    RELANCEE = "relancee", "Relancée"
    OBTENUE = "obtenue", "Obtenue"
    NON_OBTENUE = "non_obtenue", "Non obtenue"


class DemandeAttestation(SansSuppression):
    """Demande d'attestation de droits suivie en parallèle d'un acte en circuit F (§6.5)."""

    acte = models.OneToOneField(Acte, on_delete=models.PROTECT, related_name="demande_attestation")
    payeur = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="demandes_attestation",
        null=True, blank=True,
    )
    statut = models.CharField(
        max_length=12, choices=StatutAttestation.choices, default=StatutAttestation.DEMANDEE
    )
    demandee_le = models.DateTimeField("demandée le", default=horloge.maintenant)
    nombre_relances = models.PositiveIntegerField(default=0)
    derniere_relance_le = models.DateTimeField("dernière relance le", null=True, blank=True)
    close_le = models.DateTimeField("obtenue ou abandonnée le", null=True, blank=True)

    class Meta:
        verbose_name = "demande d'attestation de droits"
        verbose_name_plural = "demandes d'attestation de droits"
        ordering = ["-demandee_le", "-pk"]

    def __str__(self):
        return f"Demande d'attestation n°{self.pk} (acte n°{self.acte_id})"

    @property
    def en_cours(self) -> bool:
        return self.statut in (StatutAttestation.DEMANDEE, StatutAttestation.RELANCEE)


__all__ = [
    "MESSAGE_SANS_SUPPRESSION", "ContenuFige", "ParametresFacturation", "Compteur",
    "SerieNumero", "TypeFacture", "OrigineFacture", "StatutFacture", "StatutFeuilleSoins", "Facture",
    "LigneFacture", "NatureLigne", "Avoir", "Debiteur", "StatutCreance", "Creance",
    "StatutAttestation", "DemandeAttestation", "STATUTS_EMIS",
    "VARIABLES_MESSAGE_ETABLISSEMENT",
]
