"""Référentiels (brief §6.1 et §8) : lieux, entités de facturation, contacts, patients.

Règle transversale : on archive, on ne supprime jamais (brief §3 et §7 « Données »).
"""
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from regles import circuits as regles_circuits

from .normalisation import cle


class ArchivableQuerySet(models.QuerySet):
    def actifs(self):
        return self.filter(archive_le__isnull=True)

    def archives(self):
        return self.filter(archive_le__isnull=False)

    def delete(self):
        raise ValidationError("On archive, on ne supprime jamais.")


class Archivable(models.Model):
    """Base des objets qui s'archivent et gardent leur historique."""

    archive_le = models.DateTimeField("archivé le", null=True, blank=True, editable=False)
    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    objects = ArchivableQuerySet.as_manager()

    class Meta:
        abstract = True

    @property
    def est_archive(self) -> bool:
        return self.archive_le is not None

    def archiver(self):
        if self.archive_le is None:
            self.archive_le = timezone.now()
            self.save(update_fields=["archive_le", "modifie_le"])

    def desarchiver(self):
        if self.archive_le is not None:
            self.archive_le = None
            self.save(update_fields=["archive_le", "modifie_le"])

    def delete(self, *args, **kwargs):
        raise ValidationError("On archive, on ne supprime jamais.")


# --- Lieux -----------------------------------------------------------------


class TypeLieu(models.TextChoices):
    EHPAD = "ehpad", "EHPAD"
    ESAD = "esad", "ESAD"
    SSIAD = "ssiad", "SSIAD"
    SMR = "smr", "SMR"
    CLINIQUE = "clinique", "Clinique"
    HOPITAL = "hopital", "Hôpital"
    DOMICILE = "domicile", "Domicile"
    AUTRE = "autre", "Autre"


class ModeFacturation(models.TextChoices):
    """Mêmes valeurs que `regles.circuits.ModeFacturationLieu`."""

    ASSURANCE_MALADIE = "assurance_maladie", "Assurance Maladie"
    ETABLISSEMENT_PAR_PATIENT = "etablissement_par_patient", "Établissement, facture par patient"
    ETABLISSEMENT_MENSUEL = "etablissement_mensuel", "Établissement, facture mensuelle"


class Lieu(Archivable):
    """Établissement ou domicile individuel où se déroulent les visites."""

    nom_affichage = models.CharField("nom d'affichage", max_length=200)
    nom_simple = models.CharField("nom simple", max_length=120, blank=True)
    type = models.CharField(max_length=20, choices=TypeLieu.choices, default=TypeLieu.EHPAD)
    # Numéro principal ; les suivants vont dans « Autres numéros » (`NumeroTelephone`,
    # décision D124 du 22/11/2026).
    telephone = models.CharField("téléphone", max_length=30, blank=True)
    adresse_ligne1 = models.CharField("adresse", max_length=200, blank=True)
    adresse_ligne2 = models.CharField("complément d'adresse", max_length=200, blank=True)
    code_postal = models.CharField(max_length=10, blank=True)
    ville = models.CharField(max_length=120, blank=True)
    email = models.EmailField("e-mail", blank=True)
    email_facturation = models.EmailField("e-mail de facturation", blank=True)
    mode_facturation = models.CharField(
        "mode de facturation",
        max_length=30,
        choices=ModeFacturation.choices,
        default=ModeFacturation.ASSURANCE_MALADIE,
    )
    km_aller_retour = models.DecimalField(
        "distance aller-retour (km)", max_digits=6, decimal_places=1, null=True, blank=True
    )
    # Décision D155 : justificatifs et support de la facture, propres à chaque établissement.
    joindre_ordonnances = models.BooleanField("joindre les ordonnances à la facture",
                                              default=False)
    facture_papier = models.BooleanField("factures sur papier seulement", default=False)
    notes = models.TextField(blank=True)
    cle_rapprochement = models.CharField(max_length=260, editable=False, db_index=True)

    class Meta:
        verbose_name = "lieu"
        verbose_name_plural = "lieux"
        ordering = ["nom_affichage"]

    def __str__(self):
        return self.nom_affichage

    def calculer_cle(self) -> str:
        return f"{cle(self.nom_simple or self.nom_affichage)}|{cle(self.code_postal)}"

    def save(self, *args, **kwargs):
        self.cle_rapprochement = self.calculer_cle()
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "cle_rapprochement"}
        super().save(*args, **kwargs)

    @property
    def en_dotation_globale(self) -> bool:
        return self.mode_facturation != ModeFacturation.ASSURANCE_MALADIE

    @property
    def ald_et_prescripteur_exiges(self) -> bool:
        """Décision D102 : faux quand l'établissement paie lui-même (facture par patient ou
        mensuelle) ; l'ALD et le prescripteur n'y changent rien à la facture."""
        return regles_circuits.ald_et_prescripteur_exiges(
            regles_circuits.ModeFacturationLieu(self.mode_facturation))

    @property
    def tous_les_numeros(self) -> list:
        """Numéro principal puis « Autres numéros » encore actifs (D124)."""
        from .telephones import numeros_de

        return numeros_de(self)


class EntiteFacturation(Archivable):
    """Destinataire de facture d'un lieu : un site peut en porter plusieurs (EHPAD, SMR)."""

    lieu = models.ForeignKey(Lieu, on_delete=models.PROTECT, related_name="entites")
    nom = models.CharField(max_length=200)
    email_facturation = models.EmailField("e-mail de facturation", blank=True)
    adresse_ligne1 = models.CharField("adresse", max_length=200, blank=True)
    adresse_ligne2 = models.CharField("complément d'adresse", max_length=200, blank=True)
    code_postal = models.CharField(max_length=10, blank=True)
    ville = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "entité de facturation"
        verbose_name_plural = "entités de facturation"
        ordering = ["lieu", "nom"]
        constraints = [
            models.UniqueConstraint(fields=["lieu", "nom"], name="entite_unique_par_lieu"),
        ]

    def __str__(self):
        return f"{self.lieu} — {self.nom}"


# --- Contacts ----------------------------------------------------------------


class TypeContact(models.TextChoices):
    MEDECIN = "medecin", "Médecin"
    IDEC = "idec", "IDEC"
    INFIRMIERE = "infirmiere", "Infirmière"
    AIDANT = "aidant", "Aidant"
    TUTEUR_CURATEUR = "tuteur_curateur", "Tuteur ou curateur"
    SECRETARIAT = "secretariat", "Secrétariat"
    DIETETICIENNE = "dieteticienne", "Diététicienne"
    NOTAIRE = "notaire", "Notaire"
    # Refonte du 01/01/2027 (D141) : fonctions dans un établissement, choisies dans la liste
    # « Type » ; elles remplacent le champ libre « Fonction sur place ».
    DIRECTEUR = "directeur", "Directeur / directrice"
    DIRECTEUR_ADJOINT = "directeur_adjoint", "Directeur adjoint / directrice adjointe"
    MEDECIN_COORD = "medecin_coord", "Médecin coordonnateur"
    HOTESSE_REPAS = "hotesse_repas", "Hôtesse repas (CHU)"
    AUTRE = "autre", "Autre"


class Canal(models.TextChoices):
    NON_PRECISE = "", "Non précisé"
    EMAIL = "email", "E-mail"
    APICRYPT = "apicrypt", "Apicrypt"
    MSSANTE = "mssante", "MSSanté"
    COURRIER = "courrier", "Courrier"
    TELEPHONE = "telephone", "Téléphone"


valider_rpps = RegexValidator(r"^\d{11}$", "Le numéro RPPS compte 11 chiffres.")
valider_adeli = RegexValidator(r"^\d{9}$", "Le numéro ADELI compte 9 chiffres.")
valider_nir = RegexValidator(r"^\d{15}$", "Le numéro de sécurité sociale compte 15 chiffres.")


class Contact(Archivable):
    """Médecin, IDEC, aidant, tuteur, secrétariat… rattaché à zéro, un ou plusieurs lieux."""

    type = models.CharField(max_length=20, choices=TypeContact.choices, default=TypeContact.AUTRE)
    civilite = models.CharField("civilité", max_length=20, blank=True)
    nom = models.CharField(max_length=120)
    prenom = models.CharField("prénom", max_length=120, blank=True)
    email = models.EmailField("e-mail", blank=True)
    adresse_apicrypt = models.EmailField("adresse Apicrypt", blank=True)
    adresse_mssante = models.EmailField("adresse MSSanté", blank=True)
    telephone_portable = models.CharField("téléphone portable", max_length=30, blank=True)
    telephone_fixe = models.CharField("téléphone fixe", max_length=30, blank=True)
    telephone_secretariat = models.CharField("téléphone du secrétariat", max_length=30, blank=True)
    adresse_numero = models.CharField("numéro", max_length=20, blank=True)
    adresse_rue = models.CharField("rue", max_length=200, blank=True)
    adresse_complement = models.CharField("complément d'adresse", max_length=200, blank=True)
    code_postal = models.CharField(max_length=10, blank=True)
    ville = models.CharField(max_length=120, blank=True)
    rpps = models.CharField("RPPS", max_length=11, blank=True, validators=[valider_rpps])
    adeli = models.CharField("ADELI", max_length=9, blank=True, validators=[valider_adeli])
    canal_prefere = models.CharField(
        "canal préféré", max_length=20, choices=Canal.choices, blank=True, default=Canal.NON_PRECISE
    )
    # Ordre de préférence des moyens de contact, propre à ce contact (décision du 13/11/2026).
    # Liste de valeurs de `Canal` ; vide = l'ordre par défaut des paramètres s'applique.
    ordre_canaux = models.JSONField("ordre des moyens de contact", default=list, blank=True)
    notes = models.TextField(blank=True)
    lieux = models.ManyToManyField(Lieu, through="ContactLieu", related_name="contacts", blank=True)
    cle_rapprochement = models.CharField(max_length=300, editable=False, db_index=True)

    class Meta:
        verbose_name = "contact"
        ordering = ["nom", "prenom"]

    def __str__(self):
        return f"{self.nom.upper()} {self.prenom}".strip()

    def calculer_cle(self) -> str:
        return f"{self.type}|{cle(self.nom)}|{cle(self.prenom)}"

    def save(self, *args, **kwargs):
        self.cle_rapprochement = self.calculer_cle()
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "cle_rapprochement"}
        super().save(*args, **kwargs)

    def canaux_ordonnes(self, ordre_par_defaut) -> list[str]:
        """Moyens de contact dans l'ordre voulu pour ce contact.

        L'ordre propre au contact d'abord ; à défaut son ancien « canal préféré » en tête ;
        puis l'ordre par défaut pour les moyens qu'il ne cite pas. Sans doublon.
        """
        valides = {valeur for valeur in Canal.values if valeur}
        ordre = [c for c in (self.ordre_canaux or []) if c in valides]
        if not ordre and self.canal_prefere:
            ordre = [self.canal_prefere]
        for canal in ordre_par_defaut:
            if canal in valides and canal not in ordre:
                ordre.append(canal)
        return ordre

    @property
    def a_adresse_postale(self) -> bool:
        return bool(self.adresse_rue and self.code_postal and self.ville)

    @property
    def joignable_comme_payeur(self) -> bool:
        """Un payeur doit avoir un e-mail ou une adresse postale (brief §6.1)."""
        return bool(self.email) or self.a_adresse_postale

    @property
    def joignable_comme_medecin(self) -> bool:
        """Un médecin doit avoir une adresse électronique : e-mail, Apicrypt ou MSSanté.

        Brief §6.1, étendu à MSSanté par la décision D22 (ordre des moyens de contact).
        Une adresse postale seule ne suffit pas : le courrier reste possible, mais il est
        payant et lent, donc la tâche « obtenir une adresse » reste ouverte.
        """
        return bool(self.email or self.adresse_apicrypt or self.adresse_mssante)

    @property
    def tous_les_numeros(self) -> list:
        """Numéros principaux (secrétariat, portable, fixe) puis « Autres numéros » encore
        actifs (D124)."""
        from .telephones import numeros_de

        return numeros_de(self)

    @property
    def a_un_portable(self) -> bool:
        """Portable principal, ou un portable parmi les « Autres numéros » actifs."""
        if (self.telephone_portable or "").strip():
            return True
        if self.pk is None:
            return False
        return self.autres_numeros.actifs().filter(sorte=SorteNumero.PORTABLE).exists()


class ContactLieu(models.Model):
    """Rattachement d'un contact à un lieu (plusieurs-à-plusieurs)."""

    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="rattachements")
    lieu = models.ForeignKey(Lieu, on_delete=models.PROTECT, related_name="rattachements")
    fonction = models.CharField(max_length=120, blank=True)
    archive_le = models.DateTimeField("archivé le", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "rattachement contact-lieu"
        verbose_name_plural = "rattachements contact-lieu"
        constraints = [
            models.UniqueConstraint(fields=["contact", "lieu"], name="contact_unique_par_lieu"),
        ]

    def __str__(self):
        return f"{self.contact} @ {self.lieu}"


# --- Autres numéros de téléphone (décision D124 du 22/11/2026) ------------------------------


class SorteNumero(models.TextChoices):
    FIXE = "fixe", "Fixe"
    PORTABLE = "portable", "Portable"
    SECRETARIAT = "secretariat", "Secrétariat"
    AUTRE = "autre", "Autre"


class NumeroTelephone(Archivable):
    """Un numéro de plus sur la fiche d'un contact OU d'un lieu (« Autres numéros ») : les
    champs de la fiche restent le numéro principal de chaque sorte. Un numéro retiré est
    archivé (il disparaît de l'écran, reste en base avec sa date). Les règles d'ajout
    (forme, doublons, journal) sont dans ``apps.referentiels.telephones``."""

    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, null=True, blank=True,
                                related_name="autres_numeros")
    lieu = models.ForeignKey(Lieu, on_delete=models.PROTECT, null=True, blank=True,
                             related_name="autres_numeros")
    sorte = models.CharField(max_length=12, choices=SorteNumero.choices,
                             default=SorteNumero.AUTRE)
    numero = models.CharField("numéro", max_length=30)
    note = models.CharField("note", max_length=80, blank=True,
                            help_text="Par exemple « accueil de nuit », « ligne directe ».")
    # Forme comparable (chiffres de la forme nationale) : pas de doublon sur une fiche.
    comparable = models.CharField(max_length=20, editable=False, db_index=True)

    class Meta:
        verbose_name = "autre numéro de téléphone"
        verbose_name_plural = "autres numéros de téléphone"
        ordering = ["cree_le", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=(Q(contact__isnull=False, lieu__isnull=True)
                           | Q(contact__isnull=True, lieu__isnull=False)),
                name="numero_d_une_seule_fiche"),
            models.UniqueConstraint(
                fields=["contact", "comparable"],
                condition=Q(archive_le__isnull=True, contact__isnull=False),
                name="numero_actif_unique_par_contact"),
            models.UniqueConstraint(
                fields=["lieu", "comparable"],
                condition=Q(archive_le__isnull=True, lieu__isnull=False),
                name="numero_actif_unique_par_lieu"),
        ]

    def __str__(self):
        return self.numero

    @property
    def fiche(self):
        return self.contact if self.contact_id else self.lieu

    def save(self, *args, **kwargs):
        from .normalisation import telephone_comparable

        self.comparable = telephone_comparable(self.numero)[:20]
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "comparable"}
        super().save(*args, **kwargs)


# --- Patients ----------------------------------------------------------------


class ALD(models.TextChoices):
    """Mêmes valeurs que `regles.circuits.ALDPatient`."""

    OUI = "oui", "Oui"
    NON = "non", "Non"
    INCONNUE = "inconnue", "Inconnue"


class MesureProtection(models.TextChoices):
    AUCUNE = "", "Aucune"
    TUTELLE = "tutelle", "Tutelle"
    CURATELLE = "curatelle", "Curatelle"
    HABILITATION_FAMILIALE = "habilitation_familiale", "Habilitation familiale"


class Patient(Archivable):
    # Décision D154 : archivé tout seul une fois tout terminé et réglé ; un patient
    # désarchivé à la main ne l'est plus tant qu'il n'a pas un nouvel acte.
    archive_automatique = models.BooleanField("archivé automatiquement", default=False,
                                              editable=False)
    desarchive_le = models.DateTimeField("désarchivé le", null=True, blank=True, editable=False)
    nom = models.CharField(max_length=120)
    prenom = models.CharField("prénom", max_length=120)
    date_naissance = models.DateField("date de naissance", null=True, blank=True)
    lieu_de_vie = models.ForeignKey(
        Lieu, on_delete=models.PROTECT, related_name="patients", verbose_name="lieu de vie"
    )
    # DÉCISION PROVISOIRE : rattachement direct du patient à l'entité facturée (EHPAD ou
    # SMR) quand le site en porte plusieurs — question ouverte du brief §14.
    entite_facturation = models.ForeignKey(
        EntiteFacturation,
        on_delete=models.PROTECT,
        related_name="patients",
        null=True,
        blank=True,
        verbose_name="entité de facturation",
    )
    medecin_traitant = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="patients_suivis",
        null=True,
        blank=True,
        verbose_name="médecin traitant",
        limit_choices_to={"type": TypeContact.MEDECIN},
    )
    prescripteur_habituel = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="patients_prescrits",
        null=True,
        blank=True,
        verbose_name="prescripteur habituel",
        limit_choices_to={"type": TypeContact.MEDECIN},
    )
    ald = models.CharField("ALD", max_length=10, choices=ALD.choices, default=ALD.INCONNUE)
    ald_date = models.DateField("date de l'ALD", null=True, blank=True)
    mutuelle = models.CharField(max_length=120, blank=True)
    # Décision D157 : service ou unité dans l'établissement (facultatif), repris après le
    # nom sur les factures d'établissement.
    service = models.CharField("service", max_length=60, blank=True)
    mesure_protection = models.CharField(
        "mesure de protection",
        max_length=30,
        choices=MesureProtection.choices,
        blank=True,
        default=MesureProtection.AUCUNE,
    )
    date_deces = models.DateField("date de décès", null=True, blank=True)
    numero_securite_sociale = models.CharField(
        "numéro de sécurité sociale", max_length=15, blank=True, validators=[valider_nir]
    )
    contacts = models.ManyToManyField(Contact, through="ContactPatient", related_name="patients", blank=True)
    cle_rapprochement = models.CharField(max_length=300, editable=False, db_index=True)

    class Meta:
        verbose_name = "patient"
        ordering = ["nom", "prenom"]

    def __str__(self):
        return self.reference

    @property
    def reference(self) -> str:
        """« NOM Prénom » : la référence de paiement portée par chaque facture et message."""
        return f"{self.nom.upper()} {self.prenom}".strip()

    def calculer_cle(self) -> str:
        naissance = self.date_naissance.isoformat() if self.date_naissance else ""
        return f"{cle(self.nom)}|{cle(self.prenom)}|{naissance}"

    def save(self, *args, **kwargs):
        self.cle_rapprochement = self.calculer_cle()
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "cle_rapprochement"}
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.entite_facturation_id and self.entite_facturation.lieu_id != self.lieu_de_vie_id:
            raise ValidationError(
                {"entite_facturation": "L'entité de facturation doit appartenir au lieu de vie."}
            )

    @property
    def ald_et_prescripteur_exiges(self) -> bool:
        """Décision D102 : faux quand le lieu de vie du patient paie lui-même ses soins
        (facture par patient ou mensuelle) ; vrai sans lieu de vie."""
        if self.lieu_de_vie_id is None:
            return True
        return self.lieu_de_vie.ald_et_prescripteur_exiges

    @property
    def sous_protection(self) -> bool:
        return bool(self.mesure_protection)

    @property
    def est_decede(self) -> bool:
        return self.date_deces is not None

    def archiver(self, *, automatique: bool = False):
        if self.archive_le is None:
            self.archive_automatique = automatique
            self.save(update_fields=["archive_automatique", "modifie_le"])
        super().archiver()

    def desarchiver(self, *, automatique: bool = False):
        if self.archive_le is not None:
            self.archive_automatique = False
            if not automatique:
                self.desarchive_le = timezone.now()
            self.save(update_fields=["archive_automatique", "desarchive_le", "modifie_le"])
        super().desarchiver()

    def payeur_par_defaut(self):
        lien = (
            self.liens_contacts.filter(payeur_par_defaut=True, archive_le__isnull=True)
            .select_related("contact")
            .first()
        )
        return lien.contact if lien else None

    def representant_legal(self):
        lien = (
            self.liens_contacts.filter(role=RoleContact.REPRESENTANT_LEGAL, archive_le__isnull=True)
            .select_related("contact")
            .order_by("pk")
            .first()
        )
        return lien.contact if lien else None

    def notaire(self):
        """Notaire chargé de la succession, s'il est renseigné (relances après un décès)."""
        lien = (
            self.liens_contacts.filter(role=RoleContact.NOTAIRE, archive_le__isnull=True)
            .select_related("contact")
            .order_by("pk")
            .first()
        )
        return lien.contact if lien else None

    def destinataire_facture(self):
        """Sous mesure de protection, facture et relances vont au représentant légal
        (brief §7, règles de relance, règle 4) ; sinon au payeur par défaut."""
        if self.sous_protection:
            return self.representant_legal() or self.payeur_par_defaut()
        return self.payeur_par_defaut()


class RoleContact(models.TextChoices):
    PAYEUR = "payeur", "Payeur"
    AIDANT = "aidant", "Aidant"
    REFERENT_FAMILIAL = "referent_familial", "Référent familial"
    REPRESENTANT_LEGAL = "representant_legal", "Représentant légal"
    SECRETARIAT_EHPAD = "secretariat_ehpad", "Secrétariat d'EHPAD"
    NOTAIRE = "notaire", "Notaire (succession)"
    AUTRE = "autre", "Autre"


class ContactPatient(models.Model):
    """Rôle d'un contact auprès d'un patient ; un seul payeur par défaut par patient."""

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="liens_contacts")
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="liens_patients")
    role = models.CharField("rôle", max_length=30, choices=RoleContact.choices)
    payeur_par_defaut = models.BooleanField("payeur par défaut", default=False)
    archive_le = models.DateTimeField("archivé le", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "contact du patient"
        verbose_name_plural = "contacts du patient"
        constraints = [
            models.UniqueConstraint(
                fields=["patient", "contact", "role"], name="role_unique_par_contact_et_patient"
            ),
            models.UniqueConstraint(
                fields=["patient"],
                condition=Q(payeur_par_defaut=True),
                name="un_seul_payeur_par_defaut",
            ),
        ]

    def __str__(self):
        return f"{self.contact} — {self.get_role_display()} de {self.patient}"

    def definir_payeur_par_defaut(self):
        """Fait de ce lien le payeur par défaut, à la place de l'éventuel précédent."""
        from django.db import transaction

        with transaction.atomic():
            ContactPatient.objects.filter(patient=self.patient, payeur_par_defaut=True).exclude(
                pk=self.pk
            ).update(payeur_par_defaut=False)
            self.payeur_par_defaut = True
            self.save(update_fields=["payeur_par_defaut"])
