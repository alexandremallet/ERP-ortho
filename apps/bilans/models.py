"""Bilans et comptes rendus (brief §6.9, §8 « Bilan », « BilanDeglutition »).

- ``Bilan`` : données communes à tous les bilans, en colonnes typées (titre, indications,
  observations générales, conclusion, projet thérapeutique, destinataire), statut et PDF
  du compte rendu (CRBO). Un seul bilan par acte.
- ``BilanDeglutition`` : rubriques à choix du type « déglutition », JSON validé par le
  schéma versionné de ``schema.py`` à chaque enregistrement.
- ``RevisionBilan`` : trace d'un compte rendu finalisé puis rouvert (son PDF reste archivé).
- ``ParametresBilans`` : textes fixes et modèles de message des comptes rendus, image de
  la signature (décision D86), réglage « Proposer la dictée des notes » (décision D82).

Envoi du compte rendu (décision D83) : les cases cochées sous le bilan (destinataire et
moyen) sont mémorisées sur le bilan (``envois_choisis``) ; elles ne font que CHOISIR, rien
ne part sans l'aperçu et la confirmation (``services.preparer_envois_choisis``).

Un bilan finalisé est figé, comme une facture émise : son contenu ne change plus ;
une correction passe par ``services.rouvrir`` (nouvelle révision, tracée au journal).
Rien ne se supprime. Les ``str`` ne citent jamais le patient ni le contenu clinique.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.actes.models import Acte, SansSuppression
from apps.documents.models import Document
from apps.referentiels.models import Contact, TypeContact

from . import schema as sch


class ContenuFige(ValidationError):
    """Le contenu d'un compte rendu finalisé ne se modifie plus : il se rouvre."""


class TypeBilan(models.TextChoices):
    # Seul type livré ; d'autres suivront (brief §6.9).
    DEGLUTITION = "deglutition", "Déglutition"


class StatutBilan(models.TextChoices):
    BROUILLON = "brouillon", "Brouillon"
    FINALISE = "finalise", "Finalisé"
    ENVOYE = "envoye", "Envoyé"


class Bilan(SansSuppression):
    # Champs figés dès la finalisation (``id`` des clés étrangères).
    CHAMPS_CONTENU = (
        "type_bilan", "titre", "indications", "observations_generales", "conclusion",
        "projet_therapeutique", "destinataire_id", "copie_equipe_soignante", "precedent_id",
        "notes_dictees",
    )

    acte = models.OneToOneField(Acte, on_delete=models.PROTECT, related_name="bilan")
    type_bilan = models.CharField("type de bilan", max_length=20, choices=TypeBilan.choices,
                                  default=TypeBilan.DEGLUTITION)
    titre = models.CharField(max_length=200, blank=True)
    indications = models.TextField(blank=True)
    observations_generales = models.TextField("observations générales", blank=True)
    conclusion = models.TextField(blank=True)
    projet_therapeutique = models.TextField("projet thérapeutique", blank=True)
    # Notes tapées ou dictées pendant la visite, lues par l'assistant pour proposer les
    # cases du formulaire. CONFIDENTIELLES comme le reste du bilan : jamais dans le PDF du
    # compte rendu, la fiche-patient, un message, une facture ni un journal.
    notes_dictees = models.TextField(
        "notes libres", blank=True,
        help_text="Jamais imprimées ni envoyées : elles servent seulement à l'assistant.",
    )
    destinataire = models.ForeignKey(
        Contact, on_delete=models.PROTECT, null=True, blank=True, related_name="bilans_recus",
        limit_choices_to={"type": TypeContact.MEDECIN, "archive_le__isnull": True},
        help_text="Médecin prescripteur ou traitant.",
    )
    copie_equipe_soignante = models.BooleanField("copie remise à l'équipe soignante",
                                                 default=False)
    statut = models.CharField(max_length=10, choices=StatutBilan.choices,
                              default=StatutBilan.BROUILLON, db_index=True, editable=False)
    revision = models.PositiveIntegerField("révision", default=1, editable=False)
    finalise_le = models.DateTimeField("finalisé le", null=True, blank=True, editable=False)
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        editable=False, verbose_name="PDF du compte rendu",
    )
    empreinte_pdf = models.CharField("empreinte du PDF", max_length=64, blank=True,
                                     editable=False)
    # Décision D154 : téléchargé, le compte rendu compte comme remis.
    telecharge_le = models.DateTimeField("téléchargé le", null=True, blank=True, editable=False)
    precedent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="renouvellements",
        editable=False, verbose_name="bilan précédent",
    )
    # Décision D83 : cases « envoyer le compte rendu » cochées sous le bilan, liste de
    # {"contact": id, "canal": code de CanalEnvoi}. None : jamais touchées, le choix par
    # défaut s'applique (médecin destinataire, premier moyen joignable de son ordre). Hors
    # du contenu figé : elles se modifient tant que l'envoi n'est pas parti.
    envois_choisis = models.JSONField("envois choisis", null=True, blank=True, default=None,
                                      editable=False)
    # Contacts ajoutés par « Autre destinataire » (envoi exceptionnel), liés au patient.
    destinataires_ajoutes = models.JSONField("destinataires ajoutés", default=list,
                                             blank=True, editable=False)

    class Meta:
        verbose_name = "bilan"
        ordering = ["-cree_le", "-id"]

    def __str__(self):
        return f"Bilan n°{self.pk} (acte n°{self.acte_id})"

    def __repr__(self):
        return f"<Bilan n°{self.pk} acte={self.acte_id} statut={self.statut}>"

    @property
    def est_brouillon(self) -> bool:
        return self.statut == StatutBilan.BROUILLON

    @property
    def est_fige(self) -> bool:
        return not self.est_brouillon

    @property
    def fait_hors_logiciel(self) -> bool:
        """Compte rendu rédigé et envoyé avant ou sans le logiciel (décision D153) : noté
        « envoyé », sans PDF ici."""
        return self.statut == StatutBilan.ENVOYE and self.document_id is None

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values("statut", *self.CHAMPS_CONTENU) \
                .first()
            if avant and avant["statut"] != StatutBilan.BROUILLON and any(
                avant[c] != getattr(self, c) for c in self.CHAMPS_CONTENU
            ):
                raise ContenuFige("Compte rendu finalisé : rouvrez-le pour le corriger.")
        super().save(*args, **kwargs)


class BilanDeglutition(SansSuppression):
    bilan = models.OneToOneField(Bilan, on_delete=models.PROTECT, related_name="deglutition")
    version_schema = models.PositiveIntegerField("version du schéma",
                                                 default=sch.VERSION_COURANTE, editable=False)
    donnees = models.JSONField("rubriques", default=dict, blank=True, editable=False)
    document_fiche = models.ForeignKey(
        Document, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        editable=False, verbose_name="PDF de la fiche-patient",
    )

    class Meta:
        verbose_name = "bilan de déglutition"
        verbose_name_plural = "bilans de déglutition"

    def __str__(self):
        return f"Bilan de déglutition n°{self.pk} (bilan n°{self.bilan_id})"

    def __repr__(self):
        return f"<BilanDeglutition n°{self.pk} bilan={self.bilan_id} v{self.version_schema}>"

    @property
    def schema(self) -> sch.Schema:
        return sch.schema(self.version_schema)

    def clean(self):
        super().clean()
        erreurs = sch.valider(self.donnees, self.version_schema)
        if erreurs:
            raise ValidationError({"donnees": erreurs})

    def save(self, *args, **kwargs):
        # Validation à CHAQUE enregistrement, même hors formulaire.
        erreurs = sch.valider(self.donnees, self.version_schema)
        if erreurs:
            raise ValidationError({"donnees": erreurs})
        if self.pk and not self._state.adding:
            avant = type(self).objects.filter(pk=self.pk).values(
                "donnees", "version_schema", "bilan__statut").first()
            if avant and avant["bilan__statut"] != StatutBilan.BROUILLON and (
                avant["donnees"] != self.donnees or avant["version_schema"] != self.version_schema
            ):
                raise ContenuFige("Compte rendu finalisé : rouvrez-le pour le corriger.")
        super().save(*args, **kwargs)


class RevisionBilan(SansSuppression):
    """Compte rendu finalisé puis rouvert : son PDF reste archivé et consultable."""

    bilan = models.ForeignKey(Bilan, on_delete=models.PROTECT, related_name="revisions")
    numero = models.PositiveIntegerField("révision")
    document = models.ForeignKey(Document, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="+")
    empreinte_pdf = models.CharField(max_length=64, blank=True)
    finalise_le = models.DateTimeField(null=True, blank=True)
    rouvert_le = models.DateTimeField()
    rouvert_par = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="+")
    # Saisi par l'utilisatrice : jamais recopié au journal.
    motif = models.TextField()

    class Meta:
        verbose_name = "révision d'un bilan"
        verbose_name_plural = "révisions des bilans"
        ordering = ["bilan", "numero"]
        constraints = [
            models.UniqueConstraint(fields=["bilan", "numero"], name="revision_unique_par_bilan"),
        ]

    def __str__(self):
        return f"Révision {self.numero} du bilan n°{self.bilan_id}"


# Textes par défaut : modèles de message, pas des données du cabinet. Variables :
# {date_bilan}, {patient} (« NOM Prénom »), {naissance}, {signature}.
# Décision D23 : ce message part par tous les canaux, e-mail compris.
OBJET_SECURISE = "Compte rendu de bilan orthophonique — {patient}"
CORPS_SECURISE = (
    "Docteur,\n\nVeuillez trouver ci-joint le compte rendu du bilan orthophonique de "
    "{patient}, né(e) le {naissance}, réalisé le {date_bilan}.\n\n"
    "Avec mes remerciements,\n\n{signature}"
)
# Anciens textes de l'e-mail ordinaire : conservés en base, inutilisés depuis D23.
OBJET_NON_SECURISE = "Compte rendu de bilan orthophonique du {date_bilan}"
CORPS_NON_SECURISE = (
    "Docteur,\n\nVeuillez trouver ci-joint le compte rendu du bilan orthophonique réalisé "
    "le {date_bilan}.\n\nAvec mes remerciements,\n\n{signature}"
)
# Texte de remise à l'équipe soignante repris du modèle de compte rendu (décision D50) ;
# il ne contient aucune donnée personnelle.
TEXTE_REMISE_EQUIPE = ("Remis à l’équipe soignante pour servir et faire valoir ce que de droit "
                       "(copie au médecin prescripteur).")
TEXTE_SANS_REMISE = "Pas de copie remise à l'équipe soignante."
# Qualité inscrite sous le nom, dans l'en-tête, la signature et le pied de page du compte
# rendu (modèle de l'orthophoniste) ; nom et coordonnées viennent des paramètres du cabinet.
QUALITE_PROFESSIONNELLE = "Orthophoniste conventionnée"


class ParametresBilans(models.Model):
    """Textes fixes des comptes rendus (une seule ligne, pk = 1)."""

    PK_UNIQUE = 1

    texte_remise_equipe = models.TextField("texte de remise à l'équipe soignante",
                                           default=TEXTE_REMISE_EQUIPE)
    texte_sans_remise = models.TextField("texte sans copie à l'équipe soignante",
                                         default=TEXTE_SANS_REMISE)
    objet_envoi = models.CharField("objet du message au médecin", max_length=200,
                                   default=OBJET_SECURISE)
    corps_envoi = models.TextField("texte du message au médecin", default=CORPS_SECURISE)
    objet_envoi_non_securise = models.CharField("objet de l'e-mail ordinaire", max_length=200,
                                                default=OBJET_NON_SECURISE)
    corps_envoi_non_securise = models.TextField("corps de l'e-mail ordinaire",
                                                default=CORPS_NON_SECURISE)
    qualite_professionnelle = models.CharField(
        "qualité sous le nom (en-tête, signature, pied de page)", max_length=120,
        default=QUALITE_PROFESSIONNELLE,
    )
    # Décision D82 : le bilan se remplit en cochant pendant la séance ; la zone « notes
    # dictées » et l'assistant ne s'affichent que si ce réglage est coché.
    proposer_dictee = models.BooleanField(
        "Proposer la dictée des notes", default=False,
        help_text="Affiche, en haut du bilan, une zone de notes libres (tapées ou dictées) "
                  "que l'assistant peut lire pour cocher les cases à votre place.",
    )
    # Décision D86 : image de la signature, rangée dans le dossier des données (documents,
    # donc dans la sauvegarde), jamais dans le logiciel lui-même. Imprimée sur chaque compte
    # rendu. Remplacer ou retirer l'image n'efface pas le fichier précédent (archivé).
    image_signature = models.ForeignKey(
        Document, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        editable=False, verbose_name="image de la signature",
    )

    class Meta:
        verbose_name = "paramètres des comptes rendus"
        verbose_name_plural = "paramètres des comptes rendus"

    def __str__(self):
        return "Paramètres des comptes rendus"

    @classmethod
    def charger(cls) -> "ParametresBilans":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Les paramètres ne se suppriment pas.")
