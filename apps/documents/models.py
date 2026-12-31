"""Documents stockés et envois (brief §8 « Document », « Envoi » ; §10 ; §11 « Fichiers »).

- Un `Document` décrit un fichier rangé sous `settings.DOCUMENTS_DIR` : chemin relatif,
  empreinte SHA-256, taille. Le fichier se crée par `stockage.ranger`, jamais à la main.
- Un `Envoi` est un message, un courrier ou un SMS préparé, montré en aperçu, confirmé,
  puis expédié par `envois.expedier`. Son contenu est figé dès la confirmation.

Rien ne se supprime : ni objet, ni queryset.
"""
from pathlib import Path, PurePosixPath

from django.apps import apps as registre_apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from apps.socle import horloge


class SuppressionInterdite(ValidationError):
    """On ne supprime ni document ni envoi : on les garde avec leur historique."""


class ContenuFige(ValidationError):
    """Le contenu d'un envoi confirmé, ou le fichier d'un document, ne se modifie plus."""


class CheminHorsDocuments(ValueError):
    """Un chemin de document sort du dossier des documents."""


def chemin_sous_documents(chemin_relatif: str) -> Path:
    """Chemin absolu d'un chemin relatif à DOCUMENTS_DIR ; refuse toute sortie du dossier."""
    racine = Path(settings.DOCUMENTS_DIR).resolve()
    relatif = PurePosixPath(str(chemin_relatif).replace("\\", "/"))
    if not chemin_relatif or relatif.is_absolute() or ".." in relatif.parts \
            or Path(*relatif.parts).drive:
        raise CheminHorsDocuments("Chemin de document invalide.")
    absolu = (racine / Path(*relatif.parts)).resolve()
    if not absolu.is_relative_to(racine) or absolu == racine:
        raise CheminHorsDocuments("Le chemin sort du dossier des documents.")
    return absolu


class SansSuppressionQuerySet(models.QuerySet):
    def delete(self):
        raise SuppressionInterdite("On ne supprime ni document ni envoi.")


# --- Documents --------------------------------------------------------------


class TypeDocument(models.TextChoices):
    FACTURE = "facture", "Facture"
    AVOIR = "avoir", "Avoir"
    ORDONNANCE = "ordonnance", "Ordonnance"
    CRBO = "crbo", "Compte rendu de bilan"
    FICHE_PATIENT = "fiche_patient", "Fiche-patient"
    COURRIER = "courrier", "Courrier"
    RELEVE = "releve", "Relevé bancaire"
    FEUILLE_SOINS = "feuille_soins", "Feuille de soins"
    PREUVE_ENVOI = "preuve_envoi", "Preuve d'envoi"
    AUTRE = "autre", "Autre"


class Document(models.Model):
    CHAMPS_FIGES = ("type", "nom_fichier", "chemin_relatif", "empreinte", "taille")

    type = models.CharField(max_length=20, choices=TypeDocument.choices)
    nom_fichier = models.CharField("nom du fichier", max_length=255)
    chemin_relatif = models.CharField(
        "chemin relatif au dossier des documents", max_length=500, unique=True
    )
    empreinte = models.CharField("empreinte SHA-256", max_length=64)
    taille = models.PositiveBigIntegerField("taille (octets)")
    patient = models.ForeignKey(
        "referentiels.Patient", on_delete=models.PROTECT, null=True, blank=True,
        related_name="documents",
    )
    lieu = models.ForeignKey(
        "referentiels.Lieu", on_delete=models.PROTECT, null=True, blank=True,
        related_name="documents",
    )
    cree_le = models.DateTimeField("créé le", default=horloge.maintenant)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "document"
        ordering = ["-cree_le", "-id"]

    def __str__(self):
        # Jamais le nom du fichier ni du patient : ils peuvent apparaître dans un journal.
        return f"{self.get_type_display()} n° {self.pk}"

    @property
    def chemin_absolu(self) -> Path:
        return chemin_sous_documents(self.chemin_relatif)

    def verifier_empreinte(self) -> bool:
        from .pdf import empreinte_fichier

        try:
            chemin = self.chemin_absolu
        except CheminHorsDocuments:
            return False
        return chemin.is_file() and empreinte_fichier(chemin) == self.empreinte

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values(*self.CHAMPS_FIGES).first()
            if avant and any(avant[c] != getattr(self, c) for c in self.CHAMPS_FIGES):
                raise ContenuFige("Le fichier d'un document enregistré ne change plus.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise SuppressionInterdite("Un document ne se supprime pas.")


# --- Envois -------------------------------------------------------------------


class CanalEnvoi(models.TextChoices):
    EMAIL = "email", "E-mail"
    APICRYPT = "apicrypt", "Apicrypt"
    MSSANTE = "mssante", "MSSanté"
    COURRIER_SIMPLE = "courrier_simple", "Courrier simple"
    RECOMMANDE_AR = "recommande_ar", "Recommandé avec avis de réception"
    SMS = "sms", "SMS"


class StatutEnvoi(models.TextChoices):
    A_CONFIRMER = "a_confirmer", "À confirmer"
    CONFIRME = "confirme", "Confirmé"
    EN_ATTENTE_RESEAU = "en_attente_reseau", "En attente du réseau"
    ENVOYE = "envoye", "Envoyé"
    ECHEC = "echec", "Échec"
    ANNULE = "annule", "Annulé"


class EnvoiQuerySet(SansSuppressionQuerySet):
    def update(self, **kwargs):
        if set(kwargs) & set(Envoi.CHAMPS_FIGES):
            raise ContenuFige("Le contenu d'un envoi ne se modifie pas en masse.")
        return super().update(**kwargs)


class Envoi(models.Model):
    """Un envoi préparé, confirmé puis expédié par `apps.documents.envois`."""

    CHAMPS_FIGES = ("canal", "destinataire_id", "adresse", "objet", "corps")

    canal = models.CharField(max_length=20, choices=CanalEnvoi.choices)
    destinataire = models.ForeignKey(
        "referentiels.Contact", on_delete=models.PROTECT, null=True, blank=True,
        related_name="envois",
    )
    adresse = models.TextField(
        help_text="Figée à la préparation : e-mail, adresse postale ou numéro de portable."
    )
    objet = models.CharField(max_length=300, blank=True)
    corps = models.TextField(blank=True)
    pieces = models.ManyToManyField(Document, blank=True, related_name="envois")
    objet_type = models.CharField("type de l'objet lié", max_length=100, blank=True)
    objet_id = models.PositiveBigIntegerField("identifiant de l'objet lié", null=True, blank=True)
    statut = models.CharField(
        max_length=20, choices=StatutEnvoi.choices, default=StatutEnvoi.A_CONFIRMER, db_index=True
    )
    simule = models.BooleanField("parti en simulation", default=False)
    identifiant_externe = models.CharField(max_length=200, blank=True)
    detail = models.CharField(max_length=200, blank=True)
    erreur = models.TextField(blank=True)
    tentatives = models.PositiveIntegerField(default=0)
    cree_le = models.DateTimeField("créé le", default=horloge.maintenant)
    confirme_le = models.DateTimeField("confirmé le", null=True, blank=True)
    confirme_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+",
    )
    envoye_le = models.DateTimeField("envoyé le", null=True, blank=True)
    # Décision D100 : « Texte personnalisé pour « EHPAD … » » quand le texte vient d'un
    # modèle personnalisé pour un établissement ou un contact ; vide = modèle par défaut.
    texte_personnalise = models.CharField("modèle de texte utilisé", max_length=300,
                                          blank=True)

    objects = EnvoiQuerySet.as_manager()

    class Meta:
        verbose_name = "envoi"
        ordering = ["-cree_le", "-id"]
        indexes = [models.Index(fields=["objet_type", "objet_id"])]

    def __str__(self):
        return f"Envoi n° {self.pk} ({self.get_canal_display()}, {self.get_statut_display()})"

    @property
    def objet_lie(self):
        if not self.objet_type or self.objet_id is None:
            return None
        modele = registre_apps.get_model(self.objet_type)
        return modele.objects.filter(pk=self.objet_id).first()

    @property
    def modifiable(self) -> bool:
        return self.statut == StatutEnvoi.A_CONFIRMER

    @property
    def brouillon_cree(self) -> bool:
        """Brouillon ouvert dans le logiciel de messagerie, pas encore noté envoyé : il
        reste « à envoyer depuis la messagerie » jusqu'au clic « Je l'ai envoyé »."""
        return self.statut == StatutEnvoi.CONFIRME and self.detail.startswith("brouillon")

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = (
                type(self).objects.filter(pk=self.pk).values("statut", *self.CHAMPS_FIGES).first()
            )
            if avant and avant["statut"] != StatutEnvoi.A_CONFIRMER and any(
                avant[c] != getattr(self, c) for c in self.CHAMPS_FIGES
            ):
                raise ContenuFige("Le contenu d'un envoi confirmé ne se modifie plus.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise SuppressionInterdite("Un envoi ne se supprime pas : il s'annule.")


# --- Paramètres de la messagerie ------------------------------------------------------


def _valider_sans_retour(valeur: str) -> None:
    from connecteurs.base import sans_retour_a_la_ligne

    try:
        sans_retour_a_la_ligne(valeur)
    except ValueError:
        raise ValidationError("Retour à la ligne ou caractère de contrôle refusé.") from None


def _valider_adresse(valeur: str) -> None:
    from connecteurs.base import valider_adresse_electronique

    if not valeur:
        return
    try:
        valider_adresse_electronique(valeur)
    except ValueError:
        raise ValidationError("Adresse électronique invalide (une seule adresse, sans nom "
                              "ni espace).") from None


def _valider_hote(valeur: str) -> None:
    from connecteurs.smtp import valider_hote

    if not valeur:
        return
    try:
        valider_hote(valeur)
    except ValueError:
        raise ValidationError("Nom de serveur invalide, par exemple smtp.exemple.fr.") from None


def _valider_dossier(valeur: str) -> None:
    if valeur and not Path(valeur).is_absolute():
        raise ValidationError("Indiquez un chemin complet, avec la lettre du lecteur.")


class ModeMessagerie(models.TextChoices):
    SIMULATION = "simulation", "Simulation : aucun message ne quitte le poste"
    BROUILLON = "brouillon", "Brouillon ouvert dans mon logiciel de messagerie"
    SMTP = "smtp", "Envoi direct par le serveur de mon compte (SMTP)"


class SecuriteSmtp(models.TextChoices):
    STARTTLS = "starttls", "STARTTLS (port 587, le plus courant)"
    SSL = "ssl", "SSL/TLS (port 465)"
    AUCUNE = "aucune", "Aucune (relais sur ce poste, 127.0.0.1, seulement)"


class ParametresMessagerie(models.Model):
    """Réglages de la messagerie réelle (brief §9 « Messagerie ») : une seule ligne.

    Le mot de passe n'est PAS ici : il vit dans le gestionnaire d'identifiants de
    Windows (nom ``messagerie-smtp``), jamais en base, jamais journalisé (brief §10).
    """

    PK_UNIQUE = 1

    mode = models.CharField("Mode d'envoi des e-mails", max_length=12,
                            choices=ModeMessagerie.choices, default=ModeMessagerie.SIMULATION)
    expediteur_nom = models.CharField("Nom de l'expéditeur", max_length=100, blank=True,
                                      validators=[_valider_sans_retour])
    expediteur_adresse = models.CharField(
        "Adresse de l'expéditeur", max_length=254, blank=True, validators=[_valider_adresse],
        help_text="L'adresse du compte de messagerie du cabinet.")
    repondre_a = models.CharField("Adresse de réponse (facultative)", max_length=254,
                                  blank=True, validators=[_valider_adresse])
    smtp_hote = models.CharField("Serveur d'envoi (SMTP)", max_length=253, blank=True,
                                 validators=[_valider_hote])
    smtp_port = models.PositiveIntegerField(
        "Port", default=587, validators=[MinValueValidator(1), MaxValueValidator(65535)])
    smtp_securite = models.CharField("Sécurité de la connexion", max_length=10,
                                     choices=SecuriteSmtp.choices,
                                     default=SecuriteSmtp.STARTTLS)
    smtp_identifiant = models.CharField("Identifiant du compte", max_length=254, blank=True,
                                        validators=[_valider_sans_retour])
    # DÉCISION PROVISOIRE : délai borné à 5–120 secondes, 30 par défaut.
    smtp_delai_s = models.PositiveSmallIntegerField(
        "Délai d'attente (secondes)", default=30,
        validators=[MinValueValidator(5), MaxValueValidator(120)])
    copie_cachee_a_soi = models.BooleanField(
        "Garder une copie dans ma boîte (copie cachée à moi-même)", default=False)
    dossier_brouillons = models.CharField(
        "Dossier des brouillons", max_length=500, blank=True, validators=[_valider_dossier],
        help_text="Vide : dossier « brouillons » des données de l'application. Jamais un "
                  "dossier synchronisé dans le cloud : les brouillons contiennent les pièces "
                  "jointes.")
    # DÉCISION PROVISOIRE : 3 jours par défaut, borné à 1–60.
    alerte_attente_jours = models.PositiveSmallIntegerField(
        "Tâche si un envoi attend le réseau depuis plus de (jours)", default=3,
        validators=[MinValueValidator(1), MaxValueValidator(60)])

    class Meta:
        verbose_name = "paramètres de la messagerie"
        verbose_name_plural = "paramètres de la messagerie"

    def __str__(self) -> str:
        return "Paramètres de la messagerie"

    @classmethod
    def charger(cls) -> "ParametresMessagerie":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    @classmethod
    def lire(cls) -> "ParametresMessagerie":
        """Lecture sans écriture : la ligne enregistrée, ou les valeurs par défaut."""
        return cls.objects.filter(pk=cls.PK_UNIQUE).first() or cls()

    def clean_fields(self, exclude=None):
        """Règle croisée « sécurité aucune → boucle locale seulement », rattachée au champ
        en cours d'édition (l'édition en ligne valide un seul champ à la fois)."""
        erreurs = {}
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as e:
            erreurs = e.update_error_dict(erreurs)
        exclus = set(exclude or ())
        if (self.smtp_securite == SecuriteSmtp.AUCUNE and self.smtp_hote
                and "smtp_hote" not in erreurs and "smtp_securite" not in erreurs):
            from connecteurs.smtp import est_boucle_locale

            if not est_boucle_locale(self.smtp_hote):
                champ = next((c for c in ("smtp_securite", "smtp_hote") if c not in exclus), None)
                if champ:
                    erreurs.setdefault(champ, []).append(ValidationError(
                        "Sans chiffrement, seul un relais sur ce poste (127.0.0.1) est "
                        "admis : choisissez STARTTLS ou SSL."))
        if erreurs:
            raise ValidationError(erreurs)

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Les paramètres de la messagerie ne se suppriment pas.")


# --- Modèles de messages (écran « Messages ») ---------------------------------------


class MessageType(models.Model):
    """Repère d'un modèle de message déclaré (``modeles_messages``) : l'objet auquel
    l'assistant rattache ses propositions de reformulation, pour que l'écran « À
    vérifier » sache les titrer et ouvrir le bon message. Aucun texte ici : les textes
    vivent dans les paramètres de chaque application. Créé à la première demande."""

    code = models.CharField("code du message", max_length=80, unique=True)
    cree_le = models.DateTimeField(default=horloge.maintenant)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "modèle de message"
        verbose_name_plural = "modèles de messages"

    def __str__(self):
        return f"Message {self.code}"

    @classmethod
    def pour(cls, code: str) -> "MessageType":
        objet, _ = cls.objects.get_or_create(code=code)
        return objet

    def delete(self, *args, **kwargs):
        raise SuppressionInterdite("Un repère de message ne se supprime pas.")


class TextePersonnaliseQuerySet(SansSuppressionQuerySet):
    def actifs(self):
        return self.filter(archive_le__isnull=True)


class TextePersonnalise(models.Model):
    """Un champ d'un modèle de message personnalisé pour un établissement (``lieu``) ou
    pour un contact (décision D100, 22/11/2026).

    Seuls les champs réellement modifiés sont stockés : un champ sans ligne active suit le
    niveau au-dessus (contact → établissement → modèle par défaut), même quand ce niveau
    change plus tard. Une modification archive la ligne précédente et en crée une
    nouvelle ; « Revenir au modèle du niveau au-dessus » l'archive seulement. Rien ne se
    supprime ; le journal d'audit garde le code du message et le nom du champ, jamais le
    texte."""

    code = models.CharField("code du message", max_length=80, db_index=True)
    champ = models.CharField("champ du message", max_length=80)
    lieu = models.ForeignKey("referentiels.Lieu", on_delete=models.PROTECT, null=True,
                             blank=True, related_name="textes_personnalises")
    contact = models.ForeignKey("referentiels.Contact", on_delete=models.PROTECT, null=True,
                                blank=True, related_name="textes_personnalises")
    valeur = models.TextField("texte")
    cree_le = models.DateTimeField("créé le", default=horloge.maintenant)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                 null=True, blank=True, related_name="+")
    archive_le = models.DateTimeField("archivé le", null=True, blank=True)

    objects = TextePersonnaliseQuerySet.as_manager()

    class Meta:
        verbose_name = "texte personnalisé"
        verbose_name_plural = "textes personnalisés"
        ordering = ["code", "champ", "-cree_le", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(lieu__isnull=False, contact__isnull=True)
                           | models.Q(lieu__isnull=True, contact__isnull=False)),
                name="texte_personnalise_un_seul_niveau"),
            models.UniqueConstraint(
                fields=["code", "champ", "lieu"], name="texte_personnalise_unique_lieu",
                condition=models.Q(archive_le__isnull=True, lieu__isnull=False)),
            models.UniqueConstraint(
                fields=["code", "champ", "contact"], name="texte_personnalise_unique_contact",
                condition=models.Q(archive_le__isnull=True, contact__isnull=False)),
        ]

    def __str__(self):
        return f"Texte personnalisé {self.code}/{self.champ} n° {self.pk}"

    def delete(self, *args, **kwargs):
        raise SuppressionInterdite("Un texte personnalisé ne se supprime pas : il s'archive.")


@receiver(m2m_changed, sender=Envoi.pieces.through, dispatch_uid="documents.pieces_figees")
def _pieces_figees(sender, instance, action, reverse, pk_set, **kwargs):
    """Les pièces jointes d'un envoi confirmé ne changent plus, dans un sens comme dans l'autre."""
    if action not in ("pre_add", "pre_remove", "pre_clear"):
        return
    if not reverse:
        envois = Envoi.objects.filter(pk=instance.pk)
    elif action == "pre_clear":
        envois = instance.envois.all()
    else:
        envois = Envoi.objects.filter(pk__in=pk_set or ())
    if envois.exclude(statut=StatutEnvoi.A_CONFIRMER).exists():
        raise ContenuFige("Les pièces d'un envoi confirmé ne se modifient plus.")
