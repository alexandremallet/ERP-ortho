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
