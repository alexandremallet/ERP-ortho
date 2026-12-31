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
from regles import circuits as regles_circuits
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


class DemiJournee(models.TextChoices):
    """Moment de la visite (décision D75) : une information d'organisation, jamais une clé
    (deux passages le même jour au même lieu restent une seule visite)."""

    SANS = "", "Sans préciser"
    MATIN = "matin", "Matin"
    APRES_MIDI = "apres_midi", "Après-midi"


class Visite(SansSuppression):
    """Une date et un lieu ; porte l'unique déplacement facturable (§7 Déplacement, règle 1)."""

    date = models.DateField()
    lieu = models.ForeignKey(Lieu, on_delete=models.PROTECT, related_name="visites")
    demi_journee = models.CharField(
        "demi-journée", max_length=10, choices=DemiJournee.choices, blank=True,
        default=DemiJournee.SANS,
    )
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
    # Décision D10 : tous les actes réalisés attendent leur ordonnance (circuit E) ;
    # aucun ne porte le déplacement pour l'instant, il sera attribué dès qu'un acte sort
    # de l'attente (au recalcul suivant). Jamais vrai quand la mention « à domicile » est
    # à demander : l'acte dont on la demande porte alors le déplacement (décision D90).
    deplacement_en_attente = models.BooleanField(
        "déplacement en attente (tous les actes attendent leur ordonnance)",
        default=False, editable=False,
    )
    # Acte qui porte le déplacement OU le portera dès que son attente sera levée : même
    # choix que ``acte_porteur`` sans tenir compte de l'attente (circuit E). Sert à la
    # règle « à domicile » du contrôle des ordonnances (§7, règle 4), qui ne doit pas
    # dépendre du circuit (sinon le contrôle et le choix du porteur se renverraient la
    # balle). Décision D90 : quand aucune ordonnance de la visite n'a la mention, c'est
    # à cet acte qu'on la demande, et il porte le déplacement dès maintenant.
    acte_porteur_prevu = models.ForeignKey(
        "Acte",
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
        editable=False,
        verbose_name="acte qui porte ou portera le déplacement",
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


# Décision D136 : les deux types d'un bilan, dans les mots de l'écran.
TYPES_BILAN = [
    (TypeActe.BILAN_INITIAL.value, "Premier bilan"),
    (TypeActe.BILAN_RENOUVELLEMENT.value, "Renouvellement"),
]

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
    # Décision D11 : case cochée à la main pour choisir l'acte qui porte le déplacement de
    # la visite. Une seule par visite (``services.enregistrer_acte`` décoche les autres).
    deplacement_choisi = models.BooleanField(
        "Facturer le déplacement (IK/IF) sur ce patient", default=False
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

    @property
    def montant_avec_deplacement(self) -> Decimal:
        """Tarif de l'acte plus le déplacement qu'il porte (même somme que le total de la
        visite, ``services.total_visite``)."""
        return self.montant_acte + self.total_deplacement

    @property
    def ald_et_prescripteur_exiges(self) -> bool:
        """Décision D102 : faux dans un établissement en facture par patient ou mensuelle
        (il paie lui-même) ; vrai ailleurs, et vrai tant que l'acte n'a pas de visite."""
        if self.visite_id is None:
            return True
        return regles_circuits.ald_et_prescripteur_exiges(
            regles_circuits.ModeFacturationLieu(self.visite.lieu.mode_facturation))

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
        # Décision D102 : en dotation globale, la zone ALD reste facultative.
        if (
            self.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE
            and self.etat_ordonnance == EtatOrdonnance.CONFORME
            and not self.zone_ald_ordonnance
            and self.ald_et_prescripteur_exiges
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


# --- Demandes de bilan (brief §5 étapes 1 et 2, §6.2, §8 « Demande ») ----------------------


class CanalDemande(models.TextChoices):
    EMAIL = "email", "E-mail"
    REPONDEUR = "repondeur", "Répondeur"
    TELEPHONE = "telephone", "Téléphone"
    SUR_PLACE = "sur_place", "Sur place"
    AUTRE = "autre", "Autre"


# Nom noté sur une demande dont le patient n'est pas nommé (« bilan vide », décision D75) :
# même texte que les demandes créées par la boîte de réception (apps.assistant.boite).
NOM_A_IDENTIFIER = "Patient à identifier"


class StatutDemande(models.TextChoices):
    A_PLANIFIER = "a_planifier", "À planifier"
    PLANIFIEE = "planifiee", "Planifiée"
    REALISEE = "realisee", "Réalisée"
    ANNULEE = "annulee", "Annulée"


# Valeurs par défaut des paramètres des demandes : textes sobres, modifiables à l'écran.
# DÉCISION PROVISOIRE : rédigés en attendant les messages actuels (brief §14).
# Aucune date n'est demandée pour l'ordonnance (brief §1) : la seule date citée est celle
# de la visite. Aucune donnée clinique : nom du patient et intitulé de l'acte seulement.
# Décision D75 (15/11/2026) : l'annonce devient une PROPOSITION de passage (jour et
# demi-journée), à confirmer par l'établissement, qui est invité à envoyer les ordonnances
# en réponse au message. « rédige un email je le modifierai après » : texte provisoire.
ANCIENS_DEFAUTS_ANNONCE = {
    # Textes par défaut avant le 15/11/2026 : remplacés par la migration 0005 seulement
    # s'ils n'ont pas été modifiés.
    "objet_annonce": "Visite de l'orthophoniste le {date_visite} – {lieu}",
    "introduction_annonce": (
        "Bonjour,\n\n"
        "Je viendrai à {lieu} le {date_visite} pour réaliser les bilans orthophoniques "
        "demandés. Pour chaque patient ci-dessous, merci de préparer les pièces indiquées :"
    ),
}
DEFAUTS_ANNONCE = {
    "objet_annonce": "Proposition de passage de l'orthophoniste le {jour_visite} – {lieu}",
    "introduction_annonce": (
        "Bonjour,\n\n"
        "Pour les bilans orthophoniques que vous m'avez demandés, je vous propose de passer "
        "à {lieu} le {jour_visite}{creneau}. Pouvez-vous me confirmer que ce moment vous "
        "convient, ou m'en proposer un autre ?\n\n"
        "Pour chaque patient, merci de préparer les pièces indiquées :"
    ),
    "creneau_matin": "dans la matinée",
    "creneau_apres_midi": "dans l'après-midi",
    "ligne_patient": "- {patient} : {pieces}.",
    "ligne_autre_un": "- Et un autre patient, dont merci de me donner le nom : {pieces}.",
    "ligne_autres": (
        "- Et {nombre} autres patients, dont merci de me donner les noms : {pieces}."
    ),
    "invitation_ordonnances": (
        "Si vous avez déjà les ordonnances, vous pouvez me les envoyer dès maintenant en "
        "réponse à ce message (photo ou PDF en pièce jointe) : je les vérifierai avant ma "
        "venue, ce qui laisse le temps de faire corriger une ordonnance si besoin."
    ),
    "piece_vitale": "carte Vitale ou attestation de droits",
    "piece_payeur": (
        "nom et coordonnées (adresse postale ou e-mail) de la personne qui réglera la facture"
    ),
    "piece_ordonnance": "ordonnance portant exactement le libellé {libelle}",
    "piece_ordonnance_sans_intitule": "ordonnance de bilan orthophonique",
    "ordonnance_recue": "ordonnance reçue, merci",
    "ordonnance_a_controler": "ordonnance reçue, merci (en cours de vérification)",
    "ordonnance_non_conforme": (
        "ordonnance reçue : une demande de correction ou de précision est en cours ou va "
        "être adressée au médecin"
    ),
    "rappel_a_domicile": "Rappel : l'ordonnance doit porter la mention « à domicile ».",
    "formule_fin": "Merci par avance,\n\n{signature}",
    "motif_par_defaut": "Bilan de déglutition",
}

# Champs variables admis par chaque texte (accolades) ; tout autre est refusé.
VARIABLES_ANNONCE = {
    "objet_annonce": frozenset({"date_visite", "jour_visite", "creneau", "lieu"}),
    "introduction_annonce": frozenset({"date_visite", "jour_visite", "creneau", "lieu"}),
    "creneau_matin": frozenset(),
    "creneau_apres_midi": frozenset(),
    "ligne_patient": frozenset({"patient", "pieces"}),
    "ligne_autre_un": frozenset({"pieces"}),
    "ligne_autres": frozenset({"nombre", "pieces"}),
    "invitation_ordonnances": frozenset(),
    "piece_vitale": frozenset(),
    "piece_payeur": frozenset(),
    "piece_ordonnance": frozenset({"libelle"}),
    "piece_ordonnance_sans_intitule": frozenset(),
    "ordonnance_recue": frozenset(),
    "ordonnance_a_controler": frozenset(),
    "ordonnance_non_conforme": frozenset(),
    "rappel_a_domicile": frozenset(),
    "formule_fin": frozenset({"signature"}),
}
# Variables obligatoires : le message n'a pas de sens sans elles.
VARIABLES_OBLIGATOIRES = {
    "ligne_patient": frozenset({"patient", "pieces"}),
    "ligne_autre_un": frozenset({"pieces"}),
    "ligne_autres": frozenset({"nombre", "pieces"}),
    "piece_ordonnance": frozenset({"libelle"}),
}


def variables_du_texte(texte: str) -> set[str]:
    """Noms entre accolades d'un texte ; ValueError si une accolade est mal formée."""
    from string import Formatter

    trouvees = set()
    for _, champ, specification, conversion in Formatter().parse(texte):
        if champ is None:
            continue
        if specification or conversion:
            raise ValueError(f"format interdit dans {{{champ}}}")
        trouvees.add(champ)
    return trouvees


def _texte_annonce(nom: str, verbose: str, longueur: int | None = None):
    if longueur is None:
        return models.TextField(verbose, default=DEFAUTS_ANNONCE[nom])
    return models.CharField(verbose, max_length=longueur, default=DEFAUTS_ANNONCE[nom])


def _liste_variables(noms) -> str:
    return ", ".join(f"{{{v}}}" for v in sorted(noms)) or "aucune"


class ParametresDemandes(SansSuppression):
    """Paramètres des demandes de bilan et de l'e-mail d'annonce d'une visite (pk = 1)."""

    PK_UNIQUE = 1

    # DÉCISION PROVISOIRE : 14 jours avant qu'une demande non planifiée crée une tâche.
    delai_attente_jours = models.PositiveSmallIntegerField(
        "demande à planifier : tâche après (jours)", default=14,
    )
    motif_par_defaut = _texte_annonce("motif_par_defaut", "motif proposé à la saisie", 120)
    objet_annonce = _texte_annonce(
        "objet_annonce", "objet de l'annonce ({jour_visite}, {lieu})", 200)
    introduction_annonce = _texte_annonce(
        "introduction_annonce", "introduction ({jour_visite}, {creneau}, {lieu})")
    creneau_matin = _texte_annonce("creneau_matin", "moment : le matin", 120)
    creneau_apres_midi = _texte_annonce("creneau_apres_midi", "moment : l'après-midi", 120)
    ligne_patient = _texte_annonce(
        "ligne_patient", "ligne d'un patient ({patient}, {pieces})", 200)
    ligne_autre_un = _texte_annonce(
        "ligne_autre_un", "ligne d'un patient pas encore nommé ({pieces})", 300)
    ligne_autres = _texte_annonce(
        "ligne_autres", "ligne des patients pas encore nommés ({nombre}, {pieces})", 300)
    invitation_ordonnances = _texte_annonce(
        "invitation_ordonnances", "invitation à envoyer les ordonnances en réponse")
    piece_vitale = _texte_annonce("piece_vitale", "pièce : carte Vitale ou attestation", 200)
    piece_payeur = _texte_annonce("piece_payeur", "pièce : coordonnées du payeur", 300)
    piece_ordonnance = _texte_annonce(
        "piece_ordonnance", "pièce : ordonnance à faire établir ({libelle})", 300)
    piece_ordonnance_sans_intitule = _texte_annonce(
        "piece_ordonnance_sans_intitule", "pièce : ordonnance, acte envisagé non précisé", 300)
    ordonnance_recue = _texte_annonce("ordonnance_recue", "ordonnance reçue et conforme", 300)
    ordonnance_a_controler = _texte_annonce(
        "ordonnance_a_controler", "ordonnance reçue, pas encore contrôlée", 300)
    ordonnance_non_conforme = _texte_annonce(
        "ordonnance_non_conforme", "ordonnance reçue non conforme", 300)
    rappel_a_domicile = _texte_annonce(
        "rappel_a_domicile", "rappel de la mention « à domicile »")
    formule_fin = _texte_annonce("formule_fin", "formule de fin ({signature})")

    # Décision de l'utilisateur du 14/11/2026 : « Non pas d'accès direct ». Désactivé, le
    # choix n'apparaît dans aucun écran et un nouvel acte en accès direct est refusé ; les
    # actes déjà enregistrés en accès direct restent tels quels (apps/actes/reglages.py).
    acces_direct_propose = models.BooleanField(
        "Proposer l'accès direct (bilan sans ordonnance)", default=False,
        help_text="Laissez décoché si tous les bilans se font sur ordonnance du médecin.",
    )

    class Meta:
        verbose_name = "paramètres des demandes de bilan"
        verbose_name_plural = "paramètres des demandes de bilan"

    def __str__(self):
        return "Paramètres des demandes de bilan"

    @classmethod
    def charger(cls) -> "ParametresDemandes":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        erreurs = {}
        for nom, admises in VARIABLES_ANNONCE.items():
            texte = getattr(self, nom) or ""
            if not texte.strip():
                erreurs[nom] = "Ce texte ne peut pas être vide."
                continue
            try:
                trouvees = variables_du_texte(texte)
            except ValueError as erreur:
                erreurs[nom] = f"Accolade mal formée : {erreur}."
                continue
            inconnues = trouvees - admises
            manquantes = VARIABLES_OBLIGATOIRES.get(nom, frozenset()) - trouvees
            if inconnues:
                erreurs[nom] = (f"Variable inconnue : {_liste_variables(inconnues)}. "
                                f"Variables permises : {_liste_variables(admises)}.")
            elif manquantes:
                erreurs[nom] = f"Variable obligatoire absente : {_liste_variables(manquantes)}."
        if not (self.motif_par_defaut or "").strip():
            erreurs["motif_par_defaut"] = "Ce texte ne peut pas être vide."
        if erreurs:
            raise ValidationError(erreurs)


class Demande(SansSuppression):
    """Demande de bilan reçue d'une IDEC, d'un aidant… (brief §5 étape 1, §6.2, §8).

    Le patient peut ne pas être encore identifié (``nom_patient_libre`` en attendant) ;
    le lieu se déduit alors du lieu de vie du patient. Aucune donnée clinique : le motif
    reste court (« Bilan de déglutition ») et ne sort jamais dans un message.
    Statut, visite, acte et ordonnance ne se posent que par ``apps.actes.demandes``.
    """

    demandeur = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="demandes_bilan", null=True, blank=True
    )
    patient = models.ForeignKey(
        Patient, on_delete=models.PROTECT, related_name="demandes_bilan", null=True, blank=True
    )
    nom_patient_libre = models.CharField(
        "patient (nom, tant qu'il n'est pas identifié)", max_length=200, blank=True
    )
    lieu = models.ForeignKey(
        Lieu, on_delete=models.PROTECT, related_name="demandes_bilan", null=True, blank=True
    )
    motif = models.CharField("motif", max_length=120, blank=True,
                             help_text="Court, sans détail clinique.")
    nomenclature_prevue = models.ForeignKey(
        Nomenclature, on_delete=models.PROTECT, related_name="+", null=True, blank=True,
        verbose_name="acte envisagé",
    )
    date = models.DateField("date de la demande")
    canal = models.CharField(max_length=20, choices=CanalDemande.choices,
                             default=CanalDemande.EMAIL)
    statut = models.CharField(max_length=20, choices=StatutDemande.choices,
                              default=StatutDemande.A_PLANIFIER, db_index=True, editable=False)
    visite = models.ForeignKey(
        Visite, on_delete=models.PROTECT, related_name="demandes", null=True, blank=True,
        editable=False,
    )
    acte = models.ForeignKey(
        Acte, on_delete=models.PROTECT, related_name="demandes", null=True, blank=True,
        editable=False,
    )
    ordonnance = models.ForeignKey(
        "ordonnances.Ordonnance", on_delete=models.PROTECT, related_name="demandes_bilan",
        null=True, blank=True, editable=False,
    )
    note = models.TextField(blank=True)
    note_annulation = models.TextField("motif de l'annulation", blank=True, editable=False)
    annulee_le = models.DateTimeField("annulée le", null=True, blank=True, editable=False)
    # Décision D88 : la carte Vitale se note à tout moment, même avant que l'acte existe ;
    # elle est reportée sur l'acte à sa création (``demandes.creer_acte``).
    carte_vitale_lue = models.BooleanField(
        "carte Vitale lue (notée avant le bilan)", default=False, editable=False)
    # Décision D137 (23/11/2026) : l'attestation de droits se note aux mêmes moments que la
    # carte Vitale, même avant que l'acte existe ; reportée sur l'acte à sa création.
    attestation_droits_lue = models.BooleanField(
        "attestation de droits notée avant le bilan", default=False, editable=False)
    # Décision D136 (23/11/2026) : « premier bilan » ou « renouvellement », choisi à chaque
    # ajout d'un bilan ; reporté sur le type de l'acte à sa création. Une demande créée
    # d'office (boîte de réception, bilans vides du jour J) garde « premier bilan ».
    type_bilan_prevu = models.CharField(
        "premier bilan ou renouvellement", max_length=25, choices=TYPES_BILAN,
        default=TypeActe.BILAN_INITIAL, editable=False)
    # Décision D75 : « bilan vide » (patient à identifier) dont l'ordonnance est scannée le
    # jour J. La photo est rangée telle quelle dans le dossier du lieu ; l'assistant la lit
    # pour proposer la fiche du patient ; une fois le patient identifié, elle devient son
    # ordonnance (``demandes.identifier_patient``).
    photo_ordonnance = models.ForeignKey(
        "documents.Document", on_delete=models.PROTECT, related_name="+", null=True,
        blank=True, editable=False, verbose_name="ordonnance scannée (patient à identifier)",
    )

    class Meta:
        verbose_name = "demande de bilan"
        verbose_name_plural = "demandes de bilan"
        ordering = ["date", "pk"]

    def __str__(self):
        # Aucun nom de patient : peut apparaître dans un journal.
        return f"Demande n°{self.pk} du {self.date}"

    @property
    def designation_patient(self) -> str:
        if self.patient_id is not None:
            return self.patient.reference
        return self.nom_patient_libre or "Patient à identifier"

    @property
    def ouverte(self) -> bool:
        return self.statut in (StatutDemande.A_PLANIFIER, StatutDemande.PLANIFIEE)

    @property
    def sans_nom(self) -> bool:
        """Bilan demandé sans que le patient soit nommé (« 3 bilans à l'EHPAD X ») : le nom
        noté commence par « Patient à identifier » (convention de la boîte de réception et
        de « Ma journée »)."""
        if self.patient_id is not None:
            return False
        nom = " ".join((self.nom_patient_libre or "").split()).casefold()
        return not nom or nom.startswith(NOM_A_IDENTIFIER.casefold())

    def clean(self):
        super().clean()
        if self.patient_id is None and not (self.nom_patient_libre or "").strip():
            raise ValidationError(
                {"nom_patient_libre": "Choisissez le patient, ou notez son nom en attendant."}
            )
