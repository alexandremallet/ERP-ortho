"""Paiements et rapprochement bancaire (brief §6.6, §7 « Rapprochement » et « Données », §8).

- ``ParametresPaiements`` : motifs d'un virement CPAM, borne de la combinaison, profil
  CSV de la banque, délai de vérification CPAM. Aucune de ces valeurs n'est écrite en
  dur ailleurs.
- ``ReleveBancaire`` / ``LigneReleve`` : fichier importé (archivé) et ses opérations,
  sans doublon d'un relevé à l'autre (``LigneReleve.cle``).
- ``Paiement`` / ``Allocation`` / ``TropPercu`` : argent reçu, sa répartition sur les
  créances, l'excédent à traiter. Un paiement saisi par erreur s'annule.
- ``RemiseCheques`` : dépôt groupé de chèques, rapproché d'une seule ligne du relevé.

Les règles (lecture des relevés, propositions, répartition) sont dans ``regles/`` ; les
services de ce paquet fournissent les faits et stockent les résultats.

Règle transversale : rien ne se supprime (brief §7 « Données »).
"""
from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from apps.actes.models import SansSuppression, SansSuppressionQuerySet
from apps.documents.models import Document
from apps.facturation.models import Creance
from apps.referentiels.models import Contact
from apps.socle import horloge
from regles.rapprochement import ParametresRapprochement, normaliser_libelle
from regles.releves import ProfilCSV

ZERO = Decimal("0.00")


def _montant(verbose_name, **kwargs):
    return models.DecimalField(verbose_name, max_digits=9, decimal_places=2, **kwargs)


class PieceFigee(ValidationError):
    """Un paiement, une allocation ou un trop-perçu enregistré ne se réécrit pas."""


# --- Paramètres --------------------------------------------------------------------


def motifs_cpam_defaut() -> list[str]:
    # DÉCISION PROVISOIRE : fragments à ajuster sur un vrai relevé anonymisé (brief §14).
    return ["CPAM", "C.P.A.M", "ASSURANCE MALADIE"]


def valider_motifs_cpam(valeur) -> None:
    if not isinstance(valeur, list) or not valeur:
        raise ValidationError("Indiquez une liste d'au moins un fragment de libellé.")
    for motif in valeur:
        if not isinstance(motif, str) or not normaliser_libelle(motif):
            raise ValidationError("Chaque fragment doit être un texte non vide.")


valider_colonnes = RegexValidator(
    r"^\s*\d+(\s*,\s*\d+)*\s*$",
    "Numéros de colonne (à partir de 0) séparés par des virgules, par exemple « 1 » ou « 1,2 ».",
)


class ParametresPaiements(SansSuppression):
    """Paramètres du rapprochement bancaire : une seule ligne (pk = 1)."""

    PK_UNIQUE = 1

    motifs_cpam = models.JSONField(
        "fragments de libellé d'un virement de l'Assurance Maladie",
        default=motifs_cpam_defaut, validators=[valider_motifs_cpam],
        help_text='Liste JSON, par exemple ["CPAM", "ASSURANCE MALADIE"].',
    )
    max_creances_combinaison = models.PositiveIntegerField(
        "créances CPAM examinées pour une combinaison", default=40,
        validators=[MinValueValidator(1)],
        help_text="Les plus anciennes ; au-delà, la recherche de combinaison ne regarde pas.",
    )
    # Profil CSV de la banque.
    # DÉCISION PROVISOIRE : « Date;Libellé;Montant », une ligne d'en-tête, date jj/mm/aaaa,
    # virgule décimale ; le format définitif se fixera sur un relevé anonymisé (§14).
    csv_separateur = models.CharField("CSV : séparateur de colonnes", max_length=1, default=";")
    csv_colonne_date = models.PositiveSmallIntegerField("CSV : colonne de la date", default=0)
    csv_format_date = models.CharField(
        "CSV : format de la date", max_length=20, default="%d/%m/%Y",
        help_text="Format strptime, par exemple %d/%m/%Y.",
    )
    csv_colonne_libelle = models.CharField(
        "CSV : colonne(s) du libellé", max_length=40, default="1", validators=[valider_colonnes],
    )
    csv_colonne_montant = models.PositiveSmallIntegerField(
        "CSV : colonne du montant signé", null=True, blank=True, default=2,
        help_text="Vide si le relevé a deux colonnes débit et crédit.",
    )
    csv_colonne_debit = models.PositiveSmallIntegerField(
        "CSV : colonne du débit", null=True, blank=True,
    )
    csv_colonne_credit = models.PositiveSmallIntegerField(
        "CSV : colonne du crédit", null=True, blank=True,
    )
    csv_separateur_decimal = models.CharField(
        "CSV : séparateur décimal", max_length=1, default=",",
        choices=[(",", "virgule"), (".", "point")],
    )
    csv_lignes_entete = models.PositiveSmallIntegerField(
        "CSV : lignes d'en-tête à ignorer", default=1,
    )
    # DÉCISION PROVISOIRE : 21 jours avant de vérifier dans Soins 2000 un paiement CPAM.
    delai_verification_cpam_jours = models.PositiveIntegerField(
        "délai avant vérification d'une créance CPAM dans Soins 2000 (jours)", default=21,
    )

    class Meta:
        verbose_name = "paramètres des paiements"
        verbose_name_plural = "paramètres des paiements"

    def __str__(self):
        return "Paramètres des paiements"

    @classmethod
    def charger(cls) -> "ParametresPaiements":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        try:
            self.vers_profil_csv()
        except (TypeError, ValueError) as erreur:
            raise ValidationError(f"Profil CSV incohérent : {erreur}.") from None

    def vers_parametres_rapprochement(self) -> ParametresRapprochement:
        return ParametresRapprochement(
            motifs_cpam=tuple(self.motifs_cpam),
            max_creances_combinaison=int(self.max_creances_combinaison),
        )

    def vers_profil_csv(self) -> ProfilCSV:
        colonnes = tuple(int(c) for c in str(self.csv_colonne_libelle).split(",") if c.strip())
        if not colonnes:
            raise ValueError("colonne du libellé manquante")
        return ProfilCSV(
            separateur=self.csv_separateur,
            colonne_date=self.csv_colonne_date,
            format_date=self.csv_format_date,
            colonne_libelle=colonnes[0] if len(colonnes) == 1 else colonnes,
            colonne_montant=self.csv_colonne_montant,
            colonne_debit=self.csv_colonne_debit,
            colonne_credit=self.csv_colonne_credit,
            separateur_decimal=self.csv_separateur_decimal,
            lignes_entete_a_ignorer=self.csv_lignes_entete,
        )


# --- Relevés -------------------------------------------------------------------------


class FormatReleve(models.TextChoices):
    OFX = "ofx", "OFX"
    CSV = "csv", "CSV"


class ReleveBancaire(SansSuppression):
    """Fichier de relevé importé, archivé dans les documents (type « relevé »)."""

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="+")
    format = models.CharField(max_length=3, choices=FormatReleve.choices)
    date_debut = models.DateField("première opération")
    date_fin = models.DateField("dernière opération")
    importe_le = models.DateTimeField("importé le", default=horloge.maintenant)
    importe_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
        null=True, blank=True,
    )
    # Un même fichier ne s'importe pas deux fois.
    empreinte = models.CharField("empreinte SHA-256 du fichier", max_length=64, unique=True)

    class Meta:
        verbose_name = "relevé bancaire"
        verbose_name_plural = "relevés bancaires"
        ordering = ["-importe_le", "-pk"]

    def __str__(self):
        return f"Relevé n°{self.pk} ({self.date_debut:%d/%m/%Y} – {self.date_fin:%d/%m/%Y})"


class StatutLigne(models.TextChoices):
    A_RAPPROCHER = "a_rapprocher", "À rapprocher"
    RAPPROCHEE = "rapprochee", "Rapprochée"
    A_EXPLIQUER = "a_expliquer", "À expliquer"
    IGNOREE = "ignoree", "Ignorée"


class LigneReleve(SansSuppression):
    """Opération du relevé ; ``montant`` positif = encaissement.

    ``cle`` est unique : identifiant de la banque s'il existe, sinon empreinte de la
    date, du montant, du libellé et du rang parmi les lignes identiques du jour. Deux
    relevés qui se chevauchent ne créent donc jamais deux fois la même opération.
    """

    CHAMPS_FIGES = ("releve_id", "date", "libelle", "montant", "identifiant_banque", "cle")

    releve = models.ForeignKey(ReleveBancaire, on_delete=models.PROTECT, related_name="lignes")
    date = models.DateField()
    libelle = models.CharField("libellé", max_length=500)
    montant = _montant("montant")
    identifiant_banque = models.CharField("identifiant de la banque", max_length=255, blank=True)
    statut = models.CharField(
        max_length=12, choices=StatutLigne.choices, default=StatutLigne.A_RAPPROCHER,
        db_index=True,
    )
    note = models.TextField(blank=True)
    cle = models.CharField("clé de dédoublonnage", max_length=300, unique=True)

    class Meta:
        verbose_name = "ligne de relevé"
        verbose_name_plural = "lignes de relevé"
        ordering = ["date", "pk"]

    def __str__(self):
        # Jamais le libellé : il contient souvent un nom.
        return f"Ligne de relevé n°{self.pk} ({self.date:%d/%m/%Y}, {self.montant} €)"

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values(*self.CHAMPS_FIGES).first()
            if avant and any(avant[c] != getattr(self, c) for c in self.CHAMPS_FIGES):
                raise PieceFigee("Une opération importée du relevé ne se modifie pas.")
        super().save(*args, **kwargs)


# --- Remises de chèques, paiements -----------------------------------------------------


class RemiseCheques(SansSuppression):
    """Dépôt groupé de chèques : une seule ligne sur le relevé (brief §4, §7 règle 3)."""

    date = models.DateField("date de la remise")
    ligne_releve = models.ForeignKey(
        LigneReleve, on_delete=models.PROTECT, related_name="remises", null=True, blank=True,
    )
    creee_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
        null=True, blank=True,
    )

    class Meta:
        verbose_name = "remise de chèques"
        verbose_name_plural = "remises de chèques"
        ordering = ["-date", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["ligne_releve"], condition=Q(ligne_releve__isnull=False),
                name="une_remise_par_ligne_releve",
            ),
        ]

    def __str__(self):
        return f"Remise de chèques n°{self.pk} du {self.date:%d/%m/%Y}"

    @property
    def total(self) -> Decimal:
        """Somme des chèques non annulés de la remise."""
        montants = self.cheques.filter(annule_le__isnull=True).values_list("montant", flat=True)
        return sum((Decimal(m) for m in montants), ZERO)


class ModePaiement(models.TextChoices):
    VIREMENT = "virement", "Virement"
    CHEQUE = "cheque", "Chèque"
    CPAM = "cpam", "Virement de l'Assurance Maladie"
    CARTE = "carte", "Carte"
    ESPECES = "especes", "Espèces"


class PaiementQuerySet(SansSuppressionQuerySet):
    def actifs(self):
        return self.filter(annule_le__isnull=True)

    def update(self, **kwargs):
        if set(kwargs) - {"note", "remise", "remise_id", "modifie_le"}:
            raise PieceFigee("Un paiement ne se modifie pas en masse.")
        return super().update(**kwargs)


class Paiement(SansSuppression):
    """Argent reçu. Ne se supprime pas : un paiement saisi par erreur s'annule."""

    CHAMPS_FIGES = ("date", "montant", "mode", "ligne_releve_id")

    date = models.DateField()
    montant = _montant("montant")
    mode = models.CharField(max_length=10, choices=ModePaiement.choices)
    payeur = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="paiements", null=True, blank=True,
    )
    ligne_releve = models.ForeignKey(
        LigneReleve, on_delete=models.PROTECT, related_name="paiements", null=True, blank=True,
    )
    remise = models.ForeignKey(
        RemiseCheques, on_delete=models.PROTECT, related_name="cheques", null=True, blank=True,
    )
    numero_cheque = models.CharField("numéro du chèque", max_length=40, blank=True)
    note = models.TextField(blank=True)
    saisi_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
        null=True, blank=True,
    )
    annule_le = models.DateTimeField("annulé le", null=True, blank=True)
    motif_annulation = models.CharField("motif de l'annulation", max_length=300, blank=True)

    objects = PaiementQuerySet.as_manager()

    class Meta:
        verbose_name = "paiement"
        ordering = ["-date", "-pk"]
        constraints = [
            models.CheckConstraint(condition=Q(montant__gt=0), name="paiement_montant_positif"),
            models.CheckConstraint(
                condition=Q(annule_le__isnull=True) | ~Q(motif_annulation=""),
                name="paiement_annulation_motivee",
            ),
        ]

    def __str__(self):
        return f"Paiement n°{self.pk} ({self.get_mode_display()}, {self.montant} €)"

    @property
    def est_annule(self) -> bool:
        return self.annule_le is not None

    @property
    def total_alloue(self) -> Decimal:
        return sum((Decimal(m) for m in self.allocations.values_list("montant", flat=True)), ZERO)

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values(
                *self.CHAMPS_FIGES, "annule_le").first()
            if avant:
                if any(avant[c] != getattr(self, c) for c in self.CHAMPS_FIGES):
                    raise PieceFigee(
                        "Un paiement enregistré ne se réécrit pas : annulez-le et saisissez-le "
                        "de nouveau."
                    )
                if avant["annule_le"] is not None and avant["annule_le"] != self.annule_le:
                    raise PieceFigee("Un paiement annulé le reste.")
        super().save(*args, **kwargs)


class AllocationQuerySet(SansSuppressionQuerySet):
    def update(self, **kwargs):
        raise PieceFigee("Une allocation ne se modifie pas.")

    def bulk_create(self, *args, **kwargs):
        raise PieceFigee("Les allocations se créent une à une, avec leurs contrôles.")


class Allocation(SansSuppression):
    """Part d'un paiement affectée à une créance (brief §8 « Paiement, Allocation »)."""

    paiement = models.ForeignKey(Paiement, on_delete=models.PROTECT, related_name="allocations")
    creance = models.ForeignKey(Creance, on_delete=models.PROTECT, related_name="allocations")
    montant = _montant("montant")

    objects = AllocationQuerySet.as_manager()

    class Meta:
        verbose_name = "allocation"
        ordering = ["paiement", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(montant__gt=0), name="allocation_montant_positif"),
        ]

    def __str__(self):
        return f"Allocation n°{self.pk} (paiement n°{self.paiement_id} → créance n°{self.creance_id})"

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            raise PieceFigee("Une allocation ne se modifie pas.")
        montant = Decimal(self.montant)
        paiement = Paiement.objects.get(pk=self.paiement_id)
        if paiement.est_annule:
            raise ValidationError("Un paiement annulé ne s'alloue plus.")
        deja = sum(
            (Decimal(m) for m in Allocation.objects.filter(paiement_id=self.paiement_id)
             .values_list("montant", flat=True)), ZERO)
        if deja + montant > Decimal(paiement.montant):
            raise ValidationError("La somme des allocations dépasse le montant du paiement.")
        creance = Creance.objects.get(pk=self.creance_id)
        if creance.statut != "ouverte":
            raise ValidationError("Seule une créance ouverte reçoit un paiement.")
        recu = sum(
            (Decimal(m) for m in Allocation.objects.filter(
                creance_id=self.creance_id, paiement__annule_le__isnull=True,
            ).values_list("montant", flat=True)), ZERO)
        if recu + montant > Decimal(creance.montant):
            raise ValidationError("L'allocation dépasse le solde de la créance.")
        super().save(*args, **kwargs)


class StatutTropPercu(models.TextChoices):
    A_TRAITER = "a_traiter", "À traiter"
    REMBOURSE = "rembourse", "Remboursé"
    IMPUTE = "impute", "Imputé sur une autre créance"


class TropPercu(SansSuppression):
    """Excédent d'un paiement sur les créances qu'il solde (brief §7 Rapprochement, règle 4)."""

    paiement = models.ForeignKey(Paiement, on_delete=models.PROTECT, related_name="trop_percus")
    montant = _montant("montant")
    statut = models.CharField(
        max_length=10, choices=StatutTropPercu.choices, default=StatutTropPercu.A_TRAITER,
        db_index=True,
    )
    note = models.TextField(blank=True)
    traite_le = models.DateTimeField("traité le", null=True, blank=True)

    class Meta:
        verbose_name = "trop-perçu"
        verbose_name_plural = "trop-perçus"
        ordering = ["-cree_le", "-pk"]
        constraints = [
            models.CheckConstraint(condition=Q(montant__gt=0), name="trop_percu_montant_positif"),
        ]

    def __str__(self):
        return f"Trop-perçu n°{self.pk} ({self.montant} €, paiement n°{self.paiement_id})"

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values("montant", "paiement_id").first()
            if avant and (avant["montant"] != Decimal(self.montant)
                          or avant["paiement_id"] != self.paiement_id):
                raise PieceFigee("Le montant d'un trop-perçu ne se modifie pas.")
        super().save(*args, **kwargs)


__all__ = [
    "ParametresPaiements", "FormatReleve", "ReleveBancaire", "StatutLigne", "LigneReleve",
    "RemiseCheques", "ModePaiement", "Paiement", "Allocation", "StatutTropPercu", "TropPercu",
    "PieceFigee",
]
