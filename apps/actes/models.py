"""Actes et tarifs (brief §6.4, §7 « Déplacement » et « Tarifs et parts », §8).

Les modèles fournissent des faits aux règles pures de ``regles/`` et stockent leurs
résultats : aucune règle de calcul n'est recodée ici. Les calculs sont orchestrés par
``apps.actes.services``.

Règle transversale : rien ne se supprime (brief §7 « Données »).
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models

from apps.referentiels.models import Contact, Lieu, Patient
from regles import tarifs as regles_tarifs

MESSAGE_SANS_SUPPRESSION = "On archive, on ne supprime jamais."


# --- Socle commun : aucune suppression ---------------------------------------


class SansSuppressionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


class SansSuppression(models.Model):
    """Base des objets qui ne se suppriment jamais (brief §3, §7 « Données »)."""

    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


def _montant(verbose_name, **kwargs):
    return models.DecimalField(verbose_name, max_digits=9, decimal_places=2, **kwargs)


def _decimal(valeur) -> Decimal:
    """Valeur d'un DecimalField en Decimal (une instance non relue peut porter du texte)."""
    if isinstance(valeur, Decimal):
        return valeur
    if isinstance(valeur, (float, bool)) or valeur is None:
        raise TypeError(f"valeur décimale attendue, reçu {type(valeur).__name__}")
    return Decimal(str(valeur))


# --- Nomenclature ------------------------------------------------------------


class TypeNomenclature(models.TextChoices):
    BILAN = "bilan", "Bilan"
    SEANCE = "seance", "Séance"


class NomenclatureQuerySet(SansSuppressionQuerySet):
    def actives(self):
        return self.filter(archive_le__isnull=True)


class Nomenclature(SansSuppression):
    """Acte de la NGAP. Le libellé officiel est repris tel quel dans les courriers."""

    code = models.CharField("code interne", max_length=60, unique=True)
    libelle = models.CharField("intitulé officiel", max_length=300)
    type = models.CharField(max_length=10, choices=TypeNomenclature.choices)
    archive_le = models.DateTimeField("archivé le", null=True, blank=True, editable=False)

    objects = NomenclatureQuerySet.as_manager()

    class Meta:
        verbose_name = "acte de la nomenclature"
        verbose_name_plural = "nomenclature"
        ordering = ["code"]

    def __str__(self):
        return self.code


# --- Grille tarifaire datée (entité « Tarif » du brief §8) --------------------


class GrilleTarifaireQuerySet(SansSuppressionQuerySet):
    def en_vigueur(self, le: date) -> "GrilleTarifaire":
        """Grille applicable à la date ``le`` (§7 Tarifs, règle 5).

        Lève ``regles.tarifs.AucuneGrilleEnVigueur`` si aucune grille ne s'applique.
        # DÉCISION PROVISOIRE : une grille non encore validée (``validee_le`` vide) est
        # appliquée quand même ; la validation manuelle est suivie, pas bloquante.
        """
        grilles = list(self.all())
        retenue = regles_tarifs.grille_en_vigueur((g.vers_regles() for g in grilles), le)
        return next(g for g in grilles if g.date_effet == retenue.date_effet)


class GrilleTarifaire(SansSuppression):
    """Paramètres tarifaires valables à partir de ``date_effet`` (brief §7, §8 « Tarif »)."""

    date_effet = models.DateField("date d'effet", unique=True)
    valeur_lettre_cle_amo = models.DecimalField(
        "valeur de la lettre-clé AMO", max_digits=6, decimal_places=2
    )
    ifd = models.DecimalField("IFD", max_digits=6, decimal_places=2)
    ifn = models.DecimalField("IFN", max_digits=6, decimal_places=2)
    ifs = models.DecimalField("IFS", max_digits=6, decimal_places=2)
    tarif_km = models.DecimalField("tarif kilométrique", max_digits=6, decimal_places=2)
    abattement_km = models.DecimalField("abattement (km)", max_digits=6, decimal_places=1)
    taux_part_obligatoire = models.DecimalField(
        "taux de part obligatoire des actes", max_digits=5, decimal_places=4
    )
    taux_part_obligatoire_indemnites = models.DecimalField(
        "taux de part obligatoire des indemnités", max_digits=5, decimal_places=4
    )
    coefficients_ifn = models.JSONField(
        "coefficients ouvrant droit à l'IFN", default=list, blank=True
    )
    duree_ifs_jours = models.PositiveIntegerField("durée de l'IFS (jours)")
    source = models.URLField(max_length=500, blank=True)
    validee_le = models.DateTimeField("validée le", null=True, blank=True)

    objects = GrilleTarifaireQuerySet.as_manager()

    class Meta:
        verbose_name = "grille tarifaire"
        verbose_name_plural = "grilles tarifaires"
        ordering = ["-date_effet"]

    def __str__(self):
        return f"Grille du {self.date_effet}"

    def vers_regles(self) -> regles_tarifs.GrilleTarifaire:
        return regles_tarifs.GrilleTarifaire(
            date_effet=self.date_effet,
            valeur_lettre_cle_amo=_decimal(self.valeur_lettre_cle_amo),
            ifd=_decimal(self.ifd),
            ifn=_decimal(self.ifn),
            ifs=_decimal(self.ifs),
            tarif_km=_decimal(self.tarif_km),
            abattement_km=_decimal(self.abattement_km),
            taux_part_obligatoire=_decimal(self.taux_part_obligatoire),
            taux_part_obligatoire_indemnites=_decimal(self.taux_part_obligatoire_indemnites),
            coefficients_ifn=frozenset(_decimal(c) for c in self.coefficients_ifn or []),
            duree_ifs_jours=self.duree_ifs_jours,
        )

    def clean(self):
        super().clean()
        if not isinstance(self.coefficients_ifn, list) or not all(
            isinstance(c, str) for c in self.coefficients_ifn
        ):
            raise ValidationError(
                {"coefficients_ifn": "Liste de coefficients écrits en texte décimal attendue."}
            )
        try:
            self.vers_regles()
        except (TypeError, ValueError, ArithmeticError) as erreur:
            raise ValidationError(str(erreur)) from erreur

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class TarifActe(SansSuppression):
    """Tarif et parts publiés d'un acte dans une grille (§7 Tarifs, règles 2 et 3)."""

    grille = models.ForeignKey(GrilleTarifaire, on_delete=models.PROTECT, related_name="tarifs")
    nomenclature = models.ForeignKey(Nomenclature, on_delete=models.PROTECT, related_name="tarifs")
    renouvellement = models.BooleanField("bilan de renouvellement", default=False)
    coefficient = models.DecimalField(max_digits=6, decimal_places=2)
    tarif = _montant("tarif")
    part_obligatoire = _montant("part obligatoire")
    ticket_moderateur = _montant("ticket modérateur")

    class Meta:
        verbose_name = "tarif d'un acte"
        verbose_name_plural = "tarifs des actes"
        constraints = [
            models.UniqueConstraint(
                fields=["grille", "nomenclature", "renouvellement"], name="tarif_unique_par_grille"
            ),
        ]

    def __str__(self):
        suffixe = " (renouvellement)" if self.renouvellement else ""
        return f"{self.nomenclature_id}{suffixe} — {self.tarif} €"

    def clean(self):
        super().clean()
        if self.coefficient is None or self.tarif is None:
            return
        if self.part_obligatoire is None or self.ticket_moderateur is None:
            return
        try:
            regles_tarifs.valider_parts_publiees(
                _decimal(self.tarif), _decimal(self.part_obligatoire), _decimal(self.ticket_moderateur)
            )
        except regles_tarifs.PartsIncoherentes as erreur:
            raise ValidationError(str(erreur)) from erreur
        if self.grille_id is not None:
            attendu = regles_tarifs.montant_acte(_decimal(self.coefficient), self.grille.vers_regles())
            if attendu != _decimal(self.tarif):
                raise ValidationError(
                    {"tarif": f"{self.coefficient} × lettre-clé = {attendu} €, pas {self.tarif} €."}
                )
        if (
            self.renouvellement
            and self.nomenclature_id is not None
            and self.nomenclature.type != TypeNomenclature.BILAN
        ):
            raise ValidationError({"renouvellement": "Seul un bilan a un tarif de renouvellement."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def parts_publiees(self) -> regles_tarifs.PartsActe:
        return regles_tarifs.PartsActe(
            tarif=_decimal(self.tarif),
            part_obligatoire=_decimal(self.part_obligatoire),
            ticket_moderateur=_decimal(self.ticket_moderateur),
        )


# --- Visite --------------------------------------------------------------------


class Visite(SansSuppression):
    """Une date et un lieu ; porte l'unique déplacement facturable (§7 Déplacement, règle 1)."""

    date = models.DateField()
    lieu = models.ForeignKey(Lieu, on_delete=models.PROTECT, related_name="visites")
    # Calculés par services.recalculer_visite, jamais saisis.
    acte_porteur = models.ForeignKey(
        "Acte",
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
        editable=False,
        verbose_name="acte qui porte le déplacement",
    )
    mention_a_domicile_a_demander = models.BooleanField(
        "mention « à domicile » à demander", default=False, editable=False
    )

    class Meta:
        verbose_name = "visite"
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["date", "lieu"], name="visite_unique_par_date_et_lieu"),
        ]

    def __str__(self):
        return f"Visite du {self.date} — {self.lieu}"


# --- Acte ----------------------------------------------------------------------


class TypeActe(models.TextChoices):
    BILAN_INITIAL = "bilan_initial", "Bilan initial"
    BILAN_RENOUVELLEMENT = "bilan_renouvellement", "Bilan de renouvellement"
    SEANCE = "seance", "Séance"


TYPE_NOMENCLATURE_DU_TYPE_ACTE = {
    TypeActe.BILAN_INITIAL: TypeNomenclature.BILAN,
    TypeActe.BILAN_RENOUVELLEMENT: TypeNomenclature.BILAN,
    TypeActe.SEANCE: TypeNomenclature.SEANCE,
}


class BasePriseEnCharge(models.TextChoices):
    ORDONNANCE = "ordonnance", "Ordonnance"
    ACCES_DIRECT = "acces_direct", "Accès direct"


class EtatOrdonnance(models.TextChoices):
    ABSENTE = "absente", "Absente"
    NON_CONFORME = "non_conforme", "Non conforme"
    CONFORME = "conforme", "Conforme"


class ZoneALDOrdonnance(models.TextChoices):
    """Mêmes valeurs que ``regles.circuits.ZoneALD`` ; vide = non renseignée."""

    VIDE = "", "Non renseignée"
    ALD = "ald", "Partie ALD"
    HORS_ALD = "hors_ald", "Hors ALD"


class Realisation(models.TextChoices):
    REALISE = "realise", "Réalisé"
    ANNULE = "annule", "Annulé"
    MANQUE = "manque", "Manqué"


class TypeIndemniteForfaitaire(models.TextChoices):
    """Mêmes valeurs que ``regles.deplacement.TypeIF`` ; vide = pas de déplacement."""

    AUCUNE = "", "Aucune"
    IFD = "IFD", "IFD"
    IFN = "IFN", "IFN"
    IFS = "IFS", "IFS"


class CircuitFacturation(models.TextChoices):
    """Mêmes valeurs que ``regles.circuits.Circuit`` ; vide = non calculé."""

    NON_CALCULE = "", "Non calculé"
    A = "A", "A. Établissement, par patient"
    B = "B", "B. Établissement, mensuel"
    C = "C", "C. Assurance Maladie, ALD"
    D = "D", "D. Assurance Maladie, hors ALD"
    E = "E", "E. En attente"
    F = "F", "F. Payeur, montant total"


CHAMPS_CALCULES = (
    "grille",
    "coefficient",
    "montant_acte",
    "part_obligatoire",
    "ticket_moderateur",
    "porte_deplacement",
    "type_if",
    "indemnite_forfaitaire",
    "indemnite_kilometrique",
    "km_aller_retour",
    "circuit",
    "ald_en_rapport",
    "motifs_circuit",
    "part_cpam",
    "part_payeur",
    "part_etablissement",
)


class Acte(SansSuppression):
    """Acte réalisé lors d'une visite (brief §6.4, §8)."""

    # --- Saisie ---
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="actes")
    date = models.DateField()
    visite = models.ForeignKey(Visite, on_delete=models.PROTECT, related_name="actes")
    type = models.CharField(max_length=25, choices=TypeActe.choices, default=TypeActe.BILAN_INITIAL)
    nomenclature = models.ForeignKey(Nomenclature, on_delete=models.PROTECT, related_name="actes")
    prescripteur = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="actes_prescrits", null=True, blank=True
    )
    base_prise_en_charge = models.CharField(
        "base de prise en charge",
        max_length=20,
        choices=BasePriseEnCharge.choices,
        default=BasePriseEnCharge.ORDONNANCE,
    )
    etat_ordonnance = models.CharField(
        "état de l'ordonnance",
        max_length=20,
        choices=EtatOrdonnance.choices,
        default=EtatOrdonnance.ABSENTE,
    )
    zone_ald_ordonnance = models.CharField(
        "zone ALD de l'ordonnance",
        max_length=10,
        choices=ZoneALDOrdonnance.choices,
        blank=True,
        default=ZoneALDOrdonnance.VIDE,
    )
    mention_a_domicile = models.BooleanField("ordonnance « à domicile »", default=False)
    carte_vitale = models.BooleanField("carte Vitale présente", default=False)
    attestation_droits = models.BooleanField("attestation de droits présente", default=False)
    ald_en_rapport_declare = models.BooleanField(
        "soin déclaré en rapport avec l'ALD (accès direct)", null=True, blank=True
    )
    date_sortie_hospitalisation = models.DateField(
        "date de sortie d'hospitalisation", null=True, blank=True
    )
    realisation = models.CharField(
        "réalisation", max_length=10, choices=Realisation.choices, default=Realisation.REALISE
    )
    bascule_payeur_decidee = models.BooleanField(
        "facturation totale au payeur décidée", default=False
    )
    ordre_saisie = models.PositiveIntegerField("rang dans la visite", null=True, blank=True)

    # --- Calculé et stocké, jamais saisi ---
    grille = models.ForeignKey(
        GrilleTarifaire,
        on_delete=models.PROTECT,
        related_name="actes",
        null=True,
        blank=True,
        editable=False,
    )
    coefficient = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, editable=False
    )
    montant_acte = _montant("montant de l'acte", default=Decimal("0.00"), editable=False)
    part_obligatoire = _montant("part obligatoire", default=Decimal("0.00"), editable=False)
    ticket_moderateur = _montant("ticket modérateur", default=Decimal("0.00"), editable=False)
    porte_deplacement = models.BooleanField("porte le déplacement", default=False, editable=False)
    type_if = models.CharField(
        "indemnité forfaitaire",
        max_length=3,
        choices=TypeIndemniteForfaitaire.choices,
        blank=True,
        default=TypeIndemniteForfaitaire.AUCUNE,
        editable=False,
    )
    indemnite_forfaitaire = _montant("indemnité forfaitaire", default=Decimal("0.00"), editable=False)
    indemnite_kilometrique = _montant(
        "indemnité kilométrique", default=Decimal("0.00"), editable=False
    )
    km_aller_retour = models.DecimalField(
        "km aller-retour retenus",
        max_digits=6,
        decimal_places=1,
        null=True,
        blank=True,
        editable=False,
    )
    circuit = models.CharField(
        max_length=1,
        choices=CircuitFacturation.choices,
        blank=True,
        default=CircuitFacturation.NON_CALCULE,
        editable=False,
    )
    ald_en_rapport = models.BooleanField(
        "soin en rapport avec l'ALD", null=True, blank=True, editable=False
    )
    motifs_circuit = models.JSONField(
        "motifs du circuit", default=list, blank=True, editable=False
    )
    part_cpam = _montant("part CPAM", default=Decimal("0.00"), editable=False)
    part_payeur = _montant("part payeur", default=Decimal("0.00"), editable=False)
    part_etablissement = _montant("part établissement", default=Decimal("0.00"), editable=False)
    calcule_le = models.DateTimeField("calculé le", null=True, blank=True, editable=False)
    fige_le = models.DateTimeField("figé le", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "acte"
        ordering = ["date", "visite_id", "ordre_saisie", "pk"]

    def __str__(self):
        # Aucune donnée clinique ni note de séance ; pas de nom de patient (journaux techniques).
        code = self.nomenclature.code if self.nomenclature_id else "?"
        return f"Acte n°{self.pk} du {self.date} — {code}"

    @property
    def est_fige(self) -> bool:
        return self.fige_le is not None

    @property
    def est_realise(self) -> bool:
        return self.realisation == Realisation.REALISE

    @property
    def km_inconnu(self) -> bool:
        """Vrai si l'acte porte le déplacement mais que le lieu n'a pas de km : IK à 0."""
        return self.porte_deplacement and self.km_aller_retour is None

    @property
    def total_deplacement(self) -> Decimal:
        return self.indemnite_forfaitaire + self.indemnite_kilometrique

    def tarif_applicable(self, grille: GrilleTarifaire) -> TarifActe | None:
        return TarifActe.objects.filter(
            grille=grille,
            nomenclature_id=self.nomenclature_id,
            renouvellement=self.type == TypeActe.BILAN_RENOUVELLEMENT,
        ).first()

    def clean(self):
        super().clean()
        erreurs = {}
        if self.visite_id is not None and self.date is not None and self.visite.date != self.date:
            erreurs["visite"] = "La visite doit avoir la même date que l'acte."
        if self.nomenclature_id is not None and self.type:
            attendu = TYPE_NOMENCLATURE_DU_TYPE_ACTE.get(self.type)
            if attendu is not None and self.nomenclature.type != attendu:
                erreurs["nomenclature"] = (
                    f"Un acte de type « {self.get_type_display()} » exige un acte de "
                    f"nomenclature de type « {TypeNomenclature(attendu).label} »."
                )
        if (
            self.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE
            and self.etat_ordonnance == EtatOrdonnance.CONFORME
            and not self.zone_ald_ordonnance
        ):
            erreurs["zone_ald_ordonnance"] = (
                "Une ordonnance conforme doit dire si l'acte figure en partie ALD ou hors ALD."
            )
        if not erreurs and not self.est_fige and self.date is not None and self.nomenclature_id:
            try:
                grille = GrilleTarifaire.objects.en_vigueur(self.date)
            except regles_tarifs.AucuneGrilleEnVigueur:
                erreurs["date"] = f"Aucune grille tarifaire en vigueur le {self.date:%d/%m/%Y}."
            else:
                if self.tarif_applicable(grille) is None:
                    if self.type == TypeActe.BILAN_RENOUVELLEMENT:
                        erreurs["type"] = (
                            f"La {grille} n'a pas de tarif de renouvellement pour cet acte."
                        )
                    else:
                        erreurs["nomenclature"] = f"La {grille} n'a pas de tarif pour cet acte."
        if erreurs:
            raise ValidationError(erreurs)


class NoteSeance(SansSuppression):
    """Note confidentielle d'un acte (brief §6.4) : jamais reprise sur une facture ou
    un message, jamais exposée par ``str`` ni ``repr``, absente de tout export d'acte."""

    acte = models.ForeignKey(Acte, on_delete=models.PROTECT, related_name="notes_seance")
    texte = models.TextField()

    class Meta:
        verbose_name = "note de séance"
        verbose_name_plural = "notes de séance"
        ordering = ["cree_le"]

    def __str__(self):
        return f"Note de séance n°{self.pk} (acte n°{self.acte_id})"

    def __repr__(self):
        return f"<NoteSeance n°{self.pk} acte={self.acte_id}>"
