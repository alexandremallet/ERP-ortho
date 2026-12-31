"""Modèles du socle : paramètres du cabinet, journal d'audit, tâches (brief §6.11, §7, §8, §10)."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from . import horloge

# --- Rôles (brief §3) : groupes Django créés par la migration 0002 -----------

GROUPE_ORTHOPHONISTE = "Orthophoniste"
GROUPE_GESTIONNAIRE = "Gestionnaire"
ROLES = (GROUPE_ORTHOPHONISTE, GROUPE_GESTIONNAIRE)


# --- Validateurs de formats nationaux --------------------------------------

valider_adeli = RegexValidator(r"^\d{9}$", "Le numéro ADELI comporte 9 chiffres.")
valider_rpps = RegexValidator(r"^\d{11}$", "Le numéro RPPS comporte 11 chiffres.")


def normaliser_iban(valeur: str) -> str:
    return "".join((valeur or "").split()).upper()


def valider_iban(valeur: str) -> None:
    """Contrôle de forme et clé ISO 13616 (modulo 97). Vide accepté."""
    iban = normaliser_iban(valeur)
    if not iban:
        return
    if not (15 <= len(iban) <= 34) or not iban[:2].isalpha() or not iban[2:4].isdigit() \
            or not iban.isalnum():
        raise ValidationError("IBAN mal formé.")
    reordonne = iban[4:] + iban[:4]
    chiffres = "".join(str(int(c, 36)) for c in reordonne)
    if int(chiffres) % 97 != 1:
        raise ValidationError("IBAN invalide : la clé de contrôle ne correspond pas.")


valider_bic = RegexValidator(
    r"^[A-Za-z]{6}[A-Za-z0-9]{2}([A-Za-z0-9]{3})?$", "Le BIC comporte 8 ou 11 caractères."
)


# --- Paramètres du cabinet ---------------------------------------------------

class ModeDictee(models.TextChoices):
    """Où se fait la reconnaissance de la voix (décision D105)."""

    APPAREIL = "appareil", "Sur la tablette"
    EN_LIGNE = "en_ligne", "En ligne, chez Google"
    ETEINTE = "eteinte", "Éteinte"


class ParametresCabinet(models.Model):
    """Identité et coordonnées du cabinet : une seule ligne (singleton, pk = 1).

    Tous les champs sont vides par défaut : les données du cabinet ne figurent
    jamais dans le code (brief §8).
    """

    PK_UNIQUE = 1

    civilite = models.CharField("Civilité ou titre", max_length=40, blank=True)
    nom = models.CharField("Nom", max_length=100, blank=True)
    prenom = models.CharField("Prénom", max_length=100, blank=True)
    adresse_ligne1 = models.CharField("Adresse", max_length=200, blank=True)
    adresse_ligne2 = models.CharField("Complément d'adresse", max_length=200, blank=True)
    code_postal = models.CharField(
        "Code postal", max_length=5, blank=True,
        validators=[RegexValidator(r"^\d{5}$", "Le code postal comporte 5 chiffres.")],
    )
    ville = models.CharField("Ville", max_length=100, blank=True)
    telephone = models.CharField("Téléphone", max_length=30, blank=True)
    email = models.EmailField("E-mail", blank=True)
    numero_adeli = models.CharField("Numéro ADELI", max_length=9, blank=True,
                                    validators=[valider_adeli])
    numero_rpps = models.CharField("Numéro RPPS", max_length=11, blank=True,
                                   validators=[valider_rpps])
    numero_assurance_maladie = models.CharField(
        "Numéro Assurance Maladie (facturation)", max_length=20, blank=True,
    )
    iban = models.CharField("IBAN", max_length=42, blank=True, validators=[valider_iban])
    bic = models.CharField("BIC", max_length=11, blank=True, validators=[valider_bic])
    ordre_cheques = models.CharField("Ordre des chèques", max_length=150, blank=True)
    pied_de_page_factures = models.TextField("Pied de page des factures", blank=True)
    mention_confidentialite = models.TextField(
        "Mention de confidentialité des comptes rendus", blank=True,
    )
    signature_comptes_rendus = models.TextField("Signature des comptes rendus", blank=True)
    # DÉCISION PROVISOIRE : délai borné à 1–120 minutes.
    verrouillage_minutes = models.PositiveSmallIntegerField(
        "Verrouillage après inactivité (minutes)", default=15,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    # Décision de l'utilisatrice (13/11/2026, Q10) : pas de mot de passe pour l'instant.
    mot_de_passe_exige = models.BooleanField(
        "Demander un mot de passe à l'ouverture", default=False,
        help_text="Sans mot de passe, c'est la session Windows qui protège le poste : "
                  "verrouillez-la (touches Windows + L) quand vous vous éloignez.",
    )
    # DÉCISION PROVISOIRE : 5 mots de passe faux de suite avant la première attente
    # (bornes 3 à 20). Voir apps/socle/temporisation.py.
    seuil_echecs_connexion = models.PositiveSmallIntegerField(
        "Mots de passe faux de suite avant une attente", default=5,
        validators=[MinValueValidator(3), MaxValueValidator(20)],
        help_text="Au-delà, chaque essai impose une attente croissante (30 s, 1 min, "
                  "2 min… 15 min au plus), jamais un blocage définitif.",
    )
    # Bandeau « Mise en route » de l'accueil : masqué par « Ne plus afficher ».
    mise_en_route_masquee = models.BooleanField(
        "Ne plus afficher le rappel de mise en route sur l'accueil", default=False,
    )
    # Décision D105 (22/11/2026) : un micro sur chaque champ de texte (static/js/dictee.js).
    # Par défaut, reconnaissance sur l'appareil seulement : le son ne quitte jamais le
    # poste (brief §1, §9, §10). « En ligne » (son envoyé au service de Chrome, chez
    # Google) ne s'allume que par un choix exprès de l'utilisateur, tracé au journal.
    mode_dictee = models.CharField(
        "Dictée à la voix", max_length=10, choices=ModeDictee.choices,
        default=ModeDictee.APPAREIL,
        help_text="Un micro à côté de chaque champ de texte permet de dicter au lieu de taper.",
    )

    class Meta:
        verbose_name = "paramètres du cabinet"
        verbose_name_plural = "paramètres du cabinet"

    def __str__(self) -> str:
        return "Paramètres du cabinet"

    @classmethod
    def charger(cls) -> "ParametresCabinet":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def clean(self):
        super().clean()
        self.iban = normaliser_iban(self.iban)
        self.bic = (self.bic or "").strip().upper()

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Les paramètres du cabinet ne se suppriment pas.")


# --- Journal d'audit -----------------------------------------------------------

class JournalImmuable(Exception):
    """Levée à toute tentative de modifier ou de supprimer une entrée du journal."""


class JournalQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise JournalImmuable("Le journal d'audit ne se modifie pas.")

    def delete(self):
        raise JournalImmuable("Le journal d'audit ne se supprime pas.")


class Journal(models.Model):
    """Trace horodatée des actions sensibles (brief §7 « Données », §10). Ajout seul.

    `detail` ne contient jamais de valeur saisie, de nom de patient ni de donnée
    clinique : seulement des codes, des identifiants et des noms de champ.
    """

    horodatage = models.DateTimeField(default=horloge.maintenant, db_index=True)
    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    action = models.CharField(max_length=50, db_index=True)
    objet_type = models.CharField(max_length=100, blank=True)
    objet_id = models.PositiveBigIntegerField(null=True, blank=True)
    detail = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)

    objects = JournalQuerySet.as_manager()

    class Meta:
        verbose_name = "entrée du journal"
        verbose_name_plural = "journal d'audit"
        ordering = ["-horodatage", "-id"]
        indexes = [models.Index(fields=["objet_type", "objet_id"])]

    def __str__(self) -> str:
        return f"{self.horodatage:%Y-%m-%d %H:%M} {self.action}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise JournalImmuable("Le journal d'audit ne se modifie pas.")
        kwargs["force_insert"] = True
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise JournalImmuable("Le journal d'audit ne se supprime pas.")


# --- Incidents (décision D78 du 15/11/2026) ------------------------------------------

class Incident(models.Model):
    """Erreur non prévue : réponse 500, exception de l'entretien ou du travailleur.

    Rien de personnel : ni le message de l'exception ni la valeur des variables ; la pile
    se réduit aux fichiers, numéros de ligne et noms de fonctions (apps.socle.journaux).
    """

    class Origine(models.TextChoices):
        PAGE = "page", "Une page du logiciel"
        ENTRETIEN = "entretien", "L'entretien automatique"
        TRAVAILLEUR = "travailleur", "L'assistant, en arrière-plan"
        AUTRE = "autre", "Autre"

    horodatage = models.DateTimeField(default=horloge.maintenant, db_index=True)
    origine = models.CharField(max_length=20, choices=Origine.choices, default=Origine.AUTRE)
    # Chemin de la page sans paramètres de requête, ou fonction d'entretien en échec.
    chemin = models.CharField(max_length=255, blank=True)
    methode = models.CharField(max_length=10, blank=True)
    vue = models.CharField(max_length=150, blank=True)
    type_exception = models.CharField(max_length=200, blank=True)
    pile = models.TextField(blank=True)
    version = models.CharField("version du logiciel", max_length=80, blank=True)
    vu = models.BooleanField(default=False, db_index=True)
    vu_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "incident"
        ordering = ["-horodatage", "-id"]

    def __str__(self) -> str:
        return f"{self.horodatage:%Y-%m-%d %H:%M} {self.origine} {self.type_exception}"

    @property
    def type_court(self) -> str:
        return self.type_exception.rsplit(".", 1)[-1] if self.type_exception else ""

    def delete(self, *args, **kwargs):
        raise ValidationError("Un incident ne se supprime pas : il se marque « vu ».")


# --- Tâches ------------------------------------------------------------------------

class Tache(models.Model):
    """Élément de la liste « à faire » (brief §6.11)."""

    class Type(models.TextChoices):
        APPEL = "appel", "Appel"
        COORDONNEES_MANQUANTES = "coordonnees_manquantes", "Coordonnées manquantes"
        ADELI_MANQUANT = "adeli_manquant", "Numéro ADELI manquant"
        ORDONNANCE = "ordonnance", "Ordonnance"
        DEMANDE_MEDECIN = "demande_medecin", "Demande au médecin"
        CRBO = "crbo", "Compte rendu"
        DMP = "dmp", "Dépôt au DMP"
        ACTE_A_FACTURER = "acte_a_facturer", "Acte à facturer"
        REVUE_HEBDOMADAIRE = "revue_hebdomadaire", "Revue hebdomadaire"
        RELANCE = "relance", "Relance"
        MISE_EN_DEMEURE = "mise_en_demeure", "Mise en demeure"
        SOINS2000 = "soins2000", "Soins 2000"
        VEILLE_NGAP = "veille_ngap", "Veille NGAP"
        CHAMP_OBLIGATOIRE = "champ_obligatoire", "Champ obligatoire vide"
        LIBRE = "libre", "Tâche libre"

    class Statut(models.TextChoices):
        A_FAIRE = "a_faire", "À faire"
        FAITE = "faite", "Faite"
        ANNULEE = "annulee", "Annulée"

    type = models.CharField(max_length=30, choices=Type.choices)
    libelle = models.CharField("Libellé", max_length=300)
    objet_type = models.CharField(max_length=100, blank=True)
    objet_id = models.PositiveBigIntegerField(null=True, blank=True)
    echeance = models.DateField("Échéance", null=True, blank=True)
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.A_FAIRE,
                              db_index=True)
    champs_saisis = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    # Clé de dédoublonnage des tâches créées par règle. DÉCISION PROVISOIRE : unique
    # parmi les tâches ouvertes seulement, pour qu'une tâche close puisse être suivie
    # d'une nouvelle tâche de même clé (taches.ouvrir(..., rouvrir=True)).
    cle = models.CharField(max_length=200, null=True, blank=True, db_index=True)
    url_cible = models.CharField("Écran où la tâche se règle", max_length=500, blank=True)
    cree_le = models.DateTimeField(default=horloge.maintenant)
    close_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "tâche"
        ordering = [models.F("echeance").asc(nulls_last=True), "cree_le", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["cle"], condition=Q(statut="a_faire") & Q(cle__isnull=False),
                name="socle_tache_cle_unique_si_ouverte",
            ),
        ]

    def __str__(self) -> str:
        return self.libelle

    @property
    def ouverte(self) -> bool:
        return self.statut == self.Statut.A_FAIRE

    @property
    def en_retard(self) -> bool:
        return bool(self.ouverte and self.echeance and self.echeance < horloge.aujourdhui())

    @property
    def lien_sur(self) -> str:
        """`url_cible` seulement si c'est un chemin local (« /… ») : jamais un lien
        « javascript: » ni un autre site, même si la valeur a été modifiée hors des
        services (administration, import)."""
        url = self.url_cible or ""
        if url.startswith("/") and not url.startswith("//") and "\\" not in url \
                and not any(ord(c) < 32 for c in url):
            return url
        return ""

    def delete(self, *args, **kwargs):
        raise ValidationError("Une tâche ne se supprime pas : elle se clôt ou s'annule.")


# --- Temporisation après des mots de passe faux ---------------------------------------

class CompteurEchecs(models.Model):
    """Mots de passe faux consécutifs, par compte et pour tout le poste (brief §10).

    `cle` : « poste », « compte:<id> », ou « compte:inconnu » pour un nom d'utilisateur
    qui n'existe pas (le nom saisi n'est jamais conservé : ce pourrait être un mot de
    passe tapé dans le mauvais champ). Une ligne ne se supprime pas : elle se remet à zéro.
    """

    POSTE = "poste"
    INCONNU = "compte:inconnu"

    cle = models.CharField(max_length=40, unique=True)
    echecs = models.PositiveIntegerField(default=0)
    dernier_echec = models.DateTimeField(null=True, blank=True)
    attente_jusqu_a = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "compteur d'échecs de connexion"
        verbose_name_plural = "compteurs d'échecs de connexion"

    def __str__(self) -> str:
        return f"{self.cle} : {self.echecs}"

    @staticmethod
    def cle_compte(utilisateur) -> str:
        return f"compte:{utilisateur.pk}" if utilisateur is not None else CompteurEchecs.INCONNU

    def delete(self, *args, **kwargs):
        raise ValidationError("Un compteur d'échecs ne se supprime pas : il se remet à zéro.")
